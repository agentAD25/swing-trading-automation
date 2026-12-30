"""Mixed-history PAPER recovery on disposable PostgreSQL. Operational DB refused."""

from __future__ import annotations

import json
import os
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, insert, text
from sqlalchemy.pool import NullPool

from swingtrade.alpaca_paper_acceptance_cli import classify_operational_sitting
from swingtrade.alpaca_paper_close_only import recover_close_context, require_close_inventory
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_historical_recovery import (
    list_campaign_sell_recoveries,
    list_durable_admissions,
    list_unresolved_campaign_recoveries,
    load_durable_admission,
    recover_historical_admission,
    recover_historical_instruction,
)
from swingtrade.alpaca_paper_lifecycle import (
    ApprovedOrder,
    IntegratedPaperLedger,
    ObservationSet,
    approved_test_order,
    identities,
)
from swingtrade.alpaca_paper_release_consume import ReleaseBinding, consume_release
from swingtrade.domain import ExecutionMode, OrderIntent, Side
from swingtrade.execution_ledger_paper import AUTHORIZED_ENVIRONMENT, record_paper_outcome
from swingtrade.persistence import (
    OrderIntentRow,
    PostgresIntentRepository,
    canonical_dispatch_key,
)

DISPOSABLE_ENV = "SWINGTRADE_LANE2_DISPOSABLE_POSTGRES"
DISPOSABLE_PORT = 55433
DISPOSABLE_SID = "7721576227988603672"
OPERATIONAL_SID = "7707684291752896980"
_DAY0 = datetime(2026, 12, 22, 15, 0, tzinfo=UTC)
_DAY1 = datetime(2026, 12, 23, 15, 0, tzinfo=UTC)
_DAY2 = datetime(2026, 12, 24, 15, 0, tzinfo=UTC)
_DAY3 = datetime(2026, 12, 28, 15, 0, tzinfo=UTC)
_PARENT = "direct_aapl_replacement_01"
_CLOSE = "direct_aapl_close_28"

