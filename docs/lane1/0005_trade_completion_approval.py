"""Guarded Lane 1 review candidate for revision 0005.

Not imported by ``migrations/env.py``. Not on the 0001-0004 Alembic chain.
``alembic upgrade head`` remains ``0003_durable_dry_run_observation``.
Operational PostgreSQL is refused. Destructive downgrade is refused.

``upgrade()`` applies ``src/swingtrade/lane4a/schema.sql`` only when
``LANE1_DISPOSABLE_0005_EXERCISE=1``. That env is a disposable-test gate,
not operational migration authority.
"""

from __future__ import annotations

import os
from pathlib import Path

from alembic import op

revision = "0005_trade_completion_approval"
down_revision = "0004_instruction_receipts"
branch_labels = None
depends_on = None

SCHEMA_SQL = (
    Path(__file__).resolve().parents[2]
    / "src"
    / "swingtrade"
    / "lane4a"
    / "schema.sql"
)
DISPOSABLE_EXERCISE_ENV = "LANE1_DISPOSABLE_0005_EXERCISE"


def _statements(sql: str) -> tuple[str, ...]:
    parts: list[str] = []
    for raw in sql.split(";"):
        statement = "\n".join(
            line for line in raw.splitlines() if not line.strip().startswith("--")
        ).strip()
        if statement:
            parts.append(statement)
    return tuple(parts)


def upgrade() -> None:
    if os.environ.get(DISPOSABLE_EXERCISE_ENV) != "1":
        raise RuntimeError("PROPOSED_REVISION_NOT_AUTHORIZED")
    sql = SCHEMA_SQL.read_text(encoding="utf-8")
    for statement in _statements(sql):
        op.execute(statement)


def downgrade() -> None:
    raise RuntimeError("PROPOSED_REVISION_NOT_AUTHORIZED")
