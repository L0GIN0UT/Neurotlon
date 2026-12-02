"""Футбол на двух датчиках и на одном: `--signals`, настройки, клавиши, согласие со схемой."""

import json
import time
from pathlib import Path

import pytest

from neurotlon_bridge import __main__ as cli
from neurotlon_bridge.config import ConfigError, load_config, required_devices
from neurotlon_bridge.devices.fakes import FakeBackend
from neurotlon_bridge.emulator import EmulatedSource
from neurotlon_bridge.hardware_source import HardwareSource
from neurotlon_bridge.keymap import key_map, logical_keys
from neurotlon_bridge.source import PROFILES, SIGNAL_SETS, resolve_signals

SCHEMA = Path(__file__).resolve().parents[2] / "shared" / "game-launch.schema.json"
CONFIG = """
[devices]
eeg = "BB1"
emg = "C1"
emg_left = "C2"
emg_right = "C3"
"""


def config(tmp_path: Path, body: str = CONFIG) -> Path:
    path = tmp_path / "bridge.toml"
    path.write_text(body, encoding="utf-8")
    return path


def test_default_football_profile_is_unchanged() -> None:
    assert resolve_signals("football") == PROFILES["football"] == ("eeg", "emg")
    assert EmulatedSource("football", time.monotonic).signals() == ("eeg", "emg")


@pytest.mark.parametrize(
    ("requested", "expected"),
    [
        (["emg_right", "emg_left"], ("emg_left", "emg_right")),
        (["emg"], ("emg",)),
        (["emg", "eeg"], ("eeg", "emg")),
    ],
)
def test_football_signal_sets(requested: list[str], expected: tuple[str, ...]) -> None:
    assert resolve_signals("football", requested) == expected


@pytest.mark.parametrize(
    ("profile", "requested"),
    [
        ("darts", ["emg"]),
        ("pong", ["emg"]),
        ("football", ["emg_left"]),
        ("football", ["emg", "emg"]),
        ("football", []),
        ("football", ["eeg"]),
    ],
)
def test_other_signal_sets_are_rejected(profile: str, requested: list[str]) -> None:
    with pytest.raises(ValueError):
        resolve_signals(profile, requested)


def test_signal_sets_match_the_launch_schema() -> None:
    text = SCHEMA.read_text(encoding="utf-8")
    json.loads(text)
    flat = {name for sets in SIGNAL_SETS.values() for names in sets for name in names}
    assert all(f'"{name}"' in text for name in flat)
    assert set(SIGNAL_SETS) == set(PROFILES)
    assert all(PROFILES[p] == sets[0] for p, sets in SIGNAL_SETS.items())


@pytest.mark.parametrize("signals", [("emg_left", "emg_right"), ("emg",)])
def test_hardware_source_takes_the_requested_signals(
    tmp_path: Path, signals: tuple[str, ...]
) -> None:
    cfg = load_config(config(tmp_path))
    assert tuple(required_devices("football", cfg, signals)) == signals
    source = HardwareSource("football", cfg, FakeBackend([]), threaded=False, signals=signals)
    assert source.signals() == signals


def test_missing_second_sensor_is_a_config_error(tmp_path: Path) -> None:
    cfg = load_config(config(tmp_path, '[devices]\nemg_left = "C2"\n'))
    with pytest.raises(ConfigError, match="emg_right"):
        required_devices("football", cfg, ("emg_left", "emg_right"))


def test_cli_rejects_unknown_signal_set(capsys: pytest.CaptureFixture[str]) -> None:
    code = cli.main(["--profile", "pong", "--signals", "emg", "--emulate", "--headless"])
    assert code == cli.EXIT_CONFIG
    assert "emg_left,emg_right" in capsys.readouterr().err


def test_cli_checks_devices_of_the_requested_signals(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = config(tmp_path, '[devices]\neeg = "BB1"\nemg = "C1"\n')
    args = ["--profile", "football", "--signals", "emg_left, emg_right", "--config", str(path)]
    assert cli.main(args) == cli.EXIT_CONFIG
    assert "emg_left" in capsys.readouterr().err


def test_cli_passes_signals_to_the_emulator(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[str, ...]] = []

    def fake(args: object, signals: tuple[str, ...]) -> int:
        seen.append(signals)
        return cli.EXIT_OK

    monkeypatch.setattr(cli, "_emulate", fake)
    base = ["--emulate", "--profile", "football"]
    assert cli.main(base) == cli.main([*base, "--signals", "emg_right,emg_left"]) == cli.EXIT_OK
    assert seen == [("eeg", "emg"), ("emg_left", "emg_right")]


def test_keys_follow_the_signals() -> None:
    assert logical_keys("football", {"q", "p", "space"}, ("emg_left", "emg_right")) == {
        "emg_left",
        "emg_right",
    }
    assert logical_keys("football", {"w", "space", "e"}, ("emg",)) == {"emg", "emg_weak"}
    assert "eeg_up" not in key_map("football", ("emg",)).values()
    assert logical_keys("darts", {"w", "space"}) == {"eeg_up", "emg"}
