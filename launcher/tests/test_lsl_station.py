"""Поток LSL в настройке стенда: единственный подходящий выбирается сам; NeuroPlayPro на
настройке стенда дартса."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from neurotlon_contracts.sensor_devices import DeviceRef
from neurotlon_launcher.neuroplay import NeuroPlayControl
from neurotlon_launcher.sensor_session import SensorSession
from neurotlon_launcher.sensors import missing_roles
from neurotlon_launcher.snapshot import snapshot
from neurotlon_launcher.status import StationStatus
from neurotlon_launcher.testing_discovery import Clock, Spawner, devices, item, wait_until
from neurotlon_launcher.web_bridge import Station

from .test_machine_calibration import Rig as MachineRig
from .test_neuroplay import FakeApi, FakeProgram
from .test_setup_sensors import Rig

STREAM = "NeuroPlay-6C (0212)EEG"
OWN = "STAND-1"


def stream(address: str = STREAM, host: str = OWN, **extra: Any) -> dict[str, Any]:
    made = item(address, "lsl", "NeuroPlay-6C (0212)", address, None)
    return {**made, "host": host, "channels": 6, "rate_hz": 125, **extra}


def session(roles: tuple[str, ...] = ("eeg", "emg")) -> tuple[SensorSession, Spawner]:
    spawner = Spawner()
    made = SensorSession(spawner, Clock(), hostname=OWN)
    made.show_roles(roles)
    made.scan_start()
    return made, spawner


def feed(made: SensorSession, spawner: Spawner, *items: dict[str, Any]) -> None:
    spawner.last.feed(devices(*items))
    wait_until(lambda: {i["id"] for i in items} <= {d["id"] for d in made.view()["devices"]})


def test_the_only_stream_of_this_computer_is_picked_and_connected() -> None:
    made, spawner = session()
    feed(made, spawner, stream(), stream("other", host="STAND-2"))
    assert made.assigned()["eeg"] == DeviceRef(STREAM, STREAM, "NeuroPlay-6C (0212)", "lsl")
    wait_until(lambda: bool(spawner.last.sent("connect")))
    assert spawner.last.sent("connect") == [{"cmd": "connect", "id": STREAM, "kind": "lsl"}]
    row = made.view()["devices"][0]
    assert (row["role"], row["host"], row["channels"], row["rate_hz"]) == ("eeg", OWN, 6, 125)


def test_two_streams_are_left_to_the_volunteer() -> None:
    made, spawner = session()
    feed(made, spawner, stream(), stream("second"))
    assert "eeg" not in made.assigned()


def test_a_stream_of_another_computer_is_not_picked() -> None:
    made, spawner = session()
    feed(made, spawner, stream(host="STAND-2"))
    assert "eeg" not in made.assigned()


def test_a_station_without_eeg_picks_nothing() -> None:
    made, spawner = session(("emg_left", "emg_right"))
    feed(made, spawner, stream())
    assert made.all_assigned() == {}


def test_a_disconnected_stream_is_not_picked_again_until_a_new_search() -> None:
    made, spawner = session()
    feed(made, spawner, stream())
    assert made.unassign("eeg")
    feed(made, spawner, stream(), stream("x", host="STAND-2"))
    assert "eeg" not in made.assigned()
    made.scan_start()
    feed(made, spawner, stream())
    wait_until(lambda: "eeg" in made.assigned())


def test_a_stream_saved_by_name_counts_as_assigned() -> None:
    saved = {
        "eeg": DeviceRef(name="NeuroPlay-6C (0212)", kind="lsl"),
        "emg": DeviceRef("AA:02", kind="callibri"),
    }
    assert missing_roles("darts", saved) == []


class Programs:
    def __init__(self) -> None:
        self.made: list[tuple[Path, FakeProgram]] = []

    def __call__(self, exe: Path) -> NeuroPlayControl:
        program = FakeProgram(running=True)
        self.made.append((exe, program))
        return NeuroPlayControl(exe, FakeApi(), program)


def test_darts_setup_runs_neuroplay_and_opens_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    programs = Programs()
    made = Rig(tmp_path, "darts")
    made.station._neuroplay_factory = programs
    made.start()
    made.check()
    made.station.tick()
    assert len(programs.made) == 1
    assert made.state()["neuroplay"]["can_open"] is True
    assert made.station.command("neuroplay_open", None)
    assert programs.made[0][1].raised == 1
    made.station.stop()


@pytest.mark.parametrize("discipline", ["football", "pong"])
def test_other_stations_do_not_touch_neuroplay(tmp_path: Path, discipline: str) -> None:
    programs = Programs()
    made = Rig(tmp_path, discipline)
    made.station._neuroplay_factory = programs
    made.start()
    made.check()
    made.station.tick()
    assert programs.made == [] and made.state()["neuroplay"] is None
    assert not made.station.command("neuroplay_open", None)
    made.station.stop()


def test_station_snapshot_carries_neuroplay_and_the_open_command(tmp_path: Path) -> None:
    rig = MachineRig("darts")
    program = FakeProgram(running=True)
    control = NeuroPlayControl(tmp_path / "NeuroPlayPro.exe", FakeApi(), program)

    def status() -> StationStatus:
        return StationStatus(0, 0, True, ())

    station = Station(rig.machine, status, neuroplay=control)
    assert station.command("neuroplay_open", None) and program.raised == 1
    assert snapshot(rig.machine, status(), neuroplay=control.view())["neuroplay"]["phase"]
    assert not Station(rig.machine, status).command("neuroplay_open", None)


def test_a_stream_seen_before_the_station_roles_are_known_is_picked_on_the_next_tick() -> None:
    spawner = Spawner()
    made = SensorSession(spawner, Clock(), hostname=OWN)
    made.scan_start()
    feed(made, spawner, stream())
    assert made.all_assigned() == {}
    made.show_roles(("eeg", "emg"))
    made.tick()  # новых сообщений моста может долго не быть
    assert made.assigned()["eeg"].address == STREAM
    wait_until(lambda: bool(spawner.last.sent("connect")))
