"""Technical win in pong: an explicit admin action when the opponent did not finish or was
withdrawn. It counts as a match won, in the team score and in the personal points."""

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy import select

from neurotlon_server.audit import write_audit
from neurotlon_server.auth import Db, Now
from neurotlon_server.db import begin_immediate
from neurotlon_server.errors import ProblemError
from neurotlon_server.models import GameSession, Participant, SectionResult, User
from neurotlon_server.results import (
    ParticipantCode,
    SectionName,
    add_session_participants,
    find_participants,
    pair_of,
)
from neurotlon_server.results_admin_api import (
    _RESTORED,
    ResultOut,
    Staff,
    _guarded_update,
    _single_out,
    _snapshot,
)
from neurotlon_server.scoreboard_api import load_inputs
from neurotlon_server.scoring import is_final

router = APIRouter(prefix="/api/v1/results", tags=["results"])


class TechnicalWin(BaseModel):
    model_config = ConfigDict(extra="forbid")

    participant_code: ParticipantCode
    section: SectionName
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


def _refused(detail: str) -> ProblemError:
    return ProblemError(409, "technical_win_refused", "Technical win refused", detail)


def _opponent(db: Db, winner: Participant) -> Participant:
    pair = pair_of(db, winner)
    if pair is None or winner.team_id is None:
        raise _refused("Нет пары в сетке или команды у этого участника")
    other_id = (
        pair.participant_b_id if pair.participant_a_id == winner.id else pair.participant_a_id
    )
    other = db.get(Participant, other_id)
    if other is None or other.team_id in (None, winner.team_id):
        raise _refused("Соперник по паре должен быть из другой команды")
    return other


def _pong_rows(db: Db, participant: Participant, section: str) -> list[SectionResult]:
    """Every result of the section that is not voided."""
    return list(
        db.scalars(
            select(SectionResult).where(
                SectionResult.participant_id == participant.id,
                SectionResult.discipline == "pong",
                SectionResult.section == section,
                SectionResult.voided_at.is_(None),
            )
        )
    )


def _refuse_if_opponent_has_won(opponent: Participant, theirs: list[SectionResult]) -> None:
    """One match of a pair has one winner: whatever session the opponent's result is in."""
    held = [r for r in theirs if r.outcome == "completed" or r.technical is not None]
    if not held:
        return
    numbers = ", ".join(f"№{r.id}" for r in held)
    if any(r.technical is not None for r in held):
        raise _refused(
            f"Соперник {opponent.code}: уже стоит техническая победа ({numbers}), "
            "сначала отмените её, чтобы аннулировать этот исход"
        )
    raise _refused(
        f"Соперник {opponent.code}: есть доигранный результат понга в этой части ({numbers}). "
        "Сначала аннулируйте его: на вкладке «Конфликты» оставьте строки одного матча "
        "или исправьте этот результат на «не пройдено»"
    )


def _on_existing(db: Db, row: SectionResult) -> tuple[dict[str, Any], SectionResult]:
    if row.technical is not None:
        raise _refused("Техническая победа уже стоит")
    before = _snapshot(row) | {"version": row.version}
    values: dict[str, Any] = {
        "outcome": "completed",
        "points": row.points or 0,
        "wins": 1,
        "reason": None,
        "technical": {"before": {name: getattr(row, name) for name in _RESTORED}},
    }
    _guarded_update(db, row, values)
    return before, row


def _new_match(
    db: Db,
    winner: Participant,
    opponent: Participant,
    section: str,
    user: User,
    now: datetime,
) -> SectionResult:
    """Neither played: record the match with the opponent as not having come."""
    # a result entered while the results are locked is published with them
    status = "locked" if is_final(load_inputs(db)[0]) else "confirmed"
    session_id = str(uuid.uuid4())
    db.add(
        GameSession(
            session_id=session_id,
            user_id=user.id,
            discipline="pong",
            started_at=now,
            closed_at=now,
            payload_hash="technical-win",
        )
    )
    db.flush()
    people = {winner.code: winner}
    if not _pong_rows(db, opponent, section):
        people[opponent.code] = opponent
    add_session_participants(db, session_id, people)
    pair = pair_of(db, winner)
    common: dict[str, Any] = {
        "session_id": session_id,
        "pair_id": pair.id if pair else None,
        "discipline": "pong",
        "section": section,
        "status": status,
        "source": "admin",
        "user_id": user.id,
        "finished_at": now,
    }
    row = SectionResult(
        participant_id=winner.id,
        outcome="completed",
        points=0,
        wins=1,
        technical={"before": None},
        **common,
    )
    db.add(row)
    if opponent.code in people:
        db.add(
            SectionResult(
                participant_id=opponent.id, outcome="not_completed", reason="no_show", **common
            )
        )
    db.flush()
    return row


@router.post("/technical-win", status_code=201)
def technical_win(body: TechnicalWin, db: Db, now: Now, user: Staff) -> ResultOut:
    begin_immediate(db)  # a parallel request must see this one's rows, or wait for them
    winner = find_participants(db, [body.participant_code])[body.participant_code]
    opponent = _opponent(db, winner)
    mine = _pong_rows(db, winner, body.section)
    theirs = _pong_rows(db, opponent, body.section)
    _refuse_if_opponent_has_won(opponent, theirs)
    if len(mine) > 1 or len(theirs) > 1:
        raise _refused("Сначала разрешите конфликт результатов этой секции")
    if mine:
        before, row = _on_existing(db, mine[0])
        db.refresh(row)
    else:
        before, row = None, _new_match(db, winner, opponent, body.section, user, now)
    write_audit(
        db,
        action="result.technical_win",
        object_type="section_result",
        object_id=row.id,
        user_id=user.id,
        before=before,
        after=_snapshot(row) | {"participant_code": winner.code, "section": body.section},
        reason=body.reason,
    )
    db.commit()
    db.refresh(row)
    return _single_out(db, row, winner.code)
