from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from neurotlon_server.models import Discipline, GameSession, session_participant

from .conftest import FakeClock, login_as, make_user
from .station_helpers import API, FINISHED, SESSION_A, SESSION_B, make_station, seed_people

BEAT = {"state": "playing", "queue_length": 0, "sensors": {}}


def start(
    codes: list[str], session_id: str = SESSION_A, discipline: str = "darts"
) -> dict[str, Any]:
    return {"session_id": session_id, "discipline": discipline, "participant_codes": codes}


def test_start_creates_session_and_participants(client: TestClient, db: Session) -> None:
    seed_people(db)
    station_id, headers = make_station(db, "p1", "pong")
    response = client.post(
        f"{API}/sessions", json=start(["NT03", "NT04"], discipline="pong"), headers=headers
    )
    assert response.status_code == 201
    session = db.get(GameSession, SESSION_A)
    assert session is not None
    assert session.station_id == station_id
    assert session.closed_at is None
    assert db.scalar(select(func.count()).select_from(session_participant)) == 2


def test_start_is_idempotent(client: TestClient, db: Session) -> None:
    seed_people(db)
    _, headers = make_station(db, "d1", "darts")
    assert client.post(f"{API}/sessions", json=start(["NT01"]), headers=headers).status_code == 201
    assert client.post(f"{API}/sessions", json=start(["NT01"]), headers=headers).status_code == 200
    assert db.scalar(select(func.count()).select_from(GameSession)) == 1


def test_start_conflicting_replay_is_409(client: TestClient, db: Session) -> None:
    seed_people(db)
    _, headers = make_station(db, "d1", "darts")
    client.post(f"{API}/sessions", json=start(["NT01"]), headers=headers)
    response = client.post(f"{API}/sessions", json=start(["NT02"]), headers=headers)
    assert response.status_code == 409
    assert response.json()["code"] == "session_conflict"


def test_start_unknown_participant_is_422(client: TestClient, db: Session) -> None:
    seed_people(db)
    _, headers = make_station(db, "d1", "darts")
    response = client.post(f"{API}/sessions", json=start(["NT01", "NT99"]), headers=headers)
    assert response.status_code == 422
    assert response.json()["code"] == "unknown_participant"
    assert db.scalar(select(func.count()).select_from(GameSession)) == 0


def test_start_busy_on_live_other_station_only(
    client: TestClient, db: Session, clock: FakeClock
) -> None:
    seed_people(db)
    _, first = make_station(db, "d1", "darts")
    _, second = make_station(db, "d2", "darts")
    client.post(f"{API}/stations/me/heartbeat", json=BEAT, headers=first)
    client.post(f"{API}/sessions", json=start(["NT01"]), headers=first)

    response = client.post(f"{API}/sessions", json=start(["NT01"], SESSION_B), headers=second)
    assert response.status_code == 409
    assert response.json()["code"] == "busy_on_other_station"

    clock.advance(seconds=31)  # the first station went silent
    ok = client.post(f"{API}/sessions", json=start(["NT01"], SESSION_B), headers=second)
    assert ok.status_code == 201


def test_abandoned_session_does_not_block_while_station_keeps_heartbeating(
    client: TestClient, db: Session, clock: FakeClock
) -> None:
    seed_people(db)
    _, first = make_station(db, "d1", "darts")
    _, second = make_station(db, "d2", "darts")
    client.post(f"{API}/stations/me/heartbeat", json=BEAT, headers=first)
    client.post(f"{API}/sessions", json=start(["NT01"]), headers=first)
    duration = db.get(Discipline, "darts")
    assert duration is not None

    clock.advance(seconds=duration.game_duration_s + 299)
    client.post(f"{API}/stations/me/heartbeat", json=BEAT, headers=first)
    assert (
        client.post(f"{API}/sessions", json=start(["NT01"], SESSION_B), headers=second).status_code
        == 409
    )

    clock.advance(seconds=2)  # game time + 300 s passed, heartbeats are still alive
    client.post(f"{API}/stations/me/heartbeat", json=BEAT, headers=first)
    ok = client.post(f"{API}/sessions", json=start(["NT01"], SESSION_B), headers=second)
    assert ok.status_code == 201


SESSION_C = "11111111-2222-4333-8444-555555555555"


