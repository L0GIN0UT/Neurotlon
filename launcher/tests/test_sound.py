"""Звук калибровки ЭЭГ и круг прицела: настройки стенда, миграция прежних файлов."""

from __future__ import annotations

import logging
import tomllib
from pathlib import Path
from typing import Any

import pytest

from neurotlon_launcher.config import (
    ConfigError,
    load_config,
    log_replaced_settings,
    parse_config,
)
from neurotlon_launcher.setup import VOLUME_BAD, SetupForm, SetupService
from neurotlon_launcher.setup_station import form_from
from neurotlon_launcher.sound import SoundSettings, is_sound_volume

BASE: dict[str, Any] = {"server_url": "https://x", "token_file": "t", "game": {"command": ["g"]}}


def test_new_stand_has_sound_on_at_60_without_ticks(tmp_path: Path) -> None:
    config = parse_config(BASE, tmp_path)
    assert config.sound == SoundSettings(enabled=True, volume=60, ticks=False)
    assert config.sound.view() == {"enabled": True, "volume": 60, "ticks": False}


def test_old_file_without_sound_keys_gets_defaults_and_keeps_saved_values(tmp_path: Path) -> None:
    old = {**BASE, "station": {"circle_hold_s": 1.5, "reach_force": 0.5}}
    config = parse_config(old, tmp_path)
    assert config.circle_hold_s == 1.5  # выбранное значение не перезаписывается
    assert config.reach_force == 0.5
    assert config.sound == SoundSettings()


def test_circle_hold_default_is_two_seconds(tmp_path: Path) -> None:
    assert parse_config(BASE, tmp_path).circle_hold_s == 2.0
    assert parse_config({**BASE, "station": {"circle_hold_s": 0}}, tmp_path).circle_hold_s == 0.0


@pytest.mark.parametrize("version", [None, 2, 3])
def test_old_default_hold_is_replaced_once_and_logged(
    version: int | None, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    old: dict[str, Any] = {**BASE, "station": {"circle_hold_s": 1.0}}
    if version is not None:
        old["settings_version"] = version
    config = parse_config(old, tmp_path)
    assert (config.circle_hold_s, config.replaced_circle_hold_s) == (2.0, 1.0)
    with caplog.at_level(logging.INFO):
        log_replaced_settings(config)
    assert "circle_hold_s = 1 заменено на 2" in caplog.text


@pytest.mark.parametrize("hold", [0, 0.5, 1.5, 2, 5])
def test_other_saved_hold_values_are_kept(hold: float, tmp_path: Path) -> None:
    config = parse_config({**BASE, "station": {"circle_hold_s": hold}}, tmp_path)
    assert (config.circle_hold_s, config.replaced_circle_hold_s) == (hold, None)


def test_one_second_chosen_after_the_migration_stays(tmp_path: Path) -> None:
    game = tmp_path / "game.exe"
    game.write_bytes(b"")
    service = SetupService(tmp_path / "launcher.toml")
    service.save(
        SetupForm(
            server_url="https://hall",
            token="t" * 32,
            game_path=str(game),
            circle_hold_s=1.0,
        )
    )
    config = load_config(tmp_path / "launcher.toml")
    assert (config.circle_hold_s, config.replaced_circle_hold_s) == (1.0, None)


@pytest.mark.parametrize("version", ["4", True, 4.0])
def test_settings_version_must_be_integer(version: object, tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="settings_version"):
        parse_config({**BASE, "settings_version": version}, tmp_path)


@pytest.mark.parametrize("volume", [0, 60, 100])
def test_volume_in_range(volume: int) -> None:
    assert is_sound_volume(volume)


@pytest.mark.parametrize("volume", [-1, 101, 50.5, "60", True, None])
def test_volume_out_of_range_is_refused(volume: object, tmp_path: Path) -> None:
    assert not is_sound_volume(volume)
    with pytest.raises(ConfigError, match="sound_volume"):
        parse_config({**BASE, "station": {"sound_volume": volume}}, tmp_path)


@pytest.mark.parametrize("key", ["calibration_sound", "sound_ticks"])
def test_flags_must_be_boolean(key: str, tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="true или false"):
        parse_config({**BASE, "station": {key: "yes"}}, tmp_path)


def test_sound_is_saved_and_read_back(tmp_path: Path) -> None:
    game = tmp_path / "game.exe"
    game.write_bytes(b"")
    service = SetupService(tmp_path / "launcher.toml")
    form = SetupForm(
        server_url="https://hall",
        token="t" * 32,
        game_path=str(game),
        calibration_sound=False,
        sound_volume=35,
        sound_ticks=True,
    )
    service.save(form)
    written = tomllib.loads((tmp_path / "launcher.toml").read_text(encoding="utf-8"))
    assert written["station"]["calibration_sound"] is False
    assert written["station"]["sound_volume"] == 35
    assert written["station"]["sound_ticks"] is True
    assert load_config(tmp_path / "launcher.toml").sound == SoundSettings(False, 35, True)
    defaults = service.defaults()
    assert (defaults["calibration_sound"], defaults["sound_volume"], defaults["sound_ticks"]) == (
        False,
        35,
        True,
    )


def test_bad_volume_in_the_form_is_refused(tmp_path: Path) -> None:
    game = tmp_path / "game.exe"
    game.write_bytes(b"")
    service = SetupService(tmp_path / "launcher.toml")
    form = SetupForm(
        server_url="https://hall", token="t" * 32, game_path=str(game), sound_volume=150
    )
    assert service.check(form).error == VOLUME_BAD


def test_window_form_takes_sound_fields() -> None:
    form = form_from({"calibration_sound": False, "sound_volume": 20, "sound_ticks": True})
    assert form is not None
    assert (form.calibration_sound, form.sound_volume, form.sound_ticks) == (False, 20, True)
    fallback = form_from({})
    assert fallback is not None and fallback.sound_volume == 60
    for bad in ({"sound_volume": "20"}, {"calibration_sound": 1}, {"sound_ticks": "x"}):
        assert form_from(bad) is None
