"""Калибровка ЭЭГ блоками в движке и источнике: фазы, приём, запасная шкала, проба, запись меток,
сохранение на диск и сквозной путь по сокету. Сигнал синтетический: альфа 10 Гц и белый шум."""

import asyncio
import csv
import json
import logging
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from jsonschema import Draft202012Validator
from numpy.typing import NDArray

from neurotlon_bridge.calibration_store import FILE_NAME, EegScale, FileCalibrationStore
from neurotlon_bridge.config import BridgeConfig
from neurotlon_bridge.devices.fakes import FakeBackend, FakeClock, FakeRawSensor
from neurotlon_bridge.hardware_source import HardwareSource
from neurotlon_bridge.processing.alpha import AlphaConfig, AlphaEngine
from neurotlon_bridge.processing.eeg import (
    BlocksEngine,
    EegProcessor,
    PersistentEngine,
    TrialEngine,
)
from neurotlon_bridge.processing.eeg_blocks import FAILURE_REASONS, BlockSchedule
from neurotlon_bridge.processing.eeg_scale import SHORT_TRIAL_REASON
from neurotlon_bridge.processing.trace import HEADER, TraceRow
from neurotlon_bridge.recording import FileRecorder
from neurotlon_bridge.server import BridgeServer
from neurotlon_bridge.source import (
    NO_BLOCK_SCALE_REASON,
    NO_TRIAL_START_REASON,
    CalibrationProgress,
    CalibrationRefused,
)
from neurotlon_contracts.eeg_blocks import BLOCKS
from neurotlon_contracts.sensor_devices import DeviceRef

FS = 250
BATCH = 50  # 0,2 с
REST_UV = 14.0  # амплитуда альфы в покое
TASK_UV = 6.0  # на задаче «Внимание к цели» альфа падает
SCHEMA = json.loads(
    (Path(__file__).resolve().parents[2] / "shared" / "bridge-protocol.schema.json").read_text(
        encoding="utf-8"
    )
)
Signal = NDArray[np.float64]


def brain(seconds: float, alpha_uv: float | Signal, seed: int = 1) -> Signal:
    """Форма (n, 4) в вольтах."""
    rng = np.random.default_rng(seed)
    t = np.arange(round(seconds * FS)) / FS
    swing = 1.0 + 0.2 * np.sin(2 * np.pi * t / 3.7 + seed)
    wave = alpha_uv * swing * np.sin(2 * np.pi * 10 * t)
    return np.asarray((wave[:, None] + rng.normal(0, 3.0, (t.size, 4))) * 1e-6)


def recording(rest_uv: float = REST_UV, task_uv: float = TASK_UV, seed: int = 3) -> Signal:
    """Запись всего шага `blocks` и секунда сверх него."""
    schedule = BlockSchedule(FS)
    n = schedule.total_n + FS
    level = np.full(n, rest_uv)
    for index, phase in enumerate(BLOCKS):
        if phase == "task":
            level[index * schedule.slot_n : (index + 1) * schedule.slot_n] = task_uv
    return brain(n / FS, level, seed)


def spoiled() -> Signal:
    """Везде всплески: чистого покоя нет, запасную шкалу не построить."""
    data = recording()
    data[::100] += 900e-6
    return data


class Rows:
    def __init__(self) -> None:
        self.rows: list[TraceRow] = []

    def write(self, row: TraceRow) -> None:
        self.rows.append(row)


class Rig:
    def __init__(self) -> None:
        self.now = 100.0
        self.trace = Rows()
        self.proc = EegProcessor(self.engine, 20)

    def engine(self) -> AlphaEngine:
        return AlphaEngine(AlphaConfig(), FS, lambda: self.now, self.trace)

    def feed(self, data: Signal) -> list[CalibrationProgress]:
        seen: list[CalibrationProgress] = []
        for i in range(0, len(data), BATCH):
            self.now += len(data[i : i + BATCH]) / FS
            self.proc.push(data[i : i + BATCH])
            status = self.proc.calibration_status()
            if status is not None:
                seen.append(status)
        return seen

    def blocks(self, data: Signal | None = None, task: str = "attention") -> CalibrationProgress:
        self.proc.start_calibration("blocks", task=task)  # type: ignore[arg-type]
        return self.feed(recording() if data is None else data)[-1]

    def level(self, alpha_uv: float, seconds: float = 8.0) -> float:
        self.feed(brain(seconds, alpha_uv, seed=21))
        reading = self.proc.reading()
        assert reading.valid, reading.reason
        return reading.value


