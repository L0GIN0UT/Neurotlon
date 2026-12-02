"""Discipline settings changed during the event (decision 16)."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from neurotlon_server.audit import write_audit
from neurotlon_server.auth import Db, require_role
from neurotlon_server.db import begin_immediate
from neurotlon_server.errors import ProblemError, not_found
from neurotlon_server.models import Discipline, SectionResult, User
from neurotlon_server.rules import default_limit, effective_rules, merge_rules

router = APIRouter(prefix="/api/v1/disciplines", tags=["disciplines"])

Editor = Annotated[User, Depends(require_role("superuser", "admin"))]


class DisciplinePatch(BaseModel):
    # Unknown keys are refused in the handler, which does not echo their names.
    model_config = ConfigDict(extra="allow")

    game_duration_s: int | None = Field(default=None, ge=10, le=3600)
    physical_duration_s: int | None = Field(default=None, ge=10, le=3600)
    win_points: int | None = Field(default=None, ge=0, le=1000)
    max_section_points: int | None = Field(default=None, ge=1, le=1000)
    rules: dict[str, Any] | None = None


class DisciplineOut(BaseModel):
    code: str
    game_duration_s: int
    physical_duration_s: int
    win_points: int
    max_section_points: int
    rules: dict[str, int | bool]


def _out(d: Discipline) -> DisciplineOut:
    return DisciplineOut(
        code=d.code,
        game_duration_s=d.game_duration_s,
        physical_duration_s=d.physical_duration_s,
        win_points=d.win_points,
        max_section_points=d.max_section_points,
        rules=effective_rules(d.code, d.rules),
    )


@router.get("")
def list_disciplines(db: Db, user: Editor) -> list[DisciplineOut]:
    return [_out(d) for d in db.scalars(select(Discipline).order_by(Discipline.code))]


def _refuse_goals_above(db: Db, balls: int) -> None:
    """Fewer shots than a recorded result scored would make K count impossible goals."""
    found = db.scalars(
        select(SectionResult.components).where(
            SectionResult.discipline == "football",
            SectionResult.components.is_not(None),
            SectionResult.voided_at.is_(None),
        )
    )
    over = [c["goal"] for c in found if c and c["goal"] > balls]
    if over:
        raise ProblemError(
            409,
            "goal_balls_in_use",
            "Goal balls in use",
            f"Нельзя уменьшить число ударов до {balls}: есть результаты футбола, где голов "
            f"больше (всего {len(over)}, до {max(over)}). Сначала исправьте или аннулируйте их",
        )


@router.patch("/{code}")
def patch_discipline(code: str, body: DisciplinePatch, db: Db, user: Editor) -> DisciplineOut:
    begin_immediate(db)
    discipline = db.get(Discipline, code)
    if discipline is None:
        raise not_found("Discipline not found")
    if body.model_extra:
        raise ProblemError(422, "invalid_request", "Invalid request", "unknown field")
    changes = body.model_dump(exclude_none=True)
    if not changes:
        raise ProblemError(422, "invalid_request", "Invalid request", "Nothing to change")
    if "rules" in changes:
        old = effective_rules(code, discipline.rules)
        changes["rules"] = merge_rules(code, discipline.rules, changes["rules"])
        if code == "football" and changes["rules"]["goal_balls"] < old["goal_balls"]:
            _refuse_goals_above(db, changes["rules"]["goal_balls"])
        # a limit still equal to the one of the old rules follows the new rules
        limit = default_limit(code, changes["rules"])
        if limit is not None and discipline.max_section_points == default_limit(code, old):
            changes.setdefault("max_section_points", limit)
    before = {
        key: effective_rules(code, discipline.rules) if key == "rules" else getattr(discipline, key)
        for key in changes
    }
    for key, value in changes.items():
        setattr(discipline, key, value)
    write_audit(
        db,
        action="discipline.update",
        object_type="discipline",
        object_id=code,
        user_id=user.id,
        before=before,
        after=changes,
    )
    db.commit()
    return _out(discipline)
