"""Связь лаунчера с мостом датчиков (`shared/bridge-protocol.md`) на экране «Калибровка».

Только стандартная библиотека: лаунчер не зависит от пакета моста, формат сообщений общий через
`shared/` (согласованность имён проверяет тест по схеме). Мост пускает одного клиента, поэтому
лаунчер подключается при входе на экран калибровки и закрывает связь до запуска игры.

`BridgeLink` — интерфейс для машины и оркестратора; `SocketBridgeLink` — настоящая реализация
(поток чтения с переподключением по образцу клиента моста), в тестах подставляется подделка.
"""

from __future__ import annotations

import contextlib
import json
import logging
import math
import socket
import threading
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any, Literal, Protocol

from neurotlon_contracts.electrodes import Electrode, parse_items

log = logging.getLogger(__name__)

LinkState = Literal["connecting", "live", "lost"]

RECONNECT_S = 0.5
CONNECT_TIMEOUT_S = 1.0
RING_SECONDS = 15.0  # сколько секунд значений хранить для потока `/api/signals`
SAMPLE_RATE_HZ = 50
BURST_RING = 64
STRIKE_RING = 64
MAX_LINE_BYTES = 64 * 1024
CLOSE_TIMEOUT_S = 3.0
FEATURE_CALIBRATION_STATE = "calibration_state"
# Шаги, после которых у сигнала готова шкала (`rest` без `contract` её не даёт).
FINAL_STEPS = frozenset({"cycle", "contract"})
STEP_BLOCKS = "blocks"  # калибровка ЭЭГ блоками
FEATURE_EEG_BLOCKS = "eeg_blocks"


@dataclass(frozen=True)
class Hello:
    signals: tuple[tuple[str, str], ...]
    features: tuple[str, ...] = ()
    eeg_method: str | None = None
    calibrated: tuple[str, ...] = ()
    focused: tuple[str, ...] = ()


@dataclass(frozen=True)
class StepProgress:
    """Последнее сообщение `calibration` по сигналу."""

    step: str
    status: str  # running | done | failed
    progress: float = 0.0
    reason: str | None = None
    segment: int | None = None
    phase: str | None = None
    phase_left_s: float | None = None
    ran: bool = False  # в этой попытке мост присылал `running`: шаг действительно шёл
    prep_left_s: float | None = None  # `blocks`: отсчёт перед блоком
    fallback: bool = False  # `blocks` не прошёл, но мост построил запасную шкалу
    verdict: str | None = None  # итог круга калибровки
    verify: bool | None = None  # круг посчитан как проверочный
    auc: float | None = None


@dataclass(frozen=True)
class Reading:
    v: float
    ok: bool
    reason: str | None = None


@dataclass(frozen=True)
class SignalQuality:
    """Замечание моста к потоку ЭМГ: `poor`, `bad` или `flat` и доля дошедших пакетов."""

    quality: str
    delivery: float | None = None
    gave_up: bool = False  # мост не восстановил связь сам: выключить и включить датчик


@dataclass(frozen=True)
class SampleRecord:
    seq: int  # номер в этой связи: растёт без разрывов, в отличие от `t_ms` моста
    t_ms: int
    signals: Mapping[str, Reading]


@dataclass(frozen=True)
class BurstRecord:
    n: int
    signal: str
    t_ms: int
    rise: float | None


@dataclass(frozen=True)
class StrikeRecord:
    """Сила резкого сокращения: приходит примерно через 0,3 с после своего `burst`."""

    n: int
    signal: str
    t_ms: int
    force: float


@dataclass(frozen=True)
class LinkView:
    """Неизменяемый снимок состояния связи для одного шага машины."""

    link: LinkState
    hello: Hello | None = None
    states: Mapping[str, str] = field(default_factory=dict)
    batteries: Mapping[str, int | None] = field(default_factory=dict)
    calibrated: frozenset[str] = frozenset()
    progress: Mapping[str, StepProgress] = field(default_factory=dict)
    generation: int = 0  # растёт с каждым новым `hello` (мост перезапускался или переподключились)
    focused: frozenset[str] = frozenset()  # сигналы ЭЭГ со шкалой с пройденной задачей
    quality: Mapping[str, SignalQuality] = field(default_factory=dict)  # только с замечаниями
    electrodes: tuple[Electrode, ...] = ()  # посадка BrainBit; пусто: мост не сообщал

    @property
    def emulated(self) -> bool:
        """Все датчики эмулятора: калибровка не нужна."""
        return bool(self.states) and all(s == "emulated" for s in self.states.values())


