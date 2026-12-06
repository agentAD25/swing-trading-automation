"""Opt-in PostgreSQL receipt durability. Import and collection do not connect.

Ordinary pytest skips every test in this module. A skipped test is
``POSTGRES_RECEIPT_STORE_DURABILITY_NOT_RUN``, not a pass. The tests connect
only when both attended decisions are present in the process environment and
``SWINGTRADE_TEST_POSTGRES_URL`` names the approved target. Those variables
are not committed.

The standing grant does not install revision 0004. This module does not run
Alembic, and it does not read ``instruction_receipts`` until the connected
database reports ``0004_instruction_receipts``. An administrator's
``pg_controldata`` reading does not satisfy ``pg_control_system()`` on the
migrator connection. If that function is denied, the attended run stops with
``pg_control_system_unavailable``.

Today's ``outbox_items`` table is still only ``intent_id``,
``idempotency_key``, and ``state``. A later revision would need
``client_order_identity``, ``environment``, ``account_namespace``,
``claim_token``, and ``recovery_state_check``. This file does not create that
revision and does not treat the pure recovery model as durable storage.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator, Mapping
from dataclasses import dataclass

import pytest
from sqlalchemy.engine import make_url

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
from swingtrade.instruction_receipt import (
    InstructionReceipt,
    ReceiptStoreUnavailable,
    project_receipt,
)
from swingtrade.postgres_receipt_store import PostgresReceiptStore

REAL_POSTGRESQL_EXECUTION = "NOT_RUN"
DURABILITY_CLASSIFICATION = "NOT_RUN"
STANDING_GRANT = "LANE1_POSTGRES_STANDING_RECEIPT_CLUSTER_AUTHORIZED"
REVISION_GRANT = "LANE1_POSTGRES_REVISION_0004_EXECUTION_AUTHORIZED"
REQUIRED_HOST = "127.0.0.1"
REQUIRED_PORT = 5433
REQUIRED_DATABASE = "swingtrade_receipt_test"
REQUIRED_ROLE = "swingtrade_migrator"
REQUIRED_SYSTEM_IDENTIFIER = 7707684291752896980
REQUIRED_REVISION = "0004_instruction_receipts"
IDENTITY_SQL = (
    "SELECT current_user, current_database(), inet_server_addr()::text, inet_server_port()"
)
SYSTEM_IDENTIFIER_SQL = "SELECT system_identifier FROM pg_control_system()"
OUTBOX_DURABILITY_SCHEMA_DELTA = (
    "client_order_identity",
    "environment",
    "account_namespace",
    "claim_token",
    "recovery_state_check",
)


def durability_authorized(environ: Mapping[str, str] | None = None) -> bool:
    """Return whether this process may open the approved cluster. No socket."""

    env = environ if environ is not None else os.environ
    if env.get("SWINGTRADE_POSTGRES_GRANT") != STANDING_GRANT:
        return False
    if env.get("SWINGTRADE_POSTGRES_0004_GRANT") != REVISION_GRANT:
        return False
    return _approved_target(env.get("SWINGTRADE_TEST_POSTGRES_URL"))


def _approved_target(url: object) -> bool:
    if type(url) is not str or url == "":
        return False
    try:
        parsed = make_url(url)
    except Exception:
        return False
    return (
        parsed.drivername == "postgresql+psycopg"
        and parsed.host == REQUIRED_HOST
        and parsed.port == REQUIRED_PORT
        and parsed.database == REQUIRED_DATABASE
        and parsed.username == REQUIRED_ROLE
        and type(parsed.password) is str
        and parsed.password != ""
        and len(parsed.query) == 0
    )


pytestmark = pytest.mark.skipif(
    not durability_authorized(),
    reason="POSTGRES_RECEIPT_STORE_DURABILITY_NOT_RUN",
)


@dataclass
class _Opened:
    engine: object
    connection: object
    password: str

    def __repr__(self) -> str:
        return "_Opened(redacted)"

    def assert_redacted(self, value: str) -> None:
        if self.password in value:
            pytest.fail("secret_in_output", pytrace=False)

    def close(self) -> None:
        close = getattr(self.connection, "close", None)
        dispose = getattr(self.engine, "dispose", None)
        if callable(close):
            close()
        if callable(dispose):
            dispose()


def _fail(code: str) -> None:
    pytest.fail(code, pytrace=False)


def _open() -> _Opened:
    from sqlalchemy import create_engine
    from sqlalchemy.pool import NullPool

    raw = os.environ.get("SWINGTRADE_TEST_POSTGRES_URL")
    if not _approved_target(raw):
        _fail("missing_target")
    assert type(raw) is str
    password = make_url(raw).password
    assert type(password) is str
    engine = create_engine(
        raw,
        poolclass=NullPool,
        echo=False,
        hide_parameters=True,
        connect_args={"connect_timeout": 5},
    )
    connection = engine.connect()
    opened = _Opened(engine, connection, password)
    try:
        _verify(connection)
    except Exception:
        opened.close()
        raise
    return opened


def _verify(connection: object) -> None:
    from sqlalchemy import text

    execute = getattr(connection, "execute", None)
    if not callable(execute):
        _fail("identity_check_failed")
    try:
        row = execute(text(IDENTITY_SQL)).one()
    except Exception:
        _fail("identity_check_failed")
    user, database, address, server_port = row
    address_text = str(address)
    if (
        user != REQUIRED_ROLE
        or database != REQUIRED_DATABASE
        or address_text not in {REQUIRED_HOST, f"{REQUIRED_HOST}/32"}
        or type(server_port) is not int
        or server_port != REQUIRED_PORT
    ):
        _fail("identity_check_failed")
    try:
        identifier = execute(text(SYSTEM_IDENTIFIER_SQL)).scalar_one()
    except Exception:
        _fail("pg_control_system_unavailable")
    if type(identifier) is not int or identifier != REQUIRED_SYSTEM_IDENTIFIER:
        _fail("wrong_system_identifier")
    revision: object = None
    try:
        regclass = execute(text("SELECT to_regclass('alembic_version')")).scalar_one()
        if regclass is not None:
            revision = execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    except Exception:
        _fail("REVISION_0004_NOT_INSTALLED")
    if revision != REQUIRED_REVISION:
        _fail("REVISION_0004_NOT_INSTALLED")
    commit = getattr(connection, "commit", None)
    if not callable(commit):
        _fail("identity_check_failed")
    commit()


def _receipt(message_id: str, payload: bytes) -> InstructionReceipt:
    digest = content_digest(payload)
    return project_receipt(
        ParseOutcome(
            disposition=Disposition.QUARANTINE,
            message_type=MessageType.UNKNOWN,
            reasons=(ReasonCode.MISSING_SIZING.value,),
            instructions=(),
            evidence=(FieldEvidence("marker", "SYNTHETIC"),),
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


def _message_id() -> str:
    return f"<d{uuid.uuid4().hex}@example.invalid>"


def _digest_of(connection: object, key: str) -> str | None:
    from sqlalchemy import text

    execute = getattr(connection, "execute", None)
    if not callable(execute):
        _fail("schema_mismatch")
    try:
        row = execute(
            text("SELECT content_digest FROM instruction_receipts WHERE receipt_key = :key"),
            {"key": key},
        ).one_or_none()
    except Exception:
        _fail("schema_mismatch")
    if row is None:
        return None
    value = row[0]
    if type(value) is not str:
        _fail("schema_mismatch")
    return value


def _admit(connection: object, receipt: InstructionReceipt) -> InstructionReceipt | None:
    begin = getattr(connection, "begin", None)
    if not callable(begin):
        _fail("transaction_failed")
    transaction = begin()
    try:
        outcome = PostgresReceiptStore(connection).compare_and_insert(
            receipt.receipt_key, receipt
        )
    except Exception:
        rollback = getattr(transaction, "rollback", None)
        if callable(rollback):
            rollback()
        raise
    commit = getattr(transaction, "commit", None)
    if not callable(commit):
        _fail("transaction_failed")
    commit()
    return outcome


@pytest.fixture
def opened() -> Iterator[_Opened]:
    value = _open()
    try:
        yield value
    finally:
        value.close()


def test_same_connection_identity_and_revision_0004(opened: _Opened) -> None:
    assert REAL_POSTGRESQL_EXECUTION == "NOT_RUN"
    assert DURABILITY_CLASSIFICATION == "NOT_RUN"
    _verify(opened.connection)


def test_commit_reconnect_replay_and_new_engine(opened: _Opened) -> None:
    receipt = _receipt(_message_id(), b"durability-replay")
    assert _admit(opened.connection, receipt) is None
    opened.close()
    again = _open()
    try:
        replay = _admit(again.connection, receipt)
        assert replay is not None
        assert replay.content_digest == receipt.content_digest
        assert _digest_of(again.connection, receipt.receipt_key) == receipt.content_digest
    finally:
        again.close()


def test_conflict_keeps_the_original_digest(opened: _Opened) -> None:
    message_id = _message_id()
    original = _receipt(message_id, b"durability-original")
    challenger = _receipt(message_id, b"durability-challenger")
    assert original.content_digest != challenger.content_digest
    assert _admit(opened.connection, original) is None
    stored = _admit(opened.connection, challenger)
    assert stored is not None
    assert stored.content_digest == original.content_digest
    assert _digest_of(opened.connection, message_id) == original.content_digest


def test_rollback_leaves_no_committed_row(opened: _Opened) -> None:
    receipt = _receipt(_message_id(), b"durability-rollback")
    transaction = opened.connection.begin()
    outcome = PostgresReceiptStore(opened.connection).compare_and_insert(
        receipt.receipt_key, receipt
    )
    assert outcome is None
    transaction.rollback()
    opened.close()
    again = _open()
    try:
        assert _digest_of(again.connection, receipt.receipt_key) is None
    finally:
        again.close()


def test_concurrent_first_writers_use_separate_connections(opened: _Opened) -> None:
    import threading
    from concurrent.futures import ThreadPoolExecutor

    receipt = _receipt(_message_id(), b"durability-concurrent")
    started = threading.Barrier(2, timeout=5)
    outcomes: list[object] = []

    def worker() -> None:
        started.wait(timeout=5)
        local = _open()
        try:
            outcomes.append(_admit(local.connection, receipt))
        finally:
            local.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(worker) for _ in range(2)]
        for future in futures:
            future.result(timeout=30)
    assert outcomes.count(None) == 1
    assert _digest_of(opened.connection, receipt.receipt_key) == receipt.content_digest


def test_dropped_commit_is_not_treated_as_durable(opened: _Opened) -> None:
    receipt = _receipt(_message_id(), b"durability-ambiguous")
    transaction = opened.connection.begin()
    assert (
        PostgresReceiptStore(opened.connection).compare_and_insert(
            receipt.receipt_key, receipt
        )
        is None
    )
    proxied = getattr(opened.connection, "connection", None)
    raw = getattr(proxied, "driver_connection", None)
    if raw is None:
        _fail("ambiguous_setup_failed")
    raw.close()
    try:
        transaction.commit()
    except Exception as exc:
        opened.assert_redacted(str(exc))
        opened.assert_redacted(repr(exc))
    opened.close()
    again = _open()
    try:
        found = _digest_of(again.connection, receipt.receipt_key)
        assert found in {None, receipt.content_digest}
    finally:
        again.close()


def test_closed_connection_error_is_sanitized(opened: _Opened) -> None:
    receipt = _receipt(_message_id(), b"durability-sanitized")
    opened.connection.close()
    with pytest.raises(ReceiptStoreUnavailable) as caught:
        PostgresReceiptStore(opened.connection).compare_and_insert(
            receipt.receipt_key, receipt
        )
    assert str(caught.value) == "RECEIPT_STORE_UNAVAILABLE"
    opened.assert_redacted(str(caught.value))
    opened.assert_redacted(repr(caught.value))
