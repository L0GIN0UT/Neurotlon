"""Обёртка датчика: подключение в фоне, буфер данных, повторы, учёт переподключений.

Колбэки SDK только кладут данные в буфер под замком и не бросают исключений.
Рабочий поток зовёт `poll()` (повторное подключение и повторный StartSignal)
и `drain()` (забрать накопленное).
"""

from __future__ import annotations

import logging
import threading
from collections import deque
from collections.abc import Callable, Sequence
from functools import partial
from typing import NamedTuple

import numpy as np
from numpy.typing import NDArray

from ..source import Clock
from .base import DeviceBackend, DeviceKind, DeviceNotFoundError, RawSensor, SensorHandlers

log = logging.getLogger(__name__)


class Batch(NamedTuple):
    t: float  # момент прихода
    data: NDArray[np.float64]  # (n, столбцы) в вольтах
    packets: tuple[tuple[int, int], ...] | None = None  # (PackNum, отсчётов) на пакет
    stamps: NDArray[np.float64] | None = None  # LSL: метка времени каждого отсчёта, с


SILENCE_RESTART_S = 2.0
RESTART_INTERVAL_S = 3.0
RETRY_INTERVAL_S = 3.0
BACKOFF_FACTORS = (1, 2, 4, 10)  # 3, 6, 12, 30 с при базовых 3 с
FAST_RETRY_S = 1.5  # пауза после неудачи, пока идёт быстрое окно после старта
JOIN_TIMEOUT_S = 8.0  # начатое подключение при остановке; лаунчер ждёт мост 10 с
BUFFER_BATCHES = 20000
START_WAIT_S = 0.5  # сколько `poll` ждёт повторный StartSignal; дольше он идёт в фоне


