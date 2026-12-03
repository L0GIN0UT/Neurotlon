"""Посадка электродов BrainBit по самому сигналу: поток не прерывается, калибровка не трогается.

Режим сопротивления NeuroSDK для этого не годится: он исключает приём сигнала (`StartResist`
требует `StopSignal`). Поэтому по окну сырых отсчётов каждого канала считается:

- доля отсчётов на пределе АЦП ±0,4 В и модуль постоянного смещения (запас до предела);
- СКО после удаления линейного дрейфа (плоский сигнал);
- RMS сети 50 Гц и RMS полосы после фильтра (по спектру окна с весом Ханна).

Пороги и числа, из которых они взяты, - `ContactConfig` и README моста. `measure`, `grade` и
`assess` чистые; `ContactMonitor` держит окно и гистерезис. Это проверка посадки, а не
медицинское измерение. Массивы - (n, 4) в вольтах, столбцы O1, O2, T3, T4.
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
    rail_v: float = 0.399  # отсчёт на пределе АЦП ±0,4 В
    rail_share: float = 0.01  # такая доля окна на пределе - насыщение
    offset_warn_v: float = 0.370  # рабочие каналы на стенде: 0,23…0,36 В
    offset_bad_v: float = 0.390  # до предела меньше 10 мВ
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
            ("offset_warn_v", "offset_bad_v"),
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

    offset_v: float  # модуль среднего сырого сигнала
    rail_share: float  # доля отсчётов на пределе АЦП
    raw_uv: float  # СКО после удаления линейного дрейфа
    mains_uv: float  # RMS в полосе сети
    band_uv: float  # RMS в полосе после фильтра


_NOT_A_SIGNAL = ElectrodeMetrics(0.0, 0.0, 0.0, 0.0, 0.0)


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
        offset_v=float(abs(volts.mean())),
        rail_share=float(np.mean(np.abs(volts) >= cfg.rail_v)),
        raw_uv=float(flat.std()),
        mains_uv=_band_rms(power, freqs, cfg.mains_low_hz, cfg.mains_high_hz),
        band_uv=_band_rms(power, freqs, cfg.band_low_hz, cfg.band_high_hz),
    )


def measure(volts: Volts, fs: float, cfg: ContactConfig) -> tuple[ElectrodeMetrics, ...]:
    """Числа каждого столбца окна (n, 4)."""
    return tuple(_channel(volts[:, i], fs, cfg) for i in range(volts.shape[1]))


def grade(
    m: ElectrodeMetrics, cfg: ContactConfig
) -> tuple[ElectrodeQuality, ElectrodeReason | None]:
    """Оценка по числам: сначала то, при чём сигнала нет, затем худшее из помехи, размаха и
    смещения (при равной тяжести причина названа в этом порядке)."""
    if m.rail_share >= cfg.rail_share:
        return "bad", "rail"
    if m.raw_uv < cfg.flat_uv:
        return "bad", "flat"
    checks: tuple[tuple[ElectrodeReason, float, float, float], ...] = (
        ("mains", m.mains_uv, cfg.mains_warn_uv, cfg.mains_bad_uv),
        ("noise", m.band_uv, cfg.noise_warn_uv, cfg.noise_bad_uv),
        ("offset", m.offset_v, cfg.offset_warn_v, cfg.offset_bad_v),
    )
    for reason, value, _, bad in checks:
        if value >= bad:
            return "bad", reason
    for reason, value, warn, _ in checks:
        if value >= warn:
            return "unstable", reason
    return "good", None


def _electrode(name: ElectrodeName, m: ElectrodeMetrics, cfg: ContactConfig) -> Electrode:
    return Electrode(name, *grade(m, cfg))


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
        """Пачка (n, 4) в вольтах; другой формы пропускается."""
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
        self._metrics = dict(zip(ELECTRODES, found, strict=True))
        self._shown = tuple(
            hold.feed(_electrode(name, m, self._cfg))
            for hold, (name, m) in zip(self._holds, self._metrics.items(), strict=True)
        )