# --- шаг blocks ---


def test_alpha_engine_offers_blocks_trial_and_persistence() -> None:
    engine = Rig().engine()
    assert isinstance(engine, BlocksEngine)
    assert isinstance(engine, TrialEngine)
    assert isinstance(engine, PersistentEngine)


def test_blocks_report_countdown_phases_and_progress() -> None:
    rig = Rig()
    rig.proc.start_calibration("blocks")
    first = rig.proc.calibration_status()
    assert first is not None and first.status == "running"
    assert (first.step, first.segment, first.phase) == ("blocks", 1, "rest")
    assert (first.prep_left_s, first.phase_left_s, first.progress) == (3.0, 15.0, 0.0)
    seen = rig.feed(recording())
    running = [s for s in seen if s.status == "running"]
    assert {(s.segment, s.phase) for s in running} == {
        (1, "rest"),
        (2, "task"),
        (3, "rest"),
        (4, "task"),
    }
    second = next(s for s in running if s.segment == 2)
    assert second.prep_left_s is not None and second.phase_left_s == 15.0
    counted = next(s for s in running if s.segment == 2 and s.prep_left_s is None)
    assert counted.phase_left_s is not None and 0 < counted.phase_left_s <= 15
    progress = [s.progress for s in running]
    assert progress == sorted(progress) and 0.98 < progress[-1] < 1
    assert seen[-1] == CalibrationProgress("blocks", "done", 1.0)


def test_done_blocks_give_a_focused_scale() -> None:
    rig = Rig()
    assert rig.proc.eeg_task is None
    assert rig.blocks().status == "done"
    assert rig.proc.calibrated and rig.proc.focused
    assert rig.proc.eeg_task == "attention"
    saved = rig.proc.export_calibration()
    assert saved is not None
    assert (saved.task, saved.k, saved.z_hi_source) == ("attention", -1, "task")
    assert saved.focused and saved.auc is not None and saved.auc >= 0.7
    assert rig.level(REST_UV) < 0.25
    assert rig.level(TASK_UV) > 0.7


def test_count_task_takes_the_direction_from_the_data() -> None:
    rig = Rig()
    assert rig.blocks(recording(TASK_UV, REST_UV), "count").status == "done"
    saved = rig.proc.export_calibration()
    assert saved is not None and (saved.task, saved.k) == ("count", 1)


def test_failed_task_with_clean_rest_gives_a_fallback_scale() -> None:
    rig = Rig()
    status = rig.blocks(recording(REST_UV, REST_UV))
    assert (status.status, status.reason) == ("failed", FAILURE_REASONS["no_difference"])
    assert status.fallback
    assert rig.proc.calibrated and not rig.proc.focused
    assert rig.proc.eeg_task == "attention"
    saved = rig.proc.export_calibration()
    assert saved is not None and (saved.focused, saved.z_hi_source) == (False, "default")
    assert rig.level(2.0) > 0.7  # шкала по покою: альфа подавлена
    later = rig.proc.calibration_status()
    assert later is not None and later.status == "failed"  # итог не меняется от данных


def test_spoiled_recording_leaves_no_scale() -> None:
    rig = Rig()
    status = rig.blocks(spoiled())
    assert (status.status, status.reason) == ("failed", FAILURE_REASONS["noise"])
    assert not status.fallback
    assert not rig.proc.calibrated
    assert rig.proc.reading().reason == "not_calibrated"


def test_new_blocks_drop_the_previous_scale_and_abort_leaves_none() -> None:
    rig = Rig()
    rig.blocks()
    rig.proc.start_calibration("blocks")
    assert not rig.proc.calibrated and rig.proc.export_calibration() is None
    rig.feed(recording()[: 20 * FS])
    rig.proc.abort_calibration("связь с датчиком прервалась")
    status = rig.proc.calibration_status()
    assert status is not None and (status.status, status.fallback) == ("failed", False)
    assert not rig.proc.calibrated


