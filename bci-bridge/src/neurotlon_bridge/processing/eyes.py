"""Расчёт ЭЭГ по глазам: альфа-ритм затылка, приём калибровки и шкала.

Протокол: `shared/bridge-protocol.md` («Калибровка ЭЭГ блоками»). Метрика окна - log10 мощности
альфа-ритма, средней по O1 и O2, после режекции сети и полосового фильтра. Это игровой индекс, а не
медицинское измерение. Здесь только чистые функции и маленькие объекты без часов и датчиков;
состояние живёт в `eeg`. Все массивы - (n, 2), O1 и O2, мкВ.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

import numpy as np
from numpy.typing import NDArray
from scipy import signal as sps

from neurotlon_contracts.eeg_blocks import (
    BLOCK_S,
    BLOCKS,
    EYES_CLOSED_AT,
    EYES_OPEN_AT,
    PREP_S,
    SKIP_S,
    BlockPhase,
)

MAX_STEP_S = 0.2
BETA_LOW_HZ = 20.0  # бета для проверки напряжения шеи при калибровке (`ScaleConfig`)
BETA_HIGH_HZ = 40.0
MIN_FS = 110.0  # режекция 50 Гц должна помещаться ниже половины частоты
_EPS = 1e-9

Artifact = Literal["invalid", "flat", "ptp", "jump"]
Failure = Literal["noise", "no_difference", "tension"]

FAILURE_REASONS: dict[Failure, str] = {
    "noise": "много помех: поправьте повязку, не двигайтесь и повторите",
    "no_difference": (
        "нет разницы между открытыми и закрытыми глазами: "
        "закрывайте и открывайте глаза по команде и повторите"
    ),
    "tension": (
        "при закрытых глазах напряжены шея или лицо: расслабьте шею и челюсть, "
        "не напрягайтесь и повторите"
    ),
}

# столько записи шага пропало по связи: неудачу объясняем связью, а не помехами
LOST_SHARE_TO_BLAME = 0.15
LOST_DATA_REASON = (
    "мало данных: связь с датчиком ЭЭГ плохая, дошло {percent} % записи. "
    "Проверьте повязку и программу-источник и повторите"
)


@dataclass(frozen=True)
class EyesConfig:
    """Раздел `[eeg]` файла `bridge.toml`."""

    alpha_low_hz: float = 8.0
    alpha_high_hz: float = 13.0
    band_low_hz: float = 1.0
    band_high_hz: float = 40.0
    notch_hz: float = 50.0
    notch_q: float = 30.0
    window_s: float = 1.0
    step_s: float = 0.2
    smooth_n: int = 3  # медиана последних значений: сглаживание и задержка на шаг
    artifact_ptp_uv: float = 150.0  # размах O1/O2 за окно; на записях закрытых глаз до 80
    artifact_jump_uv: float = 60.0  # скачок между отсчётами; на записях до 28
    flat_uv: float = 0.5  # СКО меньше: канал плоский
    min_clean_share: float = 0.4  # чистых окон в блоке не меньше этой доли
    auc_min: float = 0.80
    fallback_span: float = 0.5  # упрощённая шкала: «закрыты» на столько log10 выше «открыты»
    closed_at: float = EYES_CLOSED_AT
    open_at: float = EYES_OPEN_AT
    gap_ms: float = 300.0  # обрыв данных: окно набирается заново

    def __post_init__(self) -> None:
        if not all(math.isfinite(float(v)) for v in vars(self).values()):
            raise ValueError("параметры должны быть конечными числами")
        if not 0 < self.band_low_hz < self.alpha_low_hz < self.alpha_high_hz < self.band_high_hz:
            raise ValueError("нужно 0 < band_low_hz < альфа-диапазон < band_high_hz")
        if self.notch_hz <= 0 or self.notch_q <= 0:
            raise ValueError("notch_hz и notch_q должны быть больше нуля")
        if not 0.5 <= self.window_s <= BLOCK_S - SKIP_S:
            raise ValueError(f"window_s: от 0.5 до {BLOCK_S - SKIP_S} с")
        if not 0 < self.step_s <= MAX_STEP_S:
            raise ValueError(f"step_s: больше 0 и не больше {MAX_STEP_S}")
        if self.smooth_n < 1:
            raise ValueError("smooth_n: не меньше 1")
        if self.artifact_ptp_uv <= 0 or self.artifact_jump_uv <= 0 or self.flat_uv < 0:
            raise ValueError("пороги артефактов должны быть положительными")
        if not 0 < self.min_clean_share <= 1:
            raise ValueError("min_clean_share: больше 0 и не больше 1")
        if not 0.5 <= self.auc_min <= 1:
            raise ValueError("auc_min: от 0.5 до 1")
        if self.fallback_span <= 0 or self.gap_ms < 0:
            raise ValueError("fallback_span > 0, gap_ms >= 0")
        if not 0 <= self.open_at < self.closed_at <= 1:
            raise ValueError("нужно 0 <= open_at < closed_at <= 1")


def check_sampling_rate(fs: float, cfg: EyesConfig) -> None:
    """Фильтры должны помещаться ниже половины частоты дискретизации."""
    top = max(cfg.band_high_hz, cfg.notch_hz)
    if not (math.isfinite(fs) and fs >= MIN_FS and fs / 2 > top):
        raise ValueError(f"частота дискретизации ЭЭГ должна быть не меньше {MIN_FS:g} Гц")


class BandFilter:
    """Причинный фильтр (полоса и режекция сети) с состоянием между порциями."""

    def __init__(self, fs: float, cfg: EyesConfig) -> None:
        check_sampling_rate(fs, cfg)
        band = sps.butter(
            4, [cfg.band_low_hz, cfg.band_high_hz], btype="bandpass", fs=fs, output="sos"
        )
        b, a = sps.iirnotch(cfg.notch_hz, cfg.notch_q, fs=fs)
        self._sos: NDArray[np.float64] = np.vstack([band, sps.tf2sos(b, a)])
        self._zi: NDArray[np.float64] | None = None

    def push(self, raw_uv: NDArray[np.float64]) -> NDArray[np.float64]:
        """Не-числа заменяются нулём, чтобы не отравить состояние фильтра: само окно с ними
        всё равно бракуется по сырому сигналу."""
        samples = np.nan_to_num(np.asarray(raw_uv, dtype=np.float64), posinf=0.0, neginf=0.0)
        if len(samples) == 0:
            return samples
        if self._zi is None:
            # старт с установившегося состояния по первому отсчёту: меньше звона фильтра
            self._zi = sps.sosfilt_zi(self._sos)[:, :, None] * samples[0][None, None, :]
        filtered, self._zi = sps.sosfilt(self._sos, samples, axis=0, zi=self._zi)
        return np.asarray(filtered, dtype=np.float64)


@dataclass(frozen=True)
class Window:
    """Метрика одного окна; `s` равно `nan`, если не посчиталась."""

    s: float
    artifact: Artifact | None = None
    beta: float = math.nan  # log10 мощности беты 20-40 Гц; только для проверки калибровки


def band_log_power(
    filtered: NDArray[np.float64], fs: float, low_hz: float, high_hz: float
) -> float:
    """log10 мощности полосы (окно Ханна), средней по каналам, мкВ²."""
    n = len(filtered)
    weight = np.hanning(n)
    centred = filtered - filtered.mean(axis=0)
    spectrum = np.abs(np.fft.rfft(centred * weight[:, None], axis=0)) ** 2
    freqs = np.fft.rfftfreq(n, 1.0 / fs)
    band = (freqs >= low_hz) & (freqs <= high_hz)
    power = 2.0 * float(np.mean(np.sum(spectrum[band], axis=0))) / (n * float(np.sum(weight**2)))
    return math.log10(power) if power > 0 and math.isfinite(power) else math.nan


def alpha_log_power(filtered: NDArray[np.float64], fs: float, cfg: EyesConfig) -> float:
    """log10 мощности альфы (окно Ханна), средней по каналам, мкВ²."""
    return band_log_power(filtered, fs, cfg.alpha_low_hz, cfg.alpha_high_hz)


def window_features(
    raw_uv: NDArray[np.float64], filtered: NDArray[np.float64], fs: float, cfg: EyesConfig
) -> Window:
    """Признаки окна: сырые O1, O2 и те же отсчёты после `BandFilter`."""
    if len(raw_uv) < 8 or len(raw_uv) != len(filtered) or not bool(np.all(np.isfinite(raw_uv))):
        return Window(math.nan, "invalid")
    if float(np.min(np.std(raw_uv, axis=0))) < cfg.flat_uv:
        return Window(math.nan, "flat")
    s = alpha_log_power(filtered, fs, cfg)
    if not math.isfinite(s):
        return Window(s, "invalid")
    if float(np.max(np.ptp(filtered, axis=0))) > cfg.artifact_ptp_uv:
        return Window(s, "ptp")
    if float(np.max(np.abs(np.diff(filtered, axis=0)))) > cfg.artifact_jump_uv:
        return Window(s, "jump")
    return Window(s, None, band_log_power(filtered, fs, BETA_LOW_HZ, BETA_HIGH_HZ))


@dataclass(frozen=True)
class Position:
    """Где в расписании находится отсчёт."""

    segment: int  # номер блока с 1
    phase: BlockPhase
    prep_left_s: float | None  # только во время подготовки
    phase_left_s: float  # до конца блока; в подготовке - длина блока
    counted: bool  # отсчёт входит в расчёт


class BlockSchedule:
    """Расписание шага `blocks` по номеру отсчёта (с 0 от начала шага).

    Каждый блок: `PREP_S` с подготовки, затем `BLOCK_S` с блока, первые `SKIP_S` с которого в
    расчёт не идут.
    """

    def __init__(self, fs: float) -> None:
        if not (math.isfinite(fs) and fs >= 1):
            raise ValueError("fs: нужна положительная частота дискретизации")
        self.fs = float(fs)
        self.prep_n = round(PREP_S * fs)
        self.block_n = round(BLOCK_S * fs)
        self.skip_n = round(SKIP_S * fs)
        self.slot_n = self.prep_n + self.block_n

    @property
    def total_n(self) -> int:
        return self.slot_n * len(BLOCKS)

    def progress(self, seen_n: int) -> float:
        return min(1.0, max(0.0, seen_n / self.total_n))

    def position(self, index: int) -> Position | None:
        """None - расписание кончилось."""
        if index < 0:
            raise ValueError("номер отсчёта не может быть отрицательным")
        if index >= self.total_n:
            return None
        block, offset = divmod(index, self.slot_n)
        inside = offset - self.prep_n
        if inside < 0:
            return Position(block + 1, BLOCKS[block], -inside / self.fs, float(BLOCK_S), False)
        return Position(
            block + 1,
            BLOCKS[block],
            None,
            (self.block_n - inside) / self.fs,
            inside >= self.skip_n,
        )

    def counted_range(self, block: int) -> range:
        """Учитываемые отсчёты блока (номер с 0)."""
        if not 0 <= block < len(BLOCKS):
            raise ValueError("нет такого блока")
        start = block * self.slot_n + self.prep_n
        return range(start + self.skip_n, start + self.block_n)


def auc(open_values: Sequence[float], closed_values: Sequence[float]) -> float:
    """AUC Манна-Уитни: доля пар, где «закрыты» выше «открыты»; равенство - 0.5."""
    if not open_values or not closed_values:
        return math.nan
    diff = np.asarray(closed_values, dtype=np.float64)[:, None] - np.asarray(
        open_values, dtype=np.float64
    )
    return float((np.sum(diff > 0) + 0.5 * np.sum(diff == 0)) / diff.size)


@dataclass(frozen=True)
class EyesScale:
    """Шкала участника: `low` - уровень открытых глаз (0), `high` - закрытых (1)."""

    low: float
    high: float
    accepted: bool  # приём пройден; иначе упрощённая шкала по открытым глазам

    def __post_init__(self) -> None:
        if not (math.isfinite(self.low) and math.isfinite(self.high) and self.high > self.low):
            raise ValueError("шкала ЭЭГ: нужны конечные числа, high больше low")

    def value(self, s: float) -> float:
        return min(1.0, max(0.0, (s - self.low) / (self.high - self.low)))


@dataclass(frozen=True)
class Evaluation:
    """Итог калибровки."""

    failure: Failure | None  # None - приём пройден
    scale: EyesScale | None  # полная, упрощённая или никакой
    auc: float  # nan: не из чего посчитать
    clean: tuple[int, ...]  # чистых окон в каждом блоке
    medians: tuple[float, ...]  # медиана метрики по блокам; nan - чистых окон нет
    beta_rise: float = math.nan  # бета «закрыты» минус «открыты», log10; nan - нечем считать


def _median(values: Sequence[float]) -> float:
    return float(np.median(np.asarray(values, dtype=np.float64))) if values else math.nan


def _beta_rise(blocks: Sequence[Sequence[Window]]) -> float:
    """Во сколько log10 выросла бета в блоках «закрыты» против блоков «открыты»."""
    betas: dict[str, list[float]] = {"open": [], "closed": []}
    for name, block in zip(BLOCKS, blocks, strict=True):
        betas[name].extend(w.beta for w in block if w.artifact is None and math.isfinite(w.beta))
    if not betas["open"] or not betas["closed"]:
        return math.nan
    return _median(betas["closed"]) - _median(betas["open"])


def evaluate(
    blocks: Sequence[Sequence[Window]], cfg: EyesConfig, beta_rise_max: float = 0.0
) -> Evaluation:
    """Приём по окнам четырёх блоков (открыты, закрыты, открыты, закрыты).

    `beta_rise_max` больше нуля включает защиту от завышения реакции напряжением шеи: бета
    в «закрыты» выросла сильнее на столько log10 - приём не пройден (`tension`)."""
    if len(blocks) != len(BLOCKS):
        raise ValueError(f"нужно {len(BLOCKS)} блока")
    clean = [[w.s for w in block if w.artifact is None] for block in blocks]
    counts = tuple(len(values) for values in clean)
    medians = tuple(_median(values) for values in clean)
    opened = [
        s for name, values in zip(BLOCKS, clean, strict=True) if name == "open" for s in values
    ]
    closed = [
        s for name, values in zip(BLOCKS, clean, strict=True) if name == "closed" for s in values
    ]
    score = auc(opened, closed)
    beta_rise = _beta_rise(blocks)
    enough = [
        len(values) >= max(1, math.ceil(cfg.min_clean_share * len(block) - _EPS))
        for values, block in zip(clean, blocks, strict=True)
    ]

    failure: Failure | None = None
    if not all(enough):
        failure = "noise"
    else:
        low, high = _median(opened), _median(closed)
        pairs_up = medians[1] > medians[0] and medians[3] > medians[2]
        tense = beta_rise_max > 0 and math.isfinite(beta_rise) and beta_rise > beta_rise_max
        if pairs_up and score >= cfg.auc_min and high > low:
            if not tense:
                scale = EyesScale(low, high, True)
                return Evaluation(None, scale, score, counts, medians, beta_rise)
            failure = "tension"
        else:
            failure = "no_difference"

    spare: EyesScale | None = None
    total_open = sum(
        len(block) for name, block in zip(BLOCKS, blocks, strict=True) if name == "open"
    )
    if opened and len(opened) >= cfg.min_clean_share * total_open:
        low = _median(opened)
        spare = EyesScale(low, low + cfg.fallback_span, False)
    return Evaluation(failure, spare, score, counts, medians, beta_rise)


class EyesGate:
    """Закрыты ли глаза: значение с гистерезисом."""

    def __init__(self, closed_at: float, open_at: float) -> None:
        self._closed_at = closed_at
        self._open_at = open_at
        self.closed = False

    def update(self, value: float) -> bool:
        if value >= self._closed_at:
            self.closed = True
        elif value <= self._open_at:
            self.closed = False
        return self.closed

    def reset(self) -> None:
        self.closed = False
