"""Пункты качества электродов и их место в обеих схемах обмена."""

import json
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from neurotlon_contracts.contract import shared_dir
from neurotlon_contracts.discovery import MESSAGES, discovery_problem
from neurotlon_contracts.electrodes import (
    ELECTRODES,
    NO_DATA,
    QUALITIES,
    REASONS,
    Electrode,
    parse_items,
    to_items,
)

BRIDGE = json.loads((shared_dir() / "bridge-protocol.schema.json").read_text(encoding="utf-8"))
DISCOVERY = json.loads((shared_dir() / "sensor-discovery.schema.json").read_text(encoding="utf-8"))
ITEMS = [
    {"name": "O1", "quality": "good"},
    {"name": "O2", "quality": "bad", "reason": "mains"},
]
LINK: dict[str, Any] = {
    "type": "link",
    "id": "AA",
    "state": "connected",
    "serial": "",
    "battery": None,
    "contact": None,
    "signal": True,
    "level": None,
}


def test_items_round_trip() -> None:
    electrodes = (Electrode("O1", "good"), Electrode("O2", "bad", "mains"))
    assert to_items(electrodes) == ITEMS
    assert parse_items(ITEMS) == electrodes


def test_no_data_covers_every_electrode_in_column_order() -> None:
    assert [e.name for e in NO_DATA] == list(ELECTRODES) == ["Fp1", "Fp2", "T3", "T4", "O1", "O2"]
    assert {e.quality for e in NO_DATA} == {"none"}


@pytest.mark.parametrize("raw", [None, "O1", {}, [], [1], [{"name": "Cz", "quality": "good"}]])
def test_nothing_understandable_is_none(raw: object) -> None:
    assert parse_items(raw) is None


def test_unknown_items_and_reasons_are_dropped_not_the_whole_list() -> None:
    raw = [
        {"name": "O1", "quality": "great"},
        {"name": "O2", "quality": "bad", "reason": "weather"},
        {"name": "O2", "quality": "good"},  # повтор имени не берётся
    ]
    assert parse_items(raw) == (Electrode("O2", "bad"),)


@pytest.mark.parametrize("schema", [BRIDGE, DISCOVERY])
def test_schemas_list_the_same_names_and_values(schema: dict[str, Any]) -> None:
    defs = schema["$defs"]
    assert defs["ElectrodeName"]["enum"] == list(ELECTRODES)
    assert defs["Electrode"]["properties"]["quality"]["enum"] == list(QUALITIES)
    assert defs["Electrode"]["properties"]["reason"]["enum"] == list(REASONS)


def test_bridge_electrodes_message() -> None:
    validator = Draft202012Validator(BRIDGE)
    validator.validate({"type": "electrodes", "signal": "eeg", "items": ITEMS})
    for broken in (
        {"type": "electrodes", "signal": "emg", "items": ITEMS},
        {"type": "electrodes", "signal": "eeg", "items": []},
        {"type": "electrodes", "signal": "eeg"},
    ):
        assert not validator.is_valid(broken)


def test_discovery_link_may_carry_electrodes() -> None:
    assert discovery_problem(MESSAGES, LINK) is None
    assert discovery_problem(MESSAGES, {**LINK, "electrodes": ITEMS}) is None
    broken = [{"name": "O1", "quality": "good", "extra": 1}]
    assert discovery_problem(MESSAGES, {**LINK, "electrodes": broken}) is not None