def test_artifact_window_is_invalid_and_does_not_move_the_value() -> None:
    rig = Rig()
    rig.blocks()
    before = rig.level(TASK_UV)
    noisy = brain(0.2, TASK_UV)
    noisy[10] += 900e-6
    rig.feed(noisy)
    reading = rig.proc.reading()
    assert (reading.valid, reading.reason) == (False, "artifact")
    assert reading.value == pytest.approx(before, abs=0.05)


def test_muscle_noise_makes_the_window_invalid() -> None:
    rig = Rig()
    rig.blocks()
    data = brain(4, TASK_UV)
    t = np.arange(len(data)) / FS
    data += (20e-6 * np.sin(2 * np.pi * 80 * t))[:, None]
    rig.feed(data)
    assert rig.proc.reading().reason == "artifact"


def test_value_is_smoothed_over_about_a_second() -> None:
    rig = Rig()
    rig.blocks()
    low = rig.level(REST_UV)
    rig.feed(brain(1.0, 2.0, seed=31))
    assert rig.proc.reading().value < 0.8  # окно 2 с и EMA 1 с: не прыжком
    assert rig.level(2.0) > max(low, 0.9)


def test_data_gap_gives_stale_until_the_window_is_full() -> None:
    rig = Rig()
    rig.blocks()
    rig.level(REST_UV)
    rig.now += 1.0
    rig.feed(brain(0.4, REST_UV))
    assert rig.proc.reading().reason == "stale"


# --- прежний baseline ---


def test_deprecated_baseline_is_a_rest_only_scale() -> None:
    rig = Rig()
    rig.proc.start_calibration("baseline", 12)
    status = rig.feed(brain(13, REST_UV))[-1]
    assert (status.step, status.status) == ("baseline", "done")
    saved = rig.proc.export_calibration()
    assert saved is not None
    assert (saved.task, saved.k, saved.focused, saved.z_hi) == (None, -1, False, 1.0)
    assert rig.proc.calibrated and not rig.proc.focused and rig.proc.eeg_task is None
    assert rig.level(REST_UV) < 0.3 < 0.7 < rig.level(2.0)
    rig.proc.start_trial()
    result = rig.proc.end_trial()
    assert (result.applied, result.reason) == (False, NO_BLOCK_SCALE_REASON)


@pytest.mark.parametrize("seconds", [3.0, 12.0], ids=["short", "flat"])
def test_deprecated_baseline_without_clean_signal_fails(seconds: float) -> None:
    rig = Rig()
    rig.proc.start_calibration("baseline", seconds)
    data = brain(13, REST_UV) if seconds < 5 else np.zeros((13 * FS, 4))
    status = rig.feed(data)[-1]
    assert status.status == "failed" and status.reason is not None
    assert "повторите калибровку" in status.reason and len(status.reason) <= 200
    assert not rig.proc.calibrated


def test_focus_is_refused_and_keeps_the_scale() -> None:
    rig = Rig()
    rig.blocks()
    with pytest.raises(CalibrationRefused, match="шаг заменён шагом blocks"):
        rig.proc.start_calibration("focus", 20)
    assert rig.proc.calibrated


# --- проба ---


def trial(rig: Rig, seconds: float, alpha_uv: float) -> tuple[bool, str | None]:
    rig.proc.start_trial()
    rig.feed(brain(seconds, alpha_uv, seed=41))
    result = rig.proc.end_trial()
    return result.applied, result.reason


def test_trial_raises_the_upper_point() -> None:
    rig = Rig()
    rig.blocks(recording(REST_UV, 11.0))
    before = rig.proc.export_calibration()
    assert before is not None
    assert trial(rig, 35, 3.0) == (True, None)
    after = rig.proc.export_calibration()
    assert after is not None
    assert after.z_hi > before.z_hi and after.z_hi_source == "trial"
    assert (after.m_rest, after.z_b_p90) == (before.m_rest, before.z_b_p90)
    assert rig.proc.calibrated and rig.proc.focused


