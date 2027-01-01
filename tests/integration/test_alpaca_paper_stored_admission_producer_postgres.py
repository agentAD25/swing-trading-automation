"""Stored Lane 4A admission bind on disposable PostgreSQL. No broker socket."""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import text

from swingtrade.alpaca_paper_broker_identity import lane2_broker_client_order_id
from swingtrade.alpaca_paper_close_capacity_producer import persist_authenticated_broker_receipts
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import ApprovedOrder, identities, instruction_identity
from swingtrade.alpaca_paper_observations import parse_individual_order
from swingtrade.execution_ledger_paper import PaperIntent, record_paper_intent, record_paper_outcome
from swingtrade.execution_ledger_paper_close import (
    CloseReservation,
    _latest_child,
    _latest_nested,
    _latest_terminal,
    record_close_reservation,
    recover_close_capacity,
    release_close_reservation,
)
from tests.integration.test_alpaca_paper_close_capacity_producer_postgres import _engine, _legs
from tests.integration.test_alpaca_paper_mixed_history_postgres import (
    DISPOSABLE_ENV,
    _cleanup,
    _open,
)

pytestmark = pytest.mark.skipif(
    os.environ.get(DISPOSABLE_ENV) != "1",
    reason="NOT_RUN: disposable PostgreSQL stored-admission producer requires an explicit grant.",
)

_NOW = datetime(2026, 12, 30, 15, 0, tzinfo=UTC)
_STAMP = "2026-12-30T15:00:00Z"


def _hex(width: int) -> str:
    return uuid4().hex[:width]


def _ensure_handoff_table(engine: object) -> None:
    with engine.begin() as connection:  # type: ignore[attr-defined]
        connection.execute(
            text(
                "CREATE TABLE IF NOT EXISTS lane4a_execution_handoffs ("
                "handoff_id TEXT PRIMARY KEY, "
                "intent_id TEXT NOT NULL UNIQUE, "
                "client_order_id TEXT NOT NULL UNIQUE, "
                "campaign_id TEXT NOT NULL, "
                "admission_digest CHAR(64) NOT NULL, "
                "account_namespace TEXT, "
                "account_binding CHAR(64), "
                "campaign_binding CHAR(64), "
                "broker_idempotency_identity TEXT)"
            )
        )


def _intent() -> PaperIntent:
    token = _hex(24)
    return PaperIntent(
        intent_id=f"intent_{token}",
        decision_id=f"decision_{token}",
        instrument_id="instrument_equity",
        symbol="AAPL",
        side="BUY",
        quantity=Decimal("1"),
        limit_price=Decimal("190.50"),
        client_order_id=f"client_{token}",
        campaign_id=f"campaign_{_hex(12)}",
        campaign_binding="ab" * 32,
        account_namespace=f"account_{_hex(12)}",
        account_binding="cd" * 32,
        session_id=f"session_{_hex(12)}",
        daily_risk_id=f"dayrisk_{_hex(12)}",
        correlation_id=f"corr_{token}",
        environment="alpaca_paper",
        order_type="limit",
        time_in_force="day",
        source_fingerprint="cc" * 32,
    )


def _order(intent: PaperIntent, *, account_id: str, campaign_id: str) -> ApprovedOrder:
    return ApprovedOrder(
        symbol=intent.symbol,
        side=intent.side,
        quantity=intent.quantity,
        limit_price=intent.limit_price,
        order_type="LIMIT",
        time_in_force="DAY",
        campaign_id=campaign_id,
        account_id=account_id,
        session_id=intent.session_id,
        host="paper-api.alpaca.markets",
        instruction_id=intent.intent_id,
    )


def _authoritative_broker(intent: PaperIntent, *, account_id: str, campaign_id: str) -> str:
    return lane2_broker_client_order_id(
        instruction_identity(_order(intent, account_id=account_id, campaign_id=campaign_id))
    )


def _parse(
    client_order_id: str,
    *,
    broker_order_id: str,
    account_id: str,
    campaign_id: str,
    filled_qty: str = "1",
    status: str = "filled",
    legs: list[dict[str, str]] | None = None,
    observed_at: datetime = _NOW,
):
    stamp = observed_at.strftime("%Y-%m-%dT%H:%M:%SZ")
    body: dict[str, object] = {
        "id": broker_order_id,
        "client_order_id": client_order_id,
        "symbol": "AAPL",
        "side": "buy",
        "type": "limit",
        "time_in_force": "day",
        "qty": "1",
        "filled_qty": filled_qty,
        "status": status,
        "order_class": "bracket",
        "created_at": "2026-12-30T14:59:00Z",
        "updated_at": stamp,
        "filled_at": stamp,
        "filled_avg_price": "190.50",
        "legs": _legs() if legs is None else legs,
    }
    return parse_individual_order(
        body,
        route="order_client",
        lookup_identity=client_order_id,
        observed_at=observed_at,
        session_id="sess-20261230",
        campaign_id=campaign_id,
        account_id=account_id,
    )


