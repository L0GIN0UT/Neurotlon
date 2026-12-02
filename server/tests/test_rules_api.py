"""Rule settings, result details (components, sets) and the team score over the API."""

from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator
from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from neurotlon_server.models import AuditLog, Discipline, Participant, SectionResult, Team
from neurotlon_server.results import ResultSubmission, payload_hash
from neurotlon_server.rules import RULE_MODELS

from .conftest import login_as, make_user
from .station_helpers import (
    API,
    SESSION_A,
    SESSION_B,
    darts_body,
    make_station,
    pong_body,
    seed_people,
)

SPEC = yaml.safe_load(
    (Path(__file__).resolve().parents[2] / "shared" / "openapi.yaml").read_text(encoding="utf-8")
)
SESSION_C = "5d2f6a10-9b3c-4e1d-a7c8-0e4b1f2a3c6d"
SETS_A = [[5, 3], [3, 5], [5, 2]]
SETS_B = [[3, 5], [5, 3], [2, 5]]

Stations = dict[str, dict[str, str]]


def validate(name: str, instance: object) -> None:
    schema = {"$ref": f"#/components/schemas/{name}", "components": SPEC["components"]}
    Draft202012Validator(schema).validate(instance)


def football_body(
    session_id: str = SESSION_A, code: str = "NT01", snake: int = 4, goal: int = 2, **entry: Any
) -> dict[str, Any]:
    body = darts_body(session_id, code, points=snake + goal)
    body["discipline"] = "football"
    body["entries"][0]["components"] = {"snake": snake, "goal": goal}
    body["entries"][0].update(entry)
    return body


def sets_body(session_id: str = SESSION_B) -> dict[str, Any]:
    body = pong_body(session_id)
    first, second = body["entries"]
    first.update(points=13, sets=[list(s) for s in SETS_A])
    second.update(points=10, sets=[list(s) for s in SETS_B])
    return body


def rows(db: Session) -> list[SectionResult]:
    db.expire_all()
    return list(db.scalars(select(SectionResult).order_by(SectionResult.id)))


def admin_client(app: FastAPI, db: Session) -> TestClient:
    make_user(db, "adm", role="admin")
    return login_as(app, "adm")


def place_all(db: Session) -> None:
    teams = {t.number: t.id for t in db.scalars(select(Team))}
    for code, number, slot in (("NT02", 2, 1), ("NT03", 1, 2), ("NT04", 2, 2)):
        person = db.scalars(select(Participant).where(Participant.code == code)).one()
        person.team_id, person.number_in_team = teams[number], slot
    db.commit()


@pytest.fixture
def stations(db: Session) -> Stations:
    seed_people(db)
    return {d: make_station(db, f"s-{d}", d)[1] for d in ("darts", "football", "pong")}


def post(client: TestClient, stations: Stations, body: dict[str, Any]) -> Any:
    return client.post(f"{API}/results", json=body, headers=stations[body["discipline"]])


# --- intake ---------------------------------------------------------------------------------


def test_components_are_stored(client: TestClient, db: Session, stations: Stations) -> None:
    assert post(client, stations, football_body()).status_code == 201
    (row,) = rows(db)
    assert (row.points, row.components, row.sets) == (6, {"snake": 4, "goal": 2}, None)
    audit = db.scalars(select(AuditLog).where(AuditLog.action == "result.submit")).one()
    assert audit.after is not None
    assert audit.after["entries"][0]["components"] == {"snake": 4, "goal": 2}


def test_sets_are_stored(client: TestClient, db: Session, stations: Stations) -> None:
    assert post(client, stations, sets_body()).status_code == 201
    assert [r.sets for r in rows(db)] == [SETS_A, SETS_B]


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"points": 7}, "invalid_entries"),  # sum differs
        ({"components": {"snake": 6, "goal": 0}}, "invalid_request"),
        ({"components": {"snake": 4}}, "invalid_request"),
        ({"components": {"snake": 4, "goal": 2, "x": 1}}, "invalid_request"),
        ({"points": 5, "components": {"snake": 1, "goal": 4}}, "invalid_entries"),  # 3 balls
        ({"sets": [[6, 0]]}, "invalid_entries"),  # sets belong to pong
    ],
)
def test_bad_football_details(
    client: TestClient, db: Session, stations: Stations, change: dict[str, Any], code: str
) -> None:
    response = post(client, stations, football_body(**change))
    assert (response.status_code, response.json()["code"]) == (422, code)
    assert rows(db) == []


