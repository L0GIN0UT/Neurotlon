import csv
import io
import logging
import subprocess
import sys
import textwrap
from datetime import datetime
from pathlib import Path

import numpy as np
import pytest

from neurotlon_bridge.__main__ import main
from neurotlon_bridge.config import BridgeConfig
from neurotlon_bridge.devices.fakes import FakeBackend, FakeClock, FakeRawSensor
from neurotlon_bridge.hardware_source import HardwareSource
from neurotlon_bridge.processing.emg import EmgConfig
from neurotlon_bridge.processing.trace import TraceRow
from neurotlon_bridge.recording import FileRecorder
from neurotlon_bridge.recording.edf import EdfWriter
from neurotlon_bridge.recording.folders import own_folders
from neurotlon_contracts.sensor_devices import DeviceRef

WALL = datetime(2027, 3, 4, 10, 20, 30).timestamp()
STARTED = datetime(2027, 3, 4, 10, 20, 30)


def read_edf(path: Path) -> dict[str, object]:
    """Разбор файла по спецификации EDF/BDF, независимо от писателя."""
    data = path.read_bytes()
    bdf = data[:8] == b"\xffBIOSEMI"
    width = 3 if bdf else 2

    def text(start: int, size: int) -> str:
        return data[start : start + size].decode("ascii").strip()

    header = int(text(184, 8))
    records = int(text(236, 8))
    count = int(text(252, 4))
    assert header == 256 * (count + 1)
    offset = 256
    columns: list[list[str]] = []
    for size in (16, 80, 8, 8, 8, 8, 8, 80, 8, 32):
        columns.append([text(offset + i * size, size) for i in range(count)])
        offset += size * count
    labels = columns[0]
    phys_min, phys_max, dig_min, dig_max = ([float(v) for v in columns[i]] for i in (3, 4, 5, 6))
    per_record = [int(v) for v in columns[8]]
    signals: list[list[float]] = [[] for _ in labels]
    notes = b""
    position = header
    for _ in range(records):
        for i, n in enumerate(per_record):
            chunk = data[position : position + n * width]
            position += n * width
            assert len(chunk) == n * width, "блок из заголовка должен быть в файле целиком"
            if "Annotations" in labels[i]:
                notes += chunk
                continue
            gain = (phys_max[i] - phys_min[i]) / (dig_max[i] - dig_min[i])
            for k in range(n):
                raw = int.from_bytes(chunk[k * width : (k + 1) * width], "little", signed=True)
                signals[i].append((raw - dig_min[i]) * gain + phys_min[i])
    return {
        "bdf": bdf,
        "patient": text(8, 80),
        "recording": text(88, 80),
        "date": text(168, 8),
        "time": text(176, 8),
        "reserved": text(192, 44),
        "records": records,
        "labels": labels,
        "per_record": per_record,
        "signals": signals,
        "notes": notes,
    }


@pytest.mark.parametrize(("bdf", "range_uv"), [(True, 500_000), (False, 20_000)])
def test_edf_writer_round_trips_values(tmp_path: Path, bdf: bool, range_uv: int) -> None:
    path = tmp_path / "x"
    writer = EdfWriter(path, ["A", "B"], 100, bdf=bdf, range_uv=range_uv, started=STARTED)
    t = np.arange(250) / 100
    samples = np.column_stack([1000 * np.sin(t * 7), -t * 100])
    writer.write(samples[:30])
    writer.write(samples[30:])
    writer.close()
    found = read_edf(path)
    step = 2 * range_uv / (2 ** (24 if bdf else 16))
    assert found["bdf"] is bdf
    assert found["patient"] == "X X X X"
    assert found["recording"] == "Startdate 04-MAR-2027 X X X"
    assert (found["date"], found["time"]) == ("04.03.27", "10.20.30")
    assert found["reserved"] == ("BDF+C" if bdf else "EDF+C")
    assert found["records"] == 3
    assert found["labels"][:2] == ["A", "B"]  # type: ignore[index]
    signals = found["signals"]
    assert np.allclose(signals[0][:250], samples[:, 0], atol=step)  # type: ignore[index]
    assert np.allclose(signals[1][:250], samples[:, 1], atol=step)  # type: ignore[index]
    assert np.allclose(signals[0][250:], 0, atol=step)  # type: ignore[index]
    assert b"+0\x14\x14\x00" in found["notes"]  # type: ignore[operator]
    assert b"+2.5000\x14padding\x14" in found["notes"]  # type: ignore[operator]


