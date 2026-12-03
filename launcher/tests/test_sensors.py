import json
import logging
import subprocess
import sys
import threading
import time
import tomllib
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest

from neurotlon_contracts.sensor_devices import DeviceRef
from neurotlon_launcher import sensors
from neurotlon_launcher.api import DisciplineConfig
from neurotlon_launcher.config import ConfigError, parse_config
from neurotlon_launcher.runtime import StationRuntime
from neurotlon_launcher.sensors import (
    BridgeProcess,
    SensorDevice,
    SensorService,
    duplicate_devices,
    missing_roles,
    roles_for,
)
from neurotlon_launcher.setup import SetupForm, SetupService
from neurotlon_launcher.setup_station import SetupStation, form_from
from neurotlon_launcher.testing_discovery import wait_until

SCAN = [
    {"kind": "brainbit", "name": "BrainBit", "serial": "BB-777", "address": "AA:01"},
    {"kind": "callibri", "name": "Callibri_L", "serial": "", "address": "AA:02"},
]


DARTS_DEVICES = {"eeg": DeviceRef(serial="BB-1"), "emg": DeviceRef(serial="CA-2")}


def completed(
    stdout: str = "", code: int = 0, stderr: str = ""
) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], code, stdout, stderr)


def runner_returning(result: subprocess.CompletedProcess[str] | Exception) -> Any:
    calls: list[list[str]] = []

    def run(args: Sequence[str], *, timeout: float) -> subprocess.CompletedProcess[str]:
        calls.append(list(args))
        if isinstance(result, Exception):
            raise result
        return result

    run.calls = calls  # type: ignore[attr-defined]
    return run


def test_roles_per_discipline() -> None:
    assert roles_for("darts") == roles_for("darts", True) == ("eeg", "emg")
    assert roles_for("football") == roles_for("pong") == ("emg_left", "emg_right")
    assert roles_for("football", True) == ("emg",)
    assert roles_for(None) == roles_for("chess") == ()
    assert missing_roles("pong", {"emg_left": DeviceRef(serial="C1")}) == ["emg_right"]
    assert missing_roles("darts", {"eeg": DeviceRef(), "emg": DeviceRef(address="A1")}) == ["eeg"]
    assert duplicate_devices(
        "pong", {"emg_left": DeviceRef(serial="c1"), "emg_right": DeviceRef(serial="C1")}
    )
    assert duplicate_devices(  # один адрес, серийный номер у одной записи неизвестен
        "pong", {"emg_left": DeviceRef(address="A1"), "emg_right": DeviceRef("a1", "C2")}
    )
    assert not duplicate_devices(
        "pong", {"emg_left": DeviceRef("A1", "C1"), "emg_right": DeviceRef("A2", "C2")}
    )


def test_scan_parses_the_bridge_output(tmp_path: Path) -> None:
    noise = "[2026-11-23 16:23:49.183] [sdk_log] [warning] Failed start BLE scanner\n"
    marked = sensors.SCAN_JSON_MARK + json.dumps(SCAN, ensure_ascii=False)
    run = runner_returning(completed(noise + marked + "\n" + noise))  # SDK шумит до и после
    service = SensorService(tmp_path, "bridge.exe", run)
    devices, error = service.scan()
    assert error is None
    assert devices == [
        SensorDevice("brainbit", "BrainBit", "BB-777", "AA:01"),
        SensorDevice("callibri", "Callibri_L", "", "AA:02"),
    ]
    assert run.calls == [["bridge.exe", "--scan", "--json"]]


@pytest.mark.parametrize(
    ("result", "message"),
    [
        (completed(code=3, stderr="Ошибка: нет Bluetooth-адаптера\n"), "нет Bluetooth-адаптера"),
        (completed("не json"), sensors.SCAN_FAILED),
        (completed(sensors.SCAN_JSON_MARK + "{плохо"), sensors.SCAN_FAILED),
        (completed(""), sensors.SCAN_FAILED),
        (subprocess.TimeoutExpired("bridge", 1), sensors.SCAN_TIMEOUT),
        (FileNotFoundError("нет файла"), "нет файла"),
    ],
)
def test_scan_reports_failures(tmp_path: Path, result: Any, message: str) -> None:
    devices, error = SensorService(tmp_path, "bridge.exe", runner_returning(result)).scan()
    assert devices == []
    assert error is not None and message in error