class SdkSensor:
    def __init__(
        self,
        serial: str,
        kind: DeviceKind,
        backend: DeviceBackend,
        clock: Clock,
        *,
        silence_restart_s: float = SILENCE_RESTART_S,
        restart_interval_s: float = RESTART_INTERVAL_S,
        retry_interval_s: float = RETRY_INTERVAL_S,
        address: str = "",
        name: str = "",
        fast_window_s: float = 0.0,
        fast_retry_s: float = FAST_RETRY_S,
    ) -> None:
        self.serial = serial
        self.address = address
        self.name = name
        self.kind: DeviceKind = kind
        self._backend = backend
        self._clock = clock
        self._silence_s = silence_restart_s
        self._restart_s = restart_interval_s
        self._retry_s = retry_interval_s
        self._born = clock()  # старт моста: отсюда быстрое окно и время в журнале
        self._fast_window_s = fast_window_s
        self._fast_retry_s = fast_retry_s
        self._attempts = 0
        self._failed_at: float | None = None
        self._buffer_lock = threading.Lock()
        self._life = threading.Lock()  # raw и команды устройству
        self._buf: deque[Batch] = deque(maxlen=BUFFER_BATCHES)
        self._raw: RawSensor | None = None
        self._state = "disconnected"
        self._accepting = False
        self._closing = False
        self._connect_thread: threading.Thread | None = None
        self._last_attempt: float | None = None
        self._last_restart = float("-inf")
        self._last_data: float | None = None
        self._signal_started: float | None = None
        self._battery: int | None = None
        self._electrode_ok: bool | None = None
        self._not_found_streak = 0
        self._battery_from_callback = False
        self.reconnects = 0
        self.callback_errors = 0
        self.restarts = 0
        self._start_failed = False  # о неудачном повторном StartSignal уже сказано
        self.error = ""

    # --- состояние ---
    @property
    def state(self) -> str:
        """`connecting`, `connected` или `disconnected`."""
        return self._state

    @property
    def battery(self) -> int | None:
        return self._battery

    @property
    def electrode_ok(self) -> bool | None:
        """None — датчик контакт не сообщает или ещё не сообщил."""
        return self._electrode_ok

    @property
    def sampling_hz(self) -> int | None:
        raw = self._raw
        return None if raw is None else raw.sampling_hz

    @property
    def channel_labels(self) -> tuple[str, ...]:
        raw = self._raw
        return () if raw is None else raw.channel_labels

    def silent_for(self, now: float) -> float:
        """Сколько секунд нет отсчётов при живой связи (с начала потока, если их не было)."""
        baseline = self._last_data if self._last_data is not None else self._signal_started
        return 0.0 if baseline is None else max(0.0, now - baseline)

    # --- самовосстановление (команды из рабочего потока, выполняются в фоне) ---
    def restart_stream(self) -> bool:
        """StopSignal + StartSignal в фоне. False - датчик занят подключением или закрывается."""
        return self._background("restart", self._restart_worker)

    def reconnect(self) -> bool:
        """Освободить и подключить заново только этот датчик, в фоне."""
        if self._closing or self._connect_thread_alive():
            return False
        self._accepting = False
        self._state = "connecting"
        self.reconnects += 1  # канал сбросит поток, как после потери связи
        return self._background("reconnect", self._reconnect_worker)

    def _background(self, what: str, target: Callable[[], None]) -> bool:
        if self._closing or self._connect_thread_alive():
            return False
        self._connect_thread = threading.Thread(
            target=target, name=f"{what}-{self._title}", daemon=True
        )
        self._connect_thread.start()
        return True

    def _restart_worker(self) -> None:
        with self._life:
            raw = self._raw
            if raw is None or self._closing:
                return
            try:
                raw.stop_signal()
            except Exception as exc:  # поток мог уже стоять: всё равно запускаем
                self.error = f"StopSignal: {exc}"
            try:
                raw.start_signal()
            except Exception as exc:
                self.error = f"StartSignal: {exc}"
                log.warning("датчик %s: перезапуск потока не удался: %s", self.kind, exc)
                return
            self.restarts += 1
            self._signal_started = self._clock()
            self._last_data = None

    def _reconnect_worker(self) -> None:
        with self._life:
            self._release_locked(self._raw)
            self._state = "disconnected"
            if self._closing:
                return
        self._last_attempt = None
        self._failed_at = None
        self.connect()

    @property
    def _title(self) -> str:
        return self.serial or self.address or self.name

    # --- подключение ---
    def connect_async(self) -> None:
        if self._closing or self._state != "disconnected" or self._connect_thread_alive():
            return
        self._state = "connecting"
        self._last_attempt = self._clock()
        self._connect_thread = threading.Thread(
            target=self.connect, name=f"connect-{self._title}", daemon=True
        )
        self._connect_thread.start()

    def _connect_thread_alive(self) -> bool:
        thread = self._connect_thread
        return thread is not None and thread.is_alive() and thread is not threading.current_thread()

    def connect(self) -> None:
        """Блокирующее подключение (секунды); не вызывать из игрового цикла."""
        self._state = "connecting"
        self._last_attempt = self._clock()
        self._attempts += 1
        attempt = self._attempts
        label = f"{self.kind} {self._title}"
        raw: RawSensor | None = None
        self._battery_from_callback = False
        self._electrode_ok = None  # контакт новой связи ещё неизвестен
        try:
            raw = self._backend.open_sensor(
                self.serial, self.kind, self._handlers(), self.address, self.name
            )
            with self._life:
                if self._closing:
                    raw.close()
                    return
                self._raw = raw
                self._accepting = True
                raw.start_signal()
                now = self._clock()
                self._signal_started = now
                if not self._battery_from_callback:  # колбэк мог прийти раньше и он свежее
                    self._battery = raw.battery()
                self._state = "connected"
                self._not_found_streak = 0
            took = self._clock() - self._born
            log.info("датчик %s подключён: попытка %d, %.1f с от старта", label, attempt, took)
        except Exception as exc:
            now = self._clock()
            if isinstance(exc, DeviceNotFoundError) and not self._fast(now):
                self._not_found_streak += 1
            else:
                self._not_found_streak = 0
            log.warning(
                "датчик %s не подключился: попытка %d, %.1f с от старта: %s",
                label,
                attempt,
                now - self._born,
                exc,
            )
            self.error = str(exc)
            self._failed_at = now
            with self._life:
                self._release_locked(raw)
                self._state = "disconnected"

    def _handlers(self) -> SensorHandlers:
        return SensorHandlers(
            self._on_samples, self._on_state, self._on_battery, self._on_electrode
        )

    # --- колбэки SDK ---
    def _on_samples(
        self,
        rows: Sequence[Sequence[float]],
        packets: Sequence[tuple[int, int]] | None = None,
        stamps: Sequence[float] | NDArray[np.float64] | None = None,
    ) -> None:
        try:
            if not self._accepting:
                return
            arr = np.asarray(rows, dtype=float)
            if arr.ndim != 2 or arr.size == 0:
                return
            now = self._clock()
            with self._buffer_lock:
                marks = None if packets is None else tuple(packets)
                times = None if stamps is None else np.asarray(stamps, dtype=float)
                self._buf.append(Batch(now, arr, marks, times))
                self._last_data = now
        except Exception:
            self.callback_errors += 1

    def _on_state(self, in_range: bool) -> None:
        try:
            if self._closing or self._raw is None:
                return
            if not in_range and self._state == "connected":
                self._state = "disconnected"
            elif in_range and self._state == "disconnected":
                self._state = "connected"
                self.reconnects += 1
                self._last_data = None
                self._signal_started = self._clock()
        except Exception:
            self.callback_errors += 1

    def _on_battery(self, value: int) -> None:
        try:
            self._battery = int(value)
            self._battery_from_callback = True
        except Exception:
            self.callback_errors += 1

    def _on_electrode(self, ok: bool) -> None:
        try:
            self._electrode_ok = bool(ok)
        except Exception:
            self.callback_errors += 1

    # --- рабочий поток ---
    def drain(self) -> list[Batch]:
        with self._buffer_lock:
            out = list(self._buf)
            self._buf.clear()
        return out

    def poll(self) -> bool:
        """Повторное подключение и повторный StartSignal. True, если StartSignal отправлен."""
        if self._closing:
            return False
        now = self._clock()
        if self._state == "disconnected" and self._raw is None:
            if self._retry_due(now):
                self.connect_async()
            return False
        if self._state != "connected" or self._connect_thread_alive():
            return False  # прошлая команда датчику ещё идёт: рабочий поток канала её не ждёт
        baseline = self._last_data if self._last_data is not None else self._signal_started
        if baseline is None:
            return False
        if now - baseline > self._silence_s and now - self._last_restart > self._restart_s:
            self._last_restart = now
            return self._restart_signal()
        return False

    def _fast(self, now: float) -> bool:
        return now - self._born < self._fast_window_s

    def _retry_due(self, now: float) -> bool:
        """В быстром окне пауза считается от конца неудачной попытки, дальше от её начала."""
        if self._fast(now) and self._failed_at is not None:
            return now - self._failed_at >= self._fast_retry_s
        last = self._last_attempt
        return last is None or now - last >= self._retry_delay()

    def _retry_delay(self) -> float:
        """Пауза до новой попытки: растёт, пока датчик не находится поиском."""
        streak = min(self._not_found_streak, len(BACKOFF_FACTORS))
        return self._retry_s * BACKOFF_FACTORS[max(0, streak - 1)]

    def _restart_signal(self) -> bool:
        """Повторный StartSignal. SDK может ждать пропавший датчик секунды, поэтому команда идёт
        в своём потоке; True - уже прошла."""
        sent = threading.Event()
        if not self._background("start", partial(self._start_worker, sent)):
            return False
        thread = self._connect_thread
        if thread is not None:
            thread.join(START_WAIT_S)
        return sent.is_set()

    def _start_worker(self, sent: threading.Event) -> None:
        with self._life:
            raw = self._raw
            if raw is None or self._closing:
                return
            try:
                raw.start_signal()
            except Exception as exc:
                self.error = f"StartSignal: {exc}"
                if not self._start_failed:  # повторы каждые несколько секунд: в журнал один раз
                    self._start_failed = True
                    log.warning("датчик %s: повторный StartSignal не прошёл: %s", self.kind, exc)
                return
            self._start_failed = False
            self.restarts += 1
            sent.set()

    # --- освобождение ---
    def begin_close(self) -> None:
        """Сообщить о закрытии, не ожидая: так несколько датчиков закрываются параллельно."""
        self._closing = True
        self._accepting = False

    def close(self) -> None:
        self.begin_close()
        thread = self._connect_thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=JOIN_TIMEOUT_S)
        with self._life:
            self._release_locked(self._raw)
            self._state = "disconnected"

    def _release_locked(self, raw: RawSensor | None) -> None:
        self._accepting = False
        if raw is None:
            return
        try:
            raw.stop_signal()
        except Exception as exc:
            self.error = f"StopSignal: {exc}"
        try:
            raw.close()
        except Exception as exc:
            self.error = f"освобождение: {exc}"
        if raw is self._raw:
            self._raw = None
