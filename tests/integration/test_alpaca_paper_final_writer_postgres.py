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

from swingtrade.alpaca_paper_dispatch import SyntheticPaperTransport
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
from tests.integration.lane2_acceptance_invocation import (
    acceptance_account_id,
    acceptance_campaign_id,
    acceptance_session_id,
)

_NOW = datetime(2026, 12, 21, 15, 0, tzinfo=UTC)
FINAL_WRITER_GRANT_ENV = "SWINGTRADE_LANE2_FINAL_WRITER_POSTGRES_GRANT"
FINAL_WRITER_AUTHORIZATION = "OPERATOR_LANE2_FINAL_PAPER_WRITER_CONSUMER_TEST_ONLY_AUTHORIZED"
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


def _order(
    instruction_id: str,
    *,
    campaign_id: str | None = None,
    account_id: str | None = None,
) -> object:
    return approved_test_order(
        limit_price=Decimal("10"),
        campaign_id=acceptance_campaign_id() if campaign_id is None else campaign_id,
        account_id=acceptance_account_id() if account_id is None else account_id,
        session_id=acceptance_session_id(),
        instruction_id=instruction_id,
    )


def _open(engine: object) -> object:
    connection = engine.connect()  # type: ignore[attr-defined]
    begin_read_committed(connection)
    return connection


