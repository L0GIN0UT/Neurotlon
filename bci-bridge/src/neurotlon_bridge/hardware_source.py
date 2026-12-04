"""Источник сигналов от настоящих датчиков (BrainBit, Callibri) для `BridgeServer`.

Сигнал привязан к датчику по серийному номеру из `bridge.toml`. На каждый датчик свой
`SdkSensor`, свой обработчик и свой рабочий поток; состояние между каналами не делится
(в понге два Callibri работают одновременно).
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Collection

import numpy as np

from neurotlon_contracts.eeg_blocks import DotSpeed, EegTask
from neurotlon_contracts.electrodes import NO_DATA, Electrode

from .calibration_store import (
    CalibrationRecord,
    CalibrationStore,
    EegScale,
    EmgScale,
    Scale,
    Stamped,
    record_problem,
    same_scale,
)
from .config import BridgeConfig, required_devices
from .devices.base import DeviceBackend, DeviceKind
from .devices.recovery import Decision, LinkRecovery, RecoveryConfig
from .devices.sdk_sensor import Batch, SdkSensor
from .processing.alpha import AlphaEngine
from .processing.contact import ContactConfig, ContactMonitor
from .processing.eeg import EegEngine, EegProcessor
from .processing.emg import EmgProcessor
from .processing.link import (
    EEG_TITLE,
    EMG_TITLE,
    GAVE_UP_REASON,
    EegLink,
    EmgLink,
    Gap,
    LinkConfig,
    PacketMarks,
    link_reason,
)
from .processing.trace import TraceSink
from .recording import SignalRecorder
from .source import (
    EEG_STEPS,
    EMG_STEPS,
    NO_BLOCK_SCALE_REASON,
    BlockRound,
    BurstEvent,
    CalibrationProgress,
    CalibrationRefused,
    CalibrationStep,
    Clock,
    EegMethod,
    LinkQuality,
    LinkStatus,
    Reading,
    Segment,
    SensorState,
    StrikeEvent,
    TrialResult,
    resolve_signals,
)

log = logging.getLogger(__name__)


def speed_label(speed: DotSpeed | float | None) -> str:
    """Скорость точки для записи и журнала: название настройки или число; нет - пусто."""
    if speed is None:
        return ""
    return speed if isinstance(speed, str) else f"{speed:.3f}"


STALE_S = 0.5
VOLTS_TO_MICROVOLTS = 1e6
EMG_PERIOD_S = 0.02
EEG_PERIOD_S = 0.04
CLOSE_TIMEOUT_S = 30.0
STARTUP_FAST_S = 60.0  # столько после старта повторы идут без растущих пауз
RECONNECT_REASON = "Связь с датчиком прервалась: повторите калибровку"
LINK_ABORT_S = 5.0  # связь ЭЭГ плохая столько подряд - идущая калибровка прерывается
# отметки движка, к которым в записи добавляются задача и скорость точки
BLOCK_MARKS = frozenset({"block_start", "block_end", "block_summary", "blocks_result"})
WHY_TEXTS = {"silence": "нет отсчётов", "lost": "нет связи с датчиком"}


def _nothing() -> None:
    """Без действия."""


class _Channel:
    """Датчик + обработчик + рабочий поток одного сигнала."""

    kind: DeviceKind
    period_s: float

    title = ""  # имя потока в текстах волонтёру

    def __init__(
        self, name: str, sensor: SdkSensor, clock: Clock, recovery: RecoveryConfig | None = None
    ) -> None:
        self.name = name
        self.sensor = sensor
        self._clock = clock
        settings = recovery or RecoveryConfig()
        self._recovery = LinkRecovery(settings, clock)
        self._slow_pause_s = settings.slow_pause_s
        self._reconnecting = False  # мост сам переподключает датчик
        self._attempted = False  # были попытки, восстановление ещё не объявлено
        self._gave_up_noted = False
        self._was_state = sensor.state
        self._dropped = False  # датчик пропадал со связи
        self.on_change: Callable[[], None] = _nothing  # шаг мог изменить калибровку
        self.recorder: SignalRecorder | None = None  # отладочная запись, обычно нет
        self._reported: tuple[str, str] | None = None  # какой исход калибровки уже записан
        self._lock = threading.Lock()
        self._updated: float | None = None
        self._seen_reconnects = 0
        self._thread: threading.Thread | None = None
        self._running = False

    # --- потоки ---
    def start(self, threaded: bool) -> None:
        self.sensor.connect_async()
        if threaded:
            self._running = True
            self._thread = threading.Thread(target=self._loop, name=f"hw-{self.name}", daemon=True)
            self._thread.start()

    def _loop(self) -> None:
        while self._running:
            time.sleep(self.period_s)
            try:
                self.step()
            except Exception:
                log.exception("ошибка обработки сигнала %s", self.name)

    def begin_close(self) -> None:
        self._running = False
        self.sensor.begin_close()

    def close(self) -> None:
        self._running = False
        if self._thread is not None:
            self._thread.join(timeout=2)
        started = time.monotonic()
        self.sensor.close()
        self._close_processor()
        log.info("датчик %s отпущен за %.1f с", self.name, time.monotonic() - started)

    def _close_processor(self) -> None:
        """Освободить ресурсы обработчика."""

    # --- шаг обработки ---
    def step(self) -> None:
        self.sensor.poll()
        self._note_connection()
        batches = self.sensor.drain()
        now = self._clock()
        with self._lock:
            if self.sensor.reconnects != self._seen_reconnects:
                self._seen_reconnects = self.sensor.reconnects
                self._on_reconnect()
            if self.sensor.state != "connected":
                self._abort("датчик отключён")
            self._before_batches()
            for batch in batches:
                self._push(batch)
            self._tick(now)
            if batches:
                self._updated = batches[-1].t
            connected = self.sensor.state == "connected"
            if connected:
                self._reconnecting = False
            decision = self._recovery.update(
                connected, self._link_healthy(), self.sensor.silent_for(now)
            )
            seen = None if decision is None else self._status()
            if decision is not None and decision.action == "restart":
                self._on_restart()
        if self.recorder is not None:
            for batch in batches:
                self.recorder.raw(
                    self.name, self._record_hz(), batch.t, batch.data, self._record_packets(batch)
                )
            self._record_marks(self.recorder)
            self._record_outcome(self.recorder)
        if decision is not None:
            self._recover(decision, seen)
        self._note_recovery()
        self.on_change()  # вне замка: источник сам берёт замки каналов

    # --- самовосстановление ---
    def _link_healthy(self) -> bool:
        """Доставка годится; каналы с учётом пакетов переопределяют."""
        return True

    def _on_restart(self) -> None:
        """Поток перезапускается: номера пакетов начнутся заново (под замком)."""

    def _record_packets(self, batch: Batch) -> PacketMarks | None:
        return batch.packets

    def recovering(self) -> bool:
        return self._recovery.active() or self._recovery.lost or self._reconnecting

    def _with_recovery(self, status: LinkStatus) -> LinkStatus:
        """Состояние потока с учётом восстановления и отказа от попыток (под замком)."""
        gave_up = self._recovery.gave_up
        if self.recovering():
            return LinkStatus("recovering", status.delivery, gave_up)
        return LinkStatus("bad", status.delivery, True) if gave_up else status

    def _lost_link(self) -> LinkStatus | None:
        """Замечание, пока датчика нет на связи (под замком); None - замечаний нет."""
        gave_up = self._recovery.gave_up
        if self.recovering():
            return LinkStatus("recovering", None, gave_up)
        return LinkStatus("bad", None, True) if gave_up else None

    def _note_connection(self) -> None:
        """Пропажу и возвращение датчика SDK сообщает молча: они должны быть в журнале."""
        before, state = self._was_state, self.sensor.state
        self._was_state = state
        if before == "connected" and state == "disconnected":
            self._dropped = True
            log.warning(
                "датчик %s: связь с датчиком пропала (выключен, вне зоны или унесён)", self.name
            )
            if self.recorder is not None:
                self.recorder.event("recovery", self.name, status="lost")
        elif self._dropped and state == "connected":
            self._dropped = False
            log.info("датчик %s: снова на связи", self.name)

    def _status(self) -> LinkStatus | None:
        """Состояние потока под замком; None - не измеряется."""
        return None

    def _recover(self, decision: Decision, seen: LinkStatus | None) -> None:
        delivery = None if seen is None else seen.delivery
        share = "?" if delivery is None else f"{delivery:.0%}"
        what = "перезапускаем поток" if decision.action == "restart" else "переподключаем датчик"
        why = WHY_TEXTS.get(decision.why, f"доходит {share}")
        kind = "медленный повтор, " if self._recovery.exhausted else ""
        log.warning(
            "датчик %s: %s, %sпопытка %d (%s)", self.name, what, kind, decision.attempt, why
        )
        self._attempted = True
        if decision.action == "restart":
            started = self.sensor.restart_stream()
        else:
            started = self.sensor.reconnect()
            self._reconnecting = self._reconnecting or started
        if not started:
            log.warning(
                "датчик %s: попытка не началась, прошлая команда датчику ещё не завершилась",
                self.name,
            )
        if self.recorder is not None:
            numbers = {"attempt": float(decision.attempt)}
            if delivery is not None:
                numbers["delivery"] = delivery
            self.recorder.event(
                "recovery", self.name, status=decision.action, reason=decision.why, numbers=numbers
            )

    def _note_recovery(self) -> None:
        """Конец восстановления и отказ от попыток: один раз в журнал и в запись."""
        status = ""
        if self._attempted and self._recovery.flowing and not self.recovering():
            self._attempted = False
            status = "recovered"
            log.info("датчик %s: связь восстановлена", self.name)
        if self._recovery.exhausted and not self._gave_up_noted:
            status = "gave_up"
            log.error(
                "датчик %s: %s (попыток: %d); дальше переподключаем раз в %.0f с",
                self.name,
                GAVE_UP_REASON,
                self._recovery.attempts,
                self._slow_pause_s,
            )
        self._gave_up_noted = self._recovery.exhausted
        if status and self.recorder is not None:
            self.recorder.event(
                "recovery",
                self.name,
                status=status,
                numbers={"attempt": float(self._recovery.attempts)},
            )

    def record_start(self, step: CalibrationStep) -> None:
        if self.recorder is not None:
            self._reported = (step, "running")
            task, dot_speed = self._task_info(step)
            self.recorder.event(
                "calibration_start", self.name, step=step, task=task, dot_speed=dot_speed
            )

    def _record_outcome(self, recorder: SignalRecorder) -> None:
        """Конец шага калибровки: итог и числа, один раз."""
        status = self.calibration_status()
        if status is None or status.status == "running":
            return
        if (status.step, status.status) == self._reported:
            return
        self._reported = (status.step, status.status)
        task, dot_speed = self._task_info(status.step)
        recorder.event(
            "calibration_end",
            self.name,
            step=status.step,
            status=status.status,
            reason=status.reason or "",
            label="fallback" if status.fallback else "",
            numbers=self.calibration_numbers(),
            task=task,
            dot_speed=dot_speed,
        )

    def _record_marks(self, recorder: SignalRecorder) -> None:
        """Отметки обработчика (блоки, проба); у ЭМГ их нет."""

    def _task_info(self, step: CalibrationStep) -> tuple[str, str]:
        """Задача и скорость точки шага для записи; пусто, если у шага их нет."""
        return "", ""

    def calibration_numbers(self) -> dict[str, float]:
        """Числа действующей калибровки для записи."""
        raise NotImplementedError

    def _record_hz(self) -> float:
        raise NotImplementedError

    def _on_reconnect(self) -> None:
        raise NotImplementedError

    def _abort(self, reason: str) -> None:
        raise NotImplementedError

    def _before_batches(self) -> None:
        """Подготовка перед пачками (например, частота дискретизации)."""

    def _push(self, batch: Batch) -> None:
        raise NotImplementedError

    def link(self) -> LinkStatus | None:
        return None

    def _tick(self, now: float) -> None:
        """Продвинуть время без данных."""

    # --- чтение ---
    def reading(self) -> Reading:
        if self.sensor.state != "connected":
            return Reading(0.0, False, "disconnected")
        if self.sensor.electrode_ok is False:
            return Reading(0.0, False, "no_contact")
        with self._lock:
            updated = self._updated
            if updated is None or self._clock() - updated > STALE_S:
                return Reading(0.0, False, "stale")
            return self._reading()

    def _reading(self) -> Reading:
        raise NotImplementedError

    def start_calibration(
        self,
        step: CalibrationStep,
        segments: tuple[Segment, ...] | None,
        duration_s: float | None,
    ) -> None:
        raise NotImplementedError

    def calibration_status(self) -> CalibrationProgress | None:
        raise NotImplementedError

    def drain_bursts(self) -> list[BurstEvent]:
        return []

    def drain_strikes(self) -> list[StrikeEvent]:
        return []

    def record_to(self, recorder: SignalRecorder) -> None:
        raise NotImplementedError

    def reset(self) -> None:
        raise NotImplementedError

    def is_calibrated(self) -> bool:
        raise NotImplementedError

    def is_focused(self) -> bool:
        return False

    def export_scale(self) -> Scale | None:
        """Шкала для сохранения на диск; нет готовой или метод не умеет - None."""
        raise NotImplementedError

    def restore_scale(self, scale: Scale) -> bool:
        """Применить шкалу с диска; False, если канал её не принял."""
        raise NotImplementedError


class _EmgRecordTap:
    """`EmgTap`: огибающая и силы рывков канала уходят в запись."""

    def __init__(self, name: str, recorder: SignalRecorder) -> None:
        self._name = name
        self._recorder = recorder

    def envelope(
        self, t: float, rms_uv: np.ndarray, levels: np.ndarray | None, step_s: float
    ) -> None:
        self._recorder.envelope(self._name, t, rms_uv, levels, step_s)

    def strike(self, event: StrikeEvent) -> None:
        self._recorder.event("strike", self._name, t=event.t_s, numbers={"force": event.force})


class _EmgChannel(_Channel):
    kind: DeviceKind = "callibri"
    period_s = EMG_PERIOD_S
    title = EMG_TITLE

    def __init__(
        self,
        name: str,
        sensor: SdkSensor,
        clock: Clock,
        processor: EmgProcessor,
        link: LinkConfig,
        recovery: RecoveryConfig | None = None,
    ) -> None:
        super().__init__(name, sensor, clock, recovery)
        self._proc = processor
        self._link = EmgLink(link, clock)
        self._quality: LinkQuality = "ok"  # о каком уровне уже сказано в журнале

    def record_to(self, recorder: SignalRecorder) -> None:
        self.recorder = recorder
        self._proc.tap = _EmgRecordTap(self.name, recorder)

    def _record_hz(self) -> float:
        return float(self.sensor.sampling_hz or self._proc.fs)

    def calibration_numbers(self) -> dict[str, float]:
        with self._lock:
            found = {"rest": self._proc.rest, "peak": self._proc.peak, "spread": self._proc.spread}
        return {key: value for key, value in found.items() if value is not None}

    def _on_reconnect(self) -> None:
        self._link.reset()
        self._proc.set_blocked(None)
        self._proc.reset_stream()
        self._updated = None

    def _abort(self, reason: str) -> None:
        self._proc.abort_calibration(reason)

    def _before_batches(self) -> None:
        hz = self.sensor.sampling_hz
        if hz:
            self._proc.set_fs(hz)
        contact = self.sensor.state == "connected" and self.sensor.electrode_ok is not False
        self._proc.set_contact(contact)

    def _push(self, batch: Batch) -> None:
        fs = self._proc.fs
        samples = batch.data[:, 0] * VOLTS_TO_MICROVOLTS
        pieces = self._link.ingest(samples, batch.packets, batch.t, fs)
        self._follow_link()  # до обработки: на негодных данных калибровка не завершается
        for piece in pieces:
            if isinstance(piece, Gap):
                self._proc.gap(piece.samples)
            else:
                self._proc.push(piece.data, batch.t - piece.behind / fs)

    def _tick(self, now: float) -> None:
        self._link.monitor.refresh()
        self._follow_link()
        self._proc.update(now)

    def _link_healthy(self) -> bool:
        return self._link.healthy()

    def _on_restart(self) -> None:
        self._link.tracker.reset()
        self._link.monitor.reset()

    def _status(self) -> LinkStatus:
        """Состояние потока с учётом восстановления (под замком)."""
        return self._with_recovery(self._link.status())

    def _follow_link(self) -> None:
        """Передать обработчику состояние связи; смену уровня записать в журнал."""
        status = self._status()
        blocked = link_reason(status, self.title) if self._link.cfg.block_on_bad else None
        self._proc.set_blocked(blocked)
        if status.quality == self._quality:
            return
        signal_faults = ("flat", "rail")
        was_flat = self._quality in signal_faults
        self._quality = status.quality
        monitor, flat = self._link.monitor, self._link.flat
        share = "?" if status.delivery is None else f"{status.delivery:.0%}"
        reason = link_reason(status)
        log.log(
            logging.INFO if status.quality == "ok" else logging.WARNING,
            "датчик %s: связь %s, доходит %s (пакетов %d, потеряно %d, номер %s), "
            "разброс %.3g мкВ, на пределе %.0f %%%s",
            self.name,
            status.quality,
            share,
            monitor.received,
            monitor.lost,
            self._link.tracker.last,
            flat.std_uv,
            flat.rail * 100,
            f": {reason}" if reason else "",
        )
        now_flat = status.quality in signal_faults
        if self.recorder is not None and was_flat != now_flat:
            self.recorder.event(
                "saturation",
                self.name,
                status="end" if was_flat else "start",
                reason=status.quality if now_flat else "",
                numbers={"rail": flat.rail, "std_uv": flat.std_uv},
            )

    def link(self) -> LinkStatus | None:
        with self._lock:
            return self._status() if self.sensor.state == "connected" else self._lost_link()

    def _reading(self) -> Reading:
        if self._proc.blocked is not None:
            flat = self._link.flat.flat
            return Reading(0.0, False, "no_contact" if flat else "artifact")
        return self._proc.reading()

    def start_calibration(
        self,
        step: CalibrationStep,
        segments: tuple[Segment, ...] | None,
        duration_s: float | None,
    ) -> None:
        if step not in EMG_STEPS:
            raise ValueError(f"шаг {step} не подходит для {self.name}")
        with self._lock:
            if self._proc.blocked is not None:
                raise CalibrationRefused(self._proc.blocked)
            self._proc.start_calibration(step, self._clock(), segments)

    def calibration_status(self) -> CalibrationProgress | None:
        with self._lock:
            return self._proc.calibration_status()

    def drain_bursts(self) -> list[BurstEvent]:
        with self._lock:
            return self._proc.drain_bursts()

    def drain_strikes(self) -> list[StrikeEvent]:
        with self._lock:
            return self._proc.drain_strikes()

    def reset(self) -> None:
        with self._lock:
            self._proc.reset()

    def is_calibrated(self) -> bool:
        with self._lock:
            return self._proc.calibrated

    def export_scale(self) -> Scale | None:
        with self._lock:
            bounds = self._proc.export_calibration()
            return None if bounds is None else EmgScale(bounds[0], bounds[1], self._proc.fs)

    def restore_scale(self, scale: Scale) -> bool:
        if not isinstance(scale, EmgScale):
            return False
        with self._lock:
            self._proc.restore_calibration(scale.rest, scale.peak)
        return True


class _EegChannel(_Channel):
    kind: DeviceKind = "brainbit"
    period_s = EEG_PERIOD_S
    title = EEG_TITLE

    def __init__(
        self,
        name: str,
        sensor: SdkSensor,
        clock: Clock,
        processor: EegProcessor,
        sampling_hz: float,
        contact: ContactConfig,
        link: LinkConfig | None = None,
        recovery: RecoveryConfig | None = None,
    ) -> None:
        super().__init__(name, sensor, clock, recovery)
        self._proc = processor
        self._sampling_hz = sampling_hz
        self._contact = ContactMonitor(sampling_hz, contact, clock)
        self._electrodes = NO_DATA
        self._recorded: dict[str, Electrode] = {}  # что уже записано в события
        self._link = EegLink(link or LinkConfig(), clock, sampling_hz)
        self._quality: LinkQuality = "ok"  # о каком уровне уже сказано в журнале
        self._bad_since: float | None = None  # с какого момента связь плохая
        self._blocks_info = ("", "")  # задача и скорость точки последнего шага `blocks`

    def record_to(self, recorder: SignalRecorder) -> None:
        self.recorder = recorder

    def _record_hz(self) -> float:
        return self._sampling_hz

    def calibration_numbers(self) -> dict[str, float]:
        with self._lock:
            values = self._proc.export_calibration()
        if values is None:
            return {}
        numbers = {
            "k": float(values.k),
            "m_rest": values.m_rest,
            "sd_rest": values.sd_rest,
            "emg_med": values.emg_med,
            "emg_sd": values.emg_sd,
            "z_hi": values.z_hi,
            "focused": float(values.focused),
        }
        for name, value in (("z_b_p90", values.z_b_p90), ("auc", values.auc)):
            if value is not None:
                numbers[name] = value
        return numbers

    def _on_reconnect(self) -> None:
        self._proc.abort_calibration(RECONNECT_REASON)
        self._contact.reset()
        self._link.reset()
        self._updated = None

    def _abort(self, reason: str) -> None:
        self._proc.abort_calibration(reason)
        self._contact.reset()

    def _push(self, batch: Batch) -> None:
        if batch.data.ndim != 2 or batch.data.shape[1] != 4:
            return
        for piece in self._link.ingest(batch.data, batch.packets, batch.t):
            if isinstance(piece, Gap):
                self._proc.gap(piece.samples)  # шаги по расписанию идут по часам
            else:
                self._proc.push(piece.data)
                self._contact.push(piece.data)
        self._follow_link()

    def _tick(self, now: float) -> None:
        missing = self._link.catch_up(now)
        if missing:
            self._proc.gap(missing)  # тишина: отсчёт на экране не замирает
        self._follow_link()
        # оценка посадки только читает сырые отсчёты: ни поток, ни калибровку не трогает
        self._electrodes = self._contact.read()

    def _link_healthy(self) -> bool:
        return self._link.healthy()

    def _on_restart(self) -> None:
        # привязку к часам не сбрасываем: тишина перезапуска остаётся разрывом в расписании
        self._link.tracker.reset()
        self._link.monitor.reset()
        self._link.rate.reset()

    def _record_packets(self, batch: Batch) -> PacketMarks | None:
        return batch.packets if self._link.numbered else None

    def _status(self) -> LinkStatus:
        return self._with_recovery(self._link.status())

    def link(self) -> LinkStatus | None:
        with self._lock:
            return self._status() if self.sensor.state == "connected" else self._lost_link()

    def _follow_link(self) -> None:
        """Плохая связь прерывает идущую калибровку с понятной причиной; смена - в журнал."""
        status = self._status()
        reason = link_reason(status, self.title)
        now = self._clock()
        if reason is None:
            self._bad_since = None
        elif self._bad_since is None:
            self._bad_since = now
        # короткий провал калибровка переживает (разрыв в расписании, честный счёт чистых окон
        # в конце), устойчиво плохую связь - нет
        lasting = self._bad_since is not None and now - self._bad_since >= LINK_ABORT_S
        if reason is not None and lasting and self._link.cfg.block_on_bad:
            self._proc.abort_calibration(reason)
        if status.quality == self._quality:
            return
        self._quality = status.quality
        monitor, rate = self._link.monitor, self._link.rate.share(self._link.fs)
        share = "?" if status.delivery is None else f"{status.delivery:.0%}"
        log.log(
            logging.INFO if status.quality == "ok" else logging.WARNING,
            "датчик %s: связь %s, доходит %s (по часам %s, пакетов %d, потеряно %d, номер %s, "
            "номерам %s, вставлено отсчётов %d)%s",
            self.name,
            status.quality,
            share,
            "?" if rate is None else f"{rate:.0%}",
            monitor.received,
            monitor.lost,
            self._link.tracker.last,
            "верим" if self._link.numbered else "не верим",
            self._link.filled,
            f": {reason}" if reason else "",
        )
        if self.recorder is not None:
            numbers = {"lost": float(monitor.lost), "received": float(monitor.received)}
            if status.delivery is not None:
                numbers["delivery"] = status.delivery
            self.recorder.event("link_quality", self.name, status=status.quality, numbers=numbers)

    def electrodes(self) -> tuple[Electrode, ...]:
        if self.sensor.state != "connected":
            return NO_DATA
        with self._lock:
            return self._electrodes

    def _reading(self) -> Reading:
        return self._proc.reading()

    def _close_processor(self) -> None:
        with self._lock:
            self._proc.close()

    def start_calibration(
        self,
        step: CalibrationStep,
        segments: tuple[Segment, ...] | None,
        duration_s: float | None,
    ) -> None:
        if step != "focus" and step not in EEG_STEPS:  # на `focus` обработчик ответит отказом
            raise ValueError(f"шаг {step} не подходит для {self.name}")
        with self._lock:
            self._refuse_on_bad_link()
            self._proc.start_calibration(step, duration_s)
            if step == "blocks":
                self._blocks_info = ("attention", "")

    def start_blocks(
        self,
        task: EegTask,
        dot_speed: DotSpeed | float | None = None,
        round_: BlockRound | None = None,
    ) -> None:
        with self._lock:
            self._refuse_on_bad_link()
            self._proc.start_calibration("blocks", task=task, round_=round_)
            moving = dot_speed if task == "attention" else None  # точка движется только в ней
            self._blocks_info = (task, speed_label(moving))
        if round_ is not None:
            log.info(
                "калибровка ЭЭГ: начат круг %d (%s), задача %s, скорость точки %s",
                round_.number,
                "проверочный" if round_.verify else "обычный",
                task,
                speed_label(moving) or "-",
            )

    def _task_info(self, step: CalibrationStep) -> tuple[str, str]:
        return self._blocks_info if step == "blocks" else ("", "")

    def _refuse_on_bad_link(self) -> None:
        """Плохая связь или восстановление: калибровка не начинается, причина понятна."""
        reason = link_reason(self._status(), self.title)
        if reason is not None and self._link.cfg.block_on_bad:
            raise CalibrationRefused(reason)

    def start_trial(self) -> None:
        with self._lock:
            self._proc.start_trial()
        self._after_trial()

    def end_trial(self) -> TrialResult:
        with self._lock:
            result = self._proc.end_trial()
        self._after_trial()
        return result

    def cancel_trial(self) -> None:
        with self._lock:
            self._proc.cancel_trial()
        self._after_trial()

    def eeg_task(self) -> EegTask | None:
        with self._lock:
            return self._proc.eeg_task

    def _after_trial(self) -> None:
        if self.recorder is not None:
            self._record_marks(self.recorder)

    def _record_contact(self, recorder: SignalRecorder) -> None:
        """Событие на каждую смену оценки электрода, с числами этой оценки."""
        with self._lock:
            current = self._electrodes
            metrics = self._contact.metrics() or {}
        for electrode in current:
            before = self._recorded.get(electrode.name)
            if electrode == before or (before is None and electrode.quality == "none"):
                continue
            self._recorded[electrode.name] = electrode
            found = metrics.get(electrode.name)
            numbers = (
                {}
                if found is None or electrode.quality == "none"
                else {
                    "offset_v": found.offset_v,
                    "mains_uv": found.mains_uv,
                    "band_uv": found.band_uv,
                }
            )
            recorder.event(
                "electrode_quality",
                self.name,
                status=electrode.quality,
                reason=electrode.reason or "",
                label=electrode.name,
                numbers=numbers,
            )

    def _record_marks(self, recorder: SignalRecorder) -> None:
        self._record_contact(recorder)
        with self._lock:
            marks = self._proc.drain_marks()
            info = self._blocks_info
        for mark in marks:
            task, dot_speed = info if mark.name in BLOCK_MARKS else ("", "")
            recorder.event(
                mark.name,
                self.name,
                status=mark.status,
                reason=mark.reason,
                label=mark.label,
                t=mark.t,
                numbers=mark.numbers,
                task=task,
                dot_speed=dot_speed,
            )

    def calibration_status(self) -> CalibrationProgress | None:
        with self._lock:
            return self._proc.calibration_status()

    def reset(self) -> None:
        with self._lock:
            self._proc.reset()

    def is_calibrated(self) -> bool:
        with self._lock:
            return self._proc.calibrated

    def is_focused(self) -> bool:
        with self._lock:
            return self._proc.focused

    def export_scale(self) -> Scale | None:
        with self._lock:
            values = self._proc.export_calibration()
        return None if values is None else EegScale(values, self._sampling_hz)

    def restore_scale(self, scale: Scale) -> bool:
        if not isinstance(scale, EegScale):
            return False
        with self._lock:
            return self._proc.restore_calibration(scale.values)


EngineFactory = Callable[[], EegEngine]


def _make_alpha(config: BridgeConfig, clock: Clock, trace: TraceSink | None) -> EegEngine:
    return AlphaEngine(
        config.alpha,
        config.eeg.sampling_rate,
        clock,
        trace,
        blocks=config.eeg_blocks,
        scale=config.eeg_scale,
    )


def _make_emotions(config: BridgeConfig, clock: Clock, trace: TraceSink | None) -> EegEngine:
    from .processing.emotions import Pyem  # библиотека нужна только этому методу

    return Pyem(config.eeg)


_ENGINE_BUILDERS: dict[EegMethod, Callable[[BridgeConfig, Clock, TraceSink | None], EegEngine]] = {
    "alpha": _make_alpha,
    "emotions": _make_emotions,
}


def make_engine_factory(
    method: EegMethod, config: BridgeConfig, clock: Clock, trace: TraceSink | None = None
) -> EngineFactory:
    """Фабрика движка ЭЭГ выбранного метода; новый объект на каждую калибровку.

    `trace` — отладочный журнал; пишет только метод `alpha` (у `emotions` сырой альфы нет).
    """
    build = _ENGINE_BUILDERS[method]
    return lambda: build(config, clock, trace)


class HardwareSource:
    """Реализация `SignalSource` на настоящих датчиках.

    `start()` запускает подключение и рабочие потоки; `threaded=False` (тесты) — потоков нет,
    шаги обработки вызываются вручную через `step()`.
    """

    def __init__(
        self,
        profile: str,
        config: BridgeConfig,
        backend: DeviceBackend,
        clock: Clock = time.monotonic,
        *,
        threaded: bool = True,
        engine_factory: EngineFactory | None = None,
        eeg_method: EegMethod = "alpha",
        store: CalibrationStore | None = None,
        wall_clock: Callable[[], float] = time.time,
        eeg_trace: TraceSink | None = None,
        signals: Collection[str] | None = None,
        recorder: SignalRecorder | None = None,
    ) -> None:
        self._signals = resolve_signals(profile, signals)
        # ConfigError до любых подключений
        plan = required_devices(profile, config, self._signals)
        self._backend = backend
        self._threaded = threaded
        self._channels: dict[str, _Channel] = {}
        factory = engine_factory or make_engine_factory(eeg_method, config, clock, eeg_trace)
        for signal, ref in plan.items():
            if signal == "eeg":
                sensor = SdkSensor(
                    ref.serial,
                    "brainbit",
                    backend,
                    clock,
                    address=ref.address,
                    fast_window_s=STARTUP_FAST_S,
                )
                self._channels[signal] = _EegChannel(
                    signal,
                    sensor,
                    clock,
                    EegProcessor(factory, config.eeg.calibration_s),
                    config.eeg.sampling_rate,
                    config.contact,
                    config.link,
                    config.recovery,
                )
            else:
                sensor = SdkSensor(
                    ref.serial,
                    "callibri",
                    backend,
                    clock,
                    address=ref.address,
                    fast_window_s=STARTUP_FAST_S,
                )
                processor = EmgProcessor(config.emg, burst=config.burst)
                self._channels[signal] = _EmgChannel(
                    signal, sensor, clock, processor, config.link, config.recovery
                )
        self._started = False
        self._eeg_method: EegMethod | None = eeg_method if "eeg" in self._channels else None
        self._eeg_fs = float(config.eeg.sampling_rate)
        self._emg_fs = float(config.emg.fs_nominal)
        self._ttl_s = config.calibration.ttl_s
        self._store = store
        self._wall_clock = wall_clock
        self._store_lock = threading.Lock()
        self._saved: dict[str, Stamped] = {}  # что сейчас лежит в хранилище
        self._recorder = recorder
        if recorder is not None:
            for channel in self._channels.values():
                channel.record_to(recorder)
        try:
            self._restore()
        except Exception:  # битый файл не должен мешать запуску моста
            log.warning("восстановление калибровки не удалось, начинаем с нуля", exc_info=True)
            self._saved = {}
        for channel in self._channels.values():
            channel.on_change = self._sync_store

    # --- сохранение калибровки ---
    def _restore(self) -> None:
        """Применить сохранённую калибровку, если ей можно верить; иначе стереть файл."""
        if self._store is None:
            return
        try:
            record = self._store.load()
        except OSError:
            log.warning("калибровку не прочитать с диска, начинаем с нуля", exc_info=True)
            return
        if record is None:
            return
        problem = record_problem(
            record,
            now=self._wall_clock(),
            ttl_s=self._ttl_s,
            signals=self._channels.keys(),
            eeg_method=self._eeg_method,
            eeg_fs=self._eeg_fs,
            emg_fs=self._emg_fs,
        )
        if problem is not None:
            log.info("сохранённая калибровка не подходит (%s), стёрта", problem)
            self._saved = {}
            self._write_store()
            return
        for name, stamped in record.signals.items():
            if self._channels[name].restore_scale(stamped.scale):
                self._saved[name] = stamped
                log.info("калибровка %s восстановлена с диска", name)
                if self._recorder is not None:
                    numbers = self._channels[name].calibration_numbers()
                    self._recorder.event("calibration_restored", name, numbers=numbers)
        if self._saved != record.signals:  # часть не восстановилась (метод emotions)
            self._write_store()

    def _sync_store(self) -> None:
        """Привести файл в соответствие с калибровкой каналов (пишет только при изменении)."""
        if self._store is None:
            return
        with self._store_lock:
            now = self._wall_clock()
            current: dict[str, Stamped] = {}
            for name, channel in self._channels.items():
                scale = channel.export_scale()
                if scale is None:
                    continue
                prev = self._saved.get(name)
                # метка времени обновляется только при смене самой шкалы, не частоты
                same = prev is not None and same_scale(prev.scale, scale)
                current[name] = Stamped(scale, prev.at if same and prev is not None else now)
            if current != self._saved:
                self._saved = current
                self._write_store()

    def _write_store(self) -> None:
        """Записать `self._saved` (пусто - стереть). Сбой диска не должен ронять мост."""
        assert self._store is not None
        try:
            if self._saved:
                self._store.save(CalibrationRecord(self._eeg_method, dict(self._saved)))
            else:
                self._store.clear()
        except OSError:
            log.warning("калибровку не записать на диск", exc_info=True)

    def start(self) -> None:
        if self._started:
            return
        self._started = True
        for channel in self._channels.values():
            channel.start(self._threaded)

    def step(self) -> None:
        """Один проход обработки по всем каналам (для тестов без потоков)."""
        for channel in self._channels.values():
            channel.step()

    def close(self) -> None:
        # Сначала всем сообщаем о закрытии, затем освобождаем параллельно:
        # остановка не должна быть суммой времён отдельных датчиков.
        self._backend.begin_close()  # идущий поиск прерывается, новых не будет
        for channel in self._channels.values():
            channel.begin_close()
        threads = [
            threading.Thread(target=channel.close, name=f"close-{name}", daemon=True)
            for name, channel in self._channels.items()
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=CLOSE_TIMEOUT_S)
        self._backend.close()

    # --- SignalSource ---
    def signals(self) -> tuple[str, ...]:
        return self._signals

    def read(self, now_ms: int) -> dict[str, Reading]:
        return {name: ch.reading() for name, ch in self._channels.items()}

    def state(self, signal: str) -> SensorState:
        state = self._channel(signal).sensor.state
        if state == "connected":
            return "connected"
        return "connecting" if state == "connecting" else "disconnected"

    def start_calibration(
        self,
        signal: str,
        step: CalibrationStep,
        segments: tuple[Segment, ...] | None = None,
        duration_s: float | None = None,
    ) -> None:
        channel = self._channel(signal)
        channel.start_calibration(step, segments, duration_s)
        self._after_start(channel, step)

    def start_blocks(
        self,
        task: EegTask,
        dot_speed: DotSpeed | float | None = None,
        round_: BlockRound | None = None,
    ) -> None:
        channel = self._channel("eeg")
        assert isinstance(channel, _EegChannel)
        channel.start_blocks(task, dot_speed, round_)
        self._after_start(channel, "blocks")

    def _after_start(self, channel: _Channel, step: CalibrationStep) -> None:
        channel.record_start(step)
        self._sync_store()  # новый шаг делает прежнюю шкалу сигнала недействительной

    def start_trial(self) -> None:
        eeg = self._eeg_channel()
        if eeg is not None:
            eeg.start_trial()

    def end_trial(self) -> TrialResult:
        eeg = self._eeg_channel()
        if eeg is None:
            return TrialResult(False, NO_BLOCK_SCALE_REASON)
        result = eeg.end_trial()
        if result.applied:
            self._sync_store()  # новый верх шкалы; срок годности прежний
        return result

    def cancel_trial(self) -> None:
        eeg = self._eeg_channel()
        if eeg is not None:
            eeg.cancel_trial()

    def eeg_task(self) -> EegTask | None:
        eeg = self._eeg_channel()
        return None if eeg is None else eeg.eeg_task()

    def electrodes(self) -> tuple[Electrode, ...] | None:
        eeg = self._eeg_channel()
        return None if eeg is None else eeg.electrodes()

    def _eeg_channel(self) -> _EegChannel | None:
        channel = self._channels.get("eeg")
        return channel if isinstance(channel, _EegChannel) else None

    def calibration_status(self, signal: str) -> CalibrationProgress | None:
        return self._channel(signal).calibration_status()

    def drain_bursts(self, signal: str) -> list[BurstEvent]:
        return self._channel(signal).drain_bursts()

    def drain_strikes(self, signal: str) -> list[StrikeEvent]:
        return self._channel(signal).drain_strikes()

    def reset(self) -> None:
        for channel in self._channels.values():
            channel.reset()
        if self._recorder is not None:
            self._recorder.event("calibration_reset")
        self._sync_store()

    def is_calibrated(self, signal: str) -> bool:
        return self._channel(signal).is_calibrated()

    def is_focused(self, signal: str) -> bool:
        return self._channel(signal).is_focused()

    # --- для окна ---
    def battery(self, signal: str) -> int | None:
        return self._channel(signal).sensor.battery

    def link(self, signal: str) -> LinkStatus | None:
        return self._channel(signal).link()

    def serial(self, signal: str) -> str:
        return self._channel(signal).sensor.serial

    def _channel(self, signal: str) -> _Channel:
        try:
            return self._channels[signal]
        except KeyError:
            raise ValueError(f"unknown signal: {signal}") from None
