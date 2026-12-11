"""Посадка электродов ЭЭГ по самому сигналу: поток не прерывается, калибровка не трогается.

По окну сырых отсчётов каждого канала считается СКО после удаления линейного дрейфа (плоский
сигнал), RMS сети 50 Гц и RMS полосы после фильтра (по спектру окна с весом Ханна). Постоянное
смещение не оценивается: поток по LSL приходит из программы прибора, пределов её входа мы не знаем.

Пороги - `ContactConfig` и README моста. `measure`, `grade` и `assess` чистые; `ContactMonitor`
держит окно и гистерезис. Это проверка посадки, а не измерение сопротивления. Массивы -
(n, 6) в вольтах, столбцы в порядке `ELECTRODES`; канала нет в потоке - столбец из не-чисел.
"""

from __future__ import annotations

import dataclasses
import math
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from neurotlon_contracts.electrodes import (
    ELECTRODES,
    NO_DATA,
    Electrode,
    ElectrodeName,
    ElectrodeQuality,
    ElectrodeReason,
)

from ..source import Clock

VOLTS_TO_MICROVOLTS = 1e6
MIN_WINDOW_S = 1.0
_RANK: dict[ElectrodeQuality, int] = {"good": 0, "unstable": 1, "bad": 2, "none": 3}

Volts = NDArray[np.float64]


@dataclass(frozen=True)
class ContactConfig:
    """Раздел `[contact]` файла `bridge.toml`. Напряжения: В - сырые, мкВ - RMS."""

    window_s: float = 2.0  # окно оценки
    step_s: float = 0.5  # как часто пересчитывать
    stale_s: float = 1.5  # нет отсчётов дольше: «нет данных», окно набирается заново
    flat_uv: float = 0.5  # СКО без дрейфа меньше: канал плоский (у живого от 5 мкВ)
    mains_low_hz: float = 47.0
    mains_high_hz: float = 53.0
    mains_warn_uv: float = 25.0  # хорошие каналы 2…6 мкВ
    mains_bad_uv: float = 100.0  # плохо прижатые 150…600 мкВ
    band_low_hz: float = 2.0
    band_high_hz: float = 30.0
    noise_warn_uv: float = 40.0  # спокойные хорошие каналы 5…10 мкВ
    noise_bad_uv: float = 150.0
    worse_count: int = 2  # столько оценок подряд, чтобы показать ухудшение
    better_count: int = 4  # и улучшение

    def __post_init__(self) -> None:
        for item in dataclasses.fields(self):
            value = getattr(self, item.name)
            if not (math.isfinite(value) and value > 0):
                raise ValueError(f"{item.name}: нужно положительное число")
        pairs = (
            ("mains_warn_uv", "mains_bad_uv"),
            ("noise_warn_uv", "noise_bad_uv"),
            ("mains_low_hz", "mains_high_hz"),
            ("band_low_hz", "band_high_hz"),
        )
        for low, high in pairs:
            if getattr(self, low) >= getattr(self, high):
                raise ValueError(f"{low} должен быть меньше {high}")
        if self.window_s < MIN_WINDOW_S:
            raise ValueError(f"window_s: не меньше {MIN_WINDOW_S:g} с")


@dataclass(frozen=True)
class ElectrodeMetrics:
    """Числа одного канала за окно."""

    raw_uv: float  # СКО после удаления линейного дрейфа
    mains_uv: float  # RMS в полосе сети
    band_uv: float  # RMS в полосе после фильтра


_NOT_A_SIGNAL = ElectrodeMetrics(0.0, 0.0, 0.0)


def _band_rms(spectrum: NDArray[np.float64], freqs: Volts, low: float, high: float) -> float:
    return float(np.sqrt(spectrum[(freqs >= low) & (freqs <= high)].sum()))


def _channel(volts: Volts, fs: float, cfg: ContactConfig) -> ElectrodeMetrics:
    if not np.all(np.isfinite(volts)):
        return _NOT_A_SIGNAL
    n = len(volts)
    t = np.arange(n, dtype=float)
    microvolts = volts * VOLTS_TO_MICROVOLTS
    flat = microvolts - np.polyval(np.polyfit(t, microvolts, 1), t)
    weight = np.hanning(n)
    # мощность по бинам, мкВ²: сумма по всем бинам равна взвешенному среднему квадрату
    power = 2.0 * np.abs(np.fft.rfft(flat * weight)) ** 2 / (n * np.sum(weight**2))
    freqs = np.fft.rfftfreq(n, 1.0 / fs)
    return ElectrodeMetrics(
        raw_uv=float(flat.std()),
        mains_uv=_band_rms(power, freqs, cfg.mains_low_hz, cfg.mains_high_hz),
        band_uv=_band_rms(power, freqs, cfg.band_low_hz, cfg.band_high_hz),
    )


