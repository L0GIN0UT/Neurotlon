"""Калибровка ЭЭГ блоками A-B-A-B: признаки окна, расписание блоков и приём калибровки.

Протокол и длительности: `shared/bridge-protocol.md` («Калибровка ЭЭГ блоками») и
`neurotlon_contracts.eeg_blocks`. Сигнал окна `s` - логарифм мощности альфы на O1 и O2 после
фильтра; индекс мышечных помех `E` - логарифм средней спектральной плотности в высокой полосе по
всем четырём каналам сырого сигнала. Это игровой индекс изменения ритмов относительно своего
покоя, а не медицинское измерение.

Здесь только чистые функции и маленькие классы без часов и датчиков, движок - в `alpha`. Все
массивы - (n, 4) в мкВ, столбцы O1, O2, T3, T4.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

import numpy as np
from numpy.typing import NDArray
from scipy import signal as sps

from neurotlon_contracts.eeg_blocks import BLOCK_S, BLOCKS, PREP_S, BlockPhase, EegTask

CHANNELS = 4  # O1, O2, T3, T4
OCCIPITAL = 2  # первые два канала: O1, O2
MAD_TO_SIGMA = 1.4826
LINE_BANDS_HZ = ((45.0, 55.0), (95.0, 105.0))  # сеть 50 Гц и её гармоника
_EPS = 1e-9

Artifact = Literal["invalid", "ptp", "jump"]
Failure = Literal["noise", "muscle", "no_difference"]

FAILURE_REASONS: dict[Failure, str] = {
    "noise": "много помех: не двигайте головой, расслабьте челюсть и повторите",
    "muscle": "напряжены мышцы лица или шеи: расслабьте челюсть и повторите",
    "no_difference": "нет разницы между покоем и задачей: выполняйте задачу без пауз и повторите",
}

# столько записи шага пропало по связи: неудачу объясняем связью, а не помехами
LOST_SHARE_TO_BLAME = 0.15
LOST_DATA_REASON = (
    "мало данных: связь с датчиком ЭЭГ плохая, дошло {percent} % записи. "
    "Поднесите компьютер ближе к повязке и повторите"
)


@dataclass(frozen=True)
class EegBlocksConfig:
    """Параметры раздела `[eeg_blocks]` файла `bridge.toml`."""

    alpha_low_hz: float = 8.0
    alpha_high_hz: float = 13.0
    band_low_hz: float = 1.0
    band_high_hz: float = 40.0
    notch_hz: float = 50.0
    notch_q: float = 30.0
    emg_low_hz: float = 70.0  # ниже 70 Гц на записях BrainBit есть узкая линия 66,5 Гц
    emg_high_hz: float = 90.0
    welch_segment_s: float = 1.0
    window_s: float = 1.0  # окна приёма, без перекрытия
    skip_s: float = 3.0  # начало каждого блока: переходный процесс
    artifact_ptp_uv: float = 150.0  # размах O1/O2 после фильтра
    artifact_jump_uv: float = 80.0  # скачок между соседними отсчётами
    emg_sigma_k: float = 3.0  # окно мышечное, если E выше покоя на столько разбросов
    min_clean_windows: int = 8  # в каждом блоке
    emg_max_delta: float = 0.2  # median_B(E) - median_A(E), log10
    auc_min: float = 0.70

    def __post_init__(self) -> None:
        numbers = [float(v) for v in vars(self).values()]
        if not all(math.isfinite(v) for v in numbers):
            raise ValueError("параметры должны быть конечными числами")
        if not 0 < self.alpha_low_hz < self.alpha_high_hz:
            raise ValueError("нужно 0 < alpha_low_hz < alpha_high_hz")
        if not 0 < self.band_low_hz < self.alpha_low_hz:
            raise ValueError("band_low_hz должна быть больше нуля и ниже альфа-диапазона")
        if not self.alpha_high_hz < self.band_high_hz:
            raise ValueError("band_high_hz должна быть выше альфа-диапазона")
        if self.notch_hz <= 0 or self.notch_q <= 0:
            raise ValueError("notch_hz и notch_q должны быть больше нуля")
        if not 0 < self.emg_low_hz < self.emg_high_hz:
            raise ValueError("нужно 0 < emg_low_hz < emg_high_hz")
        for low, high in LINE_BANDS_HZ:
            if self.emg_low_hz <= high and self.emg_high_hz >= low:
                raise ValueError(
                    f"полоса мышечных помех не должна задевать {low:g}-{high:g} Гц (сеть 50 Гц)"
                )
        if not 0 < self.welch_segment_s <= self.window_s:
            raise ValueError("нужно 0 < welch_segment_s <= window_s")
        if not 0 <= self.skip_s < BLOCK_S:
            raise ValueError(f"skip_s: от 0 и меньше длины блока {BLOCK_S} с")
        if self.artifact_ptp_uv <= 0 or self.artifact_jump_uv <= 0:
            raise ValueError("пороги артефактов должны быть больше нуля")
        if self.emg_sigma_k <= 0 or self.emg_max_delta < 0:
            raise ValueError("emg_sigma_k > 0, emg_max_delta >= 0")
        windows = int((BLOCK_S - self.skip_s) / self.window_s + _EPS)
        if not 1 <= self.min_clean_windows <= windows:
            raise ValueError(f"min_clean_windows: от 1 до {windows} (окон в блоке)")
        if not 0.5 <= self.auc_min <= 1:
            raise ValueError("auc_min: от 0.5 до 1")


def check_sampling_rate(fs: float, cfg: EegBlocksConfig) -> None:
    """Фильтры и полоса помех должны помещаться ниже половины частоты дискретизации."""
    top = max(cfg.band_high_hz, cfg.notch_hz, cfg.emg_high_hz)
    if not (math.isfinite(fs) and fs / 2 > top):
        raise ValueError(f"частота дискретизации должна быть больше {2 * top:g} Гц")


class BandFilter:
    """Причинный фильтр O1 и O2 (полоса и режекция сети) с состоянием между порциями."""

    def __init__(self, fs: float, cfg: EegBlocksConfig) -> None:
        check_sampling_rate(fs, cfg)
        band = sps.butter(
            4, [cfg.band_low_hz, cfg.band_high_hz], btype="bandpass", fs=fs, output="sos"
        )
        b, a = sps.iirnotch(cfg.notch_hz, cfg.notch_q, fs=fs)
        self._sos: NDArray[np.float64] = np.vstack([band, sps.tf2sos(b, a)])
        self._zi: NDArray[np.float64] | None = None

    def push(self, raw_uv: NDArray[np.float64]) -> NDArray[np.float64]:
        """Порция (n, 4) сырого сигнала -> (n, 2) отфильтрованные O1 и O2.

        Не-числа заменяются нулём, чтобы не отравить состояние фильтра: само окно с ними всё
        равно бракуется по сырому сигналу.
        """
        samples = np.nan_to_num(
            np.asarray(raw_uv, dtype=np.float64)[:, :OCCIPITAL], posinf=0.0, neginf=0.0
        )
        if len(samples) == 0:
            return samples
        if self._zi is None:
            # старт с установившегося состояния по первому отсчёту: меньше звона фильтра
            self._zi = sps.sosfilt_zi(self._sos)[:, :, None] * samples[0][None, None, :]
        filtered, self._zi = sps.sosfilt(self._sos, samples, axis=0, zi=self._zi)
        return np.asarray(filtered, dtype=np.float64)


@dataclass(frozen=True)
class Window:
    """Числа одного окна; то, что не посчиталось, равно `nan`."""

    s: float  # log10 средней по O1 и O2 мощности альфы
    emg: float  # log10 средней спектральной плотности в полосе помех, 4 канала
    artifact: Artifact | None = None  # по амплитуде; мышечный порог - отдельно


@dataclass(frozen=True)
class EmgLimit:
    """Уровень мышечных помех в покое этого человека."""

    median: float
    spread: float
    k: float

    @property
    def threshold(self) -> float:
        return self.median + self.k * self.spread


def is_clean(window: Window, limit: EmgLimit) -> bool:
    return window.artifact is None and window.emg <= limit.threshold


def _band_psd(
    x: NDArray[np.float64],
    fs: float,
    low: float,
    high: float,
    segment_s: float,
    detrend: Literal["constant", "linear"],
) -> NDArray[np.float64]:
    """Спектральная плотность Уэлча (окно Ханна) внутри полосы, (частоты, каналы)."""
    nperseg = min(len(x), round(segment_s * fs))
    freqs, psd = sps.welch(
        x, fs=fs, window="hann", nperseg=nperseg, noverlap=nperseg // 2, detrend=detrend, axis=0
    )
    return np.asarray(psd[(freqs >= low) & (freqs <= high)], dtype=np.float64)


def _log10(value: float) -> float:
    return math.log10(value) if value > 0 and math.isfinite(value) else math.nan


def alpha_log_power(filtered_o: NDArray[np.float64], fs: float, cfg: EegBlocksConfig) -> float:
    """`s` окна по отфильтрованным O1 и O2 (n, 2)."""
    psd = _band_psd(
        filtered_o, fs, cfg.alpha_low_hz, cfg.alpha_high_hz, cfg.welch_segment_s, "constant"
    )
    step_hz = fs / min(len(filtered_o), round(cfg.welch_segment_s * fs))
    return _log10(float(np.mean(np.sum(psd, axis=0)) * step_hz))


def emg_index(raw_uv: NDArray[np.float64], fs: float, cfg: EegBlocksConfig) -> float:
    """`E` окна по сырому сигналу (n, 4) с линейным детрендом."""
    psd = _band_psd(raw_uv, fs, cfg.emg_low_hz, cfg.emg_high_hz, cfg.welch_segment_s, "linear")
    return _log10(float(np.mean(psd))) if psd.size else math.nan


def amplitude_artifact(filtered_o: NDArray[np.float64], cfg: EegBlocksConfig) -> Artifact | None:
    if float(np.max(np.ptp(filtered_o, axis=0))) > cfg.artifact_ptp_uv:
        return "ptp"
    if float(np.max(np.abs(np.diff(filtered_o, axis=0)))) > cfg.artifact_jump_uv:
        return "jump"
    return None


def window_features(
    raw_uv: NDArray[np.float64], filtered_o: NDArray[np.float64], fs: float, cfg: EegBlocksConfig
) -> Window:
    """Признаки одного окна: сырой сигнал (n, 4) и те же отсчёты O1, O2 после `BandFilter`."""
    if len(raw_uv) < 8 or len(raw_uv) != len(filtered_o) or not bool(np.all(np.isfinite(raw_uv))):
        return Window(math.nan, math.nan, "invalid")
    s = alpha_log_power(filtered_o, fs, cfg)
    emg = emg_index(raw_uv, fs, cfg)
    if not (math.isfinite(s) and math.isfinite(emg)):
        return Window(s, emg, "invalid")  # ровный сигнал: датчик не на голове
    return Window(s, emg, amplitude_artifact(filtered_o, cfg))


@dataclass(frozen=True)
class Position:
    """Где в расписании находится отсчёт."""

    segment: int  # номер блока с 1
    phase: BlockPhase
    prep_left_s: float | None  # только во время отсчёта
    phase_left_s: float  # до конца блока; в отсчёте - длина блока
    counted: bool  # отсчёт входит в расчёт


class BlockSchedule:
    """Расписание шага `blocks` по номеру отсчёта (с 0 от начала шага).

    Каждый блок: `PREP_S` с отсчёта, затем `BLOCK_S` с блока, первые `skip_s` с которого в расчёт
    не идут.
    """

    def __init__(self, fs: float, skip_s: float = EegBlocksConfig.skip_s) -> None:
        if not (math.isfinite(fs) and fs >= 1):
            raise ValueError("fs: нужна положительная частота дискретизации")
        if not 0 <= skip_s < BLOCK_S:
            raise ValueError("skip_s: от 0 и меньше длины блока")
        self.fs = float(fs)
        self.prep_n = round(PREP_S * fs)
        self.block_n = round(BLOCK_S * fs)
        self.skip_n = round(skip_s * fs)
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

    def window_starts(self, block: int, window_n: int, step_n: int) -> range:
        """Начала окон, целиком лежащих в учитываемой части блока."""
        if window_n < 1 or step_n < 1:
            raise ValueError("окно и шаг: не меньше одного отсчёта")
        counted = self.counted_range(block)
        return range(counted.start, counted.stop - window_n + 1, step_n)


def block_windows(
    raw_uv: NDArray[np.float64],
    filtered_o: NDArray[np.float64],
    schedule: BlockSchedule,
    cfg: EegBlocksConfig,
    window_s: float,
    step_s: float,
) -> tuple[tuple[Window, ...], ...]:
    """Окна каждого блока из записи, начатой вместе с шагом; не записанные окна пропускаются."""
    window_n = round(window_s * schedule.fs)
    step_n = max(1, round(step_s * schedule.fs))
    return tuple(
        tuple(
            window_features(
                raw_uv[start : start + window_n],
                filtered_o[start : start + window_n],
                schedule.fs,
                cfg,
            )
            for start in schedule.window_starts(block, window_n, step_n)
            if start + window_n <= len(raw_uv)
        )
        for block in range(len(BLOCKS))
    )


def auc(rest: Sequence[float], task: Sequence[float], k: int) -> float:
    """AUC Манна-Уитни: доля пар, где `k * (задача - покой)` положительно; равенство - 0.5."""
    if not rest or not task:
        return math.nan
    diff = k * (np.asarray(task, dtype=np.float64)[:, None] - np.asarray(rest, dtype=np.float64))
    return float((np.sum(diff > 0) + 0.5 * np.sum(diff == 0)) / diff.size)


def robust_sigma(values: Sequence[float]) -> float:
    """Разброс по медиане отклонений в масштабе стандартного отклонения."""
    arr = np.asarray(values, dtype=np.float64)
    return float(MAD_TO_SIGMA * np.median(np.abs(arr - np.median(arr))))


@dataclass(frozen=True)
class BlockEvaluation:
    """Итог приёма калибровки."""

    failure: Failure | None  # None - калибровка принята
    k: int  # знак «к задаче»: -1 альфа падает, +1 растёт; 0 - не определён
    auc: float  # по всем чистым окнам; nan - до него не дошли
    emg_delta: float  # median_B(E) - median_A(E); nan - не посчитан
    clean: tuple[int, ...]  # чистых окон в каждом блоке
    limit: EmgLimit | None  # None - в покое не из чего посчитать
    fallback_possible: bool  # хватает чистого покоя для запасной шкалы
    s_medians: tuple[float, ...] = ()  # по блокам, окна без амплитудных артефактов; nan - таких нет
    emg_medians: tuple[float, ...] = ()

    @property
    def passed(self) -> bool:
        return self.failure is None


def _median(values: Sequence[float]) -> float:
    return float(np.median(np.asarray(values, dtype=np.float64)))


def _median_or_nan(values: Sequence[float]) -> float:
    return _median(values) if values else math.nan


def _of_phase(blocks: Sequence[Sequence[Window]], phase: BlockPhase) -> list[Window]:
    return [w for name, block in zip(BLOCKS, blocks, strict=True) if name == phase for w in block]


def emg_limit(rest: Sequence[Window], cfg: EegBlocksConfig) -> EmgLimit | None:
    """Порог мышечных помех по окнам покоя без амплитудных артефактов."""
    values = [w.emg for w in rest if w.artifact is None]
    if not values:
        return None
    return EmgLimit(_median(values), robust_sigma(values), cfg.emg_sigma_k)


def evaluate_blocks(
    blocks: Sequence[Sequence[Window]],
    task: EegTask,
    cfg: EegBlocksConfig,
    direction: int | None = None,
) -> BlockEvaluation:
    """Приём калибровки по окнам 1 с четырёх блоков (A, B, A, B).

    Порядок проверок задаёт причину отказа: помехи по амплитуде, мышцы на задаче, чистых окон
    после мышечного порога, направление в обеих парах, разделимость.

    `direction` - проверочный круг: обе пары должны идти в эту сторону, а разделимость
    проверяется по двум кругам вместе (`eeg_rounds`), не по одному.
    """
    if len(blocks) != len(BLOCKS):
        raise ValueError(f"нужно {len(BLOCKS)} блока")
    if task not in ("attention", "count"):
        raise ValueError(f"неизвестная задача: {task}")
    limit = emg_limit(_of_phase(blocks, "rest"), cfg)
    clean = [[w for w in block if limit is not None and is_clean(w, limit)] for block in blocks]
    counts = tuple(len(block) for block in clean)
    fallback = all(
        n >= cfg.min_clean_windows for name, n in zip(BLOCKS, counts, strict=True) if name == "rest"
    )

    unbroken = [[w for w in block if w.artifact is None] for block in blocks]
    s_medians = tuple(_median_or_nan([w.s for w in block]) for block in unbroken)
    emg_medians = tuple(_median_or_nan([w.emg for w in block]) for block in unbroken)

    def result(
        failure: Failure | None, k: int = 0, score: float = math.nan, delta: float = math.nan
    ) -> BlockEvaluation:
        return BlockEvaluation(
            failure, k, score, delta, counts, limit, fallback, s_medians, emg_medians
        )

    if limit is None or any(len(block) < cfg.min_clean_windows for block in unbroken):
        return result("noise")
    delta = _median([w.emg for w in _of_phase(unbroken, "task")]) - _median(
        [w.emg for w in _of_phase(unbroken, "rest")]
    )
    if delta > cfg.emg_max_delta:
        return result("muscle", delta=delta)
    if any(n < cfg.min_clean_windows for n in counts):
        # остаток отсеял мышечный порог: это он и есть главная помеха
        return result("muscle", delta=delta)

    a1, b1, a2, b2 = ([w.s for w in block] for block in clean)
    first = _median(b1) - _median(a1)
    second = _median(b2) - _median(a2)
    own = -1 if task == "attention" else int(np.sign(first))
    k = own if direction is None else direction
    if k == 0 or not (k * first > 0 and k * second > 0):
        return result("no_difference", k, delta=delta)
    score = auc(a1 + a2, b1 + b2, k)
    # в «Счёте» знак выбран по первой паре, поэтому вторая проверяет его отдельно
    weak = score < cfg.auc_min or (task == "count" and auc(a2, b2, k) < cfg.auc_min)
    if direction is None and weak:
        return result("no_difference", k, score, delta)
    return result(None, k, score, delta)
