"""Admin tools for stored results: search, correction, lock (decision 9, section 8)."""

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Body, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import func, select, update
from sqlalchemy.engine import CursorResult

from neurotlon_contracts.contract import entry_details_problem
from neurotlon_server.audit import write_audit
from neurotlon_server.auth import Db, Now, require_role
from neurotlon_server.codes import normalize_code
from neurotlon_server.db import begin_immediate
from neurotlon_server.errors import ProblemError, conflict, not_found
from neurotlon_server.models import (
    CorrectionRequest,
    Discipline,
    GameSession,
    Participant,
    SectionResult,
    User,
)
from neurotlon_server.results import (
    DETAIL_FIELDS,
    Components,
    DisciplineName,
    Reason,
    SectionName,
    Sets,
    goal_over_limit,
    points_over_limit,
)
from neurotlon_server.scoreboard_api import ScoreboardOut, build_scoreboard
from neurotlon_server.scoring import COUNTED_STATUSES

router = APIRouter(prefix="/api/v1/results", tags=["results"])

Staff = Annotated[User, Depends(require_role("admin", "superuser"))]

DEFAULT_LIMIT = 200
MAX_LIMIT = 1000
_AUDITED = ("points", "wins", "components", "sets", "outcome", "reason", "comment", "technical")
# what a technical win overwrites and its cancellation restores
_RESTORED = ("outcome", "points", "wins", "components", "sets", "reason")


class ResultOut(BaseModel):
    id: int
    session_id: str
    participant_code: str
    discipline: str
    section: str
    outcome: str
    points: int | None
    wins: int | None
    components: dict[str, int] | None
    sets: list[list[int]] | None
    reason: str | None
    comment: str | None
    status: str
    source: str
    finished_at: datetime
    version: int
    voided: bool
    technical_win: bool
    match_finished: bool  # pong: both players of the session completed
    awaiting_technical_win: bool  # wins=1 without a finished opponent: not counted yet
    # Found when the result was received (the same codes as in the receipt).
    warnings: list[str]
    eeg_scale: str | None  # "alpha": the simplified EEG scale; admin pages only


class ResultPage(BaseModel):
    total: int
    items: list[ResultOut]


class ResultPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    points: int | None = Field(default=None, ge=0, le=1000)
    wins: int | None = Field(default=None, ge=0, le=1)
    components: Components | None = None
    sets: Sets | None = None
    outcome: Literal["completed", "not_completed"] | None = None
    reason: Reason | None = None
    # only to cancel; it is set through `POST /results/technical-win`
    technical_win: Literal[False] | None = None
    comment: str | None = Field(default=None, max_length=200)
    change_reason: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
    ]


def _finished_matches(db: Db, session_ids: set[str]) -> set[str]:
    """Pong sessions in which both players completed."""
    return set(
        db.scalars(
            select(SectionResult.session_id)
            .where(
                SectionResult.session_id.in_(session_ids),
                SectionResult.discipline == "pong",
                SectionResult.outcome == "completed",
                SectionResult.voided_at.is_(None),
            )
            .group_by(SectionResult.session_id)
            .having(func.count() == 2)
        )
    )


def _single_out(db: Db, row: SectionResult, code: str) -> ResultOut:
    finished = row.session_id in _finished_matches(db, {row.session_id})
    return _out(row, code, db.get(GameSession, row.session_id), finished)


def _out(row: SectionResult, code: str, session: GameSession | None, finished: bool) -> ResultOut:
    found = (session.warnings or []) if session else []
    return ResultOut(
        warnings=[w["code"] for w in found if w["participant_code"] == code],
        id=row.id,
        session_id=row.session_id,
        participant_code=code,
        discipline=row.discipline,
        section=row.section,
        outcome=row.outcome,
        points=row.points,
        wins=row.wins,
        components=row.components,
        sets=row.sets,
        reason=row.reason,
        comment=row.comment,
        status=row.status,
        source=row.source,
        finished_at=row.finished_at,
        version=row.version,
        voided=row.voided_at is not None,
        technical_win=row.technical is not None,
        eeg_scale=row.eeg_scale,
        match_finished=finished,
        awaiting_technical_win=(
            row.discipline == "pong"
            and row.outcome == "completed"
            and row.wins == 1
            and row.technical is None
            and row.voided_at is None
            and not finished
        ),
    )


