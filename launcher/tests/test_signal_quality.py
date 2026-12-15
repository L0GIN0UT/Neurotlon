"""Качество потока ЭМГ от моста доходит до экранов калибровки и настройки."""

import json

from neurotlon_contracts.sensor_devices import DeviceRef
from neurotlon_launcher.bridge_link import SignalQuality, SocketBridgeLink
from neurotlon_launcher.calibration import CalibrationRun, station_plan
from neurotlon_launcher.sensor_session import SensorSession
from neurotlon_launcher.snapshot import _sensor_view
from neurotlon_launcher.testing import FakeLink
from neurotlon_launcher.testing_discovery import Spawner, devices, item, link, wait_until

ADDRESS = "D8:AA:00:00:00:02"


def sensor(**fields: object) -> bytes:
    return json.dumps({"type": "sensor", "signal": "emg", "state": "connected", **fields}).encode()


def test_bridge_link_remembers_quality_until_it_is_ok_again() -> None:
    bridge = SocketBridgeLink("127.0.0.1", 1, reconnect_s=60)
    try:
        bridge._on_line(sensor(quality="bad", delivery=0.52))
        assert bridge.view().quality == {"emg": SignalQuality("bad", 0.52)}
        bridge._on_line(sensor(quality="flat", delivery="x"))
        assert bridge.view().quality == {"emg": SignalQuality("flat", None)}
        bridge._on_line(sensor(quality="ok"))
        assert bridge.view().quality == {}
        bridge._on_line(sensor(quality="poor", delivery=0.85))
        bridge._on_line(sensor())  # поля нет: замечаний нет
        assert bridge.view().quality == {}
        bridge._on_line(sensor(quality="bad"))
        bridge._on_line(json.dumps({"type": "hello", "signals": []}).encode())
        assert bridge.view().quality == {}
    finally:
        bridge.close()


def test_calibration_screen_gets_quality_only_for_a_troubled_sensor() -> None:
    fake = FakeLink()
    fake.go_live({"emg": "connected", "eeg": "connected"})
    fake.quality = {"emg": SignalQuality("bad", 0.52)}
    run = CalibrationRun(station_plan("darts", ("eeg", "emg")))
    run.update(fake.view(), 0.0)
    shown = {s.signal: _sensor_view(s) for s in run.view(fake.view()).sensors}
    assert (shown["emg"]["quality"], shown["emg"]["delivery"]) == ("bad", 0.52)
    assert "quality" not in shown["eeg"]


def test_setup_screen_row_carries_the_quality_of_the_link() -> None:
    spawner = Spawner()
    session = SensorSession(spawner)
    session.load_assigned({"emg": DeviceRef(address=ADDRESS)})
    session.scan_start()
    spawner.last.feed(devices(item(ADDRESS)))
    wait_until(lambda: bool(session.view()["devices"][0]["id"] == ADDRESS))
    wait_until(lambda: bool(session.view()["devices"][0]["link"]))
    spawner.last.feed(link(ADDRESS, signal=True, quality="bad", delivery=0.5))
    wait_until(lambda: session.view()["devices"][0].get("quality") == "bad")
    assert session.view()["devices"][0]["delivery"] == 0.5
    spawner.last.feed(link(ADDRESS, signal=True))
    wait_until(lambda: "quality" not in session.view()["devices"][0])
    session.close()
