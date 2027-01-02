"""Behavioral reproductions for exit accounting and provider semantics."""

from __future__ import annotations

from decimal import Decimal

import pytest

from swingtrade.lane2a.accounting import PositionAccounting
from swingtrade.lane2a.autonomous import confirm_and_reconcile_entry, reconcile_protective_exits
from swingtrade.lane2a.broker import SyntheticLane2ABroker
from swingtrade.lane2a.contract import ProfitTarget
from swingtrade.lane2a.durability import SyntheticDurabilityPort
from swingtrade.lane2a.errors import Lane2ARejected
from swingtrade.lane2a.lifecycle import run_approved_trade_lifecycle
from swingtrade.lane2a.native_oco import observation_from_broker_payload
from swingtrade.lane2a.serializer import (
    serialize_close_exit,
    serialize_oco_exit,
    serialize_target_exit,
)
from tests.unit.lane2a_support import NOW, engineering_grant, protected_handoff


def _qty2_handoff(**overrides: object):
    values: dict[str, object] = {
        "quantity": Decimal("2"),
        "take_profit_targets": (
            ProfitTarget(rank=1, price=Decimal("12"), quantity=Decimal("2"), percent=None),
        ),
        "source_instruction_id": "lane2a_acct_01",
        "durable_admission_id": "adm-ac1",
        "outbox_delivery_id": "out-ac1",
        "broker_idempotency_identity": "idem-ac1",
        "approval_identity": "approval-ac1",
    }
    values.update(overrides)
    return protected_handoff(**values)


def _open_protected(item=None, broker=None):
    admitted = item or _qty2_handoff()
    durability = SyntheticDurabilityPort()
    durability.seed_fixture(admitted)
    active = broker or SyntheticLane2ABroker()
    run_approved_trade_lifecycle(
        admitted,
        now=NOW,
        durability=durability,
        broker=active,
        grant=engineering_grant(quantity=admitted.quantity),
    )
    confirm_and_reconcile_entry(admitted, durability, active, filled_qty=admitted.quantity, now=NOW)
    return admitted, durability, active


def test_partial_then_cumulative_exit_uses_order_delta() -> None:
    item, durability, broker = _open_protected()
    client_id = durability.restart_view(item.source_instruction_id).client_order_id or ""
    broker.partial_fill_leg(client_id, "take_profit", Decimal("0.50"))
    first = reconcile_protective_exits(item, durability, broker)
    assert first.open_position == Decimal("1.50")
    broker.partial_fill_leg(client_id, "take_profit", Decimal("1.00"))
    second = reconcile_protective_exits(item, durability, broker)
    assert second.open_position == Decimal("1.00")
    record = durability.restart_view(item.source_instruction_id)
    assert record.accounting.cumulative_exit_fills == Decimal("1.00")


def test_quarter_then_half_cumulative() -> None:
    item, durability, broker = _open_protected()
    client_id = durability.restart_view(item.source_instruction_id).client_order_id or ""
    broker.partial_fill_leg(client_id, "take_profit", Decimal("0.25"))
    reconcile_protective_exits(item, durability, broker)
    broker.partial_fill_leg(client_id, "take_profit", Decimal("0.50"))
    second = reconcile_protective_exits(item, durability, broker)
    assert second.open_position == Decimal("1.50")
    assert durability.restart_view(item.source_instruction_id).accounting.cumulative_exit_fills == (
        Decimal("0.50")
    )


def test_identical_observation_replay_is_idempotent() -> None:
    item, durability, broker = _open_protected()
    client_id = durability.restart_view(item.source_instruction_id).client_order_id or ""
    broker.partial_fill_leg(client_id, "take_profit", Decimal("0.50"))
    first = reconcile_protective_exits(item, durability, broker)
    replay = reconcile_protective_exits(item, durability, broker)
    assert first.open_position == replay.open_position == Decimal("1.50")


