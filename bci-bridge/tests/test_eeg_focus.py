"""Две фазы калибровки ЭЭГ: бета/альфа на синтетике, отказы, сохранение, мост, эмулятор."""

import asyncio
import json
import time
from pathlib import Path

import numpy as np
import pytest
from jsonschema import Draft202012Validator
from numpy.typing import NDArray

from neurotlon_bridge import protocol
from neurotlon_bridge.calibration_store import (
    FILE_NAME,
    CalibrationRecord,
    EegScale,
    FileCalibrationStore,
    Stamped,
    parse_record,
    record_problem,
    same_scale,
)
from neurotlon_bridge.client import BridgeClient
from neurotlon_bridge.config import BridgeConfig, ConfigError, parse_config
from neurotlon_bridge.devices.fakes import FakeBackend, FakeRawSensor
from neurotlon_bridge.emulator import EmulatedSource
from neurotlon_bridge.hardware_source import HardwareSource
from neurotlon_bridge.processing.alpha import (
    AlphaConfig,
    AlphaEngine,
    channel_metrics,
    focus_level,
    focus_value,
    rest_ratio,
)
from neurotlon_bridge.processing.eeg import EegBounds, EegProcessor, EegResult, RatioScale
from neurotlon_bridge.processing.trace import HEADER, CsvTraceWriter, TraceRow
from neurotlon_bridge.server import BridgeServer, BridgeThread
from neurotlon_bridge.source import CalibrationRefused, CalibrationStep, EegMethod
from neurotlon_contracts.sensor_devices import DeviceRef

FS = 250
BATCH = 50
BRIDGE_SCHEMA = json.loads(
    (Path(__file__).resolve().parents[2] / "shared" / "bridge-protocol.schema.json").read_text(
        encoding="utf-8"
    )
)


def brain(seconds: float, alpha_uv: float, beta_uv: float, seed: int = 1) -> NDArray[np.float64]:
    """Форма (n, 4) в вольтах: альфа 10 Гц с плавающей амплитудой, бета 20 Гц, шум."""
    rng = np.random.default_rng(seed)
    t = np.arange(round(seconds * FS)) / FS
    swing = 1.0 + 0.3 * np.sin(2 * np.pi * t / 3.7 + seed)
    wave = alpha_uv * swing * np.sin(2 * np.pi * 10 * t) + beta_uv * np.sin(2 * np.pi * 20 * t)
    return np.asarray((wave[:, None] + rng.normal(0, 1.0, (t.size, 4))) * 1e-6)


REST = (14.0, 4.0)  # (альфа, бета), мкВ
TASK = (6.0, 8.0)


class Rig:
    def __init__(self) -> None:
        self.now = 0.0
        self.proc = EegProcessor(lambda: AlphaEngine(AlphaConfig(), FS, lambda: self.now), 20)
        self.seed = 0

    def feed(self, seconds: float, mix: tuple[float, float]) -> EegResult | None:
        self.seed += 1
        data = brain(seconds, mix[0], mix[1], self.seed)
        for i in range(0, len(data), BATCH):
            self.now += BATCH / FS
            self.proc.push(data[i : i + BATCH])
        return None

    def baseline(self, mix: tuple[float, float] = REST) -> None:
        self.proc.start_calibration("baseline", 20)
        self.feed(21, mix)
        assert self.status() == ("baseline", "done")

    def focus(self, mix: tuple[float, float] = TASK) -> None:
        self.proc.start_calibration("focus", 20)
        self.feed(21, mix)

    def status(self) -> tuple[str, str]:
        status = self.proc.calibration_status()
        assert status is not None
        return status.step, status.status

    def reason(self) -> str:
        status = self.proc.calibration_status()
        assert status is not None and status.reason is not None
        return status.reason

    def level(self, mix: tuple[float, float]) -> float:
        values = []
        self.feed(3, mix)
        for _ in range(8):
            self.feed(0.4, mix)
            values.append(self.proc.reading().value)
        return float(np.median(values))


def test_beta_alpha_grows_when_alpha_falls_and_beta_rises() -> None:
    cfg = AlphaConfig()
    rest = channel_metrics(brain(2, *REST)[:, 0] * 1e6, FS, cfg)
    task = channel_metrics(brain(2, *TASK)[:, 0] * 1e6, FS, cfg)
    assert task.beta_alpha > 3 * rest.beta_alpha
    assert task.beta_alpha_theta < task.beta_alpha
    assert 0.0 <= rest.theta < 0.2


