"""Authenticated native-bracket close coverage on disposable PostgreSQL.

Operational PostgreSQL is refused. Nested receipts stay ``bracket``.
This module does not submit a broker order.
"""

from __future__ import annotations

import os
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import text

from swingtrade.alpaca_paper_close_capacity_producer import persist_authenticated_broker_receipts
from swingtrade.alpaca_paper_lifecycle import identities
from swingtrade.alpaca_paper_production_runtime import (
    dispatch_production,
    reconcile_published_acknowledged_fill,
)
from swingtrade.execution_ledger import LedgerConflict, LedgerRejected
from swingtrade.execution_ledger_paper import _find_intent
from swingtrade.execution_ledger_paper_close import (
    CONTRACT_VERSION,
    CloseReservation,
    VerifiedCloseRequest,
    _latest_child,
    _latest_nested,
    _latest_terminal,
    record_close_reservation,
    record_verified_close_intent,
    recover_close_capacity,
    release_close_reservation,
)
from tests.integration.test_alpaca_paper_close_capacity_producer_postgres import _engine, _legs
from tests.integration.test_alpaca_paper_mixed_history_postgres import (
    DISPOSABLE_ENV,
    _cleanup,
    _open,
)
from tests.integration.test_alpaca_paper_primary_protected_production_postgres import (
    _bind_disposable,
)
from tests.integration.test_alpaca_paper_primary_protected_production_postgres import (
    _legs as _primary_legs,
)
from tests.integration.test_alpaca_paper_primary_protected_production_postgres import (
    _observation as _primary_observation,
)
from tests.integration.test_alpaca_paper_stored_admission_producer_postgres import (
    _NOW as _STORED_NOW,
)
from tests.integration.test_alpaca_paper_stored_admission_producer_postgres import (
    _admit_fill,
    _authoritative_broker,
    _ensure_handoff_table,
    _hex,
    _intent,
    _order,
    _parse,
    _persist,
)
from tests.unit.test_alpaca_paper_lifecycle import _NOW

pytestmark = pytest.mark.skipif(
    os.environ.get(DISPOSABLE_ENV) != "1",
    reason="NOT_RUN: disposable PostgreSQL native bracket coverage requires an explicit grant.",
)


def _enable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "swingtrade.execution_ledger_paper_close.CLOSE_CAPACITY_POLICY_ACCEPTED", True
    )


def _reserve(
    engine: object,
    intent,
    *,
    broker_order_id: str,
    coverage_group: str,
    coverage_verified: bool,
    reservation_id: str | None = None,
) -> CloseReservation:
    reservation = CloseReservation(
        reservation_id=reservation_id or ("r" + _hex(20)),
        parent_intent_id=intent.intent_id,
        quantity=Decimal("1"),
        coverage_group=coverage_group,
        coverage_verified=coverage_verified,
        broker_order_id=broker_order_id,
        account_binding=intent.account_binding,
    )
    writer = _open(engine)
    try:
        stored = record_close_reservation(writer, reservation)
        writer.commit()  # type: ignore[attr-defined]
        return stored
    except Exception:
        writer.rollback()  # type: ignore[attr-defined]
        raise
    finally:
        writer.close()  # type: ignore[attr-defined]


