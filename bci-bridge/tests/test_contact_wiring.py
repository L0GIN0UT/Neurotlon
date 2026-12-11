"""Посадка электродов в поиске датчиков, рабочем источнике, сервере, эмуляторе и настройках."""

import asyncio
import csv
import json
import time
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from neurotlon_bridge.__main__ import main
from neurotlon_bridge.config import BridgeConfig, ConfigError, parse_config
from neurotlon_bridge.devices.base import DeviceInfo
from neurotlon_bridge.devices.discovery import DiscoveryService
from neurotlon_bridge.devices.fakes import (
    FAKE_EEG_LABELS,
    FakeBackend,
    FakeClock,
    FakeDevice,
    FakeRawSensor,
    FakeScanner,
    headband_rows,
)
from neurotlon_bridge.emulator import CONTACT_PRESETS, EmulatedSource
from neurotlon_bridge.hardware_source import HardwareSource
from neurotlon_bridge.keymap import key_map
from neurotlon_bridge.processing.contact import ContactConfig, assess
from neurotlon_bridge.processing.montage import pick
from neurotlon_bridge.protocol import Electrodes, decode, encode
from neurotlon_bridge.recording import FileRecorder
from neurotlon_bridge.server import BridgeServer
from neurotlon_bridge.source import SignalSource
from neurotlon_contracts.discovery import MESSAGES, discovery_problem
from neurotlon_contracts.electrodes import ELECTRODES, NO_DATA, Electrode
from neurotlon_contracts.sensor_devices import DeviceRef

BB = "AA:00:00:00:00:01"


def rows(first: int, count: int, mains_o2_uv: float = 3.0) -> list[tuple[float, ...]]:
    return headband_rows(first, count, mains_uv=(3.0, 3.0, 3.0, 3.0, 3.0, mains_o2_uv))


def by_name(found: list[tuple[float, ...]]) -> np.ndarray:
    """Столбцы потока (O1, T3, Fp1, Fp2, T4, O2) в порядке `ELECTRODES`."""
    return pick(np.array(found), FAKE_EEG_LABELS, ELECTRODES)


def graded(items: list[dict[str, str]]) -> dict[str, str]:
    return {item["name"]: item["quality"] for item in items}


def test_fake_rows_are_good_unless_mains_is_added() -> None:
    clean = assess(by_name(rows(0, 250)), 125.0, ContactConfig())
    noisy = assess(by_name(rows(0, 250, 300.0)), 125.0, ContactConfig())
    assert [e.quality for e in clean] == ["good"] * 6
    assert [e.quality for e in noisy] == ["good"] * 5 + ["bad"]


# --- настройка стенда (`--discover`) ---


class Discovery:
    def __init__(self) -> None:
        self.clock = FakeClock()
        device = FakeDevice(DeviceInfo("lsl", "NeuroPlay", "BB-100", BB))
        self.scanner = FakeScanner([device], self.clock)
        self.service = DiscoveryService(self.scanner, self.clock, self.clock.advance)
        self.service.set_scan(True)
        self.clock.advance(0.5)
        self.service.poll()
        self.service.connect(BB, "lsl")
        self.count = 0
        self.links: list[dict[str, Any]] = []
        self._pull()

    def _pull(self) -> None:
        for message in self.service.drain():
            assert discovery_problem(MESSAGES, message) is None, message
            if message["type"] == "link":
                self.links.append(message)

    def run(self, seconds: float, mains_o2_uv: float = 3.0) -> dict[str, Any]:
        raw = self.scanner.raws[BB]
        for _ in range(round(seconds / 0.1)):
            self.clock.advance(0.1)
            raw.emit_samples(rows(self.count, 13, mains_o2_uv))
            self.count += 13
            self._pull()
        return self.links[-1]


def test_discovery_link_of_eeg_carries_live_electrode_quality() -> None:
    rig = Discovery()
    assert graded(rig.run(0.5)["electrodes"]) == dict.fromkeys(ELECTRODES, "none")
    assert graded(rig.run(3.0)["electrodes"]) == dict.fromkeys(ELECTRODES, "good")
    assert graded(rig.run(4.0, 300.0)["electrodes"])["O2"] == "bad"
    rig.service.close()