def test_short_or_dirty_trial_is_kept() -> None:
    rig = Rig()
    rig.blocks()
    before = rig.proc.export_calibration()
    assert trial(rig, 20, 3.0) == (False, SHORT_TRIAL_REASON)
    rig.proc.start_trial()
    data = brain(35, 3.0)
    data[::100] += 900e-6
    rig.feed(data)
    result = rig.proc.end_trial()
    assert not result.applied and "без помех" in str(result.reason)
    assert rig.proc.export_calibration() == before


def test_trial_without_start_or_scale_and_after_cancel() -> None:
    rig = Rig()
    assert rig.proc.end_trial().reason == NO_BLOCK_SCALE_REASON
    rig.proc.start_trial()
    assert rig.proc.end_trial().reason == NO_BLOCK_SCALE_REASON
    rig.blocks()
    assert rig.proc.end_trial().reason == NO_TRIAL_START_REASON
    rig.proc.start_trial()
    rig.feed(brain(35, 3.0))
    rig.proc.cancel_trial()
    assert rig.proc.end_trial().reason == NO_TRIAL_START_REASON


# --- метрики, метки, журнал ---


def test_metrics_rows_carry_s_emg_z_value_and_label() -> None:
    assert HEADER == "wall_time,t_s,phase,s,emg,z,value,valid,reason,label"
    rig = Rig()
    rig.blocks()
    labels = {r.label for r in rig.trace.rows if r.phase == "blocks"}
    assert {"prep1", "rest1", "prep2", "task2", "rest3", "task4"} <= labels
    rig.level(TASK_UV)
    last = rig.trace.rows[-1]
    assert last.phase == "live" and last.valid and last.reason == "ok"
    assert all(np.isfinite(x) for x in (last.s, last.emg, last.z, last.value))
    rig.proc.start_trial()
    rig.feed(brain(1, TASK_UV))
    assert rig.trace.rows[-1].label == "trial"


def test_engine_marks_blocks_result_and_trial() -> None:
    rig = Rig()
    rig.blocks()
    marks = rig.proc.drain_marks()
    names = [(m.name, m.label) for m in marks]
    assert names[:2] == [("block_start", "rest1"), ("block_end", "rest1")]
    assert ("block_start", "task4") in names and ("block_end", "task4") in names
    start = next(m for m in marks if m.name == "block_start")
    end = next(m for m in marks if m.name == "block_end")
    assert end.t - start.t == pytest.approx(15, abs=0.3)
    summary = [m for m in marks if m.name == "block_summary"]
    assert [m.label for m in summary] == ["rest1", "task2", "rest3", "task4"]
    assert summary[0].numbers["s_med"] > summary[1].numbers["s_med"]
    assert summary[0].numbers["clean"] >= 8 and "emg_med" in summary[0].numbers
    result = next(m for m in marks if m.name == "blocks_result")
    assert result.numbers["auc"] >= 0.7 and result.numbers["k"] == -1
    assert rig.proc.drain_marks() == []
    trial(rig, 35, 3.0)
    rig.proc.start_trial()
    rig.proc.cancel_trial()
    marks = rig.proc.drain_marks()
    assert [(m.name, m.status) for m in marks] == [
        ("trial_start", ""),
        ("trial_end", "applied"),
        ("trial_start", ""),
        ("trial_cancel", ""),
    ]
    assert marks[1].numbers["duration_s"] == pytest.approx(35, abs=0.1)
    assert marks[1].numbers["clean_s"] >= 15 and marks[1].numbers["z_hi"] >= 1


@pytest.mark.parametrize(
    ("data", "word"),
    [(None, "принята"), ("same", FAILURE_REASONS["no_difference"])],
    ids=["passed", "failed"],
)
def test_calibration_summary_goes_to_the_log(
    caplog: pytest.LogCaptureFixture, data: str | None, word: str
) -> None:
    rig = Rig()
    with caplog.at_level(logging.INFO):
        rig.blocks(None if data is None else recording(REST_UV, REST_UV))
    [line] = [r.getMessage() for r in caplog.records if "калибровка ЭЭГ" in r.getMessage()]
    assert word in line and "AUC" in line and "rest1" in line and "task4" in line


# --- источник на датчиках: диск и запись ---