def test_same_cumulative_different_observation_identity() -> None:
    accounting = PositionAccounting(requested_entry_qty=Decimal("2"))
    accounting.apply_entry_fill("entry-1", Decimal("2"))
    accounting.apply_exit_order_observation(
        broker_order_id="ord-1",
        observation_id="fill-a",
        cumulative_qty=Decimal("0.50"),
        execution_event=True,
    )
    delta = accounting.apply_exit_order_observation(
        broker_order_id="ord-1",
        observation_id="fill-b",
        cumulative_qty=Decimal("0.50"),
        execution_event=True,
    )
    assert delta == Decimal("0")
    assert accounting.cumulative_exit_fills == Decimal("0.50")
    assert accounting.open_position == Decimal("1.50")


def test_independent_exit_orders_and_out_of_order_snapshots() -> None:
    accounting = PositionAccounting(requested_entry_qty=Decimal("2"))
    accounting.apply_entry_fill("entry-1", Decimal("2"))
    accounting.apply_exit_order_observation(
        broker_order_id="stop-1",
        observation_id="stop-fill-1",
        cumulative_qty=Decimal("1.00"),
        execution_event=True,
    )
    accounting.apply_exit_order_observation(
        broker_order_id="tgt-1",
        observation_id="tgt-snap-late",
        cumulative_qty=Decimal("0.25"),
        execution_event=False,
    )
    stale = accounting.apply_exit_order_observation(
        broker_order_id="tgt-1",
        observation_id="tgt-snap-early",
        cumulative_qty=Decimal("0.10"),
        execution_event=False,
    )
    assert stale == Decimal("0")
    assert accounting.order_exit_fills["tgt-1"] == Decimal("0.25")
    assert accounting.cumulative_exit_fills == Decimal("1.25")


def test_restart_between_partial_and_final_fill() -> None:
    item, durability, broker = _open_protected()
    client_id = durability.restart_view(item.source_instruction_id).client_order_id or ""
    broker.partial_fill_leg(client_id, "take_profit", Decimal("0.50"))
    reconcile_protective_exits(item, durability, broker)
    record = durability.restart_view(item.source_instruction_id)
    restored = PositionAccounting(requested_entry_qty=Decimal("2"))
    restored.cumulative_entry_fills = record.accounting.cumulative_entry_fills
    restored.restore_exit_orders(record.accounting.order_exit_fills)
    assert restored.open_position == Decimal("1.50")
    broker.partial_fill_leg(client_id, "take_profit", Decimal("1.00"))
    final = reconcile_protective_exits(item, durability, broker)
    assert final.open_position == Decimal("1.00")


def test_exit_fill_with_nonzero_broker_position_does_not_close() -> None:
    item = protected_handoff()
    durability = SyntheticDurabilityPort()
    durability.seed_fixture(item)
    broker = SyntheticLane2ABroker()
    run_approved_trade_lifecycle(
        item, now=NOW, durability=durability, broker=broker, grant=engineering_grant()
    )
    confirm_and_reconcile_entry(item, durability, broker, filled_qty=Decimal("1"), now=NOW)
    client_id = durability.restart_view(item.source_instruction_id).client_order_id or ""
    broker.trigger_leg(client_id, "take_profit")
    broker.position = Decimal("1")
    result = reconcile_protective_exits(item, durability, broker)
    assert result.protection_state == "UNRESOLVED"
    assert result.reason == "POSITION_RECONCILIATION_REQUIRED"
    record = durability.restart_view(item.source_instruction_id)
    assert record.closed is False
    assert record.accounting.cumulative_exit_fills == Decimal("1")


def test_flat_broker_without_exit_evidence_freezes() -> None:
    item = protected_handoff()
    durability = SyntheticDurabilityPort()
    durability.seed_fixture(item)
    broker = SyntheticLane2ABroker()
    run_approved_trade_lifecycle(
        item, now=NOW, durability=durability, broker=broker, grant=engineering_grant()
    )
    confirm_and_reconcile_entry(item, durability, broker, filled_qty=Decimal("1"), now=NOW)
    broker.position = Decimal("0")
    result = reconcile_protective_exits(item, durability, broker)
    assert result.reason == "FLAT_WITHOUT_EXIT_EVIDENCE"
    assert durability.restart_view(item.source_instruction_id).closed is False


