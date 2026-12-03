"""Качество потока ЭМГ в сообщениях: протокол, сервер, эмулятор, поиск датчиков."""

import json

import numpy as np
import pytest

from neurotlon_bridge import protocol
from neurotlon_bridge.__main__ import EXIT_CONFIG, main
from neurotlon_bridge.devices.base import DeviceInfo
from neurotlon_bridge.devices.discovery import DiscoveryService
from neurotlon_bridge.devices.fakes import FakeClock, FakeDevice, FakeScanner
from neurotlon_bridge.emulator import EmulatedSource
from neurotlon_bridge.server import BridgeServer, _Tracking
from neurotlon_bridge.source import CalibrationRefused, LinkStatus
from neurotlon_contracts.contract import shared_dir
from neurotlon_contracts.discovery import discovery_problem


def test_sensor_message_round_trips_with_quality() -> None:
    message = protocol.Sensor("emg", "connected", 80, "bad", 0.52)
    assert protocol.decode(protocol.encode(message)) == message
    assert "quality" not in protocol.to_dict(protocol.Sensor("emg", "connected"))
    unknown = b'{"type":"sensor","signal":"emg","state":"connected","quality":"new"}'
    assert protocol.decode(unknown) == protocol.Sensor("emg", "connected")


def test_sensor_message_matches_the_schema() -> None:
    from jsonschema import Draft202012Validator

    schema = json.loads((shared_dir() / "bridge-protocol.schema.json").read_text("utf-8"))
    data = protocol.to_dict(protocol.Sensor("emg", "connected", 80, "flat", 1.0))
    Draft202012Validator(schema).validate(data)


class Source(EmulatedSource):
    status: LinkStatus | None = None

    def link(self, signal: str) -> LinkStatus | None:
        return None if signal == "eeg" else self.status


def test_server_reports_quality_changes_and_throttles_the_share() -> None:
    clock = FakeClock()
    source = Source("darts", clock)
    server = BridgeServer(source, clock=clock)
    tracking = _Tracking(states={"eeg": "emulated", "emg": "emulated"}, calibrations={})

    def sent(now: float) -> list[dict[str, object]]:
        return [json.loads(line) for line in server._sensor_messages(tracking, now)]

    assert sent(0.0) == []
    source.status = LinkStatus("ok", 0.99)
    assert sent(0.1) == []
    source.status = LinkStatus("bad", 0.523)
    [message] = sent(0.2)
    assert (message["signal"], message["quality"], message["delivery"]) == ("emg", "bad", 0.52)
    source.status = LinkStatus("bad", 0.5)
    assert sent(0.3) == []
    assert sent(1.3)[0]["delivery"] == 0.5
    source.status = LinkStatus("ok", 1.0)
    [back] = sent(1.4)
    assert back["quality"] == "ok" and "delivery" not in back
    assert sent(5.0) == []


def test_emulator_imitates_a_lossy_link() -> None:
    clock = FakeClock()
    source = EmulatedSource("darts", clock)
    assert source.link("emg") is None
    source.start_calibration("emg", "cycle")
    source.set_link(0.5)
    status = source.calibration_status("emg")
    assert status is not None and status.status == "failed"
    assert status.reason == "Плохая связь с датчиком ЭМГ: доходит 50 %"
    with pytest.raises(CalibrationRefused):
        source.start_calibration("emg", "cycle")
    source.set_keys({"emg"})
    for _ in range(100):
        clock.advance(0.02)
        source.tick(0.02)
    assert source.drain_bursts("emg") == []
    assert source.read(0)["emg"].reason == "artifact" and source.read(0)["eeg"].valid
    assert source.link("emg") == LinkStatus("bad", 0.5) and source.link("eeg") is None
    source.set_link(0.85)
    assert source.read(0)["emg"].valid and source.link("emg") == LinkStatus("poor", 0.85)
    source.set_link(flat=True)
    assert source.read(0)["emg"].reason == "no_contact"
    source.set_link()
    assert source.link("emg") is None
    with pytest.raises(ValueError):
        source.set_link(1.5)


def test_emulator_delivery_argument_is_checked(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--emulate", "--headless", "--emulate-delivery", "2"]) == EXIT_CONFIG


def test_setup_search_reports_a_lossy_callibri() -> None:
    clock = FakeClock()
    info = DeviceInfo("callibri", "Callibri", "", "AA:01")
    scanner = FakeScanner([FakeDevice(info)], clock)
    service = DiscoveryService(scanner, clock, lambda s: clock.advance(s), probe_wait_s=0.0)
    service.set_scan(True)
    service.poll()
    service.connect("AA:01", "callibri")
    raw = scanner.raws["AA:01"]
    rng = np.random.default_rng(1)
    messages = []
    for number in range(0, 800, 2):
        clock.advance(0.018)
        raw.emit_samples((rng.normal(0, 5e-6, (9, 1))).tolist(), [(number, 9)])
        service.poll()
        messages += [m for m in service.drain() if m["type"] == "link"]
    assert messages[-1]["quality"] == "bad"
    assert messages[-1]["delivery"] == pytest.approx(0.5, abs=0.02)
    assert discovery_problem("BridgeMessage", messages[-1]) is None
    service.close()