def test_components_are_rejected_for_darts(client: TestClient, stations: Stations) -> None:
    body = darts_body(components={"snake": 2, "goal": 2})
    assert post(client, stations, body).json()["code"] == "invalid_entries"


def test_not_completed_cannot_carry_details(client: TestClient, stations: Stations) -> None:
    body = football_body()
    body["entries"] = [
        {
            "participant_code": "NT01",
            "outcome": "not_completed",
            "reason": "health",
            "components": {"snake": 0, "goal": 0},
        }
    ]
    assert post(client, stations, body).status_code == 422


@pytest.mark.parametrize(
    ("index", "change"),
    [
        (1, {"sets": SETS_A}),  # not mirrored
        (1, {"sets": None}),  # only one player has sets
        (0, {"points": 12}),  # points differ from own sum
        (0, {"wins": 0}),
    ],
)
def test_bad_pong_sets(
    client: TestClient, db: Session, stations: Stations, index: int, change: dict[str, Any]
) -> None:
    body = sets_body()
    body["entries"][index].update(change)
    assert post(client, stations, body).status_code == 422
    assert rows(db) == []


@pytest.mark.parametrize("sets", [[], [[1, 2, 3]], [[100, 0]], [[-1, 0]], [[5, 0]] * 10])
def test_sets_bounds(client: TestClient, stations: Stations, sets: list[list[int]]) -> None:
    body = sets_body()
    body["entries"][0]["sets"] = sets
    assert post(client, stations, body).json()["code"] == "invalid_request"


def test_goal_balls_setting_widens_components(
    app: FastAPI, client: TestClient, db: Session, stations: Stations
) -> None:
    admin = admin_client(app, db)
    admin.patch(f"{API}/disciplines/football", json={"rules": {"goal_balls": 5}})
    assert post(client, stations, football_body(snake=5, goal=5)).status_code == 201


# --- idempotency ----------------------------------------------------------------------------


def test_hash_of_a_body_without_details_is_unchanged() -> None:
    """Sessions stored before the new fields must still replay as the same data."""
    assert payload_hash(ResultSubmission.model_validate(darts_body())) == (
        "a3232637a6ae1c1bcc129a6cfd81723250e3fa64a64cf3fd06af1b70f31b95b0"
    )
    assert payload_hash(ResultSubmission.model_validate(pong_body())) == (
        "b1d40b0b1548dd76ed50cde7fb40fd4c0758a372a696e762d10da9d0f504078b"
    )


def test_replay_with_details(client: TestClient, db: Session, stations: Stations) -> None:
    assert post(client, stations, football_body()).status_code == 201
    assert post(client, stations, football_body()).status_code == 200
    other = football_body(snake=3, goal=3)  # same points, other split
    assert post(client, stations, other).json()["code"] == "session_conflict"
    dropped = football_body()
    del dropped["entries"][0]["components"]
    assert post(client, stations, dropped).status_code == 409
    assert len(rows(db)) == 1


def test_replay_with_other_sets_conflicts(client: TestClient, stations: Stations) -> None:
    assert post(client, stations, sets_body()).status_code == 201
    body = sets_body()
    body["entries"][0].update(points=13, sets=[[5, 3], [5, 3], [3, 5]])
    body["entries"][1].update(points=11, sets=[[3, 5], [3, 5], [5, 3]])
    assert post(client, stations, body).status_code == 409


def test_replay_ignores_fewer_goal_balls(
    app: FastAPI, client: TestClient, db: Session, stations: Stations
) -> None:
    body = football_body(snake=5, goal=3)
    assert post(client, stations, body).status_code == 201
    row = db.get(Discipline, "football")  # the admin cannot go below recorded goals
    assert row is not None
    row.rules = {"goal_balls": 1}
    db.commit()
    assert post(client, stations, body).status_code == 200


# --- admin correction -----------------------------------------------------------------------