def test_final_writer_identity_role_and_revision() -> None:
    engine = open_engine()
    before = snapshot(engine)
    try:
        assert before["revision"] == "0004_instruction_receipts"
    finally:
        after = snapshot(engine)
        engine.dispose()
        assert after["intent_ids"] == before["intent_ids"]
        assert after["counts"] == before["counts"]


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
                writer,
                intent,
                event_id=f"event_{uuid4().hex[:12]}",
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
                writer,
                intent,
                event_id=f"admit_{uuid4().hex[:10]}",
                admission_ceiling=3,
                campaign_ceiling=8,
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
                        campaign_ceiling=8,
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
                    campaign_ceiling=8,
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
                writer,
                first,
                event_id=f"rep_{uuid4().hex[:8]}",
                admission_ceiling=3,
                campaign_ceiling=8,
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        writer = _open(engine)
        try:
            replayed = ledger.record_intent(
                writer,
                first,
                event_id=f"rep2_{uuid4().hex[:8]}",
                admission_ceiling=3,
                campaign_ceiling=8,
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
                        campaign_ceiling=8,
                    )
                    writer.commit()  # type: ignore[attr-defined]
                finally:
                    writer.close()  # type: ignore[attr-defined]
                seeded += 1
        winners: list[str] = []
        errors: list[str] = []
        unexpected: list[str] = []
        lock = threading.Lock()

        def compete(instruction_id: str) -> None:
            intent, _a, _b = identities(
                _order(instruction_id),  # type: ignore[arg-type]
                observed_at=datetime(2026, 12, 23, 15, 0, tzinfo=UTC),
            )
            with lock:
                created.append(intent.intent_id)
            connection = _open(engine)
            try:
                result = ledger.record_intent(
                    connection,
                    intent,
                    event_id=f"race_{uuid4().hex[:8]}",
                    admission_ceiling=3,
                    campaign_ceiling=8,
                )
                connection.commit()  # type: ignore[attr-defined]
                if result.inserted:
                    with lock:
                        winners.append(instruction_id)
            except LedgerConflict:
                with lock:
                    errors.append(instruction_id)
            except Exception as error:
                with lock:
                    unexpected.append(type(error).__name__)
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
        assert unexpected == []
        assert len(winners) == 1
        assert len(errors) == 1
        replay_writer = _open(engine)
        try:
            capacity_replay = ledger.record_intent(
                replay_writer,
                first,
                event_id=f"rep3_{uuid4().hex[:8]}",
                admission_ceiling=3,
                campaign_ceiling=8,
            )
            replay_writer.commit()  # type: ignore[attr-defined]
        finally:
            replay_writer.close()  # type: ignore[attr-defined]
        assert capacity_replay.inserted is False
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
                writer,
                first,
                event_id=f"iso_a_{uuid4().hex[:8]}",
                admission_ceiling=3,
                campaign_ceiling=8,
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        writer = _open(engine)
        try:
            right = ledger.record_intent(
                writer,
                second,
                event_id=f"iso_b_{uuid4().hex[:8]}",
                admission_ceiling=3,
                campaign_ceiling=8,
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
                writer,
                intent,
                event_id=f"fill_a_{uuid4().hex[:8]}",
                admission_ceiling=3,
                campaign_ceiling=8,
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
            ledger.record_submission(writer, intent.intent_id, event_id=f"fill_s_{identity[:8]}")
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
                campaign_ceiling=8,
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        writer = _open(engine)
        try:
            ledger.claim_attempt(writer, fill_intent.intent_id, event_id=f"fc_{fill_identity[:8]}")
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


def test_final_writer_daily_ceiling_is_independent() -> None:
    engine = open_engine()
    created: list[str] = []
    try:
        ledger = IntegratedPaperLedger()
        for index in range(3):
            intent, _a, _b = identities(
                _order(f"direct_aapl_day_{index}_{uuid4().hex[:6]}"),  # type: ignore[arg-type]
                observed_at=_NOW,
            )
            created.append(intent.intent_id)
            writer = _open(engine)
            try:
                ledger.record_intent(
                    writer,
                    intent,
                    event_id=f"day_{index}_{uuid4().hex[:6]}",
                    admission_ceiling=3,
                    campaign_ceiling=8,
                )
                writer.commit()  # type: ignore[attr-defined]
            finally:
                writer.close()  # type: ignore[attr-defined]
        fourth = identities(
            _order(f"direct_aapl_day_fourth_{uuid4().hex[:6]}"),  # type: ignore[arg-type]
            observed_at=_NOW,
        )[0]
        created.append(fourth.intent_id)
        writer = _open(engine)
        try:
            with pytest.raises(LedgerConflict):
                ledger.record_intent(
                    writer,
                    fourth,
                    event_id=f"day4_{uuid4().hex[:6]}",
                    admission_ceiling=3,
                    campaign_ceiling=8,
                )
        finally:
            writer.close()  # type: ignore[attr-defined]
        next_day = identities(
            _order(f"direct_aapl_nextday_{uuid4().hex[:6]}"),  # type: ignore[arg-type]
            observed_at=datetime(2026, 12, 22, 15, 0, tzinfo=UTC),
        )[0]
        created.append(next_day.intent_id)
        writer = _open(engine)
        try:
            admitted = ledger.record_intent(
                writer,
                next_day,
                event_id=f"nextday_{uuid4().hex[:6]}",
                admission_ceiling=3,
                campaign_ceiling=8,
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        assert admitted.inserted is True
    finally:
        cleanup(engine, created)
        engine.dispose()


def test_final_writer_campaign_and_account_isolation() -> None:
    engine = open_engine()
    created: list[str] = []
    try:
        ledger = IntegratedPaperLedger()
        for index in range(3):
            intent, _a, _b = identities(
                _order(f"direct_aapl_iso_{index}_{uuid4().hex[:6]}"),  # type: ignore[arg-type]
                observed_at=_NOW,
            )
            created.append(intent.intent_id)
            writer = _open(engine)
            try:
                ledger.record_intent(
                    writer,
                    intent,
                    event_id=f"iso_{index}_{uuid4().hex[:6]}",
                    admission_ceiling=3,
                    campaign_ceiling=8,
                )
                writer.commit()  # type: ignore[attr-defined]
            finally:
                writer.close()  # type: ignore[attr-defined]
        other_campaign = identities(
            _order(
                f"direct_aapl_othercamp_{uuid4().hex[:6]}",
                campaign_id="camp_other",
            ),  # type: ignore[arg-type]
            observed_at=_NOW,
        )[0]
        created.append(other_campaign.intent_id)
        writer = _open(engine)
        try:
            isolated = ledger.record_intent(
                writer,
                other_campaign,
                event_id=f"ocamp_{uuid4().hex[:6]}",
                admission_ceiling=3,
                campaign_ceiling=8,
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        assert isolated.inserted is True
        other_account = identities(
            _order(
                f"direct_aapl_otheracct_{uuid4().hex[:6]}",
                account_id="acct_other",
            ),  # type: ignore[arg-type]
            observed_at=_NOW,
        )[0]
        created.append(other_account.intent_id)
        writer = _open(engine)
        try:
            isolated_account = ledger.record_intent(
                writer,
                other_account,
                event_id=f"oacct_{uuid4().hex[:6]}",
                admission_ceiling=3,
                campaign_ceiling=8,
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        assert isolated_account.inserted is True
        left, _b, _c = identities(
            _order(f"direct_aapl_acct_a_{uuid4().hex[:6]}", campaign_id="camp_acct"),  # type: ignore[arg-type]
            observed_at=_NOW,
        )
        right, _d, _e = identities(
            _order(
                f"direct_aapl_acct_b_{uuid4().hex[:6]}",
                campaign_id="camp_acct",
                account_id="acct_other",
            ),  # type: ignore[arg-type]
            observed_at=_NOW,
        )
        created.extend([left.intent_id, right.intent_id])
        writer = _open(engine)
        try:
            left_admission = ledger.record_intent(
                writer,
                left,
                event_id=f"acca_{uuid4().hex[:6]}",
                admission_ceiling=3,
                campaign_ceiling=8,
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        writer = _open(engine)
        try:
            right_admission = ledger.record_intent(
                writer,
                right,
                event_id=f"accb_{uuid4().hex[:6]}",
                admission_ceiling=3,
                campaign_ceiling=8,
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        assert left.intent_id != right.intent_id
        assert left_admission.digest != right_admission.digest
        reader = _open(engine)
        try:
            with pytest.raises(LedgerConflict):
                ledger.confirm(reader, right.intent_id, left_admission.digest)
        finally:
            reader.close()  # type: ignore[attr-defined]
    finally:
        cleanup(engine, created)
        engine.dispose()


def test_final_writer_cross_day_recovery_and_unknown_commit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("swingtrade.alpaca_paper_lifecycle.authorize_campaign", lambda: None)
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
            account_id=acceptance_account_id(),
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

        from swingtrade.alpaca_paper_grant import GrantError
        from swingtrade.alpaca_paper_lifecycle import writer_supports_campaign_ceiling

        if not writer_supports_campaign_ceiling():
            with pytest.raises(GrantError) as blocked:
                run_lifecycle(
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
            assert blocked.value.reason == "CAMPAIGN_ADMISSION_UNCERTIFIED"
            return

        def ack(request: dict[str, str]) -> dict[str, object]:
            return {
                "status": "accepted",
                "client_order_id": request["client_order_id"],
                "symbol": "AAPL",
                "id": "paper-final-writer-1",
                "filled_qty": "0",
            }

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
            synthetic=SyntheticPaperTransport(ack),
        )
        assert result.reason == "ACKNOWLEDGED"
        assert result.submit_calls == 1
        later = datetime(2026, 12, 22, 15, 0, tzinfo=UTC)
        reader = _open(engine)
        try:
            recovered = recover_committed_lifecycle(
                ledger, reader, intent.intent_id, str(result.digest)
            )
        finally:
            reader.close()  # type: ignore[attr-defined]
        assert recovered.attempt_state == "SUBMISSION_NOTED"
        with pytest.raises(GrantError) as expired:
            run_lifecycle(
                order,  # type: ignore[arg-type]
                session,
                ObservationSet(
                    account_id=acceptance_account_id(),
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
        assert expired.value.reason == "SESSION_EXPIRED"
        later_session = SessionFacts(
            attested=True,
            windows_identity_ok=True,
            signed_campaign_ok=True,
            started_at=later,
            runtime_role_certified=True,
        )
        replay = run_lifecycle(
            order,  # type: ignore[arg-type]
            later_session,
            ObservationSet(
                account_id=acceptance_account_id(),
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
        assert replay.reason in {
            "ECONOMIC_REPLAY",
            "RECONCILE_REQUIRED",
            "RESTART_ADMITTED_NO_RESUBMIT",
        }
        assert replay.submit_calls == 0
        writer = _open(engine)
        try:
            with pytest.raises(LedgerConflict):
                ledger.record_outcome(
                    writer,
                    intent.intent_id,
                    "UNKNOWN",
                    event_id=f"unk_{uuid4().hex[:8]}",
                )
        finally:
            writer.close()  # type: ignore[attr-defined]
        reader = _open(engine)
        try:
            still_acknowledged = recover_committed_lifecycle(
                ledger, reader, intent.intent_id, str(result.digest)
            )
        finally:
            reader.close()  # type: ignore[attr-defined]
        assert getattr(still_acknowledged, "outcome", None) == "ACKNOWLEDGED"
        unknown_order = _order(f"direct_aapl_{uuid4().hex[:12]}")
        unknown_intent, _unknown_identity, _unknown_broker = identities(
            unknown_order,  # type: ignore[arg-type]
            observed_at=later,
        )
        created.append(unknown_intent.intent_id)

        def unused_unknown(request: dict[str, str]) -> dict[str, object]:
            return {
                "status": "unknown",
                "client_order_id": request["client_order_id"],
                "symbol": "AAPL",
                "id": "paper-final-writer-unknown",
                "filled_qty": "0",
            }

        unknown_transport = SyntheticPaperTransport(unused_unknown, fault="timeout")
        unknown_result = run_lifecycle(
            unknown_order,  # type: ignore[arg-type]
            later_session,
            ObservationSet(
                account_id=acceptance_account_id(),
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
            synthetic=unknown_transport,
        )
        assert unknown_result.reason == "BROKER_OUTCOME_UNKNOWN"
        assert unknown_result.outcome == "UNKNOWN"
        assert unknown_result.submit_calls == 1
        assert len(unknown_transport.calls) == 1
        reader = _open(engine)
        try:
            recovered_unknown = recover_committed_lifecycle(
                ledger,
                reader,
                unknown_intent.intent_id,
                str(unknown_result.digest),
            )
        finally:
            reader.close()  # type: ignore[attr-defined]
        assert getattr(recovered_unknown, "outcome", None) == "UNKNOWN"
        unknown = run_lifecycle(
            unknown_order,  # type: ignore[arg-type]
            later_session,
            ObservationSet(
                account_id=acceptance_account_id(),
                clock_open=True,
                asset_tradable=True,
                position=Decimal("0"),
                open_orders=0,
                day_count=0,
                campaign_count=2,
                observed_at=later,
            ),
            ledger,
            now=later,
            open_writer=open_connection,
            open_reader=open_connection,
            commit=commit,
            close=close,
            prior_digest=str(unknown_result.digest),
        )
        assert unknown.reason == "RECONCILE_REQUIRED"
        assert unknown.submit_calls == 0
        assert len(unknown_transport.calls) == 1
    finally:
        cleanup(engine, created)
        engine.dispose()
