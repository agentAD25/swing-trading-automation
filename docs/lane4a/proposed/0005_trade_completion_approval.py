"""PROPOSED additive Lane 4A revision. Not on the guarded Alembic chain.

Revision ID: 0005_trade_completion_approval
Revises: 0004_instruction_receipts

This file is a Lane 1 review artifact. It is not imported by
``migrations/env.py``. Copying it into ``migrations/versions/`` without a
guarded-allowlist change would make the current entry point refuse the
revision set. Do not run this module against operational PostgreSQL.
"""

from pathlib import Path

revision = "0005_trade_completion_approval"
down_revision = "0004_instruction_receipts"
branch_labels = None
depends_on = None

SCHEMA_SQL = (
    Path(__file__).resolve().parents[3]
    / "src"
    / "swingtrade"
    / "lane4a"
    / "schema.sql"
)


def upgrade() -> None:
    raise RuntimeError("PROPOSED_REVISION_NOT_AUTHORIZED")


def downgrade() -> None:
    raise RuntimeError("PROPOSED_REVISION_NOT_AUTHORIZED")