def test_patch_components_recomputes_points(
    app: FastAPI, client: TestClient, db: Session, stations: Stations
) -> None:
    post(client, stations, football_body())
    admin = admin_client(app, db)
    url = f"{API}/results/{rows(db)[0].id}"
    patch = {"components": {"snake": 5, "goal": 3}, "change_reason": "recount"}
    validate("ResultPatch", patch)
    response = admin.patch(url, json=patch)
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["points"], body["components"]) == (8, {"snake": 5, "goal": 3})
    validate("StoredResult", body)
    audit = db.scalars(select(AuditLog).where(AuditLog.action == "result.correct")).one()
    assert audit.before is not None and audit.after is not None
    assert audit.before["components"] == {"snake": 4, "goal": 2}
    assert audit.after["components"] == {"snake": 5, "goal": 3}


@pytest.mark.parametrize(
    "fields",
    [
        {"points": 3},  # components would disagree
        {"points": 3, "components": {"snake": 5, "goal": 3}},
        {"components": {"snake": 4, "goal": 4}},  # more than the balls given
        {"components": None},
        {"sets": [[5, 3]]},
    ],
)
def test_patch_football_rejected(
    app: FastAPI, client: TestClient, db: Session, stations: Stations, fields: dict[str, Any]
) -> None:
    post(client, stations, football_body())
    admin = admin_client(app, db)
    url = f"{API}/results/{rows(db)[0].id}"
    assert admin.patch(url, json={**fields, "change_reason": "r"}).status_code == 422
    assert (rows(db)[0].points, rows(db)[0].version) == (6, 1)


def test_patch_adds_components_to_an_old_result(
    app: FastAPI, client: TestClient, db: Session, stations: Stations
) -> None:
    body = football_body()
    del body["entries"][0]["components"]
    post(client, stations, body)
    admin = admin_client(app, db)
    url = f"{API}/results/{rows(db)[0].id}"
    assert admin.patch(url, json={"points": 5, "change_reason": "r"}).status_code == 200
    added = admin.patch(url, json={"components": {"snake": 3, "goal": 1}, "change_reason": "r"})
    assert (added.status_code, added.json()["points"]) == (200, 4)


def test_patch_to_not_completed_drops_details_and_back(
    app: FastAPI, client: TestClient, db: Session, stations: Stations
) -> None:
    post(client, stations, football_body())
    admin = admin_client(app, db)
    url = f"{API}/results/{rows(db)[0].id}"
    gone = {"outcome": "not_completed", "reason": "health", "change_reason": "r"}
    assert admin.patch(url, json=gone).status_code == 200
    assert (rows(db)[0].points, rows(db)[0].components) == (None, None)
    back = {"outcome": "completed", "components": {"snake": 2, "goal": 1}, "change_reason": "r"}
    assert admin.patch(url, json=back).json()["points"] == 3


def test_patch_sets_mirrors_the_opponent(
    app: FastAPI, client: TestClient, db: Session, stations: Stations
) -> None:
    post(client, stations, sets_body())
    admin = admin_client(app, db)
    first, _ = rows(db)
    response = admin.patch(
        f"{API}/results/{first.id}", json={"sets": [[2, 5], [4, 5]], "change_reason": "swap"}
    )
    assert response.status_code == 200, response.text
    a, b = rows(db)
    assert (a.sets, a.points, a.wins, a.version) == ([[2, 5], [4, 5]], 6, 0, 2)
    assert (b.sets, b.points, b.wins, b.version) == ([[5, 2], [5, 4]], 10, 1, 2)
    assert len(db.scalars(select(AuditLog).where(AuditLog.action == "result.correct")).all()) == 2


@pytest.mark.parametrize(
    "fields",
    [
        {"sets": [[5, 3], [3, 5]]},  # a drawn match has no winner
        {"sets": [[2, 5]], "wins": 1},
        {"sets": [[2, 5]], "points": 5},
        {"points": 11},  # sets would disagree
        {"components": {"snake": 1, "goal": 1}},
    ],
)
def test_patch_pong_rejected(
    app: FastAPI, client: TestClient, db: Session, stations: Stations, fields: dict[str, Any]
) -> None:
    post(client, stations, sets_body())
    admin = admin_client(app, db)
    url = f"{API}/results/{rows(db)[0].id}"
    assert admin.patch(url, json={**fields, "change_reason": "r"}).status_code == 422
    assert [r.version for r in rows(db)] == [1, 1]


def test_winner_of_a_match_with_sets_changes_only_through_sets(
    app: FastAPI, client: TestClient, db: Session, stations: Stations
) -> None:
    post(client, stations, sets_body())
    admin = admin_client(app, db)
    url = f"{API}/results/{rows(db)[1].id}"
    assert admin.patch(url, json={"wins": 1, "change_reason": "r"}).status_code == 422


