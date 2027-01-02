"""Existing-admission enforcement for the Lane 2A v5 execution consumer."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest
from sqlalchemy import text

from swingtrade.lane2a.broker import SyntheticLane2ABroker
from swingtrade.lane2a.contract import lane3a_economics_digest
from swingtrade.lane2a.errors import Lane2ARejected
from swingtrade.lane2a.lane4a_consumer import Lane4ADurabilityAdapter
from swingtrade.lane2a.lifecycle import run_approved_trade_lifecycle
from swingtrade.lane4a.errors import TradeCompletionDurabilityRejected
from tests.integration.lane2a_v5_support import (
    NOW,
    admit_fixture,
    binding,
    bound_handoff,
    engine,
    prepare,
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


def _counts(pg_engine) -> tuple[int, int, int]:
    with pg_engine.connect() as connection:
        handoffs = int(
            connection.execute(text("SELECT COUNT(*) FROM lane4a_execution_handoffs")).scalar() or 0
        )
        intents = int(connection.execute(text("SELECT COUNT(*) FROM order_intents")).scalar() or 0)
        outbox = int(connection.execute(text("SELECT COUNT(*) FROM outbox_items")).scalar() or 0)
    return handoffs, intents, outbox


def test_missing_admission_is_rejected_without_creating_durable_state(pg_engine) -> None:
    handoff = bound_handoff(pg_engine, "admiss01", admit=False)
    adapter = _adapter(pg_engine)
    adapter.require_authenticated_approval(handoff)
    before = _counts(pg_engine)
    with pytest.raises(Lane2ARejected) as caught:
        adapter.require_admitted_handoff(handoff)
    assert caught.value.reason == "DURABLE_ADMISSION_REQUIRED"
    assert stored_admission(pg_engine, handoff.approval_request_id) is None
    assert _counts(pg_engine) == before == (0, 0, 0)


def test_lifecycle_without_admission_does_not_submit(pg_engine) -> None:
    handoff = bound_handoff(pg_engine, "admiss02", admit=False)
    adapter = _adapter(pg_engine)
    broker = SyntheticLane2ABroker()
    with pytest.raises(Lane2ARejected) as caught:
        run_approved_trade_lifecycle(
            handoff,
            now=NOW,
            durability=adapter,
            broker=broker,
            grant=engineering_grant(
                grant_id="CURRENT_AAPL_BUY_1_LIMIT_DAY",
                max_notional=handoff.max_notional,
            ),
        )
    assert caught.value.reason == "DURABLE_ADMISSION_REQUIRED"
    assert broker.calls == []
    assert _counts(pg_engine) == (0, 0, 0)


def test_fabricated_admission_and_outbox_identities_fail_closed(pg_engine) -> None:
    handoff = bound_handoff(pg_engine, "admiss03")
    adapter = _adapter(pg_engine)
    before = _counts(pg_engine)
    fabricated_admission = replace(handoff, durable_admission_id="hnd_fabricated_admission")
    fabricated_admission = replace(
        fabricated_admission,
        upstream_approval_digest=lane3a_economics_digest(fabricated_admission),
    )
    with pytest.raises(Lane2ARejected) as admission:
        adapter.require_admitted_handoff(fabricated_admission)
    assert admission.value.reason == "ADMISSION_IDENTITY_MISMATCH"
    fabricated_outbox = replace(handoff, outbox_delivery_id="intent_fabricated_outbox")
    fabricated_outbox = replace(
        fabricated_outbox,
        upstream_approval_digest=lane3a_economics_digest(fabricated_outbox),
    )
    with pytest.raises(Lane2ARejected) as outbox:
        adapter.require_admitted_handoff(fabricated_outbox)
    assert outbox.value.reason == "OUTBOX_IDENTITY_MISMATCH"
    stored = stored_admission(pg_engine, handoff.approval_request_id)
    assert stored is not None
    assert stored["handoff_id"] == handoff.durable_admission_id
    assert stored["intent_id"] == handoff.outbox_delivery_id
    assert _counts(pg_engine) == before


def test_wrong_account_or_campaign_fails_closed(pg_engine) -> None:
    handoff = bound_handoff(pg_engine, "admiss04")
    adapter = _adapter(pg_engine)
    before = _counts(pg_engine)
    wrong_account = replace(handoff, account_id="other_account")
    wrong_account = replace(
        wrong_account, upstream_approval_digest=lane3a_economics_digest(wrong_account)
    )
    with pytest.raises(Lane2ARejected) as account:
        adapter.require_admitted_handoff(wrong_account)
    assert account.value.reason == "ACCOUNT_IDENTITY_MISMATCH"
    wrong_campaign = replace(handoff, campaign_id="campaign_other_001")
    wrong_campaign = replace(
        wrong_campaign, upstream_approval_digest=lane3a_economics_digest(wrong_campaign)
    )
    with pytest.raises(Lane2ARejected) as campaign:
        adapter.require_admitted_handoff(wrong_campaign)
    assert campaign.value.reason == "CAMPAIGN_BINDING_MISMATCH"
    stored = stored_admission(pg_engine, handoff.approval_request_id)
    assert stored is not None
    assert stored["account_namespace"] == "account_synthetic"
    assert _counts(pg_engine) == before


def test_valid_existing_admission_and_duplicate_replay(pg_engine) -> None:
    handoff = bound_handoff(pg_engine, "admiss05")
    adapter = _adapter(pg_engine)
    first = adapter.require_admitted_handoff(handoff)
    replay = adapter.require_admitted_handoff(handoff)
    assert first.admission_id == handoff.durable_admission_id
    assert replay.admission_id == first.admission_id
    assert replay.outbox_id == first.outbox_id
    assert replay.client_order_id == first.client_order_id
    assert _counts(pg_engine) == (1, 1, 1)


def test_restart_does_not_create_a_second_admission(pg_engine) -> None:
    handoff = bound_handoff(pg_engine, "admiss06")
    adapter = _adapter(pg_engine)
    adapter.require_admitted_handoff(handoff)
    fresh = _adapter(pg_engine)
    recovered = fresh.recover_durable(handoff.source_instruction_id)
    replay = fresh.require_admitted_handoff(handoff)
    assert recovered.admission_id == handoff.durable_admission_id
    assert replay.admission_id == handoff.durable_admission_id
    assert recovered.client_order_id == replay.client_order_id
    assert _counts(pg_engine) == (1, 1, 1)
    missing = bound_handoff(pg_engine, "admiss07", admit=False)
    with pytest.raises(Lane2ARejected) as caught:
        fresh.recover_durable(missing.source_instruction_id)
    assert caught.value.reason == "DURABLE_ADMISSION_REQUIRED"
    assert stored_admission(pg_engine, missing.approval_request_id) is None
    assert _counts(pg_engine) == (1, 1, 1)


def test_concurrent_missing_admission_cannot_create_admission(pg_engine) -> None:
    handoff = bound_handoff(pg_engine, "admiss08", admit=False)

    def consume() -> str:
        adapter = _adapter(pg_engine)
        try:
            adapter.require_admitted_handoff(handoff)
        except Lane2ARejected as error:
            return error.reason
        return "ADMITTED"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: consume(), range(2)))
    assert results == ["DURABLE_ADMISSION_REQUIRED", "DURABLE_ADMISSION_REQUIRED"]
    assert stored_admission(pg_engine, handoff.approval_request_id) is None
    assert _counts(pg_engine) == (0, 0, 0)


def test_concurrent_existing_admission_does_not_duplicate(pg_engine) -> None:
    handoff = bound_handoff(pg_engine, "admiss09")

    def consume() -> str:
        adapter = _adapter(pg_engine)
        record = adapter.require_admitted_handoff(handoff)
        return record.admission_id

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: consume(), range(2)))
    assert results == [handoff.durable_admission_id, handoff.durable_admission_id]
    assert _counts(pg_engine) == (1, 1, 1)


def test_protected_lane4a_admission_remains_unsupported(pg_engine) -> None:
    handoff = bound_handoff(pg_engine, "admiss10", protected=True, admit=False)
    with pytest.raises(TradeCompletionDurabilityRejected) as caught:
        admit_fixture(pg_engine, handoff.approval_request_id, "admiss10")
    assert caught.value.code == "PROTECTION_UNSUPPORTED"
    assert stored_admission(pg_engine, handoff.approval_request_id) is None
    assert _counts(pg_engine) == (0, 0, 0)
