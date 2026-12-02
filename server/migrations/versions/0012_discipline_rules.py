"""Rules of the disciplines: result details, rule settings, new default limits and times.

Only settings that are still the seeded placeholders and were never changed by anyone are moved
to the new defaults; on an installation that is already in use the move is written to the audit
log. Downgrade puts the same untouched settings back and drops the new columns.

Revision ID: 0012
Revises: 0011
"""

import json
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None

AUDIT_ACTION = "discipline.defaults_migrated"
# (discipline, column, seeded value, new default)
DEFAULTS = (
    ("darts", "physical_duration_s", 300, 120),
    ("darts", "max_section_points", 10, 180),
    ("football", "game_duration_s", 120, 180),
    ("football", "physical_duration_s", 300, 180),
    ("football", "max_section_points", 10, 8),
)


def _edited_by_hand(bind: sa.Connection) -> set[tuple[str, str]]:
    """(discipline, field) pairs that were ever changed through the admin."""
    rows = bind.execute(
        sa.text("SELECT object_id, after FROM audit_log WHERE action = 'discipline.update'")
    )
    return {(code, field) for code, after in rows for field in json.loads(after or "{}")}


def _move(forward: bool) -> None:
    """Change untouched settings from the seed to the new default, or back."""
    bind = op.get_bind()
    edited = _edited_by_hand(bind)
    changed: dict[str, tuple[dict[str, int], dict[str, int]]] = {}
    for code, column, seeded, default in DEFAULTS:
        old, new = (seeded, default) if forward else (default, seeded)
        if (code, column) in edited:
            continue
        # column comes from the constant table above, never from input
        done = bind.execute(
            sa.text(
                f"UPDATE discipline SET {column} = :new WHERE code = :code AND {column} = :old"
            ),
            {"new": new, "old": old, "code": code},
        )
        if done.rowcount:
            before, after = changed.setdefault(code, ({}, {}))
            before[column], after[column] = old, new
    # A fresh installation has no accounts yet: its values are simply the seed.
    if not bind.execute(sa.text('SELECT 1 FROM "user" LIMIT 1')).first():
        return
    at = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S.%f")
    for code, (before, after) in changed.items():
        bind.execute(
            sa.text(
                "INSERT INTO audit_log (at, action, object_type, object_id, before, after) "
                "VALUES (:at, :action, 'discipline', :code, :before, :after)"
            ),
            {
                "at": at,
                "action": AUDIT_ACTION,
                "code": code,
                "before": json.dumps(before),
                "after": json.dumps(after),
            },
        )


def upgrade() -> None:
    # plain ADD COLUMN: no table rebuild, existing rows stay as they are
    op.add_column("discipline", sa.Column("rules", sa.JSON(), nullable=True))
    op.add_column("section_result", sa.Column("components", sa.JSON(), nullable=True))
    op.add_column("section_result", sa.Column("sets", sa.JSON(), nullable=True))
    _move(forward=True)


def downgrade() -> None:
    _move(forward=False)
    op.drop_column("section_result", "sets")
    op.drop_column("section_result", "components")
    op.drop_column("discipline", "rules")
