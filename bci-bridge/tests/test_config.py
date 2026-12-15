import logging
from pathlib import Path

import pytest

from neurotlon_bridge.config import (
    BridgeConfig,
    ConfigError,
    default_config_path,
    load_config,
    parse_config,
    required_devices,
)
from neurotlon_contracts.sensor_devices import DeviceRef

EXAMPLE = Path(__file__).parents[1] / "bridge.example.toml"


def test_example_file_parses_with_defaults() -> None:
    config = load_config(EXAMPLE)
    assert config.devices == {}  # серийные номера в примере пустые
    assert config.emg == BridgeConfig().emg
    assert config.eeg == BridgeConfig().eeg
    assert config.scan_s == 12.0


def test_devices_and_overrides() -> None:
    config = parse_config(
        {
            "devices": {"eeg": "BB1", "emg": 123456, "scan_s": 5},
            "emg": {"settle_s": 2, "band_high_hz": 400},
            "eeg": {"auc_min": 0.9},
        }
    )
    assert config.devices == {"eeg": DeviceRef(serial="BB1"), "emg": DeviceRef(serial="123456")}
    assert config.scan_s == 5.0
    assert config.emg.settle_s == 2.0
    assert config.emg.band_high_hz == 400.0
    assert config.eeg.auc_min == 0.9


def test_eeg_section_overrides_numbers() -> None:
    config = parse_config({"eeg": {"gap_ms": 500, "closed_at": 0.7, "smooth_n": 5}})
    assert (config.eeg.gap_ms, config.eeg.closed_at, config.eeg.smooth_n) == (500.0, 0.7, 5)


OLD_FILE = {
    "alpha": {"gap_ms": 500, "focus_min_gain": 1.1},
    "eeg_blocks": {"emg_low_hz": 60},
    "eeg_scale": {"window_s": 3},
    "eeg": {"sampling_rate": 250, "calibration_s": 20},
    "contact": {"rail_v": 0.4, "offset_bad_v": 0.39},
    "devices": {"eeg": {"address": "AA", "serial": "1", "kind": "brainbit"}},
}


def test_a_file_of_the_previous_version_still_loads(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO):
        config = parse_config(OLD_FILE)
    assert (config.eeg, config.contact) == (BridgeConfig().eeg, BridgeConfig().contact)
    assert config.devices == {}  # прежний датчик ЭЭГ не назначен
    text = " ".join(r.getMessage() for r in caplog.records)
    assert all(name in text for name in ("[alpha]", "[eeg_blocks]", "sampling_rate", "rail_v"))


@pytest.mark.parametrize(
    "data",
    [
        {"unknown": {}},
        {"devices": {"emg_middle": "x"}},
        {"devices": {"emg": ["x"]}},
        {"devices": {"scan_s": -1}},
        {"emg": {"nope": 1}},
        {"emg": {"settle_s": "5"}},
        {"emg": {"settle_s": True}},
        {"eeg": {"smooth_n": 1.5}},
        {"eeg": {"step_s": 0.5}},
        {"eeg": {"open_at": 0.9}},
        {"eeg": {"nope": 1}},
    ],
)
def test_invalid_config_rejected(data: dict[str, object]) -> None:
    with pytest.raises(ConfigError):
        parse_config(data)


def test_required_devices_per_profile() -> None:
    config = BridgeConfig(
        devices={
            role: DeviceRef(serial=serial)
            for role, serial in {"eeg": "A", "emg": "B", "emg_left": "L", "emg_right": "R"}.items()
        }
    )
    assert required_devices("darts", config) == {
        "eeg": DeviceRef(serial="A"),
        "emg": DeviceRef(serial="B"),
    }
    assert required_devices("pong", config) == {
        "emg_left": DeviceRef(serial="L"),
        "emg_right": DeviceRef(serial="R"),
    }


def test_missing_file_explicit_path(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="не найден"):
        load_config(tmp_path / "none.toml")