class Bench:
    """`HardwareSource` на подделках SDK без потоков."""

    def __init__(self, tmp_path: Path, wall: list[float], record: bool = False) -> None:
        self.raws = [FakeRawSensor("brainbit", "BB-1"), FakeRawSensor("callibri", "C-1")]
        self.clock = FakeClock(10.0)
        self.recorder = (
            FileRecorder(tmp_path / "rec", self.clock, lambda: wall[0], threaded=False)
            if record
            else None
        )
        self.source = HardwareSource(
            "darts",
            BridgeConfig(devices={"eeg": DeviceRef(serial="BB-1"), "emg": DeviceRef(serial="C-1")}),
            FakeBackend(self.raws),
            self.clock,
            threaded=False,
            store=FileCalibrationStore(tmp_path),
            wall_clock=lambda: wall[0],
            recorder=self.recorder,
            eeg_trace=self.recorder,
        )
        self.source.start()
        deadline = time.monotonic() + 3
        while self.source.state("eeg") != "connected" and time.monotonic() < deadline:
            time.sleep(0.01)

    def feed(self, data: Signal, batch: int = BATCH) -> None:
        for i in range(0, len(data), batch):
            chunk = data[i : i + batch]
            self.clock.advance(len(chunk) / FS)
            self.raws[0].emit_samples(chunk.tolist())
            self.source.step()
            if self.recorder is not None:
                self.recorder.drain()


