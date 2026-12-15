"""Запись ЭМГ с номерами пакетов: метки времени при потерях, события, настоящие паузы."""

import csv
from datetime import datetime
from pathlib import Path

import numpy as np
import pytest

from neurotlon_bridge.recording import FileRecorder
from neurotlon_bridge.recording.folders import own_folders

WALL = datetime(2027, 3, 4, 10, 20, 30).timestamp()
FS = 1000
SIZE = 9


class Rig:
    def __init__(self, root: Path) -> None:
        self.now = 100.0
        self.root = root
        self.rec = FileRecorder(
            root, lambda: self.now, lambda: WALL, threaded=False, run_id="abcdef"
        )
        self.index = 0
        self.rng = np.random.default_rng(5)
        self.truth: list[float] = []  # время каждого дошедшего отсчёта

    def run(self, seconds: float, part: float = 1.0, number: int | None = None) -> None:
        for _ in range(round(seconds * FS / SIZE)):
            self.now += SIZE / FS
            if part >= 1.0 or self.rng.random() < part:
                base = self.index * SIZE
                volts = np.arange(base, base + SIZE, dtype=float)[:, None] * 1e-9
                pack = (65000 + self.index) % 65501 if number is None else number + self.index
                self.rec.raw("emg", FS, self.now, volts, [(pack, SIZE)])
                self.truth.extend((base + i) / FS for i in range(SIZE))
            self.index += 1
            self.rec.drain()

    def folder(self) -> Path:
        self.rec.close()
        [folder] = own_folders(self.root)
        return folder


def table(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def test_labels_stay_true_when_only_half_of_the_packets_arrive(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.run(2.0)
    rig.run(20.0, 0.52)  # по дороге счётчик проходит оборот
    folder = rig.folder()
    assert sorted(p.name for p in folder.glob("*.edf")) == ["emg_001.edf"]
    rows = table(folder / "emg.csv")
    assert list(rows[0]) == ["t_s", "emg_V", "pack"]
    times = np.array([float(r["t_s"]) for r in rows])
    assert times - times[0] == pytest.approx(np.array(rig.truth) - rig.truth[0], abs=2e-3)
    events = [r for r in table(folder / "events.csv") if r["event"] == "packet_loss"]
    assert 15 <= len(events) <= 25  # не чаще раза в секунду
    lost = sum(int(r["lost"]) for r in events)
    received = len(rows) // SIZE
    assert received + lost == pytest.approx(rig.index, abs=5)
    assert float(events[-1]["delivery"]) == pytest.approx(0.52, abs=0.1)
    assert events[-1]["pack_from"] and events[-1]["pack_to"]
    # в EDF потерянное заполнено: длина файла равна прошедшему времени
    header = (folder / "emg_001.edf").read_bytes()
    assert int(header[236:244]) == pytest.approx(22, abs=1)


def test_only_a_real_pause_starts_a_new_file(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.run(3.0)
    rig.now += 6.0  # датчик молчал, пакеты пропали
    rig.index += round(6.0 * FS / SIZE)
    rig.run(3.0)
    folder = rig.folder()
    assert len(list(folder.glob("*.edf"))) == 2
    times = [float(r["t_s"]) for r in table(folder / "emg.csv")]
    assert times[-1] - times[0] == pytest.approx(12.0, abs=0.05)


def test_counter_restart_after_reconnect_keeps_labels_by_arrival(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.run(3.0)
    rig.now += 5.0
    rig.index = 0
    rig.truth.clear()
    rig.run(1.0, number=0)
    folder = rig.folder()
    assert len(list(folder.glob("*.edf"))) == 2
    times = [float(r["t_s"]) for r in table(folder / "emg.csv")]
    assert times[-1] == pytest.approx(9.0, abs=0.05)
