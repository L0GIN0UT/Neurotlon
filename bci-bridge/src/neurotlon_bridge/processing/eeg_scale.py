"""Личная шкала ЭЭГ после калибровки блоками: построение, уточнение по пробе, значение в игре.

`z = k * (s - m_A) / sigma_A`: 0 - медиана покоя, рост - изменение ритмов в сторону задачи.
Значение 0…1 - это `clip(z / z_hi, 0, 1)`, сглаженное по времени. Верх шкалы `z_hi` берётся по
задаче и уточняется по пробе. Сигнал окна `s` и отбраковка - в `eeg_blocks`.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, replace

import numpy as np
from numpy.typing import NDArray

from neurotlon_contracts.eeg_blocks import BLOCKS, TRIAL_MIN_S

from .eeg_blocks import (
    BandFilter,
    BlockEvaluation,
    BlockSchedule,
    EegBlocksConfig,
    EegTask,
    EmgLimit,
    Window,
    block_windows,
    evaluate_blocks,
    is_clean,
    robust_sigma,
)

SHORT_TRIAL_REASON = f"проба короче {TRIAL_MIN_S} с"
DIRTY_TRIAL_REASON = "в пробе мало сигнала без помех"


@dataclass(frozen=True)
class EegScaleConfig:
    """Параметры раздела `[eeg_scale]` файла `bridge.toml`."""

    window_s: float = 2.0  # игровое окно
    step_s: float = 0.2
    sigma_min: float = 0.05  # разброс покоя не меньше (log10)
    z_hi_percentile: float = 90.0
    z_hi_min: float = 1.0  # не растягивать шкалу на шум
    z_hi_max: float = 5.0
    ema_tau_s: float = 1.0
    min_rest_windows: int = 10  # чистых игровых окон покоя для шкалы
    trial_min_clean_s: float = 15.0

    def __post_init__(self) -> None:
        if not all(math.isfinite(float(v)) for v in vars(self).values()):
            raise ValueError("параметры должны быть конечными числами")
        if not 0 < self.step_s <= self.window_s:
            raise ValueError("нужно 0 < step_s <= window_s")
        if self.sigma_min <= 0:
            raise ValueError("sigma_min должен быть больше нуля")
        if not 0 < self.z_hi_percentile <= 100:
            raise ValueError("z_hi_percentile: больше 0 и не больше 100")
        if not 0 < self.z_hi_min <= self.z_hi_max:
            raise ValueError("нужно 0 < z_hi_min <= z_hi_max")
        if self.ema_tau_s < 0:
            raise ValueError("ema_tau_s не может быть отрицательным")
        if self.min_rest_windows < 1:
            raise ValueError("min_rest_windows: не меньше 1")
        if self.trial_min_clean_s <= 0:
            raise ValueError("trial_min_clean_s должен быть больше нуля")


@dataclass(frozen=True)
class PersonalScale:
    """Шкала одного участника."""

    k: int  # -1: к задаче альфа падает, +1: растёт
    rest_median: float
    rest_sigma: float
    z_hi: float
    task_z_hi: float | None  # перцентиль z на задаче; None - запасная шкала
    limit: EmgLimit

    @property
    def focused(self) -> bool:
        """Шкала с пройденной задачей, а не запасная по покою."""
        return self.task_z_hi is not None

    def z(self, s: float) -> float:
        return self.k * (s - self.rest_median) / self.rest_sigma

    def level(self, s: float) -> float:
        """Значение 0…1 без сглаживания."""
        return float(min(1.0, max(0.0, self.z(s) / self.z_hi)))


def _upper(candidates: Sequence[float], cfg: EegScaleConfig) -> float:
    return float(min(cfg.z_hi_max, max(cfg.z_hi_min, *candidates)))


def _percentile_z(scale: PersonalScale, values: Sequence[float], cfg: EegScaleConfig) -> float:
    z = [scale.z(s) for s in values]
    return float(np.percentile(np.asarray(z, dtype=np.float64), cfg.z_hi_percentile))


def build_scale(
    rest_s: Sequence[float],
    task_s: Sequence[float] | None,
    k: int,
    limit: EmgLimit,
    cfg: EegScaleConfig,
) -> PersonalScale | None:
    """Шкала по чистым игровым окнам блоков; `task_s=None` - запасная. Мало окон - None."""
    if k not in (-1, 1):
        raise ValueError("k: -1 или 1")
    if len(rest_s) < cfg.min_rest_windows or (task_s is not None and not task_s):
        return None
    median = float(np.median(np.asarray(rest_s, dtype=np.float64)))
    sigma = max(robust_sigma(rest_s), cfg.sigma_min)
    scale = PersonalScale(k, median, sigma, cfg.z_hi_min, None, limit)
    if task_s is None:
        return scale
    top = _percentile_z(scale, task_s, cfg)
    return replace(scale, z_hi=_upper([top], cfg), task_z_hi=top)


@dataclass(frozen=True)
class TrialOutcome:
    scale: PersonalScale  # новая или прежняя
    reason: str | None  # None - проба применена

    @property
    def applied(self) -> bool:
        return self.reason is None


class TrialCollector:
    """Копит игровые окна пробы (по одному на шаг `step_s`) и уточняет по ним верх шкалы."""

    def __init__(self, scale: PersonalScale, cfg: EegScaleConfig) -> None:
        self._scale = scale
        self._cfg = cfg
        self._values: list[float] = []

    @property
    def clean_s(self) -> float:
        return len(self._values) * self._cfg.step_s

    def add(self, window: Window) -> None:
        if is_clean(window, self._scale.limit):
            self._values.append(window.s)

    def finish(self, duration_s: float) -> TrialOutcome:
        """`duration_s` - сколько длилась проба от `start` до `end`."""
        if not duration_s >= TRIAL_MIN_S:
            return TrialOutcome(self._scale, SHORT_TRIAL_REASON)
        if self.clean_s < self._cfg.trial_min_clean_s - 1e-9:
            return TrialOutcome(self._scale, DIRTY_TRIAL_REASON)
        candidates = [_percentile_z(self._scale, self._values, self._cfg)]
        if self._scale.task_z_hi is not None:
            candidates.append(self._scale.task_z_hi)
        return TrialOutcome(replace(self._scale, z_hi=_upper(candidates, self._cfg)), None)


@dataclass(frozen=True)
class GameValue:
    value: float | None  # None - чистых окон ещё не было
    artifact: bool


class GameMeter:
    """Значение в игре: экспоненциальное сглаживание; артефактное окно значение не меняет."""

    def __init__(self, scale: PersonalScale, cfg: EegScaleConfig) -> None:
        self.scale = scale  # заменяется после пробы, сглаженное значение сохраняется
        self._alpha = 1.0 if cfg.ema_tau_s == 0 else 1.0 - math.exp(-cfg.step_s / cfg.ema_tau_s)
        self._value: float | None = None

    def push(self, window: Window) -> GameValue:
        """Очередное игровое окно (раз в `step_s`)."""
        if not is_clean(window, self.scale.limit):
            return GameValue(self._value, True)
        level = self.scale.level(window.s)
        if self._value is None:
            self._value = level
        else:
            self._value += self._alpha * (level - self._value)
        return GameValue(self._value, False)


@dataclass(frozen=True)
class CalibrationOutcome:
    """Итог шага `blocks`: приём и шкала (основная, запасная или никакой)."""

    evaluation: BlockEvaluation
    scale: PersonalScale | None

    @property
    def passed(self) -> bool:
        return self.evaluation.passed and self.scale is not None and self.scale.focused

    @property
    def fallback(self) -> bool:
        """Задача не прошла, но есть запасная шкала (`calibration.fallback`)."""
        return not self.passed and self.scale is not None


def calibrate_blocks(
    raw_uv: NDArray[np.float64],
    fs: float,
    task: EegTask,
    blocks_cfg: EegBlocksConfig,
    scale_cfg: EegScaleConfig,
) -> CalibrationOutcome:
    """Весь расчёт по записи (n, 4) в мкВ, начатой вместе с шагом `blocks`."""
    raw = np.asarray(raw_uv, dtype=np.float64)
    schedule = BlockSchedule(fs, blocks_cfg.skip_s)
    filtered = BandFilter(fs, blocks_cfg).push(raw)
    short = block_windows(
        raw, filtered, schedule, blocks_cfg, blocks_cfg.window_s, blocks_cfg.window_s
    )
    evaluation = evaluate_blocks(short, task, blocks_cfg)
    limit = evaluation.limit
    if limit is None or not (evaluation.passed or evaluation.fallback_possible):
        return CalibrationOutcome(evaluation, None)
    game = block_windows(raw, filtered, schedule, blocks_cfg, scale_cfg.window_s, scale_cfg.step_s)
    clean: dict[str, list[float]] = {"rest": [], "task": []}
    for phase, block in zip(BLOCKS, game, strict=True):
        clean[phase].extend(w.s for w in block if is_clean(w, limit))
    if evaluation.passed:
        scale = build_scale(clean["rest"], clean["task"], evaluation.k, limit, scale_cfg)
        if scale is not None:
            return CalibrationOutcome(evaluation, scale)
        # окна 1 с прошли, а игровых чистых не набралось: артефакты разбросаны по блокам
        evaluation = replace(evaluation, failure="noise")
    if not evaluation.fallback_possible:
        return CalibrationOutcome(evaluation, None)
    return CalibrationOutcome(evaluation, build_scale(clean["rest"], None, -1, limit, scale_cfg))
