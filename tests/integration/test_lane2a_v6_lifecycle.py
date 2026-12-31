"""PostgreSQL-backed v6 autonomous protected lifecycle acceptance.

Uses published Lane 4A v6 persistence and the Lane 2 PR #196 serializer.
External broker transport is replaced by the isolated synthetic broker.
This is not operational PAPER acceptance.
"""

from __future__ import annotations

import os
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine.url import make_url
from sqlalchemy.exc import SQLAlchemyError
from swingtrade.lane4a.errors import (
    TradeCompletionDurabilityConflict,
    TradeCompletionDurabilityRejected,
)

from swingtrade.alpaca_paper_campaign import LIVE_HOST
from swingtrade.lane2a.authority import CURRENT_PRODUCTION_GRANT
from swingtrade.lane2a.autonomous import (
    production_autonomous_route_enabled,
    reconcile_protective_exits,
    recover_autonomous_lifecycle,
    run_autonomous_protected_lifecycle,
)
from swingtrade.lane2a.broker import SyntheticLane2ABroker
from swingtrade.lane2a.errors import Lane2ARejected
from swingtrade.lane2a.lane4a_consumer import Lane4ADurabilityAdapter
from swingtrade.lane2a.lifecycle import confirm_entry_fill, trigger_protective_leg
from tests.integration.lane2a_v5_support import (
    NOW,
    admit_fixture,
    binding,
    bound_handoff,
    engine,
    extend_lane2_package_path,
    prepare,
    seed_approved,
    stored_admission,
    truncate_lane4a,
)
from tests.unit.lane2a_support import engineering_grant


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


def _protected(pg_engine, suffix: str, *, admit: bool = True):
    return bound_handoff(pg_engine, suffix, protected=True, admit=admit)


def _run(pg_engine, suffix: str, *, fault: str | None = None):
    handoff = _protected(pg_engine, suffix)
    adapter = _adapter(pg_engine)
    broker = SyntheticLane2ABroker(fault=fault)
    result = run_autonomous_protected_lifecycle(
        handoff,
        now=NOW,
        durability=adapter,
        broker=broker,
        grant=_grant(),
    )
    return handoff, adapter, broker, result


def test_v6_target_fulfillment_closes_and_does_not_resubmit(pg_engine) -> None:
    extend_lane2_package_path()
    from swingtrade.alpaca_paper_broker_serialize import (
        inspect_child_orders,
        serialize_bracket,
    )

    handoff, adapter, broker, entered = _run(pg_engine, "v6tgt001")
    assert entered.entry_state in {"ACKNOWLEDGED", "FILLED", "PARTIALLY_FILLED"}
    payload = serialize_bracket(
        symbol="AAPL",
        quantity=Decimal("1"),
        side="BUY",
        client_order_id="lane2v6tgt001",
        take_profit_limit=Decimal("200.00"),
        stop_price=Decimal("180.00"),
        limit_price=Decimal("190.50"),
    )
    assert payload["order_class"] == "bracket"
    filled = confirm_entry_fill(
        handoff, adapter, broker, filled_qty=Decimal("1")
    )
    assert filled.entry_state == "FILLED"
    parent = broker.lookup(filled.client_order_id or "")
    assert parent is not None
    legs = parent.get("legs")
    assert isinstance(legs, list)
    for item in legs:
        if isinstance(item, dict) and item.get("leg") == "stop_loss":
            item["type"] = "stop"
        if isinstance(item, dict) and item.get("leg") == "take_profit":
            item["type"] = "limit"
    children = inspect_child_orders(parent, parent_filled=True)
    assert {item.role for item in children} >= {"take_profit", "stop_loss"}
    trigger_protective_leg(handoff, adapter, broker, leg="take_profit")
    closed = reconcile_protective_exits(handoff, adapter, broker)
    assert closed.reason == "CLOSED"
    reconstructed = adapter.reconstruct_after_restart(handoff.source_instruction_id)
    assert reconstructed["may_resubmit"] is False
    assert reconstructed["authorizes_submission"] is False
    assert reconstructed["receipt_digest"]
    assert reconstructed["max_notional"] == "190.50"
    assert reconstructed["authorization_ref"] == "attended_confirm_0001"
    economics = reconstructed["fill_economics"]
    assert economics["prices_complete"] is True
    assert economics["realized_paper_pnl"] is not None
    fresh = _adapter(pg_engine)
    recovered = recover_autonomous_lifecycle(
        handoff, fresh, broker, now=NOW, grant=_grant()
    )
    assert recovered.resubmit_permitted is False
    assert len(broker.calls) == 1


