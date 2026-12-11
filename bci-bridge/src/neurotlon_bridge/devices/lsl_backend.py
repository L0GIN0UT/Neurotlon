"""Потоки ЭЭГ по LSL (`pylsl`) за теми же интерфейсами, что и датчики NeuroSDK.

Метаданные потока приходят из сети и считаются недоверенными: длины и число каналов ограничены,
управляющие знаки вычищаются. Библиотека `pylsl` загружается лениво: без `lsl.dll` Callibri
продолжают работать. Всё про сам `pylsl` собрано в `PylslLibrary`, остальное тестируется с
подделкой.
"""

from __future__ import annotations

import logging
import math
import socket
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

import numpy as np
from numpy.typing import NDArray

from neurotlon_contracts.sensor_devices import MAX_ADDRESS, MAX_NAME, clean_text

from ..processing.eyes import MIN_FS
from ..processing.montage import OCCIPITAL
from .base import (
    DeviceError,
    DeviceInfo,
    DeviceKind,
    DeviceNotFoundError,
    RawSensor,
    SdkUnavailableError,
    SensorHandlers,
)

log = logging.getLogger(__name__)

RESOLVE_WAIT_S = 2.0  # за меньшее время поток, поднятый раньше других программ LSL, не виден
INFO_TIMEOUT_S = 5.0
PULL_TIMEOUT_S = 0.05
JOIN_TIMEOUT_S = 2.0
MAX_CHANNELS = 512
EEG_TYPE = "eeg"
UNIT_TO_VOLTS = {
    **dict.fromkeys(("uv", "µv", "μv", "microvolts", "microvolt", "мкв"), 1e-6),
    **dict.fromkeys(("mv", "millivolts", "millivolt", "мв"), 1e-3),
    **dict.fromkeys(("v", "volts", "volt", "в"), 1.0),
}
DEFAULT_FACTOR = 1e-6  # единицы не названы: считаем микровольтами

NOT_FOUND_HINT = (
    "LSL-поток ЭЭГ не найден: проверьте, что повязка на связи и в программе прибора "
    "(NeuroPlayPro) включена передача по LSL"
)
LIBRARY_HINT = "Не удалось загрузить библиотеку LSL (pylsl, lsl.dll): переустановите программу"


class StreamLost(Exception):
    """Поток пропал: программа-источник закрыта или сеть оборвалась."""


@dataclass(frozen=True)
class StreamRef:
    """Описание потока из поиска; `handle` - объект библиотеки."""

    name: str
    type: str
    source_id: str
    uid: str
    host: str
    channels: int
    rate: float
    numeric: bool = True
    handle: Any = None


@dataclass(frozen=True)
class StreamDetails:
    """Имена и единицы каналов (есть только у открытого потока)."""

    labels: Sequence[str | None]
    units: Sequence[str | None]


class Inlet(Protocol):
    def details(self) -> StreamDetails: ...

    def open(self) -> None: ...

    def pull(self) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
        """(отсчёты (n, каналы), метки времени); n = 0, если пока пусто; `StreamLost`."""
        ...

    def close(self) -> None: ...


class Watcher(Protocol):
    """Фоновый поиск потоков."""

    def results(self) -> list[StreamRef]: ...

    def close(self) -> None: ...


class LslLibrary(Protocol):
    def resolve(self, wait_s: float) -> list[StreamRef]: ...

    def watch(self) -> Watcher: ...

    def inlet(self, ref: StreamRef) -> Inlet: ...


def usable(ref: StreamRef) -> bool:
    """Поток ЭЭГ с числами и регулярной частотой: маркеры и прочее не показываются."""
    return (
        ref.type.strip().casefold() == EEG_TYPE
        and ref.numeric
        and math.isfinite(ref.rate)
        and ref.rate > 0
        and 1 <= ref.channels <= MAX_CHANNELS
    )


def device_ids(refs: Sequence[StreamRef]) -> dict[str, StreamRef]:
    """Идентификатор потока: `source_id` (переживает перезапуск программы), а если он пустой,
    не годится или повторяется - `uid`."""
    seen = [r.source_id for r in refs]
    found: dict[str, StreamRef] = {}
    for ref in refs:
        source = ref.source_id
        stable = (
            bool(source)
            and len(source) <= MAX_ADDRESS
            and clean_text(source, MAX_ADDRESS) == source
            and seen.count(source) == 1
        )
        found.setdefault(source if stable else clean_text(ref.uid, MAX_ADDRESS), ref)
    return found


def choose(
    refs: Sequence[StreamRef], address: str, serial: str, name: str, host: str
) -> StreamRef | None:
    """Нужный поток: по `uid`, затем по `source_id`, затем по имени; из нескольких - со своего
    компьютера."""
    wanted_source = {w for w in (address, serial) if w}
    wanted_name = {w.casefold() for w in (name, address) if w}
    rules = (
        lambda r: bool(address) and r.uid == address,
        lambda r: r.source_id in wanted_source,
        lambda r: r.name.casefold() in wanted_name,
    )
    for rule in rules:
        matched = [r for r in refs if usable(r) and rule(r)]
        if matched:
            local = [r for r in matched if r.host.casefold() == host.casefold()]
            return (local or matched)[0]
    return None