def _snapshot(row: SectionResult) -> dict[str, Any]:
    return {key: getattr(row, key) for key in _AUDITED}


def _invalid(detail: str) -> ProblemError:
    return ProblemError(422, "invalid_entries", "Invalid entries", detail)


def _sets_winner(sets: list[list[int]]) -> int:
    """1 when the own side took more sets, else 0; a drawn match is refused."""
    won, lost = sum(a > b for a, b in sets), sum(b > a for a, b in sets)
    if won == lost:
        raise _invalid("a match must have a winner: the sets are drawn")
    return int(won > lost)


def _derive_from_details(changes: dict[str, Any], new: dict[str, Any]) -> None:
    """New details define the points; points given together with them must agree."""
    for name in DETAIL_FIELDS:
        if name not in changes:
            continue
        if changes[name] is None:
            raise _invalid(f"{name} must not be null")
        if name == "components":
            total = sum(changes[name].values())
        else:
            total = sum(own for own, _ in changes[name])
        if "points" not in changes:
            new["points"] = total


def _apply(db: Db, row: SectionResult, patch: ResultPatch) -> dict[str, Any]:
    """New field values for the row, validated by the same rules as a submission."""
    changes = patch.model_dump(exclude_unset=True, exclude={"change_reason", "technical_win"})
    if not changes:
        raise ProblemError(422, "invalid_request", "Invalid request", "Nothing to change")
    new = _snapshot(row)
    outcome = changes.get("outcome", row.outcome)
    if outcome is None:
        raise _invalid("outcome must not be null")
    if outcome != row.outcome:
        # Switching the outcome resets the fields that belong to the other one.
        if outcome == "not_completed":
            new["points"] = new["wins"] = new["components"] = new["sets"] = None
        else:
            new["reason"] = None
    new.update(changes)
    new["outcome"] = outcome
    if new["comment"] == "":
        new["comment"] = None
    if outcome == "completed":
        _derive_from_details(changes, new)
        if new["points"] is None or new["reason"] is not None:
            raise _invalid("completed needs points and no reason")
    elif new["reason"] is None or any(
        new[name] is not None for name in ("points", "wins", *DETAIL_FIELDS)
    ):
        raise _invalid("not_completed needs reason and no points, wins or details")
    if row.discipline != "pong" and new["wins"] is not None:
        raise _invalid("wins are only for pong")
    entry = {"participant_code": "player", **{k: v for k, v in new.items() if v is not None}}
    # one entry only: the match of two players is checked in `_pong_siblings`
    problem = entry_details_problem(row.discipline, [entry])
    if problem:
        raise _invalid(problem)
    discipline = db.get(Discipline, row.discipline)
    assert discipline is not None
    # fixing other fields must not trip over a lowered limit
    if outcome == "completed" and {"points", *DETAIL_FIELDS} & set(changes):
        message = points_over_limit(row.discipline, new["points"], discipline.max_section_points)
        if not message and "components" in changes:
            message = goal_over_limit(discipline, new["components"]["goal"])
        if message:
            raise _invalid(message)
    return new


Sibling = tuple[SectionResult, dict[str, Any]]


def _mirrored_siblings(
    others: list[SectionResult], new: dict[str, Any], changes: set[str]
) -> list[Sibling]:
    """A match with sets: the opponent's sets, points and wins follow the edited row."""
    if "sets" in changes:
        winner = _sets_winner(new["sets"])
        if "wins" in changes and new["wins"] != winner:
            raise _invalid("wins do not match the sets")
        new["wins"] = winner
    elif new["wins"] != _sets_winner(new["sets"]):
        raise _invalid("the winner of a match with sets changes only together with the sets")
    mirrored = [[theirs, mine] for mine, theirs in new["sets"]]
    values = {
        "sets": mirrored,
        "points": sum(own for own, _ in mirrored),
        "wins": 1 - new["wins"],
    }
    return [(o, values) for o in others if any(getattr(o, k) != v for k, v in values.items())]