def test_scan_without_a_bridge_in_the_build(tmp_path: Path) -> None:
    service = SensorService(tmp_path, "")
    assert not service.available
    assert service.scan() == ([], sensors.NO_BRIDGE)


def test_bridge_toml_roundtrip_matches_the_bridge_config(tmp_path: Path) -> None:
    service = SensorService(tmp_path, "bridge.exe")
    service.save_devices(
        {
            "eeg": DeviceRef(serial="BB-1"),
            "emg": DeviceRef(address="A2", serial='CA "2"', name="Callibri", kind="callibri"),
            "emg_left": DeviceRef(),
            "junk": DeviceRef(serial="x"),
        }
    )
    saved = service.saved_devices()
    assert saved == {
        "eeg": DeviceRef(serial="BB-1", kind="brainbit"),
        "emg": DeviceRef(address="A2", serial='CA "2"', name="Callibri", kind="callibri"),
    }
    from neurotlon_bridge.config import load_config as bridge_load

    config = bridge_load(service.toml_path)  # тот самый разбор, который сделает мост
    assert config.devices == saved
    assert SensorService(tmp_path / "none", "x").saved_devices() == {}


# --- надзор за мостом ----------------------------------------------------------------------


class FakeProc:
    def __init__(self, code: int, stderr: str, block: threading.Event | None = None) -> None:
        self.returncode: int | None = None
        self.stderr = _Pipe(stderr, block)
        self.stdin = _Stdin(block)
        self._code = code
        self._block = block
        self.terminated = False

    def poll(self) -> int | None:
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        if self._block is not None:
            self._block.wait(timeout)
        self.returncode = self._code
        return self._code

    def terminate(self) -> None:
        self.terminated = True
        if self._block is not None:
            self._block.set()

    def kill(self) -> None:
        self.terminate()


class _Stdin:
    """Канал моста: его конец отпускает «процесс», как настоящий мост с `--stop-on-stdin-eof`."""

    def __init__(self, block: threading.Event | None) -> None:
        self._block = block
        self.closed = False

    def close(self) -> None:
        self.closed = True
        if self._block is not None:
            self._block.set()


class _Pipe:
    def __init__(self, text: str, block: threading.Event | None) -> None:
        self._text = text
        self._block = block

    def __iter__(self) -> Iterator[str]:
        if self._block is not None:
            self._block.wait()
        return iter(self._text.splitlines(keepends=True))


def test_bridge_is_restarted_with_growing_pauses_and_reports_the_last_error() -> None:
    attempts = [FakeProc(3, "x\nОшибка: нет Bluetooth-адаптера\n") for _ in range(3)]
    delays: list[float] = []
    done = threading.Event()
    spawned: list[Sequence[str]] = []

    def popen(args: Sequence[str]) -> Any:
        spawned.append(args)
        return attempts[len(spawned) - 1]

    def sleep(delay: float) -> bool:
        delays.append(delay)
        if len(delays) == 3:
            done.set()
            return True  # хватит: просим надзор остановиться
        return False

    bridge = BridgeProcess(["bridge.exe", "--profile", "pong"], "hardware", popen, sleep)
    bridge.start()
    assert done.wait(5)
    bridge.stop()
    assert delays == [3.0, 6.0, 12.0]
    assert len(spawned) == 3
    status = bridge.status()
    assert (status.mode, status.ok) == ("hardware", False)
    assert status.error == "Ошибка: нет Bluetooth-адаптера"