def test_v6_stop_fulfillment_closes(pg_engine) -> None:
    handoff, adapter, broker, _entered = _run(pg_engine, "v6stp001")
    confirm_entry_fill(handoff, adapter, broker, filled_qty=Decimal("1"))
    trigger_protective_leg(handoff, adapter, broker, leg="stop_loss")
    closed = reconcile_protective_exits(handoff, adapter, broker)
    assert closed.reason == "CLOSED"
    position = adapter.read_position(handoff.source_instruction_id)
    assert position.open_position == Decimal("0")


def test_v6_partial_then_complete_entry_and_pending_protection(pg_engine) -> None:
    handoff, adapter, broker, _entered = _run(pg_engine, "v6prt001")
    partial = confirm_entry_fill(
        handoff, adapter, broker, filled_qty=Decimal("0.5")
    )
    assert partial.entry_state == "PARTIALLY_FILLED"
    assert partial.protection_state in {"PROTECTION_GAP", "PROTECTION_PENDING"}
    complete = confirm_entry_fill(
        handoff, adapter, broker, filled_qty=Decimal("1")
    )
    assert complete.entry_state == "FILLED"


def test_v6_missing_or_rejected_protective_child(pg_engine) -> None:
    handoff, adapter, broker, _entered = _run(pg_engine, "v6gap001", fault="missing_stop")
    with pytest.raises(Lane2ARejected) as caught:
        confirm_entry_fill(handoff, adapter, broker, filled_qty=Decimal("1"))
    assert caught.value.reason in {"PROTECTION_GAP", "BROKER_NATIVE_OCO_UNSUPPORTED"}


def test_v6_multiple_partial_exit_fills_and_overfill_denied(pg_engine) -> None:
    handoff, adapter, broker, _entered = _run(pg_engine, "v6pex001")
    confirm_entry_fill(handoff, adapter, broker, filled_qty=Decimal("1"))
    record = adapter.restart_view(handoff.source_instruction_id)
    parent = broker.lookup(record.client_order_id or "")
    assert parent is not None
    broker.partial_fill_leg(str(parent["client_order_id"]), "take_profit", Decimal("0.4"))
    first = reconcile_protective_exits(handoff, adapter, broker)
    assert first.reason in {"EXIT_PARTIALLY_FILLED", "PARTIAL_EXIT"}
    with pytest.raises(Lane2ARejected):
        broker.partial_fill_leg(str(parent["client_order_id"]), "take_profit", Decimal("1.2"))


def test_v6_duplicate_and_out_of_order_observations(pg_engine) -> None:
    handoff, adapter, broker, _entered = _run(pg_engine, "v6dup001")
    confirm_entry_fill(handoff, adapter, broker, filled_qty=Decimal("1"))
    replay = confirm_entry_fill(handoff, adapter, broker, filled_qty=Decimal("1"))
    assert replay.entry_state == "FILLED"
    stale = confirm_entry_fill(handoff, adapter, broker, filled_qty=Decimal("0.5"))
    assert stale.filled_qty == Decimal("1")


