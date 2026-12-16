"""Калибровка ЭЭГ по глазам, `eyes_closed` и электроды в схемах `shared/`."""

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


def sample(signal: str = "eeg", **reading: Any) -> dict[str, Any]:
    value = {"value": 0.7, "valid": True, **reading}
    return {"type": "sample", "t_ms": 1, "signals": {signal: value}}


@pytest.mark.parametrize(
    "message",
    [
        {"type": "calibrate", "signal": "eeg", "step": "blocks"},
        running(),
        running(progress=0.0, segment=1, phase="open", prep_left_s=3, phase_left_s=15),
        running(segment=4, phase="closed", phase_left_s=0),
        running(prep_left_s=5),
        running(status="done"),
        running(status="done", reaction=0.98),
        failed(),
        failed(fallback=True),
        sample(eyes_closed=True),
        sample(eyes_closed=False),
        sample(),
        {
            "type": "hello",
            "protocol": 1,
            "signals": [EEG],
            "features": ["eeg_blocks", "eyes_closed"],
            "focused": ["eeg"],
        },
    ],
)
def test_valid(message: dict[str, Any]) -> None:
    VALIDATOR.validate(message)


@pytest.mark.parametrize(
    "message",
    [
        {"type": "calibrate", "signal": "emg", "step": "blocks"},
        {"type": "calibrate", "signal": "eeg", "step": "baseline"},
        {"type": "calibrate", "signal": "eeg", "step": "focus"},
        running(segment=5),
        running(phase="rest"),
        running(phase="task"),
        running(phase="tense"),
        running(phase_left_s=15.1),
        running(prep_left_s=5.1),
        running(status="done", prep_left_s=1),
        {**running(phase="open"), "step": "cycle", "signal": "emg"},
        running(fallback=True),
        failed(fallback="yes"),
        running(reaction=0.9),
        failed(reaction=0.9),
        running(status="done", reaction=-0.1),
        running(status="done", reaction="strong"),
        {**running(status="done", reaction=0.9), "step": "cycle", "signal": "emg"},
        sample(eyes_closed="yes"),
        sample("emg", eyes_closed=True),
        sample(valid=False, reason="artifact", eyes_closed=True),
        {"type": "trial", "signal": "eeg", "event": "start"},
        {"type": "hello", "protocol": 1, "signals": [EEG], "features": ["eeg_rounds"]},
    ],
)
def test_invalid(message: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        VALIDATOR.validate(message)


def test_block_constants() -> None:
    assert eeg_blocks.BLOCK_S == 15
    assert eeg_blocks.PREP_S == 3
    assert eeg_blocks.SKIP_S == 2
    assert eeg_blocks.BLOCKS == ("open", "closed", "open", "closed")
    assert 0 < eeg_blocks.EYES_OPEN_AT < eeg_blocks.EYES_CLOSED_AT < 1


def test_constants_fit_schema() -> None:
    calibration = DEFS["Calibration"]["properties"]
    blocks_rule = DEFS["Calibration"]["allOf"][1]["then"]["properties"]
    assert set(DEFS["BlockPhase"]["enum"]) == set(get_args(eeg_blocks.BlockPhase))
    assert blocks_rule["segment"]["maximum"] == len(eeg_blocks.BLOCKS)
    assert calibration["phase_left_s"]["maximum"] == eeg_blocks.BLOCK_S
    assert calibration["prep_left_s"]["maximum"] >= eeg_blocks.PREP_S
    features = DEFS["Feature"]["enum"]
    assert {eeg_blocks.FEATURE_EEG_BLOCKS, eeg_blocks.FEATURE_EYES_CLOSED} <= set(features)