def test_missing_position_observation_freezes() -> None:
    item = protected_handoff()
    durability = SyntheticDurabilityPort()
    durability.seed_fixture(item)
    broker = SyntheticLane2ABroker()
    run_approved_trade_lifecycle(
        item, now=NOW, durability=durability, broker=broker, grant=engineering_grant()
    )
    confirm_and_reconcile_entry(item, durability, broker, filled_qty=Decimal("1"), now=NOW)
    broker.fault = "position_missing"
    result = reconcile_protective_exits(item, durability, broker)
    assert result.reason == "POSITION_OBSERVATION_MISSING"


def test_restart_between_final_fill_and_flat_confirmation() -> None:
    item = protected_handoff()
    durability = SyntheticDurabilityPort()
    durability.seed_fixture(item)
    broker = SyntheticLane2ABroker()
    run_approved_trade_lifecycle(
        item, now=NOW, durability=durability, broker=broker, grant=engineering_grant()
    )
    confirm_and_reconcile_entry(item, durability, broker, filled_qty=Decimal("1"), now=NOW)
    client_id = durability.restart_view(item.source_instruction_id).client_order_id or ""
    broker.trigger_leg(client_id, "take_profit")
    broker.position = Decimal("1")
    first = reconcile_protective_exits(item, durability, broker)
    assert first.reason == "POSITION_RECONCILIATION_REQUIRED"
    restarted = durability.restart_view(item.source_instruction_id)
    assert restarted.closed is False
    replay = reconcile_protective_exits(item, durability, broker)
    assert replay.reason == "POSITION_RECONCILIATION_REQUIRED"
    assert broker.calls[-1]["side"] != "sell"


def test_missing_sibling_is_not_cancellation() -> None:
    item = protected_handoff()
    durability = SyntheticDurabilityPort()
    durability.seed_fixture(item)
    broker = SyntheticLane2ABroker()
    run_approved_trade_lifecycle(
        item, now=NOW, durability=durability, broker=broker, grant=engineering_grant()
    )
    confirm_and_reconcile_entry(item, durability, broker, filled_qty=Decimal("1"), now=NOW)
    client_id = durability.restart_view(item.source_instruction_id).client_order_id or ""
    parent = broker._require(client_id)
    legs = parent["legs"]
    assert isinstance(legs, list)
    chosen = next(
        item for item in legs if isinstance(item, dict) and item.get("leg") == "take_profit"
    )
    chosen["status"] = "filled"
    chosen["filled_qty"] = "1"
    chosen["fill_event_id"] = "tp-fill-1"
    parent["legs"] = [chosen]
    broker.position = Decimal("0")
    result = reconcile_protective_exits(item, durability, broker)
    assert result.reason in {"MISSING_PROTECTIVE_CHILD", "MISSING_SIBLING"}
    assert durability.restart_view(item.source_instruction_id).closed is False


def test_alpaca_nested_oco_parent_take_profit() -> None:
    observation = observation_from_broker_payload(
        {
            "id": "tp-parent",
            "client_order_id": "client-tp",
            "order_class": "oco",
            "type": "limit",
            "status": "accepted",
            "filled_qty": "0",
            "legs": [
                {
                    "leg": "stop_loss",
                    "id": "stop-child",
                    "client_order_id": "client-stop",
                    "status": "accepted",
                }
            ],
        },
        account_binding="acct",
        reservation_id_stop="res-stop",
        reservation_id_target="res-tgt",
        synthetic_boundary=True,
    )
    assert observation.broker_order_id_a == "stop-child"
    assert observation.broker_order_id_b == "tp-parent"
    assert observation.client_order_id_b == "client-tp"


