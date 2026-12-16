"""Один канал ЭЭГ: окно O1 и O2, калибровка по глазам и значение в игре.

Расчёты - в `eyes`, здесь только состояние. Калибровка идёт по числу отсчётов; потерянные отсчёты
канал отдаёт через `gap` как пустые, так что число отсчётов идёт вровень с часами. Это игровое
правило, а не медицинское измерение. Не потокобезопасен: вызывающий сериализует доступ.
"""

from __future__ import annotations

import logging
import math
from collections import deque
from dataclasses import dataclass, field

import numpy as np
from numpy.typing import NDArray

from neurotlon_contracts.eeg_blocks import BLOCKS

from ..source import CalibrationProgress, Clock, Reading
from .dip import FALL_PER_S, MIN_EVENT_S, DipGuard
from .eyes import (
    FAILURE_REASONS,
    LOST_DATA_REASON,
    LOST_SHARE_TO_BLAME,
    BandFilter,
    BlockSchedule,
    Evaluation,
    EyesConfig,
    EyesGate,
    EyesScale,
    Window,
    check_sampling_rate,
    evaluate,
    window_features,
)
from .frontal import BurstCheck, FrontalBurst
from .reaction import CeilingRelease, ScaleConfig
from .trace import TraceRow, TraceSink

log = logging.getLogger(__name__)

CHANNELS = 2  # O1, O2
MAX_PENDING_MARKS = 64


@dataclass(frozen=True)
class EegMark:
    """Отметка для записи сигналов: границы блоков и числа калибровки."""

    name: str
    t: float
    label: str = ""
    status: str = ""
    reason: str = ""
    numbers: dict[str, float] = field(default_factory=dict)


@dataclass
class _Run:
    schedule: BlockSchedule
    seen_n: int = 0
    lost_n: int = 0
    blocks: list[list[Window]] = field(default_factory=lambda: [[] for _ in BLOCKS])


def _block_label(index: int) -> str:
    """Имя блока по номеру с 0: open1, closed2, open3, closed4."""
    return f"{BLOCKS[index]}{index + 1}"


def _finite(**numbers: float) -> dict[str, float]:
    return {name: float(value) for name, value in numbers.items() if math.isfinite(value)}


