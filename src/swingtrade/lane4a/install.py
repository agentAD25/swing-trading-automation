"""Apply canonical 0001-0004 plus Lane 4A tables on a disposable connection.

This module does not open a socket, does not read operational URLs, and does
not change the guarded Alembic entry point.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any, cast

from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy import text
from sqlalchemy.engine import Connection

from swingtrade.lane4a.errors import TradeCompletionDurabilityRejected

ROOT = Path(__file__).resolve().parents[3]
VERSIONS = ROOT / "migrations" / "versions"
SCHEMA_SQL = Path(__file__).with_name("schema.sql")
CANONICAL_REVISIONS = (
    "0001_offline_foundation",
    "0002_canonical_order_intents",
    "0003_durable_dry_run_observation",
    "0004_instruction_receipts",
)
DISPOSABLE_TABLES = (
    "domain_events",
    "idempotency_records",
    "outbox_items",
    "order_intents",
    "instruction_receipts",
    "lane4a_trade_ideas",
    "lane4a_approval_requests",
    "lane4a_send_attempts",
    "lane4a_replies",
    "lane4a_economics_revisions",
    "lane4a_approval_receipts",
    "lane4a_execution_handoffs",
    "lane4a_broker_orders",
    "lane4a_reconciliations",
    "lane4a_audit_events",
)


def apply_canonical_and_lane4a(connection: Connection) -> None:
    """Create revision-0004 tables, then Lane 4A additive tables."""

    context = MigrationContext.configure(connection)
    with Operations.context(context):
        for revision in CANONICAL_REVISIONS:
            module = cast(Any, _load_revision(revision))
            module.upgrade()
    sql = SCHEMA_SQL.read_text(encoding="utf-8")
    for statement in _statements(sql):
        connection.execute(text(statement))


def grant_application_role(connection: Connection, role: str) -> None:
    """Grant least privilege on disposable tables. Does not touch operational roles."""

    if not role.isidentifier() or not role.startswith("lane4a_"):
        raise TradeCompletionDurabilityRejected("ROLE_REJECTED")
    connection.execute(text(f"GRANT USAGE ON SCHEMA public TO {role}"))
    for table in DISPOSABLE_TABLES:
        connection.execute(text(f"GRANT SELECT, INSERT, UPDATE ON TABLE {table} TO {role}"))
        connection.execute(text(f"REVOKE DELETE, TRUNCATE ON TABLE {table} FROM {role}"))


def _load_revision(revision: str) -> object:
    path = VERSIONS / f"{revision}.py"
    spec = importlib.util.spec_from_file_location(revision, path)
    if spec is None or spec.loader is None:
        raise TradeCompletionDurabilityRejected("MIGRATION_ABSENT")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _statements(sql: str) -> tuple[str, ...]:
    parts: list[str] = []
    for raw in sql.split(";"):
        statement = "\n".join(
            line for line in raw.splitlines() if not line.strip().startswith("--")
        ).strip()
        if statement:
            parts.append(statement)
    return tuple(parts)