def test_two_phases_give_zero_at_rest_and_one_at_task() -> None:
    rig = Rig()
    rig.baseline()
    rig.focus()
    assert rig.status() == ("focus", "done")
    bounds = rig.proc.export_calibration()
    assert bounds is not None and bounds.ratio is not None and bounds.ratio.task is not None
    assert bounds.ratio.task > bounds.ratio.rest
    assert rig.level(REST) < 0.2
    assert rig.level(TASK) > 0.8
    assert 0.1 < rig.level((9.0, 6.0)) < 0.8


def test_baseline_alone_keeps_the_relative_alpha_scale() -> None:
    rig = Rig()
    rig.baseline()
    bounds = rig.proc.export_calibration()
    assert bounds is not None and bounds.ratio is not None and bounds.ratio.task is None
    metrics = channel_metrics(brain(2, 6.0, 4.0)[:, 0] * 1e6, FS, AlphaConfig())
    assert metrics.rel_alpha < bounds.low  # альфа подавлена: старая шкала даёт единицу
    assert rig.level((3.0, 4.0)) > 0.9


@pytest.mark.parametrize("mix", [REST, (20.0, 2.0)], ids=["same", "lower"])
def test_task_not_above_rest_fails_and_keeps_baseline(mix: tuple[float, float]) -> None:
    rig = Rig()
    rig.baseline()
    before = rig.proc.export_calibration()
    rig.focus(mix)
    assert rig.status() == ("focus", "failed")
    assert "поко" in rig.reason() and len(rig.reason()) <= 200
    assert rig.proc.calibrated
    assert rig.proc.export_calibration() == before


def test_focus_can_be_repeated_after_failure() -> None:
    rig = Rig()
    rig.baseline()
    rig.focus(REST)
    rig.focus(TASK)
    assert rig.status() == ("focus", "done")


def test_new_focus_drops_the_previous_task_level() -> None:
    rig = Rig()
    rig.baseline()
    rig.focus()
    rig.proc.start_calibration("focus", 20)
    bounds = rig.proc.export_calibration()
    assert bounds is not None and bounds.ratio is not None and bounds.ratio.task is None
    assert rig.status() == ("focus", "running")


def test_new_baseline_drops_both_phases() -> None:
    rig = Rig()
    rig.baseline()
    rig.focus()
    rig.proc.start_calibration("baseline", 20)
    assert rig.proc.export_calibration() is None
    assert not rig.proc.calibrated


@pytest.mark.parametrize("state", ["empty", "running"])
def test_focus_without_successful_baseline_is_refused(state: str) -> None:
    rig = Rig()
    if state == "running":
        rig.proc.start_calibration("baseline", 20)
    before = rig.proc.calibration_status()
    with pytest.raises(CalibrationRefused, match="baseline"):
        rig.proc.start_calibration("focus", 20)
    assert rig.proc.calibration_status() == before


def test_focus_progress_and_abort_keep_baseline() -> None:
    rig = Rig()
    rig.baseline()
    rig.proc.start_calibration("focus", 20)
    rig.feed(10, TASK)
    status = rig.proc.calibration_status()
    assert status is not None and status.progress == pytest.approx(0.5, abs=0.05)
    rig.proc.abort_calibration("связь с датчиком прервалась")
    assert rig.status() == ("focus", "failed")
    rig.feed(15, TASK)
    assert rig.status() == ("focus", "failed")
    assert rig.proc.calibrated


def test_artifacts_during_focus_are_not_counted() -> None:
    rig = Rig()
    rig.baseline()
    rig.proc.start_calibration("focus", 20)
    noisy = brain(21, 6, 8)
    noisy[::100] += 500e-6
    for i in range(0, len(noisy), BATCH):
        rig.now += BATCH / FS
        rig.proc.push(noisy[i : i + BATCH])
    assert rig.status() == ("focus", "failed")
    assert "мало значений" in rig.reason()


def test_short_focus_collects_only_task_windows() -> None:
    rig = Rig()
    rig.baseline()
    rig.proc.start_calibration("focus", 5)
    rig.feed(5.2, TASK)
    assert rig.status() == ("focus", "done")