pytestmark = pytest.mark.skipif(
    os.environ.get(DISPOSABLE_ENV) != "1",
    reason="NOT_RUN: disposable PostgreSQL mixed-history recovery requires an explicit grant.",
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


def _cleanup(engine: object, intent_ids: list[str], extra_keys: list[str]) -> None:
    with engine.begin() as connection:  # type: ignore[attr-defined]
        for intent_id in intent_ids:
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
        for key in extra_keys:
            connection.execute(
                text("DELETE FROM idempotency_records WHERE key = :key"),
                {"key": key},
            )
            connection.execute(
                text("DELETE FROM order_intents WHERE idempotency_key = :key"),
                {"key": key},
            )


def _admit(
    engine: object,
    *,
    campaign: str,
    account: str,
    instruction: str,
    observed_at: datetime,
    limit_price: Decimal,
    side: str = "BUY",
    provenance_id: str = "direct_aapl",
    created: list[str],
) -> tuple[object, object]:
    if provenance_id != "direct_aapl":
        order = ApprovedOrder(
            symbol="AAPL",
            side=side,
            quantity=Decimal("1"),
            limit_price=limit_price,
            order_type="LIMIT",
            time_in_force="DAY",
            campaign_id=campaign,
            account_id=account,
            session_id="sess-" + observed_at.strftime("%Y%m%d"),
            host="paper-api.alpaca.markets",
            track="STATSEDGE",
            provenance_id=provenance_id,
            instruction_id=instruction,
        )
    else:
        order = approved_test_order(
            limit_price=limit_price,
            campaign_id=campaign,
            account_id=account,
            session_id="sess-" + observed_at.strftime("%Y%m%d"),
            instruction_id=instruction,
            side=side,
        )
    intent, _identity, _broker = identities(order, observed_at=observed_at)
    created.append(intent.intent_id)
    ledger = IntegratedPaperLedger()
    writer = _open(engine)
    try:
        ledger.record_intent(
            writer,
            intent,
            event_id=f"admit_{uuid4().hex[:12]}",
            admission_ceiling=3,
            campaign_ceiling=8,
        )
        writer.commit()  # type: ignore[attr-defined]
    finally:
        writer.close()  # type: ignore[attr-defined]
    return order, intent


def _progress(
    engine: object,
    intent_id: str,
    *,
    outcome: str,
    fill_quantity: Decimal | None = None,
) -> None:
    ledger = IntegratedPaperLedger()
    writer = _open(engine)
    try:
        ledger.claim_attempt(writer, intent_id, event_id=f"claim_{uuid4().hex[:12]}")
        ledger.record_submission(writer, intent_id, event_id=f"submit_{uuid4().hex[:12]}")
        record_paper_outcome(
            writer,
            intent_id,
            "ACKNOWLEDGED",
            event_id=f"ack_{uuid4().hex[:12]}",
        )
        if outcome == "FILL":
            record_paper_outcome(
                writer,
                intent_id,
                "FILL",
                event_id=f"fill_{uuid4().hex[:12]}",
                fill_quantity=fill_quantity or Decimal("1"),
            )
        writer.commit()  # type: ignore[attr-defined]
    finally:
        writer.close()  # type: ignore[attr-defined]


def _insert_preservation_stub(engine: object, created: list[str]) -> str:
    intent_id = f"intent_{uuid4().hex[:10]}_keep"
    writer = _open(engine)
    try:
        writer.execute(  # type: ignore[attr-defined]
            insert(OrderIntentRow).values(
                idempotency_key=f"keep_{uuid4().hex[:10]}_row",
                intent_id=intent_id,
                input_digest="ab" * 32,
                canonical_intent={"mode": "DRY_RUN"},
                canonical_observation={"mode": "DRY_RUN"},
            )
        )
        writer.commit()  # type: ignore[attr-defined]
    finally:
        writer.close()  # type: ignore[attr-defined]
    created.append(intent_id)
    return intent_id


def _insert_dry_run(engine: object, created: list[str]) -> str:
    intent_id = f"intent_dry_{uuid4().hex[:10]}"
    candidate = OrderIntent(
        intent_id=intent_id,
        run_id="run_keep",
        decision_id="dec_keep",
        instrument_id="ins_keep",
        side=Side.BUY,
        quantity=Decimal("1"),
        mode=ExecutionMode.DRY_RUN,
        idempotency_key="",
    )
    intent = replace(candidate, idempotency_key=canonical_dispatch_key(candidate))
    PostgresIntentRepository(engine).create_or_get(intent, effective_at=_DAY1)  # type: ignore[arg-type]
    created.append(intent_id)
    return intent_id


def _bind_consume(
    engine: object,
    *,
    order: object,
    intent: object,
    instruction_id: str,
    release_id: str,
) -> None:
    from swingtrade.alpaca_paper_lifecycle import economic_identity

    writer = _open(engine)
    try:
        consume_release(
            writer,
            ReleaseBinding(
                release_id=release_id,
                environment=AUTHORIZED_ENVIRONMENT,
                account_namespace=intent.account_namespace,  # type: ignore[attr-defined]
                campaign_id=intent.campaign_id,  # type: ignore[attr-defined]
                instruction_id=instruction_id,
                economic_digest=economic_identity(order),  # type: ignore[arg-type]
                intent_id=intent.intent_id,  # type: ignore[attr-defined]
                client_order_id=intent.client_order_id,  # type: ignore[attr-defined]
                attempt_id=f"claim_{uuid4().hex[:12]}",
            ),
        )
        writer.commit()  # type: ignore[attr-defined]
    finally:
        writer.close()  # type: ignore[attr-defined]


def test_mixed_history_listing_preserves_dry_run_and_recovers_paper() -> None:
    engine = _engine()
    created: list[str] = []
    campaign = f"camp{uuid4().hex[:8]}"
    account = f"acct{uuid4().hex[:8]}"
    other_campaign = f"camp{uuid4().hex[:8]}"
    other_account = f"acct{uuid4().hex[:8]}"
    try:
        dry_id = _insert_dry_run(engine, created)
        stub_id = _insert_preservation_stub(engine, created)
        parent_order, parent_intent = _admit(
            engine,
            campaign=campaign,
            account=account,
            instruction=_PARENT,
            observed_at=_DAY1,
            limit_price=Decimal("342"),
            created=created,
        )
        _progress(engine, parent_intent.intent_id, outcome="FILL")
        _admit(
            engine,
            campaign=campaign,
            account=account,
            instruction=f"direct_aapl_{uuid4().hex[:10]}",
            observed_at=_DAY2,
            limit_price=Decimal("340"),
            created=created,
        )
        stats_order, stats_intent = _admit(
            engine,
            campaign=campaign,
            account=account,
            instruction=f"statsedge_{uuid4().hex[:10]}",
            observed_at=_DAY2,
            limit_price=Decimal("10"),
            provenance_id="ab" * 32,
            created=created,
        )
        _bind_consume(
            engine,
            order=stats_order,
            intent=stats_intent,
            instruction_id=stats_order.instruction_id,
            release_id="c" * 64,
        )
        sell_done_order, sell_done = _admit(
            engine,
            campaign=campaign,
            account=account,
            instruction=f"direct_aapl_close_{uuid4().hex[:8]}",
            observed_at=_DAY2,
            limit_price=Decimal("343"),
            side="SELL",
            created=created,
        )
        _progress(engine, sell_done.intent_id, outcome="FILL")
        _bind_consume(
            engine,
            order=sell_done_order,
            intent=sell_done,
            instruction_id=sell_done_order.instruction_id,
            release_id="1" * 64,
        )
        _sell_partial_order, sell_partial = _admit(
            engine,
            campaign=campaign,
            account=account,
            instruction=f"direct_aapl_close_{uuid4().hex[:8]}",
            observed_at=_DAY3,
            limit_price=Decimal("343.1"),
            side="SELL",
            created=created,
        )
        _progress(
            engine,
            sell_partial.intent_id,
            outcome="FILL",
            fill_quantity=Decimal("0.5"),
        )
        _sell_open_order, sell_open = _admit(
            engine,
            campaign=campaign,
            account=account,
            instruction=f"direct_aapl_close_{uuid4().hex[:8]}",
            observed_at=_DAY3,
            limit_price=Decimal("343.2"),
            side="SELL",
            created=created,
        )
        _progress(engine, sell_open.intent_id, outcome="ACKNOWLEDGED")
        _unresolved_order, unresolved = _admit(
            engine,
            campaign=campaign,
            account=account,
            instruction=f"direct_aapl_{uuid4().hex[:10]}",
            observed_at=_DAY3,
            limit_price=Decimal("339"),
            created=created,
        )
        _progress(engine, unresolved.intent_id, outcome="ACKNOWLEDGED")
        _admit(
            engine,
            campaign=other_campaign,
            account=other_account,
            instruction=f"direct_aapl_{uuid4().hex[:10]}",
            observed_at=_DAY2,
            limit_price=Decimal("338"),
            created=created,
        )
        test_a_order, test_a_intent = _admit(
            engine,
            campaign=campaign,
            account=account,
            instruction="direct_aapl_test_a",
            observed_at=_DAY0,
            limit_price=Decimal("338"),
            created=created,
        )
        _bind_consume(
            engine,
            order=test_a_order,
            intent=test_a_intent,
            instruction_id="direct_aapl_test_a",
            release_id="d" * 64,
        )
        reader = _open(engine)
        ledger = IntegratedPaperLedger()
        try:
            listed = list_durable_admissions(reader, ledger=ledger)
            listed_ids = {str(row.get("intent_id")) for row in listed}
            assert dry_id not in listed_ids
            assert stub_id not in listed_ids
            assert parent_intent.intent_id in listed_ids
            recovered = recover_historical_instruction(
                ledger=ledger,
                connection=reader,
                instruction_id=_PARENT,
                campaign_id=campaign,
                account_id=account,
            )
            assert recovered.intent.limit_price == Decimal("342")
            assert str(getattr(recovered.recovered, "outcome", "")) == "FILL"
            with pytest.raises(GrantError) as dry_denied:
                load_durable_admission(reader, dry_id, ledger=ledger)
            assert dry_denied.value.reason == "HISTORICAL_IDENTITY_MALFORMED"
            with pytest.raises(GrantError) as stub_denied:
                load_durable_admission(reader, stub_id, ledger=ledger)
            assert stub_denied.value.reason == "HISTORICAL_IDENTITY_MALFORMED"
            with pytest.raises(GrantError) as test_a:
                recover_historical_instruction(
                    ledger=ledger,
                    connection=reader,
                    instruction_id="direct_aapl_test_a",
                    campaign_id=campaign,
                    account_id=account,
                )
            assert test_a.value.reason == "HISTORICAL_TEST_A_QUARANTINED"
            sells = list_campaign_sell_recoveries(
                ledger=ledger,
                connection=reader,
                campaign_id=campaign,
                account_id=account,
            )
            sell_ids = {item.instruction_id for item in sells}
            assert sell_done_order.instruction_id in sell_ids
            assert "direct_aapl_test_a" not in sell_ids
            unresolved_rows = list_unresolved_campaign_recoveries(
                ledger=ledger,
                connection=reader,
                campaign_id=campaign,
                account_id=account,
            )
            unresolved_ids = {item.intent.intent_id for item in unresolved_rows}
            assert unresolved.intent_id in unresolved_ids
            assert sell_open.intent_id in unresolved_ids
            close_order = approved_test_order(
                limit_price=Decimal("342.41"),
                campaign_id=campaign,
                account_id=account,
                session_id="sess-day2",
                instruction_id=_CLOSE,
                side="SELL",
            )
            context = recover_close_context(
                ledger=ledger,
                reader=reader,
                parent_order=parent_order,
                close_order=close_order,
                prior_close_orders=(),
                attended=True,
                amendment_ok=True,
                attended_grant_ok=True,
            )
            assert context.parent_outcome == "FILL"
            assert context.parent_fill_qty == Decimal("1")
            assert context.prior_close_fill_qty == Decimal("1.5")
            assert "ACKNOWLEDGED" in context.prior_close_outcomes
            with pytest.raises(GrantError) as pending:
                require_close_inventory(
                    sale_quantity=Decimal("1"),
                    observed_position=Decimal("1"),
                    open_orders=0,
                    context=context,
                )
            assert pending.value.reason in {"PENDING_CLOSE", "ZERO_CAMPAIGN_LONG"}
        finally:
            reader.close()  # type: ignore[attr-defined]
        remaining = _open(engine)
        try:
            payload = remaining.execute(  # type: ignore[attr-defined]
                text(
                    "SELECT canonical_intent->>'mode' FROM order_intents "
                    "WHERE intent_id = :intent_id"
                ),
                {"intent_id": dry_id},
            ).scalar()
            stub_payload = remaining.execute(  # type: ignore[attr-defined]
                text(
                    "SELECT canonical_intent FROM order_intents "
                    "WHERE intent_id = :intent_id"
                ),
                {"intent_id": stub_id},
            ).scalar()
            assert payload == "DRY_RUN"
            assert stub_payload == {"mode": "DRY_RUN"}
        finally:
            remaining.close()  # type: ignore[attr-defined]
    finally:
        _cleanup(engine, created, [])
        engine.dispose()


def test_malformed_paper_and_missing_admission_fail_closed() -> None:
    engine = _engine()
    created: list[str] = []
    extra: list[str] = []
    campaign = f"camp{uuid4().hex[:8]}"
    account = f"acct{uuid4().hex[:8]}"
    try:
        _insert_dry_run(engine, created)
        _order, intent = _admit(
            engine,
            campaign=campaign,
            account=account,
            instruction=f"direct_aapl_{uuid4().hex[:10]}",
            observed_at=_DAY2,
            limit_price=Decimal("342"),
            created=created,
        )
        malformed_id = f"intent_bad_{uuid4().hex[:10]}"
        malformed_key = f"v1:paper_admit:{malformed_id}:" + "11" * 32
        created.append(malformed_id)
        extra.append(malformed_key)
        writer = _open(engine)
        try:
            writer.execute(  # type: ignore[attr-defined]
                insert(OrderIntentRow).values(
                    idempotency_key=malformed_key,
                    intent_id=malformed_id,
                    input_digest="22" * 32,
                    canonical_intent={
                        "intent_id": malformed_id,
                        "mode": "PAPER",
                        "symbol": "AAPL",
                    },
                    canonical_observation={"mode": "PAPER", "state": "ADMITTED"},
                )
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        reader = _open(engine)
        ledger = IntegratedPaperLedger()
        try:
            with pytest.raises(GrantError) as malformed:
                list_durable_admissions(reader, ledger=ledger)
            assert malformed.value.reason in {
                "HISTORICAL_IDENTITY_MALFORMED",
                "COMMIT_UNCONFIRMED",
            }
        finally:
            reader.close()  # type: ignore[attr-defined]
        writer = _open(engine)
        try:
            writer.execute(  # type: ignore[attr-defined]
                text("DELETE FROM order_intents WHERE intent_id = :intent_id"),
                {"intent_id": malformed_id},
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        missing_id = f"intent_miss_{uuid4().hex[:10]}"
        missing_key = f"v1:paper_admit:{missing_id}:" + "33" * 32
        created.append(missing_id)
        extra.append(missing_key)
        writer = _open(engine)
        try:
            writer.execute(  # type: ignore[attr-defined]
                insert(OrderIntentRow).values(
                    idempotency_key=missing_key,
                    intent_id=missing_id,
                    input_digest="44" * 32,
                    canonical_intent={
                        "account_binding": "a" * 64,
                        "account_namespace": "acctns",
                        "admission_key": missing_key,
                        "campaign_binding": "b" * 64,
                        "campaign_id": "campns",
                        "client_order_id": "client_miss",
                        "correlation_id": "corr_miss",
                        "daily_risk_id": "day_miss",
                        "decision_id": "dec_miss",
                        "environment": AUTHORIZED_ENVIRONMENT,
                        "instrument_id": "ins_miss",
                        "intent_id": missing_id,
                        "limit_price": "342",
                        "mode": "PAPER",
                        "order_type": "limit",
                        "quantity": "1",
                        "session_id": "sess_miss",
                        "side": "BUY",
                        "source_fingerprint": "",
                        "symbol": "AAPL",
                        "time_in_force": "day",
                    },
                    canonical_observation={"mode": "PAPER", "state": "ADMITTED"},
                )
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        reader = _open(engine)
        try:
            with pytest.raises(GrantError) as missing:
                list_durable_admissions(reader, ledger=ledger)
            assert missing.value.reason == "COMMIT_UNCONFIRMED"
        finally:
            reader.close()  # type: ignore[attr-defined]
        writer = _open(engine)
        try:
            writer.execute(  # type: ignore[attr-defined]
                text("DELETE FROM order_intents WHERE intent_id = :intent_id"),
                {"intent_id": missing_id},
            )
            writer.execute(  # type: ignore[attr-defined]
                text(
                    "UPDATE order_intents SET input_digest = :digest "
                    "WHERE intent_id = :intent_id"
                ),
                {"digest": "55" * 32, "intent_id": intent.intent_id},
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        reader = _open(engine)
        try:
            with pytest.raises(GrantError) as digest:
                recover_historical_admission(
                    ledger=ledger,
                    connection=reader,
                    intent_id=intent.intent_id,
                    campaign_id=campaign,
                    account_id=account,
                )
            assert digest.value.reason == "HISTORICAL_DIGEST_MISMATCH"
        finally:
            reader.close()  # type: ignore[attr-defined]
    finally:
        _cleanup(engine, created, extra)
        engine.dispose()


def test_ambiguous_mode_and_conflicting_consume_fail_closed() -> None:
    engine = _engine()
    created: list[str] = []
    extra: list[str] = []
    campaign = f"camp{uuid4().hex[:8]}"
    account = f"acct{uuid4().hex[:8]}"
    try:
        order, intent = _admit(
            engine,
            campaign=campaign,
            account=account,
            instruction=f"direct_aapl_{uuid4().hex[:10]}",
            observed_at=_DAY2,
            limit_price=Decimal("342"),
            created=created,
        )
        ambiguous_id = f"intent_amb_{uuid4().hex[:10]}"
        ambiguous_key = f"v1:dispatch:{ambiguous_id}:" + "66" * 32
        created.append(ambiguous_id)
        extra.append(ambiguous_key)
        writer = _open(engine)
        try:
            writer.execute(  # type: ignore[attr-defined]
                insert(OrderIntentRow).values(
                    idempotency_key=ambiguous_key,
                    intent_id=ambiguous_id,
                    input_digest="77" * 32,
                    canonical_intent={
                        "decision_id": "dec_amb",
                        "idempotency_key": ambiguous_key,
                        "instrument_id": "ins_amb",
                        "intent_id": ambiguous_id,
                        "quantity": "1",
                        "run_id": "run_amb",
                        "side": "BUY",
                    },
                    canonical_observation=None,
                )
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        reader = _open(engine)
        ledger = IntegratedPaperLedger()
        try:
            with pytest.raises(GrantError) as ambiguous:
                list_durable_admissions(reader, ledger=ledger)
            assert ambiguous.value.reason == "HISTORICAL_IDENTITY_MALFORMED"
        finally:
            reader.close()  # type: ignore[attr-defined]
        writer = _open(engine)
        try:
            writer.execute(  # type: ignore[attr-defined]
                text("DELETE FROM order_intents WHERE intent_id = :intent_id"),
                {"intent_id": ambiguous_id},
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        _bind_consume(
            engine,
            order=order,
            intent=intent,
            instruction_id=order.instruction_id,
            release_id="e" * 64,
        )
        writer = _open(engine)
        try:
            consume_release(
                writer,
                ReleaseBinding(
                    release_id="f" * 64,
                    environment=AUTHORIZED_ENVIRONMENT,
                    account_namespace=intent.account_namespace,
                    campaign_id=intent.campaign_id,
                    instruction_id=order.instruction_id,
                    economic_digest="aa" * 32,
                    intent_id=intent.intent_id,
                    client_order_id=intent.client_order_id,
                    attempt_id=f"claim_{uuid4().hex[:12]}",
                ),
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        reader = _open(engine)
        try:
            with pytest.raises(GrantError) as conflict:
                recover_historical_instruction(
                    ledger=ledger,
                    connection=reader,
                    instruction_id=order.instruction_id,
                    campaign_id=campaign,
                    account_id=account,
                )
            assert conflict.value.reason == "RELEASE_STORE_CONFLICT"
        finally:
            reader.close()  # type: ignore[attr-defined]
    finally:
        _cleanup(engine, created, extra)
        engine.dispose()


def test_track_c_close_context_recovers_parent_across_mixed_history() -> None:
    engine = _engine()
    created: list[str] = []
    campaign = f"camp{uuid4().hex[:8]}"
    account = f"acct{uuid4().hex[:8]}"
    try:
        dry_id = _insert_dry_run(engine, created)
        _insert_preservation_stub(engine, created)
        parent_order, parent_intent = _admit(
            engine,
            campaign=campaign,
            account=account,
            instruction=_PARENT,
            observed_at=_DAY1,
            limit_price=Decimal("342"),
            created=created,
        )
        _progress(engine, parent_intent.intent_id, outcome="FILL")
        reader = _open(engine)
        ledger = IntegratedPaperLedger()
        try:
            close_order = approved_test_order(
                limit_price=Decimal("342.41"),
                campaign_id=campaign,
                account_id=account,
                session_id="sess-day2",
                instruction_id=_CLOSE,
                side="SELL",
            )
            context = recover_close_context(
                ledger=ledger,
                reader=reader,
                parent_order=parent_order,
                close_order=close_order,
                prior_close_orders=(),
                attended=True,
                amendment_ok=True,
                attended_grant_ok=True,
            )
            require_close_inventory(
                sale_quantity=Decimal("1"),
                observed_position=Decimal("1"),
                open_orders=0,
                context=context,
            )
            assert context.parent_instruction_id == _PARENT
            assert context.parent_fill_qty == Decimal("1")
            assert context.prior_close_fill_qty == Decimal("0")
            recovered = recover_historical_instruction(
                ledger=ledger,
                connection=reader,
                instruction_id=_PARENT,
                campaign_id=campaign,
                account_id=account,
            )
            next_day, _nid, _nbroker = identities(parent_order, observed_at=_DAY2)
            assert recovered.intent.daily_risk_id != next_day.daily_risk_id
            assert recovered.intent.limit_price == Decimal("342")
            listed = list_durable_admissions(reader, ledger=ledger)
            assert dry_id not in {str(row.get("intent_id")) for row in listed}
        finally:
            reader.close()  # type: ignore[attr-defined]
    finally:
        _cleanup(engine, created, [])
        engine.dispose()


def test_track_c_public_cli_recovers_mixed_history_and_submits_once(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    engine = _engine()
    created: list[str] = []
    campaign = f"camp{uuid4().hex[:8]}"
    account = f"acct{uuid4().hex[:8]}"
    now = datetime(2026, 12, 28, 15, 0, tzinfo=UTC)
    started = now - timedelta(minutes=10)
    calls: list[dict[str, str]] = []
    try:
        _insert_dry_run(engine, created)
        _insert_preservation_stub(engine, created)
        _parent_order, parent_intent = _admit(
            engine,
            campaign=campaign,
            account=account,
            instruction=_PARENT,
            observed_at=_DAY1,
            limit_price=Decimal("342"),
            created=created,
        )
        _progress(engine, parent_intent.intent_id, outcome="FILL")
        standing = tmp_path / "swing-trading" / "lane2-paper-standing"
        standing.mkdir(parents=True)
        (standing / "close-only-sell.json").write_text(
            json.dumps(
                {
                    "decision": "OPERATOR_LANE2_STANDING_CLOSE_ONLY_SELL_AMENDMENT_AUTHORIZED",
                    "close_only_sell": True,
                    "allow_short": False,
                    "unattended_sell": False,
                    "max_sell_qty": "1",
                    "host": "paper-api.alpaca.markets",
                    "instrument": "AAPL",
                    "live": "DENIED",
                    "revoked": False,
                    "expires_at": "2027-01-04T16:42:11Z",
                }
            ),
            encoding="utf-8",
        )
        (standing / "attended-close-only-sell.json").write_text(
            json.dumps(
                {
                    "decision": "OPERATOR_LANE2_ATTENDED_CLOSE_ONLY_SELL_AUTHORIZED",
                    "instruction_id": _CLOSE,
                    "parent_instruction_id": _PARENT,
                    "account_id": account,
                    "campaign_id": campaign,
                    "host": "paper-api.alpaca.markets",
                    "live": "DENIED",
                    "revoked": False,
                    "expires_at": "2027-01-04T16:42:11Z",
                }
            ),
            encoding="utf-8",
        )
        identity = {"commit": "a" * 40, "tree": "b" * 40, "status": "VERIFIED"}
        grant = type("G", (), {"grant_id": campaign, "account_id": account})()

        def _open_prod() -> object:
            return _open(engine)

        def _commit_prod(connection: object) -> None:
            connection.commit()  # type: ignore[attr-defined]

        def _close_prod(connection: object) -> None:
            connection.close()  # type: ignore[attr-defined]

        def _https(method: str, url: str, payload: bytes) -> dict[str, object]:
            assert method == "POST"
            assert url == "https://paper-api.alpaca.markets/v2/orders"
            body = json.loads(payload.decode("utf-8"))
            request = {str(key): str(value) for key, value in body.items()}
            calls.append(request)
            return {
                "status": "accepted",
                "client_order_id": request["client_order_id"],
                "symbol": "AAPL",
                "id": "paper-close-1",
                "filled_qty": "0",
            }

        observed = ObservationSet(
            account_id=account,
            clock_open=True,
            asset_tradable=True,
            position=Decimal("1"),
            open_orders=0,
            day_count=0,
            campaign_count=1,
            observed_at=now,
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_grant.program_data_directory", lambda: tmp_path
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_close_only.program_data_directory", lambda: tmp_path
        )
        for target in (
            "swingtrade.alpaca_paper_acceptance_cli.checkout_identity",
            "swingtrade.alpaca_paper_m13_acceptance.checkout_identity",
            "swingtrade.alpaca_paper_evidence.checkout_identity",
            "swingtrade.alpaca_paper_operational_release.checkout_identity",
        ):
            monkeypatch.setattr(target, lambda: identity)
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_acceptance_cli.authorize_campaign", lambda: grant
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_lifecycle.authorize_campaign", lambda: grant
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_campaign.authorize_campaign", lambda: grant
        )
        for target in (
            "swingtrade.alpaca_paper_acceptance_cli.operational_order_gate",
            "swingtrade.alpaca_paper_lifecycle.operational_order_gate",
            "swingtrade.alpaca_paper_dispatch.operational_order_gate",
        ):
            monkeypatch.setattr(target, lambda: None)
        for target in (
            "swingtrade.alpaca_paper_acceptance_cli.application_role_certified",
            "swingtrade.alpaca_paper_lifecycle.application_role_certified",
            "swingtrade.alpaca_paper_dispatch.application_role_certified",
        ):
            monkeypatch.setattr(target, lambda: True)
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_lifecycle.campaign_atomic_ceiling_certified",
            lambda: True,
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_acceptance_cli.campaign_atomic_ceiling_certified",
            lambda: True,
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_lifecycle.release_replay_certified", lambda: True
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_lifecycle.require_accepted_writer", lambda: None
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_lifecycle.require_certified_campaign_admission",
            lambda: None,
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_campaign._session_start", lambda _root: started
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_campaign.publication_root", lambda: tmp_path
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_operational_release.load_published_release",
            lambda: ({"instruction_id": _CLOSE, "side": "SELL"}, "a" * 64),
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_operational_observations.collect_operational_observations",
            lambda **_kwargs: observed,
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_acceptance_cli.production_admission_counts",
            lambda _order, _observed_at: (0, 1),
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_acceptance_cli.production_open_connection",
            _open_prod,
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_acceptance_cli.production_commit", _commit_prod
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_acceptance_cli.production_close", _close_prod
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_operational_release.verify_signed_operational_release",
            lambda *args, **kwargs: "OPERATIONAL_RELEASE_VERIFIED",
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_dispatch.paper_https_order_transport", _https
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_one_time_enrollment.broker_targets_present",
            lambda: True,
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_dispatch.require_production_dispatch_ready",
            lambda **_kwargs: None,
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_acceptance_cli.require_checkout_imports",
            lambda: None,
        )
        monkeypatch.setenv("LANE2_TRACK", "C")
        monkeypatch.setenv("LANE2_INSTRUCTION_ID", _CLOSE)
        monkeypatch.setenv("LANE2_PARENT_INSTRUCTION_ID", _PARENT)
        monkeypatch.setenv("LANE2_LIMIT_PRICE", "342.41")
        monkeypatch.setenv("LANE2_CAMPAIGN_ID", campaign)
        monkeypatch.setenv("LANE2_ACCOUNT_ID", account)
        monkeypatch.delenv("LANE2_OFFLINE_MATRIX", raising=False)
        code, lines = classify_operational_sitting(now=now)
        text = "\n".join(lines)
        assert "CLOSE_ONLY_TRACK=ATTENDED" in text
        assert "LIFECYCLE_ENTRY=invoke_operational_lifecycle" in text
        assert "LIFECYCLE=ACKNOWLEDGED" in text
        assert "SUBMIT_CALLS=1" in text
        assert code == 0
        assert len(calls) == 1
        assert calls[0]["side"] == "sell"
        replay, replay_lines = classify_operational_sitting(now=now)
        replay_text = "\n".join(replay_lines)
        assert "SUBMIT_CALLS=0" in replay_text
        assert replay != 0
        assert len(calls) == 1
        reader = _open(engine)
        try:
            listed = list_durable_admissions(reader, ledger=IntegratedPaperLedger())
            created.extend(
                str(row.get("intent_id"))
                for row in listed
                if str(row.get("intent_id")) not in created
            )
        finally:
            reader.close()  # type: ignore[attr-defined]
    finally:
        _cleanup(engine, created, [])
        engine.dispose()


def test_track_c_public_cli_market_close_recovers_mixed_history_and_submits_once(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    engine = _engine()
    created: list[str] = []
    campaign = f"camp{uuid4().hex[:8]}"
    account = f"acct{uuid4().hex[:8]}"
    now = datetime(2026, 12, 28, 15, 0, tzinfo=UTC)
    started = now - timedelta(minutes=10)
    calls: list[dict[str, str]] = []
    close_id = f"direct_aapl_close_{uuid4().hex[:8]}"
    try:
        _insert_dry_run(engine, created)
        _insert_preservation_stub(engine, created)
        _parent_order, parent_intent = _admit(
            engine,
            campaign=campaign,
            account=account,
            instruction=_PARENT,
            observed_at=_DAY1,
            limit_price=Decimal("342"),
            created=created,
        )
        _progress(engine, parent_intent.intent_id, outcome="FILL")
        standing = tmp_path / "swing-trading" / "lane2-paper-standing"
        standing.mkdir(parents=True)
        (standing / "close-only-sell.json").write_text(
            json.dumps(
                {
                    "decision": "OPERATOR_LANE2_STANDING_CLOSE_ONLY_SELL_AMENDMENT_AUTHORIZED",
                    "close_only_sell": True,
                    "allow_short": False,
                    "unattended_sell": False,
                    "attended_market_close": True,
                    "max_sell_qty": "1",
                    "host": "paper-api.alpaca.markets",
                    "instrument": "AAPL",
                    "live": "DENIED",
                    "revoked": False,
                    "expires_at": "2027-01-04T16:42:11Z",
                }
            ),
            encoding="utf-8",
        )
        (standing / "attended-close-only-sell.json").write_text(
            json.dumps(
                {
                    "decision": "OPERATOR_LANE2_ATTENDED_CLOSE_ONLY_SELL_AUTHORIZED",
                    "instruction_id": close_id,
                    "parent_instruction_id": _PARENT,
                    "account_id": account,
                    "campaign_id": campaign,
                    "host": "paper-api.alpaca.markets",
                    "live": "DENIED",
                    "revoked": False,
                    "order_type": "MARKET",
                    "expires_at": "2027-01-04T16:42:11Z",
                }
            ),
            encoding="utf-8",
        )
        identity = {"commit": "a" * 40, "tree": "b" * 40, "status": "VERIFIED"}
        grant = type("G", (), {"grant_id": campaign, "account_id": account})()

        def _open_prod() -> object:
            return _open(engine)

        def _commit_prod(connection: object) -> None:
            connection.commit()  # type: ignore[attr-defined]

        def _close_prod(connection: object) -> None:
            connection.close()  # type: ignore[attr-defined]

        def _https(method: str, url: str, payload: bytes) -> dict[str, object]:
            assert method == "POST"
            assert url == "https://paper-api.alpaca.markets/v2/orders"
            body = json.loads(payload.decode("utf-8"))
            assert body["extended_hours"] is False
            request = {str(key): str(value) for key, value in body.items()}
            calls.append(request)
            return {
                "status": "filled",
                "client_order_id": request["client_order_id"],
                "symbol": "AAPL",
                "id": "paper-close-market-1",
                "filled_qty": "1",
                "filled_avg_price": "341.90",
            }

        observed = ObservationSet(
            account_id=account,
            clock_open=True,
            asset_tradable=True,
            position=Decimal("1"),
            open_orders=0,
            day_count=0,
            campaign_count=1,
            observed_at=now,
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_grant.program_data_directory", lambda: tmp_path
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_close_only.program_data_directory", lambda: tmp_path
        )
        for target in (
            "swingtrade.alpaca_paper_acceptance_cli.checkout_identity",
            "swingtrade.alpaca_paper_m13_acceptance.checkout_identity",
            "swingtrade.alpaca_paper_evidence.checkout_identity",
            "swingtrade.alpaca_paper_operational_release.checkout_identity",
        ):
            monkeypatch.setattr(target, lambda: identity)
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_acceptance_cli.authorize_campaign", lambda: grant
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_lifecycle.authorize_campaign", lambda: grant
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_campaign.authorize_campaign", lambda: grant
        )
        for target in (
            "swingtrade.alpaca_paper_acceptance_cli.operational_order_gate",
            "swingtrade.alpaca_paper_lifecycle.operational_order_gate",
            "swingtrade.alpaca_paper_dispatch.operational_order_gate",
        ):
            monkeypatch.setattr(target, lambda: None)
        for target in (
            "swingtrade.alpaca_paper_acceptance_cli.application_role_certified",
            "swingtrade.alpaca_paper_lifecycle.application_role_certified",
            "swingtrade.alpaca_paper_dispatch.application_role_certified",
        ):
            monkeypatch.setattr(target, lambda: True)
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_lifecycle.campaign_atomic_ceiling_certified",
            lambda: True,
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_acceptance_cli.campaign_atomic_ceiling_certified",
            lambda: True,
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_lifecycle.release_replay_certified", lambda: True
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_lifecycle.require_accepted_writer", lambda: None
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_lifecycle.require_certified_campaign_admission",
            lambda: None,
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_campaign._session_start", lambda _root: started
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_campaign.publication_root", lambda: tmp_path
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_operational_release.load_published_release",
            lambda: ({"instruction_id": close_id, "side": "SELL"}, "a" * 64),
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_operational_observations.collect_operational_observations",
            lambda **_kwargs: observed,
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_acceptance_cli.production_admission_counts",
            lambda _order, _observed_at: (0, 1),
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_acceptance_cli.production_open_connection",
            _open_prod,
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_acceptance_cli.production_commit", _commit_prod
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_acceptance_cli.production_close", _close_prod
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_operational_release.verify_signed_operational_release",
            lambda *args, **kwargs: "OPERATIONAL_RELEASE_VERIFIED",
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_dispatch.paper_https_order_transport", _https
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_one_time_enrollment.broker_targets_present",
            lambda: True,
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_dispatch.require_production_dispatch_ready",
            lambda **_kwargs: None,
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_acceptance_cli.require_checkout_imports",
            lambda: None,
        )
        monkeypatch.setenv("LANE2_TRACK", "C")
        monkeypatch.setenv("LANE2_INSTRUCTION_ID", close_id)
        monkeypatch.setenv("LANE2_PARENT_INSTRUCTION_ID", _PARENT)
        monkeypatch.setenv("LANE2_ORDER_TYPE", "MARKET")
        monkeypatch.delenv("LANE2_LIMIT_PRICE", raising=False)
        monkeypatch.setenv("LANE2_CAMPAIGN_ID", campaign)
        monkeypatch.setenv("LANE2_ACCOUNT_ID", account)
        monkeypatch.delenv("LANE2_OFFLINE_MATRIX", raising=False)
        code, lines = classify_operational_sitting(now=now)
        text = "\n".join(lines)
        assert "CLOSE_ONLY_TRACK=ATTENDED" in text
        assert "LIFECYCLE=FILL" in text
        assert "SUBMIT_CALLS=1" in text
        assert code == 0
        assert len(calls) == 1
        assert calls[0]["type"] == "market"
        assert calls[0]["side"] == "sell"
        assert calls[0]["qty"] == "1"
        assert calls[0]["time_in_force"] == "day"
        assert "limit_price" not in calls[0]
        recovered = recover_historical_instruction(
            ledger=IntegratedPaperLedger(),
            connection=_open(engine),
            instruction_id=close_id,
            campaign_id=campaign,
            account_id=account,
        )
        assert recovered.intent.order_type == "market"
        assert recovered.intent.limit_price is None
        parent = recover_historical_instruction(
            ledger=IntegratedPaperLedger(),
            connection=_open(engine),
            instruction_id=_PARENT,
            campaign_id=campaign,
            account_id=account,
        )
        assert parent.intent.order_type == "limit"
        assert parent.intent.limit_price == Decimal("342")
        assert parent.intent.side == "BUY"
        replay, replay_lines = classify_operational_sitting(now=now)
        replay_text = "\n".join(replay_lines)
        assert "SUBMIT_CALLS=0" in replay_text
        assert replay != 0
        assert len(calls) == 1
        reader = _open(engine)
        try:
            listed = list_durable_admissions(reader, ledger=IntegratedPaperLedger())
            created.extend(
                str(row.get("intent_id"))
                for row in listed
                if str(row.get("intent_id")) not in created
            )
        finally:
            reader.close()  # type: ignore[attr-defined]
    finally:
        _cleanup(engine, created, [])
        engine.dispose()


def test_preservation_stub_listing_succeeds_and_direct_recovery_is_denied() -> None:
    engine = _engine()
    created: list[str] = []
    campaign = f"camp{uuid4().hex[:8]}"
    account = f"acct{uuid4().hex[:8]}"
    try:
        stub_id = _insert_preservation_stub(engine, created)
        _order, intent = _admit(
            engine,
            campaign=campaign,
            account=account,
            instruction=_PARENT,
            observed_at=_DAY1,
            limit_price=Decimal("342"),
            created=created,
        )
        _progress(engine, intent.intent_id, outcome="FILL")
        reader = _open(engine)
        ledger = IntegratedPaperLedger()
        try:
            listed = list_durable_admissions(reader, ledger=ledger)
            listed_ids = {str(row.get("intent_id")) for row in listed}
            assert stub_id not in listed_ids
            assert intent.intent_id in listed_ids
            with pytest.raises(GrantError) as denied:
                load_durable_admission(reader, stub_id, ledger=ledger)
            assert denied.value.reason == "HISTORICAL_IDENTITY_MALFORMED"
        finally:
            reader.close()  # type: ignore[attr-defined]
        remaining = _open(engine)
        try:
            payload = remaining.execute(  # type: ignore[attr-defined]
                text("SELECT canonical_intent FROM order_intents WHERE intent_id = :intent_id"),
                {"intent_id": stub_id},
            ).scalar()
            assert payload == {"mode": "DRY_RUN"}
        finally:
            remaining.close()  # type: ignore[attr-defined]
    finally:
        _cleanup(engine, created, [])
        engine.dispose()


def test_preservation_stub_with_economic_linkage_fails_closed() -> None:
    engine = _engine()
    created: list[str] = []
    extra: list[str] = []
    try:
        stub_id = _insert_preservation_stub(engine, created)
        consume_key = f"v1:paper_release_consume:{stub_id}:" + "88" * 32
        extra.append(consume_key)
        writer = _open(engine)
        try:
            writer.execute(  # type: ignore[attr-defined]
                text(
                    "INSERT INTO idempotency_records (key, input_digest, canonical_result) "
                    "VALUES (:key, :digest, CAST(:result AS json))"
                ),
                {
                    "key": consume_key,
                    "digest": "99" * 32,
                    "result": json.dumps(
                        {
                            "kind": "paper_release_consume",
                            "intent_id": stub_id,
                            "instruction_id": "direct_aapl_stub_link",
                            "release_id": "aa" * 32,
                        }
                    ),
                },
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        reader = _open(engine)
        try:
            with pytest.raises(GrantError) as linked:
                list_durable_admissions(reader, ledger=IntegratedPaperLedger())
            assert linked.value.reason == "HISTORICAL_IDENTITY_MALFORMED"
        finally:
            reader.close()  # type: ignore[attr-defined]
    finally:
        _cleanup(engine, created, extra)
        engine.dispose()


def test_older_paper_shape_and_preservation_stub_list_together() -> None:
    engine = _engine()
    created: list[str] = []
    extra: list[str] = []
    campaign = f"camp{uuid4().hex[:8]}"
    account = f"acct{uuid4().hex[:8]}"
    try:
        stub_id = _insert_preservation_stub(engine, created)
        _insert_dry_run(engine, created)
        _order, intent = _admit(
            engine,
            campaign=campaign,
            account=account,
            instruction=_PARENT,
            observed_at=_DAY1,
            limit_price=Decimal("342"),
            created=created,
        )
        _progress(engine, intent.intent_id, outcome="FILL")
        older_id = f"intent_old_{uuid4().hex[:10]}"
        older_key = f"v1:paper_admit:{older_id}:" + "66" * 32
        created.append(older_id)
        extra.append(older_key)
        older_intent = {
            "account_binding": "a" * 64,
            "account_namespace": "acctns",
            "admission_key": older_key,
            "campaign_binding": "b" * 64,
            "campaign_id": "campns",
            "client_order_id": "client_old",
            "correlation_id": "corr_old",
            "daily_risk_id": "day_old",
            "decision_id": "dec_old",
            "environment": AUTHORIZED_ENVIRONMENT,
            "instrument_id": "ins_old",
            "intent_id": older_id,
            "limit_price": "342",
            "mode": "PAPER",
            "quantity": "1",
            "session_id": "sess_old",
            "side": "BUY",
            "symbol": "AAPL",
        }
        older_admit = {
            "account_binding": "a" * 64,
            "account_namespace": "acctns",
            "admission_key": older_key,
            "attempt_state": "ADMITTED",
            "authorizes_submission": False,
            "binding_key": "v1:paper_client:old:" + "77" * 32,
            "campaign_binding": "b" * 64,
            "campaign_id": "campns",
            "client_order_id": "client_old",
            "correlation_id": "corr_old",
            "daily_risk_id": "day_old",
            "decision_id": "dec_old",
            "digest": "66" * 32,
            "environment": AUTHORIZED_ENVIRONMENT,
            "event_id": "evt_old",
            "fill_quantity": "",
            "idempotency_key": older_key,
            "instrument_id": "ins_old",
            "intent_id": older_id,
            "limit_price": "342",
            "mode": "PAPER",
            "outcome": "NONE",
            "quantity": "1",
            "session_id": "sess_old",
            "side": "BUY",
            "symbol": "AAPL",
        }
        writer = _open(engine)
        try:
            writer.execute(  # type: ignore[attr-defined]
                insert(OrderIntentRow).values(
                    idempotency_key=older_key,
                    intent_id=older_id,
                    input_digest="66" * 32,
                    canonical_intent=older_intent,
                    canonical_observation={"mode": "PAPER", "state": "ADMITTED"},
                )
            )
            writer.execute(  # type: ignore[attr-defined]
                text(
                    "INSERT INTO idempotency_records (key, input_digest, canonical_result) "
                    "VALUES (:key, :digest, CAST(:result AS json))"
                ),
                {
                    "key": older_key,
                    "digest": "66" * 32,
                    "result": json.dumps(older_admit),
                },
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        reader = _open(engine)
        ledger = IntegratedPaperLedger()
        try:
            listed = list_durable_admissions(reader, ledger=ledger)
            listed_ids = {str(row.get("intent_id")) for row in listed}
            assert stub_id not in listed_ids
            assert intent.intent_id in listed_ids
            assert older_id in listed_ids
            recovered = recover_historical_admission(
                ledger=ledger,
                connection=reader,
                intent_id=intent.intent_id,
                campaign_id=campaign,
                account_id=account,
            )
            assert str(getattr(recovered.recovered, "outcome", "")) == "FILL"
            with pytest.raises(GrantError) as denied:
                load_durable_admission(reader, stub_id, ledger=ledger)
            assert denied.value.reason == "HISTORICAL_IDENTITY_MALFORMED"
        finally:
            reader.close()  # type: ignore[attr-defined]
    finally:
        _cleanup(engine, created, extra)
        engine.dispose()


def test_unknown_dry_run_schema_fails_closed() -> None:
    engine = _engine()
    created: list[str] = []
    extra: list[str] = []
    try:
        unknown_id = f"intent_unk_{uuid4().hex[:10]}"
        unknown_key = f"keep_{uuid4().hex[:10]}_row"
        created.append(unknown_id)
        extra.append(unknown_key)
        writer = _open(engine)
        try:
            writer.execute(  # type: ignore[attr-defined]
                insert(OrderIntentRow).values(
                    idempotency_key=unknown_key,
                    intent_id=unknown_id,
                    input_digest="ab" * 32,
                    canonical_intent={"mode": "DRY_RUN", "note": "unknown"},
                    canonical_observation={"mode": "DRY_RUN"},
                )
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        reader = _open(engine)
        try:
            with pytest.raises(GrantError) as unknown:
                list_durable_admissions(reader, ledger=IntegratedPaperLedger())
            assert unknown.value.reason == "HISTORICAL_IDENTITY_MALFORMED"
        finally:
            reader.close()  # type: ignore[attr-defined]
    finally:
        _cleanup(engine, created, extra)
        engine.dispose()