def test_oco_quantity_and_close_price_authority() -> None:
    item = protected_handoff()
    with pytest.raises(Lane2ARejected) as excessive:
        serialize_oco_exit(item, "oco-1", Decimal("2"))
    assert excessive.value.reason == "OVERSELL_DENIED"
    with pytest.raises(Lane2ARejected) as zero:
        serialize_oco_exit(item, "oco-1", Decimal("0"))
    assert zero.value.reason == "QUANTITY_REJECTED"
    with pytest.raises(Lane2ARejected) as nan:
        serialize_oco_exit(item, "oco-1", Decimal("NaN"))
    assert nan.value.reason == "QUANTITY_REJECTED"
    with pytest.raises(Lane2ARejected) as infinite:
        serialize_oco_exit(item, "oco-1", Decimal("Infinity"))
    assert infinite.value.reason == "QUANTITY_REJECTED"
    with pytest.raises(Lane2ARejected) as negative:
        serialize_target_exit(
            item,
            "tgt-1",
            Decimal("-1"),
            limit_price=Decimal("12"),
            confirmed_filled=Decimal("1"),
            open_position=Decimal("1"),
            available_capacity=Decimal("1"),
        )
    assert negative.value.reason == "QUANTITY_REJECTED"
    with pytest.raises(Lane2ARejected) as close:
        serialize_close_exit(item, "close-1", Decimal("1"))
    assert close.value.reason == "TIMED_CLOSE_PRICE_UNAUTHORIZED"
    with pytest.raises(Lane2ARejected) as market:
        serialize_close_exit(
            item,
            "close-1",
            Decimal("1"),
            close_limit_price=Decimal("11"),
            order_type="MARKET",
            time_in_force="DAY",
        )
    assert market.value.reason == "TIMED_CLOSE_ORDER_TYPE_UNAUTHORIZED"
    approved = serialize_close_exit(
        item,
        "close-1",
        Decimal("1"),
        close_limit_price=Decimal("11"),
        order_type="LIMIT",
        time_in_force="DAY",
    )
    assert approved["limit_price"] == "11"
    assert approved["type"] == "limit"
    payload = serialize_oco_exit(item, "oco-1", Decimal("1"))
    assert payload["qty"] == "1"
    assert payload["limit_price"] == "12"
    assert payload["limit_price"] != str(item.entry_limit_price)


def test_successive_snapshots_do_not_manufacture_fill_identities() -> None:
    accounting = PositionAccounting(requested_entry_qty=Decimal("2"))
    accounting.apply_entry_fill("entry-1", Decimal("2"))
    first = accounting.apply_exit_order_observation(
        broker_order_id="ord-1",
        observation_id="snapshot:ord-1",
        cumulative_qty=Decimal("0.50"),
        execution_event=False,
    )
    second = accounting.apply_exit_order_observation(
        broker_order_id="ord-1",
        observation_id="snapshot:ord-1",
        cumulative_qty=Decimal("1.00"),
        execution_event=False,
    )
    assert first == Decimal("0.50")
    assert second == Decimal("0.50")
    assert accounting.cumulative_exit_fills == Decimal("1.00")
    assert "snapshot:ord-1" not in accounting.fill_events


def test_cancel_replace_then_delayed_fill() -> None:
    item, durability, broker = _open_protected()
    client_id = durability.restart_view(item.source_instruction_id).client_order_id or ""
    parent = broker._require(client_id)
    legs = parent["legs"]
    assert isinstance(legs, list)
    chosen = next(
        item for item in legs if isinstance(item, dict) and item.get("leg") == "take_profit"
    )
    original_id = str(chosen["id"])
    chosen["limit_price"] = "12.5"
    chosen["status"] = "accepted"
    chosen["status"] = "filled"
    chosen["filled_qty"] = "2"
    chosen["fill_event_id"] = "delayed-fill-1"
    assert str(chosen["id"]) == original_id
    for sibling in legs:
        if isinstance(sibling, dict) and sibling is not chosen:
            sibling["status"] = "canceled"
    broker.position = Decimal("0")
    result = reconcile_protective_exits(item, durability, broker)
    assert result.protection_state == "CLOSED"
    assert durability.restart_view(item.source_instruction_id).accounting.cumulative_exit_fills == (
        Decimal("2")
    )