def test_focus_level_criteria() -> None:
    cfg = AlphaConfig()
    rest = RatioScale(1.0, 0.2)
    assert focus_level(rest, [1.5] * 20, cfg) == pytest.approx(1.5)
    for values in ([1.0] * 20, [0.8] * 20, [1.05] * 20, [1.5] * 3):
        with pytest.raises(ValueError):
            focus_level(rest, values, cfg)
    with pytest.raises(ValueError):  # прирост есть, но тонет в разбросе
        focus_level(RatioScale(1.0, 2.0), [1.2] * 20, cfg)
    assert rest_ratio([1.0] * 3, cfg) is None
    assert (focus_value(0.5, 1.0, 2.0), focus_value(1.5, 1.0, 2.0)) == (0.0, 0.5)
    assert focus_value(5.0, 1.0, 2.0) == 1.0


@pytest.mark.parametrize(
    "bad",
    [
        {"beta_low_hz": 30.0},
        {"theta_low_hz": 9.0},
        {"focus_task_pct": 101.0},
        {"focus_min_gain": 0.9},
        {"focus_min_separation": -1.0},
    ],
)
def test_focus_settings_are_checked(bad: dict[str, float]) -> None:
    with pytest.raises(ValueError):
        AlphaConfig(**bad)  # type: ignore[arg-type]


# --- сохранение ---


@pytest.mark.parametrize("task", [None, 1.9])
def test_both_scales_survive_the_file(tmp_path: Path, task: float | None) -> None:
    scale = EegScale(0.1, 0.4, 250.0, RatioScale(0.6, 0.1, task))
    record = CalibrationRecord("alpha", {"eeg": Stamped(scale, 100.0)})
    store = FileCalibrationStore(tmp_path)
    store.save(record)
    assert store.load() == record
    assert json.loads((tmp_path / FILE_NAME).read_text("utf-8"))["schema_version"] == 3


def test_restored_two_phase_scale_works_without_new_calibration() -> None:
    rig = Rig()
    rig.baseline()
    rig.focus()
    bounds = rig.proc.export_calibration()
    assert bounds is not None
    fresh = Rig()
    assert fresh.proc.restore_calibration(bounds)
    assert fresh.proc.calibrated
    assert fresh.level(REST) < 0.2 and fresh.level(TASK) > 0.8


def test_focus_works_on_a_restored_baseline() -> None:
    rig = Rig()
    rig.baseline()
    bounds = rig.proc.export_calibration()
    assert bounds is not None
    fresh = Rig()
    fresh.proc.restore_calibration(bounds)
    fresh.focus()
    assert fresh.status() == ("focus", "done")


@pytest.mark.parametrize(
    "ratio",
    [RatioScale(0.0, 0.1), RatioScale(1.0, -1.0), RatioScale(1.0, 0.1, 1.0)],
)
def test_bad_ratio_is_rejected(ratio: RatioScale) -> None:
    record = CalibrationRecord("alpha", {"eeg": Stamped(EegScale(0.1, 0.4, 250.0, ratio), 0.0)})
    assert record_problem(
        record, now=1.0, ttl_s=10.0, signals=("eeg",), eeg_method="alpha", eeg_fs=250.0, emg_fs=1000
    )
    assert not Rig().proc.restore_calibration(EegBounds(0.1, 0.4, ratio))


def test_old_file_version_is_not_restored() -> None:
    with pytest.raises(ValueError):
        parse_record('{"schema_version": 2, "eeg_method": "alpha", "signals": {}}')


def test_task_level_does_not_extend_the_ttl() -> None:
    baseline = EegScale(0.1, 0.4, 250.0, RatioScale(0.6, 0.1))
    focused = EegScale(0.1, 0.4, 250.0, RatioScale(0.6, 0.1, 1.5))
    assert same_scale(baseline, focused)
    assert not same_scale(baseline, EegScale(0.1, 0.4, 250.0, RatioScale(0.7, 0.1)))


# --- эмулятор и сервер ---


class FakeClock:
    now = 0.0

    def __call__(self) -> float:
        return self.now


def test_emulator_runs_focus_only_after_baseline() -> None:
    clock = FakeClock()
    src = EmulatedSource("darts", clock)
    with pytest.raises(CalibrationRefused):
        src.start_calibration("eeg", "focus")
    src.start_calibration("eeg", "baseline", duration_s=5)
    with pytest.raises(CalibrationRefused):
        src.start_calibration("eeg", "focus")
    clock.now += 6
    for _ in range(2):  # повтор focus разрешён
        src.start_calibration("eeg", "focus", duration_s=8)
        clock.now += 4
        status = src.calibration_status("eeg")
        assert status is not None and (status.step, status.progress) == ("focus", 0.5)
        clock.now += 5
        status = src.calibration_status("eeg")
        assert status is not None and status.status == "done"