@pytest.mark.parametrize(
    ("fields", "wins"),
    [
        ({"sets": [[2, 5]]}, 1),  # the technical winner may be behind in the sets
        ({"sets": [[2, 5]], "wins": 0}, 0),
        ({"sets": [[5, 1]], "wins": 1}, 1),
        ({"sets": [[5, 2], [2, 5]]}, 1),
    ],
)
def test_patch_sets_when_the_opponent_did_not_finish(
    app: FastAPI,
    client: TestClient,
    db: Session,
    stations: Stations,
    fields: dict[str, Any],
    wins: int,
) -> None:
    assert post(client, stations, walkover_body(1, [[5, 2]])).status_code == 201
    admin = admin_client(app, db)
    url = f"{API}/results/{rows(db)[0].id}"
    response = admin.patch(url, json={**fields, "change_reason": "r"})
    assert response.status_code == 200, response.text
    first, second = rows(db)
    assert (first.wins, second.version) == (wins, 1)


def test_comment_edit_keeps_sets(
    app: FastAPI, client: TestClient, db: Session, stations: Stations
) -> None:
    post(client, stations, sets_body())
    admin = admin_client(app, db)
    url = f"{API}/results/{rows(db)[0].id}"
    assert admin.patch(url, json={"comment": "ok", "change_reason": "r"}).status_code == 200
    assert [r.sets for r in rows(db)] == [SETS_A, SETS_B]


def test_conflicts_show_details(
    app: FastAPI, client: TestClient, db: Session, stations: Stations
) -> None:
    post(client, stations, football_body())
    post(client, stations, football_body(SESSION_C, snake=1, goal=1))
    admin = admin_client(app, db)
    (item,) = admin.get(f"{API}/conflicts").json()
    assert [r["components"] for r in item["results"]] == [
        {"snake": 4, "goal": 2},
        {"snake": 1, "goal": 1},
    ]
    keep = item["results"][1]["id"]
    resolved = admin.post(f"{API}/conflicts/resolve", json={"keep_result_id": keep, "reason": "x"})
    assert resolved.status_code == 200
    board = client.get(f"{API}/scoreboard").json()["teams"][0]
    assert board["football"] == {"snake": 1, "goal": 1}


# --- settings -------------------------------------------------------------------------------

DEFAULT_RULES: dict[str, dict[str, Any]] = {
    "darts": {"throws": 3},
    "football": {"goal_balls": 3, "element_limit_s": 90},
    "pong": {"points_to_win": 5, "sets": 1},
}


def settings(admin: TestClient) -> dict[str, dict[str, Any]]:
    return {d["code"]: d for d in admin.get(f"{API}/disciplines").json()}


def test_default_settings(app: FastAPI, db: Session) -> None:
    found = settings(admin_client(app, db))
    assert {c: d["rules"] for c, d in found.items()} == DEFAULT_RULES
    assert {c: d["max_section_points"] for c, d in found.items()} == {
        "darts": 6,
        "football": 8,
        "pong": 10,
    }
    assert (found["darts"]["game_duration_s"], found["darts"]["physical_duration_s"]) == (120, 120)
    football = found["football"]
    assert (football["game_duration_s"], football["physical_duration_s"]) == (180, 180)
    for item in found.values():
        validate("DisciplineSettings", item)


def test_rule_defaults_and_bounds_match_openapi() -> None:
    names = {"pong": "PongRules", "darts": "DartsRules", "football": "FootballRules"}
    for code, name in names.items():
        documented = SPEC["components"]["schemas"][name]["properties"]
        model = RULE_MODELS[code].model_json_schema()["properties"]
        assert set(model) == set(documented)
        for field, spec in documented.items():
            for key in ("default", "minimum", "maximum"):
                assert model[field].get(key) == spec.get(key), (code, field, key)


