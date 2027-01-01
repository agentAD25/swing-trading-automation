"""Lane 2A v5 consumer against certified Lane 4A source and disposable PostgreSQL."""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import text
from swingtrade.lane4a.errors import (
    TradeCompletionDurabilityConflict,
    TradeCompletionDurabilityRejected,
)

from swingtrade.lane2a.errors import Lane2ARejected
from swingtrade.lane2a.lane4a_adapter import LANE4A_CONTRACT_VERSION
from swingtrade.lane2a.lane4a_consumer import Lane4ADurabilityAdapter
from swingtrade.lane2a.native_oco import BrokerNativeOcoObservation
from tests.integration.lane2a_v5_support import (
    ACCOUNT,
    NOW,
    binding,
    bound_handoff,
    engine,
    prepare,
    truncate_lane4a,
)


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


def _ready(pg_engine, suffix: str):
    adapter = _adapter(pg_engine)
    handoff = bound_handoff(pg_engine, suffix)
    adapter.require_authenticated_approval(handoff)
    adapter.require_admitted_handoff(handoff)
    adapter.claim_outbox(handoff, lease_owner="lane2a-consumer")
    record = adapter.restart_view(handoff.source_instruction_id)
    adapter.persist_pre_dispatch(
        handoff.source_instruction_id, client_order_id=record.client_order_id or ""
    )
    return adapter, handoff


def test_authenticated_admission_claim_and_pre_dispatch(pg_engine) -> None:
    adapter, handoff = _ready(pg_engine, "v5a0001")
    record = adapter.restart_view(handoff.source_instruction_id)
    assert record.pre_dispatch_committed is True
    assert record.client_order_id is not None
    reconstructed = adapter.reconstruct_after_restart(handoff.source_instruction_id)
    assert reconstructed["may_resubmit"] is False
    assert reconstructed["authorizes_submission"] is False
    position = adapter.read_position(handoff.source_instruction_id)
    assert position.unfilled_entry_qty == Decimal("1")
    assert position.open_position == Decimal("0")


def test_entry_fill_replay_and_restart_reconstruction(pg_engine) -> None:
    adapter, handoff = _ready(pg_engine, "v5b0001")
    first = adapter.persist_fill(
        handoff.source_instruction_id,
        fill_event_id="fill-entry-1",
        broker_order_id="broker-entry-1",
        client_order_id=adapter.restart_view(handoff.source_instruction_id).client_order_id or "",
        role="ENTRY",
        cumulative_qty=Decimal("1"),
    )
    replay = adapter.persist_fill(
        handoff.source_instruction_id,
        fill_event_id="fill-entry-1",
        broker_order_id="broker-entry-1",
        client_order_id=adapter.restart_view(handoff.source_instruction_id).client_order_id or "",
        role="ENTRY",
        cumulative_qty=Decimal("1"),
    )
    assert first.applied_delta == Decimal("1")
    assert replay.replay is True
    restarted = Lane4ADurabilityAdapter(
        pg_engine,
        binding=binding(),
        lease_owner="lane2a-consumer",
        now=lambda: NOW,
    )
    recovered = restarted.recover_durable(handoff.source_instruction_id)
    assert recovered.client_order_id == adapter.restart_view(
        handoff.source_instruction_id
    ).client_order_id
    position = restarted.read_position(handoff.source_instruction_id)
    assert position.open_position == Decimal("1")
    assert position.unfilled_entry_qty == Decimal("0")
    reconstructed = restarted.reconstruct_after_restart(handoff.source_instruction_id)
    assert reconstructed["may_resubmit"] is False


