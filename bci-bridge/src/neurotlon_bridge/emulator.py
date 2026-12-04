"""Эмулятор датчиков: значения задаются «нажатыми клавишами», без pygame."""

from __future__ import annotations

import math
import threading
from collections import deque
from collections.abc import Collection
from dataclasses import dataclass

from neurotlon_contracts.eeg_blocks import DotSpeed, EegTask
from neurotlon_contracts.electrodes import NO_DATA, Electrode

from .emulator_rounds import EmulatedRound, ScriptedRounds
from .processing.burst import BurstConfig, BurstDetector
from .processing.cycle import CycleTimeline, default_segments
from .processing.eeg import EegConfig
from .processing.eeg_blocks import BlockSchedule
from .processing.emg import EmgConfig
from .processing.link import LinkConfig, link_level, link_reason
from .source import (
    MAX_PENDING_BURSTS,
    MAX_PENDING_STRIKES,
    BlockRound,
    BurstEvent,
    CalibrationProgress,
    CalibrationRefused,
    CalibrationStep,
    Clock,
    LinkStatus,
    Reading,
    Segment,
    SensorState,
    StrikeEvent,
    TrialResult,
    resolve_signals,
    steps_for,
)

EEG_RATE_PER_S = 0.5
EMG_RISE_TAU_S = 0.15
# Среднее и слабое сокращение: суффикс логической клавиши -> уровень. Нарастают быстрее полного,
# иначе прирост за окно детектора мал и события нет.
EMG_PARTIAL_LEVELS: tuple[tuple[str, float], ...] = (("_mid", 0.7), ("_weak", 0.38))
EMG_PARTIAL_RISE_TAU_S = 0.05
EMG_DECAY_TAU_S = 0.25
EMG_STEP_S = 0.02  # шаг уровня для детектора резких сокращений, как шаг RMS на железе
CALIBRATION_DURATION_S: dict[CalibrationStep, float] = {
    "rest": 5.0,
    "contract": 12.0,
    "baseline": float(EegConfig().calibration_s),
    "focus": float(EegConfig().calibration_s),
}
# Прежний шаг `focus`: по сокету сервер на него отказывает, но `neurotlon-game-check` пока
# калибрует эмулятор напрямую по старому порядку. Убрать вместе с переводом проверки на `blocks`.
BASELINE_FIRST_REASON = "сначала пройдите шаг baseline: покой с открытыми глазами"
BLOCKS_FS = 1000.0  # расписание `blocks` у эмулятора с точностью до миллисекунды
NO_TRIAL_REASON = "эмулятор: шкала по пробе не уточняется"
FAIL_KEY = "calib_fail"  # клавиша: идущая калибровка завершается сбоем
CONTACT_KEY = "eeg_contact"  # клавиша: следующий набор посадки электродов
CONTACT_PRESETS: dict[str, tuple[Electrode, ...]] = {
    "good": (
        Electrode("O1", "good"),
        Electrode("O2", "good"),
        Electrode("T3", "good"),
        Electrode("T4", "good"),
    ),
    "mixed": (
        Electrode("O1", "good"),
        Electrode("O2", "unstable", "mains"),
        Electrode("T3", "good"),
        Electrode("T4", "bad", "mains"),
    ),
    "bad": (
        Electrode("O1", "unstable", "noise"),
        Electrode("O2", "bad", "mains"),
        Electrode("T3", "bad", "flat"),
        Electrode("T4", "bad", "rail"),
    ),
    "none": NO_DATA,
}
"""Состояния для проверки интерфейса без головной повязки."""


@dataclass
class _Run:
    step: CalibrationStep
    started: float
    duration_s: float  # в секундах калибровки, до умножения на скорость
    timeline: CycleTimeline | None = None
    task: EegTask = "attention"  # только `blocks`
    failed: str | None = None
    circle: EmulatedRound | None = None  # круг серии: что из него получится
    settled: bool = False


def _emulated_steps(signal: str) -> frozenset[CalibrationStep]:
    return steps_for(signal) | ({"focus"} if signal == "eeg" else set())


def _approach(value: float, target: float, dt_s: float, tau_s: float) -> float:
    return target + (value - target) * math.exp(-dt_s / tau_s)