def _pong_siblings(
    db: Db, row: SectionResult, new: dict[str, Any], changes: set[str]
) -> list[Sibling]:
    """Match-level rules; returns the other rows that must change in the same edit."""
    if row.discipline != "pong":
        return []
    others = list(
        db.scalars(
            select(SectionResult).where(
                SectionResult.session_id == row.session_id,
                SectionResult.id != row.id,
                SectionResult.voided_at.is_(None),
            )
        )
    )
    completed = new["outcome"] == "completed"
    both = completed and bool(others) and all(o.outcome == "completed" for o in others)
    if completed and "sets" in changes and not both:
        return []  # no finished opponent: the sets of a broken-off match do not decide wins
    if both and new["sets"] is not None:
        changed = _mirrored_siblings(others, new, changes)
    else:
        if both and any(o.sets is not None for o in others):
            raise _invalid("this match is recorded by sets: sets are required")
        if completed and row.wins == 1 and new["wins"] != 1:
            raise _invalid("the winner cannot be removed: set wins=1 on the other player")
        promoted = new["wins"] == 1 and row.wins != 1
        changed = [
            (o, {"wins": 0})
            for o in others
            if promoted and o.outcome == "completed" and o.wins != 0
        ]
        if both:
            demoted = {o.id for o, _ in changed}
            wins = (new["wins"] or 0) + sum(0 if o.id in demoted else (o.wins or 0) for o in others)
            if wins != 1 or new["wins"] is None:
                raise _invalid("both players completed: exactly one must have wins=1")
    for other, _ in changed:
        if other.status not in ("confirmed", "locked"):
            raise conflict("The other player's result is not confirmed")
    return changed