def test_edf_writer_counts_clipped_samples(tmp_path: Path) -> None:
    writer = EdfWriter(tmp_path / "x", ["A"], 4, bdf=False, range_uv=100, started=STARTED)
    writer.write(np.array([[500.0], [-500.0], [1.0], [np.nan]]))
    writer.close()
    assert writer.clipped == 2
    values = read_edf(tmp_path / "x")["signals"][0]  # type: ignore[index]
    assert values[0] == pytest.approx(100, abs=0.01)
    assert values[1] == pytest.approx(-100, abs=0.01)


def test_file_is_readable_after_the_process_is_killed(tmp_path: Path) -> None:
    path = tmp_path / "killed.edf"
    code = textwrap.dedent(f"""
        import os
        from datetime import datetime
        import numpy as np
        from neurotlon_bridge.recording.edf import EdfWriter
        from pathlib import Path
        w = EdfWriter(Path({str(path)!r}),
                      ["A"], 50, bdf=False, range_uv=100, started=datetime(2027, 1, 1))
        w.write(np.full((130, 1), 5.0))
        os._exit(0)
    """)
    subprocess.run([sys.executable, "-c", code], check=True, timeout=60)
    found = read_edf(path)
    assert found["records"] == 2  # неполная секунда теряется, целые на месте
    assert np.allclose(found["signals"][0], 5.0, atol=0.01)  # type: ignore[index]


class Tick:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def recorder(root: Path, clock: Tick, **kwargs: object) -> FileRecorder:
    kwargs.setdefault("threaded", False)
    kwargs.setdefault("run_id", "abcdef")
    return FileRecorder(root, clock, lambda: WALL + clock.now - 100.0, **kwargs)  # type: ignore[arg-type]