@pytest.mark.parametrize(
    ("code", "rules"),
    [
        ("pong", {"points_to_win": 7, "sets": 3}),
        ("darts", {"throws": 5}),
        ("football", {"goal_balls": 4, "element_limit_s": 60}),
    ],
)
def test_rules_are_saved_audited_and_served(
    app: FastAPI, client: TestClient, db: Session, code: str, rules: dict[str, Any]
) -> None:
    admin = admin_client(app, db)
    response = admin.patch(f"{API}/disciplines/{code}", json={"rules": rules})
    assert response.status_code == 200, response.text
    assert response.json()["rules"] == rules
    assert settings(admin)[code]["rules"] == rules
    _, headers = make_station(db, "s", code)
    config = client.get(f"{API}/me/config", headers=headers).json()
    validate("DisciplineConfig", config)
    assert config["rules"] == rules
    make_user(db, "vol", role="volunteer", discipline=code)
    assert login_as(app, "vol").get(f"{API}/me/config").json()["rules"] == rules
    audit = db.scalars(select(AuditLog).where(AuditLog.action == "discipline.update")).one()
    assert audit.before is not None and audit.after is not None
    assert audit.before["rules"] == DEFAULT_RULES[code]
    assert audit.after["rules"] == rules


def test_partial_rules_keep_the_other_fields(app: FastAPI, db: Session) -> None:
    admin = admin_client(app, db)
    admin.patch(f"{API}/disciplines/pong", json={"rules": {"points_to_win": 7}})
    saved = admin.patch(f"{API}/disciplines/pong", json={"rules": {"sets": 5}})
    assert saved.json()["rules"] == {"points_to_win": 7, "sets": 5}


@pytest.mark.parametrize(
    ("code", "rules"),
    [
        ("pong", {"points_to_win": 6}),
        ("pong", {"points_to_win": 1}),
        ("pong", {"points_to_win": 23}),
        ("pong", {"sets": 2}),
        ("pong", {"sets": 11}),
        ("pong", {"throws": 3}),
        ("darts", {"throws": 0}),
        ("darts", {"throws": "3"}),
        ("darts", {"throws": True}),
        ("darts", {"throws": None}),
        ("football", {"element_limit_s": 29}),
        ("football", {"single_sensor": True}),  # set on the stand only
        ("football", {"goal_balls": 11}),
        ("football", {}),
    ],
)
def test_bad_rules(app: FastAPI, db: Session, code: str, rules: dict[str, Any]) -> None:
    admin = admin_client(app, db)
    response = admin.patch(f"{API}/disciplines/{code}", json={"rules": rules})
    assert (response.status_code, response.json()["code"]) == (422, "invalid_request")
    assert settings(admin)[code]["rules"] == DEFAULT_RULES[code]


@pytest.mark.parametrize(
    ("code", "rules", "limit"),
    [("darts", {"throws": 5}, 10), ("football", {"goal_balls": 5}, 10)],
)
def test_default_limit_follows_the_rules(
    app: FastAPI, db: Session, code: str, rules: dict[str, Any], limit: int
) -> None:
    admin = admin_client(app, db)
    response = admin.patch(f"{API}/disciplines/{code}", json={"rules": rules})
    assert response.json()["max_section_points"] == limit
    audit = db.scalars(select(AuditLog).where(AuditLog.action == "discipline.update")).one()
    assert audit.after is not None and audit.after["max_section_points"] == limit


def test_a_limit_set_by_hand_is_not_moved(app: FastAPI, db: Session) -> None:
    admin = admin_client(app, db)
    admin.patch(f"{API}/disciplines/darts", json={"max_section_points": 50})
    moved = admin.patch(f"{API}/disciplines/darts", json={"rules": {"throws": 5}})
    assert moved.json()["max_section_points"] == 50
    both = admin.patch(
        f"{API}/disciplines/football",
        json={"rules": {"goal_balls": 5}, "max_section_points": 12},
    )
    assert both.json()["max_section_points"] == 12


# --- scoreboard and export ------------------------------------------------------------------


def play_all(client: TestClient, db: Session, stations: Stations) -> None:
    place_all(db)
    for body in (
        darts_body(code="NT01", points=6),
        darts_body(SESSION_C, "NT02", points=2),
        football_body("11111111-1111-4111-8111-111111111111", "NT01", 4, 2),
        football_body("22222222-2222-4222-8222-222222222222", "NT02", 5, 3),
        sets_body(),
    ):
        assert post(client, stations, body).status_code == 201


