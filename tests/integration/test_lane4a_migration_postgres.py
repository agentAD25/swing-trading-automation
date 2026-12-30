"""Disposable migration-readiness tests. Not operational migration authority."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine.url import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool

from swingtrade.lane4a.errors import TradeCompletionDurabilityRejected
from swingtrade.lane4a.install import (
    apply_canonical_and_lane4a,
    apply_canonical_revisions,
    apply_lane4a_schema,
    assert_disposable_client_url,
    grant_application_role,
    schema_inventory,
    upgrade_from_revision_0004,
)
from tests.integration.lane4a_postgres_support import disposable_url


def _admin_engine():
    url = make_url(disposable_url())
    admin = url.set(database="postgres")
    return create_engine(admin, poolclass=NullPool, future=True, isolation_level="AUTOCOMMIT")


def _fresh_database(name: str):
    admin = _admin_engine()
    with admin.connect() as connection:
        connection.execute(text(f"DROP DATABASE IF EXISTS {name}"))
        connection.execute(text(f"CREATE DATABASE {name}"))
    admin.dispose()
    url = make_url(disposable_url()).set(database=name)
    return create_engine(url, poolclass=NullPool, future=True)


def test_disposable_url_guard_refuses_operational_targets() -> None:
    with pytest.raises(TradeCompletionDurabilityRejected) as port:
        assert_disposable_client_url(
            "postgresql+psycopg://lane4a@127.0.0.1:5432/lane4a_disposable"
        )
    assert port.value.code == "DISPOSABLE_PORT_REJECTED"
    with pytest.raises(TradeCompletionDurabilityRejected) as named:
        assert_disposable_client_url(
            "postgresql+psycopg://lane4a@127.0.0.1:55434/swingtrade_receipt_test"
        )
    assert named.value.code == "DISPOSABLE_DATABASE_REJECTED"


def test_clean_install_and_repeated_application() -> None:
    engine = _fresh_database("lane4a_clean")
    try:
        with engine.begin() as connection:
            apply_canonical_and_lane4a(connection)
            first = schema_inventory(connection)
            apply_lane4a_schema(connection)
            second = schema_inventory(connection)
        assert first["alembic_version"] == "0004_instruction_receipts"
        assert first["lane4a_tables"] == second["lane4a_tables"]
        assert first["operational_migration_authority"] is False
        assert first["disposable_only"] is True
    finally:
        engine.dispose()


def test_upgrade_from_populated_revision_0004_preserves_canonical_rows() -> None:
    engine = _fresh_database("lane4a_upgrade")
    try:
        with engine.begin() as connection:
            apply_canonical_revisions(connection)
            connection.execute(
                text(
                    "INSERT INTO instruction_receipts ("
                    "receipt_key, content_digest, disposition, message_type, reasons, "
                    "instruction_ids, provider_type, parser_version, schema_version, "
                    "retention_policy) VALUES ("
                    "'receipt_keep_0001', :digest, 'ACCEPTED', 'TRADE_IDEA', "
                    "CAST(:reasons AS JSON), CAST(:ids AS JSON), 'fixture', 'v1', 'v1', "
                    "'retain')"
                ),
                {
                    "digest": "aa" * 32,
                    "reasons": json.dumps(["kept"]),
                    "ids": json.dumps(["idea_keep_0001"]),
                },
            )
            connection.execute(
                text(
                    "INSERT INTO order_intents ("
                    "idempotency_key, intent_id, input_digest, canonical_intent) "
                    "VALUES ('key_keep_0001', 'intent_keep_0001', :digest, CAST(:doc AS JSON))"
                ),
                {"digest": "bb" * 32, "doc": json.dumps({"kept": True})},
            )
            connection.execute(
                text(
                    "INSERT INTO domain_events ("
                    "event_id, aggregate_type, aggregate_id, aggregate_version, canonical_event) "
                    "VALUES ('event_keep_0001', 'paper_admission', 'intent_keep_0001', 1, "
                    "CAST(:doc AS JSON))"
                ),
                {"doc": json.dumps({"kept": True})},
            )
            connection.execute(
                text(
                    "INSERT INTO idempotency_records (key, input_digest, canonical_result) "
                    "VALUES ('idem_keep_0001', :digest, CAST(:doc AS JSON))"
                ),
                {"digest": "cc" * 32, "doc": json.dumps({"kept": True})},
            )
            connection.execute(
                text(
                    "INSERT INTO outbox_items (intent_id, idempotency_key, state) "
                    "VALUES ('intent_keep_0001', 'key_keep_0001', 'CREATED')"
                )
            )
            upgrade_from_revision_0004(connection)
            receipts = connection.execute(
                text("SELECT receipt_key FROM instruction_receipts")
            ).scalar()
            intents = connection.execute(text("SELECT intent_id FROM order_intents")).scalar()
            events = connection.execute(text("SELECT event_id FROM domain_events")).scalar()
            idem = connection.execute(text("SELECT key FROM idempotency_records")).scalar()
            outbox = connection.execute(text("SELECT state FROM outbox_items")).scalar()
            inventory = schema_inventory(connection)
        assert receipts == "receipt_keep_0001"
        assert intents == "intent_keep_0001"
        assert events == "event_keep_0001"
        assert idem == "idem_keep_0001"
        assert outbox == "CREATED"
        assert inventory["alembic_version"] == "0004_instruction_receipts"
        assert "lane4a_execution_handoffs" in inventory["lane4a_tables"]
        assert "lane4a_broker_order_accounting" in inventory["lane4a_tables"]
        assert "lane4a_exit_observations" in inventory["lane4a_tables"]
        assert "lane4a_accounting_discrepancies" in inventory["lane4a_tables"]
        assert "lane4a_native_oco_evidence" in inventory["lane4a_tables"]
        assert "lane4a_protected_lifecycles" in inventory["lane4a_tables"]
        assert "lane4a_fill_economics" in inventory["lane4a_tables"]
    finally:
        engine.dispose()


def test_partial_schema_and_injected_failure_fail_closed() -> None:
    engine = _fresh_database("lane4a_partial")
    try:
        with engine.begin() as connection:
            apply_canonical_revisions(connection)
            connection.execute(text("CREATE TABLE lane4a_trade_ideas (source_instruction_id TEXT)"))
        with engine.begin() as connection:
            with pytest.raises(TradeCompletionDurabilityRejected) as partial:
                apply_lane4a_schema(connection)
            assert partial.value.code == "PARTIAL_SCHEMA_REJECTED"
        engine.dispose()
        engine = _fresh_database("lane4a_inject")
        with engine.begin() as connection:
            apply_canonical_revisions(connection)
        connection = engine.connect()
        tx = connection.begin()
        with pytest.raises(TradeCompletionDurabilityRejected) as injected:
            apply_lane4a_schema(connection, fail_after=2)
        assert injected.value.code == "INJECTED_MIGRATION_FAILURE"
        tx.rollback()
        connection.close()
        with engine.connect() as reader:
            found = reader.execute(
                text("SELECT to_regclass('public.lane4a_approval_requests')")
            ).scalar()
            receipts = reader.execute(
                text("SELECT to_regclass('public.instruction_receipts')")
            ).scalar()
        assert found is None
        assert receipts == "instruction_receipts"
    finally:
        engine.dispose()


def test_application_role_has_no_ddl_or_delete() -> None:
    engine = _fresh_database("lane4a_roles")
    try:
        with engine.begin() as connection:
            apply_canonical_and_lane4a(connection)
            exists = connection.execute(
                text("SELECT 1 FROM pg_roles WHERE rolname = 'lane4a_app'")
            ).scalar()
            if exists is None:
                connection.execute(
                    text("CREATE ROLE lane4a_app LOGIN PASSWORD 'lane4a_disposable_only'")
                )
            grant_application_role(connection, "lane4a_app")
            connection.execute(text("GRANT CONNECT ON DATABASE lane4a_roles TO lane4a_app"))
        role_url = make_url(disposable_url()).set(
            database="lane4a_roles", username="lane4a_app", password="lane4a_disposable_only"
        )
        role_engine = create_engine(role_url, poolclass=NullPool, future=True)
        try:
            with role_engine.begin() as connection:
                connection.execute(text("SELECT count(*) FROM lane4a_approval_requests"))
                nested = connection.begin_nested()
                with pytest.raises(SQLAlchemyError):
                    connection.execute(text("DELETE FROM outbox_items"))
                nested.rollback()
        finally:
            role_engine.dispose()
    finally:
        engine.dispose()
