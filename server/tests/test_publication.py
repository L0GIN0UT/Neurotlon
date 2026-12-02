"""Owner's answers: discipline points only after the results are locked, manual technical
wins in pong, darts 2/1/0 in both parts."""

from io import BytesIO
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from neurotlon_server.models import AuditLog, SectionResult

from .conftest import login_as, make_user
from .station_helpers import API, SESSION_A, darts_body, pong_body
from .test_rules_api import (
    Stations,
    admin_client,
    place_all,
    post,
    rows,
    stations,
    validate,
    walkover_body,
)

__all__ = ["stations"]

TECH = f"{API}/results/technical-win"


def board(app: FastAPI, client: TestClient) -> dict[str, Any]:
    app.state.scoreboard.mark_dirty()
    body: dict[str, Any] = client.get(f"{API}/scoreboard").json()
    validate("Scoreboard", body)
    return body


def test_points_are_hidden_until_the_results_are_locked(
    app: FastAPI, client: TestClient, db: Session, stations: Stations
) -> None:
    place_all(db)
    assert post(client, stations, darts_body(code="NT02")).status_code == 201
    admin = admin_client(app, db)
    hidden = board(app, client)
    assert hidden["final"] is False
    assert [t["number"] for t in hidden["teams"]] == [1, 2]  # not in order of places
    for team in hidden["teams"]:
        assert (team["score"], team["rank"], team["discipline_points"]) == (None, None, None)
    assert hidden["teams"][1]["by_discipline"]["darts"] == 4  # values stay public

    preview = admin.get(f"{API}/results/standings").json()
    validate("Scoreboard", preview)
    assert preview["final"] is False
    assert [(t["number"], t["score"], t["rank"]) for t in preview["teams"]] == [
        (2, 1, 1),
        (1, 0, 2),
    ]

    assert admin.post(f"{API}/results/lock").status_code == 200
    final = board(app, client)
    assert final["final"] is True
    assert [(t["number"], t["score"]) for t in final["teams"]] == [(2, 1), (1, 0)]

    assert admin.post(f"{API}/results/unlock", json={"reason": " "}).status_code == 422
    undone = admin.post(f"{API}/results/unlock", json={"reason": "recount"})
    assert undone.json() == {"unlocked": 1}
    assert board(app, client)["final"] is False
    assert [r.status for r in rows(db)] == ["confirmed"]
    audit = db.scalars(select(AuditLog).where(AuditLog.action == "result.unlock")).one()
    assert (audit.reason, audit.after) == ("recount", {"unlocked": 1, "ids": [rows(db)[0].id]})


def test_a_late_result_hides_the_points_again(
    app: FastAPI, client: TestClient, db: Session, stations: Stations
) -> None:
    place_all(db)
    post(client, stations, darts_body())
    admin_client(app, db).post(f"{API}/results/lock")
    assert board(app, client)["final"] is True
    post(client, stations, darts_body("11111111-1111-4111-8111-111111111111", "NT02"))
    assert board(app, client)["final"] is False


def test_nothing_locked_is_not_final(app: FastAPI, client: TestClient, db: Session) -> None:
    from .station_helpers import seed_people

    seed_people(db)
    admin_client(app, db).post(f"{API}/results/lock")
    assert board(app, client)["final"] is False


@pytest.mark.parametrize("url", ["/results/unlock", "/results/technical-win"])
def test_new_actions_are_admin_only(
    app: FastAPI, client: TestClient, db: Session, url: str
) -> None:
    assert client.post(f"{API}{url}", json={}).status_code == 401
    make_user(db, "vol", role="volunteer", discipline="pong")
    volunteer = login_as(app, "vol")
    assert volunteer.post(f"{API}{url}", json={}).status_code == 403
    assert volunteer.get(f"{API}/results/standings").status_code == 403


