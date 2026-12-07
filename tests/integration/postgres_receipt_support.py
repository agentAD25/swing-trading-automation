"""Shared helpers for later real PostgreSQL receipt tests.

Importing this module does not open a socket. The tests stay skipped until an
authorized session sets the named grant and the isolated database URL.
"""

from __future__ import annotations

import os

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.engine.url import make_url
from sqlalchemy.pool import NullPool

from swingtrade.group4_email.contract import (
    EMAIL_RETENTION_POLICY,
    PARSER_VERSION,
    SCHEMA_VERSION,
    Disposition,
    FieldEvidence,
    MessageType,
    ParseOutcome,
    ParseProvenance,
    ProviderType,
    ReasonCode,
)
from swingtrade.group4_email.normalize import content_digest
from swingtrade.instruction_receipt import InstructionReceipt, project_receipt

SYSTEM_IDENTIFIER = "7707684291752896980"
GRANT = "SWINGTRADE_RECEIPT_POSTGRES_GRANT"
RESTART_GRANT = "SWINGTRADE_RECEIPT_RESTART_GRANT"
ROLE_GRANT = "SWINGTRADE_RECEIPT_ROLE_GRANT"
RESTRICTED_URL = "SWINGTRADE_TEST_POSTGRES_RESTRICTED_URL"
NOT_RUN = (
    "Real PostgreSQL receipt durability is NOT_RUN until "
    "SWINGTRADE_RECEIPT_POSTGRES_GRANT=1 and SWINGTRADE_TEST_POSTGRES_URL "
    "are set for the authorized isolated database"
)
RESTART_NOT_RUN = (
    "Attended PostgreSQL restart persistence is NOT_RUN until "
    "SWINGTRADE_RECEIPT_RESTART_GRANT=1. This test does not start a service"
)
ROLE_NOT_RUN = (
    "Restricted-role receipt enforcement is NOT_RUN until "
    "SWINGTRADE_RECEIPT_ROLE_GRANT=1 and "
    "SWINGTRADE_TEST_POSTGRES_RESTRICTED_URL are set"
)
PROHIBITED = (
    "RAW_MIME_BODY_TOKEN",
    "EXAMPLE_QUANTITY_77",
    "PRICE_51.0000",
    "ACCT-9",
    "signals@example.invalid",
)
COLUMNS = (
    "receipt_key",
    "content_digest",
    "disposition",
    "message_type",
    "reasons",
    "instruction_ids",
    "message_id",
    "provider_type",
    "parser_version",
    "schema_version",
    "retention_policy",
    "provider_message_ref",
    "source_timestamp",
)

DIGEST_A = content_digest(b"synthetic-receipt-a")
DIGEST_B = content_digest(b"synthetic-receipt-b")


def live_requested() -> bool:
    return os.getenv(GRANT) == "1" and bool(os.getenv("SWINGTRADE_TEST_POSTGRES_URL"))


def receipt(message_id: str, digest: str = DIGEST_A) -> InstructionReceipt:
    """Project one synthetic fixture receipt. Evidence tokens stay unstored."""

    instructions = ()
    return project_receipt(
        ParseOutcome(
            disposition=Disposition.QUARANTINE,
            message_type=MessageType.UNKNOWN,
            reasons=(ReasonCode.MISSING_SIZING.value,),
            instructions=instructions,
            evidence=(
                FieldEvidence("body", "RAW_MIME_BODY_TOKEN"),
                FieldEvidence("quantity", "EXAMPLE_QUANTITY_77"),
                FieldEvidence("price", "PRICE_51.0000"),
                FieldEvidence("account", "ACCT-9"),
            ),
            content_digest=digest,
            message_id=message_id,
            provenance=ParseProvenance(
                retention_policy=EMAIL_RETENTION_POLICY,
                provider_type=ProviderType.FIXTURE.value,
                provider_message_ref=message_id,
                raw_sha256=digest,
                parser_version=PARSER_VERSION,
                schema_version=SCHEMA_VERSION,
                source_timestamp="2024-01-01T00:00:00Z",
            ),
        )
    )


def open_engine() -> Engine:
    """Open the approved loopback target, or fail before any receipt write."""

    raw_url = os.environ["SWINGTRADE_TEST_POSTGRES_URL"]
    parsed = make_url(raw_url)
    if (
        parsed.drivername != "postgresql+psycopg"
        or parsed.host != "127.0.0.1"
        or parsed.port != 5433
        or parsed.database != "swingtrade_receipt_test"
        or parsed.username != "swingtrade_migrator"
    ):
        pytest.fail("receipt durability refused an unapproved PostgreSQL target")
    engine = create_engine(raw_url, poolclass=NullPool, echo=False)
    try:
        with engine.connect() as connection:
            identity = connection.execute(
                text(
                    "SELECT current_user, current_database(), "
                    "inet_server_addr()::text, inet_server_port(), "
                    "(SELECT system_identifier FROM pg_control_system())"
                )
            ).one()
            present = connection.execute(
                text("SELECT to_regclass('public.instruction_receipts')")
            ).scalar()
    except Exception:
        engine.dispose()
        raise
    if (
        identity[0] != "swingtrade_migrator"
        or identity[1] != "swingtrade_receipt_test"
        or identity[2] not in {"127.0.0.1", "127.0.0.1/32"}
        or identity[3] != 5433
        or str(identity[4]) != SYSTEM_IDENTIFIER
    ):
        engine.dispose()
        pytest.fail("receipt durability refused an unapproved PostgreSQL identity")
    if present is None:
        engine.dispose()
        pytest.skip("instruction_receipts is absent because revision 0004 has not been applied")
    return engine


def fetch_row(connection: Connection, key: str) -> dict[str, object] | None:
    row = (
        connection.execute(
            text(
                "SELECT receipt_key, content_digest, disposition, message_type, "
                "reasons, instruction_ids, message_id, provider_type, "
                "parser_version, schema_version, retention_policy, "
                "provider_message_ref, source_timestamp "
                "FROM instruction_receipts WHERE receipt_key = :key"
            ),
            {"key": key},
        )
        .mappings()
        .first()
    )
    if row is None:
        return None
    return dict(row)


def delete_key(engine: Engine, key: str) -> None:
    with engine.begin() as connection:
        connection.execute(
            text("DELETE FROM instruction_receipts WHERE receipt_key = :key"),
            {"key": key},
        )


def order_intent_count(connection: Connection) -> int:
    return int(connection.execute(text("SELECT count(*) FROM order_intents")).scalar())
