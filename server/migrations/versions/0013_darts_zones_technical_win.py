"""Darts scores 2/1/0 in both parts; technical wins in pong.

The darts limit moves from the value of 0012 (three throws of 60) to two points a throw, only
while nobody set it by hand. Stored results are not touched.

Revision ID: 0013
Revises: 0012
"""

import json
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None

AUDIT_ACTION = "discipline.defaults_migrated"
OLD_THROW, NEW_THROW = 60, 2
DEFAULT_THROWS = 3


def _set_by_hand(bind: sa.Connection) -> bool:
    """A limit changed through the admin. One written together with `rules` may have followed
    the rules by itself: whether it still is the computed value is checked by the caller."""
    rows = bind.execute(
        sa.text(
            "SELECT after FROM audit_log WHERE action = 'discipline.update' AND object_id = 'darts'"
        )
    )
    changes = [json.loads(after or "{}") for (after,) in rows]
    return any("max_section_points" in c and "rules" not in c for c in changes)


def _move(source: int, target: int) -> None:
    bind = op.get_bind()
    if _set_by_hand(bind):
        return
    row = bind.execute(
        sa.text("SELECT rules, max_section_points FROM discipline WHERE code = 'darts'")
    ).one_or_none()
    if row is None:
        return
    throws = json.loads(row[0])["throws"] if row[0] else DEFAULT_THROWS
    old, new = throws * source, throws * target
    if row[1] != old:
        return
    bind.execute(
        sa.text("UPDATE discipline SET max_section_points = :new WHERE code = 'darts'"),
        {"new": new},
    )
    # A fresh installation has no accounts yet: its values are simply the seed.
    if not bind.execute(sa.text('SELECT 1 FROM "user" LIMIT 1')).first():
        return
    bind.execute(
        sa.text(
            "INSERT INTO audit_log (at, action, object_type, object_id, before, after) "
            "VALUES (:at, :action, 'discipline', 'darts', :before, :after)"
        ),
        {
            "at": datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S.%f"),
            "action": AUDIT_ACTION,
            "before": json.dumps({"max_section_points": old}),
            "after": json.dumps({"max_section_points": new}),
        },
    )


def upgrade() -> None:
    op.add_column("section_result", sa.Column("technical", sa.JSON(), nullable=True))
    _move(OLD_THROW, NEW_THROW)


def downgrade() -> None:
    _move(NEW_THROW, OLD_THROW)
    op.drop_column("section_result", "technical")