def test_running_bridge_is_ok_and_is_stopped_with_the_launcher() -> None:
    block = threading.Event()
    proc = FakeProc(0, "", block)
    started = threading.Event()

    def popen(args: Sequence[str]) -> Any:
        started.set()
        return proc

    bridge = BridgeProcess(["bridge.exe"], "emulate", popen)
    bridge.start()
    assert started.wait(5)
    assert bridge.status().ok
    bridge.stop()
    assert proc.stdin.closed
    assert not proc.terminated  # вышел сам: принудительно не завершаем


def test_bridge_that_cannot_start_reports_the_reason() -> None:
    stop_after = threading.Event()

    def popen(args: Sequence[str]) -> Any:
        raise FileNotFoundError("neurotlon-bridge.exe")

    def sleep(delay: float) -> bool:
        stop_after.set()
        return True

    bridge = BridgeProcess(["bridge.exe"], "hardware", popen, sleep)
    bridge.start()
    assert stop_after.wait(5)
    bridge.stop()
    assert "не запустился" in (bridge.status().error or "")


def test_stop_waits_ten_seconds_for_the_bridge_and_only_then_kills_it(
    caplog: pytest.LogCaptureFixture,
) -> None:
    waits: list[float | None] = []

    class Stuck(FakeProc):
        def wait(self, timeout: float | None = None) -> int:
            if timeout is not None and timeout > 5 and not self.terminated:
                waits.append(timeout)
                raise subprocess.TimeoutExpired("bridge", timeout)
            return super().wait(timeout)

    block = threading.Event()
    proc = Stuck(1, "", block)
    started = threading.Event()

    def popen(args: Sequence[str]) -> Any:
        started.set()
        return proc

    bridge = BridgeProcess(["bridge.exe"], "hardware", popen)
    bridge.start()
    assert started.wait(5)
    wait_until(lambda: bridge.status().ok)
    bridge.stop()
    assert sensors.STOP_WAIT_S == 10.0
    assert len(waits) == 1 and waits[0] is not None and 9.0 < waits[0] <= 10.0
    assert proc.stdin.closed and proc.terminated
    assert "принудительно" in caplog.text


def test_a_real_bridge_process_stops_by_itself_when_the_launcher_closes_its_pipe(
    caplog: pytest.LogCaptureFixture,
) -> None:
    code = "import sys\nsys.stdin.read()\nprint('released', file=sys.stderr, flush=True)\n"
    bridge = BridgeProcess([sys.executable, "-c", code], "hardware")
    with caplog.at_level(logging.INFO):
        bridge.start()
        wait_until(lambda: bridge.status().ok, 15)
        bridge.stop()
    assert "мост остановился сам" in caplog.text
    assert "bridge: released" in caplog.text


# --- настройки и запуск ---------------------------------------------------------------------


def test_config_accepts_a_bridge_mode_and_rejects_others() -> None:
    base: dict[str, Any] = {
        "server_url": "https://x",
        "token_file": "t",
        "game": {"command": ["g"]},
    }
    assert parse_config(base, Path("/c")).bridge_mode == "external"
    assert (
        parse_config({**base, "bridge": {"mode": "hardware"}}, Path("/c")).bridge_mode == "hardware"
    )
    with pytest.raises(ConfigError):
        parse_config({**base, "bridge": {"mode": "magic"}}, Path("/c"))


def test_runtime_builds_the_bridge_command_from_the_mode(tmp_path: Path) -> None:
    def config(mode: str) -> Any:
        return parse_config(
            {
                "server_url": "https://x",
                "token_file": "t",
                "game": {"command": ["g"]},
                "bridge": {"mode": mode, "port": 9100},
            },
            tmp_path,
        )

    make = StationRuntime._make_bridge
    assert make(config("external"), "pong", "bridge.exe") is None
    assert make(config("hardware"), "pong", "") is None  # моста в установке нет
    hardware = make(config("hardware"), "pong", "bridge.exe")
    assert hardware is not None
    assert hardware._args == [
        "bridge.exe", "--profile", "pong", "--port", "9100",
        "--headless", "--config", str(tmp_path / "bridge.toml"),
        "--state-dir", str(config("hardware").data_dir), "--stop-on-stdin-eof",
    ]  # fmt: skip
    emulate = make(config("emulate"), "darts", "bridge.exe")
    assert emulate is not None
    assert emulate._args == [
        "bridge.exe", "--profile", "darts", "--port", "9100", "--eeg-method", "alpha",
        "--emulate", "--auto", "--headless", "--stop-on-stdin-eof",
    ]  # fmt: skip