def test_scoreboard_shows_discipline_points_and_values(
    app: FastAPI, client: TestClient, db: Session, stations: Stations
) -> None:
    play_all(client, db, stations)
    body = admin_client(app, db).get(f"{API}/results/standings").json()
    validate("Scoreboard", body)
    teams = {t["name"]: t for t in body["teams"]}
    alpha, beta = teams["Alpha"], teams["Beta"]
    assert alpha["by_discipline"] == {"darts": 6, "football": 1, "pong": 1}
    assert beta["by_discipline"] == {"darts": 2, "football": 2, "pong": 0}
    assert alpha["discipline_points"] == {"darts": 1, "football": 0, "pong": 1}
    assert beta["discipline_points"] == {"darts": 0, "football": 1, "pong": 0}
    assert (alpha["score"], alpha["rank"], beta["score"], beta["rank"]) == (2, 1, 1, 2)
    assert alpha["football"] == {"snake": 4, "goal": 2}
    assert beta["football"] == {"snake": 5, "goal": 3}
    assert not {"duel_score", "total", "category"} & set(alpha)


def test_empty_scoreboard_scores_nothing(app: FastAPI, client: TestClient, db: Session) -> None:
    seed_people(db)
    app.state.scoreboard.mark_dirty()  # written past the API
    body = client.get(f"{API}/scoreboard").json()
    validate("Scoreboard", body)
    assert body["final"] is False
    assert [(t["score"], t["rank"]) for t in body["teams"]] == [(None, None), (None, None)]


def test_export_matches_the_team_score(
    app: FastAPI, client: TestClient, db: Session, stations: Stations
) -> None:
    play_all(client, db, stations)
    old = football_body("33333333-3333-4333-8333-333333333333", "NT03")
    del old["entries"][0]["components"]
    assert post(client, stations, old).status_code == 201
    response = admin_client(app, db).get(f"{API}/export.xlsx")
    sheet = load_workbook(BytesIO(response.content))["Итоги"]
    header, *lines = [list(row) for row in sheet.iter_rows(values_only=True)]
    table = {line[1]: dict(zip(header, line, strict=True)) for line in lines}
    alpha = table["Alpha"]
    assert alpha["Очки за дисциплины"] == 2
    assert alpha["Дартс: сумма очков"] == 6
    assert (alpha["Футбол: K"], alpha["Футбол: змейка S"], alpha["Футбол: ворота G"]) == (1, 4, 2)
    assert alpha["Понг: матчи"] == 1
    assert (alpha["Очко: дартс"], alpha["Очко: футбол"], alpha["Очко: понг"]) == (1, 0, 1)
    assert alpha["Футбол без разбивки"] == 1
    assert table["Beta"]["Футбол без разбивки"] == 0


def test_stored_results_match_openapi(
    app: FastAPI, client: TestClient, db: Session, stations: Stations
) -> None:
    play_all(client, db, stations)
    for item in admin_client(app, db).get(f"{API}/results").json()["items"]:
        validate("StoredResult", item)
    for body in (football_body(), sets_body()):
        validate("ResultSubmission", body)


# --- review follow-ups ----------------------------------------------------------------------


def walkover_body(wins: int | None, sets: list[list[int]]) -> dict[str, Any]:
    body = pong_body()
    first: dict[str, Any] = {"participant_code": "NT03", "outcome": "completed", "sets": sets}
    first["points"] = sum(own for own, _ in sets)
    if wins is not None:
        first["wins"] = wins
    body["entries"] = [
        first,
        {"participant_code": "NT04", "outcome": "not_completed", "reason": "health"},
    ]
    return body


@pytest.mark.parametrize(
    ("wins", "sets"),
    [(1, [[5, 2]]), (1, [[2, 4]]), (0, [[5, 2]]), (None, [[5, 2]]), (1, [[5, 2], [2, 5]])],
)
def test_an_unfinished_match_keeps_wins_whatever_the_sets(
    client: TestClient, stations: Stations, wins: int | None, sets: list[list[int]]
) -> None:
    assert post(client, stations, walkover_body(wins, sets)).status_code == 201


@pytest.mark.parametrize(
    "change",
    [
        {"components": {"snake": True, "goal": 2}, "points": 3},
        {"components": {"snake": 4, "goal": "2"}},
        {"components": {"snake": 4.0, "goal": 2}},
    ],
)
def test_components_are_strict_integers(
    app: FastAPI, client: TestClient, db: Session, stations: Stations, change: dict[str, Any]
) -> None:
    assert post(client, stations, football_body(**change)).json()["code"] == "invalid_request"
    post(client, stations, football_body())
    url = f"{API}/results/{rows(db)[0].id}"
    patch = {"components": change["components"], "change_reason": "r"}
    assert admin_client(app, db).patch(url, json=patch).json()["code"] == "invalid_request"


