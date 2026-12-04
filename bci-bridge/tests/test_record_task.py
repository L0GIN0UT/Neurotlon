"""Задача и скорость точки калибровки ЭЭГ в записи; измеренная частота датчика."""

import csv
import json
import time
from pathlib import Path

import numpy as np
import pytest

from neurotlon_bridge import protocol
from neurotlon_bridge.config import BridgeConfig
from neurotlon_bridge.devices.fakes import FakeBackend, FakeClock, FakeRawSensor, brainbit_rows
from neurotlon_bridge.hardware_source import HardwareSource
from neurotlon_bridge.recording import FileRecorder
from neurotlon_contracts.eeg_blocks import BLOCK_S, BLOCKS, PREP_S
from neurotlon_contracts.sensor_devices import DeviceRef


def events(folder: Path) -> list[dict[str, str]]:
    with (folder / "events.csv").open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def test_calibrate_carries_the_dot_speed() -> None:
    message = protocol.Calibrate("eeg", "blocks", task="attention", dot_speed="very_fast")
    assert protocol.decode(protocol.encode(message)) == message
    assert "dot_speed" not in protocol.to_dict(protocol.Calibrate("eeg", "blocks"))


@pytest.mark.parametrize("value", ["", "warp", 3, None])
def test_unknown_dot_speed_is_ignored_not_refused(value: object) -> None:
    line = {"type": "calibrate", "signal": "eeg", "step": "blocks", "dot_speed": value}
    found = protocol.decode(json.dumps(line))
    assert isinstance(found, protocol.Calibrate) and found.dot_speed is None


def test_events_name_the_task_and_dot_speed_for_the_start_and_every_block(tmp_path: Path) -> None:
    raw = FakeRawSensor("brainbit", "BB-1")
    clock = FakeClock(10.0)
    recorder = FileRecorder(tmp_path, clock, threaded=False)
    devices = {"eeg": DeviceRef(serial="BB-1"), "emg": DeviceRef(serial="CA-1")}
    source = HardwareSource(
        "darts",
        BridgeConfig(devices=devices),
        FakeBackend([raw, FakeRawSensor("callibri", "CA-1")]),
        clock,
        threaded=False,
        recorder=recorder,
    )
    source.start()
    deadline = time.monotonic() + 3
    while source.state("eeg") != "connected" and time.monotonic() < deadline:
        time.sleep(0.01)
    sent = 0

    def run(seconds: float) -> None:
        nonlocal sent
        for _ in range(round(seconds / 0.2)):
            clock.advance(0.2)
            raw.emit_samples(brainbit_rows(sent, 50))
            sent += 50
            source.step()
            recorder.drain()

    run(3.0)
    source.start_blocks("attention", "very_fast")
    run(len(BLOCKS) * (BLOCK_S + PREP_S) + 2.0)
    recorder.close()
    rows = events(next(tmp_path.iterdir()))
    wanted = ("calibration_start", "block_start", "block_end", "block_summary", "calibration_end")
    for name in wanted:
        found = [r for r in rows if r["event"] == name]
        assert found, name
        assert {(r["task"], r["dot_speed"]) for r in found} == {("attention", "very_fast")}, name
    assert len([r for r in rows if r["event"] == "block_start"]) == len(BLOCKS)
    others = [r for r in rows if r["event"] not in (*wanted, "blocks_result")]
    assert {r["dot_speed"] for r in others} == {""}


def feed_emg(recorder: FileRecorder, clock: FakeClock, real_hz: float, seconds: float) -> None:
    size = 9
    for number in range(round(seconds * real_hz / size)):
        clock.advance(size / real_hz)
        if number % 500 != 250:  # потери считаются по номерам и частоту не занижают
            recorder.raw("emg", 1000, clock(), np.zeros((size, 1)), [(number % 65501, size)])
        recorder.drain()


def test_measured_sampling_rate_is_an_event(tmp_path: Path) -> None:
    clock = FakeClock(5.0)
    recorder = FileRecorder(tmp_path, clock, threaded=False)
    feed_emg(recorder, clock, 1008.0, 130.0)
    recorder.close()
    folder = next(tmp_path.iterdir())
    found = [r for r in events(folder) if r["event"] == "sample_rate"]
    assert len(found) >= 2 and {r["signal"] for r in found} == {"emg"}
    assert float(found[-1]["measured_hz"]) == pytest.approx(1008.0, abs=0.5)
    assert float(found[-1]["nominal_hz"]) == 1000
    header = (folder / "emg_001.edf").read_bytes()[:512]
    assert header[244:252].strip() == b"1"  # заголовок не меняем: блок по-прежнему 1 с


def test_short_recording_has_no_rate_estimate(tmp_path: Path) -> None:
    clock = FakeClock(5.0)
    recorder = FileRecorder(tmp_path, clock, threaded=False)
    feed_emg(recorder, clock, 1008.0, 10.0)
    recorder.close()
    assert not [r for r in events(next(tmp_path.iterdir())) if r["event"] == "sample_rate"]
