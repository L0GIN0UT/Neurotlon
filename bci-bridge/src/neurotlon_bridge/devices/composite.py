"""Два вида датчиков за одним интерфейсом: Callibri (NeuroSDK) и потоки ЭЭГ (LSL).

Сбой одной части не должен прятать другую: без Bluetooth находится поток LSL, без `lsl.dll`
работают Callibri.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from .base import (
    DeviceBackend,
    DeviceError,
    DeviceInfo,
    DeviceKind,
    RawSensor,
    ScannerPort,
    SensorHandlers,
)
from .lsl_backend import LslBackend

log = logging.getLogger(__name__)

BleFactory = Callable[[], Any]
"""Создаёт `NeuroSdkBackend` (и `DeviceBackend`, и `ScannerPort`); `DeviceError`."""


class CompositeBackend:
    def __init__(self, ble: BleFactory, lsl: LslBackend | None = None) -> None:
        self._ble_factory = ble
        self._ble_backend: Any = None
        self._lsl = lsl or LslBackend()
        self._scanning: list[tuple[str, ScannerPort]] = []
        self._errors: list[str] = []

    def _ble(self) -> Any:
        if self._ble_backend is None:
            self._ble_backend = self._ble_factory()
        return self._ble_backend

    def _of(self, kind: DeviceKind) -> Any:
        return self._lsl if kind == "lsl" else self._ble()

    # --- DeviceBackend ---
    def check(self) -> None:
        self._ble().check()

    def scan(self, seconds: float) -> list[DeviceInfo]:
        found: list[DeviceInfo] = self._ble().scan(seconds)
        try:
            found = [*found, *self._lsl.scan(seconds)]
        except DeviceError as exc:
            log.warning("%s", exc)
        return found

    def open_sensor(
        self,
        serial: str,
        kind: DeviceKind,
        handlers: SensorHandlers,
        address: str = "",
        name: str = "",
    ) -> RawSensor:
        backend: DeviceBackend = self._of(kind)
        return backend.open_sensor(serial, kind, handlers, address, name)

    def begin_close(self) -> None:
        self._lsl.begin_close()
        if self._ble_backend is not None:
            self._ble_backend.begin_close()

    # --- ScannerPort ---
    def start(self) -> None:
        self._scanning = []
        failures: list[DeviceError] = []
        parts: tuple[tuple[str, Callable[[], Any]], ...] = (
            ("LSL", lambda: self._lsl),
            ("Bluetooth", self._ble),
        )
        for title, make in parts:
            try:
                scanner: ScannerPort = make()
                scanner.start()
            except DeviceError as exc:
                log.warning("поиск %s: %s", title, exc)
                failures.append(exc)
            else:
                self._scanning.append((title, scanner))
        if not self._scanning:
            raise failures[-1]
        self._errors.extend(str(exc) for exc in failures)

    def stop(self) -> None:
        for _, scanner in self._scanning:
            scanner.stop()

    def sensors(self) -> list[DeviceInfo]:
        found: list[DeviceInfo] = []
        for item in list(self._scanning):
            try:
                found.extend(item[1].sensors())
            except DeviceError as exc:
                if len(self._scanning) == 1:
                    raise
                log.warning("поиск %s: %s", item[0], exc)
                self._errors.append(str(exc))
                self._scanning.remove(item)
        return found

    def connect(self, address: str, kind: DeviceKind, handlers: SensorHandlers) -> RawSensor:
        scanner: ScannerPort = self._of(kind)
        return scanner.connect(address, kind, handlers)

    def take_errors(self) -> list[str]:
        out, self._errors = self._errors, []
        return out

    def close(self) -> None:
        self._lsl.close()
        if self._ble_backend is not None:
            self._ble_backend.close()