def test_broken_toml(tmp_path: Path) -> None:
    path = tmp_path / "bridge.toml"
    path.write_text("[devices\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="разобрать"):
        load_config(path)


def test_default_path_prefers_cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    assert default_config_path() is None
    with pytest.raises(ConfigError, match=r"bridge\.example\.toml"):
        load_config(None)
    (tmp_path / "bridge.toml").write_text('[devices]\nemg = "Z"\n', encoding="utf-8")
    assert default_config_path() == tmp_path / "bridge.toml"
    assert load_config(None).devices == {"emg": DeviceRef(serial="Z")}


def test_burst_defaults_and_overrides() -> None:
    assert BridgeConfig().burst.arm_window_ms == 400.0
    config = parse_config({"burst": {"min_rise": 0.5, "confirm_points": 4, "release_ms": 100}})
    assert config.burst.min_rise == 0.5
    assert config.burst.confirm_points == 4
    assert config.burst.release_ms == 100.0
    assert config.burst.fire_level == 0.3  # остальное по умолчанию
    assert (config.burst.rearm_drop, config.burst.rearm_ms) == (0.2, 100.0)
    assert (config.burst.background_ms, config.burst.background_rise) == (300.0, 0.4)


def test_example_file_burst_section_matches_defaults() -> None:
    assert load_config(EXAMPLE).burst == BridgeConfig().burst


@pytest.mark.parametrize(
    "section",
    [
        {"nope": 1},
        {"min_rise": "0.4"},
        {"min_rise": True},
        {"confirm_points": 2.5},
        {"confirm_points": 0},
        {"arm_window_ms": 0},
        {"fire_level": 2},
        {"min_interval_ms": -5},
        {"rearm_drop": 1.5},
        {"rearm_ms": 0},
        {"background_ms": 0},
        {"background_rise": -0.1},
    ],
)
def test_burst_section_rejects_bad_values(section: dict[str, object]) -> None:
    with pytest.raises(ConfigError):
        parse_config({"burst": section})


def test_emg_cycle_keys() -> None:
    defaults = BridgeConfig().emg
    assert (defaults.cycle_tense_s, defaults.cycle_relax_s, defaults.cycle_repeats) == (5.0, 5.0, 2)
    assert defaults.transition_s == 1.5
    config = parse_config(
        {"emg": {"cycle_tense_s": 4, "cycle_repeats": 3, "transition_s": 1, "calib_min_ratio": 2}}
    )
    assert config.emg.cycle_tense_s == 4.0
    assert config.emg.cycle_repeats == 3
    assert config.emg.transition_s == 1.0
    assert config.emg.calib_min_ratio == 2.0


@pytest.mark.parametrize(
    "emg",
    [{"cycle_repeats": 0}, {"cycle_repeats": 1.5}, {"cycle_tense_s": 0}, {"transition_s": -1}],
)
def test_emg_cycle_keys_reject_bad_values(emg: dict[str, object]) -> None:
    with pytest.raises(ConfigError):
        parse_config({"emg": emg})


NEW_FORM = """
[devices]
scan_s = 7
eeg = "BB-100200"

[devices.emg_left]
address = "D8:AA:00:00:00:02"
serial = "CA-204816"
name = "Callibri_Red"
kind = "callibri"

[devices.emg_right]
address = "D8:AA:00:00:00:03"
"""


def test_both_forms_in_one_file(tmp_path: Path) -> None:
    path = tmp_path / "bridge.toml"
    path.write_text(NEW_FORM, encoding="utf-8")
    config = load_config(path)
    assert config.scan_s == 7.0
    assert config.devices == {
        "eeg": DeviceRef(serial="BB-100200"),
        "emg_left": DeviceRef("D8:AA:00:00:00:02", "CA-204816", "Callibri_Red", "callibri"),
        "emg_right": DeviceRef(address="D8:AA:00:00:00:03"),
    }


def test_launcher_writer_output_is_read_back_by_the_bridge(tmp_path: Path) -> None:
    from neurotlon_contracts.sensor_devices import render_devices

    devices = {
        "emg_left": DeviceRef("A1", "CA-1", "Callibri", "callibri"),
        "emg_right": DeviceRef("A2", "", "Callibri", "callibri"),
    }
    path = tmp_path / "bridge.toml"
    path.write_text(render_devices(devices), encoding="utf-8")
    assert load_config(path).devices == devices
    assert required_devices("pong", load_config(path)) == devices


@pytest.mark.parametrize(
    ("devices", "match"),
    [
        ({"emg_left": {"address": "A1", "kind": "brainbit"}}, "kind"),
        ({"emg_left": {"address": "A1", "colour": "red"}}, "неизвестные ключи"),
        ({"emg_left": {"address": 5}}, "address"),
        ({"emg_left": [1]}, "emg_left"),
    ],
)
def test_bad_device_tables_are_config_errors(devices: dict[str, object], match: str) -> None:
    with pytest.raises(ConfigError, match=match):
        parse_config({"devices": devices})


@pytest.mark.parametrize(
    "devices",
    [
        {"emg_left": {"address": "A1"}, "emg_right": {"address": "a1", "serial": "X"}},
        {
            "emg_left": {"address": "A1", "serial": "CA"},
            "emg_right": {"address": "A2", "serial": "ca"},
        },
        {"emg_left": "CA-1", "emg_right": {"address": "A2", "serial": "ca-1"}},
    ],
)
def test_same_sensor_in_two_roles_by_address_or_serial(devices: dict[str, object]) -> None:
    config = parse_config({"devices": devices})
    with pytest.raises(ConfigError, match="один и тот же датчик"):
        required_devices("pong", config)


def test_two_sensors_without_serials_but_with_addresses_are_fine() -> None:
    config = parse_config(
        {"devices": {"emg_left": {"address": "A1"}, "emg_right": {"address": "A2"}}}
    )
    assert set(required_devices("pong", config)) == {"emg_left", "emg_right"}


def test_missing_role_message_asks_to_assign_a_sensor() -> None:
    config = parse_config({"devices": {"emg_left": {"address": "A1"}}})
    with pytest.raises(ConfigError, match=r"не назначен датчик.*emg_right"):
        required_devices("pong", config)


def test_example_documents_both_forms() -> None:
    import tomllib

    lines = EXAMPLE.read_text(encoding="utf-8").splitlines()
    examples = ('# emg = "', "# [devices.", "# address", "# serial", "# name", "# kind")
    uncommented = [line.removeprefix("# ") if line.startswith(examples) else line for line in lines]
    parsed = parse_config(tomllib.loads(chr(10).join(uncommented)))
    assert parsed.devices["emg"] == DeviceRef(serial="CA-204816")
    assert parsed.devices["eeg"].name == "NeuroPlay-6C (0212)"
    assert parsed.devices["emg_left"].address == "D8:AA:00:00:00:02"


def test_example_config_states_the_eeg_defaults() -> None:
    import tomllib

    data = tomllib.loads(EXAMPLE.read_text(encoding="utf-8"))
    assert parse_config({"eeg": data["eeg"]}).eeg == BridgeConfig().eeg
