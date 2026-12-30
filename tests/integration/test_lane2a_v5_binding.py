"""Approval binding, durable ack, scoped transactions, and restart recovery."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import text
from swingtrade.lane4a.accounting import FillEvent

from swingtrade.lane2a.contract import ProfitTarget, TimeRule, lane3a_economics_digest
from swingtrade.lane2a.errors import Lane2ARejected
from swingtrade.lane2a.lane4a_consumer import Lane4ADurabilityAdapter
from tests.integration.lane2a_v5_support import (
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


def _ready(pg_engine, suffix: str, *, protected: bool = False):
    adapter = _adapter(pg_engine)
    handoff = bound_handoff(pg_engine, suffix, protected=protected)
    adapter.require_authenticated_approval(handoff)
    adapter.require_admitted_handoff(handoff)
    adapter.claim_outbox(handoff, lease_owner="lane2a-consumer")
    record = adapter.restart_view(handoff.source_instruction_id)
    adapter.persist_pre_dispatch(
        handoff.source_instruction_id, client_order_id=record.client_order_id or ""
    )
    return adapter, handoff


def _mutate(handoff, **changes: object):
    mutated = replace(handoff, **changes)
    return replace(mutated, upstream_approval_digest=lane3a_economics_digest(mutated))


@pytest.mark.parametrize(
    ("field", "value", "reason"),
    [
        ("entry_limit_price", Decimal("191.00"), "ECONOMICS_MISMATCH"),
        ("quantity", Decimal("2"), "ECONOMICS_MISMATCH"),
        ("stop_loss_price", Decimal("179.00"), "ECONOMICS_MISMATCH"),
        (
            "take_profit_targets",
            (ProfitTarget(rank=1, price=Decimal("201.00"), quantity=Decimal("1"), percent=None),),
            "ECONOMICS_MISMATCH",
        ),
        (
            "time_rules",
            (
                TimeRule(
                    kind="CLOSE_BY_INSTANT",
                    instant=NOW + timedelta(hours=1),
                    session_date=None,
                    condition=None,
                ),
            ),
            "ECONOMICS_MISMATCH",
        ),
        (
            "time_rules",
            (
                TimeRule(
                    kind="EVALUATE_CONDITION_AT",
                    instant=NOW + timedelta(hours=2),
                    session_date=None,
                    condition="POSITION_STILL_OPEN",
                ),
            ),
            "ECONOMICS_MISMATCH",
        ),
        ("account_id", "other_account", "ACCOUNT_IDENTITY_MISMATCH"),
        ("campaign_id", "campaign_other_001", "CAMPAIGN_BINDING_MISMATCH"),
        ("approval_identity", "attended_confirm_9999", "APPROVAL_IDENTITY_MISMATCH"),
        ("completion_revision", 2, "APPROVAL_REVISION_CONFLICT"),
        ("approval_receipt_digest", "d" * 64, "RECEIPT_DIGEST_MISMATCH"),
        ("durable_admission_id", "hnd_mutated_admission", "ADMISSION_IDENTITY_MISMATCH"),
        ("outbox_delivery_id", "intent_mutated_outbox", "OUTBOX_IDENTITY_MISMATCH"),
    ],
)
def test_approval_mutations_fail_closed(pg_engine, field: str, value: object, reason: str) -> None:
    protected = field in {"stop_loss_price", "take_profit_targets"}
    handoff = bound_handoff(pg_engine, "bindmut1", protected=protected, admit=not protected)
    adapter = _adapter(pg_engine)
    adapter.require_authenticated_approval(handoff)
    if not protected:
        adapter.require_admitted_handoff(handoff)
    mutated = _mutate(handoff, **{field: value})
    with pytest.raises(Lane2ARejected) as caught:
        adapter.require_authenticated_approval(mutated)
    assert caught.value.reason == reason


def test_receipt_is_built_from_stored_digest_not_caller_proof(pg_engine) -> None:
    handoff = bound_handoff(pg_engine, "bindrcp1")
    adapter = _adapter(pg_engine)
    receipt = adapter.require_authenticated_approval(handoff)
    assert receipt.approval_receipt_digest == handoff.approval_receipt_digest
    assert receipt.approval_receipt_digest != "c" * 64
    assert receipt.approval_identity == "attended_confirm_0001"
    assert receipt.account_id == "account_synthetic"


def test_persist_ack_records_broker_identity_without_fill(pg_engine) -> None:
    adapter, handoff = _ready(pg_engine, "bindack1")
    client = adapter.restart_view(handoff.source_instruction_id).client_order_id or ""
    adapter.persist_ack(
        handoff.source_instruction_id,
        {
            "id": "brokerack01",
            "client_order_id": client,
            "status": "accepted",
            "filled_qty": "0",
        },
    )
    record = adapter.restart_view(handoff.source_instruction_id)
    assert record.entry_state == "ACKNOWLEDGED"
    assert record.broker_entry_id == "brokerack01"
    assert record.filled_qty == Decimal("0")
    position = adapter.read_position(handoff.source_instruction_id)
    assert position.open_position == Decimal("0")
    assert position.cumulative_entry_fills == Decimal("0")


def test_partial_fill_is_durable_and_not_an_acknowledgment(pg_engine) -> None:
    adapter, handoff = _ready(pg_engine, "bindout1")
    client = adapter.restart_view(handoff.source_instruction_id).client_order_id or ""
    adapter.persist_ack(
        handoff.source_instruction_id,
        {
            "id": "brokerpart1",
            "client_order_id": client,
            "status": "partially_filled",
            "filled_qty": "0.5",
        },
    )
    acknowledged = adapter.restart_view(handoff.source_instruction_id)
    assert acknowledged.entry_state == "ACKNOWLEDGED"
    assert acknowledged.filled_qty == Decimal("0")
    adapter.persist_fill(
        handoff.source_instruction_id,
        fill_event_id="fillpart1",
        broker_order_id="brokerpart1",
        client_order_id=client,
        role="ENTRY",
        cumulative_qty=Decimal("0.5"),
    )
    partial = adapter.restart_view(handoff.source_instruction_id)
    assert partial.entry_state == "PARTIAL_FILL"
    assert partial.filled_qty == Decimal("0.5")


def test_rejection_cancel_unknown_and_expiration_are_explicit(pg_engine) -> None:
    rejected, rejected_handoff = _ready(pg_engine, "bindrej1")
    rejected_client = rejected.restart_view(rejected_handoff.source_instruction_id).client_order_id
    rejected.persist_ack(
        rejected_handoff.source_instruction_id,
        {
            "id": "brokerrej01",
            "client_order_id": rejected_client,
            "status": "rejected",
            "filled_qty": "0",
        },
    )
    assert rejected.restart_view(rejected_handoff.source_instruction_id).entry_state == "CANCELLED"
    assert rejected.read_position(rejected_handoff.source_instruction_id).open_position == Decimal(
        "0"
    )

    canceled, canceled_handoff = _ready(pg_engine, "bindcan1")
    canceled_client = canceled.restart_view(canceled_handoff.source_instruction_id).client_order_id
    canceled.persist_state(
        canceled_handoff.source_instruction_id,
        entry_state="CANCELED",
        client_order_id=canceled_client,
        broker_order_id="brokercan1",
    )
    assert canceled.restart_view(canceled_handoff.source_instruction_id).entry_state == "CANCELLED"

    unknown, unknown_handoff = _ready(pg_engine, "bindunk1")
    unknown.persist_unknown(unknown_handoff.source_instruction_id)
    assert unknown.restart_view(unknown_handoff.source_instruction_id).entry_state == "UNKNOWN"


def test_expiration_and_undurable_exit_intent_fail_closed(pg_engine) -> None:
    expired, expired_handoff = _ready(pg_engine, "bindexp1")
    with pytest.raises(Lane2ARejected) as caught:
        expired.persist_state(expired_handoff.source_instruction_id, entry_state="EXPIRED")
    assert caught.value.reason == "EXPIRATION_OBSERVATION_UNSUPPORTED"
    with pytest.raises(Lane2ARejected) as unsupported:
        expired.record_exit_intent(expired_handoff.source_instruction_id, "exit-1", "FILLED")
    assert unsupported.value.reason == "EXIT_INTENT_NOT_DURABLE"


def test_unrelated_failed_operation_rolls_back_and_keeps_prior_freeze(pg_engine) -> None:
    adapter_a, handoff_a = _ready(pg_engine, "bindtxa1")
    client_a = adapter_a.restart_view(handoff_a.source_instruction_id).client_order_id or ""
    adapter_a.persist_fill(
        handoff_a.source_instruction_id,
        fill_event_id="fillovera",
        broker_order_id="brokerova1",
        client_order_id=client_a,
        role="ENTRY",
        cumulative_qty=Decimal("2"),
    )
    assert adapter_a.read_position(handoff_a.source_instruction_id).execution_frozen is True
    adapter_b, handoff_b = _ready(pg_engine, "bindtxb1")
    claim = adapter_b._require_claim(handoff_b.source_instruction_id)

    def boom(connection):
        event = FillEvent(
            broker_fill_id="fillb1",
            broker_order_id="brokerb1",
            client_order_id=claim.client_order_id,
            role="ENTRY",
            cumulative_qty=Decimal("1"),
            observed_at=NOW,
            account_binding=binding().account_binding,
        )
        adapter_b._consumer.persist_fill_event(
            connection,
            claim.handoff_id,
            event,
            lease_owner=claim.lease_owner,
            claim_generation=claim.claim_generation,
            now=NOW,
        )
        raise RuntimeError("UNRELATED_FAILURE")

    with pytest.raises(RuntimeError, match="UNRELATED_FAILURE"):
        adapter_b._transact(boom, handoff_id=claim.handoff_id)
    position_b = adapter_b.read_position(handoff_b.source_instruction_id)
    assert position_b.open_position == Decimal("0")
    assert position_b.cumulative_entry_fills == Decimal("0")
    assert adapter_a.read_position(handoff_a.source_instruction_id).execution_frozen is True


def test_legitimate_discrepancy_survives_exception_path(pg_engine) -> None:
    adapter, handoff = _ready(pg_engine, "bindtxc1")
    claim = adapter._require_claim(handoff.source_instruction_id)

    def boom(connection):
        event = FillEvent(
            broker_fill_id="fillovc1",
            broker_order_id="brokerovc1",
            client_order_id=claim.client_order_id,
            role="ENTRY",
            cumulative_qty=Decimal("2"),
            observed_at=NOW,
            account_binding=binding().account_binding,
        )
        adapter._consumer.persist_fill_event(
            connection,
            claim.handoff_id,
            event,
            lease_owner=claim.lease_owner,
            claim_generation=claim.claim_generation,
            now=NOW,
        )
        raise RuntimeError("AFTER_FREEZE")

    with pytest.raises(RuntimeError, match="AFTER_FREEZE"):
        adapter._transact(boom, handoff_id=claim.handoff_id)
    assert adapter.read_position(handoff.source_instruction_id).execution_frozen is True
    with pg_engine.connect() as connection:
        kind = connection.execute(
            text(
                "SELECT kind FROM lane4a_accounting_discrepancies WHERE handoff_id = :id"
            ),
            {"id": claim.handoff_id},
        ).scalar()
    assert kind == "ENTRY_OVERFILL"


def test_commit_uncertainty_fails_closed_without_retry(
    pg_engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter, handoff = _ready(pg_engine, "bindtxd1")
    attempts = {"count": 0}

    def boom_commit(self) -> None:
        del self
        attempts["count"] += 1
        raise RuntimeError("COMMIT_UNCERTAIN")

    monkeypatch.setattr("sqlalchemy.engine.base.RootTransaction.commit", boom_commit)
    with pytest.raises(Lane2ARejected) as caught:
        adapter.restart_view(handoff.source_instruction_id)
    assert caught.value.reason == "LEDGER_COMMIT_UNCERTAIN"
    assert attempts["count"] == 1


def test_fresh_adapter_recovers_without_copying_private_state(pg_engine) -> None:
    adapter, handoff = _ready(pg_engine, "bindrst1")
    client = adapter.restart_view(handoff.source_instruction_id).client_order_id or ""
    adapter.persist_ack(
        handoff.source_instruction_id,
        {"id": "brokerrst1", "client_order_id": client, "status": "accepted", "filled_qty": "0"},
    )
    adapter.persist_fill(
        handoff.source_instruction_id,
        fill_event_id="fillrst1",
        broker_order_id="brokerrst1",
        client_order_id=client,
        role="ENTRY",
        cumulative_qty=Decimal("0.5"),
    )
    adapter.reserve_exit(
        handoff.source_instruction_id,
        reservation_id="resrst1",
        exit_kind="STOP",
        quantity=Decimal("0.5"),
        client_order_id="exitrst01",
    )
    fresh = _adapter(pg_engine)
    assert fresh._handoffs == {}
    assert fresh._handoff_ids == {}
    assert fresh._claims == {}
    recovered = fresh.recover_durable(handoff.source_instruction_id)
    assert recovered.client_order_id == client
    assert recovered.admission_id == handoff.durable_admission_id
    assert recovered.entry_state == "PARTIAL_FILL"
    assert recovered.filled_qty == Decimal("0.5")
    position = fresh.read_position(handoff.source_instruction_id)
    assert position.outstanding_exit_reservations == Decimal("0.5")
    reconstructed = fresh.reconstruct_after_restart(handoff.source_instruction_id)
    assert reconstructed["may_resubmit"] is False
    assert reconstructed["authorizes_submission"] is False
    replay = fresh.persist_fill(
        handoff.source_instruction_id,
        fill_event_id="fillrst1",
        broker_order_id="brokerrst1",
        client_order_id=client,
        role="ENTRY",
        cumulative_qty=Decimal("0.5"),
    )
    assert replay.replay is True
    stale = _adapter(pg_engine)
    stale.recover_durable(handoff.source_instruction_id)
    stale._claims[handoff.source_instruction_id] = replace(
        stale._claims[handoff.source_instruction_id],
        claim_generation=0,
    )
    with pytest.raises(Exception) as caught:
        stale.persist_fill(
            handoff.source_instruction_id,
            fill_event_id="fillrst2",
            broker_order_id="brokerrst1",
            client_order_id=client,
            role="ENTRY",
            cumulative_qty=Decimal("1"),
        )
    reason = getattr(caught.value, "code", None) or getattr(caught.value, "reason", "")
    assert reason == "STALE_CLAIM_GENERATION"


def test_fresh_process_restart_does_not_resubmit(pg_engine) -> None:
    adapter, handoff = _ready(pg_engine, "bindprc1")
    client = adapter.restart_view(handoff.source_instruction_id).client_order_id or ""
    adapter.persist_unknown(handoff.source_instruction_id)
    script = """
