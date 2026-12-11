"""Источник LSL: выбор потока, чтение, пропажа; поддельная библиотека, без сети."""

import queue
import time
from collections.abc import Callable
from typing import Any

import numpy as np
import pytest
from numpy.typing import NDArray

from neurotlon_bridge.devices.base import (
    DeviceError,
    DeviceNotFoundError,
    SdkUnavailableError,
    SensorHandlers,
)
from neurotlon_bridge.devices.composite import CompositeBackend
from neurotlon_bridge.devices.fakes import FakeDevice, FakeScanner
from neurotlon_bridge.devices.lsl_backend import (
    Inlet,
    LslBackend,
    StreamDetails,
    StreamLost,
    StreamRef,
    Watcher,
    choose,
    device_ids,
)

LABELS = ["O1", "T3", "Fp1", "Fp2", "T4", "O2"]
HOST = "STAND-1"


def ref(**fields: Any) -> StreamRef:
    base: dict[str, Any] = {
        "name": "NeuroPlay-6C (0212)",
        "type": "EEG",
        "source_id": "NeuroPlay-6C (0212)EEG",
        "uid": "uid-1",
        "host": HOST,
        "channels": 6,
        "rate": 125.0,
    }
    return StreamRef(**{**base, **fields})


class FakeInlet:
    def __init__(self, labels: list[str], units: list[str]) -> None:
        self.details_ = StreamDetails(labels, units)
        self.chunks: queue.Queue[Any] = queue.Queue()
        self.opened = False
        self.closed = False

    def details(self) -> StreamDetails:
        return self.details_

    def open(self) -> None:
        self.opened = True

    def pull(self) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
        try:
            item = self.chunks.get(timeout=0.01)
        except queue.Empty:
            return np.empty((0, 0)), np.empty(0)
        if isinstance(item, Exception):
            raise item
        data, stamps = item
        return data, stamps

    def close(self) -> None:
        self.closed = True


class FakeLibrary:
    def __init__(self, *refs: StreamRef, labels: list[str] | None = None) -> None:
        self.refs = list(refs)
        self.labels = labels if labels is not None else LABELS
        self.units = ["microvolts"] * len(self.labels)
        self.inlets: list[FakeInlet] = []
        self.waits: list[float] = []

    def resolve(self, wait_s: float) -> list[StreamRef]:
        self.waits.append(wait_s)
        return list(self.refs)

    def watch(self) -> Watcher:
        library = self

        class _Watcher:
            def results(self) -> list[StreamRef]:
                return list(library.refs)

            def close(self) -> None:
                pass

        return _Watcher()

    def inlet(self, _ref: StreamRef) -> Inlet:
        self.inlets.append(FakeInlet(self.labels, self.units))
        return self.inlets[-1]


class Got:
    def __init__(self) -> None:
        self.rows: list[NDArray[np.float64]] = []
        self.stamps: list[NDArray[np.float64]] = []
        self.states: list[bool] = []

    def handlers(self) -> SensorHandlers:
        def samples(rows: Any, packets: Any = None, stamps: Any = None) -> None:
            self.rows.append(np.asarray(rows))
            self.stamps.append(np.asarray(stamps))

        return SensorHandlers(samples, self.states.append, lambda _v: None, lambda _ok: None)


def wait_until(cond: Callable[[], bool]) -> bool:
    deadline = time.monotonic() + 3
    while not cond() and time.monotonic() < deadline:
        time.sleep(0.01)
    return cond()


def backend(library: FakeLibrary) -> LslBackend:
    return LslBackend(library, host=HOST)


# --- выбор потока ---


@pytest.mark.parametrize(
    ("address", "serial", "name"),
    [
        ("uid-2", "", ""),
        ("src-2", "", ""),
        ("", "src-2", ""),
        ("", "", "Second"),
        ("gone-uid", "gone", "second"),  # ни uid, ни source_id: остаётся имя
    ],
)
def test_a_stream_is_chosen_by_uid_source_or_name(address: str, serial: str, name: str) -> None:
    refs = [ref(), ref(name="Second", source_id="src-2", uid="uid-2")]
    found = choose(refs, address, serial, name, HOST)
    assert found is not None and found.uid == "uid-2"


def test_the_stream_of_this_computer_wins() -> None:
    refs = [ref(host="OTHER", uid="far"), ref(uid="near")]
    found = choose(refs, "", ref().source_id, "", HOST)
    assert found is not None and found.uid == "near"


def test_markers_and_text_streams_are_never_chosen() -> None:
    refs = [ref(type="Markers"), ref(numeric=False), ref(rate=0.0)]
    assert choose(refs, "", ref().source_id, "", HOST) is None


def test_ids_are_stable_source_ids_unless_they_repeat() -> None:
    assert list(device_ids([ref()])) == ["NeuroPlay-6C (0212)EEG"]
    assert list(device_ids([ref(), ref(uid="uid-2")])) == ["uid-1", "uid-2"]
    assert list(device_ids([ref(source_id="")])) == ["uid-1"]
    assert list(device_ids([ref(source_id="x" * 200)])) == ["uid-1"]


# --- подключение и чтение ---


