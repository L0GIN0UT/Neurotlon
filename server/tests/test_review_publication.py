"""Review of the owner's answers: one technical win per pair, no races, guarded settings and
conflicts, new endpoints closed to stations and other sites."""

import threading
import time
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from neurotlon_server import technical_win_api

from .conftest import login_as, make_user
from .station_helpers import API, SESSION_A, SESSION_B, make_station, pong_body
from .test_publication import win
from .test_rules_api import (
    SESSION_C,
    Stations,
    admin_client,
    football_body,
    place_all,
    post,
    rows,
    settings,
    stations,
    validate,
    walkover_body,
)

__all__ = ["stations"]


def forfeit(session_id: str, winner: str, loser: str) -> dict[str, Any]:
    """A walkover as the tablet sends it: the finished player gets wins=1."""
    body = pong_body(session_id)
    body["entries"] = [
        {"participant_code": winner, "outcome": "completed", "points": 0, "wins": 1},
        {"participant_code": loser, "outcome": "not_completed", "reason": "no_show"},
    ]
    return body


def technical(db: Session) -> list[int]:
    return [r.participant_id for r in rows(db) if r.technical and r.voided_at is None]


# --- one technical win per pair -------------------------------------------------------------


def test_crossed_walkovers_cannot_give_both_players_a_technical_win(
    app: FastAPI, client: TestClient, db: Session, stations: Stations
) -> None:
    place_all(db)
    post(client, stations, forfeit(SESSION_B, "NT03", "NT04"))
    post(client, stations, forfeit(SESSION_C, "NT04", "NT03"))
    admin = admin_client(app, db)
    for code, opponent in (("NT03", "NT04"), ("NT04", "NT03")):
        response = win(admin, code)
        assert (response.status_code, response.json()["code"]) == (409, "technical_win_refused")
        assert opponent in response.json()["detail"]
        assert "аннулир" in response.json()["detail"]
    assert technical(db) == []


def test_opponent_with_a_technical_win_blocks_a_player_without_a_row(
    app: FastAPI, client: TestClient, db: Session, stations: Stations
) -> None:
    place_all(db)
    post(client, stations, forfeit(SESSION_B, "NT03", "NT04"))
    admin = admin_client(app, db)
    assert win(admin, "NT03").status_code == 201
    theirs = next(r for r in rows(db) if r.outcome == "not_completed")
    theirs.voided_at = datetime(2027, 1, 1, tzinfo=UTC)
    db.commit()
    response = win(admin, "NT04")
    assert (response.status_code, response.json()["code"]) == (409, "technical_win_refused")
    assert len(technical(db)) == 1


# --- parallel requests ----------------------------------------------------------------------


def slow_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    """Widen the window between the reads of a technical win and its writes."""
    original = technical_win_api._pong_rows

    def delayed(*args: Any) -> Any:
        found = original(*args)
        time.sleep(0.2)
        return found

    monkeypatch.setattr(technical_win_api, "_pong_rows", delayed)


