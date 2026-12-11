"""Настройки окружности прицела дартса в `launch.json`."""

import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator, ValidationError

LAUNCH = json.loads(
    (Path(__file__).parent.parent / "game-launch.schema.json").read_text(encoding="utf-8")
)


def darts(rules: dict[str, Any]) -> None:
    schema = {"$ref": "#/$defs/DartsRules", "$defs": LAUNCH["$defs"]}
    Draft202012Validator(schema).validate(rules)


@pytest.mark.parametrize(
    "rules",
    [
        {"circle_hold_s": 0},
        {"circle_hold_s": 5},
        {"circle_expand_s": 1},
        {"circle_expand_s": 10},
        {"circle_hold_s": 1.0, "circle_expand_s": 3.0},
    ],
)
def test_circle_settings_are_valid(rules: dict[str, Any]) -> None:
    darts(rules)


@pytest.mark.parametrize(
    "rules",
    [
        {"circle_hold_s": -0.1},
        {"circle_hold_s": 5.1},
        {"circle_expand_s": 0.9},
        {"circle_expand_s": 10.1},
        {"circle_hold_s": "1"},
    ],
)
def test_circle_settings_out_of_range_are_rejected(rules: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        darts(rules)


def test_defaults_and_no_aim_speed() -> None:
    defs = LAUNCH["$defs"]
    assert defs["CircleHold"]["default"] == 1.0
    assert defs["CircleExpand"]["default"] == 3.0
    assert "aim_speed" not in defs["DartsRules"]["properties"]
    assert "AimSpeed" not in defs