def test_the_bridge_always_gets_alpha_even_with_emotions_in_the_saved_settings(
    tmp_path: Path,
) -> None:
    def config(mode: str) -> Any:
        return parse_config(
            {
                "server_url": "https://x",
                "token_file": "t",
                "game": {"command": ["g"]},
                "bridge": {"mode": mode, "port": 9100, "eeg_method": "emotions"},
            },
            tmp_path,
        )

    make = StationRuntime._make_bridge
    for mode in ("hardware", "emulate"):
        bridge = make(config(mode), "darts", "bridge.exe")
        assert bridge is not None
        assert bridge._args[bridge._args.index("--eeg-method") + 1] == "alpha"
    for discipline in ("pong", "football"):
        without = make(config("hardware"), discipline, "bridge.exe")
        assert without is not None
        assert "--eeg-method" not in without._args


def test_saving_writes_alpha_over_an_old_emotions_setting(tmp_path: Path) -> None:
    service = make_service(tmp_path, DisciplineConfig("darts", "bci", 240))
    service.save(full_form(tmp_path, devices=DARTS_DEVICES), "darts")
    written = service._path.read_text(encoding="utf-8")
    service._path.write_text(written.replace('"alpha"', '"emotions"'), encoding="utf-8")
    assert "eeg_method" not in service.defaults()
    service.save(full_form(tmp_path, devices=DARTS_DEVICES), "darts")
    saved = tomllib.loads(service._path.read_text(encoding="utf-8"))
    assert saved["bridge"]["eeg_method"] == "alpha"
    bridge_toml = service.sensors.toml_path.read_text(encoding="utf-8")
    assert "eeg_method" not in bridge_toml


def make_service(tmp_path: Path, outcome: DisciplineConfig, scan: Any = None) -> SetupService:
    class Client:
        def get_config(self) -> DisciplineConfig:
            return outcome

        def close(self) -> None:
            pass

    run = scan or runner_returning(completed(sensors.SCAN_JSON_MARK + json.dumps(SCAN)))
    return SetupService(
        tmp_path / "cfg" / "launcher.toml",
        lambda url, token, ca: Client(),
        sensors=SensorService(tmp_path / "cfg", "bridge.exe", run),
    )


def full_form(tmp_path: Path, **changes: Any) -> SetupForm:
    game = tmp_path / "Game.exe"
    game.write_bytes(b"MZ")
    values: dict[str, Any] = {
        "server_url": "https://h",
        "token": "a-very-long-station-token-0123",
        "game_path": str(game),
        "sensors": "hardware",
        "devices": {},
    }
    values.update(changes)
    return SetupForm(**values)


def test_hardware_mode_needs_a_serial_for_each_role_of_the_discipline(tmp_path: Path) -> None:
    service = make_service(tmp_path, DisciplineConfig("pong", "bci", 240))
    result = service.check(full_form(tmp_path))
    assert result.discipline == "pong"  # дисциплина известна: форма покажет нужные поля
    assert result.error is not None and result.error.startswith("Назначьте датчики")
    assert "игрока 1 (слева)" in result.error and "игрока 2 (справа)" in result.error
    assert "рука" not in result.error
    same = full_form(
        tmp_path,
        devices={"emg_left": DeviceRef(serial="C1"), "emg_right": DeviceRef("A9", "c1")},
    )
    assert service.check(same).error == "Один и тот же датчик назначен двум сигналам"
    by_address = full_form(
        tmp_path, devices={"emg_left": DeviceRef("A1"), "emg_right": DeviceRef("a1")}
    )
    assert service.check(by_address).error == "Один и тот же датчик назначен двум сигналам"
    ok = full_form(
        tmp_path, devices={"emg_left": DeviceRef("A1"), "emg_right": DeviceRef(serial="C2")}
    )
    assert service.check(ok).ok


