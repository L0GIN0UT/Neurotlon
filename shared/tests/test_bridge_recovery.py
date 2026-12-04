"""Отказ восстановления связи и скорость точки в `bridge-protocol.schema.json`."""

import json
from pathlib import Path
from typing import Any, get_args

import pytest
from jsonschema import Draft202012Validator, ValidationError

from neurotlon_contracts import eeg_blocks

SHARED = Path(__file__).parent.parent
SCHEMA = json.loads((SHARED / "bridge-protocol.schema.json").read_text(encoding="utf-8"))
VALIDATOR = Draft202012Validator(SCHEMA)
BLOCKS = {"type": "calibrate", "signal": "eeg", "step": "blocks"}


def test_dot_speeds_match_the_shared_package() -> None:
    names, number = SCHEMA["$defs"]["DotSpeed"]["anyOf"]
    assert names["enum"] == list(get_args(eeg_blocks.DotSpeed))
    assert number["maximum"] == eeg_blocks.DOT_SPEED_MAX


@pytest.mark.parametrize(
    "message",
    [
        BLOCKS,
        BLOCKS | {"task": "attention", "dot_speed": "very_fast"},
        BLOCKS | {"task": "attention", "dot_speed": 0.816},
        {"type": "sensor", "signal": "eeg", "state": "disconnected", "gave_up": True},
    ],
)
def test_new_optional_fields_are_valid(message: dict[str, Any]) -> None:
    VALIDATOR.validate(message)


@pytest.mark.parametrize(
    "message",
    [
        BLOCKS | {"dot_speed": "warp"},
        BLOCKS | {"dot_speed": 0},
        BLOCKS | {"dot_speed": 0.97},
        {"type": "calibrate", "signal": "emg", "step": "cycle", "dot_speed": "fast"},
        {"type": "sensor", "signal": "eeg", "state": "connected", "gave_up": "yes"},
    ],
)
def test_wrong_values_are_rejected(message: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        VALIDATOR.validate(message)
