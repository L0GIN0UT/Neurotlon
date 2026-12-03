"""Посадка электродов BrainBit: из сообщений моста в снимок станции (настройка и калибровка)."""

import time
from typing import Any

import pytest

from neurotlon_bridge.emulator import EmulatedSource
from neurotlon_bridge.server import BridgeServer, BridgeThread
from neurotlon_contracts.electrodes import Electrode, to_items
from neurotlon_launcher.bridge_link import LinkView, SocketBridgeLink
from neurotlon_launcher.sensor_session import SensorSession
from neurotlon_launcher.snapshot import electrodes_view
from neurotlon_launcher.testing_discovery import Spawner, devices, item, link, wait_until

BB = "AA:00:00:00:00:01"
FOUND = (Electrode("O1", "good"), Electrode("O2", "bad", "mains"))


def until(condition: Any, timeout_s: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return bool(condition())


def test_link_follows_the_bridge_and_forgets_on_disconnect() -> None:
    source = EmulatedSource("darts", time.monotonic, contact="mixed")
    bridge = BridgeServer(source, port=0)
    thread = BridgeThread(bridge)
    thread.start()
    client = SocketBridgeLink("127.0.0.1", bridge.port)
    try:
        assert until(lambda: client.view().electrodes == source.electrodes())
        source.set_contact("good")
        assert until(lambda: client.view().electrodes == source.electrodes())
        thread.stop()
        assert until(lambda: client.view().link == "lost")
        assert client.view().electrodes == ()
    finally:
        client.close()
        if thread.alive:
            thread.stop()


@pytest.mark.parametrize(
    ("view", "expected"),
    [
        (LinkView("live", electrodes=FOUND), to_items(FOUND)),
        (LinkView("live"), None),  # старый мост или набор без ЭЭГ
        (LinkView("lost", electrodes=FOUND), None),
    ],
)
def test_snapshot_shows_electrodes_only_on_a_live_link(
    view: LinkView, expected: list[dict[str, str]] | None
) -> None:
    assert electrodes_view(view) == expected


def started() -> tuple[SensorSession, Spawner]:
    spawner = Spawner()
    session = SensorSession(spawner)
    assert session.scan_start()
    spawner.last.feed(devices(item(BB, "brainbit", "BrainBit", "BB-1")))
    wait_until(lambda: bool(session.view()["devices"]))
    assert session.assign("eeg", BB)
    return session, spawner


def row(session: SensorSession) -> dict[str, Any]:
    found: dict[str, Any] = session.view()["devices"][0]
    return found


def test_setup_row_carries_the_electrodes_of_a_connected_brainbit() -> None:
    session, spawner = started()
    assert row(session)["electrodes"] is None
    message = link(BB, "connected", signal=True)
    spawner.last.feed({**message, "electrodes": to_items(FOUND)})
    wait_until(lambda: row(session)["electrodes"] == to_items(FOUND))
    spawner.last.feed(message)  # мост без оценки
    wait_until(lambda: row(session)["electrodes"] is None)
    session.close()
