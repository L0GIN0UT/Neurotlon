"""Сила удара (`strike`) и шаг `focus`: сообщения; мост их пока не объявляет."""

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from neurotlon_bridge import protocol, source
from neurotlon_bridge.server import FEATURES

SCHEMA_PATH = Path(__file__).resolve().parents[2] / "shared" / "bridge-protocol.schema.json"
SCHEMA = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
VALIDATOR = Draft202012Validator(SCHEMA)

MESSAGES: list[protocol.Message] = [
    protocol.Strike("emg", 120, 3, 0.75),
    protocol.Strike("emg_left", 0, 0, 0.0),
    protocol.Calibrate("eeg", "focus"),
    protocol.Calibrate("eeg", "focus", duration_s=25),
    protocol.Calibration("eeg", "focus", "running", 0.5),
    protocol.Hello((("emg", "emulated"),), features=("burst", "strike", "eeg_focus")),
]


@pytest.mark.parametrize("msg", MESSAGES)
def test_roundtrip_matches_schema(msg: protocol.Message) -> None:
    VALIDATOR.validate(protocol.to_dict(msg))
    assert protocol.decode(protocol.encode(msg)) == msg


def test_force_is_clamped_both_ways() -> None:
    assert protocol.to_dict(protocol.Strike("emg", 1, 1, 1.4))["force"] == 1.0
    line = '{"type":"strike","signal":"emg","t_ms":1,"seq":1,"force":-3}'
    assert protocol.decode(line) == protocol.Strike("emg", 1, 1, 0.0)


@pytest.mark.parametrize("signal", ["eeg", "emg_up"])
def test_strike_of_unknown_signal_is_skipped(signal: str) -> None:
    line = f'{{"type":"strike","signal":"{signal}","t_ms":1,"seq":1,"force":0.5}}'
    assert protocol.decode(line) is None


@pytest.mark.parametrize(
    "line",
    [
        '{"type":"strike","signal":"emg","t_ms":1,"seq":1}',
        '{"type":"strike","signal":"emg","t_ms":1,"force":0.5}',
        '{"type":"strike","signal":"emg","seq":1,"force":0.5}',
        '{"type":"strike","t_ms":1,"seq":1,"force":0.5}',
        '{"type":"strike","signal":"emg","t_ms":1,"seq":1,"force":"a"}',
    ],
)
def test_malformed_strike_raises(line: str) -> None:
    with pytest.raises(ValueError):
        protocol.decode(line)


def test_focus_duration_has_the_baseline_limits() -> None:
    assert protocol.calibrate_problem(protocol.Calibrate("eeg", "focus", duration_s=20)) is None
    assert protocol.calibrate_problem(protocol.Calibrate("eeg", "focus", duration_s=4)) is not None


def test_bridge_does_not_offer_what_it_cannot_do() -> None:
    assert {"strike", "eeg_focus"}.isdisjoint(FEATURES)
    assert "focus" not in source.steps_for("eeg") | source.steps_for("emg")
