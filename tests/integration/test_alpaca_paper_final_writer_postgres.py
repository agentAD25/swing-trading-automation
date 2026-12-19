"""Final PAPER writer consumer acceptance. Real PostgreSQL stays NOT_RUN.

These cases are the Lane 2 consumer sitting against the accepted PAPER writer.
They skip unless the existing M11 grant and receipt-test URL are present.
A URL alone is not authorization. This module does not open port 5432 and
does not certify swingtrade_app. Campaign-wide admission remains a Lane 4
contract requirement; a ninth campaign admission must fail closed.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import (
    IntegratedPaperLedger,
    ObservationSet,
    SessionFacts,
    approved_test_order,
    identities,
    recover_committed_lifecycle,
    run_lifecycle,
)
from swingtrade.execution_ledger import LedgerConflict
from tests.integration.alpaca_paper_attempt_postgres import live_requested, open_engine

_NOW = datetime(2026, 12, 21, 15, 0, tzinfo=UTC)
_NOT_RUN = (
    "NOT_RUN: final PAPER writer consumer acceptance requires "
    "SWINGTRADE_M11_POSTGRES_GRANT=1 and a receipt_test URL. "
    "A PostgreSQL URL alone is not authorization. "
    "REAL_POSTGRESQL_EXECUTION remains NOT_RUN."
)

pytestmark = pytest.mark.skipif(not live_requested(), reason=_NOT_RUN)


def _order(instruction_id: str) -> object:
    return approved_test_order(
        limit_price=Decimal("10"),
        campaign_id="camp",
        account_id="acct",
        session_id="sess",
        instruction_id=instruction_id,
    )


def test_final_writer_digest_and_independent_confirm() -> None:
    engine = open_engine()
    try:
        ledger = IntegratedPaperLedger()
        order = _order(f"direct_aapl_{uuid4().hex[:12]}")
        intent, _identity, _broker = identities(order, observed_at=_NOW)  # type: ignore[arg-type]
        with engine.connect() as writer:
            admission = ledger.record_intent(
                writer, intent, event_id=f"event_{uuid4().hex[:12]}", admission_ceiling=3
            )
            writer.commit()
        with engine.connect() as reader:
            confirmed = ledger.confirm(reader, intent.intent_id, admission.digest)
        assert confirmed.digest == admission.digest
        assert confirmed.intent_id == intent.intent_id
        assert confirmed.authorizes_submission is False
    finally:
        engine.dispose()


def test_final_writer_exclusive_attempt_and_submission_confirm() -> None:
    engine = open_engine()
    try:
        ledger = IntegratedPaperLedger()
        order = _order(f"direct_aapl_{uuid4().hex[:12]}")
        intent, identity, _broker = identities(order, observed_at=_NOW)  # type: ignore[arg-type]
        with engine.connect() as writer:
            admission = ledger.record_intent(
                writer, intent, event_id=f"admit_{uuid4().hex[:10]}", admission_ceiling=3
            )
            writer.commit()
        with engine.connect() as writer:
            claimed = ledger.claim_attempt(
                writer, intent.intent_id, event_id=f"claim_{identity[:10]}"
            )
            writer.commit()
        with engine.connect() as reader:
            recovered = recover_committed_lifecycle(
                ledger, reader, intent.intent_id, admission.digest
            )
        assert claimed.inserted is True
        assert recovered.attempt_state == "EXCLUSIVE"
        assert recovered.authorizes_submission is False
    finally:
        engine.dispose()


def test_final_writer_campaign_and_daily_limits() -> None:
    engine = open_engine()
    try:
        ledger = IntegratedPaperLedger()
        admitted = 0
        last_daily = ""
        for day, count in (
            (_NOW, 3),
            (datetime(2026, 12, 22, 15, 0, tzinfo=UTC), 3),
            (datetime(2026, 12, 23, 15, 0, tzinfo=UTC), 2),
        ):
            for index in range(count):
                order = _order(f"direct_aapl_d{day.day}_{index}_{uuid4().hex[:6]}")
                intent, _identity, _broker = identities(order, observed_at=day)  # type: ignore[arg-type]
                with engine.connect() as writer:
                    ledger.record_intent(
                        writer,
                        intent,
                        event_id=f"cap_{admitted:04d}_{uuid4().hex[:6]}",
                        admission_ceiling=3,
                    )
                    writer.commit()
                admitted += 1
                last_daily = intent.daily_risk_id
        assert admitted == 8
        ninth = identities(
            _order(f"direct_aapl_ninth_{uuid4().hex[:8]}"),  # type: ignore[arg-type]
            observed_at=datetime(2026, 12, 23, 15, 0, tzinfo=UTC),
        )[0]
        with engine.connect() as writer:
            with pytest.raises(LedgerConflict):
                ledger.record_intent(
                    writer,
                    ninth,
                    event_id=f"ninth_{uuid4().hex[:8]}",
                    admission_ceiling=3,
                )
                writer.commit()
        del last_daily
    finally:
        engine.dispose()


def test_final_writer_two_order_isolation() -> None:
    engine = open_engine()
    try:
        ledger = IntegratedPaperLedger()
        first, _a, _b = identities(
            _order(f"direct_aapl_a_{uuid4().hex[:8]}"),  # type: ignore[arg-type]
            observed_at=_NOW,
        )
        second, _c, _d = identities(
            _order(f"direct_aapl_b_{uuid4().hex[:8]}"),  # type: ignore[arg-type]
            observed_at=_NOW,
        )
        with engine.connect() as writer:
            left = ledger.record_intent(
                writer, first, event_id=f"iso_a_{uuid4().hex[:8]}", admission_ceiling=3
            )
            writer.commit()
        with engine.connect() as writer:
            right = ledger.record_intent(
                writer, second, event_id=f"iso_b_{uuid4().hex[:8]}", admission_ceiling=3
            )
            writer.commit()
        assert first.intent_id != second.intent_id
        assert left.digest != right.digest
        with engine.connect() as reader:
            with pytest.raises(LedgerConflict):
                ledger.confirm(reader, second.intent_id, left.digest)
    finally:
        engine.dispose()


def test_final_writer_rejection_correlation_and_fills() -> None:
    engine = open_engine()
    try:
        ledger = IntegratedPaperLedger()
        order = _order(f"direct_aapl_{uuid4().hex[:12]}")
        intent, identity, _broker = identities(order, observed_at=_NOW)  # type: ignore[arg-type]
        with engine.connect() as writer:
            admission = ledger.record_intent(
                writer, intent, event_id=f"fill_a_{uuid4().hex[:8]}", admission_ceiling=3
            )
            writer.commit()
        with engine.connect() as writer:
            ledger.claim_attempt(writer, intent.intent_id, event_id=f"fill_c_{identity[:8]}")
            writer.commit()
        with engine.connect() as writer:
            ledger.record_submission(
                writer, intent.intent_id, event_id=f"fill_s_{identity[:8]}"
            )
            writer.commit()
        with engine.connect() as writer:
            ledger.record_outcome(
                writer,
                intent.intent_id,
                "FILL",
                event_id=f"fill_p_{identity[:8]}",
                fill_quantity=Decimal("0.5"),
                broker_order_id="paper-partial",
                broker_status="partially_filled",
            )
            writer.commit()
        with engine.connect() as writer:
            ledger.record_outcome(
                writer,
                intent.intent_id,
                "FILL",
                event_id=f"fill_f_{identity[:8]}",
                fill_quantity=Decimal("1"),
                broker_order_id="paper-partial",
                broker_status="filled",
            )
            writer.commit()
        with engine.connect() as reader:
            recovered = recover_committed_lifecycle(
                ledger, reader, intent.intent_id, admission.digest
            )
        assert recovered.outcome == "FILL"
        assert str(recovered.fill_quantity) in {"1", "1.0"}
        assert recovered.broker_order_id == "paper-partial"
    finally:
        engine.dispose()


def test_final_writer_cross_day_recovery_and_unknown_commit() -> None:
    engine = open_engine()
    try:
        ledger = IntegratedPaperLedger()
        session = SessionFacts(
            attested=True,
            windows_identity_ok=True,
            signed_campaign_ok=True,
            started_at=_NOW,
            runtime_role_certified=True,
        )
        observed = ObservationSet(
            account_id="acct",
            clock_open=True,
            asset_tradable=True,
            position=Decimal("0"),
            open_orders=0,
            day_count=0,
            campaign_count=0,
            observed_at=_NOW,
        )
        order = _order(f"direct_aapl_{uuid4().hex[:12]}")

        def open_connection() -> object:
            connection = engine.connect()
            return connection

        def commit(connection: object) -> None:
            connection.commit()  # type: ignore[attr-defined]

        result = run_lifecycle(
            order,  # type: ignore[arg-type]
            session,
            observed,
            ledger,
            now=_NOW,
            open_writer=open_connection,
            open_reader=open_connection,
            commit=commit,
        )
        assert result.reason == "ORDER_DURABILITY_UNAVAILABLE"
        assert result.submit_calls == 0
        later = datetime(2026, 12, 22, 15, 0, tzinfo=UTC)
        intent, _identity, _broker = identities(order, observed_at=_NOW)  # type: ignore[arg-type]
        with engine.connect() as reader:
            recovered = recover_committed_lifecycle(
                ledger, reader, intent.intent_id, str(result.digest)
            )
        assert recovered.attempt_state == "EXCLUSIVE"
        replay = run_lifecycle(
            order,  # type: ignore[arg-type]
            session,
            ObservationSet(
                account_id="acct",
                clock_open=True,
                asset_tradable=True,
                position=Decimal("0"),
                open_orders=0,
                day_count=0,
                campaign_count=1,
                observed_at=later,
            ),
            ledger,
            now=later,
            open_writer=open_connection,
            open_reader=open_connection,
            commit=commit,
        )
        assert replay.reason == "ECONOMIC_REPLAY"
        assert replay.submit_calls == 0
    except GrantError as error:
        if error.reason == "WRITER_RECOVERY_UNAVAILABLE":
            raise
        raise
    finally:
        engine.dispose()
