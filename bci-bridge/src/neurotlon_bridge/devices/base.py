"""Интерфейсы доступа к датчикам. SDK за ними: в тестах вместо него подделки."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal, Protocol

import numpy as np
from numpy.typing import NDArray

DeviceKind = Literal["lsl", "callibri"]

PACKET_MODULUS: Mapping[DeviceKind, int] = MappingProxyType({"callibri": 65501})
"""Через сколько пакетов номер начинается с нуля: Callibri - после 65500."""


class DeviceError(Exception):
    """Датчики недоступны: сообщение предназначено оператору (по-русски)."""


class SdkUnavailableError(DeviceError):
    """Не загрузился NeuroSDK или его нативные библиотеки."""


class BluetoothUnavailableError(DeviceError):
    """Нет Bluetooth-адаптера или он выключен."""


class DeviceNotFoundError(DeviceError):
    """Датчик с нужным серийным номером не найден поиском."""


class ConnectHungError(DeviceError):
    """SDK не вернулся из подключения: вызов брошен, поток с ним ещё жив."""


@dataclass(frozen=True)
class DeviceInfo:
    kind: DeviceKind
    name: str
    serial: str  # может быть пустым: SDK иногда отдаёт номер только после подключения
    address: str
    rssi: int | None = None  # дБм; None — неизвестен
    host: str = ""  # поток LSL: компьютер, который его отдаёт
    channels: int | None = None  # поток LSL
    rate_hz: float | None = None  # поток LSL: частота из метаданных


class SampleSink(Protocol):
    def __call__(
        self,
        rows: Sequence[Sequence[float]],
        packets: Sequence[tuple[int, int]] | None = None,
        stamps: Sequence[float] | NDArray[np.float64] | None = None,
    ) -> None: ...


@dataclass(frozen=True)
class SensorHandlers:
    """Обратные вызовы SDK. Только буферизуют данные и никогда не бросают исключений."""

    on_samples: SampleSink
    """Строки отсчётов в вольтах: поток LSL (все каналы по порядку потока), Callibri (значение,).

    `packets` (Callibri): на каждый пакет пачки его номер `PackNum` и число отсчётов.
    `stamps` (LSL): метка времени каждого отсчёта, с."""
    on_state: Callable[[bool], None]
    """Датчик на связи (True) или вне зоны (False)."""
    on_battery: Callable[[int], None]
    on_electrode: Callable[[bool], None]
    """Контакт электродов Callibri: True — норма."""


class RawSensor(Protocol):
    """Подключённый и настроенный датчик."""

    @property
    def sampling_hz(self) -> int: ...

    @property
    def channel_labels(self) -> tuple[str, ...]:
        """Имена каналов потока LSL по порядку столбцов; у Callibri пусто."""
        ...

    def start_signal(self) -> None: ...

    def stop_signal(self) -> None: ...

    def battery(self) -> int | None: ...

    def serial_number(self) -> str:
        """Серийный номер, который SDK отдаёт после подключения (пустой, если не знает)."""

    def close(self) -> None:
        """Освободить датчик и нативные ресурсы SDK."""


class DeviceBackend(Protocol):
    def check(self) -> None:
        """Проверить, что NeuroSDK загружен и Bluetooth-адаптер есть (Callibri); иначе
        `DeviceError`. Поток LSL проверяется при подключении."""

    def scan(self, seconds: float) -> list[DeviceInfo]: ...

    def open_sensor(
        self,
        serial: str,
        kind: DeviceKind,
        handlers: SensorHandlers,
        address: str = "",
        name: str = "",
    ) -> RawSensor:
        """Найти датчик, подключить и настроить (блокирует на секунды).

        Сначала ищется адрес (если задан), затем серийный номер: адрес может смениться.
        Поток LSL ищется по `uid`, `source_id` и в последнюю очередь по имени.
        """

    def begin_close(self) -> None:
        """Мост останавливается: прервать идущий поиск, новые поиск и подключение не начинать."""

    def close(self) -> None: ...


class ScannerPort(Protocol):
    """Фоновый поиск датчиков: список опрашивают, пока поиск включён."""

    def start(self) -> None:
        """Включить поиск; нет Bluetooth — `DeviceError`."""

    def stop(self) -> None: ...

    def sensors(self) -> list[DeviceInfo]:
        """Устройства, которые видны сейчас."""

    def connect(self, address: str, kind: DeviceKind, handlers: SensorHandlers) -> RawSensor:
        """Подключить и настроить найденное устройство; нет такого — `DeviceNotFoundError`."""

    def take_errors(self) -> list[str]:
        """Что в поиске сломалось (по-русски) с прошлого вызова; остальное ищется дальше."""
        ...

    def close(self) -> None:
        """Освободить сканер и нативные ресурсы."""
