"""Accepted PostgreSQL writer historical recovery. Disposable cluster only."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from swingtrade.alpaca_paper_historical_recovery import recover_historical_instruction
from swingtrade.alpaca_paper_lifecycle import (
    IntegratedPaperLedger,
    approved_test_order,
    identities,
)
from swingtrade.execution_ledger_paper import record_paper_outcome

DISPOSABLE_ENV = "SWINGTRADE_LANE2_DISPOSABLE_POSTGRES"
DISPOSABLE_PORT = 55433
DISPOSABLE_SID = "7721576227988603672"
OPERATIONAL_SID = "7707684291752896980"
_DAY1 = datetime(2026, 12, 23, 15, 0, tzinfo=UTC)
_DAY2 = datetime(2026, 12, 24, 15, 0, tzinfo=UTC)

pytestmark = pytest.mark.skipif(
    os.environ.get(DISPOSABLE_ENV) != "1",
    reason="NOT_RUN: disposable PostgreSQL historical recovery requires an explicit grant.",
)


def _engine():
    engine = create_engine(
        "postgresql+psycopg://postgres@127.0.0.1:55433/swingtrade_receipt_test",
        poolclass=NullPool,
    )
    with engine.connect() as connection:
        port = int(connection.execute(text("SELECT inet_server_port()")).scalar())
        sid = str(
            connection.execute(
                text("SELECT system_identifier FROM pg_control_system()")
            ).scalar()
        )
        database = str(connection.execute(text("SELECT current_database()")).scalar())
    if port != DISPOSABLE_PORT or sid != DISPOSABLE_SID or sid == OPERATIONAL_SID:
        engine.dispose()
        raise RuntimeError("operational PostgreSQL is refused")
    if database != "swingtrade_receipt_test":
        engine.dispose()
        raise RuntimeError("unexpected database")
    return engine


def _open(engine: object) -> object:
    connection = engine.connect()  # type: ignore[attr-defined]
    connection.begin()
    connection.execute(text("SET TRANSACTION ISOLATION LEVEL READ COMMITTED"))
    return connection


def test_postgres_next_day_recovery_uses_original_admission_digest() -> None:
    engine = _engine()
    created: list[str] = []
    campaign = f"camp{uuid4().hex[:8]}"
    account = f"acct{uuid4().hex[:8]}"
    instruction = f"direct_aapl_{uuid4().hex[:10]}"
    try:
        order = approved_test_order(
            limit_price=Decimal("342"),
            campaign_id=campaign,
            account_id=account,
            session_id="sess-day1",
            instruction_id=instruction,
        )
        intent, identity, _broker = identities(order, observed_at=_DAY1)
        created.append(intent.intent_id)
        ledger = IntegratedPaperLedger()
        writer = _open(engine)
        try:
            admission = ledger.record_intent(
                writer,
                intent,
                event_id=f"admit_{uuid4().hex[:12]}",
                admission_ceiling=3,
                campaign_ceiling=8,
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        writer = _open(engine)
        try:
            ledger.claim_attempt(writer, intent.intent_id, event_id=f"claim_{uuid4().hex[:12]}")
            ledger.record_submission(
                writer, intent.intent_id, event_id=f"submit_{uuid4().hex[:12]}"
            )
            record_paper_outcome(
                writer,
                intent.intent_id,
                "ACKNOWLEDGED",
                event_id=f"ack_{uuid4().hex[:12]}",
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        reader = _open(engine)
        try:
            recovered = recover_historical_instruction(
                ledger=ledger,
                connection=reader,
                instruction_id=instruction,
                campaign_id=campaign,
                account_id=account,
            )
            next_day, _nid, _nbroker = identities(
                approved_test_order(
                    limit_price=Decimal("342.41"),
                    campaign_id=campaign,
                    account_id=account,
                    session_id="sess-day2",
                    instruction_id=instruction,
                ),
                observed_at=_DAY2,
            )
        finally:
            reader.close()  # type: ignore[attr-defined]
        assert recovered.digest == admission.digest
        assert recovered.intent.limit_price == Decimal("342")
        assert recovered.intent.daily_risk_id == intent.daily_risk_id
        assert recovered.intent.daily_risk_id != next_day.daily_risk_id
        assert recovered.intent.intent_id == intent.intent_id
        assert identity
        assert str(getattr(recovered.recovered, "outcome", "")) == "ACKNOWLEDGED"
    finally:
        with engine.begin() as connection:
            for intent_id in created:
                connection.execute(
                    text("DELETE FROM domain_events WHERE aggregate_id = :intent_id"),
                    {"intent_id": intent_id},
                )
                connection.execute(
                    text("DELETE FROM outbox_items WHERE intent_id = :intent_id"),
                    {"intent_id": intent_id},
                )
                connection.execute(
                    text(
                        "DELETE FROM idempotency_records "
                        "WHERE canonical_result->>'intent_id' = :intent_id"
                    ),
                    {"intent_id": intent_id},
                )
                connection.execute(
                    text("DELETE FROM order_intents WHERE intent_id = :intent_id"),
                    {"intent_id": intent_id},
                )
        engine.dispose()