def test_exit_reservation_bind_fill_and_release(pg_engine) -> None:
    adapter = _adapter(pg_engine)
    handoff = bound_handoff(pg_engine, "v5c0001", protected=True)
    adapter.require_authenticated_approval(handoff)
    adapter.require_admitted_handoff(handoff)
    adapter.claim_outbox(handoff, lease_owner="lane2a-consumer")
    record = adapter.restart_view(handoff.source_instruction_id)
    adapter.persist_pre_dispatch(
        handoff.source_instruction_id, client_order_id=record.client_order_id or ""
    )
    client = adapter.restart_view(handoff.source_instruction_id).client_order_id or ""
    adapter.persist_fill(
        handoff.source_instruction_id,
        fill_event_id="fill-entry-1",
        broker_order_id="broker-entry-1",
        client_order_id=client,
        role="ENTRY",
        cumulative_qty=Decimal("1"),
    )
    adapter.reserve_exit(
        handoff.source_instruction_id,
        reservation_id="res-stop-1",
        exit_kind="STOP",
        quantity=Decimal("1"),
        client_order_id="exit-stop-1",
    )
    adapter.bind_exit_order(
        handoff.source_instruction_id,
        reservation_id="res-stop-1",
        broker_order_id="broker-stop-1",
        client_order_id="exit-stop-1",
    )
    adapter.persist_fill(
        handoff.source_instruction_id,
        fill_event_id="fill-exit-1",
        broker_order_id="broker-stop-1",
        client_order_id="exit-stop-1",
        role="EXIT",
        cumulative_qty=Decimal("1"),
        reservation_id="res-stop-1",
        bound_client_order_id="exit-stop-1",
        bound_broker_order_id="broker-stop-1",
    )
    position = adapter.read_position(handoff.source_instruction_id)
    assert position.open_position == Decimal("0")
    assert position.cumulative_exit_fills == Decimal("1")
    restarted = adapter.restart_view(handoff.source_instruction_id)
    assert restarted.accounting.order_exit_fills["broker-stop-1"] == Decimal("1")
    replay = restarted.accounting.apply_exit_order_observation(
        broker_order_id="broker-stop-1",
        observation_id="fill-exit-1-replay",
        cumulative_qty=Decimal("1"),
        execution_event=True,
    )
    assert replay == Decimal("0")
    assert restarted.accounting.cumulative_exit_fills == Decimal("1")


def test_unknown_exit_does_not_release_and_release_requires_observation(pg_engine) -> None:
    adapter, handoff = _ready(pg_engine, "v5d0001")
    client = adapter.restart_view(handoff.source_instruction_id).client_order_id or ""
    adapter.persist_fill(
        handoff.source_instruction_id,
        fill_event_id="fill-entry-1",
        broker_order_id="broker-entry-1",
        client_order_id=client,
        role="ENTRY",
        cumulative_qty=Decimal("1"),
    )
    adapter.reserve_exit(
        handoff.source_instruction_id,
        reservation_id="res-unk-1",
        exit_kind="STOP",
        quantity=Decimal("1"),
        client_order_id="exit-unk-1",
    )
    held = adapter.hold_unknown_exit(handoff.source_instruction_id, reservation_id="res-unk-1")
    assert held.state == "UNKNOWN"
    with pytest.raises(Lane2ARejected) as caught:
        adapter.release_exit(
            handoff.source_instruction_id,
            reservation_id="res-unk-1",
            reason="caller-reason",
            observation_id=None,
        )
    assert caught.value.reason == "RELEASE_EVIDENCE_REQUIRED"
    position = adapter.read_position(handoff.source_instruction_id)
    assert position.outstanding_exit_reservations == Decimal("1")


def test_reservation_overfill_freeze_survives_later_conflict(pg_engine) -> None:
    adapter, handoff = _ready(pg_engine, "v5e0001")
    client = adapter.restart_view(handoff.source_instruction_id).client_order_id or ""
    adapter.persist_fill(
        handoff.source_instruction_id,
        fill_event_id="fill-entry-1",
        broker_order_id="broker-entry-1",
        client_order_id=client,
        role="ENTRY",
        cumulative_qty=Decimal("1"),
    )
    adapter.reserve_exit(
        handoff.source_instruction_id,
        reservation_id="res-ov-1",
        exit_kind="TARGET",
        quantity=Decimal("1"),
        client_order_id="exit-ov-1",
    )
    adapter.bind_exit_order(
        handoff.source_instruction_id,
        reservation_id="res-ov-1",
        broker_order_id="broker-ov-1",
        client_order_id="exit-ov-1",
    )
    over = adapter.persist_fill(
        handoff.source_instruction_id,
        fill_event_id="fill-ov-1",
        broker_order_id="broker-ov-1",
        client_order_id="exit-ov-1",
        role="EXIT",
        cumulative_qty=Decimal("2"),
        reservation_id="res-ov-1",
        bound_client_order_id="exit-ov-1",
        bound_broker_order_id="broker-ov-1",
    )
    assert over.frozen is True
    with pg_engine.connect() as connection:
        frozen = connection.execute(
            text("SELECT execution_frozen FROM lane4a_execution_handoffs WHERE handoff_id = :id"),
            {"id": adapter._handoff_ids[handoff.source_instruction_id]},
        ).scalar()
        kind = connection.execute(text("SELECT kind FROM lane4a_accounting_discrepancies")).scalar()
    assert frozen is True
    assert kind == "RESERVATION_OVERFILL"
    with pytest.raises(TradeCompletionDurabilityConflict) as conflict:
        adapter.persist_fill(
            handoff.source_instruction_id,
            fill_event_id="fill-ov-1",
            broker_order_id="broker-ov-1",
            client_order_id="exit-ov-1",
            role="EXIT",
            cumulative_qty=Decimal("3"),
            reservation_id="res-ov-1",
            bound_client_order_id="exit-ov-1",
            bound_broker_order_id="broker-ov-1",
        )
    assert conflict.value.code == "FILL_EVENT_CONFLICT"
    with pg_engine.connect() as connection:
        still_frozen = connection.execute(
            text("SELECT execution_frozen FROM lane4a_execution_handoffs WHERE handoff_id = :id"),
            {"id": adapter._handoff_ids[handoff.source_instruction_id]},
        ).scalar()
        still_kind = connection.execute(
            text("SELECT kind FROM lane4a_accounting_discrepancies")
        ).scalar()
    assert still_frozen is True
    assert still_kind == "RESERVATION_OVERFILL"