class EegProcessor:
    def __init__(
        self,
        cfg: EyesConfig,
        fs: float,
        clock: Clock,
        trace: TraceSink | None = None,
        scale_cfg: ScaleConfig | None = None,
    ) -> None:
        self.cfg = cfg
        self.scale_cfg = ScaleConfig() if scale_cfg is None else scale_cfg
        self._ceiling: CeilingRelease | None = None
        self._clock = clock
        self._trace = trace
        self._gate = EyesGate(cfg.closed_at, cfg.open_at)
        self._marks: deque[EegMark] = deque(maxlen=MAX_PENDING_MARKS)
        self._scale: EyesScale | None = None
        self._run: _Run | None = None
        self._status: CalibrationProgress | None = None
        self._values: deque[float] = deque(maxlen=cfg.smooth_n)  # для `eyes_closed`: быстро
        self._means: deque[float] = deque(maxlen=1)  # для значения: среднее за `mean_s`
        self._value: float | None = None
        self._fall_from: float | None = None  # после удержания просадки значение падает плавно
        self._burst: bool | None = None  # лобный всплеск на этом шаге; None - лобных данных нет
        self._artifact = False
        self._filter: BandFilter | None = None
        self._raw: deque[NDArray[np.float64]] = deque()
        self._filtered: deque[NDArray[np.float64]] = deque()
        self._since_step = 0
        self._last_push: float | None = None
        self._guard: DipGuard | None = None
        self._frontal: FrontalBurst | None = None
        self._window_n = self._step_n = 1
        self.fs = 0.0
        self.set_fs(fs)

    def set_fs(self, fs: float) -> None:
        """Частота из метаданных потока; другая частота начинает окно заново. `ValueError`, если
        фильтры в неё не помещаются."""
        if fs == self.fs:
            return
        check_sampling_rate(fs, self.cfg)
        self.abort("изменилась частота дискретизации потока: повторите калибровку")
        self.fs = float(fs)
        self._window_n = round(self.cfg.window_s * fs)
        self._step_n = max(1, int(self.cfg.step_s * fs))
        self._means = deque(maxlen=self._mean_n())
        self._guard = DipGuard(self.scale_cfg, self._step_n / fs, self.cfg.open_at)
        check = BurstCheck(self.scale_cfg.burst_uv, self.scale_cfg.burst_corr)
        self._frontal = FrontalBurst(fs, check)
        self._raw = deque(maxlen=self._window_n)
        self._filtered = deque(maxlen=self._window_n)
        self._last_push = None
        self._restart_stream()

    def _mean_n(self) -> int:
        """Сколько последних значений усредняется для круга: с потолком среднее за `mean_s`; без
        него (или при `mean_s = 0`) 0, и значение считается медианой `smooth_n`, как раньше.
        `eyes_closed` в обоих случаях идёт по медиане: открытие глаз видно быстро."""
        if not self.scale_cfg.enabled or self.scale_cfg.mean_s <= 0:
            return 0
        return max(1, round(self.scale_cfg.mean_s * self.fs / self._step_n))

    # --- состояние ---
    @property
    def calibrated(self) -> bool:
        return self._scale is not None

    @property
    def focused(self) -> bool:
        """Шкала прошла приём."""
        return self._scale is not None and self._scale.accepted

    def status(self) -> CalibrationProgress | None:
        run = self._run
        if run is None:
            return self._status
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

    def reading(self) -> Reading:
        if self._scale is None:
            return Reading(0.0, False, "not_calibrated")
        if self._value is None:
            if self._artifact:
                return Reading(0.0, False, "artifact")
            return Reading(0.0, False, "stale")
        if self._artifact:
            return Reading(self._value, False, "artifact")
        return Reading(self._value, True, None, self._gate.closed)

    def export_scale(self) -> EyesScale | None:
        return self._scale

    def restore_scale(self, scale: EyesScale) -> None:
        self.reset()
        self._set_scale(scale)

    def _set_scale(self, scale: EyesScale | None) -> None:
        """Новая шкала и потолок по её силе реакции; упрощённая шкала реакции не измеряла,
        потолка у неё нет."""
        self._scale = scale
        if scale is None:
            self._ceiling = None
            return
        delta = scale.high - scale.low if scale.accepted else None
        self._ceiling = CeilingRelease(self.scale_cfg, delta)

    def drain_marks(self) -> list[EegMark]:
        out = list(self._marks)
        self._marks.clear()
        return out

    # --- калибровка ---
    def start_calibration(self) -> None:
        self.reset()
        self._run = _Run(BlockSchedule(self.fs))

    def abort(self, reason: str) -> None:
        """Прервать идущий шаг; без него ничего не делает."""
        if self._run is None:
            return
        self._run = None
        self._status = CalibrationProgress("blocks", "failed", 0.0, reason)

    def reset(self) -> None:
        self._run = None
        self._status = None
        self._scale = None
        self._ceiling = None
        self._clear_value()

    # --- поток ---
    def push(self, o_uv: NDArray[np.float64], fp_uv: NDArray[np.float64] | None = None) -> None:
        """Форма (n, 2): O1 и O2 в мкВ; `fp_uv` - Fp1 и Fp2 тех же отсчётов, если они есть в
        потоке (без них просадки альфы отличаются от открытия только выдержкой)."""
        if o_uv.ndim != 2 or o_uv.shape[1] != CHANNELS or len(o_uv) == 0:
            return
        if fp_uv is None or fp_uv.shape != o_uv.shape:
            fp_uv = np.full(o_uv.shape, np.nan)
        now = self._clock()
        if self._last_push is not None and now - self._last_push > self.cfg.gap_ms / 1000.0:
            self._restart_stream()
        self._last_push = now
        samples = np.asarray(o_uv, dtype=np.float64)
        start = 0
        while start < len(samples):
            take = min(len(samples) - start, self._step_n - self._since_step)
            run = self._run
            if run is not None:
                take = min(take, run.schedule.total_n - run.seen_n)
            chunk = samples[start : start + take]
            start += take
            end_t = now - (len(samples) - start) / self.fs  # момент последнего отсчёта куска
            if self._filter is None:
                self._filter = BandFilter(self.fs, self.cfg)
            self._filtered.extend(self._filter.push(chunk))
            self._raw.extend(chunk)
            if self._frontal is not None:
                self._frontal.push(fp_uv[start - take : start])
            self._count(chunk, end_t)
            self._since_step += take
            if self._since_step >= self._step_n:
                self._since_step = 0
                self._on_step()
            self._finish_if_due(end_t)

    def gap(self, samples: int) -> None:
        """Потерянные отсчёты: идут в счёт как не-числа (окна с ними бракуются), поэтому блоки
        и отсчёт на экране длятся по часам. Фильтр после разрыва начинается заново."""
        if samples <= 0:
            return
        self.push(np.full((samples, CHANNELS), np.nan))
        self._filter = None

    # --- внутреннее ---
    def _clear_value(self) -> None:
        self._values.clear()
        self._means.clear()
        self._value = None
        self._fall_from = None
        self._artifact = False
        self._gate.reset()
        if self._guard is not None:
            self._guard.reset()

    def _restart_stream(self) -> None:
        """Обрыв данных: окно набирается заново, пока оно неполное, значения нет (`stale`)."""
        self._filter = None
        self._raw.clear()
        self._filtered.clear()
        if self._frontal is not None:
            self._frontal.reset()
        self._since_step = 0
        self._clear_value()

    def _count(self, chunk: NDArray[np.float64], end_t: float) -> None:
        run = self._run
        if run is None:
            return
        before = run.seen_n
        run.seen_n += len(chunk)
        run.lost_n += int(np.sum(~np.isfinite(chunk[:, 0])))
        schedule = run.schedule
        for index in range(len(BLOCKS)):
            begin = index * schedule.slot_n + schedule.prep_n
            end = (index + 1) * schedule.slot_n
            for name, edge in (("block_start", begin), ("block_end", end)):
                if before < edge <= run.seen_n:
                    at = end_t - (run.seen_n - edge) / self.fs
                    self._marks.append(EegMark(name, at, _block_label(index)))

    def _on_step(self) -> None:
        if len(self._raw) < self._window_n:
            return
        window = window_features(
            np.asarray(self._raw), np.asarray(self._filtered), self.fs, self.cfg
        )
        run = self._run
        if run is not None:
            for index, block in enumerate(run.blocks):
                counted = run.schedule.counted_range(index)
                if counted.start <= run.seen_n - self._window_n and run.seen_n <= counted.stop:
                    block.append(window)
        self._burst = None if self._frontal is None else self._frontal.state()
        if self._scale is not None:
            self._update_value(self._scale, window)
        self._emit_trace(window)

    def _update_value(self, scale: EyesScale, window: Window) -> None:
        self._artifact = window.artifact is not None
        if self._artifact:
            return
        raw = scale.value(window.s)
        self._values.append(raw)
        quick = float(np.median(np.asarray(self._values)))
        personal = quick
        if self._means.maxlen:
            self._means.append(raw)
            personal = float(np.mean(np.asarray(self._means)))
        guard = self._guard
        verdict = "normal"
        if guard is not None:
            guard.watch(personal, self._burst)
            verdict = guard.judge(self._gate.closed, quick)
            self._mark_dip(guard)
        # глаза по личному значению, потолок их не трогает; просадка без всплеска их не открывает
        closed = True if verdict == "hold" else self._gate.update(quick)
        dt = self._step_n / self.fs
        ceiling = self._ceiling
        if ceiling is not None and ceiling.update(personal, closed, dt):
            self._mark_release(ceiling)
        shown = personal
        if guard is not None and math.isfinite(guard.held):
            shown = max(personal, guard.held)  # держим прежний уровень, не поднимая выше личного
        elif self._fall_from is not None:
            shown = max(personal, self._fall_from - FALL_PER_S * dt)
            self._fall_from = None if shown <= personal else shown
        self._value = shown if ceiling is None else ceiling.cap(shown)

    def _mark_dip(self, guard: DipGuard) -> None:
        end = guard.last_end
        if end is None:
            return
        if end.expired and end.frontal and self._value is not None:
            self._fall_from = self._value  # просадка затянулась: честно падаем с удержанного
        if end.duration_s < MIN_EVENT_S - 1e-9:
            return  # короткое колебание в журнал не пишем
        numbers = _finite(duration_s=end.duration_s, expired=float(end.expired))
        self._marks.append(EegMark("dip_ignored", self._clock(), numbers=numbers))
        log.info(
            "просадка альфы без лобного всплеска %.1f с: глаза считались закрытыми", end.duration_s
        )

    def _mark_release(self, ceiling: CeilingRelease) -> None:
        numbers = _finite(ceiling=ceiling.base, held_s=ceiling.held_s)
        self._marks.append(EegMark("ceiling_release", self._clock(), numbers=numbers))
        log.info(
            "потолок ЭЭГ снят: был %.2f, закрытые глаза держались %.0f с",
            ceiling.base,
            ceiling.held_s,
        )

    def _emit_trace(self, window: Window) -> None:
        if self._trace is None:
            return
        run = self._run
        label = ""
        if run is not None:
            phase = "blocks"
            pos = run.schedule.position(max(0, run.seen_n - 1))
            if pos is not None:
                kind = "prep" if pos.prep_left_s is not None else pos.phase
                label = f"{kind}{pos.segment}"
        else:
            phase = "uncalibrated" if self._scale is None else "live"
        value = math.nan if self._value is None else self._value
        valid = self._scale is not None and window.artifact is None
        self._trace.write(
            TraceRow(
                self._clock(),
                phase,
                window.s,
                value,
                self._gate.closed,
                valid,
                window.artifact or "ok",
                label,
            )
        )

    def _finish_if_due(self, now: float) -> None:
        run = self._run
        if run is None or run.seen_n < run.schedule.total_n:
            return
        self._run = None
        found = evaluate(run.blocks, self.cfg, self.scale_cfg.beta_check)
        self._set_scale(found.scale)
        self._clear_value()
        reason = None if found.failure is None else FAILURE_REASONS[found.failure]
        lost = run.lost_n / run.seen_n
        if found.failure is not None and lost >= LOST_SHARE_TO_BLAME:
            reason = LOST_DATA_REASON.format(percent=round((1.0 - lost) * 100))
        passed = found.failure is None
        self._status = CalibrationProgress(
            "blocks",
            "done" if passed else "failed",
            1.0 if passed else 0.0,
            reason,
            fallback=not passed and found.scale is not None,
            reaction=self._reaction() if passed else None,
        )
        self._mark_result(found, now, reason or "")

    def _reaction(self) -> float | None:
        """Сила реакции Δ (log10) принятой шкалы; клиенту для записи, не для показа."""
        scale = self._scale
        return scale.high - scale.low if scale is not None and scale.accepted else None

    def _mark_result(self, found: Evaluation, now: float, reason: str) -> None:
        for index, (median, clean) in enumerate(zip(found.medians, found.clean, strict=True)):
            numbers = _finite(s_med=median, clean=clean)
            self._marks.append(EegMark("block_summary", now, _block_label(index), numbers=numbers))
        scale = found.scale
        reaction = self._reaction()
        ceiling = self._ceiling
        numbers = _finite(
            auc=found.auc,
            low=math.nan if scale is None else scale.low,
            high=math.nan if scale is None else scale.high,
            reaction=math.nan if reaction is None else reaction,
            ceiling=math.nan if ceiling is None or reaction is None else ceiling.base,
            beta_rise=found.beta_rise,
        )
        self._marks.append(EegMark("blocks_result", now, reason=reason, numbers=numbers))
        # в журнале только числа, без участника
        log.info(
            "калибровка ЭЭГ: %s; AUC=%.2f; медианы s: %s; чистых окон: %s; шкала %s; "
            "реакция %s; потолок %s; бета %s",
            "принята" if found.failure is None else f"не принята: {reason}",
            found.auc,
            " ".join(f"{_block_label(i)}={v:.2f}" for i, v in enumerate(found.medians)),
            "/".join(str(n) for n in found.clean),
            "нет" if scale is None else f"{scale.low:.2f}..{scale.high:.2f}",
            "нет" if reaction is None else f"{reaction:.2f}",
            "нет" if ceiling is None or reaction is None else f"{ceiling.base:.2f}",
            "нет" if not math.isfinite(found.beta_rise) else f"{found.beta_rise:+.2f}",
        )