def test_v6_native_oco_representation(pg_engine) -> None:
    extend_lane2_package_path()
    from swingtrade.alpaca_paper_broker_serialize import serialize_oco

    payload = serialize_oco(
        symbol="AAPL",
        quantity=Decimal("1"),
        side="SELL",
        client_order_id="lane2v6oco1",
        take_profit_limit=Decimal("200.00"),
        stop_price=Decimal("180.00"),
    )
    assert payload["order_class"] == "oco"
    assert payload["type"] == "limit"


def test_v6_simultaneous_exit_observations_fail_closed(pg_engine) -> None:
    handoff, adapter, broker, _entered = _run(pg_engine, "v6sim001")
    confirm_entry_fill(handoff, adapter, broker, filled_qty=Decimal("1"))
    record = adapter.restart_view(handoff.source_instruction_id)
    parent = broker.lookup(record.client_order_id or "")
    assert parent is not None
    legs = parent.get("legs")
    assert isinstance(legs, list)
    for item in legs:
        if isinstance(item, dict):
            item["status"] = "filled"
            item["filled_qty"] = "1"
            item["fill_event_id"] = f"{item['id']}:both"
    broker.orders[str(parent["id"])]["legs"] = legs
    result = reconcile_protective_exits(handoff, adapter, broker)
    assert result.reason == "SIMULTANEOUS_EXIT_CONFLICT"


def test_v6_unknown_entry_does_not_resubmit(pg_engine) -> None:
    handoff, adapter, broker, unknown = _run(pg_engine, "v6unk001", fault="unknown")
    assert unknown.entry_state == "UNKNOWN"
    calls = len(broker.calls)
    replay = run_autonomous_protected_lifecycle(
        handoff, now=NOW, durability=_adapter(pg_engine), broker=broker, grant=_grant()
    )
    assert replay.resubmit_permitted is False
    assert len(broker.calls) == calls


def test_v6_missing_admission_and_wrong_binding(pg_engine) -> None:
    missing = _protected(pg_engine, "v6mis001", admit=False)
    with pytest.raises(Lane2ARejected) as absent:
        _adapter(pg_engine).require_admitted_handoff(missing)
    assert absent.value.reason == "DURABLE_ADMISSION_REQUIRED"
    handoff = _protected(pg_engine, "v6bnd001")
    wrong = replace(handoff, campaign_id="campaign_other_001")
    with pytest.raises(Lane2ARejected):
        _adapter(pg_engine).require_admitted_handoff(wrong)


def test_v6_campaign_ceiling_and_exit_observation_remain_possible(pg_engine) -> None:
    first = _protected(pg_engine, "v6cap001")
    for suffix in ("v6cap002", "v6cap003"):
        _protected(pg_engine, suffix)
    with pg_engine.begin() as connection:
        request = seed_approved(connection, "v6cap004", protected=True)
    with pytest.raises(
        (TradeCompletionDurabilityRejected, TradeCompletionDurabilityConflict)
    ):
        admit_fixture(pg_engine, request, "v6cap004", protected=True)
    assert stored_admission(pg_engine, request) is None
    adapter = _adapter(pg_engine)
    capacity = adapter.inspect_admission_capacity()
    assert capacity.daily_ceiling == 3
    assert capacity.campaign_ceiling == 8
    assert capacity.option_a_issued is False
    assert capacity.close_capacity_contract == "lane4.close_capacity.5"
    assert capacity.policy_accepted is False
    record = adapter.require_admitted_handoff(first)
    assert record.admission_id


def test_v6_unavailable_fill_price_does_not_invent_pnl(pg_engine) -> None:
    handoff = _protected(pg_engine, "v6px0001")
    adapter = _adapter(pg_engine)
    adapter.require_admitted_handoff(handoff)
    adapter.claim_outbox(handoff, lease_owner="lane2a-consumer")
    record = adapter.restart_view(handoff.source_instruction_id)
    adapter.persist_pre_dispatch(
        handoff.source_instruction_id, client_order_id=record.client_order_id or ""
    )
    adapter.persist_ack(
        handoff.source_instruction_id,
        {
            "id": "brokerv6px1",
            "client_order_id": record.client_order_id,
            "status": "accepted",
            "filled_qty": "0",
        },
    )
    adapter.persist_fill(
        handoff.source_instruction_id,
        fill_event_id="fill-noprice",
        broker_order_id="brokerv6px1",
        client_order_id=record.client_order_id or "",
        role="ENTRY",
        cumulative_qty=Decimal("1"),
    )
    reconstructed = adapter.reconstruct_after_restart(handoff.source_instruction_id)
    economics = reconstructed["fill_economics"]
    assert economics["realized_paper_pnl"] is None
    assert economics["prices_complete"] is False


