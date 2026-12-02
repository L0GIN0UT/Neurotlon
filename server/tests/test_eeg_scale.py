"""Пометка «упрощённая шкала ЭЭГ»: приём, хранение и видимость только админам."""

from io import BytesIO
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from neurotlon_server.models import AuditLog, SectionResult
from neurotlon_server.results import ResultSubmission, payload_hash

from .conftest import login_as, make_user
from .station_helpers import (
    API,
    SESSION_B,
    darts_body,
    make_station,
    pong_body,
    seed_people,
)

# `payload_hash(darts_body())` до появления поля: сохранённые сессии должны повторяться
LEGACY_HASH = "a3232637a6ae1c1bcc129a6cfd81723250e3fa64a64cf3fd06af1b70f31b95b0"


@pytest.fixture
def station(db: Session) -> dict[str, str]:
    seed_people(db)
    return make_station(db, "d1", "darts")[1]


def submit(client: TestClient, headers: dict[str, str], body: dict[str, Any]) -> Any:
    return client.post(f"{API}/results", json=body, headers=headers)


@pytest.mark.parametrize(
    "body",
    [
        darts_body(eeg_scale="alpha"),
        {
            **darts_body(),
            "entries": [
                {
                    "participant_code": "NT01",
                    "outcome": "not_completed",
                    "reason": "equipment",
                    "eeg_scale": "alpha",
                }
            ],
        },
    ],
)
def test_flag_is_stored_and_audited(
    client: TestClient, db: Session, station: dict[str, str], body: dict[str, Any]
) -> None:
    assert submit(client, station, body).status_code == 201
    assert db.scalars(select(SectionResult.eeg_scale)).one() == "alpha"
    audit = db.scalars(select(AuditLog).where(AuditLog.action == "result.submit")).one()
    assert audit.after is not None
    assert audit.after["entries"][0]["eeg_scale"] == "alpha"


def test_absent_flag_is_null_and_not_audited(
    client: TestClient, db: Session, station: dict[str, str]
) -> None:
    assert submit(client, station, darts_body()).status_code == 201
    assert db.scalars(select(SectionResult.eeg_scale)).one() is None
    audit = db.scalars(select(AuditLog).where(AuditLog.action == "result.submit")).one()
    assert audit.after is not None
    assert "eeg_scale" not in audit.after["entries"][0]


def test_hash_of_a_body_without_the_flag_does_not_change() -> None:
    plain = ResultSubmission.model_validate(darts_body())
    explicit = ResultSubmission.model_validate(darts_body(eeg_scale=None))
    assert payload_hash(plain) == payload_hash(explicit) == LEGACY_HASH


def test_replay_is_idempotent_and_the_flag_is_part_of_the_data(
    client: TestClient, station: dict[str, str]
) -> None:
    body = darts_body(eeg_scale="alpha")
    assert submit(client, station, body).status_code == 201
    assert submit(client, station, body).status_code == 200
    assert submit(client, station, darts_body()).status_code == 409


@pytest.mark.parametrize("value", ["beta", "", True])
def test_unknown_value_is_refused(
    client: TestClient, station: dict[str, str], value: object
) -> None:
    assert submit(client, station, darts_body(eeg_scale=value)).status_code == 422


def test_only_darts_may_have_the_flag(client: TestClient, db: Session) -> None:
    seed_people(db)
    _, headers = make_station(db, "p1", "pong")
    body = pong_body()
    body["entries"][0]["eeg_scale"] = "alpha"
    response = submit(client, headers, body)
    assert response.status_code == 422
    assert response.json()["code"] == "invalid_entries"


def test_physical_section_may_not_have_the_flag(app: FastAPI, db: Session) -> None:
    seed_people(db)
    make_user(db, "vol", role="volunteer", discipline="darts")
    body = darts_body(eeg_scale="alpha")
    body["section"] = "physical"
    response = login_as(app, "vol").post(f"{API}/results", json=body)
    assert response.status_code == 422
    assert response.json()["code"] == "invalid_entries"


@pytest.mark.parametrize("role", ["admin", "superuser"])
def test_admin_sees_the_flag_in_the_list_and_after_a_correction(
    app: FastAPI, client: TestClient, db: Session, station: dict[str, str], role: str
) -> None:
    submit(client, station, darts_body(eeg_scale="alpha"))
    submit(client, station, darts_body(SESSION_B, "NT02"))
    make_user(db, "boss", role=role)
    admin = login_as(app, "boss")
    items = admin.get(f"{API}/results").json()["items"]
    assert [(i["participant_code"], i["eeg_scale"]) for i in items] == [
        ("NT01", "alpha"),
        ("NT02", None),
    ]
    patched = admin.patch(
        f"{API}/results/{items[0]['id']}",
        json={"outcome": "not_completed", "reason": "equipment", "change_reason": "fix"},
    )
    assert patched.status_code == 200
    assert patched.json()["eeg_scale"] == "alpha"


def test_flag_cannot_be_edited(
    app: FastAPI, client: TestClient, db: Session, station: dict[str, str]
) -> None:
    submit(client, station, darts_body())
    make_user(db, "boss")
    response = login_as(app, "boss").patch(
        f"{API}/results/1", json={"eeg_scale": "alpha", "change_reason": "x"}
    )
    assert response.status_code == 422


def test_flag_never_leaves_the_admin_result_pages(
    app: FastAPI, client: TestClient, db: Session, station: dict[str, str]
) -> None:
    receipt = submit(client, station, darts_body(eeg_scale="alpha"))
    replay = submit(client, station, darts_body(eeg_scale="alpha"))
    # a second result of the same section makes a conflict, which volunteers can list
    submit(client, station, darts_body(SESSION_B, eeg_scale="alpha"))
    make_user(db, "vol", role="volunteer", discipline="darts")
    make_user(db, "boss")
    admin = login_as(app, "boss")
    volunteer = login_as(app, "vol")
    seen = [
        receipt,
        replay,
        client.get(f"{API}/scoreboard"),
        admin.get(f"{API}/results/standings"),
        volunteer.get(f"{API}/conflicts"),
        volunteer.get(f"{API}/corrections"),
        client.get(
            f"{API}/participants/NT01/eligibility?discipline=darts&section=bci", headers=station
        ),
    ]
    assert admin.post(f"{API}/results/lock", json={"force": True}).status_code == 200
    seen.append(client.get(f"{API}/scoreboard"))
    for response in seen:
        assert response.status_code in (200, 201)
        assert "eeg_scale" not in response.text
        assert '"alpha"' not in response.text  # "Alpha" is a team of the fixtures
    assert volunteer.get(f"{API}/results").status_code == 403
    assert client.get(f"{API}/results", headers=station).status_code in (401, 403)
    book = load_workbook(BytesIO(admin.get(f"{API}/export.xlsx").content))
    cells = [str(c) for ws in book for row in ws.iter_rows(values_only=True) for c in row]
    # "Alpha" is the name of a team in the fixtures
    assert not [c for c in cells if c == "alpha" or "упрощ" in c.lower() or "ЭЭГ" in c]
