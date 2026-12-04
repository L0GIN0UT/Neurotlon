"""Настройка «Скорость точки»: `[station] dot_speed`, форма настройки и экран калибровки."""

import re
import tomllib
from pathlib import Path
from typing import Any

import pytest

from neurotlon_contracts.eeg_blocks import DOT_SPEEDS
from neurotlon_launcher.config import (
    DEFAULT_DOT_SPEED,
    ConfigError,
    load_config,
    parse_config,
)
from neurotlon_launcher.sensors import SensorService
from neurotlon_launcher.setup import DOT_SPEED_BAD, SetupForm, SetupService
from neurotlon_launcher.setup_station import form_from
from neurotlon_launcher.snapshot import state_view

from .test_machine_calibration import Rig

BASE: dict[str, Any] = {"server_url": "https://x", "token_file": "t", "game": {"command": ["g"]}}
WEB = Path(__file__).parents[2] / "web" / "src" / "station"


def test_old_settings_get_the_fast_dot(tmp_path: Path) -> None:
    assert DOT_SPEEDS == ("calm", "fast", "very_fast")
    assert DEFAULT_DOT_SPEED == "fast"
    assert parse_config(BASE, tmp_path).dot_speed == "fast"


@pytest.mark.parametrize("speed", DOT_SPEEDS)
def test_each_speed_is_read(tmp_path: Path, speed: str) -> None:
    assert parse_config({**BASE, "station": {"dot_speed": speed}}, tmp_path).dot_speed == speed


@pytest.mark.parametrize("broken", ["warp", "", 2, True])
def test_unknown_speed_is_an_error(tmp_path: Path, broken: object) -> None:
    with pytest.raises(ConfigError, match="dot_speed"):
        parse_config({**BASE, "station": {"dot_speed": broken}}, tmp_path)


def service(tmp_path: Path) -> SetupService:
    folder = tmp_path / "cfg"
    return SetupService(folder / "launcher.toml", sensors=SensorService(folder, ""))


def full_form(tmp_path: Path, **over: Any) -> SetupForm:
    game = tmp_path / "Darts.exe"
    game.write_bytes(b"MZ")
    return SetupForm(server_url="https://192.168.1.10", token="t" * 32, game_path=str(game), **over)


def test_the_speed_is_saved_and_offered_back(tmp_path: Path) -> None:
    svc = service(tmp_path)
    assert svc.defaults()["dot_speed"] == "fast"
    svc.save(full_form(tmp_path, dot_speed="very_fast"), "darts")
    path = tmp_path / "cfg" / "launcher.toml"
    assert tomllib.loads(path.read_text(encoding="utf-8"))["station"]["dot_speed"] == "very_fast"
    assert load_config(path).dot_speed == "very_fast"
    assert svc.defaults()["dot_speed"] == "very_fast"


def test_a_wrong_speed_is_not_saved(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match=DOT_SPEED_BAD):
        service(tmp_path).save(full_form(tmp_path, dot_speed="warp"), "darts")
    assert not (tmp_path / "cfg" / "launcher.toml").exists()


def test_the_window_form_carries_the_speed() -> None:
    parsed = form_from({"dot_speed": "calm"})
    assert parsed is not None and parsed.dot_speed == "calm"
    assert form_from({}) == SetupForm()
    assert form_from({"dot_speed": 3}) is None
    assert form_from({"dot_speed": "x" * 65}) is None


@pytest.mark.parametrize("speed", DOT_SPEEDS)
def test_the_calibration_screen_gets_the_speed(speed: str) -> None:
    rig = Rig("darts", dot_speed=speed)
    rig.to_calibrating()
    assert state_view(rig.machine)["dot_speed"] == speed


def test_the_window_knows_the_same_speeds() -> None:
    source = (WEB / "eegDot.ts").read_text(encoding="utf-8")
    listed = re.search(r"DOT_SPEEDS = \[(.*?)\]", source)
    assert listed and tuple(re.findall(r"'(\w+)'", listed[1])) == DOT_SPEEDS
    assert f"DEFAULT_DOT_SPEED: DotSpeed = '{DEFAULT_DOT_SPEED}'" in source