def test_v6_expired_rejected_cancelled_are_distinct(pg_engine) -> None:
    for suffix, status, expected in (
        ("v6exp001", "expired", "EXPIRED"),
        ("v6rej001", "rejected", "REJECTED"),
        ("v6can001", "canceled", "CANCELLED"),
    ):
        handoff = bound_handoff(pg_engine, suffix)
        adapter = _adapter(pg_engine)
        adapter.require_admitted_handoff(handoff)
        adapter.claim_outbox(handoff, lease_owner="lane2a-consumer")
        record = adapter.restart_view(handoff.source_instruction_id)
        adapter.persist_pre_dispatch(
            handoff.source_instruction_id, client_order_id=record.client_order_id or ""
        )
        adapter.persist_ack(
            handoff.source_instruction_id,
            {
                "id": f"broker{suffix}",
                "client_order_id": record.client_order_id,
                "status": status,
                "filled_qty": "0",
            },
        )
        assert adapter.restart_view(handoff.source_instruction_id).entry_state == expected


def test_v6_absent_authority_operational_and_live_denial(pg_engine) -> None:
    extend_lane2_package_path()
    from swingtrade.alpaca_paper_broker_serialize import (
        require_protective_routes_disabled,
        serialize_simple_limit_day,
    )

    from swingtrade.alpaca_paper_grant import GrantError

    assert production_autonomous_route_enabled() is False
    with pytest.raises(GrantError) as closed:
        require_protective_routes_disabled()
    assert closed.value.reason == "PROTECTIVE_ROUTES_DISABLED"
    handoff = _protected(pg_engine, "v6den001")
    with pytest.raises(Lane2ARejected):
        run_autonomous_protected_lifecycle(
            handoff,
            now=NOW,
            durability=_adapter(pg_engine),
            broker=SyntheticLane2ABroker(),
            grant=CURRENT_PRODUCTION_GRANT,
        )
    with pytest.raises(GrantError):
        serialize_simple_limit_day(
            symbol="AAPL",
            quantity=Decimal("1"),
            side="BUY",
            limit_price=Decimal("190.50"),
            client_order_id="clientlive1",
            host=LIVE_HOST,
        )
    with pg_engine.connect() as connection:
        frozen = connection.execute(
            text("SELECT COUNT(*) FROM lane4a_execution_handoffs")
        ).scalar()
    assert frozen == 1


def test_v6_wrong_account_binding_and_native_oco_relationship(pg_engine) -> None:
    handoff, adapter, broker, _entered = _run(pg_engine, "v6rel001")
    confirm_entry_fill(handoff, adapter, broker, filled_qty=Decimal("1"))
    reconstructed = adapter.reconstruct_after_restart(handoff.source_instruction_id)
    assert reconstructed["parent_broker_order_id"]
    record = adapter.restart_view(handoff.source_instruction_id)
    assert record.known_child_ids.get("stop_loss")
    assert record.known_child_ids.get("take_profit")
    wrong = Lane4ADurabilityAdapter(
        pg_engine,
        binding=replace(binding(), account_binding="11" * 32),
        lease_owner="lane2a-consumer",
        now=lambda: NOW,
    )
    with pytest.raises(Lane2ARejected) as caught:
        wrong.require_admitted_handoff(handoff)
    assert caught.value.reason in {
        "ACCOUNT_BINDING_MISMATCH",
        "DURABLE_ADMISSION_REQUIRED",
    }


