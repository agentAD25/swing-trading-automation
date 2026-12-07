"""Real PostgreSQL receipt durability, skipped unless a later grant is present.

These tests do not start PostgreSQL, run Alembic, or change roles. A skipped
result is NOT_RUN, not a durability pass. The caller owns each transaction.
"""

from __future__ import annotations

import ast
import json
import threading
from pathlib import Path

import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import SQLAlchemyError

from swingtrade.instruction_receipt import ReceiptStoreUnavailable
from swingtrade.postgres_receipt_store import PostgresReceiptStore
from tests.integration.postgres_receipt_support import (
    COLUMNS,
    DIGEST_A,
    DIGEST_B,
    NOT_RUN,
    PROHIBITED,
    delete_key,
    fetch_row,
    live_requested,
    open_engine,
    order_intent_count,
    receipt,
)

ROOT = Path(__file__).resolve().parents[2]
STORE = ROOT / "src" / "swingtrade" / "postgres_receipt_store.py"
MIGRATION = ROOT / "migrations" / "versions" / "0004_instruction_receipts.py"

live = pytest.mark.skipif(not live_requested(), reason=NOT_RUN)


def test_receipt_module_does_not_dispatch_a_broker() -> None:
    source = STORE.read_text(encoding="utf-8")
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Attribute) and node.attr in {"commit", "rollback"}:
            raise AssertionError(node.attr)
        if isinstance(node, ast.Name) and node.id in {"create_engine", "urlopen"}:
            raise AssertionError(node.id)
    for prohibited in ("psycopg.connect", "alpaca", "broker", "submit_order"):
        assert prohibited not in source
    migration = MIGRATION.read_text(encoding="utf-8").replace("\r\n", "\n")
    assert migration.count("op.create_table") == 1
    assert 'op.create_table(\n        "instruction_receipts"' in migration
    assert "op.alter_table" not in migration
    for deployed in (
        "domain_events",
        "idempotency_records",
        "outbox_items",
        "order_intents",
    ):
        assert deployed not in migration


@pytest.fixture
def database():
    engine = open_engine()
    keys: list[str] = []
    try:
        yield engine, keys
    finally:
        for key in keys:
            delete_key(engine, key)
        engine.dispose()


@live
def test_first_writer_commits_and_a_new_connection_sees_the_receipt(database) -> None:
    engine, keys = database
    stored = receipt("<first-writer@example.invalid>")
    keys.append(stored.receipt_key)
    with engine.connect() as connection:
        before = order_intent_count(connection)
        transaction = connection.begin()
        inserted = PostgresReceiptStore(connection).compare_and_insert(stored.receipt_key, stored)
        assert inserted is None
        transaction.commit()
        assert order_intent_count(connection) == before
    with engine.connect() as later:
        row = fetch_row(later, stored.receipt_key)
    assert row is not None
    assert row["content_digest"] == DIGEST_A
    assert row["receipt_key"] == stored.receipt_key


@live
def test_same_digest_replay_returns_the_original(database) -> None:
    engine, keys = database
    stored = receipt("<replay-receipt@example.invalid>")
    keys.append(stored.receipt_key)
    with engine.connect() as connection:
        transaction = connection.begin()
        store = PostgresReceiptStore(connection)
        assert store.compare_and_insert(stored.receipt_key, stored) is None
        replay = store.compare_and_insert(stored.receipt_key, stored)
        transaction.commit()
    assert replay is not None
    assert replay.content_digest == stored.content_digest
    with engine.connect() as later:
        assert fetch_row(later, stored.receipt_key)["content_digest"] == DIGEST_A


@live
def test_conflicting_digest_preserves_the_first_writer(database) -> None:
    engine, keys = database
    message_id = "<conflict-receipt@example.invalid>"
    first = receipt(message_id, DIGEST_A)
    second = receipt(message_id, DIGEST_B)
    keys.append(message_id)
    with engine.connect() as connection:
        transaction = connection.begin()
        store = PostgresReceiptStore(connection)
        assert store.compare_and_insert(message_id, first) is None
        transaction.commit()
    with engine.connect() as connection:
        transaction = connection.begin()
        existing = PostgresReceiptStore(connection).compare_and_insert(message_id, second)
        transaction.commit()
    assert existing is not None
    assert existing.content_digest == DIGEST_A
    with engine.connect() as later:
        assert fetch_row(later, message_id)["content_digest"] == DIGEST_A


