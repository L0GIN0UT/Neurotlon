"""Футбол на двух датчиках и на одном: `--signals`, настройки, клавиши, согласие со схемой."""

import json
import time
from itertools import combinations
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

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


def launch_errors(discipline: str, signals: list[str]) -> list[object]:
    """Ошибки схемы запуска для объекта с этими `signals`."""
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    validator = Draft202012Validator({"$ref": "#/$defs/Launch", "$defs": schema["$defs"]})
    codes = ["NT03", "NT14"] if discipline == "pong" else ["NT03"]
    people = [{"code": c, "display_name": None} for c in codes]
    if discipline == "pong":
        people = [p | {"side": s} for p, s in zip(people, ("left", "right"), strict=True)]
    launch = {
        "protocol": 1,
        "session_id": "7b1d3e00-5a4f-4c2b-8e7a-91c0d2f3a4b5",
        "discipline": discipline,
        "duration_s": 60,
        "participants": people,
        "bridge": {"host": "127.0.0.1", "port": 8765},
        "result_path": "result.json",
        "signals": signals,
    }
    return list(validator.iter_errors(launch))


@pytest.mark.parametrize(
    ("discipline", "signals"),
    [(d, list(names)) for d, sets in SIGNAL_SETS.items() for names in sets],
)
def test_every_signal_set_is_accepted_by_the_launch_schema(
    discipline: str, signals: list[str]
) -> None:
    assert launch_errors(discipline, signals) == []
    assert launch_errors(discipline, signals[::-1]) == []


NAMES = ("eeg", "emg", "emg_left", "emg_right")
EVERY_SUBSET = [list(c) for size in (1, 2, 3) for c in combinations(NAMES, size)]


@pytest.mark.parametrize("discipline", sorted(SIGNAL_SETS))
@pytest.mark.parametrize("signals", EVERY_SUBSET, ids=",".join)
def test_bridge_and_schema_forbid_the_same_sets(discipline: str, signals: list[str]) -> None:
    allowed = any(sorted(signals) == sorted(s) for s in SIGNAL_SETS[discipline])
    assert (launch_errors(discipline, signals) == []) is allowed
    if not allowed:
        with pytest.raises(ValueError):
            resolve_signals(discipline, signals)


def test_default_set_of_each_profile_comes_first() -> None:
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
    assert logical_keys("football", {"k", "space", "e"}, ("emg",)) == {"emg", "emg_weak"}
    assert "eeg_closed" not in key_map("football", ("emg",)).values()
    assert logical_keys("darts", {"k", "space"}) == {"eeg_closed", "emg"}