def test_delayed_fill_after_cancel_and_conflicting_terminal_observation(pg_engine) -> None:
    adapter, handoff = _ready(pg_engine, "v5f0001")
    client = adapter.restart_view(handoff.source_instruction_id).client_order_id or ""
    adapter.persist_fill(
        handoff.source_instruction_id,
        fill_event_id="fill-entry-1",
        broker_order_id="broker-entry-1",
        client_order_id=client,
        role="ENTRY",
        cumulative_qty=Decimal("1"),
    )
    adapter.reserve_exit(
        handoff.source_instruction_id,
        reservation_id="res-late-1",
        exit_kind="STOP",
        quantity=Decimal("1"),
        client_order_id="exit-late-1",
    )
    adapter.bind_exit_order(
        handoff.source_instruction_id,
        reservation_id="res-late-1",
        broker_order_id="broker-late-1",
        client_order_id="exit-late-1",
    )
    adapter.persist_exit_observation(
        handoff.source_instruction_id,
        observation_id="obs-cancel-1",
        reservation_id="res-late-1",
        broker_order_id="broker-late-1",
        client_order_id="exit-late-1",
        kind="CANCELLED",
    )
    adapter.release_exit(
        handoff.source_instruction_id,
        reservation_id="res-late-1",
        reason="CANCELLED",
        observation_id="obs-cancel-1",
    )
    late = adapter.persist_fill(
        handoff.source_instruction_id,
        fill_event_id="fill-late-1",
        broker_order_id="broker-late-1",
        client_order_id="exit-late-1",
        role="EXIT",
        cumulative_qty=Decimal("1"),
        reservation_id="res-late-1",
        bound_client_order_id="exit-late-1",
        bound_broker_order_id="broker-late-1",
    )
    assert late.frozen is True
    adapter.persist_exit_observation(
        handoff.source_instruction_id,
        observation_id="obs-fill-1",
        reservation_id="res-late-1",
        broker_order_id="broker-late-1",
        client_order_id="exit-late-1",
        kind="FILLED",
    )
    with pg_engine.connect() as connection:
        kinds = {
            str(row[0])
            for row in connection.execute(text("SELECT kind FROM lane4a_accounting_discrepancies"))
        }
        frozen = connection.execute(
            text("SELECT execution_frozen FROM lane4a_execution_handoffs WHERE handoff_id = :id"),
            {"id": adapter._handoff_ids[handoff.source_instruction_id]},
        ).scalar()
    assert frozen is True
    assert "LATE_FILL_AFTER_TERMINAL" in kinds
    assert "CONFLICTING_TERMINAL_OBSERVATION" in kinds


def test_unknown_submission_recovery_cannot_resubmit(pg_engine) -> None:
    adapter, handoff = _ready(pg_engine, "v5g0001")
    unknown = adapter.persist_unknown(handoff.source_instruction_id)
    assert unknown.entry_state == "UNKNOWN"
    with pytest.raises(TradeCompletionDurabilityConflict) as held:
        adapter.claim_outbox(handoff, lease_owner="lane2a_recon")
    assert held.value.code == "HANDOFF_LEASE_HELD"
    recovered = adapter.claim_outbox(handoff, lease_owner="lane2a-consumer")
    assert recovered.client_order_id == unknown.client_order_id
    view = adapter.reconstruct_after_restart(handoff.source_instruction_id)
    assert view["may_resubmit"] is False
    assert view["authorizes_submission"] is False