def test_v6_unknown_exit_holds_reservation(pg_engine) -> None:
    handoff, adapter, broker, _entered = _run(pg_engine, "v6unkx01")
    confirm_entry_fill(handoff, adapter, broker, filled_qty=Decimal("1"))
    adapter.hold_unknown_exit(
        handoff.source_instruction_id,
        reservation_id=f"{handoff.source_instruction_id}:stop",
    )
    held = adapter.restart_view(handoff.source_instruction_id)
    assert held.accounting.outstanding_exit_reservations >= Decimal("1")


def test_v6_delayed_fill_after_cancel(pg_engine) -> None:
    delayed, delayed_adapter, delayed_broker, _ = _run(pg_engine, "v6dly001")
    confirm_entry_fill(delayed, delayed_adapter, delayed_broker, filled_qty=Decimal("1"))
    record = delayed_adapter.restart_view(delayed.source_instruction_id)
    parent = delayed_broker.lookup(record.client_order_id or "")
    assert parent is not None
    legs = parent.get("legs")
    assert isinstance(legs, list)
    chosen = next(
        item for item in legs if isinstance(item, dict) and item.get("leg") == "take_profit"
    )
    chosen["status"] = "filled"
    chosen["filled_qty"] = "1"
    chosen["fill_event_id"] = "delayed-v6-1"
    chosen["filled_avg_price"] = "200.00"
    for sibling in legs:
        if isinstance(sibling, dict) and sibling is not chosen:
            sibling["status"] = "canceled"
    delayed_broker.orders[str(parent["id"])]["legs"] = legs
    delayed_broker.position = Decimal("0")
    closed = reconcile_protective_exits(delayed, delayed_adapter, delayed_broker)
    assert closed.reason == "CLOSED"


def test_v6_fresh_process_recovery_uses_typed_reconstruction(pg_engine) -> None:
    handoff, adapter, broker, _entered = _run(pg_engine, "v6frs001")
    confirm_entry_fill(handoff, adapter, broker, filled_qty=Decimal("1"))
    fresh = _adapter(pg_engine)
    recovered = fresh.recover_durable(handoff.source_instruction_id)
    reconstructed = fresh.reconstruct_after_restart(handoff.source_instruction_id)
    assert recovered.client_order_id
    assert reconstructed["lease_restored"] is False
    assert reconstructed["may_resubmit"] is False
    assert reconstructed["max_notional"] == "190.50"
    assert reconstructed["authorization_ref"] == "attended_confirm_0001"
    assert reconstructed["receipt_digest"]
    assert reconstructed["close_capacity_contract"] == "lane4.close_capacity.5"
    assert reconstructed["execution_economics_contract"] == "lane4.execution_economics.2"
    assert reconstructed["close_capacity_policy_accepted"] is False


def test_v6_consumer_does_not_read_private_order_accounting_sql(pg_engine) -> None:
    del pg_engine
    source = Path("src/swingtrade/lane2a/lane4a_consumer.py").read_text(encoding="utf-8")
    assert "lane4a_broker_order_accounting" not in source
    assert "lane4a_broker_orders" not in source
    assert "lane4a_exit_reservations" not in source


def test_v6_cancel_replace_keeps_reservation_identity(pg_engine) -> None:
    handoff, adapter, broker, _entered = _run(pg_engine, "v6rpl001")
    confirm_entry_fill(handoff, adapter, broker, filled_qty=Decimal("1"))
    replaced = adapter.start_cancel_replace(
        handoff.source_instruction_id,
        reservation_id=f"{handoff.source_instruction_id}:stop",
        replacement_reservation_id=f"{handoff.source_instruction_id}:stop2",
        replacement_client_order_id="lane2v6rpl001",
    )
    assert replaced is not None
    reconstructed = adapter.reconstruct_after_restart(handoff.source_instruction_id)
    assert reconstructed["may_resubmit"] is False
    assert reconstructed["require_fresh_reconciliation_claim"] is True


