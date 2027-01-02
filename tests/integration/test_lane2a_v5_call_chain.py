"""Offline Lane 2A lifecycle against the v5 durability adapter."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest

from swingtrade.alpaca_paper_campaign import LIVE_HOST
from swingtrade.lane2a.broker import SyntheticLane2ABroker
from swingtrade.lane2a.contract import lane3a_economics_digest
from swingtrade.lane2a.durability import SyntheticDurabilityPort
from swingtrade.lane2a.errors import Lane2ARejected
from swingtrade.lane2a.lane4a_consumer import Lane4ADurabilityAdapter
from swingtrade.lane2a.lifecycle import run_approved_trade_lifecycle
from tests.integration.lane2a_v5_support import (
    NOW,
    binding,
    bound_handoff,
    engine,
    prepare,
    truncate_lane4a,
)
from tests.unit.lane2a_support import NOW as UNIT_NOW
from tests.unit.lane2a_support import engineering_grant, observed, production_handoff, session
from tests.unit.test_alpaca_paper_lifecycle import Connections, MemoryLedger, _UnitSynthetic


@pytest.fixture(scope="module")
def pg_engine():
    eng = engine()
    prepare(eng)
    yield eng
    eng.dispose()


@pytest.fixture(autouse=True)
def _isolate_rows(pg_engine):
    truncate_lane4a(pg_engine)
    yield


def _adapter(pg_engine) -> Lane4ADurabilityAdapter:
    return Lane4ADurabilityAdapter(
        pg_engine,
        binding=binding(),
        lease_owner="lane2a-consumer",
        now=lambda: NOW,
    )


def _grant(**overrides: object):
    values: dict[str, object] = {
        "grant_id": "CURRENT_AAPL_BUY_1_LIMIT_DAY",
        "max_notional": Decimal("500"),
    }
    values.update(overrides)
    return engineering_grant(**values)


def _seed(pg_engine, suffix: str, *, protected: bool = False, admit: bool = True):
    return bound_handoff(pg_engine, suffix, protected=protected, admit=admit)


def test_v5_unprotected_lifecycle_claim_intent_and_identity(pg_engine) -> None:
    handoff = _seed(pg_engine, "chain0001", protected=True)
    adapter = _adapter(pg_engine)
    broker = SyntheticLane2ABroker()
    result = run_approved_trade_lifecycle(
        handoff,
        now=NOW,
        durability=adapter,
        broker=broker,
        grant=_grant(),
    )
    assert result.submit_calls == 1
    assert result.resubmit_permitted is False
    record = adapter.restart_view(handoff.source_instruction_id)
    assert record.pre_dispatch_committed is True
    assert record.client_order_id == result.client_order_id
    assert broker.calls[0]["client_order_id"] == record.client_order_id
    reconstructed = adapter.reconstruct_after_restart(handoff.source_instruction_id)
    assert reconstructed["may_resubmit"] is False
    assert reconstructed["authorizes_submission"] is False
    assert reconstructed["genuine_broker_native_oco"] is False
    assert record.entry_state == "ACKNOWLEDGED"
    assert record.broker_entry_id is not None
    assert record.filled_qty == Decimal("0")
    replay = run_approved_trade_lifecycle(
        handoff,
        now=NOW,
        durability=adapter,
        broker=broker,
        grant=_grant(),
    )
    assert replay.submit_calls == 0
    assert replay.resubmit_permitted is False


def test_v5_protected_admission_is_unsupported(pg_engine) -> None:
    handoff = _seed(pg_engine, "chain0002", protected=True, admit=False)
    adapter = _adapter(pg_engine)
    broker = SyntheticLane2ABroker()
    with pytest.raises(Lane2ARejected) as caught:
        run_approved_trade_lifecycle(
            handoff,
            now=NOW,
            durability=adapter,
            broker=broker,
            grant=_grant(),
        )
    assert caught.value.reason == "DURABLE_ADMISSION_REQUIRED"
    assert broker.calls == []


def test_v5_partial_fill_on_lifecycle_call_chain(pg_engine) -> None:
    handoff = _seed(pg_engine, "chain0003", protected=True)
    adapter = _adapter(pg_engine)
    broker = SyntheticLane2ABroker(fault="partial")
    partial = run_approved_trade_lifecycle(
        handoff,
        now=NOW,
        durability=adapter,
        broker=broker,
        grant=_grant(),
    )
    assert partial.entry_state == "PARTIALLY_FILLED"
    position = adapter.read_position(handoff.source_instruction_id)
    assert position.open_position == Decimal("0.5")
    assert position.unfilled_entry_qty == Decimal("0.5")
    record = adapter.restart_view(handoff.source_instruction_id)
    assert record.entry_state == "PARTIAL_FILL"
    assert record.broker_entry_id is not None


def test_v5_expired_authorization_sell_and_live_are_denied(pg_engine) -> None:
    handoff = _seed(pg_engine, "chain0004")
    adapter = _adapter(pg_engine)
    broker = SyntheticLane2ABroker()
    with pytest.raises(Lane2ARejected) as expired:
        run_approved_trade_lifecycle(
            handoff,
            now=NOW,
            durability=adapter,
            broker=broker,
            grant=_grant(expires_at=NOW - timedelta(seconds=1)),
        )
    assert expired.value.reason == "AUTHORIZATION_EXPIRED"
    sell = replace(
        handoff,
        side="SELL",
        source_instruction_id=handoff.source_instruction_id,
    )
    sell = replace(sell, upstream_approval_digest=lane3a_economics_digest(sell))
    with pytest.raises(Lane2ARejected) as sold:
        run_approved_trade_lifecycle(
            sell,
            now=NOW,
            durability=adapter,
            broker=broker,
            grant=_grant(),
        )
    assert sold.value.reason in {
        "SELL_ENTRY_DENIED",
        "APPROVAL_REVISION_CONFLICT",
        "DURABLE_APPROVAL_REQUIRED",
        "SIDE_REJECTED",
        "ECONOMICS_MISMATCH",
    }
    live = replace(handoff, host=LIVE_HOST)
    with pytest.raises(Lane2ARejected) as live_denied:
        run_approved_trade_lifecycle(
            live,
            now=NOW,
            durability=adapter,
            broker=broker,
            grant=_grant(),
        )
    assert live_denied.value.reason in {
        "LIVE_HOST_DENIED",
        "HOST_DENIED",
        "APPROVAL_REVISION_CONFLICT",
        "ECONOMICS_MISMATCH",
    }
    assert broker.calls == []


def test_missing_writer_and_operational_release_fail_closed() -> None:
    durability = SyntheticDurabilityPort()
    item = production_handoff()
    durability.seed_fixture(item)
    ledger = MemoryLedger()
    links = Connections(ledger)
    with pytest.raises(Lane2ARejected) as missing_writer:
        run_approved_trade_lifecycle(
            item,
            now=UNIT_NOW,
            durability=durability,
            broker=None,
            session=session(),
            observed=observed(),
            ledger=ledger,
            open_writer=None,
            open_reader=links.open,
            commit=links.commit,
            synthetic=_UnitSynthetic(),
        )
    assert missing_writer.value.reason == "CERTIFIED_LIFECYCLE_PORTS_REQUIRED"


def test_missing_operational_release_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("swingtrade.alpaca_paper_lifecycle.authorize_campaign", lambda: None)
    monkeypatch.setattr("swingtrade.alpaca_paper_lifecycle.operational_order_gate", lambda: None)
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.require_certified_campaign_admission",
        lambda: None,
    )
    durability = SyntheticDurabilityPort()
    item = production_handoff()
    durability.seed_fixture(item)
    ledger = MemoryLedger()
    links = Connections(ledger)
    with pytest.raises(Exception) as caught:
        run_approved_trade_lifecycle(
            item,
            now=UNIT_NOW,
            durability=durability,
            broker=None,
            session=session(),
            observed=observed(),
            ledger=ledger,
            open_writer=links.open,
            open_reader=links.open,
            commit=links.commit,
            close=links.close,
            synthetic=None,
        )
    reason = getattr(caught.value, "reason", str(caught.value))
    assert reason == "OPERATIONAL_RELEASE_ABSENT"
    assert durability.restart_view(item.source_instruction_id).filled_qty == Decimal("0")


def test_v5_unknown_submission_and_fresh_adapter_recovery(pg_engine) -> None:
    handoff = _seed(pg_engine, "chain0005")
    adapter = _adapter(pg_engine)
    broker = SyntheticLane2ABroker(fault="unknown")
    unknown = run_approved_trade_lifecycle(
        handoff,
        now=NOW,
        durability=adapter,
        broker=broker,
        grant=_grant(),
    )
    assert unknown.entry_state == "UNKNOWN"
    assert unknown.resubmit_permitted is False
    fresh = _adapter(pg_engine)
    recovered = fresh.recover_durable(handoff.source_instruction_id)
    assert recovered.entry_state == "UNKNOWN"
    assert recovered.client_order_id == unknown.client_order_id
    replay = run_approved_trade_lifecycle(
        handoff,
        now=NOW,
        durability=fresh,
        broker=broker,
        grant=_grant(),
    )
    assert replay.submit_calls == 0
    assert replay.resubmit_permitted is False
    assert len(broker.calls) == 1


def test_v5_confirmed_fill_and_protection_gap_fail_closed(pg_engine) -> None:
    handoff = _seed(pg_engine, "chain0006")
    adapter = _adapter(pg_engine)
    broker = SyntheticLane2ABroker()
    broker.fault = None
    filled_broker = SyntheticLane2ABroker()
    original_submit = filled_broker.submit

    def submit_filled(request, *, host="paper-api.alpaca.markets"):
        order = original_submit(request, host=host)
        return filled_broker.fill(str(order["client_order_id"]), Decimal("1"))

    filled_broker.submit = submit_filled  # type: ignore[method-assign]
    filled = run_approved_trade_lifecycle(
        handoff,
        now=NOW,
        durability=adapter,
        broker=filled_broker,
        grant=_grant(),
    )
    assert filled.entry_state == "FILLED"
    position = adapter.read_position(handoff.source_instruction_id)
    assert position.open_position == Decimal("1")
    protected = _seed(pg_engine, "chain0007", protected=True, admit=False)
    with pytest.raises(Lane2ARejected) as gap:
        run_approved_trade_lifecycle(
            protected,
            now=NOW,
            durability=_adapter(pg_engine),
            broker=SyntheticLane2ABroker(),
            grant=_grant(),
        )
    assert gap.value.reason == "DURABLE_ADMISSION_REQUIRED"
