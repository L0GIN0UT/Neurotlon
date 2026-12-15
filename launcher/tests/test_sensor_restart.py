"""Зависший SDK: перезапуск поиска, повтор неудачного подключения и журнал."""

import logging
from typing import Any

import pytest

from neurotlon_contracts.sensor_devices import DeviceRef
from neurotlon_launcher.sensor_session import SensorSession
from neurotlon_launcher.testing_discovery import (
    FakeProcess,
    Spawner,
    devices,
    item,
    link,
    wait_until,
)

LEFT = "AA:00:00:00:00:02"
RIGHT = "AA:00:00:00:00:03"
FAILED = "Не удалось подключить Red: выключите и включите его и нажмите «Повторить»"


def bridge(command: dict[str, Any]) -> list[dict[str, Any]]:
    if command["cmd"] == "scan" and command["on"]:
        return [devices(item(LEFT, name="Red"), item(RIGHT, name="Blue"))]
    return []


def connects(process: FakeProcess) -> list[str]:
    return [str(c["id"]) for c in process.sent("connect")]


def rows(session: SensorSession) -> dict[str, dict[str, Any]]:
    return {row["id"]: row for row in session.view()["devices"]}


@pytest.fixture
def rig() -> Any:
    spawner = Spawner(bridge)
    session = SensorSession(spawner, background=lambda work: work())
    session.load_assigned(
        {
            "emg_left": DeviceRef(address=LEFT, kind="callibri"),
            "emg_right": DeviceRef(address=RIGHT, kind="callibri"),
        }
    )
    session.scan_start()
    wait_until(lambda: len(connects(spawner.last)) == 2)
    yield session, spawner
    session.close()


def fail(session: SensorSession, spawner: Spawner, address: str) -> None:
    spawner.last.feed(link(address, "failed", error=FAILED))
    wait_until(lambda: rows(session)[address]["link"] == "failed")


def hang_left(session: SensorSession, spawner: Spawner) -> None:
    spawner.last.feed(link(RIGHT, signal=True))
    spawner.last.feed(link(LEFT, "failed", error=FAILED), {"type": "stuck", "id": LEFT})
    wait_until(lambda: len(spawner.processes) == 2 and connects(spawner.last) == [RIGHT])


def test_stuck_sdk_restarts_the_search_and_reconnects_the_others(rig: Any) -> None:
    session, spawner = rig
    hang_left(session, spawner)
    old = spawner.processes[0]
    assert old.input_closed
    view = session.view()
    assert view["phase"] == "scanning"
    assert "Red" in view["note"] and "перезапущен" in view["note"]
    row = rows(session)[LEFT]
    assert row["link"] == "failed" and row["error"] == FAILED
    spawner.last.feed(link(RIGHT, signal=True))
    wait_until(lambda: rows(session)[RIGHT]["link"] == "connected")
    assert connects(spawner.last) == [RIGHT]  # зависший сам не подключается


def test_retry_connects_the_failed_sensor_again(rig: Any) -> None:
    session, spawner = rig
    fail(session, spawner, LEFT)
    assert session.assign("emg_left", LEFT)
    assert connects(spawner.last).count(LEFT) == 2


def test_retry_after_the_restart_and_the_note_goes(rig: Any) -> None:
    session, spawner = rig
    hang_left(session, spawner)
    assert session.assign("emg_left", LEFT)
    assert connects(spawner.last) == [RIGHT, LEFT]
    assert "note" not in session.view()


def test_search_again_resets_failed_sensors(rig: Any) -> None:
    session, spawner = rig
    fail(session, spawner, LEFT)
    session.scan_stop()
    session.scan_start()
    wait_until(lambda: connects(spawner.last).count(LEFT) == 2)
    assert connects(spawner.last).count(RIGHT) == 1  # подключающийся не трогаем


def test_stuck_after_close_starts_nothing(rig: Any) -> None:
    session, spawner = rig
    session.close()
    session.handle_message(1, {"type": "stuck", "id": LEFT})
    assert len(spawner.processes) == 1


def test_connect_success_and_failure_are_logged(rig: Any, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    session, spawner = rig
    session.assign("emg_left", LEFT)
    fail(session, spawner, LEFT)
    spawner.last.feed(link(RIGHT, signal=True))
    wait_until(lambda: rows(session)[RIGHT]["link"] == "connected")
    assert f"датчик Red {LEFT} не подключён за" in caplog.text and FAILED in caplog.text
    assert f"датчик Blue {RIGHT} подключён за" in caplog.text
    session.assign("emg_left", LEFT)
    assert f"подключаем датчик Red {LEFT}" in caplog.text
