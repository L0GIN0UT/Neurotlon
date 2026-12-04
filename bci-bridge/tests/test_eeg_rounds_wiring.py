"""Круги калибровки в движке, обработчике, протоколе и на сокете."""

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from jsonschema import Draft202012Validator
from numpy.typing import NDArray

from neurotlon_bridge import protocol
from neurotlon_bridge.processing.alpha import AlphaConfig, AlphaEngine
from neurotlon_bridge.processing.eeg import EegProcessor
from neurotlon_bridge.processing.eeg_blocks import BlockSchedule
from neurotlon_bridge.processing.eeg_rounds import CANDIDATE_REASON
from neurotlon_bridge.server import BridgeServer, features_for
from neurotlon_bridge.source import BlockRound, CalibrationProgress
from neurotlon_contracts.eeg_blocks import BLOCKS

SCHEMA = json.loads(
    (Path(__file__).resolve().parents[2] / "shared" / "bridge-protocol.schema.json").read_text(
        encoding="utf-8"
    )
)
FS = 250
BATCH = 50
REST_UV = 14.0
TASK_UV = 6.0
Signal = NDArray[np.float64]


def recording(rest_uv: float = REST_UV, task_uv: float = TASK_UV, seed: int = 3) -> Signal:
    """Запись всего шага `blocks` в вольтах и секунда сверх него."""
    schedule = BlockSchedule(FS)
    n = schedule.total_n + FS
    level = np.full(n, rest_uv)
    for index, phase in enumerate(BLOCKS):
        if phase == "task":
            level[index * schedule.slot_n : (index + 1) * schedule.slot_n] = task_uv
    rng = np.random.default_rng(seed)
    t = np.arange(n) / FS
    wave = level * (1.0 + 0.2 * np.sin(2 * np.pi * t / 3.7 + seed)) * np.sin(2 * np.pi * 10 * t)
    return np.asarray((wave[:, None] + rng.normal(0, 3.0, (n, 4))) * 1e-6)


def spoiled() -> Signal:
    data = recording()
    data[::100] += 900e-6
    return data


class Rig:
    def __init__(self) -> None:
        self.now = 100.0
        self.proc = EegProcessor(lambda: AlphaEngine(AlphaConfig(), FS, lambda: self.now), 20)

    def feed(self, data: Signal) -> list[CalibrationProgress]:
        seen: list[CalibrationProgress] = []
        for i in range(0, len(data), BATCH):
            self.now += len(data[i : i + BATCH]) / FS
            self.proc.push(data[i : i + BATCH])
            status = self.proc.calibration_status()
            if status is not None:
                seen.append(status)
        return seen


def circle(
    rig: Rig, number: int, verify: bool = False, task_uv: float = TASK_UV, seed: int = 3
) -> CalibrationProgress:
    rig.proc.start_calibration("blocks", task="attention", round_=BlockRound(number, verify))
    return rig.feed(recording(REST_UV, task_uv, seed))[-1]


def test_two_rounds_confirm_the_calibration() -> None:
    rig = Rig()
    first = circle(rig, 1)
    assert (first.status, first.verdict, first.reason) == ("failed", "candidate", CANDIDATE_REASON)
    assert first.fallback and rig.proc.calibrated and not rig.proc.focused
    second = circle(rig, 2, verify=True, seed=4)
    assert (second.status, second.verdict, second.verify) == ("done", "confirmed", True)
    assert second.pooled_auc is not None and second.auc is not None
    assert rig.proc.focused
    saved = rig.proc.export_calibration()
    assert saved is not None and saved.auc == pytest.approx(second.pooled_auc)


@pytest.mark.parametrize(
    "forget",
    [
        lambda rig: rig.proc.reset(),
        lambda rig: rig.proc.start_calibration("blocks"),  # шаг без кругов
        lambda rig: circle(rig, 1, task_uv=REST_UV),  # новая серия
    ],
    ids=["reset", "plain", "first"],
)
def test_the_series_is_forgotten(forget: Any) -> None:
    rig = Rig()
    circle(rig, 1)
    forget(rig)
    assert circle(rig, 2, verify=True, seed=4).verify is False


def test_aborted_round_keeps_the_candidate() -> None:
    rig = Rig()
    circle(rig, 1)
    rig.proc.start_calibration("blocks", round_=BlockRound(2, True))
    rig.feed(recording()[:5000])
    rig.proc.abort_calibration("связь с датчиком прервалась")
    status = rig.proc.calibration_status()
    assert status is not None and status.verdict is None
    assert circle(rig, 2, verify=True, seed=4).verdict == "confirmed"