class EmulatedSource:
    """Потокобезопасен: окно вызывает `set_keys`/`tick`, сервер — `read`."""

    def __init__(
        self,
        profile: str,
        clock: Clock,
        speed: float = 1.0,
        burst: BurstConfig | None = None,
        emg: EmgConfig | None = None,
        signals: Collection[str] | None = None,
        link: LinkConfig | None = None,
        contact: str = "good",
        rounds: tuple[float | str, ...] | None = None,
    ) -> None:
        """`rounds` - результаты кругов калибровки ЭЭГ (`emulator_rounds`). С ними эмулятор
        выглядит для клиента датчиками на связи, и калибровка проходится как настоящая."""
        if contact not in CONTACT_PRESETS:
            raise ValueError(f"unknown contact preset: {contact}")
        self._contact = contact
        self._signals = resolve_signals(profile, signals)
        self._clock = clock
        self._speed = speed
        self._lock = threading.Lock()
        self._keys: frozenset[str] = frozenset()
        self._values = {s: (0.5 if s == "eeg" else 0.0) for s in self._signals}
        self._runs: dict[str, _Run] = {}
        self._scripted = rounds is not None
        self._rounds = ScriptedRounds() if rounds is None else ScriptedRounds(rounds)
        self._emg = emg or EmgConfig()
        cfg = burst or BurstConfig()
        emg_signals = [s for s in self._signals if s != "eeg"]
        self._detectors = {s: BurstDetector(cfg, EMG_STEP_S * 1000.0) for s in emg_signals}
        self._bursts: dict[str, deque[BurstEvent]] = {
            s: deque(maxlen=MAX_PENDING_BURSTS) for s in emg_signals
        }
        self._strikes: dict[str, deque[StrikeEvent]] = {
            s: deque(maxlen=MAX_PENDING_STRIKES) for s in emg_signals
        }
        self._phase_s = 0.0  # сколько прошло от последней точки уровня
        self._link_cfg = link or LinkConfig()
        self._link: LinkStatus | None = None  # имитация помех потока ЭМГ

    def signals(self) -> tuple[str, ...]:
        return self._signals

    def set_keys(self, pressed: set[str]) -> None:
        with self._lock:
            if CONTACT_KEY in pressed and CONTACT_KEY not in self._keys:
                names = list(CONTACT_PRESETS)
                self._contact = names[(names.index(self._contact) + 1) % len(names)]
            self._keys = frozenset(pressed)
            if FAIL_KEY in self._keys:
                for run in self._runs.values():
                    if run.failed is None and self._progress(run) < 1.0:
                        run.failed = "сбой калибровки (клавиша эмулятора)"

    def set_link(self, delivery: float = 1.0, flat: bool = False) -> None:
        """Имитация помех у всех сигналов ЭМГ: доля дошедших пакетов или плоский сигнал."""
        if not 0.0 <= delivery <= 1.0:
            raise ValueError("доля дошедших пакетов: число от 0 до 1")
        with self._lock:
            quality = "flat" if flat else link_level(delivery, "ok", self._link_cfg)
            self._link = None if quality == "ok" else LinkStatus(quality, delivery)
            reason = self._blocked_reason()
            if reason is None:
                return
            for name, run in self._runs.items():
                if name != "eeg" and run.failed is None and self._progress(run) < 1.0:
                    run.failed = reason
            for name, detector in self._detectors.items():
                detector.skip(0)
                self._bursts[name].clear()
                self._strikes[name].clear()

    def _blocked_reason(self) -> str | None:
        if self._link is None or not self._link_cfg.block_on_bad:
            return None
        return link_reason(self._link)

    def link(self, signal: str) -> LinkStatus | None:
        self._check(signal)
        with self._lock:
            return None if signal == "eeg" else self._link

    def tick(self, dt_s: float) -> None:
        with self._lock:
            for name in self._signals:
                if name == "eeg":
                    direction = ("eeg_up" in self._keys) - ("eeg_down" in self._keys)
                    value = self._values[name] + direction * EEG_RATE_PER_S * dt_s
                    self._values[name] = min(1.0, max(0.0, value))
                else:
                    self._tick_emg(name, dt_s)
            self._phase_s = (self._phase_s + dt_s) % EMG_STEP_S

    def _tick_emg(self, name: str, dt_s: float) -> None:
        """Уровень за `dt_s`; детектору отдаём точки через каждые `EMG_STEP_S`, как на железе."""
        target, tau = self._emg_target(name)
        start = self._values[name]
        detector = self._detectors[name]
        now = self._clock()
        offset = EMG_STEP_S - self._phase_s  # до первой точки
        mute = self._calibrating(name) or self._blocked_reason() is not None
        while offset <= dt_s + 1e-12:
            if mute:  # во время калибровки и при негодной связи событий нет
                detector.skip(1)
                offset += EMG_STEP_S
                continue
            at = now - (dt_s - offset)
            for hit in detector.push([_approach(start, target, offset, tau)]):
                self._bursts[name].append(BurstEvent(at, hit.rise, hit.index))
            for strike in detector.take_strikes():
                self._strikes[name].append(StrikeEvent(at, strike.force, strike.burst_index))
            offset += EMG_STEP_S
        self._values[name] = _approach(start, target, dt_s, tau)

    def _emg_target(self, name: str) -> tuple[float, float]:
        """(уровень, постоянная времени) по нажатым клавишам: полное, среднее, слабое, покой."""
        if name in self._keys:
            return 1.0, EMG_RISE_TAU_S
        for suffix, level in EMG_PARTIAL_LEVELS:
            if name + suffix in self._keys:
                rising = level > self._values[name]
                return level, EMG_PARTIAL_RISE_TAU_S if rising else EMG_DECAY_TAU_S
        return 0.0, EMG_DECAY_TAU_S

    def set_contact(self, preset: str) -> None:
        with self._lock:
            self._contact = preset

    def electrodes(self) -> tuple[Electrode, ...] | None:
        if "eeg" not in self._signals:
            return None
        with self._lock:
            return CONTACT_PRESETS[self._contact]

    def drain_strikes(self, signal: str) -> list[StrikeEvent]:
        self._check(signal)
        with self._lock:
            queue = self._strikes.get(signal)
            if queue is None:
                return []
            out = list(queue)
            queue.clear()
            return out

    def drain_bursts(self, signal: str) -> list[BurstEvent]:
        self._check(signal)
        with self._lock:
            queue = self._bursts.get(signal)
            if queue is None:
                return []
            out = list(queue)
            queue.clear()
            return out

    def read(self, now_ms: int) -> dict[str, Reading]:
        with self._lock:
            out: dict[str, Reading] = {}
            for name in self._signals:
                value = min(1.0, max(0.0, self._values[name]))
                if name == "eeg" and "eeg_artifact" in self._keys:
                    out[name] = Reading(value, False, "artifact")
                elif name != "eeg" and self._blocked_reason() is not None:
                    flat = self._link is not None and self._link.quality == "flat"
                    out[name] = Reading(0.0, False, "no_contact" if flat else "artifact")
                else:
                    out[name] = Reading(value)
            return out

    def state(self, signal: str) -> SensorState:
        self._check(signal)
        return "connected" if self._scripted else "emulated"

    def battery(self, signal: str) -> int | None:
        self._check(signal)
        return None

    def start_calibration(
        self,
        signal: str,
        step: CalibrationStep,
        segments: tuple[Segment, ...] | None = None,
        duration_s: float | None = None,
    ) -> None:
        self._check(signal)
        timeline: CycleTimeline | None = None
        if step == "cycle":
            cfg = self._emg
            default = default_segments(cfg.cycle_tense_s, cfg.cycle_relax_s, cfg.cycle_repeats)
            timeline = CycleTimeline(segments or default)
            duration = timeline.total_s
        elif step == "blocks":
            duration = BlockSchedule(BLOCKS_FS).total_n / BLOCKS_FS
        elif step in ("baseline", "focus") and duration_s is not None:
            duration = duration_s
        else:
            duration = CALIBRATION_DURATION_S[step]
        with self._lock:
            reason = self._blocked_reason() if signal != "eeg" else None
            if reason is not None:
                raise CalibrationRefused(reason)
            if step == "focus" and signal == "eeg" and not self._baseline_passed():
                raise CalibrationRefused(BASELINE_FIRST_REASON)
            self._runs[signal] = _Run(step, self._clock(), duration, timeline)
            detector = self._detectors.get(signal)
            if detector is not None:  # незакрытое окно силы калибровка отменяет
                detector.cancel_strike()
                self._strikes[signal].clear()

    def _baseline_passed(self) -> bool:
        """`focus` уже шёл (значит, `baseline` был) или последний `baseline` успешен."""
        run = self._runs.get("eeg")
        if run is None:
            return False
        if run.step == "focus":
            return True
        return run.step == "baseline" and run.failed is None and self._progress(run) >= 1.0

    def start_blocks(
        self,
        task: EegTask,
        dot_speed: DotSpeed | float | None = None,
        round_: BlockRound | None = None,
    ) -> None:
        with self._lock:
            self._settle_round()
            if round_ is None:
                self._rounds.forget_candidate()
        self.start_calibration("eeg", "blocks")
        with self._lock:
            run = self._runs["eeg"]
            run.task = task
            if round_ is not None:
                run.circle = self._rounds.plan(round_)

    def _settle_round(self) -> None:
        """Учесть в серии дошедший до конца круг. Вызывать под замком."""
        run = self._runs.get("eeg")
        if run is None or run.circle is None or run.settled or not self._finished(run):
            return
        run.settled = True
        self._rounds.settle(run.circle)

    def _finished(self, run: _Run) -> bool:
        return run.failed is None and self._progress(run) >= 1.0

    def start_trial(self) -> None:
        """Значения эмулятора шкалы не имеют: проба ничего не меняет."""

    def end_trial(self) -> TrialResult:
        return TrialResult(False, NO_TRIAL_REASON)

    def cancel_trial(self) -> None:
        """Как `start_trial`."""

    def eeg_task(self) -> EegTask | None:
        """Задача пройденного шага `blocks`: по ней игру проверяют без датчиков."""
        with self._lock:
            run = self._runs.get("eeg")
            if run is None or run.step != "blocks" or not self._finished(run):
                return None
            return run.task

    def _calibrating(self, signal: str) -> bool:
        run = self._runs.get(signal)
        return (
            run is not None
            and run.failed is None
            and run.step in _emulated_steps(signal)
            and self._progress(run) < 1.0
        )

    def _progress(self, run: _Run) -> float:
        return self._elapsed_s(run) / run.duration_s

    def _elapsed_s(self, run: _Run) -> float:
        return (self._clock() - run.started) * self._speed

    def calibration_status(self, signal: str) -> CalibrationProgress | None:
        self._check(signal)
        with self._lock:
            run = self._runs.get(signal)
            if run is None:
                return None
            step = run.step
            if step not in _emulated_steps(signal):
                reason = f"шаг {step} не подходит для {signal}"
                return CalibrationProgress(step, "failed", 0.0, reason)
            if run.failed is not None:
                return CalibrationProgress(step, "failed", 0.0, run.failed)
            progress = self._progress(run)
            if progress >= 1.0:
                if run.circle is None:
                    return CalibrationProgress(step, "done", 1.0)
                return self._round_result(run.circle)
            if step == "blocks":
                return self._blocks_progress(run, max(0.0, progress))
            if run.timeline is None:
                return CalibrationProgress(step, "running", max(0.0, progress))
            pos = run.timeline.at(max(0.0, self._elapsed_s(run)))
            return CalibrationProgress(
                step, "running", max(0.0, progress), None, pos.segment, pos.phase, pos.phase_left_s
            )

    def _round_result(self, circle: EmulatedRound) -> CalibrationProgress:
        self._settle_round()
        done = circle.verdict == "confirmed"
        return CalibrationProgress(
            "blocks",
            "done" if done else "failed",
            1.0 if done else 0.0,
            circle.reason,
            fallback=not done,
            verdict=circle.verdict,
            verify=circle.verify,
            auc=circle.auc,
            pooled_auc=circle.pooled_auc,
        )

    def _blocks_progress(self, run: _Run, progress: float) -> CalibrationProgress:
        schedule = BlockSchedule(BLOCKS_FS)
        index = max(0, int(self._elapsed_s(run) * BLOCKS_FS))
        pos = schedule.position(min(index, schedule.total_n - 1))
        assert pos is not None
        return CalibrationProgress(
            "blocks",
            "running",
            progress,
            None,
            pos.segment,
            pos.phase,
            pos.phase_left_s,
            pos.prep_left_s,
        )

    def is_calibrated(self, signal: str) -> bool:
        """Обычному эмулятору калибровка не нужна; с кругами - как у датчиков."""
        self._check(signal)
        with self._lock:
            run = self._runs.get(signal)
            return self._scripted and run is not None and self._finished(run)

    def is_focused(self, signal: str) -> bool:
        self._check(signal)
        with self._lock:
            run = self._runs.get(signal)
            if not self._scripted or run is None or run.step != "blocks":
                return False
            return self._finished(run) and (run.circle is None or run.circle.verdict == "confirmed")

    def reset(self) -> None:
        with self._lock:
            self._rounds.clear()
            self._runs.clear()
            for detector in self._detectors.values():
                detector.reset()
            for queue in self._bursts.values():
                queue.clear()
            for strikes in self._strikes.values():
                strikes.clear()

    def _check(self, signal: str) -> None:
        if signal not in self._signals:
            raise ValueError(f"unknown signal: {signal}")