def _admit_fill(
    engine: object,
    intent: PaperIntent,
    *,
    broker_id: str,
    broker_order_id: str,
    outcome: str = "FILL",
) -> str:
    writer = _open(engine)
    try:
        admitted = record_paper_intent(writer, intent, event_id=f"evtadmit{_hex(8)}")
        record_paper_outcome(
            writer,
            intent.intent_id,
            outcome,
            event_id=f"evtfill{_hex(8)}",
            fill_quantity=Decimal("1") if outcome == "FILL" else None,
            broker_order_id=broker_order_id,
            broker_status="filled" if outcome == "FILL" else "unknown",
            observed_at=_STAMP,
        )
        writer.execute(  # type: ignore[attr-defined]
            text(
                "INSERT INTO lane4a_execution_handoffs ("
                "handoff_id, intent_id, client_order_id, campaign_id, admission_digest, "
                "account_namespace, account_binding, campaign_binding, "
                "broker_idempotency_identity) VALUES ("
                ":handoff, :intent, :client, :campaign, :digest, :account_ns, "
                ":account, :campaign_binding, :idem)"
            ),
            {
                "handoff": f"hnd_{intent.intent_id[7:]}",
                "intent": intent.intent_id,
                "client": broker_id,
                "campaign": intent.campaign_id,
                "digest": admitted.digest,
                "account_ns": intent.account_namespace,
                "account": intent.account_binding,
                "campaign_binding": intent.campaign_binding,
                "idem": broker_id,
            },
        )
        writer.commit()  # type: ignore[attr-defined]
        return admitted.digest
    finally:
        writer.close()  # type: ignore[attr-defined]


def _persist(
    engine: object,
    intent: PaperIntent,
    digest: str,
    *,
    broker_id: str,
    broker_order_id: str,
    account_id: str,
    campaign_id: str,
    legs: list[dict[str, str]] | None = None,
    reservation_ids: dict[str, str] | None = None,
    intent_override: PaperIntent | None = None,
    order_override: ApprovedOrder | None = None,
    observed_at: datetime = _NOW,
):
    observation = _parse(
        broker_id,
        broker_order_id=broker_order_id,
        account_id=account_id,
        campaign_id=campaign_id,
        legs=legs,
        observed_at=observed_at,
    )
    writer = _open(engine)
    try:
        receipts = persist_authenticated_broker_receipts(
            writer,
            order=order_override or _order(intent, account_id=account_id, campaign_id=campaign_id),
            intent=intent_override or intent,
            digest=digest,
            observation=observation,
            broker_client_order_id=broker_id,
            reservation_ids=reservation_ids,
        )
        writer.commit()  # type: ignore[attr-defined]
        return receipts
    finally:
        writer.close()  # type: ignore[attr-defined]


