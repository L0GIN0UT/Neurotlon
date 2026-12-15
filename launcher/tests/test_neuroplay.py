"""NeuroPlayPro: запуск, подключение повязки и включение LSL без программы и без повязки."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from neurotlon_launcher.neuroplay import (
    COMMAND_REPEAT_S,
    NeuroPlayControl,
    is_program_window,
)


class FakeApi:
    """Ответы локального API по имени команды; `None` в `replies` значит «не отвечает»."""

    def __init__(self) -> None:
        self.up = True
        self.lsl = True
        self.filtered = False
        self.stuck = False  # настройка не меняется
        self.accepts = True  # что отвечает setsettings
        self.connected = False
        self.info: dict[str, Any] = {}  # что ещё в currentdeviceinfo
        self.devices: list[str] = []
        self.searching = False
        self.calls: list[tuple[str, dict[str, str]]] = []

    def get(self, command: str, params: Mapping[str, str] | None = None) -> dict[str, Any] | None:
        self.calls.append((command, dict(params or {})))
        if not self.up:
            return None
        match command:
            case "getallsettings":
                values = {"UseLSL": self.lsl, "FilteredDataInLSL": self.filtered}
                return {
                    "result": True,
                    "settings": [{"name": k, "value": v} for k, v in values.items()],
                }
            case "setsettings":
                if not self.stuck:
                    if (params or {})["key"] == "UseLSL":
                        self.lsl = True
                    else:
                        self.filtered = False
                return {"result": self.accepts}
            case "currentdeviceinfo":
                return {"result": self.connected, "searching": self.searching, **self.info}
            case "listdevices":
                return {"devices": [{"serialNumber": s, "name": s} for s in self.devices]}
            case "startsearch":
                self.searching = True
                return {"result": True}
            case "startdevice":
                self.connected = True
                return {"result": True}
        return {"result": False}

    def sent(self, command: str) -> list[dict[str, str]]:
        return [params for name, params in self.calls if name == command]


class FakeProgram:
    def __init__(self, running: bool = False) -> None:
        self.running_now = running
        self.launched: list[Path] = []
        self.raised = 0
        self.fail = False

    def running(self) -> bool:
        return self.running_now

    def launch(self, exe: Path) -> None:
        if self.fail:
            raise OSError("access denied")
        self.launched.append(exe)
        self.running_now = True

    def raise_window(self) -> None:
        self.raised += 1


class Clock:
    now = 100.0

    def __call__(self) -> float:
        return self.now


def make(
    tmp_path: Path, *, installed: bool = True, running: bool = True
) -> tuple[NeuroPlayControl, FakeApi, FakeProgram, Clock]:
    exe = tmp_path / "NeuroPlayPro.exe"
    if installed:
        exe.write_bytes(b"MZ")
    api, program, clock = FakeApi(), FakeProgram(running), Clock()
    api.up = running
    return NeuroPlayControl(exe, api, program, clock=clock), api, program, clock


def test_missing_program_is_reported_and_nothing_is_launched(tmp_path: Path) -> None:
    control, _, program, _ = make(tmp_path, installed=False, running=False)
    control.step()
    assert control.view()["phase"] == "not_installed"
    assert control.view()["can_open"] is False
    assert program.launched == []


def test_running_program_is_not_launched_again(tmp_path: Path) -> None:
    control, _, program, _ = make(tmp_path)
    control.step()
    assert program.launched == []


def test_stopped_program_is_launched_once(tmp_path: Path) -> None:
    control, _, program, clock = make(tmp_path, running=False)
    control.step()
    clock.now += 1
    control.step()
    assert len(program.launched) == 1
    assert control.view()["phase"] == "starting"


def test_program_closed_by_the_volunteer_is_not_relaunched_by_itself(tmp_path: Path) -> None:
    control, api, program, clock = make(tmp_path, running=False)
    control.step()
    program.running_now = False
    api.up = False
    clock.now += 600
    control.step()
    assert len(program.launched) == 1
    assert control.view()["phase"] == "stopped"


def test_open_button_launches_a_closed_program(tmp_path: Path) -> None:
    control, _, program, _ = make(tmp_path, running=False)
    control.step()
    program.running_now = False
    control.open()
    assert len(program.launched) == 2


def test_open_button_raises_the_window_of_a_running_program(tmp_path: Path) -> None:
    control, _, program, _ = make(tmp_path)
    control.open()
    assert (program.launched, program.raised) == ([], 1)


def test_launch_failure_is_manual(tmp_path: Path) -> None:
    control, _, program, _ = make(tmp_path, running=False)
    program.fail = True
    control.step()
    assert control.view()["phase"] == "stopped"


def test_silent_api_falls_back_to_manual(tmp_path: Path) -> None:
    control, api, _, clock = make(tmp_path)
    api.up = False
    control.step()
    assert control.view()["phase"] == "starting"
    clock.now += 60
    control.step()
    assert control.view()["phase"] == "manual"


def test_lsl_is_switched_on_when_off(tmp_path: Path) -> None:
    control, api, _, _ = make(tmp_path)
    api.lsl = False
    control.step()
    assert api.sent("setsettings") == [{"key": "UseLSL", "value": "true"}]


def test_search_then_the_only_headset_is_connected(tmp_path: Path) -> None:
    control, api, _, clock = make(tmp_path)
    control.step()
    assert api.sent("startsearch")
    assert control.view()["phase"] == "searching"
    api.devices = ["0212"]
    clock.now += COMMAND_REPEAT_S
    control.step()
    assert api.sent("startdevice") == [{"sn": "0212"}]
    clock.now += COMMAND_REPEAT_S
    control.step()
    assert control.view()["phase"] == "connected"


def test_several_headsets_are_left_to_the_volunteer(tmp_path: Path) -> None:
    control, api, _, _ = make(tmp_path)
    api.devices = ["0212", "0300"]
    control.step()
    assert api.sent("startdevice") == []
    assert control.view()["phase"] == "choose"


def test_connected_headset_is_not_touched(tmp_path: Path) -> None:
    control, api, _, _ = make(tmp_path)
    api.connected = True
    control.step()
    assert not api.sent("startsearch") and not api.sent("startdevice")


def test_commands_are_not_repeated_too_often(tmp_path: Path) -> None:
    control, api, _, clock = make(tmp_path)
    api.devices = ["0212"]
    api.connected = False
    control.step()
    api.connected = False
    clock.now += 1
    control.step()
    assert len(api.sent("startdevice")) == 1


@pytest.mark.parametrize("answer", [{"devices": "x"}, {"devices": [None, {}]}, {}])
def test_strange_answers_do_not_break(tmp_path: Path, answer: dict[str, Any]) -> None:
    control, api, _, _ = make(tmp_path)
    original = api.get

    def get(command: str, params: Mapping[str, str] | None = None) -> dict[str, Any] | None:
        return answer if command == "listdevices" else original(command, params)

    api.get = get  # type: ignore[method-assign]
    control.step()
    assert control.view()["phase"] == "searching"


@pytest.mark.parametrize(
    ("title", "ours"),
    [
        ("NeuroPlayPro 1.12.7", True),
        ("NeuroPlayPro", True),
        ("NeuroPlayPro-setup", False),
        ("", False),
    ],
)
def test_the_program_window_is_found_by_its_title_with_a_version(title: str, ours: bool) -> None:
    assert is_program_window(title) is ours


def test_raw_signal_is_asked_for_in_lsl(tmp_path: Path) -> None:
    control, api, _, _ = make(tmp_path)
    api.filtered = True
    control.step()
    assert api.sent("setsettings") == [{"key": "FilteredDataInLSL", "value": "false"}]
    assert control.view()["filtered"] is False


@pytest.mark.parametrize("answers", [True, False])
def test_filtering_that_cannot_be_switched_off_is_reported_once(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, answers: bool
) -> None:
    control, api, _, clock = make(tmp_path)
    api.filtered, api.stuck, api.accepts = True, True, answers
    control.step()
    clock.now += COMMAND_REPEAT_S
    control.step()
    assert control.view()["filtered"] is True
    assert caplog.text.count("фильтрацию данных в LSL") == 1
    api.filtered = False  # выключили руками
    control.step()
    assert control.view()["filtered"] is False


def test_the_device_info_rates_the_electrodes_until_the_program_goes_silent(
    tmp_path: Path,
) -> None:
    control, api, _, _ = make(tmp_path)
    api.connected = True
    api.info = {"currentChannelsNames": ["O1", "O2"], "quality": [99, 99]}
    ours = [{"name": "O1", "quality": "unstable", "reason": "noise"}]
    control.contact.expect_stream("NeuroPlay-6C (0212)")
    control.step()
    assert control.contact.rate(ours) == [{"name": "O1", "quality": "good"}]
    api.up = False
    control.step()
    assert control.contact.rate(ours) == ours