def _info(device_id: str, ref: StreamRef) -> DeviceInfo:
    return DeviceInfo(
        "lsl",
        clean_text(ref.name, MAX_NAME) or "LSL",
        clean_text(ref.source_id, MAX_NAME),
        device_id,
        None,
        clean_text(ref.host, MAX_NAME),
        ref.channels,
        ref.rate,
    )


def _labels(details: StreamDetails, channels: int) -> tuple[str, ...]:
    """Имена каналов; нужны O1 и O2, иначе поток не годится."""
    labels = tuple(clean_text(str(v or ""), MAX_NAME) for v in details.labels[:channels])
    known = {label.casefold() for label in labels}
    missing = [name for name in OCCIPITAL if name.casefold() not in known]
    if len(labels) != channels or missing:
        raise DeviceError(
            f"В потоке нет каналов {', '.join(missing or OCCIPITAL)}: нужны имена каналов "
            "O1 и O2 в метаданных потока"
        )
    return labels


class LslSensor:
    """Открытый поток как `RawSensor`: свой поток чтения, отсчёты в вольтах с метками времени."""

    def __init__(self, ref: StreamRef, inlet: Inlet, handlers: SensorHandlers) -> None:
        if not (math.isfinite(ref.rate) and ref.rate >= MIN_FS):
            raise DeviceError(f"Частота потока {ref.rate:g} Гц: нужно не меньше {MIN_FS:g} Гц")
        details = inlet.details()
        self._labels = _labels(details, ref.channels)
        units = list(details.units)
        self._factors = np.array(
            [
                UNIT_TO_VOLTS.get(
                    str((units[i] if i < len(units) else "") or "").strip().casefold(),
                    DEFAULT_FACTOR,
                )
                for i in range(ref.channels)
            ]
        )
        self._ref = ref
        self._inlet = inlet
        self._handlers = handlers
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def sampling_hz(self) -> int:
        return round(self._ref.rate)

    @property
    def channel_labels(self) -> tuple[str, ...]:
        return self._labels

    def start_signal(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._inlet.open()
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="lsl-inlet", daemon=True)
        self._thread.start()

    def stop_signal(self) -> None:
        self._stop.set()
        thread, self._thread = self._thread, None
        if thread is not None and thread is not threading.current_thread():
            thread.join(JOIN_TIMEOUT_S)

    def battery(self) -> int | None:
        return None

    def serial_number(self) -> str:
        return clean_text(self._ref.source_id, MAX_NAME)

    def close(self) -> None:
        self.stop_signal()
        self._inlet.close()

    def _run(self) -> None:
        try:
            while not self._stop.is_set():
                samples, stamps = self._inlet.pull()
                if len(stamps) == 0:
                    continue
                if samples.ndim != 2 or samples.shape[1] != len(self._factors):
                    continue
                self._handlers.on_samples(samples * self._factors, None, stamps)
        except StreamLost:
            if not self._stop.is_set():
                log.warning("поток LSL пропал")
                self._handlers.on_state(False)
        except Exception:
            log.exception("сбой чтения потока LSL")
            if not self._stop.is_set():
                self._handlers.on_state(False)


class LslBackend:
    """`DeviceBackend` и `ScannerPort` для потоков LSL."""

    def __init__(
        self,
        library: LslLibrary | None = None,
        *,
        wait_s: float = RESOLVE_WAIT_S,
        host: str | None = None,
    ) -> None:
        self._library = library
        self._wait_s = max(wait_s, 0.0)
        self._host = host if host is not None else socket.gethostname()
        self._lock = threading.Lock()
        self._watcher: Watcher | None = None
        self._known: dict[str, StreamRef] = {}
        self._closing = threading.Event()

    def _lib(self) -> LslLibrary:
        with self._lock:
            if self._library is None:
                self._library = PylslLibrary()
            return self._library

    # --- DeviceBackend ---
    def check(self) -> None:
        self._lib()

    def scan(self, seconds: float) -> list[DeviceInfo]:
        refs = [r for r in self._lib().resolve(self._wait_s) if usable(r)]
        return [_info(i, r) for i, r in device_ids(refs).items()]

    def open_sensor(
        self,
        serial: str,
        kind: DeviceKind,
        handlers: SensorHandlers,
        address: str = "",
        name: str = "",
    ) -> RawSensor:
        self._refuse_when_closing()
        refs = self._lib().resolve(self._wait_s)
        found = choose(refs, address, serial, name, self._host)
        if found is None:
            raise DeviceNotFoundError(NOT_FOUND_HINT)
        return self._open(found, handlers)

    def begin_close(self) -> None:
        self._closing.set()

    # --- ScannerPort ---
    def start(self) -> None:
        library = self._lib()
        if self._watcher is None:
            self._watcher = library.watch()

    def stop(self) -> None:
        watcher, self._watcher = self._watcher, None
        if watcher is not None:
            watcher.close()

    def sensors(self) -> list[DeviceInfo]:
        if self._watcher is None:
            return []
        found = device_ids([r for r in self._watcher.results() if usable(r)])
        self._known.update(found)
        return [_info(i, r) for i, r in found.items()]

    def connect(self, address: str, kind: DeviceKind, handlers: SensorHandlers) -> RawSensor:
        ref = self._known.get(address)
        if ref is None:
            raise DeviceNotFoundError(NOT_FOUND_HINT)
        # после перезапуска программы-источника у потока новый uid: ищем заново
        fresh = choose(
            self._lib().resolve(self._wait_s), ref.uid, ref.source_id, ref.name, self._host
        )
        if fresh is None:
            raise DeviceNotFoundError(NOT_FOUND_HINT)
        return self._open(fresh, handlers)

    def take_errors(self) -> list[str]:
        return []

    def close(self) -> None:
        self.stop()

    # --- внутреннее ---
    def _refuse_when_closing(self) -> None:
        if self._closing.is_set():
            raise DeviceError("мост останавливается")

    def _open(self, ref: StreamRef, handlers: SensorHandlers) -> LslSensor:
        inlet = self._lib().inlet(ref)
        try:
            return LslSensor(ref, inlet, handlers)
        except DeviceError:
            inlet.close()
            raise
        except Exception as exc:
            inlet.close()
            raise DeviceError(f"Не удалось подключиться к LSL-потоку: {exc}") from exc