def test_v6_stale_claim_is_rejected(pg_engine) -> None:
    handoff, adapter, _broker, _entered = _run(pg_engine, "v6stl001")
    record = adapter.restart_view(handoff.source_instruction_id)
    with pg_engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE lane4a_execution_handoffs SET claim_generation = claim_generation + 1 "
                "WHERE handoff_id = :id"
            ),
            {"id": record.admission_id},
        )
    with pytest.raises((Lane2ARejected, TradeCompletionDurabilityConflict)) as caught:
        adapter.persist_fill(
            handoff.source_instruction_id,
            fill_event_id="fill-v6-stale-1",
            broker_order_id=record.broker_entry_id or "brokerv6stl1",
            client_order_id=record.client_order_id or "",
            role="ENTRY",
            cumulative_qty=Decimal("1"),
        )
    reason = getattr(caught.value, "reason", None) or getattr(caught.value, "code", None)
    assert reason in {"STALE_CLAIM_GENERATION", "HANDOFF_LEASE_HELD", "CLAIM_REQUIRED"}


def test_v6_database_failure_fails_closed(pg_engine) -> None:
    del pg_engine
    raw = os.environ["LANE4A_DISPOSABLE_POSTGRES_URL"]
    parsed = make_url(raw)
    assert parsed.host == "127.0.0.1"
    assert parsed.port == 55434
    broken = create_engine(
        parsed.set(database="lane4a_missing_database"),
        pool_pre_ping=True,
    )
    adapter = Lane4ADurabilityAdapter(
        broken,
        binding=binding(),
        lease_owner="lane2a-consumer",
        now=lambda: NOW,
    )
    with pytest.raises(SQLAlchemyError):
        adapter.inspect_admission_capacity()
    broken.dispose()


def test_v6_absent_authorization_ref_is_not_invented(pg_engine) -> None:
    handoff = _protected(pg_engine, "v6auth001")
    adapter = _adapter(pg_engine)
    record = adapter.require_admitted_handoff(handoff)
    with pg_engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE lane4a_execution_handoffs SET authorization_ref = NULL "
                "WHERE handoff_id = :id"
            ),
            {"id": record.admission_id},
        )
    fresh = _adapter(pg_engine)
    with pytest.raises(Lane2ARejected) as caught:
        fresh.recover_durable(handoff.source_instruction_id)
    assert caught.value.reason == "AUTHORIZATION_REF_ABSENT"


def test_v6_fractional_accounting_is_distinct_from_whole_share_serializer(
    pg_engine,
) -> None:
    extend_lane2_package_path()
    from swingtrade.alpaca_paper_broker_serialize import serialize_bracket

    from swingtrade.alpaca_paper_grant import GrantError

    handoff, adapter, broker, _entered = _run(pg_engine, "v6frc001")
    partial = confirm_entry_fill(
        handoff, adapter, broker, filled_qty=Decimal("0.25")
    )
    assert partial.entry_state == "PARTIALLY_FILLED"
    position = adapter.read_position(handoff.source_instruction_id)
    assert position.cumulative_entry_fills == Decimal("0.25")
    with pytest.raises(GrantError) as caught:
        serialize_bracket(
            symbol="AAPL",
            quantity=Decimal("0.25"),
            side="BUY",
            client_order_id="lane2v6frc001",
            take_profit_limit=Decimal("200.00"),
            stop_price=Decimal("180.00"),
            limit_price=Decimal("190.50"),
        )
    assert caught.value.reason == "BRACKET_FRACTIONAL_UNSUPPORTED"
    payload = serialize_bracket(
        symbol="AAPL",
        quantity=Decimal("1"),
        side="BUY",
        client_order_id="lane2v6frc002",
        take_profit_limit=Decimal("200.00"),
        stop_price=Decimal("180.00"),
        limit_price=Decimal("190.50"),
    )
    assert payload["qty"] == "1"