def table(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def test_recorder_writes_raw_envelope_metrics_and_events(tmp_path: Path) -> None:
    clock = Tick()
    rec = recorder(tmp_path, clock)
    clock.now = 101.0
    rec.raw("eeg", 250, 101.0, np.full((250, 4), 12e-6))
    rec.raw("emg", 1000, 101.0, np.full((1000, 1), -3e-3))
    rec.envelope("emg", 101.0, np.array([5.0, 6.0]), np.array([0.1, 0.2]), 0.02)
    rec.envelope("emg", 101.0, np.array([7.0]), None, 0.02)
    rec.write(TraceRow(101.0, "blocks", 1.5, -0.5, 0.8, 0.4, True, "ok", "rest1"))
    rec.event(
        "calibration_end", "emg", step="cycle", status="done", numbers={"rest": 3, "peak": 90}
    )
    rec.event("strike", "emg", t=100.5, numbers={"force": 0.75})
    rec.mark("game_start\n")
    rec.mark("NT07 something else")
    rec.close()

    [folder] = own_folders(tmp_path)
    assert folder.name == "20270304-102030_abcdef"
    assert sorted(p.name for p in folder.iterdir()) == [
        "eeg.csv",
        "eeg_001.bdf",
        "eeg_metrics.csv",
        "emg.csv",
        "emg_001.edf",
        "emg_envelope.csv",
        "events.csv",
    ]
    eeg = table(folder / "eeg.csv")
    assert len(eeg) == 250
    assert list(eeg[0]) == ["t_s", "O1_V", "O2_V", "T3_V", "T4_V"]
    assert float(eeg[0]["t_s"]) == pytest.approx(0.0)
    assert float(eeg[-1]["t_s"]) == pytest.approx(249 / 250, abs=1e-3)
    assert float(eeg[0]["O1_V"]) == 12e-6
    assert float(table(folder / "emg.csv")[0]["emg_V"]) == -3e-3
    assert read_edf(folder / "eeg_001.bdf")["labels"][:4] == ["O1", "O2", "T3", "T4"]  # type: ignore[index]
    assert read_edf(folder / "emg_001.edf")["signals"][0][0] == pytest.approx(-3000, abs=1)  # type: ignore[index]
    envelope = table(folder / "emg_envelope.csv")
    assert [row["level"] for row in envelope] == ["0.1000", "0.2000", ""]
    assert float(envelope[0]["t_s"]) == pytest.approx(0.98)
    metrics = table(folder / "eeg_metrics.csv")
    assert (metrics[0]["phase"], metrics[0]["t_s"]) == ("blocks", "1.000")
    events = table(folder / "events.csv")
    assert [row["event"] for row in events] == [
        "recording_start",
        "calibration_end",
        "strike",
        "game_start",
        "recording_end",
    ]
    assert (events[1]["rest"], events[1]["peak"], events[1]["status"]) == ("3", "90", "done")
    assert (events[2]["t_s"], events[2]["force"]) == ("0.5000", "0.75")
    assert "NT07" not in (folder / "events.csv").read_text(encoding="utf-8")


def test_the_dot_variant_of_the_attention_task_gets_into_events(tmp_path: Path) -> None:
    rec = recorder(tmp_path, Tick())
    for line in ("dot_moving", "dot_still", "dot_spinning"):
        rec.mark(f"{line}\n")
    rec.close()
    [folder] = own_folders(tmp_path)
    events = [row["event"] for row in table(folder / "events.csv")]
    assert events == ["recording_start", "dot_moving", "dot_still", "recording_end"]


def test_a_pause_in_the_data_starts_a_new_edf_file(tmp_path: Path) -> None:
    clock = Tick()
    rec = recorder(tmp_path, clock)
    for t in (101.0, 102.0, 110.0):
        clock.now = t
        rec.raw("emg", 100, t, np.zeros((100, 1)))
    rec.close()
    [folder] = own_folders(tmp_path)
    assert read_edf(folder / "emg_001.edf")["records"] == 2
    assert read_edf(folder / "emg_002.edf")["records"] == 1
    assert float(table(folder / "emg.csv")[200]["t_s"]) == pytest.approx(9.0)


def test_wrong_shapes_are_ignored(tmp_path: Path) -> None:
    clock = Tick()
    rec = recorder(tmp_path, clock)
    rec.raw("eeg", 250, 101.0, np.zeros((10, 2)))
    rec.raw("emg", 0, 101.0, np.zeros((10, 1)))
    rec.close()
    [folder] = own_folders(tmp_path)
    assert [p.name for p in folder.iterdir()] == ["events.csv"]


def test_total_size_is_limited_and_only_own_folders_are_removed(tmp_path: Path) -> None:
    foreign = tmp_path / "keep me"
    foreign.mkdir()
    (foreign / "big.bin").write_bytes(b"x" * 500_000)
    old = tmp_path / "20260101-000000_000000"
    old.mkdir()
    (old / "eeg.csv").write_bytes(b"x" * 500_000)
    clock = Tick()
    limit = 200_000
    rec = recorder(tmp_path, clock, limit_bytes=limit)
    assert not old.exists()
    for i in range(1, 60):
        clock.now = 100.0 + i
        rec.raw("emg", 1000, clock.now, np.zeros((1000, 1)))
        rec.drain()
    rec.close()
    folders = own_folders(tmp_path)
    assert len(folders) > 1
    total = sum(p.stat().st_size for f in folders for p in f.iterdir())
    assert total <= limit
    assert (foreign / "big.bin").exists()


def test_full_queue_drops_blocks_without_blocking(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    clock = Tick()
    rec = recorder(tmp_path, clock, queue_size=2)
    with caplog.at_level(logging.WARNING):
        for _ in range(5):
            rec.event("strike", "emg")
    assert rec.dropped == 3
    assert "пропущено" in caplog.text
    rec.drain()
    rec.close()
    [folder] = own_folders(tmp_path)
    rows = table(folder / "events.csv")
    assert [r["reason"] for r in rows if r["event"] == "dropped"] == ["blocks=3"]


def test_disk_error_turns_recording_off_and_never_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = Tick()
    rec = recorder(tmp_path, clock)

    def broken(*args: object) -> None:
        raise OSError("диск полон")

    monkeypatch.setattr(EdfWriter, "write", broken)
    rec.raw("emg", 100, 101.0, np.zeros((100, 1)))
    rec.drain()
    rec.event("strike", "emg")
    rec.close()
    rec.close()


def test_threaded_recorder_finishes_the_files_on_close(tmp_path: Path) -> None:
    clock = Tick()
    rec = recorder(tmp_path, clock, threaded=True)
    rec.raw("emg", 100, 101.0, np.zeros((150, 1)))
    rec.close()
    rec.raw("emg", 100, 102.0, np.zeros((100, 1)))  # после закрытия ничего не пишется
    [folder] = own_folders(tmp_path)
    assert read_edf(folder / "emg_001.edf")["records"] == 2
    assert table(folder / "events.csv")[-1]["event"] == "recording_end"


def test_hardware_source_records_raw_signals_and_calibration(tmp_path: Path) -> None:
    clock = FakeClock()
    raws = {
        "emg": FakeRawSensor("callibri", "C1"),
        "eeg": FakeRawSensor("brainbit", "BB1"),
    }
    config = BridgeConfig(
        devices={"eeg": DeviceRef(serial="BB1"), "emg": DeviceRef(serial="C1")},
        emg=EmgConfig(settle_s=0.0, cycle_tense_s=2.0, cycle_relax_s=2.0),
    )
    rec = FileRecorder(tmp_path, clock, lambda: WALL, threaded=False)
    source = HardwareSource(
        "darts", config, FakeBackend(list(raws.values())), clock, threaded=False, recorder=rec
    )
    for channel in source._channels.values():
        channel.sensor.connect()
    source.start_calibration("emg", "cycle")
    rng = np.random.default_rng(1)
    hz = raws["emg"].sampling_hz
    for i in range(100):
        tense = int(clock() // 2) % 2 == 1
        raws["emg"].emit_samples(
            (rng.standard_normal((hz // 10, 1)) * (2e-4 if tense else 3e-6)).tolist()
        )
        if i == 0:
            raws["eeg"].emit_samples(np.zeros((25, 4)).tolist())
        clock.advance(0.1)
        source.step()
    rec.drain()
    source.reset()
    source.close()
    rec.close()
    [folder] = own_folders(tmp_path)
    assert len(table(folder / "emg.csv")) == 100 * (hz // 10)
    assert len(table(folder / "eeg.csv")) == 25
    assert table(folder / "emg_envelope.csv")
    events = table(folder / "events.csv")
    names = [row["event"] for row in events]
    assert names[:3] == ["recording_start", "calibration_start", "calibration_end"]
    end = events[2]
    assert (end["signal"], end["step"], end["status"]) == ("emg", "cycle", "done")
    assert float(end["peak"]) > float(end["rest"]) > 0
    assert end["spread"]
    assert "calibration_reset" in names
    assert "C1" not in (folder / "events.csv").read_text(encoding="utf-8")


def test_record_limit_below_the_minimum_is_refused(tmp_path: Path) -> None:
    assert main(["--emulate", "--headless", "--record-limit-mb", "1"]) == 2


def test_bridge_records_launcher_marks_and_closes_files_on_stdin_eof(tmp_path: Path) -> None:
    config = tmp_path / "bridge.toml"
    config.write_text('[devices]\neeg = "BB1"\nemg = "C1"\n[debug]\neeg_trace = true\n', "utf-8")
    backend = FakeBackend([FakeRawSensor("brainbit", "BB1"), FakeRawSensor("callibri", "C1")])
    target = tmp_path / "recordings"
    args = ["--headless", "--port", "0", "--config", str(config), "--stop-on-stdin-eof"]
    code = main(
        [*args, "--record-dir", str(target)],
        backend_factory=lambda scan_s: backend,
        stdin=io.StringIO("game_start\nunknown\ngame_end\n"),
    )
    assert code == 0
    [folder] = own_folders(target)
    names = [row["event"] for row in table(folder / "events.csv")]
    assert names == ["recording_start", "game_start", "game_end", "recording_end"]