def test_export_marks_preliminary_results(
    app: FastAPI, client: TestClient, db: Session, stations: Stations
) -> None:
    post(client, stations, darts_body())
    admin = admin_client(app, db)

    def status() -> object:
        sheet = load_workbook(BytesIO(admin.get(f"{API}/export.xlsx").content))["Итоги"]
        header, first, *_ = [list(r) for r in sheet.iter_rows(values_only=True)]
        return dict(zip(header, first, strict=True))["Статус итогов"]

    assert status() == "предварительно"
    admin.post(f"{API}/results/lock")
    assert status() == "зафиксированы"


# --- technical win --------------------------------------------------------------------------


def win(
    admin: TestClient, code: str = "NT03", section: str = "bci", reason: str = "no show"
) -> Any:
    body = {"participant_code": code, "section": section, "reason": reason}
    return admin.post(TECH, json=body)


def team(app: FastAPI, admin: TestClient, number: int = 1) -> dict[str, Any]:
    found = admin.get(f"{API}/results/standings").json()["teams"]
    return next(t for t in found if t["number"] == number)


def test_walkover_counts_only_after_a_technical_win(
    app: FastAPI, client: TestClient, db: Session, stations: Stations
) -> None:
    place_all(db)
    post(client, stations, walkover_body(1, [[2, 4]]))
    admin = admin_client(app, db)
    assert team(app, admin)["by_discipline"]["pong"] == 0  # automatic wins=1 is not a match
    assert team(app, admin)["top"]["pong"][0]["points"] == 0  # nor personal points
    (waiting,) = [r for r in admin.get(f"{API}/results").json()["items"] if r["wins"] == 1]
    assert (waiting["awaiting_technical_win"], waiting["wins"]) == (True, 1)  # kept as sent
    sheet = load_workbook(BytesIO(admin.get(f"{API}/export.xlsx").content))["Участники"]
    header, *lines = [list(r) for r in sheet.iter_rows(values_only=True)]
    marked = {
        line[1]: dict(zip(header, line, strict=True))["Понг: ждёт технической победы"]
        for line in lines
    }
    assert (marked["Name 3"], marked["Name 4"]) == ("да", None)
    response = win(admin)
    assert response.status_code == 201, response.text
    validate("StoredResult", response.json())
    assert (response.json()["technical_win"], response.json()["wins"]) == (True, 1)
    assert team(app, admin)["by_discipline"]["pong"] == 1
    assert team(app, admin)["top"]["pong"][0]["points"] == 10  # personal points
    assert response.json()["awaiting_technical_win"] is False
    audit = db.scalars(select(AuditLog).where(AuditLog.action == "result.technical_win")).one()
    assert audit.reason == "no show"
    assert win(admin).status_code == 409


def test_technical_win_over_a_player_who_never_played(
    app: FastAPI, client: TestClient, db: Session, stations: Stations
) -> None:
    place_all(db)
    admin = admin_client(app, db)
    response = win(admin, "NT04", "physical", "opponent withdrawn")
    assert response.status_code == 201, response.text
    mine, theirs = sorted(rows(db), key=lambda r: r.outcome)
    assert (mine.outcome, mine.points, mine.wins, mine.source) == ("completed", 0, 1, "admin")
    assert (theirs.outcome, theirs.reason, theirs.wins) == ("not_completed", "no_show", None)
    assert team(app, admin, 2)["by_discipline"]["pong"] == 1
    url = f"{API}/results/{mine.id}"
    cancelled = admin.patch(url, json={"technical_win": False, "change_reason": "mistake"})
    assert cancelled.status_code == 200, cancelled.text
    assert all(r.voided_at is not None for r in rows(db))
    assert team(app, admin, 2)["by_discipline"]["pong"] == 0