def test_the_search_waits_at_least_two_seconds() -> None:
    library = FakeLibrary(ref())
    backend(library).open_sensor(ref().source_id, "lsl", Got().handlers())
    assert library.waits == [2.0]


def test_samples_arrive_in_volts_with_stamps_and_all_channels() -> None:
    library = FakeLibrary(ref())
    got = Got()
    sensor = backend(library).open_sensor("", "lsl", got.handlers(), name=ref().name)
    assert (sensor.sampling_hz, sensor.channel_labels) == (125, tuple(LABELS))
    assert sensor.serial_number() == ref().source_id and sensor.battery() is None
    sensor.start_signal()
    sensor.start_signal()  # повтор ничего не ломает
    inlet = library.inlets[0]
    inlet.chunks.put((np.full((3, 6), 10.0), np.array([1.0, 1.008, 1.016])))
    assert wait_until(lambda: bool(got.rows))
    assert got.rows[0].shape == (3, 6) and got.rows[0][0, 0] == pytest.approx(1e-5)
    assert got.stamps[0].tolist() == [1.0, 1.008, 1.016]
    sensor.stop_signal()
    sensor.close()
    assert inlet.opened and inlet.closed


def test_units_of_the_stream_are_respected() -> None:
    library = FakeLibrary(ref())
    library.units = ["mV"] * 6
    got = Got()
    sensor = backend(library).open_sensor("uid-1", "lsl", got.handlers(), address="uid-1")
    sensor.start_signal()
    library.inlets[0].chunks.put((np.ones((1, 6)), np.array([1.0])))
    assert wait_until(lambda: bool(got.rows))
    assert got.rows[0][0, 0] == pytest.approx(1e-3)
    sensor.close()


def test_a_lost_stream_is_reported_as_out_of_range() -> None:
    library = FakeLibrary(ref())
    got = Got()
    sensor = backend(library).open_sensor("uid-1", "lsl", got.handlers(), address="uid-1")
    sensor.start_signal()
    library.inlets[0].chunks.put(StreamLost("closed"))
    assert wait_until(lambda: got.states == [False])
    sensor.close()


@pytest.mark.parametrize(
    ("library", "message"),
    [
        (FakeLibrary(ref(rate=60.0)), "не меньше 110 Гц"),
        (FakeLibrary(ref(), labels=["Fz", "Cz", "Pz", "C3", "C4", "Oz"]), "O1, O2"),
        (FakeLibrary(ref(), labels=[]), "O1, O2"),
    ],
)
def test_an_unfit_stream_is_refused_and_released(library: FakeLibrary, message: str) -> None:
    with pytest.raises(DeviceError, match=message):
        backend(library).open_sensor("uid-1", "lsl", Got().handlers(), address="uid-1")
    assert all(inlet.closed for inlet in library.inlets)


def test_a_missing_stream_says_what_to_check() -> None:
    with pytest.raises(DeviceNotFoundError, match="NeuroPlayPro"):
        backend(FakeLibrary()).open_sensor("x", "lsl", Got().handlers())


def test_background_search_lists_only_eeg_streams() -> None:
    library = FakeLibrary(ref(), ref(type="Markers", uid="m", source_id="m"))
    source = backend(library)
    assert source.sensors() == []
    source.start()
    [info] = source.sensors()
    assert (info.kind, info.address, info.channels, info.rate_hz, info.host) == (
        "lsl",
        ref().source_id,
        6,
        125.0,
        HOST,
    )
    sensor = source.connect(info.address, "lsl", Got().handlers())
    sensor.close()
    with pytest.raises(DeviceNotFoundError):
        source.connect("nobody", "lsl", Got().handlers())
    source.stop()
    source.close()


# --- вместе с Callibri ---


def test_without_bluetooth_the_streams_are_still_found() -> None:
    def broken() -> Any:
        raise SdkUnavailableError("нет Bluetooth")

    both = CompositeBackend(broken, backend(FakeLibrary(ref())))
    both.start()
    assert [d.kind for d in both.sensors()] == ["lsl"]
    assert both.take_errors() == ["нет Bluetooth"] and both.take_errors() == []
    both.stop()
    both.close()
    with pytest.raises(SdkUnavailableError):
        both.check()


def test_both_parts_are_searched_and_routed_by_kind() -> None:
    scanner = FakeScanner([FakeDevice(_callibri())], lambda: 1.0)
    both = CompositeBackend(lambda: scanner, backend(FakeLibrary(ref())))
    both.start()
    assert sorted(d.kind for d in both.sensors()) == ["callibri", "lsl"]
    both.connect("C1", "callibri", Got().handlers())
    both.connect(ref().source_id, "lsl", Got().handlers()).close()
    both.stop()
    assert scanner.events == ["start", "connect:C1", "stop"]


def test_when_nothing_works_the_search_fails() -> None:
    class Broken(LslBackend):
        def start(self) -> None:
            raise SdkUnavailableError("нет lsl.dll")

    def ble() -> Any:
        raise SdkUnavailableError("нет Bluetooth")

    with pytest.raises(DeviceError):
        CompositeBackend(ble, Broken(FakeLibrary())).start()


def _callibri() -> Any:
    from neurotlon_bridge.devices.base import DeviceInfo

    return DeviceInfo("callibri", "Callibri_Red", "CA-1", "C1")