def test_stored_v7_identities_persist_receipts_and_release(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "swingtrade.execution_ledger_paper_close.CLOSE_CAPACITY_POLICY_ACCEPTED", True
    )
    engine = _engine()
    _ensure_handoff_table(engine)
    intent = _intent()
    broker_id = "lane2" + _hex(32)
    broker_order_id = "brk" + _hex(10)
    account_id = "acct" + _hex(8)
    campaign_id = "camp" + _hex(8)
    created = [intent.intent_id]
    try:
        expected_intent, _identity, expected_broker = identities(
            _order(intent, account_id=account_id, campaign_id=campaign_id),
            observed_at=_NOW,
        )
        assert expected_intent.intent_id != intent.intent_id
        assert expected_broker != broker_id
        digest = _admit_fill(
            engine, intent, broker_id=broker_id, broker_order_id=broker_order_id
        )
        receipts = _persist(
            engine,
            intent,
            digest,
            broker_id=broker_id,
            broker_order_id=broker_order_id,
            account_id=account_id,
            campaign_id=campaign_id,
        )
        assert len(receipts) == 2
        reader = _open(engine)
        try:
            nested = _latest_nested(reader, intent.intent_id, "")
            stop = _latest_child(reader, intent.intent_id, "brkstop001")
            target = _latest_child(reader, intent.intent_id, "brktgt0001")
        finally:
            reader.close()  # type: ignore[attr-defined]
        assert nested is not None
        assert stop is not None and target is not None
        replay = _persist(
            engine,
            intent,
            digest,
            broker_id=broker_id,
            broker_order_id=broker_order_id,
            account_id=account_id,
            campaign_id=campaign_id,
        )
        assert [item.observation_id for item in replay] == [
            item.observation_id for item in receipts
        ]
        reservation = CloseReservation(
            reservation_id="r" + _hex(20),
            parent_intent_id=intent.intent_id,
            quantity=Decimal("1"),
            coverage_group="",
            coverage_verified=False,
            broker_order_id="brkstop001",
            account_binding=intent.account_binding,
        )
        writer = _open(engine)
        try:
            record_close_reservation(writer, reservation)
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        filled_legs = _legs(stop_status="filled", stop_fill="1", target_status="canceled")
        _persist(
            engine,
            intent,
            digest,
            broker_id=broker_id,
            broker_order_id=broker_order_id,
            account_id=account_id,
            campaign_id=campaign_id,
            legs=filled_legs,
            reservation_ids={"brkstop001": reservation.reservation_id},
            observed_at=_NOW + timedelta(seconds=3),
        )
        reader = _open(engine)
        try:
            terminal = _latest_terminal(reader, intent.intent_id, reservation.reservation_id)
            view = recover_close_capacity(reader, intent.intent_id, digest)
        finally:
            reader.close()  # type: ignore[attr-defined]
        assert terminal is not None
        writer = _open(engine)
        try:
            release_close_reservation(
                writer,
                reservation,
                broker_status="filled",
                observation_id=str(terminal["observation_id"]),
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        reader = _open(engine)
        try:
            released = recover_close_capacity(reader, intent.intent_id, digest)
            restarted = _latest_child(reader, intent.intent_id, "brkstop001")
        finally:
            reader.close()  # type: ignore[attr-defined]
        assert view.reserved_quantity == "1"
        assert released.reserved_quantity == "0"
        assert restarted is not None
        assert restarted["broker_status"] == "filled"
        assert released.authorizes_submission is False
    finally:
        with engine.begin() as connection:
            connection.execute(
                text("DELETE FROM lane4a_execution_handoffs WHERE intent_id = :id"),
                {"id": intent.intent_id},
            )
        _cleanup(engine, created, [])
        engine.dispose()


def test_stored_admission_binds_authoritative_broker_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "swingtrade.execution_ledger_paper_close.CLOSE_CAPACITY_POLICY_ACCEPTED", True
    )
    engine = _engine()
    _ensure_handoff_table(engine)
    intent = _intent()
    broker_order_id = "brk" + _hex(10)
    account_id = "acct" + _hex(8)
    campaign_id = "camp" + _hex(8)
    broker_id = _authoritative_broker(intent, account_id=account_id, campaign_id=campaign_id)
    created = [intent.intent_id]
    try:
        expected_intent, _identity, expected_broker = identities(
            _order(intent, account_id=account_id, campaign_id=campaign_id),
            observed_at=_NOW,
        )
        assert expected_intent.intent_id != intent.intent_id
        assert expected_broker == broker_id
        digest = _admit_fill(
            engine, intent, broker_id=broker_id, broker_order_id=broker_order_id
        )
        receipts = _persist(
            engine,
            intent,
            digest,
            broker_id=broker_id,
            broker_order_id=broker_order_id,
            account_id=account_id,
            campaign_id=campaign_id,
        )
        assert len(receipts) == 2
        reader = _open(engine)
        try:
            nested = _latest_nested(reader, intent.intent_id, "")
            stop = _latest_child(reader, intent.intent_id, "brkstop001")
            target = _latest_child(reader, intent.intent_id, "brktgt0001")
        finally:
            reader.close()  # type: ignore[attr-defined]
        assert nested is not None
        assert stop is not None and target is not None
        replay = _persist(
            engine,
            intent,
            digest,
            broker_id=broker_id,
            broker_order_id=broker_order_id,
            account_id=account_id,
            campaign_id=campaign_id,
        )
        assert [item.observation_id for item in replay] == [
            item.observation_id for item in receipts
        ]
    finally:
        with engine.begin() as connection:
            connection.execute(
                text("DELETE FROM lane4a_execution_handoffs WHERE intent_id = :id"),
                {"id": intent.intent_id},
            )
        _cleanup(engine, created, [])
        engine.dispose()


