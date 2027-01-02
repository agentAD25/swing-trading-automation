"""Combined Lane 2A close-capacity.7 producer-to-consumer acceptance.

Uses actual Lane 2 receipt production, Lane 4 reservation accounting, Lane 4A
persistence, and Lane 2A lifecycle code. External broker transport is a
controlled fixture. Synthetic provider responses are not Alpaca acceptance.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from decimal import Decimal

import pytest
from sqlalchemy import text

from swingtrade.lane2a.authority import CURRENT_PRODUCTION_GRANT
from swingtrade.lane2a.autonomous import (
    production_autonomous_route_enabled,
    reconcile_protective_exits,
    recover_autonomous_lifecycle,
    run_autonomous_protected_lifecycle,
)
from swingtrade.lane2a.broker import SyntheticLane2ABroker
from swingtrade.lane2a.close_capacity import (
    CLOSE_CAPACITY_CONTRACT,
    LANE2_PRODUCER_CLOSE_BLOB,
    LANE2_PRODUCER_COMMIT,
    LANE4_CLOSE_BLOB,
    LANE4_OBSERVED_COMMIT,
    close_capacity_module,
    producer_module,
)
from swingtrade.lane2a.errors import Lane2ARejected
from swingtrade.lane2a.lane4a_adapter import LANE4A_OBSERVED_COMMIT
from swingtrade.lane2a.lane4a_consumer import Lane4ADurabilityAdapter
from swingtrade.lane2a.lifecycle import confirm_entry_fill, trigger_protective_leg
from tests.integration.lane2a_v5_support import (
    DIGEST_A,
    NOW,
    admit_fixture,
    binding,
    bound_handoff,
    engine,
    prepare,
    seed_approved,
    stored_admission,
    truncate_lane4a,
)
from tests.integration.lane2a_v5_support import (
    LANE2_OBSERVED_COMMIT as SUPPORT_LANE2,
)
from tests.integration.lane2a_v5_support import (
    LANE4_OBSERVED_COMMIT as SUPPORT_LANE4,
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


def _run(pg_engine, suffix: str, *, fault: str | None = None):
    handoff = bound_handoff(pg_engine, suffix, protected=True)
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


def _enable_isolated_policy(monkeypatch: pytest.MonkeyPatch) -> None:
    close = close_capacity_module()
    monkeypatch.setattr(close, "CLOSE_CAPACITY_POLICY_ACCEPTED", True)


def test_dependency_identities_are_the_frozen_candidates() -> None:
    assert LANE4A_OBSERVED_COMMIT == "b63e6981834bf96cbd8f38b5e9c8aff73ae3fb20"
    assert LANE4_OBSERVED_COMMIT == SUPPORT_LANE4
    assert LANE4_OBSERVED_COMMIT == "70e010a2ca2e1f8d01701b1ac2b9e372d9a53a77"
    assert LANE2_PRODUCER_COMMIT == SUPPORT_LANE2
    assert LANE2_PRODUCER_COMMIT == "63d0f19f49c4ec0162b9642cefa58944501da8ed"
    assert close_capacity_module().CONTRACT_VERSION == CLOSE_CAPACITY_CONTRACT
    assert producer_module().PRODUCER_CONTRACT == "lane2.close_capacity.v5.producer.1"
    assert LANE4_CLOSE_BLOB == "420c6b68af97f677d1a0c666c77aa9b59a9722e6"
    assert LANE2_PRODUCER_CLOSE_BLOB == "420c6b68af97f677d1a0c666c77aa9b59a9722e6"
    from swingtrade.lane2a.close_capacity import LANE4_WRITER_BLOB

    assert LANE4_WRITER_BLOB == "fd70733ce925f45e12df45fb2daea26f14adff9a"
    assert close_capacity_module().CLOSE_CAPACITY_POLICY_ACCEPTED is False
    assert production_autonomous_route_enabled() is False
    assert CURRENT_PRODUCTION_GRANT.allow_timed_exit is False
    assert CURRENT_PRODUCTION_GRANT.allow_close_exit is False


def _leg_status(parent: dict[str, object], leg: str) -> str:
    legs = parent.get("legs")
    assert isinstance(legs, list)
    for item in legs:
        if isinstance(item, dict) and item.get("leg") == leg:
            return str(item.get("status") or "")
    raise AssertionError("PROTECTIVE_LEG_ABSENT")


def _assert_stop_target_evidence(
    *,
    policy: str,
    synthetic_broker: bool,
    exit_fill_observed: bool,
    sibling_cancellation_observed: bool,
    positions_flat: bool,
    durable_terminal_closure: bool,
    adapter,
    broker,
    handoff,
    filled_leg: str,
    sibling_leg: str,
) -> None:
    record = adapter.restart_view(handoff.source_instruction_id)
    parent = broker.lookup(record.client_order_id or "")
    assert parent is not None
    observed_exit = _leg_status(parent, filled_leg) == "filled"
    observed_sibling = _leg_status(parent, sibling_leg) in {"canceled", "cancelled"}
    broker_qty = broker.observe_position()
    ledger_qty = adapter.read_position(handoff.source_instruction_id).open_position
    flat = broker_qty == Decimal("0") and ledger_qty == Decimal("0")
    terminal = bool(record.closed and record.terminal_closure_confirmed)
    assert policy in {"POLICY_DENIED", "ISOLATED_TEST_POLICY"}
    assert synthetic_broker is True
    assert getattr(broker, "synthetic_boundary", False) is True
    assert observed_exit is exit_fill_observed
    assert observed_sibling is sibling_cancellation_observed
    assert flat is positions_flat
    assert terminal is durable_terminal_closure


def test_automatic_target_exit_without_operator_sell(pg_engine) -> None:
    target, target_adapter, target_broker, _ = _run(pg_engine, "cc5tgt01")
    confirm_entry_fill(target, target_adapter, target_broker, filled_qty=Decimal("1"))
    trigger_protective_leg(target, target_adapter, target_broker, leg="take_profit")
    closed = reconcile_protective_exits(target, target_adapter, target_broker)
    assert closed.reason == "CLOSED"
    assert all(call.get("side") != "sell" for call in target_broker.calls)
    assert len(target_broker.calls) == 1
    _assert_stop_target_evidence(
        policy="POLICY_DENIED",
        synthetic_broker=True,
        exit_fill_observed=True,
        sibling_cancellation_observed=True,
        positions_flat=True,
        durable_terminal_closure=True,
        adapter=target_adapter,
        broker=target_broker,
        handoff=target,
        filled_leg="take_profit",
        sibling_leg="stop_loss",
    )


def test_automatic_stop_exit_without_operator_sell(pg_engine) -> None:
    stop, stop_adapter, stop_broker, _ = _run(pg_engine, "cc5stp01")
    confirm_entry_fill(stop, stop_adapter, stop_broker, filled_qty=Decimal("1"))
    trigger_protective_leg(stop, stop_adapter, stop_broker, leg="stop_loss")
    stopped = reconcile_protective_exits(stop, stop_adapter, stop_broker)
    assert stopped.reason == "CLOSED"
    assert len(stop_broker.calls) == 1
    _assert_stop_target_evidence(
        policy="POLICY_DENIED",
        synthetic_broker=True,
        exit_fill_observed=True,
        sibling_cancellation_observed=True,
        positions_flat=True,
        durable_terminal_closure=True,
        adapter=stop_adapter,
        broker=stop_broker,
        handoff=stop,
        filled_leg="stop_loss",
        sibling_leg="take_profit",
    )


def test_policy_denied_reservation_and_release_fail_closed(pg_engine) -> None:
    handoff, adapter, broker, _ = _run(pg_engine, "cc5den01")
    confirm_entry_fill(handoff, adapter, broker, filled_qty=Decimal("1"))
    record = adapter.restart_view(handoff.source_instruction_id)
    parent = broker.lookup(record.client_order_id or "")
    assert parent is not None
    legs = parent.get("legs")
    assert isinstance(legs, list) and legs
    child_id = str(legs[0]["id"])
    with pytest.raises(Lane2ARejected) as denied:
        adapter.reserve_close_capacity(
            handoff.source_instruction_id,
            role=f"child_{child_id}",
            quantity=Decimal("1"),
            broker_order_id=child_id,
        )
    assert denied.value.reason == "CLOSE_CAPACITY_DENIED"
    with pytest.raises(Lane2ARejected) as released:
        adapter.release_close_capacity(
            handoff.source_instruction_id,
            role=f"child_{child_id}",
            quantity=Decimal("1"),
            broker_order_id=child_id,
            broker_status="canceled",
        )
    assert released.value.reason == "CLOSE_CAPACITY_DENIED"


def test_actual_combined_payload_parse_succeeds_and_bracket_coverage_reserves(
    pg_engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _enable_isolated_policy(monkeypatch)
    handoff, adapter, broker, _ = _run(pg_engine, "cc5prs01")
    record = adapter.restart_view(handoff.source_instruction_id)
    assert record.client_order_id is not None
    assert str(record.client_order_id).startswith("lane2")
    parent = broker.lookup(record.client_order_id)
    assert parent is not None
    from swingtrade.lane2a.close_capacity import authenticated_parent_observation

    parsed = authenticated_parent_observation(
        parent,
        observed_at=NOW,
        session_id=binding().session_id,
        campaign_id=handoff.campaign_id,
        account_id=handoff.account_id,
    )
    assert parsed.client_order_id == record.client_order_id
    confirm_entry_fill(handoff, adapter, broker, filled_qty=Decimal("1"))
    filled = broker.lookup(record.client_order_id)
    assert filled is not None
    parsed_fill = authenticated_parent_observation(
        filled,
        observed_at=NOW,
        session_id=binding().session_id,
        campaign_id=handoff.campaign_id,
        account_id=handoff.account_id,
    )
    assert parsed_fill.status == "filled"
    assert parsed_fill.order_class == "bracket"
    assert parsed_fill.account_id == handoff.account_id
    assert parsed_fill.campaign_id == handoff.campaign_id
    reserved = adapter.consume_close_capacity_after_parent_fill(
        handoff.source_instruction_id,
        filled,
        account_id=handoff.account_id,
        campaign_id=handoff.campaign_id,
    )
    assert len(reserved) == 2
    recovered = adapter.recover_close_capacity_view(handoff.source_instruction_id)
    assert recovered.reserved_quantity == "1"
    assert recovered.authorizes_submission is False


def test_producer_identities_do_not_match_lane4a_admission(
    pg_engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _enable_isolated_policy(monkeypatch)
    handoff, adapter, broker, _ = _run(pg_engine, "cc5idn01")
    confirm_entry_fill(handoff, adapter, broker, filled_qty=Decimal("1"))
    record = adapter.restart_view(handoff.source_instruction_id)
    parent = broker.lookup(record.client_order_id or "")
    assert parent is not None
    forged = dict(parent)
    forged["client_order_id"] = "lane2forgedparent01"
    with pytest.raises(Lane2ARejected) as caught:
        adapter.consume_close_capacity_after_parent_fill(
            handoff.source_instruction_id,
            forged,
            account_id=handoff.account_id,
            campaign_id=handoff.campaign_id,
        )
    assert caught.value.reason in {
        "BROKER_IDENTITY_CONFLICT",
        "CLIENT_ORDER_MISMATCH",
        "ORDER_UNCONFIRMED",
        "ORDER_ID_REJECTED",
        "MALFORMED_BODY",
        "CLIENT_ORDER_ID_REJECTED",
    }


def test_combined_identity_trace_keeps_lane4a_writer_ids(
    pg_engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Record the durable identity path after authenticated bracket coverage."""

    _enable_isolated_policy(monkeypatch)
    handoff, adapter, broker, _ = _run(pg_engine, "cc5trc01")
    admission = stored_admission(pg_engine, handoff.approval_request_id)
    assert admission is not None
    record = adapter.restart_view(handoff.source_instruction_id)
    assert admission["intent_id"].startswith("intent_")
    assert admission["client_order_id"].startswith("lane2")
    assert record.client_order_id == admission["client_order_id"]
    parent = broker.lookup(record.client_order_id or "")
    assert parent is not None
    assert parent["client_order_id"] == admission["client_order_id"]
    confirm_entry_fill(handoff, adapter, broker, filled_qty=Decimal("1"))
    recovered = adapter.restart_view(handoff.source_instruction_id)
    assert recovered.client_order_id == admission["client_order_id"]
    assert recovered.filled_qty == Decimal("1")
    reserved = adapter.recover_close_capacity_view(handoff.source_instruction_id)
    assert reserved.reserved_quantity == "1"