@dataclass(frozen=True)
class SignalBatch:
    cursor: int
    samples: tuple[SampleRecord, ...]
    bursts: tuple[BurstRecord, ...]
    generation: int
    strikes: tuple[StrikeRecord, ...] = ()


class BridgeLink(Protocol):
    def view(self) -> LinkView: ...

    def calibrate(
        self,
        signal: str,
        step: str,
        task: str | None = None,
        dot_speed: float | None = None,
        round_number: int | None = None,
        verify: bool = False,
    ) -> bool:
        """Запустить шаг (`task` у `blocks`, `dot_speed` - скорость точки на экране, для записи
        моста; `round_number` и `verify` - круг серии); сигнал сразу не считается
        откалиброванным."""
        ...

    def reset(self) -> bool:
        """Новый участник: калибровка всех сигналов стирается."""
        ...

    def recent(
        self, after_seq: int, after_burst: int, limit: int, after_strike: int = 0
    ) -> SignalBatch:
        """Не более `limit` последних значений новее `after_seq` и события новее своих номеров."""
        ...

    def close(self) -> None:
        """Закрыть связь и дождаться закрытия сокета: слот моста освобождается."""
        ...


BridgeLinkFactory = Callable[[], BridgeLink]


def _number(value: object) -> float | None:
    """Конечное число или `None`: `NaN`, бесконечность и не числа отбрасываются."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    try:
        number = float(value)
    except OverflowError:  # целое из сотен цифр
        return None
    return number if math.isfinite(number) else None


def parse_hello(data: dict[str, Any]) -> Hello:
    signals: list[tuple[str, str]] = []
    for item in data.get("signals") or []:
        if isinstance(item, dict) and isinstance(item.get("name"), str):
            signals.append((item["name"], str(item.get("state", ""))))
    features = tuple(f for f in data.get("features") or [] if isinstance(f, str))
    method = data.get("eeg_method")
    calibrated = tuple(s for s in data.get("calibrated") or [] if isinstance(s, str))
    focused = tuple(s for s in data.get("focused") or [] if isinstance(s, str))
    name = method if isinstance(method, str) else None
    return Hello(tuple(signals), features, name, calibrated, focused)


def parse_quality(data: dict[str, Any]) -> SignalQuality | None:
    """Замечание из сообщения `sensor`; нет поля, `ok` или не строка - замечаний нет."""
    quality = data.get("quality")
    if not isinstance(quality, str) or quality == "ok":
        return None
    delivery = _number(data.get("delivery"))
    share = None if delivery is None else min(1.0, max(0.0, delivery))
    return SignalQuality(quality, share, data.get("gave_up") is True)


def parse_progress(data: dict[str, Any]) -> tuple[str, StepProgress] | None:
    signal, step, status = data.get("signal"), data.get("step"), data.get("status")
    if not (isinstance(signal, str) and isinstance(step, str) and isinstance(status, str)):
        return None
    progress = _number(data.get("progress"))
    if progress is None:
        progress = 1.0 if status == "done" else 0.0
    reason = data.get("reason")
    verdict, verify = data.get("verdict"), data.get("verify")
    segment = _number(data.get("segment"))
    phase = data.get("phase")
    return signal, StepProgress(
        step,
        status,
        min(1.0, max(0.0, progress)),
        reason if isinstance(reason, str) else None,
        None if segment is None else int(segment),
        phase if isinstance(phase, str) else None,
        _number(data.get("phase_left_s")),
        prep_left_s=_number(data.get("prep_left_s")),
        fallback=data.get("fallback") is True,
        verdict=verdict if isinstance(verdict, str) else None,
        verify=verify if isinstance(verify, bool) else None,
        auc=_number(data.get("auc")),
    )


def follow_progress(previous: StepProgress | None, progress: StepProgress) -> StepProgress:
    """Новое сообщение шага с памятью о прежних: `calibrate` стирает `previous`."""
    ran_before = previous is not None and previous.step == progress.step and previous.ran
    return replace(progress, ran=progress.status == "running" or ran_before)


def parse_sample(data: dict[str, Any], seq: int) -> SampleRecord | None:
    t_ms, raw = _number(data.get("t_ms")), data.get("signals")
    if t_ms is None or not isinstance(raw, dict):
        return None
    readings: dict[str, Reading] = {}
    for name, item in raw.items():
        if not isinstance(item, dict):
            continue
        value = _number(item.get("value"))
        if value is None or not isinstance(item.get("valid"), bool):
            continue
        reason = item.get("reason")
        readings[str(name)] = Reading(
            min(1.0, max(0.0, value)),
            item["valid"],
            None if item["valid"] else (reason if isinstance(reason, str) else "disconnected"),
        )
    return SampleRecord(seq, int(t_ms), readings)


class SocketBridgeLink:
    """TCP-клиент моста в отдельном потоке: читает, переподключается, отвечает на команды."""

    def __init__(self, host: str, port: int, *, reconnect_s: float = RECONNECT_S) -> None:
        self._host = host
        self._port = port
        self._reconnect_s = reconnect_s
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._sock: socket.socket | None = None
        self._link: LinkState = "connecting"
        self._hello: Hello | None = None
        self._states: dict[str, str] = {}
        self._batteries: dict[str, int | None] = {}
        self._quality: dict[str, SignalQuality] = {}
        self._calibrated: set[str] = set()
        self._focused: set[str] = set()
        self._progress: dict[str, StepProgress] = {}
        self._electrodes: tuple[Electrode, ...] = ()
        self._generation = 0
        self._seq = 0
        self._burst_n = 0
        self._strike_n = 0
        self._samples: deque[SampleRecord] = deque(maxlen=int(RING_SECONDS * SAMPLE_RATE_HZ))
        self._bursts: deque[BurstRecord] = deque(maxlen=BURST_RING)
        self._strikes: deque[StrikeRecord] = deque(maxlen=STRIKE_RING)
        self._thread = threading.Thread(target=self._run, name="bridge-link", daemon=True)
        self._thread.start()

    # --- чтение состояния ---

    def view(self) -> LinkView:
        with self._lock:
            return LinkView(
                self._link,
                self._hello,
                dict(self._states),
                dict(self._batteries),
                frozenset(self._calibrated),
                dict(self._progress),
                self._generation,
                frozenset(self._focused),
                dict(self._quality),
                self._electrodes,
            )

    def recent(
        self, after_seq: int, after_burst: int, limit: int, after_strike: int = 0
    ) -> SignalBatch:
        with self._lock:
            fresh = [s for s in self._samples if s.seq > after_seq][-limit:]
            bursts = tuple(b for b in self._bursts if b.n > after_burst)
            strikes = tuple(s for s in self._strikes if s.n > after_strike)
            cursor = fresh[-1].seq if fresh else after_seq
            return SignalBatch(cursor, tuple(fresh), bursts, self._generation, strikes)

    # --- команды ---

    def calibrate(
        self,
        signal: str,
        step: str,
        task: str | None = None,
        dot_speed: float | None = None,
        round_number: int | None = None,
        verify: bool = False,
    ) -> bool:
        with self._lock:
            self._calibrated.discard(signal)  # новый шаг стирает прежнюю шкалу
            self._focused.discard(signal)
            self._progress.pop(signal, None)
            # сила прежней шкалы больше ничего не значит
            kept = [s for s in self._strikes if s.signal != signal]
            self._strikes.clear()
            self._strikes.extend(kept)
        message: dict[str, Any] = {"type": "calibrate", "signal": signal, "step": step}
        if task is not None:
            message["task"] = task
        if dot_speed is not None:
            message["dot_speed"] = dot_speed
        if round_number is not None:
            message["round"] = round_number
            message["verify"] = verify
        return self._send(message)

    def reset(self) -> bool:
        with self._lock:
            self._calibrated.clear()
            self._focused.clear()
            self._progress.clear()
            self._strikes.clear()
        return self._send({"type": "reset"})

    def close(self) -> None:
        self._stop.set()
        with self._lock:
            sock = self._sock
        if sock is not None:
            with contextlib.suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)
        self._thread.join(timeout=CLOSE_TIMEOUT_S)
        if self._thread.is_alive():
            log.warning("bridge link thread did not stop in %.0f s", CLOSE_TIMEOUT_S)

    # --- внутреннее ---

    def _send(self, message: dict[str, Any]) -> bool:
        with self._lock:
            sock = self._sock
        if sock is None:
            return False
        try:
            sock.sendall(json.dumps(message, separators=(",", ":")).encode() + b"\n")
        except OSError:
            return False
        return True

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                sock = socket.create_connection((self._host, self._port), timeout=CONNECT_TIMEOUT_S)
            except OSError:
                self._stop.wait(self._reconnect_s)
                continue
            sock.settimeout(0.2)
            with self._lock:
                self._sock = sock
            try:
                self._read_loop(sock)
            except OSError:
                pass
            except Exception:
                log.exception("bridge link read failed")
            finally:
                with self._lock:
                    self._sock = None
                    self._electrodes = ()
                    if self._hello is not None:
                        self._link = "lost"
                with contextlib.suppress(OSError):
                    sock.close()
            self._stop.wait(self._reconnect_s)

    def _read_loop(self, sock: socket.socket) -> None:
        buffer = b""
        while not self._stop.is_set():
            try:
                chunk = sock.recv(4096)
            except TimeoutError:
                continue
            if not chunk:
                return
            buffer += chunk
            *lines, buffer = buffer.split(b"\n")
            if len(buffer) > MAX_LINE_BYTES:
                log.warning("bridge line longer than %d bytes, link closed", MAX_LINE_BYTES)
                return
            for line in lines:
                if line.strip():
                    self._on_line(line)

    def _on_line(self, line: bytes) -> None:
        try:
            data = json.loads(line)
        except ValueError:
            log.warning("broken bridge message ignored")
            return
        if isinstance(data, dict):
            with self._lock:
                self._apply(data)

    def _apply(self, data: dict[str, Any]) -> None:
        match data.get("type"):
            case "hello":
                hello = parse_hello(data)
                self._hello = hello
                self._link = "live"
                self._generation += 1
                self._states = dict(hello.signals)
                self._batteries = {}
                self._quality = {}
                self._calibrated = set(hello.calibrated)
                self._focused = set(hello.focused)
                self._progress = {}
                self._electrodes = ()
                self._bursts.clear()
                self._strikes.clear()
            case "sample":
                record = parse_sample(data, self._seq + 1)
                if record is not None:
                    self._seq = record.seq
                    self._samples.append(record)
            case "sensor":
                signal = data.get("signal")
                if isinstance(signal, str):
                    self._states[signal] = str(data.get("state", ""))
                    battery = _number(data.get("battery"))
                    self._batteries[signal] = None if battery is None else int(battery)
                    quality = parse_quality(data)
                    if quality is None:
                        self._quality.pop(signal, None)
                    else:
                        self._quality[signal] = quality
            case "calibration":
                parsed = parse_progress(data)
                if parsed is not None:
                    self._apply_progress(*parsed)
            case "burst":
                signal, t_ms = data.get("signal"), _number(data.get("t_ms"))
                if isinstance(signal, str) and t_ms is not None:
                    self._burst_n += 1
                    rise = _number(data.get("rise"))
                    self._bursts.append(BurstRecord(self._burst_n, signal, int(t_ms), rise))
            case "strike":
                signal, t_ms = data.get("signal"), _number(data.get("t_ms"))
                force = _number(data.get("force"))
                if isinstance(signal, str) and t_ms is not None and force is not None:
                    self._strike_n += 1
                    force = min(1.0, max(0.0, force))
                    self._strikes.append(StrikeRecord(self._strike_n, signal, int(t_ms), force))
            case "electrodes":
                found = parse_items(data.get("items"))
                if data.get("signal") == "eeg" and found is not None:
                    self._electrodes = found
            case _:
                pass

    def _apply_progress(self, signal: str, progress: StepProgress) -> None:
        self._progress[signal] = follow_progress(self._progress.get(signal), progress)
        done = progress.status == "done"
        self._focused.discard(signal)
        if progress.step == STEP_BLOCKS:
            if done:
                self._focused.add(signal)
            ready = done or (progress.status == "failed" and progress.fallback)
        else:
            ready = done and progress.step in FINAL_STEPS
        if ready:
            self._calibrated.add(signal)
        else:
            self._calibrated.discard(signal)