def test_stored_admission_negatives_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "swingtrade.execution_ledger_paper_close.CLOSE_CAPACITY_POLICY_ACCEPTED", True
    )
    engine = _engine()
    _ensure_handoff_table(engine)
    intent = _intent()
    broker_order_id = "brk" + _hex(10)
    account_id = "acct" + _hex(8)
    campaign_id = "camp" + _hex(8)
    broker_id = "lane2" + _hex(32)
    created = [intent.intent_id]
    try:
        digest = _admit_fill(
            engine, intent, broker_id=broker_id, broker_order_id=broker_order_id
        )
        with pytest.raises(GrantError) as wrong_account:
            _persist(
                engine,
                intent,
                digest,
                broker_id=broker_id,
                broker_order_id=broker_order_id,
                account_id=account_id,
                campaign_id=campaign_id,
                order_override=_order(intent, account_id="acctother01", campaign_id=campaign_id),
            )
        assert wrong_account.value.reason == "BROKER_IDENTITY_CONFLICT"
        with pytest.raises(GrantError) as wrong_campaign:
            _persist(
                engine,
                intent,
                digest,
                broker_id=broker_id,
                broker_order_id=broker_order_id,
                account_id=account_id,
                campaign_id=campaign_id,
                order_override=_order(intent, account_id=account_id, campaign_id="campother01"),
            )
        assert wrong_campaign.value.reason == "BROKER_IDENTITY_CONFLICT"
        forged = "lane2" + _hex(64)
        with pytest.raises(GrantError) as forged_id:
            _persist(
                engine,
                intent,
                digest,
                broker_id=forged,
                broker_order_id=broker_order_id,
                account_id=account_id,
                campaign_id=campaign_id,
            )
        assert forged_id.value.reason == "BROKER_IDENTITY_CONFLICT"
        other = _intent()
        with pytest.raises(GrantError) as wrong_parent:
            _persist(
                engine,
                intent,
                digest,
                broker_id=broker_id,
                broker_order_id=broker_order_id,
                account_id=account_id,
                campaign_id=campaign_id,
                intent_override=other,
            )
        assert wrong_parent.value.reason == "BROKER_IDENTITY_CONFLICT"
        reader = _open(engine)
        try:
            assert _latest_child(reader, intent.intent_id, "brkstop001") is None
        finally:
            reader.close()  # type: ignore[attr-defined]
    finally:
        with engine.begin() as connection:
            connection.execute(
                text("DELETE FROM lane4a_execution_handoffs WHERE intent_id = :id"),
                {"id": intent.intent_id},
            )
        _cleanup(engine, created, [])
        engine.dispose()


def test_unknown_parent_does_not_persist_or_resubmit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "swingtrade.execution_ledger_paper_close.CLOSE_CAPACITY_POLICY_ACCEPTED", True
    )
    engine = _engine()
    _ensure_handoff_table(engine)
    intent = _intent()
    broker_order_id = "brk" + _hex(10)
    account_id = "acct" + _hex(8)
    campaign_id = "camp" + _hex(8)
    broker_id = "lane2" + _hex(32)
    created = [intent.intent_id]
    try:
        digest = _admit_fill(
            engine,
            intent,
            broker_id=broker_id,
            broker_order_id=broker_order_id,
            outcome="UNKNOWN",
        )
        receipts = _persist(
            engine,
            intent,
            digest,
            broker_id=broker_id,
            broker_order_id=broker_order_id,
            account_id=account_id,
            campaign_id=campaign_id,
        )
        assert receipts == ()
        reader = _open(engine)
        try:
            assert _latest_child(reader, intent.intent_id, "brkstop001") is None
            try:
                view = recover_close_capacity(reader, intent.intent_id, digest)
            except Exception:
                view = None
        finally:
            reader.close()  # type: ignore[attr-defined]
        if view is not None:
            assert view.reserved_quantity == "0"
            assert view.authorizes_submission is False
    finally:
        with engine.begin() as connection:
            connection.execute(
                text("DELETE FROM lane4a_execution_handoffs WHERE intent_id = :id"),
                {"id": intent.intent_id},
            )
        _cleanup(engine, created, [])
        engine.dispose()