def test_account_mismatch_fails_closed(pg_engine) -> None:
    adapter, handoff = _ready(pg_engine, "v5h0001")
    bad_binding = binding().__class__(
        campaign_id=binding().campaign_id,
        campaign_binding=binding().campaign_binding,
        account_namespace=binding().account_namespace,
        account_binding="11" * 32,
        environment=binding().environment,
        host=binding().host,
        session_id=binding().session_id,
        daily_risk_id=binding().daily_risk_id,
    )
    bad = Lane4ADurabilityAdapter(
        pg_engine,
        binding=bad_binding,
        lease_owner="lane2a-consumer",
        now=lambda: NOW,
    )
    with pytest.raises((TradeCompletionDurabilityRejected, Lane2ARejected)) as caught:
        bad.persist_fill(
            handoff.source_instruction_id,
            fill_event_id="fill-bad-acct",
            broker_order_id="broker-entry-1",
            client_order_id=adapter.restart_view(handoff.source_instruction_id).client_order_id
            or "",
            role="ENTRY",
            cumulative_qty=Decimal("1"),
        )
    reason = getattr(caught.value, "code", None) or getattr(caught.value, "reason", "")
    assert reason == "ACCOUNT_BINDING_MISMATCH"


def _oco_observation(
    *,
    coverage_group: str,
    reservation_id_a: str,
    reservation_id_b: str,
    client_order_id_a: str,
    client_order_id_b: str,
    broker_order_id_a: str,
    broker_order_id_b: str,
) -> BrokerNativeOcoObservation:
    return BrokerNativeOcoObservation(
        order_class="bracket",
        coverage_group=coverage_group,
        account_binding=ACCOUNT,
        reservation_id_a=reservation_id_a,
        reservation_id_b=reservation_id_b,
        client_order_id_a=client_order_id_a,
        client_order_id_b=client_order_id_b,
        broker_order_id_a=broker_order_id_a,
        broker_order_id_b=broker_order_id_b,
        synthetic_boundary=True,
        genuine_broker_native_oco=False,
    )


def test_native_oco_requires_supplied_broker_identities(pg_engine) -> None:
    adapter, handoff = _ready(pg_engine, "v5i0001")
    with pytest.raises(Lane2ARejected) as caught:
        adapter.persist_native_oco_evidence(
            handoff.source_instruction_id,
            evidence_id="oco-1",
            coverage_group="oco-group",
            reservation_id_a="res-a",
            reservation_id_b="res-b",
            client_order_id_a="client-a",
            client_order_id_b="client-b",
            broker_order_id_a="",
            broker_order_id_b="broker-b",
        )
    assert caught.value.reason == "NATIVE_OCO_EVIDENCE_REQUIRED"


def test_caller_coverage_group_is_not_native_oco_proof(pg_engine) -> None:
    adapter, handoff = _ready(pg_engine, "v5i0002")
    with pytest.raises(Lane2ARejected) as caught:
        adapter.persist_native_oco_evidence(
            handoff.source_instruction_id,
            evidence_id="oco-caller",
            coverage_group="caller-group",
            reservation_id_a="res-a",
            reservation_id_b="res-b",
            client_order_id_a="client-a",
            client_order_id_b="client-b",
            broker_order_id_a="broker-a",
            broker_order_id_b="broker-b",
        )
    assert caught.value.reason == "BROKER_NATIVE_OCO_UNSUPPORTED"
    with pytest.raises(Lane2ARejected) as originated:
        adapter.originate_native_oco_evidence(handoff.source_instruction_id)
    assert originated.value.reason == "BROKER_NATIVE_OCO_UNSUPPORTED"


