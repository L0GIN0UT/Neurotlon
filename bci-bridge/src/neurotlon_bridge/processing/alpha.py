"""Спектральное сосредоточение 0…1 по O1 и O2 без библиотеки Emotions.

Способ перенесён из проекта neuro-biathlon. Поток фильтруется (1-40 Гц, режекция 50 Гц), из
последних двух секунд берётся спектр Уэлча по каждому из каналов O1 и O2; мощность 8-13 Гц делится
на мощность 4-30 Гц, результат усредняется по двум каналам. Чем больше доля альфа-ритма, тем
спокойнее участник, поэтому сосредоточение это инверсия: низкая альфа даёт высокое значение.

Калибровка идёт по числу отсчётов (а не по часам): за `duration_s` собирается столько значений,
сколько успело посчитаться. Шкал две.

- Только `baseline` (покой с открытыми глазами): относительная альфа. Медиана покоя даёт
  сосредоточение 0, 5-й перцентиль (самая низкая альфа) даёт 1.
- `baseline`, затем `focus` (задача на сосредоточение): отношение мощности бета (14-30 Гц) к альфе
  (8-13 Гц), среднее по O1 и O2. Уровень покоя даёт 0, уровень задачи даёт 1. Оба уровня по
  умолчанию медианы: они не зависят от одиночных выбросов и от того, ненадолго ли участник
  отвлёкся, а при значениях выше уровня задачи сигнал просто упирается в 1. Если задача не выше
  покоя или фазы неразличимы (мал прирост в разах или в разбросах), `focus` не проходит.

Это игровое правило, а не медицинское измерение. Расчёт спектра, артефактов и шкал — чистые
функции, класс `AlphaEngine` только держит состояние.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass
from typing import Literal

import numpy as np
from numpy.typing import NDArray
from scipy import signal as sps

from ..source import (
    BASELINE_FIRST_REASON,
    NO_REST_RATIO_REASON,
    CalibrationRefused,
    Clock,
)
from .eeg import EegBounds, EegResult, RatioScale
from .trace import TraceRow, TraceSink

VOLTS_TO_MICROVOLTS = 1e6
CHANNELS = 4  # O1, O2, T3, T4; считаются только O1 и O2
ANALYSIS_CHANNELS = 2
MAD_TO_SIGMA = 1.4826

WEAK_FOCUS_REASON = (
    "задача почти не отличается от покоя: считайте в уме без пауз, "
    "смотрите на точку и повторите шаг"
)
NOT_ABOVE_REASON = (
    "сосредоточение на задаче не выше покоя: считайте в уме без пауз, "
    "не напрягайте шею и повторите шаг"
)

Artifact = Literal["ptp", "jump"]


@dataclass(frozen=True)
class AlphaConfig:
    """Параметры из раздела `[alpha]` файла `bridge.toml`."""

    band_low_hz: float = 1.0
    band_high_hz: float = 40.0
    notch_hz: float = 50.0
    notch_q: float = 30.0
    window_s: float = 2.0
    step_s: float = 0.2
    alpha_low_hz: float = 8.0
    alpha_high_hz: float = 13.0
    total_low_hz: float = 4.0
    total_high_hz: float = 30.0
    artifact_ptp_uv: float = 150.0  # размах в окне после фильтрации
    artifact_jump_uv: float = 80.0  # скачок между соседними отсчётами
    gap_ms: float = 300.0  # обрыв данных: поток начинается заново
    calib_low_pct: float = 5.0  # перцентиль, дающий 0
    calib_high_pct: float = 50.0  # перцентиль (медиана), дающий 1
    calib_min_values: int = 10  # меньше значений калибровка не удалась
    beta_low_hz: float = 14.0
    beta_high_hz: float = 30.0
    theta_low_hz: float = 4.0
    theta_high_hz: float = 8.0  # не включительно: 8 Гц относится к альфе
    focus_rest_pct: float = 50.0  # перцентиль бета/альфа в покое, дающий 0
    focus_task_pct: float = 50.0  # перцентиль бета/альфа на задаче, дающий 1
    focus_min_gain: float = 1.1  # уровень задачи выше покоя не меньше чем во столько раз
    focus_min_separation: float = 0.5  # ...и не меньше чем на столько разбросов значений

    def __post_init__(self) -> None:
        """Бессмысленные числа из `bridge.toml` оператор видит сразу, а не при калибровке."""
        if self.window_s <= 0 or self.step_s <= 0:
            raise ValueError("window_s и step_s должны быть больше нуля")
        if self.step_s > self.window_s:
            raise ValueError("step_s не может быть больше window_s")
        if not 0 < self.band_low_hz < self.band_high_hz:
            raise ValueError("band_low_hz должна быть больше нуля и меньше band_high_hz")
        if not self.alpha_low_hz < self.alpha_high_hz or not self.total_low_hz < self.total_high_hz:
            raise ValueError("границы диапазонов: нижняя должна быть меньше верхней")
        if not 0 <= self.calib_low_pct < self.calib_high_pct <= 100:
            raise ValueError("нужно 0 <= calib_low_pct < calib_high_pct <= 100")
        if self.gap_ms < 0:
            raise ValueError("gap_ms не может быть отрицательным")
        if self.calib_min_values < 1:
            raise ValueError("calib_min_values должно быть не меньше 1")
        if not 0 < self.beta_low_hz < self.beta_high_hz:
            raise ValueError("beta_low_hz должна быть больше нуля и меньше beta_high_hz")
        if self.beta_high_hz > self.band_high_hz:
            raise ValueError("beta_high_hz не может быть выше band_high_hz: фильтр срежет бету")
        if not 0 < self.theta_low_hz < self.theta_high_hz:
            raise ValueError("theta_low_hz должна быть больше нуля и меньше theta_high_hz")
        if not (0 <= self.focus_rest_pct <= 100 and 0 <= self.focus_task_pct <= 100):
            raise ValueError("focus_rest_pct и focus_task_pct: от 0 до 100")
        if self.focus_min_gain < 1:
            raise ValueError("focus_min_gain: нужно число не меньше 1")
        if self.focus_min_separation < 0:
            raise ValueError("focus_min_separation не может быть отрицательным")


@dataclass(frozen=True)
class Metrics:
    """Числа одного окна; то, что не посчиталось, равно `nan`."""

    rel_alpha: float  # альфа / (4-30 Гц)
    theta: float  # тета / (4-30 Гц)
    beta_alpha: float  # бета / альфа
    beta_alpha_theta: float  # бета / (альфа + тета)


NO_METRICS = Metrics(float("nan"), float("nan"), float("nan"), float("nan"))


def _ratio(numerator: float, denominator: float) -> float:
    return numerator / denominator if denominator > 0 else float("nan")


def channel_metrics(x_uv: NDArray[np.float64], fs: float, cfg: AlphaConfig) -> Metrics:
    """Спектр Уэлча одного канала и отношения мощностей диапазонов."""
    x = np.asarray(x_uv, dtype=np.float64).ravel()
    if x.size < 8 or not bool(np.all(np.isfinite(x))):
        return NO_METRICS
    nperseg = min(x.size, int(fs))  # сегмент 1 с: разрешение 1 Гц
    freqs, power = sps.welch(x, fs=fs, nperseg=nperseg, noverlap=nperseg // 2, detrend="constant")
    total = float(power[(freqs >= cfg.total_low_hz) & (freqs <= cfg.total_high_hz)].sum())
    if not total > 0:
        return NO_METRICS
    alpha = float(power[(freqs >= cfg.alpha_low_hz) & (freqs <= cfg.alpha_high_hz)].sum())
    beta = float(power[(freqs >= cfg.beta_low_hz) & (freqs <= cfg.beta_high_hz)].sum())
    theta = float(power[(freqs >= cfg.theta_low_hz) & (freqs < cfg.theta_high_hz)].sum())
    return Metrics(alpha / total, theta / total, _ratio(beta, alpha), _ratio(beta, alpha + theta))


def relative_alpha(x_uv: NDArray[np.float64], fs: float, cfg: AlphaConfig) -> float:
    """Мощность альфа ÷ мощность 4-30 Гц одного канала; не считается — `nan`."""
    return channel_metrics(x_uv, fs, cfg).rel_alpha


def window_artifact(window_uv: NDArray[np.float64], cfg: AlphaConfig) -> Artifact | None:
    """Окно (n, 2) в мкВ после фильтра: большой размах или скачок между отсчётами."""
    if float(np.max(np.ptp(window_uv, axis=0))) > cfg.artifact_ptp_uv:
        return "ptp"
    if float(np.max(np.abs(np.diff(window_uv, axis=0)))) > cfg.artifact_jump_uv:
        return "jump"
    return None


def window_metrics(window_uv: NDArray[np.float64], fs: float, cfg: AlphaConfig) -> Metrics:
    """Среднее чисел по O1 и O2; не посчиталось хотя бы на одном канале — `nan`."""
    both = [channel_metrics(window_uv[:, i], fs, cfg) for i in range(ANALYSIS_CHANNELS)]
    return Metrics(
        float(np.mean([m.rel_alpha for m in both])),
        float(np.mean([m.theta for m in both])),
        float(np.mean([m.beta_alpha for m in both])),
        float(np.mean([m.beta_alpha_theta for m in both])),
    )


def window_alpha(window_uv: NDArray[np.float64], fs: float, cfg: AlphaConfig) -> float:
    """Среднее относительной альфы по O1 и O2; не считается — `nan`."""
    return window_metrics(window_uv, fs, cfg).rel_alpha


def robust_spread(values: NDArray[np.float64]) -> float:
    """Разброс по медиане отклонений, в масштабе стандартного отклонения."""
    return float(MAD_TO_SIGMA * np.median(np.abs(values - np.median(values))))


def rest_ratio(values: list[float], cfg: AlphaConfig) -> RatioScale | None:
    """Уровень покоя по отношению бета/альфа; мало значений или уровень не положителен - None."""
    if len(values) < cfg.calib_min_values:
        return None
    arr = np.asarray(values, dtype=np.float64)
    level = float(np.percentile(arr, cfg.focus_rest_pct))
    return RatioScale(level, robust_spread(arr)) if level > 0 else None


def focus_level(rest: RatioScale, values: list[float], cfg: AlphaConfig) -> float:
    """Уровень задачи; мало значений или фазы неразличимы - `ValueError` с причиной."""
    if len(values) < cfg.calib_min_values:
        raise ValueError(
            f"мало значений для сосредоточения: {len(values)} из {cfg.calib_min_values}. "
            "Меньше двигайтесь и моргайте, повторите шаг"
        )
    arr = np.asarray(values, dtype=np.float64)
    task = float(np.percentile(arr, cfg.focus_task_pct))
    if not task > rest.rest:
        raise ValueError(NOT_ABOVE_REASON)
    pooled = math.hypot(rest.spread, robust_spread(arr)) / math.sqrt(2.0)
    if (
        task < rest.rest * cfg.focus_min_gain
        or task - rest.rest < cfg.focus_min_separation * pooled
    ):
        raise ValueError(WEAK_FOCUS_REASON)
    return task


def focus_value(ratio: float, rest: float, task: float) -> float:
    """Сосредоточение 0…1 по отношению бета/альфа: покой даёт 0, задача даёт 1."""
    return float(np.clip((ratio - rest) / (task - rest), 0.0, 1.0))


def calibration_bounds(values: list[float], cfg: AlphaConfig) -> tuple[float, float]:
    """(low, high) по значениям спокойного состояния; нет значений или разброса - `ValueError`."""
    if len(values) < cfg.calib_min_values:
        raise ValueError(
            f"мало значений для калибровки: {len(values)} из {cfg.calib_min_values}. "
            "Расслабьтесь, смотрите на точку, повторите калибровку"
        )
    arr = np.asarray(values, dtype=np.float64)
    low = float(np.percentile(arr, cfg.calib_low_pct))
    high = float(np.percentile(arr, cfg.calib_high_pct))
    if not high > low:
        raise ValueError("нет разброса значений: расслабьтесь и смотрите на точку")
    return low, high


def concentration_value(rel_alpha: float, low: float, high: float) -> float:
    """Сосредоточение 0…1: `high` (медиана покоя) даёт 0, `low` (5-й перцентиль) даёт 1."""
    return float(np.clip((high - rel_alpha) / (high - low), 0.0, 1.0))


@dataclass(frozen=True)
class _Window:
    metrics: Metrics
    artifact: bool


class _FocusRun:
    """Идущая вторая фаза: сколько отсчётов принято и какие отношения собраны."""

    def __init__(self, target_n: int) -> None:
        self.target_n = target_n
        self.seen_n = 0
        self.values: list[float] = []


class AlphaEngine:
    """Один поток ЭЭГ. Не потокобезопасен: вызывающий сериализует доступ (как `Pyem`)."""

    def __init__(
        self, cfg: AlphaConfig, fs: float, clock: Clock, trace: TraceSink | None = None
    ) -> None:
        if cfg.band_high_hz >= fs / 2:
            raise ValueError("band_high_hz должна быть меньше половины частоты дискретизации")
        self._cfg = cfg
        self._fs = float(fs)
        self._clock = clock
        self._trace = trace
        self._window_n = round(cfg.window_s * self._fs)
        self._step_n = max(1, round(cfg.step_s * self._fs))
        self._gap_s = cfg.gap_ms / 1000.0
        band = sps.butter(
            4, [cfg.band_low_hz, cfg.band_high_hz], btype="bandpass", fs=self._fs, output="sos"
        )
        b, a = sps.iirnotch(cfg.notch_hz, cfg.notch_q, fs=self._fs)
        self._sos: NDArray[np.float64] = np.vstack([band, sps.tf2sos(b, a)])
        self._zi: NDArray[np.float64] | None = None
        self._buf: deque[NDArray[np.float64]] = deque(maxlen=self._window_n)
        self._since_step = 0
        self._last_push: float | None = None
        self._latest: _Window | None = None
        # калибровка
        self._target_n = 0
        self._seen_n = 0
        self._values: list[float] = []
        self._bounds: tuple[float, float] | None = None
        self._failure: str | None = None
        self._started = False
        self._ratios: list[float] = []  # бета/альфа за baseline
        self._ratio: RatioScale | None = None
        self._focus: _FocusRun | None = None
        self._focus_failure: str | None = None

    @property
    def calibrated(self) -> bool:
        return self._bounds is not None

    @property
    def progress(self) -> float:
        if self._bounds is not None:
            return 1.0
        if not self._started or self._target_n == 0:
            return 0.0
        return min(1.0, self._seen_n / self._target_n)

    @property
    def failure(self) -> str | None:
        return self._failure

    def start_calibration(self, duration_s: float) -> None:
        self._target_n = max(1, round(duration_s * self._fs))
        self._seen_n = 0
        self._values = []
        self._bounds = None
        self._failure = None
        self._started = True
        self._ratios = []
        self._ratio = None
        self._focus = None
        self._focus_failure = None

    def start_focus(self, duration_s: float) -> None:
        if self._bounds is None:
            raise CalibrationRefused(BASELINE_FIRST_REASON)
        if self._ratio is None:
            raise CalibrationRefused(NO_REST_RATIO_REASON)
        self._ratio = RatioScale(self._ratio.rest, self._ratio.spread)  # прежняя задача отменена
        self._focus = _FocusRun(max(1, round(duration_s * self._fs)))
        self._focus_failure = None

    def cancel_focus(self) -> None:
        self._focus = None

    @property
    def focus_running(self) -> bool:
        return self._focus is not None

    @property
    def focus_progress(self) -> float:
        run = self._focus
        return 0.0 if run is None else min(1.0, run.seen_n / run.target_n)

    @property
    def focus_failure(self) -> str | None:
        return self._focus_failure

    def export_bounds(self) -> EegBounds | None:
        if self._bounds is None:
            return None
        return EegBounds(self._bounds[0], self._bounds[1], self._ratio)

    def restore_bounds(self, bounds: EegBounds) -> None:
        low, high, ratio = bounds.low, bounds.high, bounds.ratio
        if not (math.isfinite(low) and math.isfinite(high) and low < high):
            raise ValueError("границы калибровки: нужны конечные числа, low < high")
        if ratio is not None:
            numbers = (ratio.rest, ratio.spread, ratio.rest if ratio.task is None else ratio.task)
            if not all(math.isfinite(x) for x in numbers) or ratio.rest <= 0 or ratio.spread < 0:
                raise ValueError("шкала бета/альфа: нужны конечные числа, rest > 0")
            if ratio.task is not None and not ratio.task > ratio.rest:
                raise ValueError("шкала бета/альфа: task должен быть больше rest")
        self._bounds = (low, high)
        self._ratio = ratio
        self._failure = None

    def push(self, volts: NDArray[np.float64]) -> None:
        """Форма (n, 4), столбцы O1, O2, T3, T4, вольты."""
        if len(volts) == 0 or volts.ndim != 2 or volts.shape[1] != CHANNELS:
            return
        now = self._clock()
        if self._last_push is not None and now - self._last_push > self._gap_s:
            self._restart_stream()
        self._last_push = now
        samples = np.asarray(volts[:, :ANALYSIS_CHANNELS], dtype=np.float64) * VOLTS_TO_MICROVOLTS
        if self._zi is None:
            # старт с установившегося состояния по первому отсчёту: меньше звона фильтра
            self._zi = sps.sosfilt_zi(self._sos)[:, :, None] * samples[0][None, None, :]
        start = 0
        while start < len(samples):
            take = min(len(samples) - start, self._step_n - self._since_step)
            chunk = samples[start : start + take]
            filtered, self._zi = sps.sosfilt(self._sos, chunk, axis=0, zi=self._zi)
            self._buf.extend(filtered)
            self._since_step += take
            start += take
            if self._started and not self.calibrated and self._failure is None:
                self._seen_n += take
            if self._focus is not None:
                self._focus.seen_n += take
            if self._since_step >= self._step_n:
                self._since_step = 0
                self._on_step()

    def result(self) -> EegResult:
        latest = self._latest
        if self._bounds is None or latest is None:
            return EegResult(0.0, False, False)
        if latest.artifact:
            return EegResult(0.0, True, True)
        value = self._concentration(latest.metrics)
        if not math.isfinite(value):
            return EegResult(0.0, False, False)
        return EegResult(value, True, False)

    def _concentration(self, metrics: Metrics) -> float:
        """По действующей шкале: бета/альфа после `focus`, иначе относительная альфа."""
        if self._bounds is None:
            return float("nan")
        ratio = self._ratio
        if ratio is not None and ratio.task is not None:
            if not math.isfinite(metrics.beta_alpha):
                return float("nan")
            return focus_value(metrics.beta_alpha, ratio.rest, ratio.task)
        if not math.isfinite(metrics.rel_alpha):
            return float("nan")
        return concentration_value(metrics.rel_alpha, *self._bounds)

    def close(self) -> None:
        """Нативных ресурсов нет."""

    def _restart_stream(self) -> None:
        """Обрыв данных: окно набирается заново, пока оно неполное, значения нет (`stale`)."""
        self._zi = None
        self._buf.clear()
        self._since_step = 0
        self._latest = None

    def _on_step(self) -> None:
        calibrating = self._started and self._bounds is None and self._failure is None
        if len(self._buf) >= self._window_n:
            window = np.asarray(self._buf)
            kind = window_artifact(window, self._cfg)
            if kind is not None:
                self._latest = _Window(NO_METRICS, True)
                self._emit_trace(NO_METRICS, kind, calibrating)
            else:
                metrics = window_metrics(window, self._fs, self._cfg)
                self._latest = _Window(metrics, False)
                reason = "ok" if np.isfinite(metrics.rel_alpha) else "no_value"
                self._emit_trace(metrics, reason, calibrating)
                self._collect(metrics, calibrating)
        if calibrating and self._seen_n >= self._target_n:
            self._finish_calibration()
        if self._focus is not None and self._focus.seen_n >= self._focus.target_n:
            self._finish_focus(self._focus)

    def _collect(self, metrics: Metrics, calibrating: bool) -> None:
        if calibrating:
            if np.isfinite(metrics.rel_alpha):
                self._values.append(metrics.rel_alpha)
            if np.isfinite(metrics.beta_alpha):
                self._ratios.append(metrics.beta_alpha)
        run = self._focus
        # окно целиком из задачи: первые `window_s` в нём ещё покой до начала шага
        if run is not None and run.seen_n >= self._window_n and np.isfinite(metrics.beta_alpha):
            run.values.append(metrics.beta_alpha)

    def _emit_trace(self, metrics: Metrics, reason: str, calibrating: bool) -> None:
        if self._trace is None:
            return
        nan = float("nan")
        bounds = self._bounds
        ratio = self._ratio
        if self._focus is not None:
            phase = "focus"
        elif bounds is not None:
            phase = "live"
        else:
            phase = "calibrating" if calibrating else "uncalibrated"
        self._trace.write(
            TraceRow(
                t_s=self._clock(),
                phase=phase,
                rel_alpha=metrics.rel_alpha,
                concentration=self._concentration(metrics),
                valid=bounds is not None and reason == "ok",
                reason=reason,
                low=nan if bounds is None else bounds[0],
                high=nan if bounds is None else bounds[1],
                beta_alpha=metrics.beta_alpha,
                theta=metrics.theta,
                beta_alpha_theta=metrics.beta_alpha_theta,
                rest_ratio=nan if ratio is None else ratio.rest,
                task_ratio=nan if ratio is None or ratio.task is None else ratio.task,
            )
        )

    def _finish_calibration(self) -> None:
        try:
            self._bounds = calibration_bounds(self._values, self._cfg)
        except ValueError as exc:
            self._failure = str(exc)
            return
        self._ratio = rest_ratio(self._ratios, self._cfg)

    def _finish_focus(self, run: _FocusRun) -> None:
        self._focus = None
        assert self._ratio is not None  # без уровня покоя `start_focus` не пускает
        try:
            task = focus_level(self._ratio, run.values, self._cfg)
        except ValueError as exc:
            self._focus_failure = str(exc)
            return
        self._ratio = RatioScale(self._ratio.rest, self._ratio.spread, task)
