import json
import tomllib
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from neurotlon_launcher.config import ConfigError, load_config, parse_config
from neurotlon_launcher.disciplines import (
    DEFAULT_REACH_FORCE,
    MAX_REACH_FORCE,
    MIN_REACH_FORCE,
    launch_rules,
)
from neurotlon_launcher.setup import REACH_BAD, SetupForm, SetupService
from neurotlon_launcher.setup_station import form_from

SCHEMA = json.loads(
    (Path(__file__).parents[2] / "shared" / "game-launch.schema.json").read_text(encoding="utf-8")
)
BASE: dict[str, Any] = {"server_url": "https://x", "token_file": "t", "game": {"command": ["g"]}}


def test_constants_follow_the_shared_contract() -> None:
    reach = SCHEMA["$defs"]["ReachForce"]
    assert (reach["default"], reach["minimum"], reach["maximum"]) == (
        DEFAULT_REACH_FORCE,
        MIN_REACH_FORCE,
        MAX_REACH_FORCE,
    )


def test_old_settings_get_the_default_and_bad_values_are_refused(tmp_path: Path) -> None:
    assert parse_config(BASE, tmp_path).reach_force == 0.6
    saved = parse_config({**BASE, "station": {"reach_force": 0.35}}, tmp_path)
    assert saved.reach_force == 0.35
    for bad in (0.3, 0.95, "0.6", True, float("nan")):
        with pytest.raises(ConfigError, match="reach_force"):
            parse_config({**BASE, "station": {"reach_force": bad}}, tmp_path)


@pytest.mark.parametrize("discipline", ["darts", "football"])
def test_the_game_gets_the_station_value_even_without_server_rules(discipline: str) -> None:
    rules = launch_rules(discipline, {"reach_force": 0.9}, False, 0.45)
    assert rules is not None and rules["reach_force"] == 0.45
    alone = launch_rules(discipline, None, False)
    assert alone is not None and alone["reach_force"] == 0.6
    name = "DartsRules" if discipline == "darts" else "FootballRules"
    validator = Draft202012Validator({"$ref": f"#/$defs/{name}", "$defs": SCHEMA["$defs"]})
    validator.validate(alone)
    assert not validator.is_valid({**alone, "reach_force": 0.2})


def test_pong_gets_no_threshold() -> None:
    assert launch_rules("pong", None, False, 0.45) is None


def test_setup_saves_offers_back_and_checks_the_value(tmp_path: Path) -> None:
    game = tmp_path / "Darts.exe"
    game.write_bytes(b"MZ")
    service = SetupService(tmp_path / "cfg" / "launcher.toml")
    assert service.defaults()["reach_force"] == 0.6

    def form(reach: float) -> SetupForm:
        return SetupForm("https://h", "t" * 32, str(game), reach_force=reach)

    with pytest.raises(ConfigError, match=REACH_BAD):
        service.save(form(0.2), "darts")
    service.save(form(0.45), "darts")
    path = tmp_path / "cfg" / "launcher.toml"
    assert tomllib.loads(path.read_text(encoding="utf-8"))["station"]["reach_force"] == 0.45
    assert load_config(path).reach_force == 0.45
    assert service.defaults()["reach_force"] == 0.45


def test_the_window_form_carries_a_number() -> None:
    parsed = form_from({"reach_force": 0.5})
    assert parsed is not None and parsed.reach_force == 0.5
    assert form_from({"reach_force": "0.5"}) is None
    assert form_from({"reach_force": True}) is None