def test_unverified_coverage_group_cannot_over_reserve(pg_engine) -> None:
    adapter, handoff = _ready(pg_engine, "v5i0003")
    client = adapter.restart_view(handoff.source_instruction_id).client_order_id or ""
    adapter.persist_fill(
        handoff.source_instruction_id,
        fill_event_id="fill-entry-1",
        broker_order_id="broker-entry-1",
        client_order_id=client,
        role="ENTRY",
        cumulative_qty=Decimal("1"),
    )
    adapter.reserve_exit(
        handoff.source_instruction_id,
        reservation_id="res-stop-u",
        exit_kind="STOP",
        quantity=Decimal("1"),
        client_order_id="exit-stop-u",
        coverage_group="caller-group",
    )
    with pytest.raises(TradeCompletionDurabilityRejected) as caught:
        adapter.reserve_exit(
            handoff.source_instruction_id,
            reservation_id="res-tgt-u",
            exit_kind="TARGET",
            quantity=Decimal("1"),
            client_order_id="exit-tgt-u",
            coverage_group="caller-group",
        )
    assert caught.value.code == "OVERFILL_DENIED"
    position = adapter.read_position(handoff.source_instruction_id)
    assert position.outstanding_exit_reservations == Decimal("1")


def test_supplied_native_oco_and_coverage_are_accounted(pg_engine) -> None:
    adapter, handoff = _ready(pg_engine, "v5k0001")
    client = adapter.restart_view(handoff.source_instruction_id).client_order_id or ""
    adapter.persist_fill(
        handoff.source_instruction_id,
        fill_event_id="fill-entry-1",
        broker_order_id="broker-entry-1",
        client_order_id=client,
        role="ENTRY",
        cumulative_qty=Decimal("1"),
    )
    adapter.persist_native_oco_evidence(
        handoff.source_instruction_id,
        evidence_id="oco-supplied-1",
        coverage_group="oco-group-1",
        reservation_id_a="res-stop-oco",
        reservation_id_b="res-tgt-oco",
        client_order_id_a="exit-stop-oco",
        client_order_id_b="exit-tgt-oco",
        broker_order_id_a="broker-stop-oco",
        broker_order_id_b="broker-tgt-oco",
        observation=_oco_observation(
            coverage_group="oco-group-1",
            reservation_id_a="res-stop-oco",
            reservation_id_b="res-tgt-oco",
            client_order_id_a="exit-stop-oco",
            client_order_id_b="exit-tgt-oco",
            broker_order_id_a="broker-stop-oco",
            broker_order_id_b="broker-tgt-oco",
        ),
    )
    adapter.reserve_exit(
        handoff.source_instruction_id,
        reservation_id="res-stop-oco",
        exit_kind="STOP",
        quantity=Decimal("1"),
        client_order_id="exit-stop-oco",
        coverage_group="oco-group-1",
    )
    adapter.reserve_exit(
        handoff.source_instruction_id,
        reservation_id="res-tgt-oco",
        exit_kind="TARGET",
        quantity=Decimal("1"),
        client_order_id="exit-tgt-oco",
        coverage_group="oco-group-1",
    )
    unverified = adapter.read_position(handoff.source_instruction_id)
    assert unverified.outstanding_exit_reservations == Decimal("2")
    adapter.bind_exit_order(
        handoff.source_instruction_id,
        reservation_id="res-stop-oco",
        broker_order_id="broker-stop-oco",
        client_order_id="exit-stop-oco",
    )
    adapter.bind_exit_order(
        handoff.source_instruction_id,
        reservation_id="res-tgt-oco",
        broker_order_id="broker-tgt-oco",
        client_order_id="exit-tgt-oco",
    )
    adapter.persist_coverage_evidence(
        handoff.source_instruction_id,
        coverage_group="oco-group-1",
        reservation_ids=("res-stop-oco", "res-tgt-oco"),
    )
    snapshot = adapter.read_position(handoff.source_instruction_id)
    assert snapshot.outstanding_exit_reservations == Decimal("1")
    assert snapshot.remaining_available_exit_qty == Decimal("0")


def test_entry_overfill_freezes_and_survives_restart(pg_engine) -> None:
    adapter, handoff = _ready(pg_engine, "v5l0001")
    client = adapter.restart_view(handoff.source_instruction_id).client_order_id or ""
    over = adapter.persist_fill(
        handoff.source_instruction_id,
        fill_event_id="fill-over-1",
        broker_order_id="broker-entry-1",
        client_order_id=client,
        role="ENTRY",
        cumulative_qty=Decimal("2"),
    )
    assert over.frozen is True
    reconstructed = adapter.reconstruct_after_restart(handoff.source_instruction_id)
    assert reconstructed["execution_frozen"] is True
    with pg_engine.connect() as connection:
        kind = connection.execute(text("SELECT kind FROM lane4a_accounting_discrepancies")).scalar()
    assert kind == "ENTRY_OVERFILL"