def _beat(client: TestClient, headers: dict[str, str], state: str, session_id: str) -> None:
    body = {**BEAT, "state": state, "session_id": session_id}
    assert (
        client.post(f"{API}/stations/me/heartbeat", json=body, headers=headers).status_code == 204
    )


def _pong_match(client: TestClient, db: Session) -> tuple[dict[str, str], dict[str, str], int]:
    """A pong match of NT03/NT04 is running; returns its station, a darts one and pong time."""
    seed_people(db)
    _, pong = make_station(db, "p1", "pong")
    _, darts = make_station(db, "d1", "darts")
    _beat(client, pong, "calibrating", SESSION_A)
    body = start(["NT03", "NT04"], discipline="pong")
    assert client.post(f"{API}/sessions", json=body, headers=pong).status_code == 201
    settings = db.get(Discipline, "pong")
    assert settings is not None
    return pong, darts, settings.game_duration_s


def _darts_start(client: TestClient, headers: dict[str, str]) -> int:
    return client.post(
        f"{API}/sessions", json=start(["NT03"], SESSION_B), headers=headers
    ).status_code


@pytest.mark.parametrize("state", ["calibrating", "playing"])
def test_pong_players_stay_busy_as_long_as_the_match_is_reported(
    client: TestClient, db: Session, clock: FakeClock, state: str
) -> None:
    pong, darts, _ = _pong_match(client, db)
    clock.advance(seconds=24 * 3600)  # pong has no time limit
    _beat(client, pong, state, SESSION_A)
    assert _darts_start(client, darts) == 409


@pytest.mark.parametrize("after_s", [31, 24 * 3600])
def test_switched_off_pong_station_does_not_hold_the_players(
    client: TestClient, db: Session, clock: FakeClock, after_s: int
) -> None:
    _, darts, _ = _pong_match(client, db)
    clock.advance(seconds=after_s)  # no heartbeat since the PC was switched off
    assert _darts_start(client, darts) == 201


def test_pong_session_the_station_left_ends_after_the_usual_slack(
    client: TestClient, db: Session, clock: FakeClock
) -> None:
    pong, darts, duration = _pong_match(client, db)
    clock.advance(seconds=duration + 301)
    client.post(f"{API}/stations/me/heartbeat", json={**BEAT, "state": "idle"}, headers=pong)
    assert _darts_start(client, darts) == 201


@pytest.mark.parametrize("known_to_server", [True, False])
def test_running_another_session_abandons_the_old_match(
    client: TestClient, db: Session, clock: FakeClock, known_to_server: bool
) -> None:
    pong, darts, _ = _pong_match(client, db)
    clock.advance(seconds=10)
    if known_to_server:  # otherwise the next match was started without a connection
        other = start(["NT01", "NT02"], SESSION_C, "pong")
        assert client.post(f"{API}/sessions", json=other, headers=pong).status_code == 201
    _beat(client, pong, "playing", SESSION_C)
    assert _darts_start(client, darts) == 201

    late = {  # the result of the abandoned match arrives from the offline buffer
        "session_id": SESSION_A,
        "discipline": "pong",
        "section": "bci",
        "finished_at": FINISHED,
        "entries": [
            {"participant_code": "NT03", "outcome": "completed", "points": 5, "wins": 1},
            {"participant_code": "NT04", "outcome": "completed", "points": 3, "wins": 0},
        ],
    }
    assert client.post(f"{API}/results", json=late, headers=pong).status_code == 201


def test_start_validation_and_wrong_discipline(client: TestClient, db: Session) -> None:
    seed_people(db)
    _, headers = make_station(db, "d1", "darts")
    for bad in (
        start([]),
        start(["NT01", "NT01"]),
        start(["NT1"]),
        start(["NT01", "NT02", "NT03"]),
    ):
        assert client.post(f"{API}/sessions", json=bad, headers=headers).status_code == 422
    response = client.post(
        f"{API}/sessions", json=start(["NT01"], discipline="pong"), headers=headers
    )
    assert response.status_code == 403
    assert response.json()["code"] == "wrong_discipline"


def test_volunteer_cannot_start_session(app: FastAPI, db: Session) -> None:
    seed_people(db)
    make_user(db, "vol", role="volunteer", discipline="darts")
    response = login_as(app, "vol").post(f"{API}/sessions", json=start(["NT01"]))
    assert response.status_code == 403
