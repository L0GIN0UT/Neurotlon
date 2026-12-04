"""Движок ЭЭГ `alpha`: альфа-ритм на O1 и O2 и калибровка блоками (без библиотеки Emotions).

Держит два кольцевых буфера игрового окна: все четыре сырых канала (индекс мышечных помех) и
O1, O2 после полосового фильтра и режекции сети (сигнал `s`). Раз в `step_s` по ним считается
окно (`eeg_blocks`), из окон складываются калибровка, значение в игре и проба (`eeg_scale`).

Калибровка идёт по числу отсчётов; потерянные отсчёты канал отдаёт через `gap` как пустые, так что
число отсчётов идёт вровень с часами. Шаг `blocks` копит всю запись и разбирает её целиком.
Прежний `baseline` (устаревший): все его окна - покой, направление «альфа падает»,
шкала без задачи.

Это игровое правило, а не медицинское измерение. Расчёты - в чистых модулях, класс `AlphaEngine`
только держит состояние.
"""

from __future__ import annotations

import logging
import math
from collections import deque
from dataclasses import dataclass, field, replace

import numpy as np
from numpy.typing import NDArray

from neurotlon_contracts.eeg_blocks import BLOCKS, EegTask

from ..source import (
    NO_BLOCK_SCALE_REASON,
    NO_TRIAL_START_REASON,
    CalibrationProgress,
    Clock,
    TrialResult,
)
from .eeg import EegCalibration, EegMark, EegResult, ZHiSource, calibration_problem
from .eeg_blocks import (
    CHANNELS,
    FAILURE_REASONS,
    LOST_DATA_REASON,
    LOST_SHARE_TO_BLAME,
    BandFilter,
    BlockEvaluation,
    BlockSchedule,
    EegBlocksConfig,
    EmgLimit,
    Window,
    check_sampling_rate,
    emg_limit,
    is_clean,
    window_features,
)
from .eeg_rounds import RoundOutcome, RoundPlan, settle_round
from .eeg_scale import (
    CalibrationOutcome,
    EegScaleConfig,
    GameMeter,
    GameValue,
    PersonalScale,
    TrialCollector,
    build_scale,
    calibrate_blocks,
)
from .trace import TraceRow, TraceSink

log = logging.getLogger(__name__)

VOLTS_TO_MICROVOLTS = 1e6

BASELINE_FAILURE = (
    "мало чистого сигнала для калибровки: {clean} окон из {need}. "
    "Расслабьтесь, смотрите на точку, повторите калибровку"
)


@dataclass(frozen=True)
class AlphaConfig:
    """Параметры раздела `[alpha]` файла `bridge.toml`.

    Фильтры и окна приёма - в `[eeg_blocks]`, игровое окно и шкала - в `[eeg_scale]`.
    """

    gap_ms: float = 300.0  # обрыв данных: поток начинается заново

    def __post_init__(self) -> None:
        if not (math.isfinite(self.gap_ms) and self.gap_ms >= 0):
            raise ValueError("gap_ms не может быть отрицательным")


@dataclass
class _Baseline:
    target_n: int
    seen_n: int = 0
    windows: list[Window] = field(default_factory=list)


@dataclass
class _Blocks:
    task: EegTask
    schedule: BlockSchedule
    seen_n: int = 0
    chunks: list[NDArray[np.float64]] = field(default_factory=list)  # сырые (n, 4), мкВ
    plan: RoundPlan | None = None  # круг серии


@dataclass(frozen=True)
class _Trial:
    started: float
    collector: TrialCollector


def _finite(**numbers: float) -> dict[str, float]:
    return {name: float(value) for name, value in numbers.items() if math.isfinite(value)}


def _round_numbers(plan: RoundPlan | None, verify: bool | None = None) -> dict[str, float]:
    """Номер круга и его тип для записи; без серии пусто."""
    if plan is None:
        return {}
    return {"round": float(plan.number), "verify": float(plan.verify if verify is None else verify)}


def _block_label(index: int) -> str:
    """Имя блока по номеру с 0: rest1, task2, rest3, task4."""
    return f"{BLOCKS[index]}{index + 1}"