def test_discovery_electrodes_turn_grey_when_the_data_stops() -> None:
    rig = Discovery()
    rig.run(3.0)
    rig.clock.advance(5.0)
    rig._pull()
    assert graded(rig.links[-1]["electrodes"]) == dict.fromkeys(ELECTRODES, "none")
    rig.service.close()


def test_discovery_callibri_link_has_no_electrodes() -> None:
    clock = FakeClock()
    info = DeviceInfo("callibri", "Callibri_Red", "CA-1", BB, -50)
    scanner = FakeScanner([FakeDevice(info)], clock)
    service = DiscoveryService(scanner, clock, clock.advance)
    service.set_scan(True)
    clock.advance(0.5)
    service.poll()
    service.connect(BB, "callibri")
    links = [m for m in service.drain() if m["type"] == "link"]
    assert links and all("electrodes" not in m for m in links)
    service.close()


# --- рабочий режим ---


class Hardware:
    def __init__(self, recorder: FileRecorder | None = None, clock: FakeClock | None = None):
        self.raw = FakeRawSensor("lsl", "BB-1")
        self.clock = clock or FakeClock(10.0)
        config = BridgeConfig(devices={"eeg": DeviceRef(serial="BB-1")})
        self.src = HardwareSource(
            "football",
            BridgeConfig(devices={**config.devices, "emg": DeviceRef(serial="CA-1")}),
            FakeBackend([self.raw, FakeRawSensor("callibri", "CA-1")]),
            self.clock,
            threaded=False,
            recorder=recorder,
        )
        self.src.start()
        deadline = time.monotonic() + 3
        while self.src.state("eeg") != "connected" and time.monotonic() < deadline:
            time.sleep(0.01)
        self.count = 0

    def run(self, seconds: float, mains_o2_uv: float = 3.0) -> dict[str, str]:
        for _ in range(round(seconds / 0.1)):
            self.clock.advance(0.1)
            self.raw.emit_samples(rows(self.count, 13, mains_o2_uv))
            self.count += 13
            self.src.step()
        found = self.src.electrodes()
        assert found is not None
        return {e.name: e.quality for e in found}


def test_hardware_source_grades_the_eeg_stream() -> None:
    rig = Hardware()
    assert rig.src.electrodes() == NO_DATA
    assert rig.run(3.0) == dict.fromkeys(ELECTRODES, "good")
    assert rig.run(4.0, 300.0)["O2"] == "bad"
    rig.src.close()


def test_hardware_electrodes_are_grey_while_the_sensor_is_lost() -> None:
    rig = Hardware()
    rig.run(3.0)
    rig.raw.emit_state(False)
    rig.src.step()
    assert rig.src.electrodes() == NO_DATA
    rig.src.close()


def test_assessment_does_not_interrupt_the_stream() -> None:
    rig = Hardware()
    rig.run(5.0, 300.0)
    assert (rig.raw.start_calls, rig.raw.stop_calls) == (1, 0)
    rig.src.close()


def test_source_without_eeg_has_no_electrodes() -> None:
    config = BridgeConfig(
        devices={"emg_left": DeviceRef(serial="L"), "emg_right": DeviceRef(serial="R")}
    )
    src = HardwareSource("pong", config, FakeBackend(), FakeClock(), threaded=False)
    assert src.electrodes() is None
    assert EmulatedSource("pong", time.monotonic).electrodes() is None


