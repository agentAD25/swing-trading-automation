"""Final PAPER writer consumer acceptance. Real PostgreSQL stays NOT_RUN.

These cases are the Lane 2 consumer sitting against the accepted PAPER writer.
They skip unless the distinct final-writer grant and receipt-test URL are
present. The M11 grant alone is not authorization. This module does not open
port 5432 and does not certify swingtrade_app. Campaign-wide admission remains
a Lane 4 contract requirement; a ninth campaign admission must fail closed.
"""

from __future__ import annotations

import os
import threading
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
from tests.integration.alpaca_paper_attempt_postgres import (
    URL_ENV,
    begin_read_committed,
    cleanup,
    open_engine,
    snapshot,
)

_NOW = datetime(2026, 12, 21, 15, 0, tzinfo=UTC)
FINAL_WRITER_GRANT_ENV = "SWINGTRADE_LANE2_FINAL_WRITER_POSTGRES_GRANT"
FINAL_WRITER_AUTHORIZATION = (
    "OPERATOR_LANE2_FINAL_PAPER_WRITER_CONSUMER_TEST_ONLY_AUTHORIZED"
)
_NOT_RUN = (
    "NOT_RUN: final PAPER writer consumer acceptance requires "
    "SWINGTRADE_LANE2_FINAL_WRITER_POSTGRES_GRANT=1 and a receipt_test URL. "
    "SWINGTRADE_M11_POSTGRES_GRANT=1 is not sufficient. "
    "A PostgreSQL URL alone is not authorization. "
    "REAL_POSTGRESQL_EXECUTION remains NOT_RUN."
)


def final_writer_live_requested() -> bool:
    """True only for the distinct final-writer grant plus a URL."""

    return os.environ.get(FINAL_WRITER_GRANT_ENV) == "1" and bool(os.environ.get(URL_ENV))


pytestmark = pytest.mark.skipif(not final_writer_live_requested(), reason=_NOT_RUN)


def _order(instruction_id: str) -> object:
    return approved_test_order(
        limit_price=Decimal("10"),
        campaign_id="camp",
        account_id="acct",
        session_id="sess",
        instruction_id=instruction_id,
    )


def _open(engine: object) -> object:
    connection = engine.connect()  # type: ignore[attr-defined]
    begin_read_committed(connection)
    return connection