import json, os, sys
from datetime import UTC, datetime
from tests.integration.lane2a_v5_support import binding, engine
from swingtrade.lane2a.lane4a_consumer import Lane4ADurabilityAdapter
NOW = datetime(2026, 12, 24, 15, 0, tzinfo=UTC)
adapter = Lane4ADurabilityAdapter(
    engine(), binding=binding(), lease_owner="lane2a-consumer", now=lambda: NOW
)
assert adapter._handoffs == {}
assert adapter._claims == {}
record = adapter.recover_durable(sys.argv[1])
view = adapter.reconstruct_after_restart(sys.argv[1])
print(json.dumps({
    "client_order_id": record.client_order_id,
    "entry_state": record.entry_state,
    "may_resubmit": view["may_resubmit"],
    "authorizes_submission": view["authorizes_submission"],
    "admission_id": record.admission_id,
}))
"""
    env = os.environ.copy()
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[2] / "src")
    completed = subprocess.run(
        [sys.executable, "-c", script, handoff.source_instruction_id],
        check=False,
        capture_output=True,
        text=True,
        env=env,
        cwd=str(Path(__file__).resolve().parents[2]),
    )
    assert completed.returncode == 0, completed.stderr
    payload = json.loads(completed.stdout.strip().splitlines()[-1])
    assert payload["client_order_id"] == client
    assert payload["entry_state"] == "UNKNOWN"
    assert payload["may_resubmit"] is False
    assert payload["authorizes_submission"] is False
    assert payload["admission_id"] == handoff.durable_admission_id


def test_frozen_execution_survives_fresh_recovery(pg_engine) -> None:
    adapter, handoff = _ready(pg_engine, "bindfrz1")
    client = adapter.restart_view(handoff.source_instruction_id).client_order_id or ""
    adapter.persist_fill(
        handoff.source_instruction_id,
        fill_event_id="fillfrz1",
        broker_order_id="brokerfrz1",
        client_order_id=client,
        role="ENTRY",
        cumulative_qty=Decimal("2"),
    )
    fresh = _adapter(pg_engine)
    recovered = fresh.recover_durable(handoff.source_instruction_id)
    assert recovered.blocked_reason == "EXECUTION_FROZEN"
    assert fresh.read_position(handoff.source_instruction_id).execution_frozen is True
