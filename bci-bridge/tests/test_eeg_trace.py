from pathlib import Path

import pytest

from neurotlon_bridge.config import ConfigError, DebugConfig, load_config
from neurotlon_bridge.processing.trace import HEADER, CsvTraceWriter, TraceRow


def row(t: float = 1.0, reason: str = "ok") -> TraceRow:
    nan = float("nan")
    return (
        TraceRow(t, "live", 1.2, 0.4, False, True, reason)
        if reason == "ok"
        else TraceRow(t, "live", nan, nan, False, False, reason)
    )


def test_csv_writer_header_and_rows_without_personal_data(tmp_path: Path) -> None:
    path = tmp_path / "eeg-trace.csv"
    writer = CsvTraceWriter(path, wall_clock=lambda: 0.0)
    writer.write(row())
    writer.write(row(2.0, "ptp"))
    writer.close()
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[0] == HEADER
    assert len(lines) == 3
    assert lines[1].split(",")[1:] == ["1.000", "live", "1.2", "0.4", "0", "1", "ok", ""]
    assert lines[2].split(",")[1:] == ["2.000", "live", "", "", "0", "0", "ptp", ""]


def test_csv_writer_rotates_a_file_with_other_columns(tmp_path: Path) -> None:
    path = tmp_path / "eeg-trace.csv"
    path.write_text("wall_time,t_s,phase,rel_alpha\n1,2,live,0.2\n", encoding="utf-8")
    writer = CsvTraceWriter(path, wall_clock=lambda: 0.0)
    writer.write(row())
    writer.close()
    assert path.read_text(encoding="utf-8").splitlines()[0] == HEADER
    assert (tmp_path / "eeg-trace.old.csv").exists()


def test_csv_writer_rotates_at_the_size_limit(tmp_path: Path) -> None:
    path = tmp_path / "eeg-trace.csv"
    writer = CsvTraceWriter(path, max_bytes=1024)
    for i in range(200):
        writer.write(row(float(i)))
    writer.close()
    assert path.stat().st_size <= 1024 + 100
    old = tmp_path / "eeg-trace.old.csv"
    assert old.exists() and old.stat().st_size <= 1024 + 100
    assert path.read_text(encoding="utf-8").startswith(HEADER)


def test_csv_writer_restart_appends_without_second_header(tmp_path: Path) -> None:
    path = tmp_path / "eeg-trace.csv"
    for _ in range(2):
        writer = CsvTraceWriter(path)
        writer.write(row())
        writer.close()
    assert path.read_text(encoding="utf-8").count(HEADER) == 1


def test_csv_writer_survives_unwritable_path(tmp_path: Path) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    writer = CsvTraceWriter(blocker / "eeg-trace.csv")  # родитель - файл
    writer.write(row())  # не падает
    writer.write(row())


def test_csv_writer_rejects_tiny_limit(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        CsvTraceWriter(tmp_path / "x.csv", max_bytes=10)


def test_debug_section_defaults_off(tmp_path: Path) -> None:
    cfg = tmp_path / "bridge.toml"
    cfg.write_text("", encoding="utf-8")
    assert load_config(cfg).debug == DebugConfig(eeg_trace=False, eeg_trace_max_kb=2048)


def test_debug_section_parsed(tmp_path: Path) -> None:
    cfg = tmp_path / "bridge.toml"
    cfg.write_text("[debug]\neeg_trace = true\neeg_trace_max_kb = 64\n", encoding="utf-8")
    assert load_config(cfg).debug == DebugConfig(eeg_trace=True, eeg_trace_max_kb=64)


@pytest.mark.parametrize(
    "body",
    ["eeg_trace = 1", "eeg_trace = true\neeg_trace_max_kb = 0", "eeg_trace_max_kb = 1.5", "x = 1"],
)
def test_debug_section_rejects_bad_values(tmp_path: Path, body: str) -> None:
    cfg = tmp_path / "bridge.toml"
    cfg.write_text(f"[debug]\n{body}\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(cfg)