def test_quality_changes_are_recorded_once(tmp_path: Path) -> None:
    clock = FakeClock(10.0)
    recorder = FileRecorder(tmp_path, clock, threaded=False, run_id="abcdef")
    rig = Hardware(recorder, clock)
    rig.run(3.0)
    rig.run(4.0, 300.0)
    rig.src.close()
    recorder.close()
    [folder] = list(tmp_path.iterdir())
    with (folder / "events.csv").open(encoding="utf-8", newline="") as handle:
        events = [r for r in csv.DictReader(handle) if r["event"] == "electrode_quality"]
    o2 = [(r["status"], r["reason"]) for r in events if r["label"] == "O2"]
    assert o2[0] == ("good", "") and o2[-1] == ("bad", "mains")
    assert len(o2) <= 3  # хорошо, (неустойчиво), плохо
    assert float([r for r in events if r["label"] == "O2"][-1]["mains_uv"]) > 100
    assert [r["status"] for r in events if r["label"] == "O1"] == ["good"]


# --- протокол и сервер ---


def test_electrodes_message_round_trip() -> None:
    message = Electrodes((Electrode("O1", "good"), Electrode("O2", "unstable", "mains")))
    assert decode(encode(message)) == message
    assert decode(b'{"type":"electrodes","signal":"eeg","items":[]}') is None


class Contactful(EmulatedSource):
    def __init__(self) -> None:
        super().__init__("darts", time.monotonic, contact="good")


def collect(source: SignalSource, change: Any = None) -> list[dict[str, Any]]:
    """Сообщения `electrodes`, которые получает клиент; `change` меняет источник на ходу."""

    async def main() -> list[dict[str, Any]]:
        server = BridgeServer(source, port=0, rate_hz=200)
        await server.start()
        found: list[dict[str, Any]] = []
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", server.port)
            hello = json.loads(await reader.readline())
            assert hello["type"] == "hello"
            for step in range(80):
                message = json.loads(await asyncio.wait_for(reader.readline(), 5))
                if message["type"] == "electrodes":
                    found.append(message)
                if step == 20 and change is not None:
                    change()
            writer.close()
        finally:
            await server.stop()
        return found

    return asyncio.run(main())


def test_server_sends_electrodes_after_hello_and_only_on_change() -> None:
    source = Contactful()
    found = collect(source, lambda: source.set_contact("bad"))
    assert [graded(m["items"])["O2"] for m in found] == ["good", "bad"]


def test_server_sends_nothing_without_eeg() -> None:
    assert collect(EmulatedSource("pong", time.monotonic)) == []


# --- эмулятор ---


def test_emulator_presets_differ_and_cycle_with_the_key() -> None:
    assert list(CONTACT_PRESETS) == ["good", "mixed", "bad", "none"]
    source = EmulatedSource("darts", time.monotonic)
    seen = [source.electrodes()]
    for _ in range(len(CONTACT_PRESETS) - 1):
        source.set_keys({"eeg_contact"})
        source.set_keys({"eeg_contact"})  # удержание не листает дальше
        seen.append(source.electrodes())
        source.set_keys(set())
    assert seen == list(CONTACT_PRESETS.values())
    source.set_keys({"eeg_contact"})
    assert source.electrodes() == CONTACT_PRESETS["good"]


def test_emulator_contact_key_is_in_the_darts_layout() -> None:
    assert key_map("darts")["c"] == "eeg_contact"
    assert "eeg_contact" not in key_map("football", ("emg",)).values()


def test_unknown_contact_preset_is_rejected() -> None:
    with pytest.raises(ValueError):
        EmulatedSource("darts", time.monotonic, contact="great")
    with pytest.raises(SystemExit):
        main(["--emulate", "--contact", "great"])


# --- настройки ---


def test_contact_thresholds_come_from_bridge_toml() -> None:
    assert parse_config({}).contact == ContactConfig()
    config = parse_config({"contact": {"mains_bad_uv": 200, "worse_count": 3}})
    assert (config.contact.mains_bad_uv, config.contact.worse_count) == (200.0, 3)
    with pytest.raises(ConfigError, match="contact"):
        parse_config({"contact": {"mains_bad_uv": 1}})
    with pytest.raises(ConfigError, match="contact"):
        parse_config({"contact": {"loud": 1}})


def test_example_config_states_the_default_thresholds() -> None:
    import tomllib

    path = Path(__file__).parent.parent / "bridge.example.toml"
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    assert parse_config({"contact": data["contact"]}).contact == ContactConfig()
