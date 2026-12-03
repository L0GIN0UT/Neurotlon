import io
import tomllib
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from neurotlon_contracts.sensor_devices import DeviceRef
from neurotlon_launcher.config import ConfigError, load_config, parse_config
from neurotlon_launcher.game import Aborted, GameOutcome, GameRequest
from neurotlon_launcher.game_marks import MarkedRunner
from neurotlon_launcher.runtime import StationRuntime
from neurotlon_launcher.sensors import BridgeProcess, SensorService
from neurotlon_launcher.setup import SetupForm, SetupService
from neurotlon_launcher.setup_station import form_from

BASE: dict[str, Any] = {"server_url": "https://x", "token_file": "t", "game": {"command": ["g"]}}


def config(tmp_path: Path, mode: str, record: bool | None = None) -> Any:
    data = {**BASE, "bridge": {"mode": mode}}
    if record is not None:
        data["station"] = {"record_signals": record}
    return parse_config(data, tmp_path)


def test_old_settings_without_the_field_mean_no_recording(tmp_path: Path) -> None:
    assert config(tmp_path, "hardware").record_signals is False
    assert config(tmp_path, "hardware", True).record_signals is True
    with pytest.raises(ConfigError, match="record_signals"):
        parse_config({**BASE, "station": {"record_signals": "yes"}}, tmp_path)


@pytest.mark.parametrize(
    ("mode", "record", "expected"),
    [("hardware", None, False), ("hardware", True, True), ("emulate", True, False)],
)
def test_the_bridge_gets_the_folder_only_when_asked_and_on_real_sensors(
    tmp_path: Path, mode: str, record: bool | None, expected: bool
) -> None:
    bridge = StationRuntime._make_bridge(config(tmp_path, mode, record), "pong", "bridge.exe")
    assert bridge is not None
    args = bridge._args
    assert ("--record-dir" in args) is expected
    if expected:
        folder = Path(args[args.index("--record-dir") + 1])
        assert folder == config(tmp_path, mode).data_dir / "recordings"


def service(tmp_path: Path) -> SetupService:
    folder = tmp_path / "cfg"
    return SetupService(folder / "launcher.toml", sensors=SensorService(folder, "bridge.exe"))


def full_form(tmp_path: Path, **over: Any) -> SetupForm:
    game = tmp_path / "Pong.exe"
    game.write_bytes(b"MZ")
    devices = {"emg_left": DeviceRef(serial="a"), "emg_right": DeviceRef(serial="b")}
    return SetupForm(
        server_url="https://192.168.1.10",
        token="t" * 32,
        game_path=str(game),
        sensors="hardware",
        devices=devices,
        **over,
    )


def test_the_choice_is_saved_and_offered_back_with_the_folder(tmp_path: Path) -> None:
    svc = service(tmp_path)
    folder = str(tmp_path / "cfg" / "data" / "recordings")
    assert svc.defaults()["record_signals"] is False
    assert svc.recordings_dir() == folder
    svc.save(full_form(tmp_path, record_signals=True), "pong")
    path = tmp_path / "cfg" / "launcher.toml"
    assert tomllib.loads(path.read_text(encoding="utf-8"))["station"]["record_signals"] is True
    assert load_config(path).record_signals is True
    assert svc.defaults()["record_signals"] is True
    assert Path(svc.recordings_dir()) == Path(folder)
    svc.save(full_form(tmp_path), "pong")
    assert load_config(path).record_signals is False


def test_the_window_form_carries_the_flag() -> None:
    parsed = form_from({"record_signals": True})
    assert parsed is not None and parsed.record_signals is True
    assert form_from({}) == SetupForm()
    assert form_from({"record_signals": "true"}) is None


class _Runner:
    def __init__(self) -> None:
        self.outcome: GameOutcome | None = None
        self.fail = False

    def start(self, request: GameRequest) -> None:
        if self.fail:
            raise OSError("no game")

    def poll(self) -> GameOutcome | None:
        return self.outcome

    def stop(self) -> None:
        pass


def request() -> GameRequest:
    return GameRequest(uuid.uuid4(), "pong", 60, ())


def test_game_start_and_end_are_marked_once() -> None:
    marks: list[str] = []
    inner = _Runner()
    runner = MarkedRunner(inner, marks.append)
    runner.stop()  # игры не было: отмечать нечего
    runner.start(request())
    assert runner.poll() is None
    inner.outcome = Aborted("x")
    runner.poll()
    runner.stop()
    assert marks == ["game_start", "game_end"]
    inner.outcome = None
    runner.start(request())
    runner.stop()
    assert marks[2:] == ["game_start", "game_end"]
    inner.fail = True
    with pytest.raises(OSError):
        runner.start(request())
    assert len(marks) == 4


class _Pipe(io.StringIO):
    def __init__(self) -> None:
        super().__init__()
        self.broken = False

    def write(self, text: str) -> int:
        if self.broken:
            raise OSError("broken pipe")
        return super().write(text)


class _Proc:
    def __init__(self) -> None:
        self.stdin = _Pipe()

    def poll(self) -> None:
        return None


def test_a_mark_goes_to_the_bridge_channel_and_never_raises() -> None:
    def popen(args: Sequence[str]) -> Any:
        raise AssertionError("not started")

    bridge = BridgeProcess(["bridge"], "hardware", popen)
    bridge.mark("game_start")  # моста ещё нет
    proc = _Proc()
    bridge._set(proc, None)  # type: ignore[arg-type]
    bridge.mark("game_start")
    assert proc.stdin.getvalue() == "game_start\n"
    proc.stdin.broken = True
    bridge.mark("game_end")
    proc.stdin.close()
    bridge.mark("game_end")