@router.get("")
def list_results(
    db: Db,
    user: Staff,
    participant: Annotated[str | None, Query()] = None,
    discipline: Annotated[DisciplineName | None, Query()] = None,
    section: Annotated[SectionName | None, Query()] = None,
    session_id: Annotated[str | None, Query(max_length=64)] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ResultPage:
    query = (
        select(SectionResult, Participant.code)
        .join(Participant, Participant.id == SectionResult.participant_id)
        .order_by(Participant.code, SectionResult.discipline, SectionResult.section)
        .order_by(SectionResult.id)
    )
    if participant:
        code = normalize_code(participant)
        if code is None:
            return ResultPage(total=0, items=[])
        query = query.where(Participant.code == code)
    if discipline:
        query = query.where(SectionResult.discipline == discipline)
    if section:
        query = query.where(SectionResult.section == section)
    if session_id:
        query = query.where(SectionResult.session_id == session_id)
    total = db.scalar(select(func.count()).select_from(query.order_by(None).subquery())) or 0
    rows = db.execute(query.limit(limit).offset(offset)).all()
    ids = {row.session_id for row, _ in rows}
    sessions = {
        s.session_id: s
        for s in db.scalars(select(GameSession).where(GameSession.session_id.in_(ids)))
    }
    finished = _finished_matches(db, ids)
    items = [
        _out(row, code, sessions.get(row.session_id), row.session_id in finished)
        for row, code in rows
    ]
    return ResultPage(total=total, items=items)


class LockRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    force: bool = False


def _blockers(db: Db) -> dict[str, int]:
    """Unresolved duplicates and open correction requests that should stop the lock."""
    live = db.execute(
        select(
            SectionResult.participant_id,
            SectionResult.discipline,
            SectionResult.section,
            func.count(),
        )
        .where(SectionResult.voided_at.is_(None), SectionResult.status.in_(COUNTED_STATUSES))
        .group_by(SectionResult.participant_id, SectionResult.discipline, SectionResult.section)
    )
    conflicts = sum(1 for *_, n in live if n > 1)
    open_requests = db.scalar(
        select(func.count())
        .select_from(CorrectionRequest)
        .where(CorrectionRequest.status == "open")
    )
    return {"conflicts": conflicts, "open_corrections": open_requests or 0}


@router.post("/lock")
def lock_results(
    db: Db, user: Staff, body: Annotated[LockRequest | None, Body()] = None
) -> dict[str, int]:
    force = body is not None and body.force
    blockers = _blockers(db)
    blocked = any(blockers.values())
    if blocked and not force:
        raise ProblemError(
            409,
            "conflict",
            "Conflict",
            f"Unresolved conflicts: {blockers['conflicts']}, "
            f"open correction requests: {blockers['open_corrections']}",
            extra=blockers,
        )
    ids = list(
        db.scalars(
            select(SectionResult.id)
            .where(SectionResult.status == "confirmed", SectionResult.voided_at.is_(None))
            .order_by(SectionResult.id)
        )
    )
    done = db.execute(
        update(SectionResult)
        .where(
            SectionResult.id.in_(ids),
            SectionResult.status == "confirmed",
            SectionResult.voided_at.is_(None),
        )
        .values(status="locked")
    )
    assert isinstance(done, CursorResult)
    locked = done.rowcount
    after: dict[str, Any] = {"locked": locked, "ids": ids}
    if force:
        after |= {"force": True, **blockers}
    write_audit(
        db,
        action="result.lock",
        object_type="section_result",
        object_id="bulk",
        user_id=user.id,
        after=after,
    )
    db.commit()
    return {"locked": locked}


def _update_sibling(db: Db, sibling: Sibling, user: User, change_reason: str) -> None:
    """The other pong player follows the correction in the same transaction."""
    other, values = sibling
    version = other.version
    before = _snapshot(other) | {"version": version}
    after = _snapshot(other) | values | {"version": version + 1}
    done = db.execute(
        update(SectionResult)
        .where(
            SectionResult.id == other.id,
            SectionResult.version == version,
            SectionResult.status == other.status,
            SectionResult.voided_at.is_(None),
        )
        .values(**values, version=version + 1)
    )
    assert isinstance(done, CursorResult)
    if done.rowcount != 1:
        db.rollback()
        raise conflict("Result changed concurrently, reload and try again")
    code = db.scalar(select(Participant.code).where(Participant.id == other.participant_id))
    write_audit(
        db,
        action="result.correct",
        object_type="section_result",
        object_id=other.id,
        user_id=user.id,
        before=before,
        after=after | {"participant_code": code},
        reason=change_reason,
    )


def _live_session_rows(db: Db, session_id: str) -> list[SectionResult]:
    return list(
        db.scalars(
            select(SectionResult).where(
                SectionResult.session_id == session_id, SectionResult.voided_at.is_(None)
            )
        )
    )


def _keep_technical_win(db: Db, row: SectionResult, new: dict[str, Any]) -> None:
    """Ordinary edits must not quietly undo a technical win or contradict it."""
    if row.discipline != "pong":
        return
    if row.technical is not None and any(new[k] != getattr(row, k) for k in _RESTORED):
        raise _invalid("cancel the technical win first")
    if new["outcome"] == "completed" and row.outcome != "completed":
        others = _live_session_rows(db, row.session_id)
        if any(o.technical is not None for o in others if o.id != row.id):
            raise _invalid("cancel the technical win of the opponent first")


def _guarded_update(db: Db, row: SectionResult, values: dict[str, Any]) -> None:
    done = db.execute(
        update(SectionResult)
        .where(
            SectionResult.id == row.id,
            SectionResult.version == row.version,
            SectionResult.status == row.status,
            SectionResult.voided_at.is_(None),
        )
        .values(**values, version=row.version + 1)
    )
    assert isinstance(done, CursorResult)
    if done.rowcount != 1:
        db.rollback()
        raise conflict("Result changed concurrently, reload and try again")


def cancel_technical_win(
    db: Db, row: SectionResult, body: ResultPatch, user: User, now: datetime
) -> ResultOut:
    """Restore the row as it was; a match created by the technical win is voided."""
    if body.model_fields_set != {"technical_win", "change_reason"} or body.technical_win is None:
        raise _invalid("technical_win: false is the only change of such an edit")
    if row.technical is None:
        raise conflict("There is no technical win to cancel")
    before = _snapshot(row) | {"version": row.version}
    previous = row.technical["before"]
    if previous is None:
        voided = _live_session_rows(db, row.session_id)
        for item in voided:
            _guarded_update(
                db,
                item,
                {"voided_at": now, "voided_by": user.id, "void_reason": body.change_reason},
            )
        after: dict[str, Any] = {"voided": [item.id for item in voided]}
    else:
        values = {**previous, "technical": None}
        _guarded_update(db, row, values)
        after = values
    code = db.scalar(select(Participant.code).where(Participant.id == row.participant_id))
    assert code is not None
    write_audit(
        db,
        action="result.technical_cancel",
        object_type="section_result",
        object_id=row.id,
        user_id=user.id,
        before=before,
        after=after | {"participant_code": code},
        reason=body.change_reason,
    )
    db.commit()
    db.refresh(row)
    return _single_out(db, row, code)


@router.patch("/{result_id}")
def patch_result(result_id: int, body: ResultPatch, db: Db, now: Now, user: Staff) -> ResultOut:
    begin_immediate(db)  # the match must not get a technical win while it is being edited
    row = db.get(SectionResult, result_id)
    if row is None:
        raise not_found("Result not found")
    if row.voided_at is not None:
        raise conflict("Result is voided")
    if row.status not in ("confirmed", "locked"):
        raise conflict("Only confirmed or locked results can be corrected")
    if "technical_win" in body.model_fields_set:
        return cancel_technical_win(db, row, body, user, now)
    new = _apply(db, row, body)
    _keep_technical_win(db, row, new)
    siblings = _pong_siblings(db, row, new, body.model_fields_set)
    before = _snapshot(row) | {"version": row.version}
    version, status = row.version, row.status
    # Guarded update: of two parallel corrections (or a lock in between) only one wins.
    done = db.execute(
        update(SectionResult)
        .where(
            SectionResult.id == row.id,
            SectionResult.version == version,
            SectionResult.status == status,
            SectionResult.voided_at.is_(None),
        )
        .values(**new, version=version + 1)
    )
    assert isinstance(done, CursorResult)
    if done.rowcount != 1:
        db.rollback()
        raise conflict("Result changed concurrently, reload and try again")
    code = db.scalar(select(Participant.code).where(Participant.id == row.participant_id))
    assert code is not None
    for sibling in siblings:
        _update_sibling(db, sibling, user, body.change_reason)
    write_audit(
        db,
        action="result.correct",
        object_type="section_result",
        object_id=row.id,
        user_id=user.id,
        before=before,
        after=new | {"version": version + 1, "participant_code": code},
        reason=body.change_reason,
    )
    db.commit()
    db.refresh(row)
    return _single_out(db, row, code)


class UnlockRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


@router.post("/unlock")
def unlock_results(db: Db, user: Staff, body: UnlockRequest) -> dict[str, int]:
    """Undo the lock: the scoreboard hides points and places again."""
    ids = list(
        db.scalars(
            select(SectionResult.id)
            .where(SectionResult.status == "locked", SectionResult.voided_at.is_(None))
            .order_by(SectionResult.id)
        )
    )
    done = db.execute(
        update(SectionResult)
        .where(SectionResult.id.in_(ids), SectionResult.status == "locked")
        .values(status="confirmed")
    )
    assert isinstance(done, CursorResult)
    write_audit(
        db,
        action="result.unlock",
        object_type="section_result",
        object_id="bulk",
        user_id=user.id,
        after={"unlocked": done.rowcount, "ids": ids},
        reason=body.reason,
    )
    db.commit()
    return {"unlocked": done.rowcount}


@router.get("/standings")
def standings(request: Request, db: Db, user: Staff) -> ScoreboardOut:
    """The scoreboard with points and places, also before the lock (marked by `final`)."""
    return build_scoreboard(db, request.app.state.scoring, preview=True)