def test_authenticated_bracket_receipts_share_one_covered_position(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _enable(monkeypatch)
    engine = _engine()
    _ensure_handoff_table(engine)
    intent = _intent()
    broker_order_id = "brk" + _hex(10)
    account_id = "acct" + _hex(8)
    campaign_id = "camp" + _hex(8)
    broker_id = _authoritative_broker(intent, account_id=account_id, campaign_id=campaign_id)
    created = [intent.intent_id]
    try:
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
        assert CONTRACT_VERSION == "lane4.close_capacity.7"
        assert len(receipts) == 2
        reader = _open(engine)
        try:
            nested = _latest_nested(reader, intent.intent_id, "")
            stop = _latest_child(reader, intent.intent_id, "brkstop001")
            target = _latest_child(reader, intent.intent_id, "brktgt0001")
        finally:
            reader.close()  # type: ignore[attr-defined]
        assert nested is not None
        assert nested["order_class"] == "bracket"
        assert nested["coverage_group"] == ""
        assert nested["parent_broker_order_id"] == broker_order_id
        assert nested["child_broker_order_ids"] == ["brkstop001", "brktgt0001"]
        assert nested["quantity"] == "1"
        assert stop is not None and target is not None
        assert stop["parent_broker_order_id"] == broker_order_id
        assert target["parent_broker_order_id"] == broker_order_id
        assert stop["quantity"] == "1" and target["quantity"] == "1"
        assert stop["fill_quantity"] == "0" and target["fill_quantity"] == "0"
        assert stop["broker_status"] == "new"
        first = _reserve(
            engine,
            intent,
            broker_order_id="brkstop001",
            coverage_group=broker_order_id,
            coverage_verified=True,
        )
        second = _reserve(
            engine,
            intent,
            broker_order_id="brktgt0001",
            coverage_group=broker_order_id,
            coverage_verified=True,
        )
        reader = _open(engine)
        try:
            view = recover_close_capacity(reader, intent.intent_id, digest)
        finally:
            reader.close()  # type: ignore[attr-defined]
        assert view.reserved_quantity == "1"
        assert view.remaining_close_quantity == "0"
        replay = _reserve(
            engine,
            intent,
            broker_order_id="brkstop001",
            coverage_group=broker_order_id,
            coverage_verified=True,
            reservation_id=first.reservation_id,
        )
        assert replay.reservation_id == first.reservation_id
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
            reservation_ids={
                "brkstop001": first.reservation_id,
                "brktgt0001": second.reservation_id,
            },
            observed_at=_STORED_NOW + timedelta(seconds=3),
        )
        reader = _open(engine)
        try:
            stop_terminal = _latest_terminal(reader, intent.intent_id, first.reservation_id)
            target_terminal = _latest_terminal(reader, intent.intent_id, second.reservation_id)
            filled_view = recover_close_capacity(reader, intent.intent_id, digest)
            filled_stop = _latest_child(reader, intent.intent_id, "brkstop001")
        finally:
            reader.close()  # type: ignore[attr-defined]
        assert stop_terminal is not None and stop_terminal["broker_status"] == "filled"
        assert target_terminal is not None and target_terminal["broker_status"] == "canceled"
        assert filled_stop is not None and filled_stop["fill_quantity"] == "1"
        writer = _open(engine)
        try:
            release_close_reservation(
                writer,
                first,
                broker_status="filled",
                observation_id=str(stop_terminal["observation_id"]),
            )
            release_close_reservation(
                writer,
                second,
                broker_status="canceled",
                observation_id=str(target_terminal["observation_id"]),
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        reader = _open(engine)
        try:
            released = recover_close_capacity(reader, intent.intent_id, digest)
            restarted = _latest_nested(reader, intent.intent_id, "")
        finally:
            reader.close()  # type: ignore[attr-defined]
        assert filled_view.remaining_close_quantity == "0"
        assert released.reserved_quantity == "0"
        assert released.remaining_close_quantity == "0"
        assert restarted is not None and restarted["order_class"] == "bracket"
        replay_receipts = _persist(
            engine,
            intent,
            digest,
            broker_id=broker_id,
            broker_order_id=broker_order_id,
            account_id=account_id,
            campaign_id=campaign_id,
            legs=filled_legs,
            reservation_ids={
                "brkstop001": first.reservation_id,
                "brktgt0001": second.reservation_id,
            },
            observed_at=_STORED_NOW + timedelta(seconds=3),
        )
        assert len(replay_receipts) == 2
    finally:
        writer = _open(engine)
        try:
            writer.execute(  # type: ignore[attr-defined]
                text("DELETE FROM lane4a_execution_handoffs WHERE intent_id = :id"),
                {"id": intent.intent_id},
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        _cleanup(engine, created, [])
        engine.dispose()


def test_unverified_forged_and_independent_bracket_reservations_fail_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _enable(monkeypatch)
    engine = _engine()
    _ensure_handoff_table(engine)
    intent = _intent()
    broker_order_id = "brk" + _hex(10)
    account_id = "acct" + _hex(8)
    campaign_id = "camp" + _hex(8)
    broker_id = _authoritative_broker(intent, account_id=account_id, campaign_id=campaign_id)
    created = [intent.intent_id]
    try:
        digest = _admit_fill(
            engine, intent, broker_id=broker_id, broker_order_id=broker_order_id
        )
        _persist(
            engine,
            intent,
            digest,
            broker_id=broker_id,
            broker_order_id=broker_order_id,
            account_id=account_id,
            campaign_id=campaign_id,
        )
        _reserve(
            engine,
            intent,
            broker_order_id="brkstop001",
            coverage_group="",
            coverage_verified=False,
        )
        with pytest.raises((LedgerConflict, LedgerRejected)):
            _reserve(
                engine,
                intent,
                broker_order_id="brktgt0001",
                coverage_group="",
                coverage_verified=False,
            )
        with pytest.raises((LedgerConflict, LedgerRejected)):
            _reserve(
                engine,
                intent,
                broker_order_id="brktgt0001",
                coverage_group="forged_coverage_group",
                coverage_verified=True,
            )
        with pytest.raises((LedgerConflict, LedgerRejected)):
            _reserve(
                engine,
                intent,
                broker_order_id="brktgt0001",
                coverage_group=broker_order_id,
                coverage_verified=True,
            )
        reader = _open(engine)
        try:
            view = recover_close_capacity(reader, intent.intent_id, digest)
        finally:
            reader.close()  # type: ignore[attr-defined]
        assert view.reserved_quantity == "1"
    finally:
        writer = _open(engine)
        try:
            writer.execute(  # type: ignore[attr-defined]
                text("DELETE FROM lane4a_execution_handoffs WHERE intent_id = :id"),
                {"id": intent.intent_id},
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        _cleanup(engine, created, [])
        engine.dispose()


def test_primary_dispatch_bracket_fill_shares_authenticated_coverage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _engine()
    campaign = "pgb" + uuid4().hex[:12]
    account = "acct" + uuid4().hex[:12]
    instruction = "direct_aapl_brk_" + uuid4().hex[:8]
    captured = _bind_disposable(
        monkeypatch,
        engine,
        campaign=campaign,
        account=account,
        instruction_id=instruction,
        track="DIRECT_AAPL",
    )
    created: list[str] = []
    try:
        result = dispatch_production(
            {
                "symbol": "AAPL",
                "side": "BUY",
                "source": "DIRECT_AAPL",
                "quantity": "1",
                "limit_price": "10",
                "stop_loss": "9",
                "take_profit": "12",
                "host": "paper-api.alpaca.markets",
                "instruction_id": instruction,
                "activate_only": "False",
            },
            now=_NOW,
        )
        assert result["status"] == "SUBMITTED"
        assert result["submit_calls"] == 1
        assert captured[0]["order_class"] == "bracket"
        from swingtrade.alpaca_paper_lifecycle import approved_test_order

        order = approved_test_order(
            limit_price=Decimal("10"),
            campaign_id=campaign,
            account_id=account,
            session_id=(_NOW - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            instruction_id=instruction,
            stop_price=Decimal("9"),
            take_profit_limit=Decimal("12"),
        )
        intent, _identity, broker_id = identities(order, observed_at=_NOW)
        created.append(intent.intent_id)
        fill = reconcile_published_acknowledged_fill(
            now=_NOW + timedelta(seconds=2),
            observe_order=lambda _client: _primary_observation(
                client_order_id=broker_id,
                broker_order_id=str(captured[0]["_broker_order_id"]),
                campaign_id=campaign,
                account_id=account,
                filled_qty="1",
                status="filled",
                legs=_primary_legs(),
            ),
        )
        assert fill is not None
        assert fill["reason"] == "FILL"
        assert fill["submit_calls"] == 0
        parent_id = str(captured[0]["_broker_order_id"])
        reader = _open(engine)
        try:
            nested = _latest_nested(reader, intent.intent_id, "")
        finally:
            reader.close()  # type: ignore[attr-defined]
        assert nested is not None
        assert nested["order_class"] == "bracket"
        assert nested["coverage_group"] == ""
        assert nested["parent_broker_order_id"] == parent_id
        _reserve(
            engine,
            intent,
            broker_order_id="brkstop001",
            coverage_group=parent_id,
            coverage_verified=True,
        )
        _reserve(
            engine,
            intent,
            broker_order_id="brktgt0001",
            coverage_group=parent_id,
            coverage_verified=True,
        )
        reader = _open(engine)
        try:
            found = _find_intent(reader, intent.intent_id)
            assert found is not None
            view = recover_close_capacity(reader, intent.intent_id, str(found["digest"]))
        finally:
            reader.close()  # type: ignore[attr-defined]
        assert view.reserved_quantity == "1"
        replay = dispatch_production(
            {
                "symbol": "AAPL",
                "side": "BUY",
                "source": "DIRECT_AAPL",
                "quantity": "1",
                "limit_price": "10",
                "stop_loss": "9",
                "take_profit": "12",
                "host": "paper-api.alpaca.markets",
                "instruction_id": instruction,
                "activate_only": "False",
            },
            now=_NOW,
        )
        assert replay["submit_calls"] == 0
    finally:
        _cleanup(engine, created, [])
        engine.dispose()


def test_verified_close_denied_while_bracket_reservations_remain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _enable(monkeypatch)
    engine = _engine()
    _ensure_handoff_table(engine)
    intent = _intent()
    broker_order_id = "brk" + _hex(10)
    account_id = "acct" + _hex(8)
    campaign_id = "camp" + _hex(8)
    broker_id = _authoritative_broker(intent, account_id=account_id, campaign_id=campaign_id)
    created = [intent.intent_id]
    try:
        digest = _admit_fill(
            engine, intent, broker_id=broker_id, broker_order_id=broker_order_id
        )
        _persist(
            engine,
            intent,
            digest,
            broker_id=broker_id,
            broker_order_id=broker_order_id,
            account_id=account_id,
            campaign_id=campaign_id,
        )
        _reserve(
            engine,
            intent,
            broker_order_id="brkstop001",
            coverage_group=broker_order_id,
            coverage_verified=True,
        )
        _reserve(
            engine,
            intent,
            broker_order_id="brktgt0001",
            coverage_group=broker_order_id,
            coverage_verified=True,
        )
        token = _hex(24)
        close = replace(
            intent,
            intent_id=f"intent_{token}",
            decision_id=f"decision_{token}",
            client_order_id=f"client_{token}",
            correlation_id=f"corr_{token}",
            side="SELL",
            limit_price=None,
            order_type="market",
        )
        created.append(close.intent_id)
        writer = _open(engine)
        try:
            with pytest.raises(LedgerConflict):
                record_verified_close_intent(
                    writer,
                    VerifiedCloseRequest(
                        intent=close,
                        parent_intent_id=intent.intent_id,
                        parent_digest=digest,
                        parent_broker_order_id=broker_order_id,
                        filled_quantity=Decimal("1"),
                        open_position_quantity=Decimal("1"),
                        reserved_close_quantity=Decimal("1"),
                        unresolved_exit_quantity=Decimal("0"),
                        broker_identity=broker_order_id,
                        source_authorization="DISPOSABLE_TEST_CLOSE_AUTHORIZATION",
                        outstanding_broker_child_ids=("brkstop001", "brktgt0001"),
                    ),
                    event_id=f"evtclose{_hex(8)}",
                )
            writer.rollback()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        reader = _open(engine)
        try:
            view = recover_close_capacity(reader, intent.intent_id, digest)
        finally:
            reader.close()  # type: ignore[attr-defined]
        assert view.reserved_quantity == "1"
        assert view.closed_quantity == "0"
        assert view.remaining_close_quantity == "0"
    finally:
        writer = _open(engine)
        try:
            writer.execute(  # type: ignore[attr-defined]
                text("DELETE FROM lane4a_execution_handoffs WHERE intent_id = :id"),
                {"id": intent.intent_id},
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        _cleanup(engine, created, [])
        engine.dispose()


def test_unknown_parent_does_not_persist_bracket_receipts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _enable(monkeypatch)
    engine = _engine()
    _ensure_handoff_table(engine)
    intent = _intent()
    broker_order_id = "brk" + _hex(10)
    account_id = "acct" + _hex(8)
    campaign_id = "camp" + _hex(8)
    broker_id = _authoritative_broker(intent, account_id=account_id, campaign_id=campaign_id)
    created = [intent.intent_id]
    try:
        digest = _admit_fill(
            engine,
            intent,
            broker_id=broker_id,
            broker_order_id=broker_order_id,
            outcome="UNKNOWN",
        )
        writer = _open(engine)
        try:
            receipts = persist_authenticated_broker_receipts(
                writer,
                order=_order(intent, account_id=account_id, campaign_id=campaign_id),
                intent=intent,
                digest=digest,
                observation=_parse(
                    broker_id,
                    broker_order_id=broker_order_id,
                    account_id=account_id,
                    campaign_id=campaign_id,
                ),
                broker_client_order_id=broker_id,
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        assert receipts == ()
        reader = _open(engine)
        try:
            nested = _latest_nested(reader, intent.intent_id, "")
        finally:
            reader.close()  # type: ignore[attr-defined]
        assert nested is None
    finally:
        writer = _open(engine)
        try:
            writer.execute(  # type: ignore[attr-defined]
                text("DELETE FROM lane4a_execution_handoffs WHERE intent_id = :id"),
                {"id": intent.intent_id},
            )
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        _cleanup(engine, created, [])
        engine.dispose()