async def talk(server: BridgeServer, requests: list[dict[str, object]]) -> list[dict[str, object]]:
    """Отправить запросы и собрать по одному ответу `calibration` на каждый."""
    await server.start()
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", server.port)
        answers = [json.loads(await reader.readline())]
        for request in requests:
            writer.write(json.dumps(request).encode() + b"\n")
            while True:
                message = json.loads(await asyncio.wait_for(reader.readline(), 5))
                if message["type"] == "calibration" and message["step"] == request["step"]:
                    answers.append(message)
                    break
        writer.close()
        return answers
    finally:
        await server.stop()


FOCUS: dict[str, object] = {"type": "calibrate", "signal": "eeg", "step": "focus"}


def test_server_answers_failed_to_focus_without_baseline_every_time() -> None:
    server = BridgeServer(EmulatedSource("darts", FakeClock()), port=0)
    _, first, second = asyncio.run(talk(server, [FOCUS, FOCUS]))
    for answer in (first, second):
        assert answer["status"] == "failed" and "baseline" in str(answer["reason"])


def test_server_with_emotions_refuses_focus_with_a_reason() -> None:
    server = BridgeServer(EmulatedSource("darts", FakeClock()), port=0, eeg_method="emotions")
    hello, answer = asyncio.run(talk(server, [FOCUS]))
    assert "eeg_focus" not in hello["features"]  # type: ignore[operator]
    assert answer["status"] == "failed" and "emotions" in str(answer["reason"])


def test_server_passes_duration_to_focus() -> None:
    clock = FakeClock()
    src = EmulatedSource("darts", clock)
    src.start_calibration("eeg", "baseline", duration_s=5)
    clock.now += 6
    server = BridgeServer(src, port=0)
    asyncio.run(talk(server, [FOCUS | {"duration_s": 10}]))
    clock.now += 5
    status = src.calibration_status("eeg")
    assert status is not None and status.progress == pytest.approx(0.5)


# --- журнал ---


def test_trace_has_ratio_columns_and_rotates_a_file_with_other_columns(tmp_path: Path) -> None:
    path = tmp_path / "eeg-trace.csv"
    path.write_text("wall_time,t_s,phase\n1,2,live\n", encoding="utf-8")
    writer = CsvTraceWriter(path, wall_clock=lambda: 0.0)
    writer.write(TraceRow(1.0, "focus", 0.2, 0.5, True, "ok", 0.1, 0.3, 0.8, 0.15, 0.5, 0.6, 1.4))
    writer.close()
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[0] == HEADER
    assert lines[1].endswith(",0.8,0.15,0.5,0.6,1.4")
    assert (tmp_path / "eeg-trace.old.csv").exists()


def test_engine_traces_the_focus_phase() -> None:
    rows: list[TraceRow] = []

    class Sink:
        def write(self, row: TraceRow) -> None:
            rows.append(row)

    now = [0.0]
    proc = EegProcessor(lambda: AlphaEngine(AlphaConfig(), FS, lambda: now[0], Sink()), 20)
    for step, mix in (("baseline", REST), ("focus", TASK)):
        proc.start_calibration(step, 20)  # type: ignore[arg-type]
        data = brain(23, *mix)
        for i in range(0, len(data), BATCH):
            now[0] += BATCH / FS
            proc.push(data[i : i + BATCH])
    assert {"calibrating", "focus", "live"} <= {r.phase for r in rows}
    last = rows[-1]
    assert last.beta_alpha > last.rest_ratio and last.task_ratio > last.rest_ratio
    assert np.isfinite(last.theta) and np.isfinite(last.beta_alpha_theta)


# --- hello.focused ---


@pytest.mark.parametrize("focused", [(), ("eeg",)])
def test_hello_focused_roundtrip_matches_schema(focused: tuple[str, ...]) -> None:
    hello = protocol.Hello((("eeg", "connected"),), features=("eeg_focus",), focused=focused)
    data = protocol.to_dict(hello)
    Draft202012Validator(BRIDGE_SCHEMA).validate(data)
    assert data["focused"] == list(focused)
    assert protocol.decode(protocol.encode(hello)) == hello


