"""Круги калибровки ЭЭГ и `aim_speed` дартса в схемах `shared/`."""

import json
from pathlib import Path
from typing import Any, get_args

import pytest
from jsonschema import Draft202012Validator, ValidationError

from neurotlon_contracts import eeg_blocks

SHARED = Path(__file__).parent.parent
BRIDGE = json.loads((SHARED / "bridge-protocol.schema.json").read_text(encoding="utf-8"))
LAUNCH = json.loads((SHARED / "game-launch.schema.json").read_text(encoding="utf-8"))
MESSAGES = Draft202012Validator(BRIDGE)


def calibrate(**fields: Any) -> dict[str, Any]:
    return {"type": "calibrate", "signal": "eeg", "step": "blocks", **fields}


def result(status: str = "failed", **fields: Any) -> dict[str, Any]:
    message = {"type": "calibration", "signal": "eeg", "step": "blocks", "status": status}
    if status == "failed":
        message["reason"] = "причина"
    return {**message, **fields}


def launch(discipline: str, rules: dict[str, Any]) -> None:
    schema = {"$ref": "#/$defs/DartsRules", "$defs": LAUNCH["$defs"]}
    if discipline == "football":
        schema["$ref"] = "#/$defs/FootballRules"
    Draft202012Validator(schema).validate(rules)


@pytest.mark.parametrize(
    "message",
    [
        calibrate(round=1),
        calibrate(round=4, verify=True),
        calibrate(round=2, verify=False, task="count"),
        result(verdict="candidate", verify=False, auc=0.76, fallback=True),
        result(verdict="weak", verify=True, auc=0.5, pooled_auc=0.6),
        result(verdict="disturbed"),
        result(verdict="link"),
        result("done", verdict="confirmed", verify=True, auc=0.73, pooled_auc=0.75),
        result("done"),
    ],
)
def test_round_messages_are_valid(message: dict[str, Any]) -> None:
    MESSAGES.validate(message)


@pytest.mark.parametrize(
    "message",
    [
        calibrate(round=0),
        calibrate(verify=True),
        {"type": "calibrate", "signal": "emg", "step": "cycle", "round": 1},
        result("done", verdict="weak"),
        result(verdict="confirmed"),
        result("running", verdict="weak"),
        result(auc=0.5),
        result(verdict="weak", auc=1.2),
        result(verdict="great"),
    ],
)
def test_wrong_round_messages_are_rejected(message: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        MESSAGES.validate(message)


def test_verdicts_and_feature_match_the_shared_package() -> None:
    assert tuple(BRIDGE["$defs"]["RoundVerdict"]["enum"]) == get_args(eeg_blocks.RoundVerdict)
    assert eeg_blocks.FEATURE_EEG_ROUNDS in BRIDGE["$defs"]["Feature"]["enum"]


@pytest.mark.parametrize("value", [1.0, 1.25, 1.5])
def test_darts_aim_speed_is_valid(value: float) -> None:
    launch("darts", {"aim_speed": value})


@pytest.mark.parametrize("value", [0.9, 1.51, "1.2", None])
def test_darts_aim_speed_out_of_range_is_rejected(value: object) -> None:
    with pytest.raises(ValidationError):
        launch("darts", {"aim_speed": value})


def test_only_darts_describes_aim_speed() -> None:
    assert "aim_speed" in LAUNCH["$defs"]["DartsRules"]["properties"]
    assert "aim_speed" not in LAUNCH["$defs"]["FootballRules"]["properties"]
    assert LAUNCH["$defs"]["AimSpeed"]["default"] == 1.0