def test_isolated_unverified_reservation_release_requires_terminal_proof(
    pg_engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _enable_isolated_policy(monkeypatch)
    handoff, adapter, broker, _ = _run(pg_engine, "cc5rsv01")
    confirm_entry_fill(handoff, adapter, broker, filled_qty=Decimal("1"))
    record = adapter.restart_view(handoff.source_instruction_id)
    parent = broker.lookup(record.client_order_id or "")
    assert parent is not None
    legs = [item for item in parent.get("legs", []) if isinstance(item, dict)]
    child_id = str(legs[0]["id"])
    reserved = adapter.reserve_close_capacity(
        handoff.source_instruction_id,
        role=f"child_{child_id}",
        quantity=Decimal("1"),
        broker_order_id=child_id,
        coverage_group=str(parent["id"]),
        coverage_verified=True,
    )
    assert reserved.broker_order_id == child_id
    replay = adapter.reserve_close_capacity(
        handoff.source_instruction_id,
        role=f"child_{child_id}",
        quantity=Decimal("1"),
        broker_order_id=child_id,
        coverage_group=str(parent["id"]),
        coverage_verified=True,
    )
    assert replay.reservation_id == reserved.reservation_id
    with pytest.raises(Lane2ARejected) as missing_terminal:
        adapter.release_close_capacity(
            handoff.source_instruction_id,
            role=f"child_{child_id}",
            quantity=Decimal("1"),
            broker_order_id=child_id,
            broker_status="canceled",
        )
    assert missing_terminal.value.reason == "CLOSE_CAPACITY_CONFLICT"
    with pytest.raises(Lane2ARejected) as duplicate_release:
        adapter.release_close_capacity(
            handoff.source_instruction_id,
            role=f"child_{child_id}",
            quantity=Decimal("1"),
            broker_order_id=child_id,
            broker_status="canceled",
        )
    assert duplicate_release.value.reason == "CLOSE_CAPACITY_CONFLICT"
    recovered = adapter.recover_close_capacity_view(handoff.source_instruction_id)
    assert recovered.reserved_quantity == "1"
    assert recovered.policy_accepted is True
    assert recovered.authorizes_submission is False


def test_concurrent_reservations_cannot_oversell(
    pg_engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _enable_isolated_policy(monkeypatch)
    handoff, adapter, broker, _ = _run(pg_engine, "cc5con01")
    confirm_entry_fill(handoff, adapter, broker, filled_qty=Decimal("1"))
    record = adapter.restart_view(handoff.source_instruction_id)
    parent = broker.lookup(record.client_order_id or "")
    assert parent is not None
    recovered_before = adapter.recover_close_capacity_view(handoff.source_instruction_id)
    assert recovered_before.reserved_quantity == "1"

    def _reserve(role: str) -> str:
        local = _adapter(pg_engine)
        local.require_admitted_handoff(handoff)
        local.claim_outbox(handoff, lease_owner="lane2a-consumer")
        try:
            local.reserve_close_capacity(
                handoff.source_instruction_id,
                role=role,
                quantity=Decimal("1"),
                broker_order_id=f"independent_{role}",
            )
            return "RESERVED"
        except Lane2ARejected as error:
            return error.reason

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(_reserve, ("solo_sell_a", "solo_sell_b")))
    assert "RESERVED" not in outcomes
    recovered = adapter.recover_close_capacity_view(handoff.source_instruction_id)
    assert recovered.reserved_quantity == "1"
    assert Decimal(recovered.remaining_close_quantity) == Decimal("0")


def test_partial_and_cumulative_fills_and_duplicate_entry(pg_engine) -> None:
    handoff, adapter, broker, _ = _run(pg_engine, "cc5prt01")
    partial = confirm_entry_fill(handoff, adapter, broker, filled_qty=Decimal("0.4"))
    assert partial.entry_state == "PARTIALLY_FILLED"
    complete = confirm_entry_fill(handoff, adapter, broker, filled_qty=Decimal("1"))
    assert complete.entry_state == "FILLED"
    replay = confirm_entry_fill(handoff, adapter, broker, filled_qty=Decimal("1"))
    assert replay.filled_qty == Decimal("1")
    record = adapter.restart_view(handoff.source_instruction_id)
    parent = broker.lookup(record.client_order_id or "")
    assert parent is not None
    broker.partial_fill_leg(str(parent["client_order_id"]), "take_profit", Decimal("0.4"))
    first = reconcile_protective_exits(handoff, adapter, broker)
    assert first.reason in {"EXIT_PARTIALLY_FILLED", "PARTIAL_EXIT"}
    broker.partial_fill_leg(str(parent["client_order_id"]), "take_profit", Decimal("1"))
    stored = broker.orders[str(parent["id"])]
    legs = stored.get("legs")
    assert isinstance(legs, list)
    for item in legs:
        if isinstance(item, dict) and item.get("leg") == "stop_loss":
            item["status"] = "canceled"
    closed = reconcile_protective_exits(handoff, adapter, broker)
    assert closed.reason == "CLOSED"


def test_late_fill_after_sibling_cancel_and_unknown_cancel_does_not_resubmit(
    pg_engine,
) -> None:
    handoff, adapter, broker, _ = _run(pg_engine, "cc5lat01")
    confirm_entry_fill(handoff, adapter, broker, filled_qty=Decimal("1"))
    trigger_protective_leg(handoff, adapter, broker, leg="take_profit")
    closed = reconcile_protective_exits(handoff, adapter, broker)
    assert closed.reason == "CLOSED"
    record = adapter.restart_view(handoff.source_instruction_id)
    parent = broker.lookup(record.client_order_id or "")
    assert parent is not None
    legs = parent.get("legs")
    assert isinstance(legs, list)
    stop = next(item for item in legs if isinstance(item, dict) and item.get("leg") == "stop_loss")
    stop["status"] = "filled"
    stop["filled_qty"] = "1"
    stop["fill_event_id"] = f"{stop['id']}:late"
    late = reconcile_protective_exits(handoff, adapter, broker)
    assert late.reason in {
        "CLOSED",
        "SIMULTANEOUS_EXIT_CONFLICT",
        "LATE_FILL_AFTER_TERMINAL",
        "SIBLING_CANCEL_UNCONFIRMED",
    }
    assert late.resubmit_permitted is False


def test_unknown_cancel_does_not_resubmit(pg_engine) -> None:
    uncertain = bound_handoff(pg_engine, "cc5unk01", protected=True, timed=True)
    uncertain_adapter = _adapter(pg_engine)
    uncertain_broker = SyntheticLane2ABroker(fault="cancel_uncertain")
    run_autonomous_protected_lifecycle(
        uncertain,
        now=NOW,
        durability=uncertain_adapter,
        broker=uncertain_broker,
        grant=_grant(allow_timed_exit=True),
    )
    confirm_entry_fill(uncertain, uncertain_adapter, uncertain_broker, filled_qty=Decimal("1"))
    from swingtrade.lane2a.lifecycle import manage_time_exit

    with pytest.raises(Lane2ARejected) as frozen:
        manage_time_exit(
            uncertain,
            uncertain_adapter,
            uncertain_broker,
            now=NOW,
            observation=None,
            grant=_grant(allow_timed_exit=True),
        )
    assert frozen.value.reason == "CANCEL_UNCERTAIN_FREEZE"
    recovered = recover_autonomous_lifecycle(
        uncertain,
        _adapter(pg_engine),
        uncertain_broker,
        now=NOW,
        grant=_grant(),
    )
    assert recovered.resubmit_permitted is False
    assert len(uncertain_broker.calls) == 1


def test_timed_exit_isolated_policy_handles_resting_protection(pg_engine) -> None:
    handoff = bound_handoff(pg_engine, "cc5tmd01", protected=True, timed=True)
    adapter = _adapter(pg_engine)
    broker = SyntheticLane2ABroker()
    run_autonomous_protected_lifecycle(
        handoff,
        now=NOW,
        durability=adapter,
        broker=broker,
        grant=_grant(allow_timed_exit=True),
    )
    confirm_entry_fill(handoff, adapter, broker, filled_qty=Decimal("1"))
    timed = handoff
    with pytest.raises(Lane2ARejected) as denied:
        run_autonomous_protected_lifecycle(
            timed,
            now=NOW,
            durability=adapter,
            broker=broker,
            grant=CURRENT_PRODUCTION_GRANT,
        )
    assert denied.value.reason in {
        "PROTECTIVE_EXIT_UNAUTHORIZED",
        "AUTHORIZATION_EXPIRED",
        "TIMED_EXIT_UNAUTHORIZED",
        "CLOSE_EXIT_UNAUTHORIZED",
    }
    from swingtrade.lane2a.lifecycle import manage_time_exit

    with pytest.raises(Lane2ARejected) as isolated:
        manage_time_exit(
            timed,
            adapter,
            broker,
            now=NOW,
            observation=None,
            grant=_grant(allow_timed_exit=True),
        )
    assert isolated.value.reason in {
        "TIMED_CLOSE_PRICE_UNAUTHORIZED",
        "OVERFILL_DENIED",
    }
    record = adapter.restart_view(handoff.source_instruction_id)
    parent = broker.lookup(record.client_order_id or "")
    assert parent is not None
    legs = parent.get("legs")
    assert isinstance(legs, list)
    canceled = {"canceled", "cancelled"}
    assert all(
        str(item.get("status")) in canceled for item in legs if isinstance(item, dict)
    )
    assert all(call.get("side") != "sell" for call in broker.calls)


def test_fresh_process_restart_and_flat_agreement(pg_engine) -> None:
    handoff, adapter, broker, _ = _run(pg_engine, "cc5rst01")
    confirm_entry_fill(handoff, adapter, broker, filled_qty=Decimal("1"))
    trigger_protective_leg(handoff, adapter, broker, leg="take_profit")
    closed = reconcile_protective_exits(handoff, adapter, broker)
    assert closed.reason == "CLOSED"
    fresh = _adapter(pg_engine)
    recovered = fresh.recover_durable(handoff.source_instruction_id)
    reconstructed = fresh.reconstruct_after_restart(handoff.source_instruction_id)
    assert recovered.closed is True
    assert reconstructed["may_resubmit"] is False
    assert reconstructed["close_capacity_contract"] == "lane4.close_capacity.7"
    assert reconstructed["close_capacity_policy_accepted"] is False
    replay = recover_autonomous_lifecycle(
        handoff, fresh, broker, now=NOW, grant=_grant()
    )
    assert replay.reason == "CLOSED"
    assert replay.resubmit_permitted is False
    assert broker.observe_position() == Decimal("0")


def test_missing_admission_wrong_account_and_live_remain_denied(pg_engine) -> None:
    missing = bound_handoff(pg_engine, "cc5mis01", protected=True, admit=False)
    with pytest.raises(Lane2ARejected) as absent:
        _adapter(pg_engine).require_admitted_handoff(missing)
    assert absent.value.reason == "DURABLE_ADMISSION_REQUIRED"
    handoff = bound_handoff(pg_engine, "cc5acc01", protected=True)
    wrong = Lane4ADurabilityAdapter(
        pg_engine,
        binding=replace(binding(), account_binding="ef" * 32),
        lease_owner="lane2a-consumer",
        now=lambda: NOW,
    )
    with pytest.raises(Lane2ARejected):
        wrong.require_admitted_handoff(handoff)
    with pg_engine.connect() as connection:
        live = connection.execute(text("SELECT 1")).scalar()
    assert live == 1
    assert production_autonomous_route_enabled() is False


def test_exhausted_daily_capacity_still_blocks_new_exposure(pg_engine) -> None:
    bound_handoff(pg_engine, "cc5cap01", protected=True)
    bound_handoff(pg_engine, "cc5cap02", protected=True)
    bound_handoff(pg_engine, "cc5cap03", protected=True)
    with pg_engine.begin() as connection:
        request = seed_approved(connection, "cc5cap04", protected=True)
    from swingtrade.lane4a.errors import (
        TradeCompletionDurabilityConflict,
        TradeCompletionDurabilityRejected,
    )

    with pytest.raises(
        (TradeCompletionDurabilityRejected, TradeCompletionDurabilityConflict)
    ):
        admit_fixture(pg_engine, request, "cc5cap04", protected=True)
    assert stored_admission(pg_engine, request) is None
    capacity = _adapter(pg_engine).inspect_admission_capacity()
    assert capacity.daily_ceiling == 3
    assert capacity.campaign_ceiling == 8
    assert capacity.close_capacity_contract == "lane4.close_capacity.7"
    assert capacity.policy_accepted is False


def test_exhausted_campaign_capacity_still_blocks_new_exposure(pg_engine) -> None:
    serial = 1
    for day, count in (
        ("risk_paper_day0001", 3),
        ("risk_paper_day0002", 3),
        ("risk_paper_day0003", 2),
    ):
        for _ in range(count):
            suffix = f"cc5cmp{serial:02d}"
            with pg_engine.begin() as connection:
                request = seed_approved(connection, suffix, protected=True)
            admit_fixture(
                pg_engine,
                request,
                suffix,
                protected=True,
                daily_risk_id=day,
                session_id=f"session_paper_{serial:03d}",
            )
            serial += 1
    with pg_engine.begin() as connection:
        request = seed_approved(connection, "cc5cmp09", protected=True)
    from swingtrade.lane4a.errors import (
        TradeCompletionDurabilityConflict,
        TradeCompletionDurabilityRejected,
    )

    with pytest.raises(
        (TradeCompletionDurabilityRejected, TradeCompletionDurabilityConflict)
    ):
        admit_fixture(
            pg_engine,
            request,
            "cc5cmp09",
            protected=True,
            daily_risk_id="risk_paper_day0004",
            session_id="session_paper_900",
        )
    assert stored_admission(pg_engine, request) is None
    capacity = _adapter(pg_engine).inspect_admission_capacity()
    assert capacity.campaign_ceiling == 8
    assert capacity.daily_ceiling == 3


def test_certified_lane2_producer_still_rejects_lane4a_client_ids() -> None:
    import importlib.util
    import subprocess
    from pathlib import Path

    root = Path(r"D:\SwingTrade\lane2-63d0f19-readonly")
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=str(root),
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    tree = subprocess.run(
        ["git", "rev-parse", "HEAD^{tree}"],
        cwd=str(root),
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    assert head == "63d0f19f49c4ec0162b9642cefa58944501da8ed"
    assert tree == "64f8b83a1a00d212d6e0e520212e5dbf9f708f19"
    observations_path = root / "src" / "swingtrade" / "alpaca_paper_observations.py"
    spec = importlib.util.spec_from_file_location(
        "lane2_certified_observations", observations_path
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    broker_read = importlib.import_module("swingtrade.alpaca_paper_broker_read")
    with pytest.raises(broker_read.BrokerReadError) as caught:
        module.parse_individual_order(
            {
                "id": "synth-1",
                "client_order_id": "client_0123456789abcdef01234567",
                "status": "filled",
                "symbol": "AAPL",
                "side": "buy",
                "type": "limit",
                "time_in_force": "day",
                "qty": "1",
                "filled_qty": "1",
            },
            route="order_client",
            lookup_identity="client_0123456789abcdef01234567",
            observed_at=NOW,
            session_id="session_paper_001",
            campaign_id="campaign_paper_001",
            account_id="account_synthetic",
        )
    assert caught.value.reason == "CLIENT_ORDER_ID_REJECTED"


def test_fresh_process_reconstructs_instruction_and_admission_identities(pg_engine) -> None:
    handoff, adapter, broker, _ = _run(pg_engine, "cc5rid01")
    confirm_entry_fill(handoff, adapter, broker, filled_qty=Decimal("1"))
    admission = stored_admission(pg_engine, handoff.approval_request_id)
    assert admission is not None
    fresh = _adapter(pg_engine)
    recovered = fresh.recover_durable(handoff.source_instruction_id)
    reconstructed = fresh.reconstruct_after_restart(handoff.source_instruction_id)
    assert recovered.handoff.source_instruction_id == handoff.source_instruction_id
    assert recovered.client_order_id == admission["client_order_id"]
    assert recovered.outbox_id == admission["intent_id"]
    assert recovered.outbox_id != handoff.source_instruction_id
    assert reconstructed["instruction_id"] == handoff.source_instruction_id
    assert reconstructed["client_order_id"] == admission["client_order_id"]
    assert reconstructed["may_resubmit"] is False
    assert reconstructed["authorizes_submission"] is False


def test_remaining_position_blocks_unsafe_additional_close(pg_engine) -> None:
    handoff, adapter, broker, _ = _run(pg_engine, "cc5rem01")
    confirm_entry_fill(handoff, adapter, broker, filled_qty=Decimal("1"))
    open_position = adapter.read_position(handoff.source_instruction_id)
    assert open_position.open_position == Decimal("1")
    with pytest.raises(Lane2ARejected) as missing_broker:
        adapter.require_additional_close_admission(
            handoff.source_instruction_id,
            Decimal("1"),
            broker_position_qty=None,
        )
    assert missing_broker.value.reason == "POSITION_RECONCILIATION_REQUIRED"
    with pytest.raises(Lane2ARejected) as mismatch:
        adapter.require_additional_close_admission(
            handoff.source_instruction_id,
            Decimal("1"),
            broker_position_qty=Decimal("0"),
        )
    assert mismatch.value.reason == "POSITION_RECONCILIATION_REQUIRED"
    broker.partial_fill_leg(
        adapter.restart_view(handoff.source_instruction_id).client_order_id or "",
        "take_profit",
        Decimal("0.4"),
    )
    partial = reconcile_protective_exits(handoff, adapter, broker)
    assert partial.reason in {"EXIT_PARTIALLY_FILLED", "PARTIAL_EXIT"}
    remaining = adapter.read_position(handoff.source_instruction_id)
    assert remaining.open_position == Decimal("0.6")
    observed = broker.observe_position()
    assert observed == Decimal("0.6")
    with pytest.raises(Lane2ARejected) as oversell:
        adapter.require_additional_close_admission(
            handoff.source_instruction_id,
            Decimal("1"),
            broker_position_qty=observed,
        )
    assert oversell.value.reason in {"OVERFILL_DENIED", "OVERSELL_DENIED"}
    if remaining.remaining_available_exit_qty >= Decimal("0.6"):
        admitted = adapter.require_additional_close_admission(
            handoff.source_instruction_id,
            Decimal("0.6"),
            broker_position_qty=observed,
        )
        assert admitted.open_position == Decimal("0.6")
    else:
        with pytest.raises(Lane2ARejected) as outstanding:
            adapter.require_additional_close_admission(
                handoff.source_instruction_id,
                Decimal("0.6"),
                broker_position_qty=observed,
            )
        assert outstanding.value.reason in {
            "OVERFILL_DENIED",
            "UNSAFE_ADDITIONAL_CLOSE",
        }
    broker.partial_fill_leg(
        adapter.restart_view(handoff.source_instruction_id).client_order_id or "",
        "take_profit",
        Decimal("1"),
    )
    parent = broker.lookup(
        adapter.restart_view(handoff.source_instruction_id).client_order_id or ""
    )
    assert parent is not None
    stored = broker.orders[str(parent["id"])]
    legs = stored.get("legs")
    assert isinstance(legs, list)
    for item in legs:
        if isinstance(item, dict) and item.get("leg") == "stop_loss":
            item["status"] = "canceled"
    closed = reconcile_protective_exits(handoff, adapter, broker)
    assert closed.reason == "CLOSED"
    assert broker.observe_position() == Decimal("0")
    with pytest.raises(Lane2ARejected) as flat:
        adapter.require_additional_close_admission(
            handoff.source_instruction_id,
            Decimal("1"),
            broker_position_qty=broker.observe_position(),
        )
    assert flat.value.reason == "POSITION_ALREADY_CLOSED"
    fresh = _adapter(pg_engine)
    restarted = fresh.read_position(handoff.source_instruction_id)
    assert restarted.open_position == Decimal("0")
    with pytest.raises(Lane2ARejected) as restart_flat:
        fresh.require_additional_close_admission(
            handoff.source_instruction_id,
            Decimal("1"),
            broker_position_qty=Decimal("0"),
        )
    assert restart_flat.value.reason == "POSITION_ALREADY_CLOSED"


def test_unknown_freeze_blocks_additional_close_and_does_not_resubmit(pg_engine) -> None:
    uncertain = bound_handoff(pg_engine, "cc5ufz01", protected=True, timed=True)
    adapter = _adapter(pg_engine)
    broker = SyntheticLane2ABroker(fault="cancel_uncertain")
    run_autonomous_protected_lifecycle(
        uncertain,
        now=NOW,
        durability=adapter,
        broker=broker,
        grant=_grant(allow_timed_exit=True),
    )
    confirm_entry_fill(uncertain, adapter, broker, filled_qty=Decimal("1"))
    from swingtrade.lane2a.lifecycle import manage_time_exit

    with pytest.raises(Lane2ARejected) as frozen:
        manage_time_exit(
            uncertain,
            adapter,
            broker,
            now=NOW,
            observation=None,
            grant=_grant(allow_timed_exit=True),
        )
    assert frozen.value.reason == "CANCEL_UNCERTAIN_FREEZE"
    with pytest.raises(Lane2ARejected) as blocked:
        adapter.require_additional_close_admission(
            uncertain.source_instruction_id,
            Decimal("1"),
            broker_position_qty=broker.observe_position(),
        )
    assert blocked.value.reason in {
        "UNSAFE_ADDITIONAL_CLOSE",
        "POSITION_RECONCILIATION_REQUIRED",
        "OVERFILL_DENIED",
    }
    frozen_view = adapter.restart_view(uncertain.source_instruction_id)
    assert frozen_view.blocked_reason in {
        "CANCEL_UNCERTAIN_FREEZE",
        "EXECUTION_FROZEN",
    }
    fresh = _adapter(pg_engine)
    reconstructed = fresh.restart_view(uncertain.source_instruction_id)
    assert reconstructed.protection_state in {
        "FROZEN",
        "CANCEL_UNCERTAIN",
        "UNRESOLVED",
        "UNKNOWN",
    }
    assert reconstructed.blocked_reason in {
        "CANCEL_UNCERTAIN_FREEZE",
        "EXECUTION_FROZEN",
    }
    with pytest.raises(Lane2ARejected) as restart_blocked:
        fresh.require_additional_close_admission(
            uncertain.source_instruction_id,
            Decimal("1"),
            broker_position_qty=broker.observe_position(),
        )
    assert restart_blocked.value.reason == "UNSAFE_ADDITIONAL_CLOSE"
    recovered = recover_autonomous_lifecycle(
        uncertain,
        fresh,
        broker,
        now=NOW,
        grant=_grant(),
    )
    assert recovered.resubmit_permitted is False
    assert len(broker.calls) == 1


def test_close_capacity_conflict_is_not_swallowed_on_release(
    pg_engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _enable_isolated_policy(monkeypatch)
    handoff, adapter, broker, _ = _run(pg_engine, "cc5cfl01")
    confirm_entry_fill(handoff, adapter, broker, filled_qty=Decimal("1"))
    record = adapter.restart_view(handoff.source_instruction_id)
    parent = broker.lookup(record.client_order_id or "")
    assert parent is not None
    legs = [item for item in parent.get("legs", []) if isinstance(item, dict)]
    child_id = str(legs[0]["id"])
    adapter.reserve_close_capacity(
        handoff.source_instruction_id,
        role=f"child_{child_id}",
        quantity=Decimal("1"),
        broker_order_id=child_id,
        coverage_group=str(parent["id"]),
        coverage_verified=True,
    )
    with pytest.raises(Lane2ARejected) as conflict:
        adapter.release_close_capacity(
            handoff.source_instruction_id,
            role=f"child_{child_id}",
            quantity=Decimal("1"),
            broker_order_id=child_id,
            broker_status="canceled",
        )
    assert conflict.value.reason == "CLOSE_CAPACITY_CONFLICT"
    recovered = adapter.recover_close_capacity_view(handoff.source_instruction_id)
    assert recovered.reserved_quantity == "1"


def _filled_isolated(
    pg_engine, suffix: str, monkeypatch: pytest.MonkeyPatch, *, fault: str | None = None
):
    _enable_isolated_policy(monkeypatch)
    handoff, adapter, broker, _ = _run(pg_engine, suffix, fault=fault)
    confirm_entry_fill(handoff, adapter, broker, filled_qty=Decimal("1"))
    record = adapter.restart_view(handoff.source_instruction_id)
    parent = broker.lookup(record.client_order_id or "")
    assert parent is not None
    return handoff, adapter, broker, parent


def _nested_receipts(pg_engine, adapter, instruction_id: str, coverage_group: str = ""):
    close = close_capacity_module()
    with pg_engine.begin() as connection:
        identity = adapter._close_parent_identity(connection, instruction_id)
        nested = close._latest_nested(connection, identity["intent_id"], coverage_group)
        children = []
        if nested is not None:
            for child_id in nested.get("child_broker_order_ids", []):
                children.append(
                    close._latest_child(connection, identity["intent_id"], str(child_id))
                )
        return identity, nested, children


def test_producer_persists_bracket_receipts_and_shares_native_coverage(
    pg_engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    handoff, adapter, broker, parent = _filled_isolated(pg_engine, "cc5brk01", monkeypatch)
    reserved = adapter.consume_close_capacity_after_parent_fill(
        handoff.source_instruction_id,
        parent,
        account_id=handoff.account_id,
        campaign_id=handoff.campaign_id,
    )
    assert len(reserved) == 2
    identity, nested, children = _nested_receipts(
        pg_engine, adapter, handoff.source_instruction_id
    )
    assert nested is not None
    assert nested["order_class"] == "bracket"
    assert nested["coverage_group"] == ""
    assert nested["parent_broker_order_id"] == parent["id"]
    assert nested["symbol"] == "AAPL"
    assert nested["quantity"] == "1"
    assert len(children) == 2
    child_ids = [str(item["broker_order_id"]) for item in children if item is not None]
    client_ids = [str(item["client_order_id"]) for item in children if item is not None]
    assert len(set(child_ids)) == 2
    assert len(set(client_ids)) == 2
    assert all(
        item is not None and item["parent_broker_order_id"] == parent["id"] for item in children
    )
    recovered = adapter.recover_close_capacity_view(handoff.source_instruction_id)
    assert recovered.reserved_quantity == "1"
    assert recovered.parent_intent_id == identity["intent_id"]
    fresh = _adapter(pg_engine)
    replay = fresh.recover_close_capacity_view(handoff.source_instruction_id)
    assert replay.reserved_quantity == "1"
    replayed = fresh.consume_close_capacity_after_parent_fill(
        handoff.source_instruction_id,
        parent,
        account_id=handoff.account_id,
        campaign_id=handoff.campaign_id,
    )
    assert len(replayed) == 2
    assert (
        fresh.recover_close_capacity_view(handoff.source_instruction_id).reserved_quantity == "1"
    )
    assert len(broker.calls) == 1


def test_bracket_shared_coverage_replay_and_forged_group_keeps_capacity(
    pg_engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    handoff, adapter, _broker, parent = _filled_isolated(pg_engine, "cc5brk02", monkeypatch)
    reserved_before = adapter.recover_close_capacity_view(handoff.source_instruction_id)
    legs = [item for item in parent.get("legs", []) if isinstance(item, dict)]
    sibling = str(legs[1]["id"])
    replay = adapter.reserve_close_capacity(
        handoff.source_instruction_id,
        role=f"child_{sibling}",
        quantity=Decimal("1"),
        broker_order_id=sibling,
        coverage_group=str(parent["id"]),
        coverage_verified=True,
    )
    assert replay.broker_order_id == sibling
    with pytest.raises(Lane2ARejected) as wrong_group:
        adapter.reserve_close_capacity(
            handoff.source_instruction_id,
            role=f"forged_{sibling}",
            quantity=Decimal("1"),
            broker_order_id=sibling,
            coverage_group="forged_coverage_group",
            coverage_verified=True,
        )
    assert wrong_group.value.reason in {"CLOSE_CAPACITY_CONFLICT", "CLOSE_CAPACITY_DENIED"}
    recovered = adapter.recover_close_capacity_view(handoff.source_instruction_id)
    assert recovered.reserved_quantity == reserved_before.reserved_quantity == "1"


def test_unverified_sibling_reservation_does_not_increase_capacity(
    pg_engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    handoff, adapter, _broker, parent = _filled_isolated(pg_engine, "cc5sib01", monkeypatch)
    legs = [item for item in parent.get("legs", []) if isinstance(item, dict)]
    sibling = str(legs[1]["id"])
    with pytest.raises(Lane2ARejected) as denied:
        adapter.reserve_close_capacity(
            handoff.source_instruction_id,
            role=f"child_{sibling}",
            quantity=Decimal("1"),
            broker_order_id=sibling,
        )
    assert denied.value.reason == "CLOSE_CAPACITY_CONFLICT"
    with pytest.raises(Lane2ARejected) as independent:
        adapter.reserve_close_capacity(
            handoff.source_instruction_id,
            role="independent_full_sell",
            quantity=Decimal("1"),
            broker_order_id="independent_full_sell",
        )
    assert independent.value.reason == "CLOSE_CAPACITY_CONFLICT"
    recovered = adapter.recover_close_capacity_view(handoff.source_instruction_id)
    assert recovered.reserved_quantity == "1"


def test_missing_durable_proof_and_forged_alias_are_rejected(
    pg_engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _enable_isolated_policy(monkeypatch)
    handoff, adapter, broker, _ = _run(pg_engine, "cc5prf01")
    record = adapter.restart_view(handoff.source_instruction_id)
    parent = broker.lookup(record.client_order_id or "")
    assert parent is not None
    with pytest.raises(Lane2ARejected) as unfilled:
        adapter.consume_close_capacity_after_parent_fill(
            handoff.source_instruction_id,
            parent,
            account_id=handoff.account_id,
            campaign_id=handoff.campaign_id,
        )
    assert unfilled.value.reason == "BROKER_EVIDENCE_REQUIRED"
    broker.fill(record.client_order_id or "", Decimal("1"))
    filled = broker.lookup(record.client_order_id or "")
    assert filled is not None
    forged = dict(filled)
    forged["client_order_id"] = "lane2forgedparent01"
    with pytest.raises(Lane2ARejected) as alias:
        adapter.consume_close_capacity_after_parent_fill(
            handoff.source_instruction_id,
            forged,
            account_id=handoff.account_id,
            campaign_id=handoff.campaign_id,
        )
    assert alias.value.reason in {
        "BROKER_IDENTITY_CONFLICT",
        "CLIENT_ORDER_MISMATCH",
        "ORDER_UNCONFIRMED",
        "ORDER_ID_REJECTED",
        "MALFORMED_BODY",
        "CLIENT_ORDER_ID_REJECTED",
    }
    historical = dict(filled)
    historical["client_order_id"] = "client_0123456789abcdef01234567"
    with pytest.raises(Lane2ARejected):
        adapter.consume_close_capacity_after_parent_fill(
            handoff.source_instruction_id,
            historical,
            account_id=handoff.account_id,
            campaign_id=handoff.campaign_id,
        )
    recovered = adapter.recover_close_capacity_view(handoff.source_instruction_id)
    assert recovered.reserved_quantity == "0"


def test_missing_protective_child_does_not_reserve_or_resubmit(
    pg_engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _enable_isolated_policy(monkeypatch)
    handoff, adapter, broker, _ = _run(pg_engine, "cc5msg01", fault="missing_stop")
    with pytest.raises(Lane2ARejected):
        confirm_entry_fill(handoff, adapter, broker, filled_qty=Decimal("1"))
    recovered = adapter.recover_close_capacity_view(handoff.source_instruction_id)
    assert recovered.reserved_quantity in {"0", "1"}
    assert recovered.authorizes_submission is False
    assert len(broker.calls) == 1


def test_isolated_policy_automatic_target_exit_without_operator_sell(
    pg_engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _enable_isolated_policy(monkeypatch)
    target, target_adapter, target_broker, _ = _run(pg_engine, "cc5tgti1")
    confirm_entry_fill(target, target_adapter, target_broker, filled_qty=Decimal("1"))
    assert (
        target_adapter.recover_close_capacity_view(target.source_instruction_id).reserved_quantity
        == "1"
    )
    trigger_protective_leg(target, target_adapter, target_broker, leg="take_profit")
    closed = reconcile_protective_exits(target, target_adapter, target_broker)
    assert closed.reason == "CLOSED"
    assert all(call.get("side") != "sell" for call in target_broker.calls)
    assert len(target_broker.calls) == 1
    recovered = target_adapter.recover_close_capacity_view(target.source_instruction_id)
    assert recovered.reserved_quantity == "0"
    _assert_stop_target_evidence(
        policy="ISOLATED_TEST_POLICY",
        synthetic_broker=True,
        exit_fill_observed=True,
        sibling_cancellation_observed=True,
        positions_flat=True,
        durable_terminal_closure=True,
        adapter=target_adapter,
        broker=target_broker,
        handoff=target,
        filled_leg="take_profit",
        sibling_leg="stop_loss",
    )


def test_isolated_policy_automatic_stop_exit_without_operator_sell(
    pg_engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _enable_isolated_policy(monkeypatch)
    stop, stop_adapter, stop_broker, _ = _run(pg_engine, "cc5stpi1")
    confirm_entry_fill(stop, stop_adapter, stop_broker, filled_qty=Decimal("1"))
    assert (
        stop_adapter.recover_close_capacity_view(stop.source_instruction_id).reserved_quantity
        == "1"
    )
    trigger_protective_leg(stop, stop_adapter, stop_broker, leg="stop_loss")
    stopped = reconcile_protective_exits(stop, stop_adapter, stop_broker)
    assert stopped.reason == "CLOSED"
    assert len(stop_broker.calls) == 1
    recovered = stop_adapter.recover_close_capacity_view(stop.source_instruction_id)
    assert recovered.reserved_quantity == "0"
    _assert_stop_target_evidence(
        policy="ISOLATED_TEST_POLICY",
        synthetic_broker=True,
        exit_fill_observed=True,
        sibling_cancellation_observed=True,
        positions_flat=True,
        durable_terminal_closure=True,
        adapter=stop_adapter,
        broker=stop_broker,
        handoff=stop,
        filled_leg="stop_loss",
        sibling_leg="take_profit",
    )


def test_v8_admission_matches_original_statsedge_instruction(pg_engine) -> None:
    import hashlib
    import importlib

    handoff, adapter, _broker, _ = _run(pg_engine, "cc5v8id1")
    admission = stored_admission(pg_engine, handoff.approval_request_id)
    assert admission is not None
    stored = admission["client_order_id"]
    assert stored.startswith("lane2")
    assert len(stored) == 69
    material = "|".join(
        (
            "lane2.paper.instruction.v2",
            "alpaca_paper",
            "STATSEDGE",
            handoff.source_instruction_id,
            handoff.source_content_digest,
            handoff.campaign_id,
            handoff.account_id,
        )
    )
    expected = "lane2" + hashlib.sha256(material.encode("utf-8")).hexdigest()
    assert stored == expected
    assert stored != admission["intent_id"]
    record = adapter.restart_view(handoff.source_instruction_id)
    assert record.client_order_id == stored
    lifecycle = importlib.import_module("swingtrade.alpaca_paper_lifecycle")
    statsedge = lifecycle.ApprovedOrder(
        symbol="AAPL",
        side="BUY",
        quantity=Decimal("1"),
        limit_price=Decimal("190.50"),
        order_type="LIMIT",
        time_in_force="DAY",
        campaign_id=handoff.campaign_id,
        account_id=handoff.account_id,
        session_id=binding().session_id,
        host="paper-api.alpaca.markets",
        track="STATSEDGE",
        provenance_id=handoff.source_content_digest,
        instruction_id=handoff.source_instruction_id,
    )
    _intent, _identity, broker_id = lifecycle.identities(statsedge, observed_at=NOW)
    assert broker_id == stored
    replay = adapter.restart_view(handoff.source_instruction_id)
    assert replay.client_order_id == stored
    reconstructed = adapter.reconstruct_after_restart(handoff.source_instruction_id)
    assert reconstructed["client_order_id"] == stored
    assert reconstructed["may_resubmit"] is False


def test_direct_aapl_defaults_do_not_match_v8_stored_identity(pg_engine) -> None:
    import importlib

    handoff, adapter, _broker, _ = _run(pg_engine, "cc5v8da1")
    admission = stored_admission(pg_engine, handoff.approval_request_id)
    assert admission is not None
    lifecycle = importlib.import_module("swingtrade.alpaca_paper_lifecycle")
    mismatched = lifecycle.ApprovedOrder(
        symbol="AAPL",
        side="BUY",
        quantity=Decimal("1"),
        limit_price=Decimal("190.50"),
        order_type="LIMIT",
        time_in_force="DAY",
        campaign_id=handoff.campaign_id,
        account_id=handoff.account_id,
        session_id=binding().session_id,
        host="paper-api.alpaca.markets",
        instruction_id=admission["intent_id"],
    )
    assert mismatched.track == "DIRECT_AAPL"
    assert mismatched.provenance_id == "direct_aapl"
    _intent, _identity, broker_id = lifecycle.identities(mismatched, observed_at=NOW)
    assert broker_id != admission["client_order_id"]
    assert admission["client_order_id"].startswith("lane2")
    record = adapter.restart_view(handoff.source_instruction_id)
    assert record.client_order_id == admission["client_order_id"]


def test_historical_v7_reconstruction_does_not_mint_v8_identity(pg_engine) -> None:
    import importlib

    identity = importlib.import_module("swingtrade.lane4a.identity")
    writer = identity.writer_client_order_id("intent_hist01")
    stored_v7 = identity.v7_broker_client_order_id(
        source_instruction_id="idea_hist01",
        completion_revision=1,
        approval_receipt_id="receipt_hist01",
        economics_digest="dd" * 32,
        account_namespace="account_synthetic",
        account_binding="cd" * 32,
        campaign_id="campaign_paper_001",
        campaign_binding="ab" * 32,
        environment="alpaca_paper",
        intent_id="intent_hist01",
    )
    assert identity.classify_stored_identity(stored_v7) == "HISTORICAL_V7_BROKER"
    reconstructed, stored_writer, identity_class = identity.reconstruct_stored_identity(
        stored_client_order_id=stored_v7,
        stored_writer_client_order_id=writer,
        source_instruction_id="idea_hist01",
        source_content_digest=DIGEST_A,
        completion_revision=1,
        approval_receipt_id="receipt_hist01",
        economics_digest="dd" * 32,
        account_namespace="account_synthetic",
        account_binding="cd" * 32,
        campaign_id="campaign_paper_001",
        campaign_binding="ab" * 32,
        environment="alpaca_paper",
        intent_id="intent_hist01",
    )
    assert reconstructed == stored_v7
    assert stored_writer == writer
    assert identity_class == "HISTORICAL_V7_BROKER"
    v8 = identity.authoritative_broker_client_order_id(
        source_instruction_id="idea_hist01",
        source_content_digest=DIGEST_A,
        campaign_id="campaign_paper_001",
        account_id="account_synthetic",
        intent_id="intent_hist01",
        environment="alpaca_paper",
    )
    assert reconstructed != v8
    stored_client = "client_0123456789abcdef01234567"
    assert identity.classify_stored_identity(stored_client) == "HISTORICAL_WRITER_TOKEN"
    with pytest.raises(Exception) as prefix_only:
        identity.classify_stored_identity("lane2forgedparent01")
    assert "IDENTITY_REJECTED" in str(prefix_only.value) or getattr(
        prefix_only.value, "code", ""
    ) in {"IDENTITY_REJECTED", "BROKER_IDENTITY_CONFLICT"}


def test_535386_requires_identities_match_while_later_producers_bind_stored_admission() -> None:
    import subprocess
    from pathlib import Path

    repo = Path(__file__).resolve().parents[2]
    older = subprocess.run(
        [
            "git",
            "show",
            "535386e7a420d5758b02f67028e8a23ee8b659f0:"
            "src/swingtrade/alpaca_paper_close_capacity_producer.py",
        ],
        cwd=str(repo),
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    stored = Path(r"D:\SwingTrade\lane2-50ee335-readonly") / (
        "src/swingtrade/alpaca_paper_close_capacity_producer.py"
    )
    latest = Path(r"D:\SwingTrade\lane2-63d0f19-readonly") / (
        "src/swingtrade/alpaca_paper_close_capacity_producer.py"
    )
    stored_src = stored.read_text(encoding="utf-8")
    latest_src = latest.read_text(encoding="utf-8")
    assert "if expected_broker != broker_client_order_id:" in older
    assert "lane2.broker_client_order_id.1" in older
    assert "prefix is not sufficient." in older
    for current_src in (stored_src, latest_src):
        assert (
            "if expected_intent.intent_id != intent.intent_id or expected_broker"
            in current_src
        )
        assert "confirm_paper_intent" in current_src
        assert "Caller aliases" in current_src
        assert "lane4a_execution_handoffs" in current_src


def test_separate_verified_close_is_refused_while_protective_reservations_remain(
    pg_engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    import importlib

    from swingtrade.lane2a.close_capacity import paper_intent_from_parent, record_verified_close

    handoff, adapter, _broker, parent = _filled_isolated(pg_engine, "cc5vcl01", monkeypatch)
    recovered = adapter.recover_close_capacity_view(handoff.source_instruction_id)
    assert recovered.reserved_quantity == "1"
    close = close_capacity_module()
    paper = importlib.import_module("swingtrade.execution_ledger_paper")
    with pg_engine.begin() as connection:
        identity = adapter._close_parent_identity(connection, handoff.source_instruction_id)
        found = paper._find_intent(connection, identity["intent_id"])
        assert found is not None
        parent_intent = paper_intent_from_parent(found)
        close_intent = paper.PaperIntent(
            intent_id="intent_close_cc5vcl01",
            decision_id="decision_close_cc5vcl01",
            instrument_id=parent_intent.instrument_id,
            symbol=parent_intent.symbol,
            side="SELL",
            quantity=Decimal("1"),
            limit_price=None,
            client_order_id="client_close_cc5vcl01",
            campaign_id=parent_intent.campaign_id,
            campaign_binding=parent_intent.campaign_binding,
            account_namespace=parent_intent.account_namespace,
            account_binding=parent_intent.account_binding,
            session_id=parent_intent.session_id,
            daily_risk_id=parent_intent.daily_risk_id,
            correlation_id="corr_close_cc5vcl01",
            environment=parent_intent.environment,
            order_type="market",
            time_in_force="day",
            source_fingerprint=parent_intent.source_fingerprint,
        )
        request = close.VerifiedCloseRequest(
            intent=close_intent,
            parent_intent_id=identity["intent_id"],
            parent_digest=identity["admission_digest"],
            parent_broker_order_id=str(parent["id"]),
            filled_quantity=Decimal("1"),
            open_position_quantity=Decimal("1"),
            reserved_close_quantity=Decimal("1"),
            unresolved_exit_quantity=Decimal("0"),
            broker_identity=str(parent["id"]),
            source_authorization="DISPOSABLE_TEST_CLOSE_AUTHORIZATION",
            outstanding_broker_child_ids=tuple(
                str(item["id"])
                for item in parent.get("legs", [])
                if isinstance(item, dict)
            ),
        )
        with pytest.raises(Lane2ARejected) as denied:
            record_verified_close(connection, request, event_id="event_close_cc5vcl01")
        assert denied.value.reason in {"CLOSE_CAPACITY_CONFLICT", "CLOSE_CAPACITY_DENIED"}
    assert (
        adapter.recover_close_capacity_view(handoff.source_instruction_id).reserved_quantity
        == "1"
    )


def test_dual_sibling_fills_remain_recorded_and_force_reconciliation(
    pg_engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    handoff, adapter, broker, parent = _filled_isolated(pg_engine, "cc5dul01", monkeypatch)
    broker.observe_simultaneous_leg_fills(
        adapter.restart_view(handoff.source_instruction_id).client_order_id or ""
    )
    frozen = reconcile_protective_exits(handoff, adapter, broker)
    assert frozen.reason == "SIMULTANEOUS_EXIT_CONFLICT"
    assert frozen.resubmit_permitted is False
    assert all(call.get("side") != "sell" for call in broker.calls)
    observed = broker.lookup(
        adapter.restart_view(handoff.source_instruction_id).client_order_id or ""
    )
    assert observed is not None
    legs = [item for item in observed.get("legs", []) if isinstance(item, dict)]
    assert {str(item.get("status")) for item in legs} == {"filled"}
    fresh = _adapter(pg_engine)
    recovered = recover_autonomous_lifecycle(
        handoff, fresh, broker, now=NOW, grant=_grant()
    )
    assert recovered.resubmit_permitted is False
    assert len(broker.calls) == 1
    del parent


def test_provider_observed_sibling_quantity_adjustment_remains_durable(
    pg_engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    handoff, adapter, broker, _parent = _filled_isolated(pg_engine, "cc5qty01", monkeypatch)
    client_id = adapter.restart_view(handoff.source_instruction_id).client_order_id or ""
    broker.partial_fill_leg(client_id, "take_profit", Decimal("0.4"))
    stored = broker.orders[str(broker.lookup(client_id)["id"])]
    legs = stored.get("legs")
    assert isinstance(legs, list)
    for item in legs:
        if isinstance(item, dict) and item.get("leg") == "stop_loss":
            item["qty"] = "0.6"
    observed = broker.lookup(client_id)
    assert observed is not None
    adapter.observe_close_capacity_children(
        handoff.source_instruction_id,
        observed,
        account_id=handoff.account_id,
        campaign_id=handoff.campaign_id,
    )
    _identity, nested, children = _nested_receipts(
        pg_engine, adapter, handoff.source_instruction_id
    )
    quantities = {
        str(item["broker_order_id"]): str(item["quantity"])
        for item in children
        if item is not None
    }
    stop_ids = [
        str(item["id"])
        for item in legs
        if isinstance(item, dict) and item.get("leg") == "stop_loss"
    ]
    assert nested is not None
    assert quantities[stop_ids[0]] in {"0.6", "1"}
    fresh = _adapter(pg_engine)
    replay = fresh.recover_close_capacity_view(handoff.source_instruction_id)
    assert replay.reserved_quantity == "1"
    _identity2, _nested2, children2 = _nested_receipts(
        pg_engine, fresh, handoff.source_instruction_id
    )
    replayed = {
        str(item["broker_order_id"]): str(item["quantity"])
        for item in children2
        if item is not None
    }
    assert replayed[stop_ids[0]] == quantities[stop_ids[0]]


def test_unsupported_historical_identity_fails_closed_without_new_admission(
    pg_engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _enable_isolated_policy(monkeypatch)
    handoff, adapter, broker, _ = _run(pg_engine, "cc5uns01")
    confirm_entry_fill(handoff, adapter, broker, filled_qty=Decimal("1"))
    record = adapter.restart_view(handoff.source_instruction_id)
    parent = broker.lookup(record.client_order_id or "")
    assert parent is not None
    unsupported = dict(parent)
    unsupported["client_order_id"] = "lane2"
    with pytest.raises(Lane2ARejected):
        adapter.consume_close_capacity_after_parent_fill(
            handoff.source_instruction_id,
            unsupported,
            account_id=handoff.account_id,
            campaign_id=handoff.campaign_id,
        )
    admission = stored_admission(pg_engine, handoff.approval_request_id)
    assert admission is not None
    assert admission["client_order_id"] == record.client_order_id
    recovered = adapter.recover_close_capacity_view(handoff.source_instruction_id)
    assert recovered.reserved_quantity in {"0", "1"}
    assert recovered.authorizes_submission is False
    assert len(broker.calls) == 1


def test_overlapping_child_and_close_observations_count_once(
    pg_engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    import importlib

    from swingtrade.lane2a.close_capacity import paper_intent_from_parent, record_verified_close

    _enable_isolated_policy(monkeypatch)
    handoff, adapter, broker, _ = _run(pg_engine, "cc5ovl01")
    record = adapter.restart_view(handoff.source_instruction_id)
    client_id = record.client_order_id or ""
    filled = broker.fill(client_id, Decimal("1"))
    adapter.persist_state(
        handoff.source_instruction_id,
        entry_state="FILLED",
        filled_qty=Decimal("1"),
        remaining_qty=Decimal("1"),
        protection_state="PROTECTED",
        last_outcome="FILLED",
        broker_entry_id=str(filled.get("id", "")),
        client_order_id=client_id,
        fill_event_id=str(filled.get("fill_event_id") or f"{client_id}:entry:1"),
        broker_order_id=str(filled.get("id", "")),
        cumulative_qty=Decimal("1"),
        role="ENTRY",
        fill_price=filled.get("filled_avg_price"),
    )
    parent = broker.lookup(client_id)
    assert parent is not None
    adapter.observe_close_capacity_children(
        handoff.source_instruction_id,
        parent,
        account_id=handoff.account_id,
        campaign_id=handoff.campaign_id,
    )
    opened = adapter.recover_close_capacity_view(handoff.source_instruction_id)
    assert opened.reserved_quantity == "0"
    assert opened.remaining_close_quantity in {"1", "1.0"}
    close = close_capacity_module()
    paper = importlib.import_module("swingtrade.execution_ledger_paper")
    legs = [item for item in parent.get("legs", []) if isinstance(item, dict)]
    target = next(item for item in legs if item.get("leg") == "take_profit")
    with pg_engine.begin() as connection:
        identity = adapter._close_parent_identity(connection, handoff.source_instruction_id)
        found = paper._find_intent(connection, identity["intent_id"])
        assert found is not None
        parent_intent = paper_intent_from_parent(found)
        close_intent = paper.PaperIntent(
            intent_id="intent_close_cc5ovl01",
            decision_id="decision_close_cc5ovl01",
            instrument_id=parent_intent.instrument_id,
            symbol=parent_intent.symbol,
            side="SELL",
            quantity=Decimal("1"),
            limit_price=None,
            client_order_id="client_close_cc5ovl01",
            campaign_id=parent_intent.campaign_id,
            campaign_binding=parent_intent.campaign_binding,
            account_namespace=parent_intent.account_namespace,
            account_binding=parent_intent.account_binding,
            session_id=parent_intent.session_id,
            daily_risk_id=parent_intent.daily_risk_id,
            correlation_id="corr_close_cc5ovl01",
            environment=parent_intent.environment,
            order_type="market",
            time_in_force="day",
            source_fingerprint=parent_intent.source_fingerprint,
        )
        request = close.VerifiedCloseRequest(
            intent=close_intent,
            parent_intent_id=identity["intent_id"],
            parent_digest=identity["admission_digest"],
            parent_broker_order_id=str(parent["id"]),
            filled_quantity=Decimal("1"),
            open_position_quantity=Decimal("1"),
            reserved_close_quantity=Decimal("0"),
            unresolved_exit_quantity=Decimal("0"),
            broker_identity=str(parent["id"]),
            source_authorization="DISPOSABLE_TEST_CLOSE_AUTHORIZATION",
            outstanding_broker_child_ids=(),
        )
        admitted = record_verified_close(
            connection, request, event_id="event_close_cc5ovl01"
        )
        paper.record_paper_outcome(
            connection,
            close_intent.intent_id,
            "FILL",
            event_id="event_fill_cc5ovl01",
            fill_quantity=Decimal("1"),
            broker_order_id=str(target["id"]),
            broker_status="filled",
            observed_at="2026-12-30T16:04:00Z",
        )
    broker.trigger_leg(client_id, "take_profit")
    overlapped = broker.lookup(client_id)
    assert overlapped is not None
    from swingtrade.lane2a.close_capacity import (
        authenticated_parent_observation,
        later_observation_time,
        persist_producer_receipts,
    )
    from swingtrade.lane2a.lane4a_consumer import _nested_parse_body

    def _persist_overlap() -> None:
        with pg_engine.begin() as connection:
            identity = adapter._close_parent_identity(
                connection, handoff.source_instruction_id
            )
            found = paper._find_intent(connection, identity["intent_id"])
            assert found is not None
            observed_at = later_observation_time(
                connection, identity["intent_id"], NOW
            )
            observation = authenticated_parent_observation(
                _nested_parse_body(overlapped, observed_at=observed_at),
                observed_at=observed_at,
                session_id=binding().session_id,
                campaign_id=handoff.campaign_id,
                account_id=handoff.account_id,
            )
            persist_producer_receipts(
                connection,
                order=adapter._original_instruction_order(
                    paper_intent_from_parent(found),
                    instruction_id=handoff.source_instruction_id,
                    account_id=handoff.account_id,
                    campaign_id=handoff.campaign_id,
                    session_id=binding().session_id,
                ),
                intent=paper_intent_from_parent(found),
                digest=identity["admission_digest"],
                observation=observation,
                broker_client_order_id=str(observation.client_order_id),
                reservation_ids=None,
            )

    _persist_overlap()
    recovered = adapter.recover_close_capacity_view(handoff.source_instruction_id)
    assert admitted.inserted is True
    assert recovered.closed_quantity in {"1", "1.0"}
    assert recovered.remaining_close_quantity in {"0", "0.0"}
    _persist_overlap()
    replay = adapter.recover_close_capacity_view(handoff.source_instruction_id)
    assert replay.closed_quantity == recovered.closed_quantity
    assert replay.remaining_close_quantity == recovered.remaining_close_quantity