def saved(tmp_path: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((tmp_path / FILE_NAME).read_text(encoding="utf-8"))
    entry: dict[str, Any] = data["signals"]["eeg"]
    return entry


def test_scale_is_saved_restored_and_resaved_after_a_trial(tmp_path: Path) -> None:
    wall = [1_000_000.0]
    bench = Bench(tmp_path, wall)
    bench.source.start_blocks("attention")
    assert not (tmp_path / FILE_NAME).exists()
    bench.feed(recording(REST_UV, 11.0))
    first = saved(tmp_path)
    assert (first["metric"], first["task"], first["focused"]) == ("log_alpha", "attention", True)
    assert bench.source.is_focused("eeg") and bench.source.eeg_task() == "attention"
    bench.source.close()

    wall[0] += 600
    bench = Bench(tmp_path, wall)  # перезапуск моста
    assert bench.source.is_calibrated("eeg") and bench.source.is_focused("eeg")
    assert bench.source.eeg_task() == "attention"
    assert bench.source.calibration_status("eeg") is None
    bench.feed(brain(4, REST_UV))
    assert bench.source.read(0)["eeg"].valid
    assert bench.source.calibration_status("eeg") is None
    bench.source.start_trial()
    bench.feed(brain(35, 3.0))
    assert bench.source.end_trial().applied
    second = saved(tmp_path)
    assert second["z_hi_source"] == "trial" and second["z_hi"] > first["z_hi"]
    assert second["calibrated_at"] == first["calibrated_at"]  # проба не продлевает срок
    scale = FileCalibrationStore(tmp_path).load()
    assert scale is not None and isinstance(scale.signals["eeg"].scale, EegScale)
    bench.source.close()


def test_recording_gets_block_marks_trial_marks_and_numbers(tmp_path: Path) -> None:
    wall = [1_700_000_000.0]
    bench = Bench(tmp_path, wall, record=True)
    bench.source.start_blocks("attention")
    bench.feed(recording(), batch=250)
    bench.source.start_trial()
    bench.feed(brain(2, TASK_UV))
    assert not bench.source.end_trial().applied
    bench.source.start_trial()
    bench.source.cancel_trial()
    assert bench.recorder is not None
    bench.source.close()
    bench.recorder.close()
    [folder] = list((tmp_path / "rec").iterdir())
    with (folder / "events.csv").open(encoding="utf-8", newline="") as handle:
        events = list(csv.DictReader(handle))
    names = [(e["event"], e["label"]) for e in events]
    for expected in (
        ("calibration_start", ""),
        ("block_start", "rest1"),
        ("block_end", "task4"),
        ("block_summary", "rest3"),
        ("blocks_result", ""),
        ("calibration_end", ""),
        ("trial_start", ""),
        ("trial_end", ""),
        ("trial_cancel", ""),
    ):
        assert expected in names
    end = next(e for e in events if e["event"] == "calibration_end")
    assert end["status"] == "done" and end["k"] == "-1" and end["focused"] == "1"
    assert float(end["auc"]) >= 0.7 and float(end["z_hi"]) >= 1 and end["m_rest"]
    kept = next(e for e in events if e["event"] == "trial_end")
    assert (kept["status"], kept["reason"]) == ("kept", SHORT_TRIAL_REASON)
    with (folder / "eeg_metrics.csv").open(encoding="utf-8", newline="") as handle:
        metrics = list(csv.DictReader(handle))
    assert {"s", "emg", "z", "value", "label"} <= set(metrics[0])
    assert "BB-1" not in (folder / "events.csv").read_text(encoding="utf-8")


# --- сквозной путь по сокету ---


def test_blocks_and_trial_over_the_socket(tmp_path: Path) -> None:
    bench = Bench(tmp_path, [1_000_000.0])
    validator = Draft202012Validator(SCHEMA)

    async def main() -> None:
        server = BridgeServer(bench.source, port=0, rate_hz=200, calibration_interval_s=0.0)
        await server.start()
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", server.port)

            async def message(kind: str) -> dict[str, Any]:
                while True:
                    line = await asyncio.wait_for(reader.readline(), 5)
                    msg: dict[str, Any] = json.loads(line)
                    validator.validate(msg)
                    if msg["type"] == kind:
                        return msg

            async def send(**fields: Any) -> None:
                writer.write(json.dumps(fields).encode() + b"\n")
                await writer.drain()

            async def until(check: Callable[[], bool]) -> None:
                deadline = time.monotonic() + 5
                while not check() and time.monotonic() < deadline:
                    await asyncio.sleep(0.01)
                assert check()

            hello = await message("hello")
            assert {"eeg_blocks", "eeg_trial"} <= set(hello["features"])
            assert "eeg_focus" not in hello["features"]
            assert hello["focused"] == [] and "eeg_task" not in hello
            await send(type="calibrate", signal="eeg", step="blocks")
            first = await message("calibration")
            assert (first["status"], first["segment"], first["phase"]) == ("running", 1, "rest")
            assert first["prep_left_s"] == 3
            await feed(recording(), message)
            await send(type="trial", signal="eeg", event="start")
            await send(type="calibrate", signal="eeg", step="focus")
            refused = await message("calibration")
            while refused["step"] != "focus":
                refused = await message("calibration")
            assert refused["reason"] == "шаг заменён шагом blocks"
            bench.feed(brain(35, 3.0))
            await send(type="trial", signal="eeg", event="end")
            assert await message("trial") == {"type": "trial", "signal": "eeg", "event": "applied"}
            await send(type="trial", signal="eeg", event="end")
            kept = await message("trial")
            assert (kept["event"], kept["reason"]) == ("kept", NO_TRIAL_START_REASON)
            await send(type="trial", signal="eeg", event="start")
            await send(type="trial", signal="eeg", event="end")
            assert (await message("trial"))["reason"] == SHORT_TRIAL_REASON
            # обрыв посреди пробы отменяет её
            await send(type="trial", signal="eeg", event="start")
            writer.close()
            await until(lambda: not server.has_client)
            assert bench.source.end_trial().reason == NO_TRIAL_START_REASON

            reader, writer = await asyncio.open_connection("127.0.0.1", server.port)
            hello = await message("hello")
            assert hello["eeg_task"] == "attention" and hello["focused"] == ["eeg"]
            assert "eeg" in hello["calibrated"]
            writer.close()
        finally:
            await server.stop()

    async def feed(data: Signal, message: Callable[[str], Awaitable[dict[str, Any]]]) -> None:
        phases: set[tuple[int, str]] = set()
        for i in range(0, len(data), 250):
            bench.feed(data[i : i + 250], batch=250)
            status = bench.source.calibration_status("eeg")
            assert status is not None
            if status.status == "running":
                msg = await message("calibration")
                if msg["status"] == "running":
                    phases.add((msg["segment"], msg["phase"]))
        assert {p for _, p in phases} == {"rest", "task"}
        msg = await message("calibration")
        while msg["status"] == "running":
            msg = await message("calibration")
        assert msg["status"] == "done" and "fallback" not in msg

    asyncio.run(main())
    bench.source.close()