def test_hello_without_focused_has_no_field() -> None:
    assert "focused" not in protocol.to_dict(protocol.Hello((("emg", "connected"),)))
    line = (
        '{"type":"hello","protocol":1,"signals":[{"name":"eeg","state":"connected"}],'
        '"focused":["gaze","eeg"]}'
    )
    decoded = protocol.decode(line)
    assert isinstance(decoded, protocol.Hello) and decoded.focused == ("eeg",)


class FocusedSource(EmulatedSource):
    def is_focused(self, signal: str) -> bool:
        return signal == "eeg"


@pytest.mark.parametrize(("method", "expected"), [("alpha", ("eeg",)), ("emotions", None)])
def test_client_learns_focused_from_hello(
    method: EegMethod, expected: tuple[str, ...] | None
) -> None:
    server = BridgeServer(FocusedSource("darts", time.monotonic), port=0, eeg_method=method)
    thread = BridgeThread(server)
    thread.start()
    client = BridgeClient(port=server.port)
    try:
        deadline = time.monotonic() + 5
        while not client.features and time.monotonic() < deadline:
            time.sleep(0.01)
        assert client.focused("eeg") is (expected is not None)
        assert not client.focused("emg")
        client.reset()
        assert not client.focused("eeg")
    finally:
        client.close()
        thread.stop()


def test_baseline_without_ratio_has_its_own_refusal_reason() -> None:
    rig = Rig()
    assert rig.proc.restore_calibration(EegBounds(0.1, 0.4))
    with pytest.raises(CalibrationRefused, match="бета/альфа"):
        rig.proc.start_calibration("focus", 20)


def test_beta_above_the_filter_band_is_a_config_error() -> None:
    with pytest.raises(ConfigError, match="band_high_hz"):
        parse_config({"alpha": {"band_high_hz": 25.0}})
    with pytest.raises(ConfigError, match="band_high_hz"):
        parse_config({"alpha": {"beta_high_hz": 45.0}})


# --- HardwareSource: запись файла на focus ---


def test_hardware_source_saves_focus_result_and_keeps_baseline_time(tmp_path: Path) -> None:
    raws = [FakeRawSensor("brainbit", "BB-1"), FakeRawSensor("callibri", "C-1")]
    now = [10.0]
    wall = [1_000_000.0]
    config = BridgeConfig(devices={"eeg": DeviceRef(serial="BB-1"), "emg": DeviceRef(serial="C-1")})
    store = FileCalibrationStore(tmp_path)

    def start() -> HardwareSource:
        source = HardwareSource(
            "darts",
            config,
            FakeBackend(raws),
            lambda: now[0],
            threaded=False,
            store=store,
            wall_clock=lambda: wall[0],
        )
        source.start()
        deadline = time.monotonic() + 3
        while source.state("eeg") != "connected" and time.monotonic() < deadline:
            time.sleep(0.01)
        return source

    source = start()

    def run(step: CalibrationStep, mix: tuple[float, float]) -> None:
        source.start_calibration("eeg", step, duration_s=10)
        data = brain(11, *mix)
        for i in range(0, len(data), BATCH):
            now[0] += BATCH / FS
            raws[0].emit_samples(data[i : i + BATCH].tolist())
            source.step()

    def saved() -> Stamped:
        record = store.load()
        assert record is not None
        return record.signals["eeg"]

    def task() -> float | None:
        scale = saved().scale
        assert isinstance(scale, EegScale) and scale.ratio is not None
        return scale.ratio.task

    run("baseline", REST)
    measured_at = saved().at
    assert task() is None and not source.is_focused("eeg")
    wall[0] += 100
    run("focus", TASK)
    assert task() is not None and source.is_focused("eeg")
    assert saved().at == measured_at  # срок годности считается от baseline
    source.close()
    source = start()  # перезапуск моста: двухфазная шкала восстановлена
    assert source.is_focused("eeg") and source.is_calibrated("eeg")
    assert not source.is_focused("emg")
    wall[0] += 100
    run("focus", REST)
    status = source.calibration_status("eeg")
    assert status is not None and status.status == "failed"
    assert task() is None and not source.is_focused("eeg") and source.is_calibrated("eeg")
    assert saved().at == measured_at
    source.close()
