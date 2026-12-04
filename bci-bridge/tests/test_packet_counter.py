"""Счётчик пакетов зависит от типа датчика: BrainBit 11-битный, Callibri до 65500.

Дефект стенда (04.12.2026): номера BrainBit считались по модулю Callibri, каждый переход
2047 -> 0 (раз в 16,4 с) принимался за сброс: BDF резался на файлы, метки времени прыгали,
потеря на переходе не была видна.
"""

from pathlib import Path

import numpy as np

from neurotlon_bridge.devices.base import PACKET_MODULUS
from neurotlon_bridge.devices.fakes import FakeClock, brainbit_rows
from neurotlon_bridge.processing.link import EegLink, Gap, LinkConfig, PacketTracker, Samples
from neurotlon_bridge.recording import FileRecorder

FS = 250
BRAINBIT = PACKET_MODULUS["brainbit"]
PER_PACKET = 2
BATCH_PACKETS = 5


def marks(first: int, count: int) -> list[tuple[int, int]]:
    return [(n % BRAINBIT, PER_PACKET) for n in range(first, first + count)]


def rows(first: int, count: int) -> np.ndarray:
    return np.array(brainbit_rows(first * PER_PACKET, count * PER_PACKET))


def test_modulus_belongs_to_the_sensor_kind() -> None:
    assert PACKET_MODULUS == {"brainbit": 2048, "callibri": 65501}


def test_brainbit_wrap_is_the_next_packet_and_a_loss_across_it_is_counted() -> None:
    tracker = PacketTracker(BRAINBIT)
    tracker.push(2047, 0.0, 0.008)
    assert tracker.push(0, 0.008, 0.008).kind == "next"
    tracker.push(2000, 0.1, 0.008)  # номер далеко впереди: без паузы это сброс
    tracker.reset()
    tracker.push(2040, 0.0, 0.008)
    found = tracker.push(120, 1.0, 0.008)
    assert (found.kind, found.lost) == ("next", 127)


def test_pause_longer_than_a_full_circle_makes_the_number_useless() -> None:
    tracker = PacketTracker(BRAINBIT)
    tracker.push(100, 0.0, 0.008)
    assert tracker.push(200, 20.0, 0.008).kind == "reset"


def test_eeg_link_survives_many_wraps_without_gaps_or_losses() -> None:
    clock = FakeClock()
    link = EegLink(LinkConfig(), clock, FS)
    sent = 0
    for _ in range(round(40 / (BATCH_PACKETS * PER_PACKET / FS))):
        clock.advance(BATCH_PACKETS * PER_PACKET / FS)
        pieces = link.ingest(rows(sent, BATCH_PACKETS), marks(sent, BATCH_PACKETS), clock())
        assert [type(p) for p in pieces] == [Samples]
        sent += BATCH_PACKETS
    assert link.monitor.lost == 0 and link.filled == 0


def test_eeg_link_sees_a_loss_that_falls_on_the_wrap() -> None:
    clock = FakeClock()
    link = EegLink(LinkConfig(), clock, FS)
    clock.advance(0.04)
    link.ingest(rows(2038, 5), marks(2038, 5), clock())
    clock.advance(1.056)
    pieces = link.ingest(rows(2170, 5), marks(2170, 5), clock())
    assert isinstance(pieces[0], Gap) and pieces[0].samples == 127 * PER_PACKET
    assert link.monitor.lost == 127


def write_eeg(tmp_path: Path, lost: range = range(0), seconds: float = 40.0) -> Path:
    clock = FakeClock(100.0)
    recorder = FileRecorder(tmp_path, clock, threaded=False)
    sent = 1900
    for _ in range(round(seconds / (BATCH_PACKETS * PER_PACKET / FS))):
        clock.advance(BATCH_PACKETS * PER_PACKET / FS)
        if sent not in lost:
            recorder.raw("eeg", FS, clock(), rows(sent, BATCH_PACKETS), marks(sent, BATCH_PACKETS))
        sent += BATCH_PACKETS
        recorder.drain()
    recorder.close()
    return next(tmp_path.iterdir())


def times(folder: Path) -> np.ndarray:
    lines = (folder / "eeg.csv").read_text(encoding="utf-8").splitlines()[1:]
    return np.array([float(line.split(",")[0]) for line in lines])


def test_recording_keeps_one_bdf_file_and_even_timestamps_across_wraps(tmp_path: Path) -> None:
    folder = write_eeg(tmp_path)
    assert [p.name for p in folder.glob("eeg_*.bdf")] == ["eeg_001.bdf"]
    assert np.allclose(np.diff(times(folder)), 1 / FS, atol=2e-4)
    assert "packet_loss" not in (folder / "events.csv").read_text(encoding="utf-8")


def test_recording_reports_a_loss_on_the_wrap(tmp_path: Path) -> None:
    # номера пакетов 2045..2054 (переход) не дошли
    folder = write_eeg(tmp_path, lost=range(2045, 2055), seconds=10.0)
    assert len(list(folder.glob("eeg_*.bdf"))) == 1
    text = (folder / "events.csv").read_text(encoding="utf-8").splitlines()
    header = text[0].split(",")
    found = [line.split(",") for line in text if ",packet_loss," in line]
    assert [row[header.index("lost")] for row in found] == ["10"]