@live
def test_concurrent_connections_cannot_create_competing_winners(database) -> None:
    engine, keys = database
    stored = receipt("<concurrent-receipt@example.invalid>")
    keys.append(stored.receipt_key)
    barrier = threading.Barrier(2)
    outcomes: list[object] = []
    errors: list[BaseException] = []

    def writer() -> None:
        try:
            with engine.connect() as connection:
                transaction = connection.begin()
                barrier.wait(timeout=5)
                outcome = PostgresReceiptStore(connection).compare_and_insert(
                    stored.receipt_key, stored
                )
                transaction.commit()
            outcomes.append(outcome)
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=writer) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert errors == []
    assert not any(thread.is_alive() for thread in threads)
    assert outcomes.count(None) == 1
    with engine.connect() as later:
        assert fetch_row(later, stored.receipt_key)["content_digest"] == DIGEST_A


@live
def test_explicit_rollback_removes_the_uncommitted_insert(database) -> None:
    engine, keys = database
    stored = receipt("<rollback-receipt@example.invalid>")
    keys.append(stored.receipt_key)
    with engine.connect() as connection:
        transaction = connection.begin()
        assert (
            PostgresReceiptStore(connection).compare_and_insert(stored.receipt_key, stored) is None
        )
        transaction.rollback()
    with engine.connect() as later:
        assert fetch_row(later, stored.receipt_key) is None


@live
def test_connection_loss_before_commit_is_not_durable_success(database) -> None:
    engine, keys = database
    stored = receipt("<lost-connection@example.invalid>")
    keys.append(stored.receipt_key)
    connection = engine.connect()
    try:
        transaction = connection.begin()
        inserted = PostgresReceiptStore(connection).compare_and_insert(stored.receipt_key, stored)
        assert inserted is None
        connection.invalidate()
        with pytest.raises(SQLAlchemyError):
            transaction.commit()
    finally:
        connection.close()
    with engine.connect() as later:
        assert fetch_row(later, stored.receipt_key) is None


@live
def test_ambiguous_commit_does_not_retry_and_a_later_read_reconciles(database) -> None:
    engine, keys = database
    stored = receipt("<ambiguous-commit@example.invalid>")
    keys.append(stored.receipt_key)
    calls = 0
    connection = engine.connect()
    try:
        transaction = connection.begin()
        calls += 1
        assert (
            PostgresReceiptStore(connection).compare_and_insert(stored.receipt_key, stored) is None
        )
        try:
            transaction.commit()
            raise RuntimeError("commit acknowledgement lost")
        except RuntimeError:
            pass
        assert calls == 1
    finally:
        connection.close()
    with engine.connect() as later:
        row = fetch_row(later, stored.receipt_key)
    assert row is not None
    assert row["content_digest"] == DIGEST_A


@live
def test_malformed_receipt_is_rejected_before_sql(database) -> None:
    engine, _keys = database
    executed = {"n": 0}

    def count(*_args: object, **_kwargs: object) -> None:
        executed["n"] += 1

    event.listen(engine, "before_cursor_execute", count)
    try:
        with engine.connect() as connection:
            store = PostgresReceiptStore(connection)
            with pytest.raises(ReceiptStoreUnavailable):
                store.compare_and_insert("not-a-fixture", receipt("<malformed@example.invalid>"))
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert executed["n"] == 0


@live
def test_stored_fields_match_the_permitted_projection(database) -> None:
    engine, keys = database
    stored = receipt("<projection-receipt@example.invalid>")
    keys.append(stored.receipt_key)
    with engine.connect() as connection:
        transaction = connection.begin()
        PostgresReceiptStore(connection).compare_and_insert(stored.receipt_key, stored)
        transaction.commit()
    with engine.connect() as later:
        columns = (
            later.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = 'public' "
                    "AND table_name = 'instruction_receipts' "
                    "ORDER BY ordinal_position"
                )
            )
            .scalars()
            .all()
        )
        row = fetch_row(later, stored.receipt_key)
    assert tuple(columns) == COLUMNS
    assert row is not None
    assert row["disposition"] == stored.disposition.value
    assert row["message_type"] == stored.message_type.value
    assert row["reasons"] == list(stored.reasons)
    assert row["instruction_ids"] == list(stored.instruction_ids)
    assert row["provider_type"] == stored.provider_type
    assert row["parser_version"] == stored.parser_version
    assert row["schema_version"] == stored.schema_version
    assert row["retention_policy"] == stored.retention_policy
    assert row["provider_message_ref"] == stored.provider_message_ref
    assert row["source_timestamp"] == stored.source_timestamp
    rendered = json.dumps(row, default=str)
    for token in PROHIBITED:
        assert token not in rendered
    for forbidden in ("body", "raw_body", "mime", "payload", "quantity", "price"):
        assert forbidden not in columns


@live
def test_database_failure_is_sanitized(database) -> None:
    engine, _keys = database
    stored = receipt("<sanitized-error@example.invalid>")
    connection = engine.connect()
    connection.close()
    with pytest.raises(ReceiptStoreUnavailable) as caught:
        PostgresReceiptStore(connection).compare_and_insert(stored.receipt_key, stored)
    assert str(caught.value) == "RECEIPT_STORE_UNAVAILABLE"
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None