def test_stale_generation_cannot_persist_fill(pg_engine) -> None:
    adapter, handoff = _ready(pg_engine, "v5j0001")
    claim = adapter._claims[handoff.source_instruction_id]
    adapter._claims[handoff.source_instruction_id] = claim.__class__(
        handoff_id=claim.handoff_id,
        intent_id=claim.intent_id,
        client_order_id=claim.client_order_id,
        lease_owner=claim.lease_owner,
        claim_generation=claim.claim_generation + 9,
        broker_state=claim.broker_state,
        consumed=claim.consumed,
        admission_digest=claim.admission_digest,
        approval_request_id=claim.approval_request_id,
        authorizes_submission=False,
    )
    with pytest.raises(TradeCompletionDurabilityConflict) as caught:
        adapter.persist_fill(
            handoff.source_instruction_id,
            fill_event_id="fill-stale",
            broker_order_id="broker-entry-1",
            client_order_id=claim.client_order_id,
            role="ENTRY",
            cumulative_qty=Decimal("1"),
        )
    assert caught.value.code == "STALE_CLAIM_GENERATION"


def test_partial_fill_does_not_open_full_position(pg_engine) -> None:
    adapter, handoff = _ready(pg_engine, "v5m0001")
    client = adapter.restart_view(handoff.source_instruction_id).client_order_id or ""
    adapter.persist_fill(
        handoff.source_instruction_id,
        fill_event_id="fill-partial-1",
        broker_order_id="broker-entry-1",
        client_order_id=client,
        role="ENTRY",
        cumulative_qty=Decimal("0.5"),
    )
    position = adapter.read_position(handoff.source_instruction_id)
    assert position.open_position == Decimal("0.5")
    assert position.unfilled_entry_qty == Decimal("0.5")
    reconstructed = adapter.reconstruct_after_restart(handoff.source_instruction_id)
    assert reconstructed["open_position"] == Decimal("0.5")
    assert reconstructed["may_resubmit"] is False


def test_concurrent_stop_and_target_observations_are_preserved(pg_engine) -> None:
    adapter, handoff = _ready(pg_engine, "v5n0001")
    client = adapter.restart_view(handoff.source_instruction_id).client_order_id or ""
    adapter.persist_fill(
        handoff.source_instruction_id,
        fill_event_id="fill-entry-1",
        broker_order_id="broker-entry-1",
        client_order_id=client,
        role="ENTRY",
        cumulative_qty=Decimal("1"),
    )
    adapter.persist_native_oco_evidence(
        handoff.source_instruction_id,
        evidence_id="oco-concurrent-1",
        coverage_group="oco-concurrent",
        reservation_id_a="res-stop-c",
        reservation_id_b="res-tgt-c",
        client_order_id_a="exit-stop-c",
        client_order_id_b="exit-tgt-c",
        broker_order_id_a="broker-stop-c",
        broker_order_id_b="broker-tgt-c",
        observation=_oco_observation(
            coverage_group="oco-concurrent",
            reservation_id_a="res-stop-c",
            reservation_id_b="res-tgt-c",
            client_order_id_a="exit-stop-c",
            client_order_id_b="exit-tgt-c",
            broker_order_id_a="broker-stop-c",
            broker_order_id_b="broker-tgt-c",
        ),
    )
    adapter.reserve_exit(
        handoff.source_instruction_id,
        reservation_id="res-stop-c",
        exit_kind="STOP",
        quantity=Decimal("1"),
        client_order_id="exit-stop-c",
        coverage_group="oco-concurrent",
    )
    adapter.reserve_exit(
        handoff.source_instruction_id,
        reservation_id="res-tgt-c",
        exit_kind="TARGET",
        quantity=Decimal("1"),
        client_order_id="exit-tgt-c",
        coverage_group="oco-concurrent",
    )
    adapter.bind_exit_order(
        handoff.source_instruction_id,
        reservation_id="res-stop-c",
        broker_order_id="broker-stop-c",
        client_order_id="exit-stop-c",
    )
    adapter.bind_exit_order(
        handoff.source_instruction_id,
        reservation_id="res-tgt-c",
        broker_order_id="broker-tgt-c",
        client_order_id="exit-tgt-c",
    )
    adapter.persist_coverage_evidence(
        handoff.source_instruction_id,
        coverage_group="oco-concurrent",
        reservation_ids=("res-stop-c", "res-tgt-c"),
    )
    first = adapter.arbitrate_competing_exit(
        handoff.source_instruction_id,
        trigger_kind="STOP",
        reservation_id="res-stop-c",
        exit_kind="STOP",
        quantity=Decimal("1"),
        client_order_id="exit-stop-c",
        coverage_group="oco-concurrent",
    )
    second = adapter.arbitrate_competing_exit(
        handoff.source_instruction_id,
        trigger_kind="TARGET",
        reservation_id="res-tgt-c",
        exit_kind="TARGET",
        quantity=Decimal("1"),
        client_order_id="exit-tgt-c",
        coverage_group="oco-concurrent",
    )
    assert first.outcome in {"WON", "LOST"}
    assert second.outcome in {"WON", "LOST"}
    with pg_engine.connect() as connection:
        observed = connection.execute(
            text("SELECT COUNT(*) FROM lane4a_exit_arbitrations")
        ).scalar()
    assert observed is not None and int(observed) >= 1
    adapter.persist_fill(
        handoff.source_instruction_id,
        fill_event_id="fill-stop-c",
        broker_order_id="broker-stop-c",
        client_order_id="exit-stop-c",
        role="EXIT",
        cumulative_qty=Decimal("1"),
        reservation_id="res-stop-c",
        bound_client_order_id="exit-stop-c",
        bound_broker_order_id="broker-stop-c",
    )
    adapter.persist_fill(
        handoff.source_instruction_id,
        fill_event_id="fill-tgt-c",
        broker_order_id="broker-tgt-c",
        client_order_id="exit-tgt-c",
        role="EXIT",
        cumulative_qty=Decimal("1"),
        reservation_id="res-tgt-c",
        bound_client_order_id="exit-tgt-c",
        bound_broker_order_id="broker-tgt-c",
    )
    position = adapter.read_position(handoff.source_instruction_id)
    assert position.execution_frozen is True
    reconstructed = adapter.reconstruct_after_restart(handoff.source_instruction_id)
    assert reconstructed["may_resubmit"] is False