def test_unexpected_sibling_and_incorrect_parent_freeze() -> None:
    item = protected_handoff()
    durability = SyntheticDurabilityPort()
    durability.seed_fixture(item)
    broker = SyntheticLane2ABroker()
    run_approved_trade_lifecycle(
        item, now=NOW, durability=durability, broker=broker, grant=engineering_grant()
    )
    confirm_and_reconcile_entry(item, durability, broker, filled_qty=Decimal("1"), now=NOW)
    record = durability.restart_view(item.source_instruction_id)
    client_id = record.client_order_id or ""
    parent = broker._require(client_id)
    legs = parent["legs"]
    assert isinstance(legs, list)
    legs.append(
        {
            "leg": "trail",
            "id": "unexpected-1",
            "status": "accepted",
            "filled_qty": "0",
        }
    )
    unexpected = reconcile_protective_exits(item, durability, broker)
    assert unexpected.reason == "UNEXPECTED_SIBLING"
    record.blocked_reason = None
    record.protection_state = "PROTECTED"
    parent["legs"] = [item for item in legs if item.get("leg") != "trail"]
    parent["id"] = "mutated-parent"
    identity = reconcile_protective_exits(item, durability, broker)
    assert identity.reason == "BROKER_IDENTITY_CONFLICT"


def test_stale_observation_and_broker_overfill_freeze() -> None:
    item = protected_handoff()
    durability = SyntheticDurabilityPort()
    durability.seed_fixture(item)
    broker = SyntheticLane2ABroker()
    run_approved_trade_lifecycle(
        item, now=NOW, durability=durability, broker=broker, grant=engineering_grant()
    )
    confirm_and_reconcile_entry(item, durability, broker, filled_qty=Decimal("1"), now=NOW)
    client_id = durability.restart_view(item.source_instruction_id).client_order_id or ""
    parent = broker._require(client_id)
    parent["stale"] = True
    stale = reconcile_protective_exits(item, durability, broker)
    assert stale.reason == "OBSERVATION_STALE"
    record = durability.restart_view(item.source_instruction_id)
    record.blocked_reason = None
    record.protection_state = "PROTECTED"
    parent["stale"] = False
    legs = parent["legs"]
    assert isinstance(legs, list)
    chosen = next(
        item for item in legs if isinstance(item, dict) and item.get("leg") == "take_profit"
    )
    chosen["status"] = "filled"
    chosen["filled_qty"] = "2"
    chosen["fill_event_id"] = "overfill-1"
    for sibling in legs:
        if isinstance(sibling, dict) and sibling is not chosen:
            sibling["status"] = "canceled"
    overfill = reconcile_protective_exits(item, durability, broker)
    assert overfill.reason == "OVERFILL_DENIED"
    assert durability.restart_view(item.source_instruction_id).closed is False
    assert broker.calls[-1]["side"] != "sell"


def test_database_failure_does_not_close() -> None:
    item = protected_handoff()
    durability = SyntheticDurabilityPort()
    durability.seed_fixture(item)
    broker = SyntheticLane2ABroker()
    run_approved_trade_lifecycle(
        item, now=NOW, durability=durability, broker=broker, grant=engineering_grant()
    )
    confirm_and_reconcile_entry(item, durability, broker, filled_qty=Decimal("1"), now=NOW)
    client_id = durability.restart_view(item.source_instruction_id).client_order_id or ""
    broker.trigger_leg(client_id, "take_profit")

    def boom(*_args: object, **_kwargs: object) -> None:
        raise Lane2ARejected("LEDGER_UNAVAILABLE")

    durability.persist_state = boom  # type: ignore[method-assign]
    with pytest.raises(Lane2ARejected) as caught:
        reconcile_protective_exits(item, durability, broker)
    assert caught.value.reason == "LEDGER_UNAVAILABLE"