def measure(volts: Volts, fs: float, cfg: ContactConfig) -> tuple[ElectrodeMetrics | None, ...]:
    """Числа каждого столбца окна; None - канала нет (весь столбец из не-чисел)."""
    return tuple(
        None if np.all(np.isnan(volts[:, i])) else _channel(volts[:, i], fs, cfg)
        for i in range(volts.shape[1])
    )


def grade(
    m: ElectrodeMetrics, cfg: ContactConfig
) -> tuple[ElectrodeQuality, ElectrodeReason | None]:
    """Оценка по числам: сначала плоский сигнал, затем худшее из помехи и размаха (при равной
    тяжести причина названа в этом порядке)."""
    if m.raw_uv < cfg.flat_uv:
        return "bad", "flat"
    checks: tuple[tuple[ElectrodeReason, float, float, float], ...] = (
        ("mains", m.mains_uv, cfg.mains_warn_uv, cfg.mains_bad_uv),
        ("noise", m.band_uv, cfg.noise_warn_uv, cfg.noise_bad_uv),
    )
    for reason, value, _, bad in checks:
        if value >= bad:
            return "bad", reason
    for reason, value, warn, _ in checks:
        if value >= warn:
            return "unstable", reason
    return "good", None


def _electrode(name: ElectrodeName, m: ElectrodeMetrics | None, cfg: ContactConfig) -> Electrode:
    return Electrode(name, "none") if m is None else Electrode(name, *grade(m, cfg))


def assess(volts: Volts, fs: float, cfg: ContactConfig) -> tuple[Electrode, ...]:
    """Мгновенная оценка окна без гистерезиса."""
    found = measure(volts, fs, cfg)
    return tuple(_electrode(name, m, cfg) for name, m in zip(ELECTRODES, found, strict=True))


class _Hold:
    """Гистерезис одного электрода: смена только после нескольких оценок в одну сторону."""

    def __init__(self, cfg: ContactConfig) -> None:
        self._cfg = cfg
        self.shown = NO_DATA[0]
        self._streak: list[Electrode] = []
        self._worse = False

    def feed(self, found: Electrode) -> Electrode:
        shown = self.shown
        if shown.quality == "none" or found.quality == shown.quality:
            self.shown, self._streak = found, []
            return found
        worse = _RANK[found.quality] > _RANK[shown.quality]
        if worse != self._worse:
            self._streak = []
        self._worse = worse
        self._streak.append(found)
        if len(self._streak) >= (self._cfg.worse_count if worse else self._cfg.better_count):
            # то, что подтверждено каждой оценкой серии: самая мягкая из ухудшений
            # и самая тяжёлая из улучшений
            pick = min if worse else max
            self.shown = pick(reversed(self._streak), key=lambda e: _RANK[e.quality])
            self._streak = []
        return self.shown


class ContactMonitor:
    """Окно отсчётов и показанная оценка. Не потокобезопасен: вызывающий сериализует доступ."""

    def __init__(self, fs: float, cfg: ContactConfig, clock: Clock) -> None:
        self._fs = fs
        self._cfg = cfg
        self._clock = clock
        self._size = max(8, round(fs * cfg.window_s))
        self.reset()

    def reset(self) -> None:
        self._buffer: Volts = np.empty((0, len(ELECTRODES)))
        self._last_data: float | None = None
        self._last_eval: float | None = None
        self._holds = [_Hold(self._cfg) for _ in ELECTRODES]
        self._shown = NO_DATA
        self._metrics: dict[ElectrodeName, ElectrodeMetrics] | None = None

    def push(self, volts: Volts) -> None:
        """Пачка (n, 6) в вольтах; другой формы пропускается."""
        if volts.ndim != 2 or volts.shape[1] != len(ELECTRODES) or len(volts) == 0:
            return
        now = self._clock()
        if self._stale(now):
            self.reset()
        self._buffer = np.concatenate((self._buffer, volts))[-self._size :]
        self._last_data = now

    def read(self) -> tuple[Electrode, ...]:
        """Показываемая оценка; пересчёт не чаще `step_s`."""
        now = self._clock()
        if self._stale(now):
            self.reset()
        if len(self._buffer) < self._size:
            return self._shown
        if self._last_eval is None or now - self._last_eval >= self._cfg.step_s - 1e-6:
            self._last_eval = now
            self._evaluate()
        return self._shown

    def metrics(self) -> dict[ElectrodeName, ElectrodeMetrics] | None:
        """Числа последней оценки."""
        return self._metrics

    def _stale(self, now: float) -> bool:
        return self._last_data is not None and now - self._last_data > self._cfg.stale_s

    def _evaluate(self) -> None:
        found = measure(self._buffer, self._fs, self._cfg)
        by_name = dict(zip(ELECTRODES, found, strict=True))
        self._metrics = {name: m for name, m in by_name.items() if m is not None}
        self._shown = tuple(
            hold.feed(_electrode(name, m, self._cfg))
            for hold, (name, m) in zip(self._holds, by_name.items(), strict=True)
        )
