"""Disposable Lane 4A schema helpers.

This module does not open a socket, does not read operational URLs, and does
not change the guarded Alembic entry point. It is not an authorized
operational migration entry point.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlparse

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
CANONICAL_TABLES = (
    "domain_events",
    "idempotency_records",
    "outbox_items",
    "order_intents",
    "instruction_receipts",
)
LANE4A_V2_TABLES = (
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
LANE4A_V3_TABLES = LANE4A_V2_TABLES + (
    "lane4a_fill_events",
    "lane4a_position_accounting",
    "lane4a_exit_reservations",
    "lane4a_exit_arbitrations",
    "lane4a_protected_plans",
)
LANE4A_V5_TABLES = LANE4A_V3_TABLES + (
    "lane4a_broker_order_accounting",
    "lane4a_exit_observations",
    "lane4a_native_oco_evidence",
    "lane4a_accounting_discrepancies",
)
LANE4A_V6_TABLES = LANE4A_V5_TABLES + (
    "lane4a_protected_lifecycles",
    "lane4a_protection_events",
    "lane4a_closing_economics",
    "lane4a_fill_economics",
)
LANE4A_TABLES = LANE4A_V6_TABLES + ("lane4a_broker_position_observations",)
DISPOSABLE_TABLES = CANONICAL_TABLES + LANE4A_TABLES
FORBIDDEN_CLIENT_PORTS = frozenset({5432, 5433, 55433})
FORBIDDEN_DATABASES = frozenset(
    {"swingtrade_receipt_dev", "swingtrade_receipt_test", "postgres"}
)
DISPOSABLE_ONLY = True
OPERATIONAL_MIGRATION_AUTHORITY = False


def assert_disposable_client_url(url: str) -> None:
    """Refuse operational client targets. Docker-internal 5432 is not the client port."""

    parsed = urlparse(url.replace("postgresql+psycopg://", "postgresql://", 1))
    host = parsed.hostname or ""
    port = parsed.port
    database = (parsed.path or "").lstrip("/")
    if host != "127.0.0.1":
        raise TradeCompletionDurabilityRejected("DISPOSABLE_HOST_REJECTED")
    if port is None or port in FORBIDDEN_CLIENT_PORTS:
        raise TradeCompletionDurabilityRejected("DISPOSABLE_PORT_REJECTED")
    if database in FORBIDDEN_DATABASES or database == "":
        raise TradeCompletionDurabilityRejected("DISPOSABLE_DATABASE_REJECTED")


def apply_canonical_revisions(connection: Connection) -> None:
    """Create revision-0004 tables on a disposable connection."""

    _refuse_operational_database(connection)
    context = MigrationContext.configure(connection)
    with Operations.context(context):
        for revision in CANONICAL_REVISIONS:
            module = cast(Any, _load_revision(revision))
            module.upgrade()
    _ensure_alembic_version(connection, "0004_instruction_receipts")


def apply_lane4a_schema(
    connection: Connection, *, fail_after: int | None = None
) -> None:
    """Apply additive Lane 4A tables. Fail closed on a partial install."""

    _refuse_operational_database(connection)
    present = _present_tables(connection, LANE4A_TABLES)
    present_v2 = _present_tables(connection, LANE4A_V2_TABLES)
    present_v5 = _present_tables(connection, LANE4A_V5_TABLES)
    present_v6 = _present_tables(connection, LANE4A_V6_TABLES)
    if present_v2 and present_v2 != set(LANE4A_V2_TABLES):
        raise TradeCompletionDurabilityRejected("PARTIAL_SCHEMA_REJECTED")
    if present_v5 and present_v5 != set(LANE4A_V5_TABLES) and present_v2 != set(LANE4A_V2_TABLES):
        raise TradeCompletionDurabilityRejected("PARTIAL_SCHEMA_REJECTED")
    if present_v6 and present_v6 != set(LANE4A_V6_TABLES) and present_v5 != set(LANE4A_V5_TABLES):
        raise TradeCompletionDurabilityRejected("PARTIAL_SCHEMA_REJECTED")
    if (
        present
        and present != set(LANE4A_TABLES)
        and present_v6 != set(LANE4A_V6_TABLES)
        and present_v5 != set(LANE4A_V5_TABLES)
        and present_v2 != set(LANE4A_V2_TABLES)
    ):
        raise TradeCompletionDurabilityRejected("PARTIAL_SCHEMA_REJECTED")
    _require_canonical_tables(connection)
    if present == set(LANE4A_TABLES) and fail_after is None:
        sql = SCHEMA_SQL.read_text(encoding="utf-8")
        for statement in _statements(sql):
            connection.execute(text(statement))
        return
    sql = SCHEMA_SQL.read_text(encoding="utf-8")
    statements = _statements(sql)
    for index, statement in enumerate(statements, start=1):
        connection.execute(text(statement))
        if fail_after is not None and index >= fail_after:
            raise TradeCompletionDurabilityRejected("INJECTED_MIGRATION_FAILURE")
    if _present_tables(connection, LANE4A_TABLES) != set(LANE4A_TABLES):
        raise TradeCompletionDurabilityRejected("PARTIAL_SCHEMA_REJECTED")


def apply_canonical_and_lane4a(connection: Connection) -> None:
    """Create revision-0004 tables, then Lane 4A additive tables.

    Disposable helper only. Not an Alembic upgrade and not operational authority.
    """

    if OPERATIONAL_MIGRATION_AUTHORITY:
        raise TradeCompletionDurabilityRejected("OPERATIONAL_MIGRATION_DENIED")
    apply_canonical_revisions(connection)
    apply_lane4a_schema(connection)


def upgrade_from_revision_0004(connection: Connection) -> None:
    """Upgrade a genuinely initialized revision-0004 disposable database."""

    _refuse_operational_database(connection)
    _require_canonical_tables(connection)
    version = _alembic_version(connection)
    if version not in {None, "0004_instruction_receipts"}:
        raise TradeCompletionDurabilityRejected("REVISION_INCOMPATIBLE")
    if version is None:
        _ensure_alembic_version(connection, "0004_instruction_receipts")
    apply_lane4a_schema(connection)


def grant_application_role(connection: Connection, role: str) -> None:
    """Grant least privilege on disposable tables. Does not touch operational roles."""

    if not role.isidentifier() or not role.startswith("lane4a_"):
        raise TradeCompletionDurabilityRejected("ROLE_REJECTED")
    connection.execute(text(f"GRANT USAGE ON SCHEMA public TO {role}"))
    connection.execute(text(f"REVOKE CREATE ON SCHEMA public FROM {role}"))
    for table in DISPOSABLE_TABLES:
        connection.execute(text(f"GRANT SELECT, INSERT, UPDATE ON TABLE {table} TO {role}"))
        connection.execute(text(f"REVOKE DELETE, TRUNCATE ON TABLE {table} FROM {role}"))
        connection.execute(text(f"REVOKE REFERENCES, TRIGGER ON TABLE {table} FROM {role}"))


def schema_inventory(connection: Connection) -> dict[str, object]:
    present_canonical = sorted(_present_tables(connection, CANONICAL_TABLES))
    present_lane4a = sorted(_present_tables(connection, LANE4A_TABLES))
    return {
        "alembic_version": _alembic_version(connection),
        "canonical_tables": present_canonical,
        "lane4a_tables": present_lane4a,
        "operational_migration_authority": OPERATIONAL_MIGRATION_AUTHORITY,
        "disposable_only": DISPOSABLE_ONLY,
    }


def _refuse_operational_database(connection: Connection) -> None:
    database = connection.execute(text("SELECT current_database()")).scalar()
    if str(database) in FORBIDDEN_DATABASES:
        raise TradeCompletionDurabilityRejected("OPERATIONAL_DATABASE_REJECTED")


def _require_canonical_tables(connection: Connection) -> None:
    if _present_tables(connection, CANONICAL_TABLES) != set(CANONICAL_TABLES):
        raise TradeCompletionDurabilityRejected("CANONICAL_SCHEMA_ABSENT")


def _present_tables(connection: Connection, tables: tuple[str, ...]) -> set[str]:
    found: set[str] = set()
    for table in tables:
        exists = connection.execute(text(f"SELECT to_regclass('public.{table}')")).scalar()
        if exists == table:
            found.add(table)
    return found


def _ensure_alembic_version(connection: Connection, revision: str) -> None:
    exists = connection.execute(text("SELECT to_regclass('public.alembic_version')")).scalar()
    if exists is None:
        connection.execute(
            text(
                "CREATE TABLE alembic_version ("
                "version_num VARCHAR(32) NOT NULL PRIMARY KEY)"
            )
        )
    current = _alembic_version(connection)
    if current is None:
        connection.execute(
            text("INSERT INTO alembic_version (version_num) VALUES (:revision)"),
            {"revision": revision},
        )
        return
    if current != revision:
        raise TradeCompletionDurabilityRejected("REVISION_INCOMPATIBLE")


def _alembic_version(connection: Connection) -> str | None:
    exists = connection.execute(text("SELECT to_regclass('public.alembic_version')")).scalar()
    if exists is None:
        return None
    value = connection.execute(text("SELECT version_num FROM alembic_version")).scalar()
    return None if value is None else str(value)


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
