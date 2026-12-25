"""Explicit Lane 4A revision. Destination head does not select this file.

Revision ID: 0005_trade_completion_approval
Revises: 0004_instruction_receipts

This revision is recognized only as an explicit destination from
``0004_instruction_receipts``. ``alembic upgrade head`` remains
``0003_durable_dry_run_observation``. Do not run this module against
operational PostgreSQL without a later Operator grant.
"""

from pathlib import Path

import sqlalchemy as sa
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


def upgrade() -> None:
    sql = SCHEMA_SQL.read_text(encoding="utf-8")
    for raw in sql.split(";"):
        statement = "\n".join(
            line for line in raw.splitlines() if not line.strip().startswith("--")
        ).strip()
        if statement:
            op.execute(sa.text(statement))


def downgrade() -> None:
    raise RuntimeError("DESTRUCTIVE_DOWNGRADE_DENIED")