def test_emulator_and_external_modes_need_no_serials(tmp_path: Path) -> None:
    service = make_service(tmp_path, DisciplineConfig("darts", "bci", 240))
    assert service.check(full_form(tmp_path, sensors="emulate")).ok
    assert service.check(full_form(tmp_path, sensors="")).ok
    assert service.check(full_form(tmp_path, sensors="warp")).error == sensors_mode_error()


def sensors_mode_error() -> str:
    from neurotlon_launcher.setup import SENSORS_MODE

    return SENSORS_MODE


def test_saving_writes_the_bridge_mode_and_bridge_toml(tmp_path: Path) -> None:
    service = make_service(tmp_path, DisciplineConfig("darts", "bci", 240))
    devices = {
        "eeg": DeviceRef("AA:01", "BB-1", "BrainBit", "brainbit"),
        "emg": DeviceRef("AA:02", "CA-2", "Callibri", "callibri"),
    }
    service.save(full_form(tmp_path, devices=devices))
    from neurotlon_launcher.config import load_config

    config = load_config(tmp_path / "cfg" / "launcher.toml")
    assert config.bridge_mode == "hardware"
    assert service.sensors.saved_devices() == devices
    written = service.sensors.toml_path.read_text(encoding="utf-8")
    assert "[devices.emg]" in written and 'address = "AA:02"' in written
    defaults = service.defaults()
    assert defaults["sensors"] == "hardware"
    assert defaults["devices"] == {"eeg": "BB-1", "emg": "CA-2"}  # для прежнего окна


def test_a_build_without_a_bridge_refuses_hardware_mode(tmp_path: Path) -> None:
    class Client:
        def get_config(self) -> DisciplineConfig:
            return DisciplineConfig("darts", "bci", 240)

        def close(self) -> None:
            pass

    service = SetupService(tmp_path / "cfg" / "launcher.toml", lambda u, t, c: Client())
    assert service.defaults()["sensors"] == ""
    result = service.check(
        full_form(tmp_path, devices={"eeg": DeviceRef("A1"), "emg": DeviceRef("A2")})
    )
    assert result.error is not None and "Мост датчиков" in result.error


def test_scan_action_fills_the_state_and_roles_follow_the_discipline(tmp_path: Path) -> None:
    station = SetupStation(make_service(tmp_path, DisciplineConfig("pong", "bci", 240)))
    assert station.command("sensors_scan", None)
    deadline = threading.Event()
    for _ in range(100):
        state = json.loads(station.body)["state"]
        if state["scan"]["phase"] == "done":
            break
        deadline.wait(0.05)
    assert state["scan"]["phase"] == "done"
    assert [d["serial"] for d in state["scan"]["devices"]] == ["BB-777", ""]
    assert state["sensors_available"] is True
    assert state["roles"] == []  # дисциплина станет известна после проверки подключения


def test_form_from_reads_sensor_fields_and_rejects_bad_ones() -> None:
    form = form_from({"sensors": "hardware", "devices": {"eeg": "BB"}})
    assert form is not None and form.sensors == "hardware"
    assert form.devices == {}  # назначение из окна не берётся: его ведёт ядро
    assert form_from({"devices": "nope"}) == form_from({})
    assert form_from({"eeg_method": "emotions"}) == form_from({})  # метод окно не выбирает