def test_round_without_scale_closes_the_engine() -> None:
    rig = Rig()
    rig.proc.start_calibration("blocks", round_=BlockRound(1))
    status = rig.feed(spoiled())[-1]
    assert (status.verdict, status.fallback) == ("disturbed", False)
    assert not rig.proc.calibrated


def test_marks_and_log_carry_the_round(caplog: pytest.LogCaptureFixture) -> None:
    rig = Rig()
    circle(rig, 1)
    rig.proc.drain_marks()
    with caplog.at_level(logging.INFO):
        circle(rig, 2, verify=True, seed=4)
    marks = rig.proc.drain_marks()
    start = next(m for m in marks if m.name == "block_start")
    assert (start.numbers["round"], start.numbers["verify"]) == (2.0, 1.0)
    result = next(m for m in marks if m.name == "blocks_result")
    assert result.status == "confirmed" and result.label == "verify"
    assert {"round", "verify", "auc", "pooled_auc", "k"} <= set(result.numbers)
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "круг 2 (проверочный)" in text and "confirmed" in text and "общий AUC" in text


@pytest.mark.parametrize(
    "message",
    [
        protocol.Calibrate("eeg", "blocks", task="attention", round=1),
        protocol.Calibrate("eeg", "blocks", dot_speed=0.8976, round=3, verify=True),
        protocol.Calibration(
            "eeg", "blocks", "failed", reason="x", fallback=True, verdict="weak", verify=False
        ),
        protocol.Calibration(
            "eeg", "blocks", "done", verdict="confirmed", verify=True, auc=0.73, pooled_auc=0.75
        ),
    ],
)
def test_round_messages_survive_the_wire(message: protocol.Message) -> None:
    Draft202012Validator(SCHEMA).validate(protocol.to_dict(message))
    assert protocol.decode(protocol.encode(message)) == message


@pytest.mark.parametrize(
    "extra",
    [{"round": -1}, {"round": "2"}, {"round": 1.5}, {"verify": True}],
    ids=["negative", "text", "fraction", "no-round"],
)
def test_bad_round_fields(extra: dict[str, Any]) -> None:
    line = json.dumps({"type": "calibrate", "signal": "eeg", "step": "blocks", **extra})
    if extra == {"verify": True}:
        found = protocol.decode(line)
        assert isinstance(found, protocol.Calibrate) and found.verify is None
        return
    with pytest.raises(ValueError):
        protocol.decode(line)


def test_unity_style_empty_round_fields_are_absent() -> None:
    line = '{"type":"calibrate","signal":"eeg","step":"blocks","round":0,"verify":false}'
    found = protocol.decode(line)
    assert isinstance(found, protocol.Calibrate)
    assert (found.round, found.verify) == (None, None)


def test_unknown_verdict_does_not_break_the_message() -> None:
    line = (
        '{"type":"calibration","signal":"eeg","step":"blocks","status":"failed",'
        '"reason":"x","verdict":"new"}'
    )
    found = protocol.decode(line)
    assert isinstance(found, protocol.Calibration) and found.verdict is None


def test_rounds_are_announced_with_blocks() -> None:
    assert "eeg_rounds" in features_for(("eeg", "emg"), "alpha")
    assert "eeg_rounds" not in features_for(("eeg", "emg"), "emotions")
    assert "eeg_rounds" not in features_for(("emg",), None)


class Spy:
    """Источник, который только запоминает запрос шага."""

    def __init__(self) -> None:
        self.asked: list[tuple[str, object, BlockRound | None]] = []

    def start_blocks(
        self, task: str, dot_speed: object = None, round_: BlockRound | None = None
    ) -> None:
        self.asked.append((task, dot_speed, round_))


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        (protocol.Calibrate("eeg", "blocks"), None),
        (
            protocol.Calibrate("eeg", "blocks", dot_speed=0.816, round=2, verify=True),
            BlockRound(2, True),
        ),
        (protocol.Calibrate("eeg", "blocks", round=1), BlockRound(1, False)),
    ],
)
def test_server_passes_the_round_to_the_source(
    message: protocol.Calibrate, expected: BlockRound | None
) -> None:
    spy = Spy()
    server = BridgeServer(spy)  # type: ignore[arg-type]
    server._start_calibration(message)
    assert spy.asked == [("attention", message.dot_speed, expected)]
    asyncio.run(server.stop())