def test_final_writer_digest_and_independent_confirm() -> None:
    engine = open_engine()
    created: list[str] = []
    before = snapshot(engine)
    try:
        ledger = IntegratedPaperLedger()
        order = _order(f"direct_aapl_{uuid4().hex[:12]}")
        intent, _identity, _broker = identities(order, observed_at=_NOW)  # type: ignore[arg-type]
        created.append(intent.intent_id)
        writer = _open(engine)
        try:
            admission = ledger.record_intent(
                writer, intent, event_id=f"event_{uuid4().hex[:12]}", admission_ceiling=3
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        reader = _open(engine)
        try:
            confirmed = ledger.confirm(reader, intent.intent_id, admission.digest)
        finally:
            reader.close()  # type: ignore[attr-defined]
        assert confirmed.digest == admission.digest
        assert confirmed.intent_id == intent.intent_id
        assert confirmed.authorizes_submission is False
    finally:
        cleanup(engine, created)
        after = snapshot(engine)
        engine.dispose()
        assert after["intent_ids"] == before["intent_ids"]


def test_final_writer_exclusive_attempt_and_submission_confirm() -> None:
    engine = open_engine()
    created: list[str] = []
    try:
        ledger = IntegratedPaperLedger()
        order = _order(f"direct_aapl_{uuid4().hex[:12]}")
        intent, identity, _broker = identities(order, observed_at=_NOW)  # type: ignore[arg-type]
        created.append(intent.intent_id)
        writer = _open(engine)
        try:
            admission = ledger.record_intent(
                writer, intent, event_id=f"admit_{uuid4().hex[:10]}", admission_ceiling=3
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        writer = _open(engine)
        try:
            claimed = ledger.claim_attempt(
                writer, intent.intent_id, event_id=f"claim_{identity[:10]}"
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        reader = _open(engine)
        try:
            recovered = recover_committed_lifecycle(
                ledger, reader, intent.intent_id, admission.digest
            )
        finally:
            reader.close()  # type: ignore[attr-defined]
        assert claimed.inserted is True
        assert recovered.attempt_state == "EXCLUSIVE"
        assert recovered.authorizes_submission is False
    finally:
        cleanup(engine, created)
        engine.dispose()


def test_final_writer_campaign_and_daily_limits() -> None:
    engine = open_engine()
    created: list[str] = []
    try:
        ledger = IntegratedPaperLedger()
        admitted = 0
        for day, count in (
            (_NOW, 3),
            (datetime(2026, 12, 22, 15, 0, tzinfo=UTC), 3),
            (datetime(2026, 12, 23, 15, 0, tzinfo=UTC), 2),
        ):
            for index in range(count):
                order = _order(f"direct_aapl_d{day.day}_{index}_{uuid4().hex[:6]}")
                intent, _identity, _broker = identities(order, observed_at=day)  # type: ignore[arg-type]
                created.append(intent.intent_id)
                writer = _open(engine)
                try:
                    ledger.record_intent(
                        writer,
                        intent,
                        event_id=f"cap_{admitted:04d}_{uuid4().hex[:6]}",
                        admission_ceiling=3,
                    )
                    writer.commit()  # type: ignore[attr-defined]
                finally:
                    writer.close()  # type: ignore[attr-defined]
                admitted += 1
        assert admitted == 8
        ninth = identities(
            _order(f"direct_aapl_ninth_{uuid4().hex[:8]}"),  # type: ignore[arg-type]
            observed_at=datetime(2026, 12, 23, 15, 0, tzinfo=UTC),
        )[0]
        created.append(ninth.intent_id)
        writer = _open(engine)
        try:
            with pytest.raises(LedgerConflict):
                ledger.record_intent(
                    writer,
                    ninth,
                    event_id=f"ninth_{uuid4().hex[:8]}",
                    admission_ceiling=3,
                )
                writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
    finally:
        cleanup(engine, created)
        engine.dispose()


def test_final_writer_replay_at_capacity_and_concurrent_eighth() -> None:
    engine = open_engine()
    created: list[str] = []
    try:
        ledger = IntegratedPaperLedger()
        first_order = _order(f"direct_aapl_replay_{uuid4().hex[:8]}")
        first, _identity, _broker = identities(first_order, observed_at=_NOW)  # type: ignore[arg-type]
        created.append(first.intent_id)
        writer = _open(engine)
        try:
            admitted = ledger.record_intent(
                writer, first, event_id=f"rep_{uuid4().hex[:8]}", admission_ceiling=3
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        writer = _open(engine)
        try:
            replayed = ledger.record_intent(
                writer, first, event_id=f"rep2_{uuid4().hex[:8]}", admission_ceiling=3
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        assert admitted.inserted is True
        assert replayed.inserted is False
        seeded = 1
        for day, count in (
            (_NOW, 2),
            (datetime(2026, 12, 22, 15, 0, tzinfo=UTC), 3),
            (datetime(2026, 12, 23, 15, 0, tzinfo=UTC), 1),
        ):
            for index in range(count):
                intent, _a, _b = identities(
                    _order(f"direct_aapl_seed_{day.day}_{index}_{uuid4().hex[:6]}"),  # type: ignore[arg-type]
                    observed_at=day,
                )
                created.append(intent.intent_id)
                writer = _open(engine)
                try:
                    ledger.record_intent(
                        writer,
                        intent,
                        event_id=f"seed_{seeded:04d}_{uuid4().hex[:6]}",
                        admission_ceiling=3,
                    )
                    writer.commit()  # type: ignore[attr-defined]
                finally:
                    writer.close()  # type: ignore[attr-defined]
                seeded += 1
        winners: list[str] = []
        errors: list[str] = []

        def compete(instruction_id: str) -> None:
            intent, _a, _b = identities(
                _order(instruction_id),  # type: ignore[arg-type]
                observed_at=datetime(2026, 12, 23, 15, 0, tzinfo=UTC),
            )
            created.append(intent.intent_id)
            connection = _open(engine)
            try:
                result = ledger.record_intent(
                    connection,
                    intent,
                    event_id=f"race_{uuid4().hex[:8]}",
                    admission_ceiling=3,
                )
                connection.commit()  # type: ignore[attr-defined]
                if result.inserted:
                    winners.append(instruction_id)
            except LedgerConflict:
                errors.append(instruction_id)
            finally:
                connection.close()  # type: ignore[attr-defined]

        threads = [
            threading.Thread(target=compete, args=(f"direct_aapl_race_{uuid4().hex[:8]}",)),
            threading.Thread(target=compete, args=(f"direct_aapl_race_{uuid4().hex[:8]}",)),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert len(winners) + len(errors) == 2
    finally:
        cleanup(engine, created)
        engine.dispose()


def test_final_writer_two_order_isolation() -> None:
    engine = open_engine()
    created: list[str] = []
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
        created.extend([first.intent_id, second.intent_id])
        writer = _open(engine)
        try:
            left = ledger.record_intent(
                writer, first, event_id=f"iso_a_{uuid4().hex[:8]}", admission_ceiling=3
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        writer = _open(engine)
        try:
            right = ledger.record_intent(
                writer, second, event_id=f"iso_b_{uuid4().hex[:8]}", admission_ceiling=3
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        assert first.intent_id != second.intent_id
        assert left.digest != right.digest
        reader = _open(engine)
        try:
            with pytest.raises(LedgerConflict):
                ledger.confirm(reader, second.intent_id, left.digest)
        finally:
            reader.close()  # type: ignore[attr-defined]
    finally:
        cleanup(engine, created)
        engine.dispose()


def test_final_writer_rejection_correlation_and_fills() -> None:
    engine = open_engine()
    created: list[str] = []
    try:
        ledger = IntegratedPaperLedger()
        order = _order(f"direct_aapl_{uuid4().hex[:12]}")
        intent, identity, _broker = identities(order, observed_at=_NOW)  # type: ignore[arg-type]
        created.append(intent.intent_id)
        writer = _open(engine)
        try:
            admission = ledger.record_intent(
                writer, intent, event_id=f"fill_a_{uuid4().hex[:8]}", admission_ceiling=3
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        writer = _open(engine)
        try:
            ledger.claim_attempt(writer, intent.intent_id, event_id=f"fill_c_{identity[:8]}")
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        writer = _open(engine)
        try:
            ledger.record_submission(
                writer, intent.intent_id, event_id=f"fill_s_{identity[:8]}"
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        writer = _open(engine)
        try:
            ledger.record_outcome(
                writer,
                intent.intent_id,
                "REJECTED",
                event_id=f"rej_{identity[:8]}",
                broker_order_id="paper-cancel",
                broker_status="canceled",
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        reader = _open(engine)
        try:
            rejected = recover_committed_lifecycle(
                ledger, reader, intent.intent_id, admission.digest
            )
        finally:
            reader.close()  # type: ignore[attr-defined]
        assert rejected.outcome == "REJECTED"
        fill_order = _order(f"direct_aapl_{uuid4().hex[:12]}")
        fill_intent, fill_identity, _fill_broker = identities(
            fill_order,  # type: ignore[arg-type]
            observed_at=_NOW,
        )
        created.append(fill_intent.intent_id)
        writer = _open(engine)
        try:
            fill_admission = ledger.record_intent(
                writer,
                fill_intent,
                event_id=f"fill2_{uuid4().hex[:8]}",
                admission_ceiling=3,
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        writer = _open(engine)
        try:
            ledger.claim_attempt(
                writer, fill_intent.intent_id, event_id=f"fc_{fill_identity[:8]}"
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        writer = _open(engine)
        try:
            ledger.record_submission(
                writer, fill_intent.intent_id, event_id=f"fs_{fill_identity[:8]}"
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        writer = _open(engine)
        try:
            ledger.record_outcome(
                writer,
                fill_intent.intent_id,
                "FILL",
                event_id=f"fp_{fill_identity[:8]}",
                fill_quantity=Decimal("0.5"),
                broker_order_id="paper-partial",
                broker_status="partially_filled",
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        writer = _open(engine)
        try:
            ledger.record_outcome(
                writer,
                fill_intent.intent_id,
                "FILL",
                event_id=f"ff_{fill_identity[:8]}",
                fill_quantity=Decimal("1"),
                broker_order_id="paper-partial",
                broker_status="filled",
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        reader = _open(engine)
        try:
            recovered = recover_committed_lifecycle(
                ledger, reader, fill_intent.intent_id, fill_admission.digest
            )
        finally:
            reader.close()  # type: ignore[attr-defined]
        assert recovered.outcome == "FILL"
        assert str(recovered.fill_quantity) in {"1", "1.0"}
        assert recovered.broker_order_id == "paper-partial"
    finally:
        cleanup(engine, created)
        engine.dispose()


def test_final_writer_cross_day_recovery_and_unknown_commit() -> None:
    engine = open_engine()
    created: list[str] = []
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
        intent, _identity, _broker = identities(order, observed_at=_NOW)  # type: ignore[arg-type]
        created.append(intent.intent_id)

        def open_connection() -> object:
            return _open(engine)

        def commit(connection: object) -> None:
            connection.commit()  # type: ignore[attr-defined]

        def close(connection: object) -> None:
            connection.close()  # type: ignore[attr-defined]

        result = run_lifecycle(
            order,  # type: ignore[arg-type]
            session,
            observed,
            ledger,
            now=_NOW,
            open_writer=open_connection,
            open_reader=open_connection,
            commit=commit,
            close=close,
        )
        assert result.reason == "ORDER_DURABILITY_UNAVAILABLE"
        assert result.submit_calls == 0
        later = datetime(2026, 12, 22, 15, 0, tzinfo=UTC)
        reader = _open(engine)
        try:
            recovered = recover_committed_lifecycle(
                ledger, reader, intent.intent_id, str(result.digest)
            )
        finally:
            reader.close()  # type: ignore[attr-defined]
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
            close=close,
            prior_digest=str(result.digest),
        )
        assert replay.reason in {"ECONOMIC_REPLAY", "RESTART_ADMITTED_NO_RESUBMIT"}
        assert replay.submit_calls == 0
    except GrantError as error:
        if error.reason == "WRITER_RECOVERY_UNAVAILABLE":
            raise
        raise
    finally:
        cleanup(engine, created)
        engine.dispose()
