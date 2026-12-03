"""Калибровка ЭЭГ блоками и проба в `bridge-protocol.schema.json`."""

import json
from pathlib import Path
from typing import Any, get_args

import pytest
from jsonschema import Draft202012Validator, ValidationError

from neurotlon_contracts import eeg_blocks

SHARED = Path(__file__).parent.parent
SCHEMA = json.loads((SHARED / "bridge-protocol.schema.json").read_text(encoding="utf-8"))
DEFS = SCHEMA["$defs"]
VALIDATOR = Draft202012Validator(SCHEMA)

EEG = {"name": "eeg", "state": "connected"}
EMG = {"name": "emg", "state": "connected"}


def calibrate(**fields: Any) -> dict[str, Any]:
    return {"type": "calibrate", "signal": "eeg", "step": "blocks", **fields}


def running(**fields: Any) -> dict[str, Any]:
    return {
        "type": "calibration",
        "signal": "eeg",
        "step": "blocks",
        "status": "running",
        **fields,
    }


def failed(**fields: Any) -> dict[str, Any]:
    return running(status="failed", reason="нет разницы", **fields)


def trial(event: str, **fields: Any) -> dict[str, Any]:
    return {"type": "trial", "signal": "eeg", "event": event, **fields}


def hello(**fields: Any) -> dict[str, Any]:
    return {"type": "hello", "protocol": 1, "signals": [EEG, EMG], **fields}


@pytest.mark.parametrize(
    "message",
    [
        calibrate(),
        calibrate(task="attention"),
        calibrate(task="count"),
        running(),
        running(progress=0.0, segment=1, phase="rest", prep_left_s=3, phase_left_s=15),
        running(segment=4, phase="task", phase_left_s=0),
        running(prep_left_s=0),
        running(prep_left_s=5),
        running(status="done"),
        failed(),
        failed(fallback=True),
        failed(fallback=False),
        # отказ на неподходящий сигнал сам остаётся допустимым сообщением
        {**failed(), "signal": "emg"},
        hello(features=["eeg_blocks", "eeg_trial"], eeg_task="count", focused=["eeg"]),
        hello(features=["eeg_focus"]),
        trial("start"),
        trial("end"),
        trial("applied"),
        trial("kept", reason="проба короче 30 с"),
    ],
)
def test_valid(message: dict[str, Any]) -> None:
    VALIDATOR.validate(message)


@pytest.mark.parametrize(
    "message",
    [
        calibrate(signal="emg"),
        calibrate(task="gaze"),
        calibrate(step="baseline", task="count"),
        calibrate(step="cycle", signal="emg", task="attention"),
        running(segment=5),
        running(segment=0),
        running(phase="tense"),
        running(phase_left_s=15.1),
        running(prep_left_s=5.1),
        running(prep_left_s=-0.1),
        running(status="done", prep_left_s=1),
        {**running(prep_left_s=1), "step": "cycle", "signal": "emg"},
        {**running(phase="rest"), "step": "cycle", "signal": "emg"},
        running(fallback=True),
        running(status="done", fallback=True),
        {**failed(fallback=True), "step": "focus"},
        failed(fallback="yes"),
        {"type": "calibration", "signal": "eeg", "step": "blocks", "status": "failed"},
        hello(eeg_task="gaze"),
        {"type": "hello", "protocol": 1, "signals": [EMG], "eeg_task": "count"},
        trial("stop"),
        trial("kept"),
        trial("kept", reason=""),
        trial("applied", reason="лишнее"),
        trial("start", reason="лишнее"),
        {"type": "trial", "event": "start"},
        {"type": "trial", "signal": "emg", "event": "start"},
        {"type": "trial", "signal": "eeg"},
    ],
)
def test_invalid(message: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        VALIDATOR.validate(message)


def test_block_constants() -> None:
    assert eeg_blocks.BLOCK_S == 15
    assert eeg_blocks.PREP_S == 3
    assert eeg_blocks.BLOCKS == ("rest", "task", "rest", "task")
    assert eeg_blocks.TRIAL_MIN_S == 30


def test_constants_fit_schema() -> None:
    calibration = DEFS["Calibration"]["properties"]
    blocks_rule = DEFS["Calibration"]["allOf"][1]["then"]["properties"]
    assert set(DEFS["BlockPhase"]["enum"]) == set(get_args(eeg_blocks.BlockPhase))
    assert set(eeg_blocks.BLOCKS) == set(DEFS["BlockPhase"]["enum"])
    assert blocks_rule["segment"]["maximum"] == len(eeg_blocks.BLOCKS)
    assert calibration["phase_left_s"]["maximum"] == eeg_blocks.BLOCK_S
    assert calibration["prep_left_s"]["maximum"] >= eeg_blocks.PREP_S


def test_docs_name_the_trial_minimum() -> None:
    text = (SHARED / "game-launch.md").read_text(encoding="utf-8")
    assert f"min({eeg_blocks.TRIAL_MIN_S}, длительность пробы)" in text