@pytest.mark.parametrize("bad", [True, "5", 5.0])
def test_set_points_are_strict_integers(
    app: FastAPI, client: TestClient, db: Session, stations: Stations, bad: object
) -> None:
    body = sets_body()
    body["entries"][0]["sets"][0][0] = bad
    assert post(client, stations, body).json()["code"] == "invalid_request"
    post(client, stations, sets_body())
    url = f"{API}/results/{rows(db)[0].id}"
    patch = {"sets": [[bad, 3]], "change_reason": "r"}
    assert admin_client(app, db).patch(url, json=patch).json()["code"] == "invalid_request"


def match_body(sets: list[list[int]]) -> dict[str, Any]:
    body = pong_body()
    mirrored = [[b, a] for a, b in sets]
    won = sum(a > b for a, b in sets) > sum(b > a for a, b in sets)
    for entry, own, wins in zip(body["entries"], (sets, mirrored), (won, not won), strict=True):
        entry.update(points=sum(a for a, _ in own), wins=int(wins), sets=own)
    return body


@pytest.mark.parametrize(
    ("rules", "sets", "off"),
    [
        ({}, [[5, 3]], False),
        ({"points_to_win": 7, "sets": 3}, [[7, 3], [7, 6]], False),
        ({}, [[5, 3], [5, 1], [5, 0]], True),  # more sets than configured
        ({}, [[4, 3]], True),  # the winner of the set is short of the points
        ({}, [[11, 7]], True),
        ({}, [[5, 5], [5, 1], [5, 0]], True),
        ({"sets": 3}, [[5, 3]], True),  # the match stopped before the majority
    ],
)
def test_sets_off_the_settings_are_kept_with_a_warning(
    app: FastAPI,
    client: TestClient,
    db: Session,
    stations: Stations,
    rules: dict[str, int],
    sets: list[list[int]],
    off: bool,
) -> None:
    admin = admin_client(app, db)
    if rules:
        assert admin.patch(f"{API}/disciplines/pong", json={"rules": rules}).status_code == 200
    response = post(client, stations, match_body(sets))
    assert response.status_code == 201, response.text
    validate("ResultReceipt", response.json())
    flagged = {w["participant_code"] for w in response.json()["warnings"]}
    assert flagged == ({"NT03", "NT04"} if off else set())
    assert post(client, stations, match_body(sets)).json() == response.json()
    for item in admin.get(f"{API}/results").json()["items"]:
        validate("StoredResult", item)
        assert item["warnings"] == (["sets_off_rules"] if off else [])


@pytest.mark.parametrize(
    "body",
    [{"secret_key": 1}, {"rules": {"secret_key": 1}}, {"win_points": 1, "secret_key": 1}],
)
def test_unknown_setting_is_not_echoed(app: FastAPI, db: Session, body: dict[str, Any]) -> None:
    response = admin_client(app, db).patch(f"{API}/disciplines/pong", json=body)
    assert (response.status_code, response.json()["code"]) == (422, "invalid_request")
    assert "unknown field" in response.text
    assert "secret_key" not in response.text


def test_a_stored_single_sensor_is_ignored(app: FastAPI, client: TestClient, db: Session) -> None:
    """The mode moved to the stand settings; a value saved before must not break anything."""
    row = db.get(Discipline, "football")
    assert row is not None
    row.rules = {"goal_balls": 4, "element_limit_s": 60, "single_sensor": True}
    db.commit()
    expected = {"goal_balls": 4, "element_limit_s": 60}
    admin = admin_client(app, db)
    assert settings(admin)["football"]["rules"] == expected
    _, headers = make_station(db, "s", "football")
    config = client.get(f"{API}/me/config", headers=headers).json()
    validate("DisciplineConfig", config)
    assert config["rules"] == expected
    saved = admin.patch(f"{API}/disciplines/football", json={"rules": {"goal_balls": 5}})
    assert saved.status_code == 200, saved.text
    db.expire_all()
    stored = db.get(Discipline, "football")
    assert stored is not None
    assert stored.rules == {"goal_balls": 5, "element_limit_s": 60}