def test_children_never_inherit_stdin(monkeypatch: pytest.MonkeyPatch) -> None:
    """Дочерний мост зависал, унаследовав канал stdin, на котором ядро ждёт закрытия окна:
    у рабочего моста свой канал, у разового поиска stdin пуст."""
    seen: list[dict[str, object]] = []

    def fake_popen(args: object, **kwargs: object) -> object:
        seen.append(kwargs)
        return object()

    def fake_run(args: object, **kwargs: object) -> object:
        seen.append(kwargs)
        return subprocess.CompletedProcess([], 0, "", "")

    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    monkeypatch.setattr(subprocess, "run", fake_run)
    sensors._popen(["bridge.exe"])
    sensors._run(["bridge.exe", "--scan"], timeout=1.0)
    assert [kwargs["stdin"] for kwargs in seen] == [subprocess.PIPE, subprocess.DEVNULL]


def test_supervisor_puts_the_bridge_into_a_job_and_closes_it() -> None:
    jobbed: list[object] = []
    closed: list[int] = []
    proc = FakeProc(0, "")

    def fake_job(process: object) -> int:
        jobbed.append(process)
        return 7

    stop = threading.Event()

    def sleep(delay: float) -> bool:
        stop.set()
        return True

    def popen(args: Sequence[str]) -> Any:
        return proc

    bridge = BridgeProcess(["b"], "emulate", popen, sleep)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(sensors, "create_kill_on_close_job", fake_job)
        patch.setattr(sensors, "close_job", closed.append)
        bridge.start()
        assert stop.wait(5)
        bridge.stop()
    assert jobbed == [proc]
    assert closed == [7]


def test_bridge_dies_with_the_launcher(tmp_path: Path) -> None:
    """Ядро убито без штатной остановки: мост в Job Object не остаётся сиротой."""
    if sys.platform != "win32":
        pytest.skip("Job Object is Windows-only")
    script = (
        "import sys, time\n"
        "from neurotlon_launcher import sensors\n"
        "def popen(args):\n"
        "    p = sensors._popen(args)\n"
        "    print(p.pid, flush=True)\n"
        "    return p\n"
        "args = [sys.executable, '-c', 'import time; time.sleep(60)']\n"
        "sensors.BridgeProcess(args, 'emulate', popen).start()\n"
        "time.sleep(60)\n"
    )
    core = subprocess.Popen(
        [sys.executable, "-c", script], stdout=subprocess.PIPE, text=True, cwd=tmp_path
    )
    assert core.stdout is not None
    bridge_pid = int(core.stdout.readline())
    assert pid_alive(bridge_pid)
    core.kill()
    core.wait()
    assert wait_dead(bridge_pid)


def pid_alive(pid: int) -> bool:
    out = subprocess.run(
        ["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True, check=False
    )
    return str(pid) in out.stdout


def wait_dead(pid: int, timeout: float = 10.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if not pid_alive(pid):
            return True
        time.sleep(0.1)
    return False


def test_request_stop_closes_the_pipe_at_once_and_stop_only_waits_for_the_rest(
    caplog: pytest.LogCaptureFixture,
) -> None:
    block = threading.Event()
    proc = FakeProc(0, "", block)
    started = threading.Event()

    def popen(args: Sequence[str]) -> Any:
        started.set()
        return proc

    bridge = BridgeProcess(["bridge.exe"], "hardware", popen)
    bridge.start()
    assert started.wait(5)
    wait_until(lambda: bridge.status().ok)
    bridge.request_stop()
    assert proc.stdin.closed and not proc.terminated
    with caplog.at_level(logging.INFO):
        bridge.stop()
    assert "мост остановился сам" in caplog.text


def test_leaving_the_runtime_asks_the_bridge_to_stop_before_anything_else() -> None:
    calls: list[str] = []

    class Spy:
        def __init__(self, name: str) -> None:
            self.name = name

        def __getattr__(self, method: str) -> Any:
            def call() -> bool:
                calls.append(f"{self.name}.{method}")
                return True

            return call

    runtime = StationRuntime.__new__(StationRuntime)
    for name in ("machine", "bridge", "heartbeat", "sender", "api", "outbox"):
        setattr(runtime, name, Spy(name))
    runtime.__exit__(None, None, None)
    assert calls[:3] == ["bridge.request_stop", "machine.close", "bridge.stop"]