def test_parallel_technical_wins_give_one(
    app: FastAPI, db: Session, stations: Stations, monkeypatch: pytest.MonkeyPatch
) -> None:
    place_all(db)
    first = admin_client(app, db)
    second = login_as(app, "adm")
    slow_reads(monkeypatch)
    codes: list[int] = []
    threads = [
        threading.Thread(target=lambda c=c, p=p: codes.append(win(c, p).status_code))
        for c, p in ((first, "NT03"), (second, "NT04"))
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert sorted(codes) == [201, 409]
    assert len(rows(db)) == 2 and len(technical(db)) == 1


def test_a_parallel_correction_of_the_opponent_waits_for_the_technical_win(
    app: FastAPI,
    client: TestClient,
    db: Session,
    stations: Stations,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    place_all(db)
    post(client, stations, forfeit(SESSION_B, "NT03", "NT04"))
    first = admin_client(app, db)
    second = login_as(app, "adm")
    other = next(r for r in rows(db) if r.outcome == "not_completed")
    slow_reads(monkeypatch)
    thread = threading.Thread(target=lambda: win(first, "NT03"))
    thread.start()
    time.sleep(0.1)
    finished = {"outcome": "completed", "points": 5, "wins": 0, "change_reason": "r"}
    response = second.patch(f"{API}/results/{other.id}", json=finished)
    thread.join(timeout=30)
    assert response.status_code == 422, response.text
    assert len(technical(db)) == 1
    assert sum(r.outcome == "completed" for r in rows(db)) == 1


# --- goal balls -----------------------------------------------------------------------------


def test_goal_balls_cannot_drop_below_recorded_goals(
    app: FastAPI, client: TestClient, db: Session, stations: Stations
) -> None:
    post(client, stations, football_body(SESSION_A, goal=3, snake=2))
    admin = admin_client(app, db)
    url = f"{API}/disciplines/football"
    refused = admin.patch(url, json={"rules": {"goal_balls": 2}})
    assert (refused.status_code, refused.json()["code"]) == (409, "goal_balls_in_use")
    assert "3" in refused.json()["detail"]
    assert settings(admin)["football"]["rules"]["goal_balls"] == 3
    assert admin.patch(url, json={"rules": {"goal_balls": 5}}).status_code == 200
    assert admin.patch(url, json={"rules": {"goal_balls": 3}}).status_code == 200
    rows(db)[0].voided_at = datetime(2027, 1, 1, tzinfo=UTC)
    db.commit()
    assert admin.patch(url, json={"rules": {"goal_balls": 1}}).status_code == 200


# --- conflicts ------------------------------------------------------------------------------


def volunteer(app: FastAPI, db: Session) -> TestClient:
    make_user(db, "vol", role="volunteer", discipline="pong")
    return login_as(app, "vol")


@pytest.mark.parametrize("protected", ["technical", "locked"])
def test_protected_conflicts_are_for_the_admin_only(
    app: FastAPI, client: TestClient, db: Session, stations: Stations, protected: str
) -> None:
    place_all(db)
    post(client, stations, forfeit(SESSION_B, "NT03", "NT04"))
    admin = admin_client(app, db)
    if protected == "technical":
        assert win(admin, "NT03").status_code == 201
    else:
        assert admin.post(f"{API}/results/lock").status_code == 200
    post(client, stations, pong_body(SESSION_C))
    vol = volunteer(app, db)
    listed = vol.get(f"{API}/conflicts").json()
    assert len(listed) == 2
    flags = {r["technical_win"] for item in listed for r in item["results"]}
    assert flags == ({True, False} if protected == "technical" else {False})
    for item in listed:  # also the opponent's conflict: it shares the protected match
        body = {"keep_result_id": item["results"][1]["id"], "reason": "x"}
        assert vol.post(f"{API}/conflicts/resolve", json=body).status_code == 403
    assert all(r.voided_at is None for r in rows(db))
    body = {"keep_result_id": listed[0]["results"][1]["id"], "reason": "x"}
    assert admin.post(f"{API}/conflicts/resolve", json=body).status_code == 200


def test_volunteer_still_resolves_an_ordinary_conflict(
    app: FastAPI, client: TestClient, db: Session, stations: Stations
) -> None:
    place_all(db)
    post(client, stations, pong_body(SESSION_B))
    post(client, stations, pong_body(SESSION_C))
    vol = volunteer(app, db)
    item = vol.get(f"{API}/conflicts").json()[0]
    body = {"keep_result_id": item["results"][0]["id"], "reason": "x"}
    assert vol.post(f"{API}/conflicts/resolve", json=body).status_code == 200


# --- the stored result says whether both finished -------------------------------------------


def test_stored_results_tell_a_finished_match(
    app: FastAPI, client: TestClient, db: Session, stations: Stations
) -> None:
    post(client, stations, pong_body(SESSION_B))
    post(client, stations, walkover_body(1, [[5, 2]]) | {"session_id": SESSION_C})
    items = admin_client(app, db).get(f"{API}/results").json()["items"]
    for item in items:
        validate("StoredResult", item)
        assert item["match_finished"] is (item["session_id"] == SESSION_B)


# --- who may call the new endpoints ----------------------------------------------------------

NEW = [
    ("POST", "/results/unlock"),
    ("POST", "/results/technical-win"),
    ("GET", "/results/standings"),
]


@pytest.mark.parametrize(("method", "url"), NEW)
def test_a_station_token_cannot_use_the_new_endpoints(
    client: TestClient, db: Session, method: str, url: str
) -> None:
    _, headers = make_station(db, "p1", "pong")
    response = client.request(method, f"{API}{url}", json={"reason": "x"}, headers=headers)
    assert response.status_code == 401


@pytest.mark.parametrize("url", ["/results/unlock", "/results/technical-win"])
@pytest.mark.parametrize("site", ["cross-site", "same-site"])
def test_the_new_endpoints_refuse_other_sites(
    app: FastAPI, db: Session, stations: Stations, url: str, site: str
) -> None:
    place_all(db)
    admin = admin_client(app, db)
    body = {"reason": "x"}
    if url.endswith("technical-win"):
        body |= {"participant_code": "NT03", "section": "bci"}
    response = admin.post(f"{API}{url}", json=body, headers={"Sec-Fetch-Site": site})
    assert response.status_code == 403
    assert rows(db) == []
