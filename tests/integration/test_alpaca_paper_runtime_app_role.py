"""Lane 2 runtime application-role sitting. Real PostgreSQL stays NOT_RUN.

The application role cannot DELETE. These cases skip unless the distinct
runtime grant is present. Migrator credentials are refused.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from decimal import Decimal
from urllib.parse import quote
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool

from swingtrade.alpaca_paper_lifecycle import (
    APPLICATION_DATABASE,
    APPLICATION_ROLE,
    CLUSTER_HOST,
    SCHEMA_REVISION,
    IntegratedPaperLedger,
    approved_test_order,
    identities,
)
from swingtrade.alpaca_paper_release_consume import (
    ReleaseBinding,
    confirm_release,
    consume_release,
)
from swingtrade.execution_ledger_paper import AUTHORIZED_ENVIRONMENT
from tests.integration.alpaca_paper_attempt_postgres import (
    active_port,
    active_system_identifier,
)
from tests.integration.lane2_acceptance_invocation import (
    acceptance_account_id,
    acceptance_campaign_id,
    acceptance_session_id,
)

GRANT_ENV = "SWINGTRADE_LANE2_RUNTIME_APP_ROLE_GRANT"
PASSWORD_ENV = "SWINGTRADE_LANE2_RUNTIME_APP_ROLE_PASSWORD"
_NOW = datetime(2026, 12, 21, 15, 0, tzinfo=UTC)
_NOT_RUN = (
    "NOT_RUN: runtime application-role acceptance requires "
    "SWINGTRADE_LANE2_RUNTIME_APP_ROLE_GRANT=1. "
    "Migrator credentials are not accepted. REAL_POSTGRESQL_EXECUTION remains NOT_RUN."
)


def runtime_app_live_requested() -> bool:
    return os.environ.get(GRANT_ENV) == "1" and bool(os.environ.get(PASSWORD_ENV))


pytestmark = pytest.mark.skipif(not runtime_app_live_requested(), reason=_NOT_RUN)


def runtime_connect_error(error: BaseException) -> str:
    """Classify a runtime connection failure without returning secrets."""

    del error
    return "RUNTIME_DATABASE_AUTHENTICATION_FAILED"


def preflight_runtime_authentication() -> None:
    """Open and close one application-role connection before the sitting."""

    engine = _engine()
    engine.dispose()


def _engine() -> Engine:
    password = os.environ.get(PASSWORD_ENV, "")
    if password == "":
        raise RuntimeError("APPLICATION_AUTHENTICATION_ABSENT")
    url = (
        f"postgresql+psycopg://{APPLICATION_ROLE}:{quote(password, safe='')}"
        f"@{CLUSTER_HOST}:{active_port()}/{APPLICATION_DATABASE}"
    )
    engine: Engine | None = None
    try:
        engine = create_engine(url, poolclass=NullPool)
        with engine.connect() as connection:
            identity = connection.execute(
                text(
                    "SELECT current_user, current_database(), "
                    "inet_server_port(), "
                    "(SELECT system_identifier FROM pg_control_system()), "
                    "(SELECT version_num FROM alembic_version)"
                )
            ).one()
    except Exception:
        if engine is not None:
            engine.dispose()
        raise RuntimeError("RUNTIME_DATABASE_AUTHENTICATION_FAILED") from None
    if (
        identity[0] != APPLICATION_ROLE
        or identity[1] != APPLICATION_DATABASE
        or identity[2] != active_port()
        or str(identity[3]) != active_system_identifier()
        or identity[4] != SCHEMA_REVISION
    ):
        engine.dispose()
        raise RuntimeError("RUNTIME_DATABASE_IDENTITY_MISMATCH")
    return engine


def _open(engine: Engine) -> object:
    connection = engine.connect()
    connection.begin()
    connection.execute(text("SET TRANSACTION ISOLATION LEVEL READ COMMITTED"))
    return connection


def test_runtime_app_identity_role_and_revision() -> None:
    engine = _engine()
    try:
        with engine.connect() as connection:
            user = connection.execute(text("SELECT current_user")).scalar()
            database = connection.execute(text("SELECT current_database()")).scalar()
        assert user == APPLICATION_ROLE
        assert database == APPLICATION_DATABASE
        assert user != "swingtrade_migrator"
    finally:
        engine.dispose()


def test_runtime_app_least_privilege_delete_denied() -> None:
    engine = _engine()
    connection = engine.connect()
    try:
        with pytest.raises(SQLAlchemyError):
            connection.execute(text("DELETE FROM idempotency_records WHERE false"))
            connection.commit()
    finally:
        connection.close()
        engine.dispose()


def test_runtime_app_writer_admission_and_independent_confirm() -> None:
    engine = _engine()
    ledger = IntegratedPaperLedger()
    order = approved_test_order(
        limit_price=Decimal("10"),
        campaign_id=acceptance_campaign_id(),
        account_id=acceptance_account_id(),
        session_id=acceptance_session_id(),
        instruction_id=f"app_{uuid4().hex[:12]}",
    )
    intent, _identity, _broker = identities(order, observed_at=_NOW)
    try:
        writer = _open(engine)
        try:
            admission = ledger.record_intent(
                writer,
                intent,
                event_id=f"admit_{uuid4().hex[:10]}",
                admission_ceiling=3,
                campaign_ceiling=8,
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        reader = _open(engine)
        try:
            confirmed = ledger.confirm(reader, intent.intent_id, admission.digest)
        finally:
            reader.close()  # type: ignore[attr-defined]
        assert confirmed.intent_id == intent.intent_id
        assert confirmed.authorizes_submission is False
    finally:
        engine.dispose()


def test_runtime_app_exclusive_attempt_and_recovery() -> None:
    engine = _engine()
    ledger = IntegratedPaperLedger()
    order = approved_test_order(
        limit_price=Decimal("10"),
        campaign_id=acceptance_campaign_id(),
        account_id=acceptance_account_id(),
        session_id=acceptance_session_id(),
        instruction_id=f"app_{uuid4().hex[:12]}",
    )
    intent, _identity, _broker = identities(order, observed_at=_NOW)
    try:
        writer = _open(engine)
        try:
            admission = ledger.record_intent(
                writer,
                intent,
                event_id=f"admit_{uuid4().hex[:10]}",
                admission_ceiling=3,
                campaign_ceiling=8,
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        claim = _open(engine)
        try:
            claimed = ledger.claim_attempt(
                claim, intent.intent_id, event_id=f"claim_{uuid4().hex[:10]}"
            )
            claim.commit()  # type: ignore[attr-defined]
        finally:
            claim.close()  # type: ignore[attr-defined]
        reader = _open(engine)
        try:
            recovered = ledger.recover(reader, intent.intent_id, admission.digest)
        finally:
            reader.close()  # type: ignore[attr-defined]
        assert claimed.inserted is True
        assert recovered.attempt_state == "EXCLUSIVE"
    finally:
        engine.dispose()


def test_runtime_app_release_consume_and_independent_confirm() -> None:
    engine = _engine()
    release_id = f"rel_{uuid4().hex[:12]}"
    binding = ReleaseBinding(
        release_id=release_id,
        environment=AUTHORIZED_ENVIRONMENT,
        account_namespace=acceptance_account_id(),
        campaign_id=acceptance_campaign_id(),
        instruction_id="direct_aapl_test_a",
        economic_digest="a" * 64,
        intent_id="intent1",
        client_order_id="client1",
        attempt_id="claim1",
    )
    try:
        writer = _open(engine)
        try:
            first = consume_release(writer, binding)
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        reader = _open(engine)
        try:
            confirmed = confirm_release(reader, binding)
            replay = consume_release(reader, binding)
        finally:
            reader.close()  # type: ignore[attr-defined]
        assert first.inserted is True
        assert confirmed == "RELEASE_CONSUMED"
        assert replay.reason == "OPERATIONAL_RELEASE_REPLAYED"
    finally:
        engine.dispose()


def test_runtime_app_submission_state_without_broker() -> None:
    engine = _engine()
    ledger = IntegratedPaperLedger()
    order = approved_test_order(
        limit_price=Decimal("10"),
        campaign_id=acceptance_campaign_id(),
        account_id=acceptance_account_id(),
        session_id=acceptance_session_id(),
        instruction_id=f"app_{uuid4().hex[:12]}",
    )
    intent, _identity, _broker = identities(order, observed_at=_NOW)
    try:
        writer = _open(engine)
        try:
            admission = ledger.record_intent(
                writer,
                intent,
                event_id=f"admit_{uuid4().hex[:10]}",
                admission_ceiling=3,
                campaign_ceiling=8,
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        claim = _open(engine)
        try:
            ledger.claim_attempt(claim, intent.intent_id, event_id=f"claim_{uuid4().hex[:10]}")
            claim.commit()  # type: ignore[attr-defined]
        finally:
            claim.close()  # type: ignore[attr-defined]
        submit = _open(engine)
        try:
            ledger.record_submission(
                submit, intent.intent_id, event_id=f"submit_{uuid4().hex[:10]}"
            )
            submit.commit()  # type: ignore[attr-defined]
        finally:
            submit.close()  # type: ignore[attr-defined]
        reader = _open(engine)
        try:
            recovered = ledger.recover(reader, intent.intent_id, admission.digest)
        finally:
            reader.close()  # type: ignore[attr-defined]
        assert recovered.attempt_state == "SUBMISSION_NOTED"
    finally:
        engine.dispose()


def test_runtime_app_prohibited_migrator_target_refused() -> None:
    assert APPLICATION_ROLE != "swingtrade_migrator"
    assert APPLICATION_DATABASE != "swingtrade_receipt_test"
    assert os.environ.get("SWINGTRADE_TEST_POSTGRES_URL", "") == ""
