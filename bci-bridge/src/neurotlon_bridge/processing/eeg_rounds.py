"""Круги калибровки ЭЭГ: накопление пар блоков между кругами и приём проверочного круга.

Протокол: `shared/bridge-protocol.md`, «Круги калибровки». Круг - один шаг `blocks`. Обычный
круг, прошедший приём, становится кандидатом; проверочный подтверждает его, если обе его пары
идут в ту же сторону и по всем четырём парам вместе покой и задача различаются. Тогда шкала
строится по обоим кругам. Пока подтверждения нет, действует запасная шкала по покою всех кругов,
где он годен. Сколько кругов делать и с какой скоростью точки, решает клиент.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from numpy.typing import NDArray

from neurotlon_contracts.eeg_blocks import BLOCKS, EegTask, RoundVerdict

from .eeg_blocks import (
    FAILURE_REASONS,
    LOST_DATA_REASON,
    LOST_SHARE_TO_BLAME,
    BandFilter,
    BlockEvaluation,
    BlockSchedule,
    EegBlocksConfig,
    Window,
    auc,
    block_windows,
    emg_limit,
    evaluate_blocks,
    is_clean,
)
from .eeg_scale import EegScaleConfig, PersonalScale, build_scale

CANDIDATE_REASON = "круг пройден: нужен проверочный"
UNCONFIRMED_REASON = (
    "проверочный круг не подтвердил различие: выполняйте задачу без пауз и повторите"
)


@dataclass(frozen=True)
class RoundSample:
    """Чистые окна одного круга: всё, что нужно для общего AUC и общей шкалы."""

    task: EegTask
    k: int  # сторона круга: -1, 1 или 0 (не определена)
    rest_s: tuple[float, ...]  # окна приёма
    task_s: tuple[float, ...]
    rest_windows: tuple[Window, ...]  # окна приёма покоя: по ним порог мышечных помех
    game_rest: tuple[float, ...]  # игровые окна: по ним шкала
    game_task: tuple[float, ...]


@dataclass
class RoundSeries:
    """Что накоплено за серию кругов одного участника."""

    candidate: RoundSample | None = None  # круг, ждущий проверочного
    rest: list[RoundSample] = field(default_factory=list)  # круги с годным покоем

    def clear(self) -> None:
        self.candidate = None
        self.rest.clear()


@dataclass(frozen=True)
class RoundPlan:
    """Какой круг серии считает движок."""

    number: int
    verify: bool
    series: RoundSeries


@dataclass(frozen=True)
class RoundOutcome:
    """Итог круга: решение, числа и действующая после него шкала (полная, запасная, никакой)."""

    evaluation: BlockEvaluation
    verdict: RoundVerdict
    verify: bool  # круг посчитан как проверочный
    auc: float | None  # круг: в сторону задачи (проверочный - в сторону кандидата)
    pooled_auc: float | None  # проверочный: по всем четырём парам
    scale: PersonalScale | None
    reason: str | None  # None - подтверждено

    @property
    def passed(self) -> bool:
        return self.verdict == "confirmed"

    @property
    def fallback(self) -> bool:
        return not self.passed and self.scale is not None


def _of_phase(blocks: tuple[tuple[Window, ...], ...], phase: str) -> list[Window]:
    return [w for name, block in zip(BLOCKS, blocks, strict=True) if name == phase for w in block]


def _measure(
    raw: NDArray[np.float64],
    fs: float,
    task: EegTask,
    direction: int | None,
    blocks_cfg: EegBlocksConfig,
    scale_cfg: EegScaleConfig,
) -> tuple[BlockEvaluation, RoundSample | None]:
    schedule = BlockSchedule(fs, blocks_cfg.skip_s)
    filtered = BandFilter(fs, blocks_cfg).push(raw)
    short = block_windows(
        raw, filtered, schedule, blocks_cfg, blocks_cfg.window_s, blocks_cfg.window_s
    )
    evaluation = evaluate_blocks(short, task, blocks_cfg, direction)
    limit = evaluation.limit
    if limit is None:
        return evaluation, None
    game = block_windows(raw, filtered, schedule, blocks_cfg, scale_cfg.window_s, scale_cfg.step_s)

    def clean(blocks: tuple[tuple[Window, ...], ...], phase: str) -> tuple[float, ...]:
        return tuple(w.s for w in _of_phase(blocks, phase) if is_clean(w, limit))

    return evaluation, RoundSample(
        task,
        evaluation.k,
        clean(short, "rest"),
        clean(short, "task"),
        tuple(w for w in _of_phase(short, "rest") if w.artifact is None),
        clean(game, "rest"),
        clean(game, "task"),
    )


def _separation(samples: tuple[RoundSample, ...], k: int) -> float | None:
    value = auc(
        [s for sample in samples for s in sample.rest_s],
        [s for sample in samples for s in sample.task_s],
        k,
    )
    return value if math.isfinite(value) else None


def _full_scale(
    samples: tuple[RoundSample, ...],
    k: int,
    blocks_cfg: EegBlocksConfig,
    scale_cfg: EegScaleConfig,
) -> PersonalScale | None:
    limit = emg_limit([w for sample in samples for w in sample.rest_windows], blocks_cfg)
    if limit is None:
        return None
    return build_scale(
        [s for sample in samples for s in sample.game_rest],
        [s for sample in samples for s in sample.game_task],
        k,
        limit,
        scale_cfg,
    )


def _spare_scale(
    series: RoundSeries, blocks_cfg: EegBlocksConfig, scale_cfg: EegScaleConfig
) -> PersonalScale | None:
    """Шкала только по покою всех кругов серии, где он годен."""
    limit = emg_limit([w for sample in series.rest for w in sample.rest_windows], blocks_cfg)
    if limit is None:
        return None
    rest = [s for sample in series.rest for s in sample.game_rest]
    return build_scale(rest, None, -1, limit, scale_cfg)


def settle_round(
    raw_uv: NDArray[np.float64],
    fs: float,
    task: EegTask,
    verify: bool,
    series: RoundSeries,
    blocks_cfg: EegBlocksConfig,
    scale_cfg: EegScaleConfig,
) -> RoundOutcome:
    """Посчитать круг по записи (n, 4) в мкВ, начатой вместе с шагом, и учесть его в серии.

    `verify` без подходящего кандидата (мост перезапускался) - обычный круг.
    """
    raw = np.asarray(raw_uv, dtype=np.float64)
    candidate = series.candidate if verify else None
    if candidate is not None and candidate.task != task:
        candidate = None
    direction = None if candidate is None else candidate.k
    evaluation, sample = _measure(raw, fs, task, direction, blocks_cfg, scale_cfg)

    measured = evaluation.failure in (None, "no_difference") and evaluation.k != 0
    own = _separation((sample,), evaluation.k) if sample is not None and measured else None
    pooled = None
    if candidate is not None and sample is not None and measured:
        pooled = _separation((candidate, sample), candidate.k)

    verdict: RoundVerdict = "weak"
    scale: PersonalScale | None = None
    reason: str | None = None
    if evaluation.failure in ("noise", "muscle"):
        verdict, reason = "disturbed", FAILURE_REASONS[evaluation.failure]
    elif evaluation.failure is None and sample is not None:
        if candidate is None:
            if _full_scale((sample,), sample.k, blocks_cfg, scale_cfg) is not None:
                verdict, reason = "candidate", CANDIDATE_REASON
        elif pooled is not None and pooled >= blocks_cfg.auc_min:
            scale = _full_scale((candidate, sample), candidate.k, blocks_cfg, scale_cfg)
            if scale is not None:
                verdict = "confirmed"
        if verdict == "weak" and scale is None and (candidate is None or pooled is None):
            # окна приёма прошли, а игровых чистых не набралось: артефакты разбросаны по блокам
            verdict, reason = "disturbed", FAILURE_REASONS["noise"]
    if verdict == "weak":
        reason = UNCONFIRMED_REASON if candidate is not None else FAILURE_REASONS["no_difference"]

    missing = float(np.mean(~np.isfinite(raw[:, 0]))) if len(raw) else 0.0
    if verdict in ("weak", "disturbed") and missing >= LOST_SHARE_TO_BLAME:
        verdict, reason = "link", LOST_DATA_REASON.format(percent=round((1.0 - missing) * 100))

    if sample is not None and evaluation.fallback_possible:
        series.rest.append(sample)
    if verdict == "candidate":
        series.candidate = sample
    elif verdict != "link":
        series.candidate = None
    if verdict != "confirmed":
        scale = _spare_scale(series, blocks_cfg, scale_cfg)
    return RoundOutcome(evaluation, verdict, candidate is not None, own, pooled, scale, reason)