def test_cancelling_restores_the_recorded_walkover(
    app: FastAPI, client: TestClient, db: Session, stations: Stations
) -> None:
    place_all(db)
    post(client, stations, walkover_body(0, [[2, 4]]))
    admin = admin_client(app, db)
    done = win(admin).json()
    url = f"{API}/results/{done['id']}"
    for blocked in ({"wins": 0}, {"points": 1}, {"outcome": "not_completed", "reason": "health"}):
        assert admin.patch(url, json={**blocked, "change_reason": "r"}).status_code == 422
    assert admin.patch(url, json={"comment": "ok", "change_reason": "r"}).status_code == 200
    assert admin.patch(url, json={"technical_win": True, "change_reason": "r"}).status_code == 422
    other = next(r for r in rows(db) if r.outcome == "not_completed")
    finished = {"outcome": "completed", "points": 5, "wins": 0, "change_reason": "r"}
    assert admin.patch(f"{API}/results/{other.id}", json=finished).status_code == 422
    back = admin.patch(url, json={"technical_win": False, "change_reason": "mistake"})
    assert (back.json()["wins"], back.json()["technical_win"]) == (0, False)
    assert admin.patch(url, json={"technical_win": False, "change_reason": "r"}).status_code == 409


def test_technical_win_for_a_player_who_did_not_complete(
    app: FastAPI, client: TestClient, db: Session, stations: Stations
) -> None:
    place_all(db)
    body = pong_body()
    body["entries"] = [
        {"participant_code": c, "outcome": "not_completed", "reason": "equipment"}
        for c in ("NT03", "NT04")
    ]
    post(client, stations, body)
    admin = admin_client(app, db)
    done = win(admin)
    assert (done.json()["outcome"], done.json()["points"]) == ("completed", 0)
    url = f"{API}/results/{done.json()['id']}"
    back = admin.patch(url, json={"technical_win": False, "change_reason": "r"}).json()
    assert (back["outcome"], back["reason"], back["points"]) == ("not_completed", "equipment", None)


def test_no_technical_win_over_a_finished_opponent(
    app: FastAPI, client: TestClient, db: Session, stations: Stations
) -> None:
    place_all(db)
    post(client, stations, pong_body())
    response = win(admin_client(app, db))
    assert (response.status_code, response.json()["code"]) == (409, "technical_win_refused")


@pytest.mark.parametrize(("code", "status"), [("NT05", 409), ("NT77", 422)])  # no pair; unknown
def test_technical_win_needs_a_pair(
    app: FastAPI, db: Session, stations: Stations, code: str, status: int
) -> None:
    place_all(db)
    assert win(admin_client(app, db), code).status_code == status
    assert db.scalars(select(SectionResult)).all() == []


def test_technical_win_after_the_lock_stays_published(
    app: FastAPI, client: TestClient, db: Session, stations: Stations
) -> None:
    place_all(db)
    post(client, stations, darts_body(SESSION_A))
    admin = admin_client(app, db)
    admin.post(f"{API}/results/lock")
    assert win(admin).status_code == 201
    assert board(app, client)["final"] is True


# --- darts 2/1/0 ----------------------------------------------------------------------------


def test_darts_limit_is_two_points_a_throw_in_both_parts(
    app: FastAPI, client: TestClient, db: Session, stations: Stations
) -> None:
    assert post(client, stations, darts_body(points=7)).status_code == 422
    make_user(db, "vol", role="volunteer", discipline="darts")
    volunteer = login_as(app, "vol")
    assert volunteer.get(f"{API}/me/config").json()["max_points"] == 6
    body = darts_body(points=6)
    body["section"] = "physical"
    assert volunteer.post(f"{API}/results", json=body).status_code == 201


def test_a_stored_result_above_the_new_limit_can_be_commented(
    app: FastAPI, client: TestClient, db: Session, stations: Stations
) -> None:
    post(client, stations, darts_body(points=5))
    rows(db)[0].points = 96
    db.commit()
    admin = admin_client(app, db)
    url = f"{API}/results/{rows(db)[0].id}"
    assert admin.patch(url, json={"comment": "ok", "change_reason": "r"}).status_code == 200
    assert rows(db)[0].points == 96