def test_cancel_replace_fill_is_preserved(pg_engine) -> None:
    adapter, handoff = _ready(pg_engine, "v5o0001")
    client = adapter.restart_view(handoff.source_instruction_id).client_order_id or ""
    adapter.persist_fill(
        handoff.source_instruction_id,
        fill_event_id="fill-entry-1",
        broker_order_id="broker-entry-1",
        client_order_id=client,
        role="ENTRY",
        cumulative_qty=Decimal("1"),
    )
    adapter.reserve_exit(
        handoff.source_instruction_id,
        reservation_id="res-cr-1",
        exit_kind="STOP",
        quantity=Decimal("1"),
        client_order_id="exit-cr-1",
    )
    adapter.bind_exit_order(
        handoff.source_instruction_id,
        reservation_id="res-cr-1",
        broker_order_id="broker-cr-1",
        client_order_id="exit-cr-1",
    )
    adapter.start_cancel_replace(
        handoff.source_instruction_id,
        reservation_id="res-cr-1",
        replacement_reservation_id="res-cr-2",
        replacement_client_order_id="exit-cr-2",
    )
    preserved = adapter.persist_fill(
        handoff.source_instruction_id,
        fill_event_id="fill-cr-1",
        broker_order_id="broker-cr-1",
        client_order_id="exit-cr-1",
        role="EXIT",
        cumulative_qty=Decimal("1"),
        reservation_id="res-cr-1",
        bound_client_order_id="exit-cr-1",
        bound_broker_order_id="broker-cr-1",
    )
    assert preserved.applied_delta == Decimal("1") or preserved.frozen is True
    with pg_engine.connect() as connection:
        fills = connection.execute(text("SELECT COUNT(*) FROM lane4a_fill_events")).scalar()
    assert fills is not None and int(fills) >= 2
    reconstructed = adapter.reconstruct_after_restart(handoff.source_instruction_id)
    assert reconstructed["may_resubmit"] is False


def test_v5_contract_cannot_silently_downgrade(pg_engine) -> None:
    adapter, _handoff = _ready(pg_engine, "v5p0001")
    contract = adapter._consumer.consumer_contract()
    assert contract.contract_version == LANE4A_CONTRACT_VERSION
    assert contract.contract_version == "lane4a.trade_completion.8"
    assert contract.authorizes_submission is False
