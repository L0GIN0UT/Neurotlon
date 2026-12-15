"""Оценка посадки ЭЭГ и качество связи ЭМГ в одном мосте не мешают друг другу."""

import csv
import time
from pathlib import Path

import numpy as np

from neurotlon_bridge.config import BridgeConfig
from neurotlon_bridge.devices.fakes import FakeBackend, FakeClock, FakeRawSensor, headband_rows
from neurotlon_bridge.emulator import EmulatedSource
from neurotlon_bridge.hardware_source import HardwareSource
from neurotlon_bridge.recording import FileRecorder
from neurotlon_contracts.sensor_devices import DeviceRef

PACKET = 25  # отсчётов ЭМГ за шаг 25 мс; поток ЭЭГ за тот же шаг отдаёт 3
NOISY_O2 = (3.0, 3.0, 3.0, 3.0, 3.0, 300.0)  # порядок O1, T3, Fp1, Fp2, T4, O2


def test_lossy_emg_and_noisy_electrode_are_reported_and_recorded(tmp_path: Path) -> None:
    clock = FakeClock(10.0)
    eeg = FakeRawSensor("lsl", "BB-1")
    emg = FakeRawSensor("callibri", "CA-1")
    config = BridgeConfig(
        devices={"eeg": DeviceRef(serial="BB-1"), "emg": DeviceRef(serial="CA-1")}
    )
    recorder = FileRecorder(tmp_path, clock, threaded=False)
    source = HardwareSource(
        "darts", config, FakeBackend([eeg, emg]), clock, threaded=False, recorder=recorder
    )
    source.start()
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline and any(
        source.state(name) != "connected" for name in source.signals()
    ):
        time.sleep(0.01)
    rng = np.random.default_rng(1)
    for index in range(600):
        clock.advance(PACKET / 1000)
        eeg.emit_samples(headband_rows(index * 3, 3, mains_uv=NOISY_O2))
        if index % 2 == 0:  # половина пакетов ЭМГ теряется
            samples = rng.normal(0, 3.0, PACKET) * 1e-6
            emg.emit_samples([[v] for v in samples.tolist()], [(index, PACKET)])
        source.step()

    link = source.link("emg")
    assert link is not None and link.quality == "bad"
    eeg_link = source.link("eeg")  # связь ЭЭГ теперь тоже измеряется: она хорошая
    assert eeg_link is not None and eeg_link.quality == "ok"
    electrodes = source.electrodes()
    assert electrodes is not None
    assert [e.quality for e in electrodes] == ["good", "good", "good", "good", "good", "bad"]
    source.close()
    recorder.close()
    with (recorder.folder / "events.csv").open(encoding="utf-8", newline="") as handle:
        events = list(csv.DictReader(handle))
    loss = next(e for e in events if e["event"] == "packet_loss")
    assert loss["signal"] == "emg" and loss["lost"] and not loss["mains_uv"]
    contact = next(e for e in events if e["event"] == "electrode_quality" and e["label"] == "O2")
    assert contact["signal"] == "eeg" and contact["mains_uv"] and not contact["lost"]


def test_emulator_imitates_both_at_once() -> None:
    source = EmulatedSource("darts", FakeClock(), contact="mixed")
    source.set_link(0.5)
    link = source.link("emg")
    assert link is not None and link.quality == "bad"
    electrodes = source.electrodes()
    assert electrodes is not None
    assert [e.quality for e in electrodes] == ["good", "good", "good", "bad", "good", "unstable"]
    assert source.read(0)["eeg"].valid
    assert not source.read(0)["emg"].valid