# --- настоящий pylsl ---
class PylslLibrary:
    def __init__(self) -> None:
        try:
            import pylsl
            from pylsl.util import LostError
        except Exception as exc:  # нет пакета или lsl.dll
            raise SdkUnavailableError(f"{LIBRARY_HINT}: {exc}") from exc
        self._pylsl = pylsl
        self._lost: type[Exception] = LostError

    def _ref(self, info: Any) -> StreamRef:
        pylsl = self._pylsl
        return StreamRef(
            name=str(info.name())[: MAX_NAME * 2],
            type=str(info.type())[:MAX_NAME],
            source_id=str(info.source_id())[: MAX_NAME * 2],
            uid=str(info.uid())[:MAX_NAME],
            host=str(info.hostname())[:MAX_NAME],
            channels=int(info.channel_count()),
            rate=float(info.nominal_srate()),
            numeric=info.channel_format() not in (pylsl.cf_string, pylsl.cf_undefined),
            handle=info,
        )

    def _refs(self, infos: Sequence[Any]) -> list[StreamRef]:
        refs: list[StreamRef] = []
        for info in infos:
            try:
                refs.append(self._ref(info))
            except Exception:
                log.warning("поток LSL с нечитаемым описанием пропущен", exc_info=True)
        return sorted(refs, key=lambda r: (r.name, r.uid))

    def resolve(self, wait_s: float) -> list[StreamRef]:
        return self._refs(self._pylsl.resolve_streams(wait_s))

    def watch(self) -> Watcher:
        return _PylslWatcher(self._pylsl.ContinuousResolver(), self._refs)

    def inlet(self, ref: StreamRef) -> Inlet:
        # метки времени без сглаживания (dejitter): по ним видны потери
        flags = self._pylsl.proc_clocksync | self._pylsl.proc_monotonize
        inlet = self._pylsl.StreamInlet(
            ref.handle, max_buflen=30, processing_flags=flags, recover=False
        )
        return _PylslInlet(inlet, self._lost)


class _PylslWatcher:
    def __init__(self, resolver: Any, refs: Any) -> None:
        self._resolver = resolver
        self._refs = refs

    def results(self) -> list[StreamRef]:
        if self._resolver is None:
            return []
        found: list[StreamRef] = self._refs(self._resolver.results())
        return found

    def close(self) -> None:
        self._resolver = None  # освобождает деструктор pylsl


class _PylslInlet:
    def __init__(self, inlet: Any, lost: type[Exception]) -> None:
        self._inlet = inlet
        self._lost = lost

    def details(self) -> StreamDetails:
        full = self._inlet.info(timeout=INFO_TIMEOUT_S)
        return StreamDetails(full.get_channel_labels() or [], full.get_channel_units() or [])

    def open(self) -> None:
        try:
            self._inlet.open_stream(timeout=INFO_TIMEOUT_S)
        except self._lost as exc:
            raise StreamLost(str(exc)) from exc

    def pull(self) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
        try:
            samples, stamps = self._inlet.pull_chunk(
                timeout=PULL_TIMEOUT_S, max_samples=1024, as_numpy=False
            )
        except self._lost as exc:
            raise StreamLost(str(exc)) from exc
        times = np.asarray(stamps, dtype=np.float64)
        if len(times) == 0:
            return np.empty((0, 0)), times
        return np.asarray(samples, dtype=np.float64), times

    def close(self) -> None:
        self._inlet.close_stream()
