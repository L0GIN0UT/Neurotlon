"""Номера пакетов есть только у Callibri; у потока ЭЭГ потери заполняются по меткам времени."""

from pathlib import Path

import numpy as np

from neurotlon_bridge.devices.base import PACKET_MODULUS
from neurotlon_bridge.devices.fakes import FakeClock, headband_rows
from neurotlon_bridge.recording import FileRecorder

FS = 125
BATCH = 5
LABELS = ("O1", "T3", "Fp1", "Fp2", "T4", "O2")


def write_eeg(tmp_path: Path, lost: range = range(0), seconds: float = 20.0) -> Path:
    clock = FakeClock(100.0)
    recorder = FileRecorder(tmp_path, clock, threaded=False)
    for batch in range(round(seconds * FS / BATCH)):
        clock.advance(BATCH / FS)
        if batch in lost:
            continue
        first = batch * BATCH
        stamps = 50.0 + (first + np.arange(BATCH)) / FS
        rows = np.array(headband_rows(first, BATCH))
        recorder.raw("eeg", FS, clock(), rows, None, LABELS, stamps)
        recorder.drain()
    recorder.close()
    return next(tmp_path.iterdir())


def times(folder: Path) -> np.ndarray:
    lines = (folder / "eeg.csv").read_text(encoding="utf-8").splitlines()[1:]
    return np.array([float(line.split(",")[0]) for line in lines])


def test_only_callibri_numbers_packets() -> None:
    assert PACKET_MODULUS == {"callibri": 65501}


def test_recording_keeps_every_channel_and_even_timestamps(tmp_path: Path) -> None:
    folder = write_eeg(tmp_path)
    header = (folder / "eeg.csv").read_text(encoding="utf-8").splitlines()[0]
    assert header.split(",")[1:] == [f"{name}_V" for name in LABELS]
    assert [p.name for p in folder.glob("eeg_*.bdf")] == ["eeg_001.bdf"]
    assert np.allclose(np.diff(times(folder)), 1 / FS, atol=2e-4)


def test_a_loss_seen_by_the_stamps_keeps_the_time_axis(tmp_path: Path) -> None:
    folder = write_eeg(tmp_path, lost=range(100, 110))  # 0,4 с пропали
    assert len(list(folder.glob("eeg_*.bdf"))) == 1
    steps = np.diff(times(folder))
    assert steps.max() == np.float64(steps.max()) and abs(steps.max() - 51 / FS) < 2e-3
