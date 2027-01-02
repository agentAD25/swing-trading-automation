"""Autonomous PAPER entry-to-exit tests. Synthetic transport only. No LIVE."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from swingtrade.alpaca_paper_campaign import LIVE_HOST
from swingtrade.lane2a.authority import CURRENT_PRODUCTION_GRANT
from swingtrade.lane2a.autonomous import (
    confirm_and_reconcile_entry,
    current_production_grant_denies_protection,
    production_autonomous_route_enabled,
    reconcile_protective_exits,
    recover_autonomous_lifecycle,
    run_autonomous_protected_lifecycle,
    submit_native_oco_after_fill,
)
from swingtrade.lane2a.broker import SyntheticLane2ABroker
from swingtrade.lane2a.capability import classify_protection
from swingtrade.lane2a.contract import ProfitTarget
from swingtrade.lane2a.durability import SyntheticDurabilityPort
from swingtrade.lane2a.errors import Lane2ARejected
from swingtrade.lane2a.lifecycle import manage_time_exit, run_approved_trade_lifecycle
from swingtrade.lane2a.native_oco import originate_native_oco_evidence
from swingtrade.lane2a.serializer import serialize_entry, serialize_oco_exit
from tests.unit.lane2a_support import (
    NOW,
    engineering_grant,
    handoff,
    production_handoff,
    protected_handoff,
    timed_rule,
)

PREMARKET = datetime(2026, 12, 21, 13, 0, tzinfo=UTC)


def _seeded(item=None, broker=None, grant=None, now=NOW):
    admitted = item or protected_handoff()
    durability = SyntheticDurabilityPort()
    durability.seed_fixture(admitted)
    active_broker = broker or SyntheticLane2ABroker()
    result = run_autonomous_protected_lifecycle(
        admitted,
        now=now,
        durability=durability,
        broker=active_broker,
        grant=grant or engineering_grant(),
    )
    return result, durability, active_broker, admitted


def test_01_queued_premarket_bracket_is_refused() -> None:
    item = protected_handoff()
    durability = SyntheticDurabilityPort()
    durability.seed_fixture(item)
    broker = SyntheticLane2ABroker()
    with pytest.raises(Lane2ARejected) as caught:
        run_autonomous_protected_lifecycle(
            item,
            now=PREMARKET,
            durability=durability,
            broker=broker,
            grant=engineering_grant(),
        )
    assert caught.value.reason == "EXTENDED_HOURS_PROTECTION_UNSUPPORTED"
    assert broker.calls == []
    queued = handoff(
        source_instruction_id="lane2a_queue_01",
        durable_admission_id="adm-q1",
        outbox_delivery_id="out-q1",
        broker_idempotency_identity="idem-q1",
        approval_identity="approval-q1",
    )
    q_durability = SyntheticDurabilityPort()
    q_durability.seed_fixture(queued)
    q_durability.synthetic_boundary = False
    q_broker = SyntheticLane2ABroker()
    queued_result = run_approved_trade_lifecycle(
        queued,
        now=PREMARKET,
        durability=q_durability,
        broker=q_broker,
        grant=engineering_grant(),
    )
    assert queued_result.entry_state == "ACKNOWLEDGED"
    assert queued_result.filled_qty == Decimal("0")
    assert queued_result.protection_state != "PROTECTED"


def test_02_entry_full_fill_then_target_fill() -> None:
    result, durability, broker, item = _seeded()
    filled = confirm_and_reconcile_entry(item, durability, broker, filled_qty=Decimal("1"), now=NOW)
    assert filled.protection_state == "PROTECTED"
    broker.trigger_leg(result.client_order_id or "", "take_profit")
    closed = reconcile_protective_exits(item, durability, broker)
    assert closed.protection_state == "CLOSED"
    assert closed.open_position == Decimal("0")
    assert all(call.get("side") != "sell" for call in broker.calls)
    parent = broker.lookup(result.client_order_id or "")
    assert parent is not None
    legs = parent["legs"]
    assert isinstance(legs, list)
    statuses = {item["leg"]: item["status"] for item in legs if isinstance(item, dict)}
    assert statuses["take_profit"] == "filled"
    assert statuses["stop_loss"] == "canceled"


def test_03_entry_full_fill_then_stop_fill() -> None:
    result, durability, broker, item = _seeded()
    confirm_and_reconcile_entry(item, durability, broker, filled_qty=Decimal("1"), now=NOW)
    broker.trigger_leg(result.client_order_id or "", "stop_loss")
    closed = reconcile_protective_exits(item, durability, broker)
    assert closed.protection_state == "CLOSED"
    parent = broker.lookup(result.client_order_id or "")
    assert parent is not None
    legs = parent["legs"]
    assert isinstance(legs, list)
    statuses = {item["leg"]: item["status"] for item in legs if isinstance(item, dict)}
    assert statuses["stop_loss"] == "filled"
    assert statuses["take_profit"] == "canceled"


def test_04_partially_filled_entry_is_not_protected() -> None:
    _result, durability, broker, item = _seeded()
    partial = confirm_and_reconcile_entry(
        item, durability, broker, filled_qty=Decimal("0.5"), now=NOW
    )
    assert partial.entry_state == "PARTIALLY_FILLED"
    assert partial.protection_state == "PROTECTION_GAP"
    assert partial.protection_state != "PROTECTED"


def test_05_missing_protective_child_fails_closed() -> None:
    result, durability, broker, item = _seeded(broker=SyntheticLane2ABroker(fault="missing_stop"))
    filled = confirm_and_reconcile_entry(item, durability, broker, filled_qty=Decimal("1"), now=NOW)
    assert filled.protection_state == "PROTECTION_GAP"
    escalated = reconcile_protective_exits(item, durability, broker)
    assert escalated.protection_state == "UNRESOLVED"
    assert escalated.reason == "MISSING_PROTECTIVE_CHILD"
    record = durability.restart_view(item.source_instruction_id)
    assert record.blocked_reason == "MISSING_PROTECTIVE_CHILD"
    assert result.client_order_id is not None


def test_06_native_oco_proof_required() -> None:
    with pytest.raises(Lane2ARejected) as caught:
        originate_native_oco_evidence()
    assert caught.value.reason == "BROKER_NATIVE_OCO_UNSUPPORTED"
    item = protected_handoff(
        source_instruction_id="lane2a_oco_01",
        durable_admission_id="adm-o1",
        outbox_delivery_id="out-o1",
        broker_idempotency_identity="idem-o1",
        approval_identity="approval-o1",
    )
    _result, durability, broker, _admitted = _seeded(
        item=item, broker=SyntheticLane2ABroker(fault="missing_stop")
    )
    confirm_and_reconcile_entry(item, durability, broker, filled_qty=Decimal("1"), now=NOW)
    broker.fault = None
    protected = submit_native_oco_after_fill(
        item, durability, broker, now=NOW, grant=engineering_grant()
    )
    assert protected.protection_state == "PROTECTED"
    oco_client = durability.restart_view(item.source_instruction_id).exit_intents["oco_client"]
    payload = broker.lookup(oco_client)
    assert payload is not None
    assert payload["order_class"] == "oco"
    legs = payload["legs"]
    assert isinstance(legs, list)
    ids = [item["id"] for item in legs if isinstance(item, dict)]
    assert len(ids) == 2
    assert ids[0] != ids[1]
    request = serialize_oco_exit(item, "oco-preview", Decimal("1"))
    assert request["order_class"] == "oco"
    assert "take_profit" in request and "stop_loss" in request


def test_07_simultaneous_exit_events_freeze() -> None:
    result, durability, broker, item = _seeded()
    confirm_and_reconcile_entry(item, durability, broker, filled_qty=Decimal("1"), now=NOW)
    broker.observe_simultaneous_leg_fills(result.client_order_id or "")
    frozen = reconcile_protective_exits(item, durability, broker)
    assert frozen.reason == "SIMULTANEOUS_EXIT_CONFLICT"
    assert frozen.protection_state == "UNRESOLVED"
    assert frozen.resubmit_permitted is False


def test_08_exit_overfill_attempt_is_denied() -> None:
    result, durability, broker, item = _seeded()
    confirm_and_reconcile_entry(item, durability, broker, filled_qty=Decimal("1"), now=NOW)
    with pytest.raises(Lane2ARejected) as caught:
        broker.partial_fill_leg(result.client_order_id or "", "take_profit", Decimal("2"))
    assert caught.value.reason == "OVERFILL_DENIED"
    record = durability.restart_view(item.source_instruction_id)
    with pytest.raises(Lane2ARejected) as overfill:
        record.accounting.apply_exit_fill("overfill-1", Decimal("2"))
    assert overfill.value.reason == "OVERFILL_DENIED"


def test_09_timed_close_resolves_resting_orders_first() -> None:
    item = protected_handoff(
        time_rules=(timed_rule("CLOSE_BY_INSTANT", NOW + timedelta(minutes=5)),),
        source_instruction_id="lane2a_time_auto_01",
        durable_admission_id="adm-ta1",
        outbox_delivery_id="out-ta1",
        broker_idempotency_identity="idem-ta1",
        approval_identity="approval-ta1",
    )
    result, durability, broker, _admitted = _seeded(item=item)
    confirm_and_reconcile_entry(item, durability, broker, filled_qty=Decimal("1"), now=NOW)
    calls_before = len(broker.calls)
    with pytest.raises(Lane2ARejected) as unauthorized:
        manage_time_exit(
            item,
            durability,
            broker,
            now=NOW + timedelta(minutes=6),
            observation=None,
            grant=engineering_grant(),
        )
    assert unauthorized.value.reason == "TIMED_CLOSE_PRICE_UNAUTHORIZED"
    assert len(broker.calls) == calls_before
    parent = broker.lookup(result.client_order_id or "")
    assert parent is not None
    legs = parent["legs"]
    assert isinstance(legs, list)
    assert {item["status"] for item in legs if isinstance(item, dict)} <= {
        "canceled",
        "cancelled",
        "filled",
    }
    uncertain = SyntheticLane2ABroker()
    item2 = protected_handoff(
        time_rules=(timed_rule("CLOSE_BY_INSTANT", NOW + timedelta(minutes=5)),),
        source_instruction_id="lane2a_time_auto_02",
        durable_admission_id="adm-ta2",
        outbox_delivery_id="out-ta2",
        broker_idempotency_identity="idem-ta2",
        approval_identity="approval-ta2",
    )
    _result2, durability2, broker2, _ = _seeded(item=item2, broker=uncertain)
    confirm_and_reconcile_entry(item2, durability2, broker2, filled_qty=Decimal("1"), now=NOW)
    broker2.fault = "cancel_uncertain"
    before = len(broker2.calls)
    with pytest.raises(Lane2ARejected) as caught:
        manage_time_exit(
            item2,
            durability2,
            broker2,
            now=NOW + timedelta(minutes=6),
            observation=None,
            grant=engineering_grant(),
        )
    assert caught.value.reason == "CANCEL_UNCERTAIN_FREEZE"
    assert len(broker2.calls) == before


def test_10_restart_does_not_resubmit() -> None:
    result, durability, broker, item = _seeded()
    confirm_and_reconcile_entry(item, durability, broker, filled_qty=Decimal("1"), now=NOW)
    calls = len(broker.calls)
    recovered = recover_autonomous_lifecycle(
        item, durability, broker, now=NOW, grant=engineering_grant()
    )
    assert recovered.resubmit_permitted is False
    assert len(broker.calls) == calls
    replay = run_autonomous_protected_lifecycle(
        item,
        now=NOW,
        durability=durability,
        broker=broker,
        grant=engineering_grant(),
    )
    assert replay.resubmit_permitted is False
    assert len(broker.calls) == calls
    assert result.client_order_id == replay.client_order_id


def test_11_unknown_submission_does_not_resubmit() -> None:
    item = protected_handoff()
    durability = SyntheticDurabilityPort()
    durability.seed_fixture(item)
    broker = SyntheticLane2ABroker(fault="unknown")
    unknown = run_autonomous_protected_lifecycle(
        item,
        now=NOW,
        durability=durability,
        broker=broker,
        grant=engineering_grant(),
    )
    assert unknown.entry_state == "UNKNOWN"
    assert unknown.resubmit_permitted is False
    calls = len(broker.calls)
    recovered = recover_autonomous_lifecycle(
        item, durability, broker, now=NOW, grant=engineering_grant()
    )
    assert recovered.reason == "AMBIGUOUS_RESULT_NO_RESUBMIT"
    assert len(broker.calls) == calls


def test_12_duplicate_instruction_does_not_resubmit() -> None:
    result, durability, broker, item = _seeded()
    calls = len(broker.calls)
    replay = run_autonomous_protected_lifecycle(
        item,
        now=NOW,
        durability=durability,
        broker=broker,
        grant=engineering_grant(),
    )
    assert len(broker.calls) == calls
    assert replay.client_order_id == result.client_order_id
    assert replay.resubmit_permitted is False


def test_15_missing_stop_and_target_economics_fail_closed() -> None:
    item = production_handoff()
    assert item.stop_loss_price is None
    assert item.take_profit_targets == ()
    plan = classify_protection(protected_handoff(stop_loss_price=None, take_profit_targets=()))
    assert plan.model == "NONE"
    with pytest.raises(Lane2ARejected) as caught:
        serialize_entry(
            protected_handoff(stop_loss_price=None, take_profit_targets=()), "x", "BRACKET"
        )
    assert caught.value.reason == "PROTECTION_INCOMPLETE"
    oto = protected_handoff(take_profit_targets=())
    assert classify_protection(oto).model == "OTO"
    payload = serialize_entry(oto, "oto-1", "OTO")
    assert payload["order_class"] == "oto"
    assert "stop_loss" in payload
    assert "take_profit" not in payload


def test_16_wrong_source_or_account_fails_closed() -> None:
    item = protected_handoff()
    durability = SyntheticDurabilityPort()
    durability.seed_fixture(item)
    broker = SyntheticLane2ABroker()
    mutated = protected_handoff(account_id="other")
    with pytest.raises(Lane2ARejected) as caught:
        run_autonomous_protected_lifecycle(
            mutated,
            now=NOW,
            durability=durability,
            broker=broker,
            grant=engineering_grant(),
        )
    assert caught.value.reason in {
        "CAMPAIGN_IDENTITY_REQUIRED",
        "APPROVAL_REVISION_CONFLICT",
        "DURABLE_ADMISSION_REQUIRED",
    }
    assert broker.calls == []


def test_17_protected_execution_grant_absent() -> None:
    item = protected_handoff(
        economic_authorization_ref="CURRENT_AAPL_BUY_1_LIMIT_DAY",
    )
    durability = SyntheticDurabilityPort()
    durability.seed_fixture(item)
    broker = SyntheticLane2ABroker()
    with pytest.raises(Lane2ARejected) as caught:
        run_autonomous_protected_lifecycle(
            item,
            now=NOW,
            durability=durability,
            broker=broker,
            grant=CURRENT_PRODUCTION_GRANT,
        )
    assert caught.value.reason == "PROTECTIVE_EXIT_UNAUTHORIZED"
    assert broker.calls == []
    assert production_autonomous_route_enabled() is False
    assert current_production_grant_denies_protection() is True


def test_18_live_denied() -> None:
    item = protected_handoff(host=LIVE_HOST)
    durability = SyntheticDurabilityPort()
    durability.seed_fixture(item)
    broker = SyntheticLane2ABroker()
    with pytest.raises(Lane2ARejected) as caught:
        run_autonomous_protected_lifecycle(
            item,
            now=NOW,
            durability=durability,
            broker=broker,
            grant=engineering_grant(),
        )
    assert caught.value.reason in {"LIVE_HOST_DENIED", "HOST_DENIED"}
    assert broker.calls == []


def test_oto_stop_only_activates_after_full_fill() -> None:
    item = protected_handoff(
        take_profit_targets=(),
        source_instruction_id="lane2a_oto_01",
        durable_admission_id="adm-oto1",
        outbox_delivery_id="out-oto1",
        broker_idempotency_identity="idem-oto1",
        approval_identity="approval-oto1",
    )
    result, durability, broker, _ = _seeded(item=item)
    assert result.protection_state == "PROTECTION_PENDING"
    filled = confirm_and_reconcile_entry(item, durability, broker, filled_qty=Decimal("1"), now=NOW)
    assert filled.protection_state == "PROTECTED"
    payload = broker.lookup(result.client_order_id or "")
    assert payload is not None
    assert payload["order_class"] == "oto"
    broker.trigger_leg(result.client_order_id or "", "stop_loss")
    closed = reconcile_protective_exits(item, durability, broker)
    assert closed.protection_state == "CLOSED"


def test_partial_exit_is_distinguished() -> None:
    item = protected_handoff(
        quantity=Decimal("2"),
        take_profit_targets=(
            ProfitTarget(rank=1, price=Decimal("12"), quantity=Decimal("2"), percent=None),
        ),
        source_instruction_id="lane2a_partial_exit_01",
        durable_admission_id="adm-pe1",
        outbox_delivery_id="out-pe1",
        broker_idempotency_identity="idem-pe1",
        approval_identity="approval-pe1",
    )
    result, durability, broker, _ = _seeded(
        item=item, grant=engineering_grant(quantity=Decimal("2"))
    )
    confirm_and_reconcile_entry(item, durability, broker, filled_qty=Decimal("2"), now=NOW)
    broker.partial_fill_leg(result.client_order_id or "", "take_profit", Decimal("1"))
    partial = reconcile_protective_exits(item, durability, broker)
    assert partial.reason == "EXIT_PARTIALLY_FILLED"
    assert partial.protection_state == "EXIT_PARTIALLY_FILLED"
    assert partial.open_position == Decimal("1")