class AlphaEngine:
    """Один поток ЭЭГ. Не потокобезопасен: вызывающий сериализует доступ (как `Pyem`)."""

    def __init__(
        self,
        cfg: AlphaConfig,
        fs: float,
        clock: Clock,
        trace: TraceSink | None = None,
        *,
        blocks: EegBlocksConfig | None = None,
        scale: EegScaleConfig | None = None,
    ) -> None:
        self._blocks_cfg = blocks or EegBlocksConfig()
        self._scale_cfg = scale or EegScaleConfig()
        check_sampling_rate(fs, self._blocks_cfg)
        self._fs = float(fs)
        self._clock = clock
        self._trace = trace
        self._window_n = round(self._scale_cfg.window_s * self._fs)
        self._step_n = max(1, round(self._scale_cfg.step_s * self._fs))
        self._gap_s = cfg.gap_ms / 1000.0
        self._raw: deque[NDArray[np.float64]] = deque(maxlen=self._window_n)
        self._filtered: deque[NDArray[np.float64]] = deque(maxlen=self._window_n)
        self._filter: BandFilter | None = None
        self._since_step = 0
        self._last_push: float | None = None
        self._marks: list[EegMark] = []
        # состояние калибровки; сбрасывает `_clear`
        self._run: _Baseline | _Blocks | None = None
        self._values: EegCalibration | None = None
        self._meter: GameMeter | None = None
        self._latest: GameValue | None = None
        self._failure: str | None = None
        self._blocks_result: CalibrationProgress | None = None
        self._trial: _Trial | None = None

    # --- состояние ---

    @property
    def calibrated(self) -> bool:
        return self._values is not None

    @property
    def progress(self) -> float:
        run = self._run
        if isinstance(run, _Baseline):
            return min(1.0, run.seen_n / run.target_n)
        if isinstance(run, _Blocks):
            return run.schedule.progress(run.seen_n)
        return 1.0 if self.calibrated else 0.0

    @property
    def failure(self) -> str | None:
        """Причина провала `baseline`."""
        return self._failure

    def result(self) -> EegResult:
        latest = self._latest
        if self._values is None or latest is None:
            return EegResult(0.0, False, False)
        return EegResult(latest.value or 0.0, True, latest.artifact)

    # --- калибровка ---

    def start_calibration(self, duration_s: float) -> None:
        """Прежний `baseline`."""
        self._clear()
        self._run = _Baseline(max(1, round(duration_s * self._fs)))

    def start_blocks(self, task: EegTask, plan: RoundPlan | None = None) -> None:
        self._clear()
        self._run = _Blocks(task, BlockSchedule(self._fs, self._blocks_cfg.skip_s), plan=plan)

    def blocks_status(self) -> CalibrationProgress:
        run = self._run
        if isinstance(run, _Blocks):
            pos = run.schedule.position(min(run.seen_n, run.schedule.total_n - 1))
            assert pos is not None
            return CalibrationProgress(
                "blocks",
                "running",
                run.schedule.progress(run.seen_n),
                None,
                pos.segment,
                pos.phase,
                pos.phase_left_s,
                pos.prep_left_s,
            )
        assert self._blocks_result is not None, "шаг blocks не запускался"
        return self._blocks_result

    def export_bounds(self) -> EegCalibration | None:
        return self._values

    def restore_bounds(self, bounds: EegCalibration) -> None:
        problem = calibration_problem(bounds)
        if problem is not None:
            raise ValueError(f"шкала ЭЭГ: {problem}")
        self._clear()
        self._apply(bounds)

    def drain_marks(self) -> list[EegMark]:
        out, self._marks = self._marks, []
        return out

    # --- проба ---

    def start_trial(self) -> None:
        self._trial = None
        if self._meter is None or self._values is None or self._values.task is None:
            return  # шкалы по блокам нет: уточнять нечего
        now = self._clock()
        self._trial = _Trial(now, TrialCollector(self._meter.scale, self._scale_cfg))
        self._marks.append(EegMark("trial_start", now))

    def end_trial(self) -> TrialResult:
        trial, self._trial = self._trial, None
        values, meter = self._values, self._meter
        if values is None or meter is None or values.task is None:
            return TrialResult(False, NO_BLOCK_SCALE_REASON)
        if trial is None:
            return TrialResult(False, NO_TRIAL_START_REASON)
        now = self._clock()
        duration = now - trial.started
        outcome = trial.collector.finish(duration)
        if outcome.applied:
            meter.scale = outcome.scale
            self._values = replace(values, z_hi=outcome.scale.z_hi, z_hi_source="trial")
        status = "applied" if outcome.applied else "kept"
        numbers = _finite(
            duration_s=duration, clean_s=trial.collector.clean_s, z_hi=meter.scale.z_hi
        )
        self._marks.append(
            EegMark("trial_end", now, status=status, reason=outcome.reason or "", numbers=numbers)
        )
        log.info(
            "проба ЭЭГ: %s%s; длилась %.0f с, без помех %.0f с, верх шкалы %.2f",
            "шкала уточнена" if outcome.applied else "шкала прежняя: ",
            outcome.reason or "",
            duration,
            trial.collector.clean_s,
            meter.scale.z_hi,
        )
        return TrialResult(outcome.applied, outcome.reason)

    def cancel_trial(self) -> None:
        if self._trial is not None:
            self._trial = None
            self._marks.append(EegMark("trial_cancel", self._clock()))

    # --- поток ---

    def push(self, volts: NDArray[np.float64]) -> None:
        """Форма (n, 4), столбцы O1, O2, T3, T4, вольты."""
        if len(volts) == 0 or volts.ndim != 2 or volts.shape[1] != CHANNELS:
            return
        now = self._clock()
        if self._last_push is not None and now - self._last_push > self._gap_s:
            self._restart_stream()
        self._last_push = now
        samples = np.asarray(volts, dtype=np.float64) * VOLTS_TO_MICROVOLTS
        start = 0
        while start < len(samples):
            take = min(len(samples) - start, self._step_n - self._since_step)
            run = self._run
            if isinstance(run, _Blocks):
                take = min(take, run.schedule.total_n - run.seen_n)
            chunk = samples[start : start + take]
            start += take
            end_t = now - (len(samples) - start) / self._fs  # момент последнего отсчёта куска
            if self._filter is None:
                self._filter = BandFilter(self._fs, self._blocks_cfg)
            self._filtered.extend(self._filter.push(chunk))
            self._raw.extend(chunk)
            self._count(chunk, end_t)
            self._since_step += take
            if self._since_step >= self._step_n:
                self._since_step = 0
                self._on_step()
            self._finish_if_due(end_t)

    def gap(self, samples: int) -> None:
        """Потерянные отсчёты: идут в счёт как не-числа (окна с ними бракуются как `invalid`),
        поэтому блоки и отсчёт на экране длятся по часам. Фильтр после разрыва начинается
        заново, чтобы скачок через разрыв не звенел в следующих окнах."""
        if samples <= 0:
            return
        self.push(np.full((samples, CHANNELS), np.nan))
        self._filter = None

    def close(self) -> None:
        """Нативных ресурсов нет."""

    # --- внутреннее ---

    def _clear(self) -> None:
        self._run = None
        self._values = None
        self._meter = None
        self._latest = None
        self._failure = None
        self._blocks_result = None
        self._trial = None

    def _restart_stream(self) -> None:
        """Обрыв данных: окно набирается заново, пока оно неполное, значения нет (`stale`)."""
        self._filter = None
        self._raw.clear()
        self._filtered.clear()
        self._since_step = 0
        self._latest = None

    def _count(self, chunk: NDArray[np.float64], end_t: float) -> None:
        """Учесть отсчёты идущей калибровки и отметить начала и концы блоков."""
        run = self._run
        if isinstance(run, _Baseline):
            run.seen_n += len(chunk)
        elif isinstance(run, _Blocks):
            before = run.seen_n
            run.seen_n += len(chunk)
            run.chunks.append(chunk)
            schedule = run.schedule
            for index in range(len(BLOCKS)):
                begin = index * schedule.slot_n + schedule.prep_n
                end = (index + 1) * schedule.slot_n
                for name, edge in (("block_start", begin), ("block_end", end)):
                    if before < edge <= run.seen_n:
                        at = end_t - (run.seen_n - edge) / self._fs
                        numbers = _round_numbers(run.plan)
                        mark = EegMark(name, at, _block_label(index), numbers=numbers)
                        self._marks.append(mark)

    def _on_step(self) -> None:
        if len(self._raw) < self._window_n:
            return
        window = window_features(
            np.asarray(self._raw), np.asarray(self._filtered), self._fs, self._blocks_cfg
        )
        if isinstance(self._run, _Baseline):
            self._run.windows.append(window)
        if self._meter is not None:
            self._latest = self._meter.push(window)
        if self._trial is not None:
            self._trial.collector.add(window)
        self._emit_trace(window)

    def _emit_trace(self, window: Window) -> None:
        if self._trace is None:
            return
        meter = self._meter
        reason: str = window.artifact or "ok"
        z = value = math.nan
        if meter is not None:
            if reason == "ok" and not is_clean(window, meter.scale.limit):
                reason = "muscle"
            z = meter.scale.z(window.s)
            if self._latest is not None and self._latest.value is not None:
                value = self._latest.value
        run = self._run
        label = "trial" if self._trial is not None else ""
        if isinstance(run, _Blocks):
            phase = "blocks"
            pos = run.schedule.position(max(0, run.seen_n - 1))
            if pos is not None:
                kind = "prep" if pos.prep_left_s is not None else pos.phase
                label = f"{kind}{pos.segment}"
        elif run is not None:
            phase = "baseline"
        else:
            phase = "uncalibrated" if meter is None else "live"
        valid = meter is not None and reason == "ok"
        self._trace.write(
            TraceRow(self._clock(), phase, window.s, window.emg, z, value, valid, reason, label)
        )

    def _finish_if_due(self, now: float) -> None:
        run = self._run
        if isinstance(run, _Baseline) and run.seen_n >= run.target_n:
            self._run = None
            self._finish_baseline(run)
        elif isinstance(run, _Blocks) and run.seen_n >= run.schedule.total_n:
            self._run = None
            self._finish_blocks(run, now)

    def _apply(self, values: EegCalibration) -> None:
        limit = EmgLimit(values.emg_med, values.emg_sd, self._blocks_cfg.emg_sigma_k)
        scale = PersonalScale(
            values.k, values.m_rest, values.sd_rest, values.z_hi, values.z_b_p90, limit
        )
        self._values = values
        self._meter = GameMeter(scale, self._scale_cfg)
        self._latest = None

    def _adopt(
        self, scale: PersonalScale, task: EegTask | None, source: ZHiSource, auc: float | None
    ) -> None:
        self._apply(
            EegCalibration(
                task,
                scale.k,
                scale.rest_median,
                scale.rest_sigma,
                scale.limit.median,
                scale.limit.spread,
                scale.task_z_hi,
                scale.z_hi,
                source,
                auc,
            )
        )

    def _finish_baseline(self, run: _Baseline) -> None:
        limit = emg_limit(run.windows, self._blocks_cfg)
        clean = [w.s for w in run.windows if limit is not None and is_clean(w, limit)]
        scale = None if limit is None else build_scale(clean, None, -1, limit, self._scale_cfg)
        if scale is None:
            self._failure = BASELINE_FAILURE.format(
                clean=len(clean), need=self._scale_cfg.min_rest_windows
            )
        else:
            self._adopt(scale, None, "default", None)
        log.info(
            "калибровка ЭЭГ (прежний baseline): %s; чистых окон %d из %d",
            "принята" if scale is not None else "не принята",
            len(clean),
            len(run.windows),
        )

    def _finish_blocks(self, run: _Blocks, now: float) -> None:
        raw = np.concatenate(run.chunks)
        if run.plan is not None:
            self._finish_round(run.task, run.plan, raw, now)
            return
        outcome = calibrate_blocks(raw, self._fs, run.task, self._blocks_cfg, self._scale_cfg)
        evaluation = outcome.evaluation
        auc = evaluation.auc if math.isfinite(evaluation.auc) else None
        if outcome.scale is not None:
            source: ZHiSource = "task" if outcome.scale.focused else "default"
            self._adopt(outcome.scale, run.task, source, auc)
        reason = None if outcome.passed else FAILURE_REASONS[evaluation.failure or "noise"]
        lost = float(np.mean(~np.isfinite(raw[:, 0]))) if len(raw) else 0.0
        if not outcome.passed and lost >= LOST_SHARE_TO_BLAME:
            reason = LOST_DATA_REASON.format(percent=round((1.0 - lost) * 100))
        self._blocks_result = CalibrationProgress(
            "blocks",
            "done" if outcome.passed else "failed",
            1.0 if outcome.passed else 0.0,
            reason,
            fallback=outcome.fallback,
        )
        self._mark_blocks(outcome, now, reason or "")
        self._log_blocks(run.task, outcome, reason)

    def _finish_round(
        self, task: EegTask, plan: RoundPlan, raw: NDArray[np.float64], now: float
    ) -> None:
        outcome = settle_round(
            raw, self._fs, task, plan.verify, plan.series, self._blocks_cfg, self._scale_cfg
        )
        if outcome.scale is not None:
            source: ZHiSource = "task" if outcome.scale.focused else "default"
            auc = outcome.pooled_auc if outcome.passed else outcome.auc
            self._adopt(outcome.scale, task, source, auc)
        self._blocks_result = CalibrationProgress(
            "blocks",
            "done" if outcome.passed else "failed",
            1.0 if outcome.passed else 0.0,
            outcome.reason,
            fallback=outcome.fallback,
            verdict=outcome.verdict,
            verify=outcome.verify,
            auc=outcome.auc,
            pooled_auc=outcome.pooled_auc,
        )
        self._mark_round(plan, outcome, now)
        self._log_round(task, plan, outcome)

    def _mark_round(self, plan: RoundPlan, outcome: RoundOutcome, now: float) -> None:
        self._mark_summaries(outcome.evaluation, now, _round_numbers(plan, outcome.verify))
        optional = {"auc": outcome.auc, "pooled_auc": outcome.pooled_auc}
        numbers = _finite(
            k=outcome.evaluation.k,
            emg_delta=outcome.evaluation.emg_delta,
            **{name: value for name, value in optional.items() if value is not None},
            **_round_numbers(plan, outcome.verify),
        )
        mark = EegMark(
            "blocks_result",
            now,
            "verify" if outcome.verify else "search",
            outcome.verdict,
            outcome.reason or "",
            numbers,
        )
        self._marks.append(mark)

    def _log_round(self, task: EegTask, plan: RoundPlan, outcome: RoundOutcome) -> None:
        """Решение по кругу в журнал моста: только задача и числа, без участника."""
        evaluation = outcome.evaluation

        def number(value: float | None) -> str:
            return "-" if value is None else f"{value:.2f}"

        log.info(
            "калибровка ЭЭГ (%s), круг %d (%s): решение %s%s; AUC круга %s, общий AUC %s, "
            "k=%d, прирост помех %.2f; чистых окон: %s; запасная шкала: %s",
            task,
            plan.number,
            "проверочный" if outcome.verify else "обычный",
            outcome.verdict,
            f" ({outcome.reason})" if outcome.reason else "",
            number(outcome.auc),
            number(outcome.pooled_auc),
            evaluation.k,
            evaluation.emg_delta,
            "/".join(str(n) for n in evaluation.clean),
            "есть" if outcome.fallback else "нет",
        )

    def _mark_summaries(
        self, evaluation: BlockEvaluation, now: float, extra: dict[str, float]
    ) -> None:
        for index, (s_med, emg_med, clean) in enumerate(
            zip(evaluation.s_medians, evaluation.emg_medians, evaluation.clean, strict=True)
        ):
            numbers = _finite(s_med=s_med, emg_med=emg_med, clean=clean, **extra)
            self._marks.append(EegMark("block_summary", now, _block_label(index), numbers=numbers))

    def _mark_blocks(self, outcome: CalibrationOutcome, now: float, reason: str) -> None:
        evaluation = outcome.evaluation
        self._mark_summaries(evaluation, now, {})
        numbers = _finite(auc=evaluation.auc, k=evaluation.k, emg_delta=evaluation.emg_delta)
        self._marks.append(EegMark("blocks_result", now, reason=reason, numbers=numbers))

    def _log_blocks(self, task: EegTask, outcome: CalibrationOutcome, reason: str | None) -> None:
        """Краткий итог в журнал моста: только задача и числа, без участника."""
        evaluation = outcome.evaluation

        def by_block(values: tuple[float, ...]) -> str:
            return " ".join(f"{_block_label(i)}={v:.2f}" for i, v in enumerate(values))

        if reason is None:
            verdict = "принята"
        else:
            spare = "есть запасная шкала" if outcome.fallback else "шкалы нет"
            verdict = f"не принята: {reason} ({spare})"
        log.info(
            "калибровка ЭЭГ (%s): %s; AUC=%.2f, k=%d, прирост помех %.2f; медианы s: %s; "
            "медианы помех: %s; чистых окон: %s; верх шкалы %.2f",
            task,
            verdict,
            evaluation.auc,
            evaluation.k,
            evaluation.emg_delta,
            by_block(evaluation.s_medians),
            by_block(evaluation.emg_medians),
            "/".join(str(n) for n in evaluation.clean),
            outcome.scale.z_hi if outcome.scale is not None else math.nan,
        )
