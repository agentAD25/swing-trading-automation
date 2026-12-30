"""Disposable PostgreSQL protected-lifecycle durability tests."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import text

from swingtrade.lane4a.accounting import ExitObservation, FillEvent, NativeOcoEvidence
from swingtrade.lane4a.admission import admit_handoff, admit_protected_handoff
from swingtrade.lane4a.broker import record_broker_observation, record_protection_acceptance
from swingtrade.lane4a.consumer import (
    admit_protected_developmental_handoff,
    bind_exit_order,
    claim_exclusive_attempt,
    inspect_admission_capacity,
    persist_exit_observation,
    persist_fill_event,
    persist_native_oco_evidence,
    persist_parent_broker_identity,
    persist_pre_dispatch,
    persist_protection_event,
    persist_unknown,
    read_observed_fill_economics,
    read_position_accounting,
    reconstruct_protected_lifecycle_view,
    release_exit,
    require_existing_admission,
    reserve_exit_quantity,
)
from swingtrade.lane4a.errors import (
    TradeCompletionDurabilityConflict,
    TradeCompletionDurabilityRejected,
)
from swingtrade.lane4a.handoff import recover_handoff
from swingtrade.lane4a.store import (
    authenticate_reply,
    bind_economics,
    prepare_request,
    record_idea,
    record_reply,
    record_send_intent,
    record_send_outcome,
)
from tests.integration.lane4a_postgres_support import engine, prepare, truncate_lane4a
from tests.integration.test_lane4a_postgres import _open_approved
from tests.unit.lane4a_support import (
    ACCOUNT,
    DIGEST_A,
    FINGERPRINT,
    NOW,
    grant,
    protected_revision,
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


def _protected_ready(connection, suffix: str, owner: str = "worker_p"):
    request, frozen = _open_approved(connection, suffix, protected=True)
    view = admit_protected_developmental_handoff(
        connection,
        request,
        grant=grant(),
        recorded_at=NOW,
        event_id=f"event_{suffix}",
        max_notional="190.50",
        authorization_ref=f"auth_{suffix}",
    )
    claim = claim_exclusive_attempt(
        connection, view.admission.handoff_id, lease_owner=owner, now=NOW
    )
    persist_pre_dispatch(
        connection,
        view.admission.handoff_id,
        lease_owner=owner,
        claim_generation=claim.claim_generation,
        now=NOW,
    )
    return request, frozen, view, claim


def _ack(connection, view, claim, owner: str = "worker_p", order_id: str = "brokerprot1"):
    record_broker_observation(
        connection,
        view.admission.handoff_id,
        event_id=f"event_ack_{order_id[-8:]}",
        broker_status="accepted",
        broker_order_id=order_id,
        fill_quantity="0",
        observed_at="2026-12-24T15:00:00Z",
        outcome="ACKNOWLEDGED",
        lease_owner=owner,
        claim_generation=claim.claim_generation,
        now=NOW,
    )
    persist_parent_broker_identity(
        connection,
        view.admission.handoff_id,
        broker_order_id=order_id,
        recorded_at=NOW,
    )


def _fill(
    connection,
    view,
    claim,
    *,
    fill_id: str,
    qty: str,
    role: str = "ENTRY",
    order_id: str = "brokerprot1",
    reservation_id: str | None = None,
    client_order_id: str | None = None,
    price: str | None = None,
    owner: str = "worker_p",
):
    return persist_fill_event(
        connection,
        view.admission.handoff_id,
        FillEvent(
            broker_fill_id=fill_id,
            broker_order_id=order_id,
            client_order_id=client_order_id or view.admission.client_order_id,
            role=role,
            cumulative_qty=Decimal(qty),
            observed_at=NOW,
            account_binding=ACCOUNT,
            reservation_id=reservation_id,
            fill_price=None if price is None else Decimal(price),
        ),
        lease_owner=owner,
        claim_generation=claim.claim_generation,
        now=NOW,
    )


def _reserve_pair(connection, view, claim):
    stop = reserve_exit_quantity(
        connection,
        view.admission.handoff_id,
        reservation_id="resv_stop_01",
        exit_kind="STOP",
        quantity=Decimal("1"),
        coverage_group="oco_prot_01",
        account_binding=ACCOUNT,
        client_order_id="clientstop1",
        lease_owner="worker_p",
        claim_generation=claim.claim_generation,
        recorded_at=NOW,
        now=NOW,
    )
    persist_native_oco_evidence(
        connection,
        NativeOcoEvidence(
            evidence_id="oco_prot_01",
            handoff_id=view.admission.handoff_id,
            coverage_group="oco_prot_01",
            account_binding=ACCOUNT,
            reservation_id_a="resv_stop_01",
            reservation_id_b="resv_tgt_001",
            client_order_id_a="clientstop1",
            client_order_id_b="clienttgt01",
            broker_order_id_a="brokerstop1",
            broker_order_id_b="brokertgt01",
            observed_at=NOW,
        ),
        lease_owner="worker_p",
        claim_generation=claim.claim_generation,
        now=NOW,
    )
    target = reserve_exit_quantity(
        connection,
        view.admission.handoff_id,
        reservation_id="resv_tgt_001",
        exit_kind="TARGET",
        quantity=Decimal("1"),
        coverage_group="oco_prot_01",
        account_binding=ACCOUNT,
        client_order_id="clienttgt01",
        lease_owner="worker_p",
        claim_generation=claim.claim_generation,
        recorded_at=NOW,
        now=NOW,
    )
    bind_exit_order(
        connection,
        "resv_stop_01",
        broker_order_id="brokerstop1",
        client_order_id="clientstop1",
        account_binding=ACCOUNT,
        lease_owner="worker_p",
        claim_generation=claim.claim_generation,
        now=NOW,
    )
    bind_exit_order(
        connection,
        "resv_tgt_001",
        broker_order_id="brokertgt01",
        client_order_id="clienttgt01",
        account_binding=ACCOUNT,
        lease_owner="worker_p",
        claim_generation=claim.claim_generation,
        now=NOW,
    )
    return stop, target


def test_authorized_synthetic_protected_admission(pg_engine) -> None:
    with pg_engine.begin() as connection:
        request, frozen, view, _claim = _protected_ready(connection, "protadm01")
        assert view.admission.authorizes_submission is False
        assert view.admission.eligibility == "DEVELOPMENTAL_PROTECTED_ADMITTED"
        assert view.authorizes_submission is False
        recovered = recover_handoff(connection, view.admission.handoff_id)
        assert recovered["max_notional"] == "190.50"
        assert recovered["authorization_ref"] == "auth_protadm01"
        assert recovered["broker_idempotency_identity"] == view.admission.client_order_id
        assert recovered["receipt_digest"] == frozen.economics_digest
        assert recovered["economics_digest"] == frozen.economics_digest
        lifecycle = reconstruct_protected_lifecycle_view(connection, view.admission.handoff_id)
        assert Decimal(str(lifecycle.stop_loss_price)) == Decimal("185.00")
        assert lifecycle.protection_state == "INTENDED"
        assert lifecycle.active_protection is False
        assert lifecycle.operationally_executable is False
        replay = admit_handoff(
            connection,
            request,
            grant=grant(),
            recorded_at=NOW,
            event_id="event_oprt_001",
        )
        assert replay.authorizes_submission is False
        existing = require_existing_admission(connection, request, grant=grant())
        assert existing.admission.handoff_id == view.admission.handoff_id
    with pg_engine.begin() as connection:
        request, _frozen = _open_approved(connection, "opdeny01", protected=True)
        with pytest.raises(TradeCompletionDurabilityRejected) as operational:
            admit_handoff(
                connection,
                request,
                grant=grant(),
                recorded_at=NOW,
                event_id="event_opdn_001",
            )
        assert operational.value.code in {
            "ADMISSION_NOT_ELIGIBLE",
            "PROTECTION_UNSUPPORTED",
            "HANDOFF_BLOCKED",
        }


def test_unapproved_protected_admission_rejected(pg_engine) -> None:
    with pg_engine.begin() as connection:
        idea, request = "idea_unap_0001", "apr_unap_0001"
        record_idea(
            connection,
            source_instruction_id=idea,
            source_content_digest=DIGEST_A,
            source_fingerprint=FINGERPRINT,
            recorded_at=NOW,
        )
        prepare_request(
            connection,
            approval_request_id=request,
            source_instruction_id=idea,
            source_content_digest=DIGEST_A,
            campaign_id="campaign_paper_001",
            completion_revision=1,
            expires_at=NOW + timedelta(hours=4),
        )
        record_send_intent(
            connection, request, outgoing_message_id="out_unap_0001", recorded_at=NOW
        )
        record_send_outcome(
            connection,
            request,
            outgoing_message_id="out_unap_0001",
            outcome="SENT",
            recorded_at=NOW,
        )
        record_reply(
            connection,
            request,
            reply_id="reply_unap_0001",
            source_content_digest=DIGEST_A,
            recorded_at=NOW,
        )
        authenticate_reply(
            connection, request, reply_id="reply_unap_0001", recorded_at=NOW
        )
        frozen = protected_revision(
            source_instruction_id=idea, approval_request_id=request
        )
        bind_economics(connection, frozen, recorded_at=NOW)
        with pytest.raises(TradeCompletionDurabilityRejected) as caught:
            admit_protected_developmental_handoff(
                connection,
                request,
                grant=grant(),
                recorded_at=NOW,
                event_id="event_unap_001",
            )
        assert caught.value.code == "DURABLE_APPROVAL_REQUIRED"


def test_existing_admission_only_lifecycle_consumption(pg_engine) -> None:
    with pg_engine.begin() as connection:
        request, _frozen = _open_approved(connection, "exist001", protected=True)
        with pytest.raises(TradeCompletionDurabilityRejected) as missing:
            require_existing_admission(connection, request, grant=grant())
        assert missing.value.code == "DURABLE_ADMISSION_REQUIRED"
        admitted = admit_protected_developmental_handoff(
            connection,
            request,
            grant=grant(),
            recorded_at=NOW,
            event_id="event_exist001",
        )
        loaded = require_existing_admission(connection, request, grant=grant())
        assert loaded.admission.inserted is False
        assert loaded.admission.handoff_id == admitted.admission.handoff_id


def test_entry_ack_partial_complete_and_activation(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, _frozen, view, claim = _protected_ready(connection, "life0001")
        _ack(connection, view, claim)
        position = read_position_accounting(connection, view.admission.handoff_id)
        assert position.cumulative_entry_fills == Decimal("0")
        assert position.open_position == Decimal("0")
        _fill(connection, view, claim, fill_id="fillpart01", qty="0.4", price="190.50")
        persist_protection_event(
            connection,
            view.admission.handoff_id,
            kind="BROKER_ACCEPTED",
            payload={"pending": True},
            recorded_at=NOW,
        )
        partial = reconstruct_protected_lifecycle_view(connection, view.admission.handoff_id)
        assert partial.active_protection is False
        position = read_position_accounting(connection, view.admission.handoff_id)
        assert position.cumulative_entry_fills == Decimal("0.4")
        _fill(connection, view, claim, fill_id="fillfull01", qty="1", price="190.50")
        record_broker_observation(
            connection,
            view.admission.handoff_id,
            event_id="event_fill_life01",
            broker_status="filled",
            broker_order_id="brokerprot1",
            fill_quantity="1",
            observed_at="2026-12-24T15:02:00Z",
            outcome="FILL",
            lease_owner="worker_p",
            claim_generation=claim.claim_generation,
            now=NOW,
        )
        record_protection_acceptance(
            connection,
            view.admission.handoff_id,
            role="STOP",
            broker_order_id="brokerstop1",
            broker_status="accepted",
            lease_owner="worker_p",
            claim_generation=claim.claim_generation,
            now=NOW,
        )
        record_protection_acceptance(
            connection,
            view.admission.handoff_id,
            role="TARGET_1",
            broker_order_id="brokertgt01",
            broker_status="accepted",
            lease_owner="worker_p",
            claim_generation=claim.claim_generation,
            now=NOW,
        )
        persist_protection_event(
            connection,
            view.admission.handoff_id,
            kind="ACTIVATED",
            payload={"source": "broker"},
            recorded_at=NOW + timedelta(seconds=1),
        )
        active = reconstruct_protected_lifecycle_view(connection, view.admission.handoff_id)
        assert active.broker_accepted_protection is True
        assert active.active_protection is True
        _reserve_pair(connection, view, claim)
        _fill(
            connection,
            view,
            claim,
            fill_id="fillstop01",
            qty="1",
            role="EXIT",
            order_id="brokerstop1",
            reservation_id="resv_stop_01",
            client_order_id="clientstop1",
            price="185.00",
        )
        persist_exit_observation(
            connection,
            ExitObservation(
                observation_id="obs_tgt_cancel",
                reservation_id="resv_tgt_001",
                broker_order_id="brokertgt01",
                client_order_id="clienttgt01",
                kind="CANCELLED",
                observed_at=NOW,
                account_binding=ACCOUNT,
            ),
            lease_owner="worker_p",
            claim_generation=claim.claim_generation,
            now=NOW,
        )
        release_exit(
            connection,
            "resv_tgt_001",
            account_binding=ACCOUNT,
            lease_owner="worker_p",
            claim_generation=claim.claim_generation,
            reason="CANCELLED",
            now=NOW,
            observation_id="obs_tgt_cancel",
        )
        persist_protection_event(
            connection,
            view.admission.handoff_id,
            kind="SIBLING_CANCELLED",
            payload={"reservation_id": "resv_tgt_001"},
            recorded_at=NOW + timedelta(seconds=2),
        )
        persist_protection_event(
            connection,
            view.admission.handoff_id,
            kind="POSITION_FLAT",
            payload={"confirmed": True},
            recorded_at=NOW + timedelta(seconds=3),
        )
        closed = reconstruct_protected_lifecycle_view(connection, view.admission.handoff_id)
        assert closed.position_flat_confirmed is True
        economics = read_observed_fill_economics(connection, view.admission.handoff_id)
        assert economics["realized_paper_pnl"] is not None


def test_target_fill_and_sibling_cancellation(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, _frozen, view, claim = _protected_ready(connection, "tgtfill01")
        _ack(connection, view, claim, order_id="brokerprt2")
        _fill(connection, view, claim, fill_id="filltgtent", qty="1", order_id="brokerprt2")
        _reserve_pair(connection, view, claim)
        _fill(
            connection,
            view,
            claim,
            fill_id="filltgt001",
            qty="1",
            role="EXIT",
            order_id="brokertgt01",
            reservation_id="resv_tgt_001",
            client_order_id="clienttgt01",
        )
        persist_exit_observation(
            connection,
            ExitObservation(
                observation_id="obs_stop_cxl",
                reservation_id="resv_stop_01",
                broker_order_id="brokerstop1",
                client_order_id="clientstop1",
                kind="CANCELLED",
                observed_at=NOW,
                account_binding=ACCOUNT,
            ),
            lease_owner="worker_p",
            claim_generation=claim.claim_generation,
            now=NOW,
        )
        release_exit(
            connection,
            "resv_stop_01",
            account_binding=ACCOUNT,
            lease_owner="worker_p",
            claim_generation=claim.claim_generation,
            reason="CANCELLED",
            now=NOW,
            observation_id="obs_stop_cxl",
        )
        persist_protection_event(
            connection,
            view.admission.handoff_id,
            kind="SIBLING_CANCELLED",
            payload={"reservation_id": "resv_stop_01"},
            recorded_at=NOW,
        )
        persist_protection_event(
            connection,
            view.admission.handoff_id,
            kind="POSITION_FLAT",
            payload={"confirmed": True},
            recorded_at=NOW + timedelta(seconds=1),
        )
        assert reconstruct_protected_lifecycle_view(
            connection, view.admission.handoff_id
        ).position_flat_confirmed


def test_missing_rejected_simultaneous_and_replay(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, _frozen, view, claim = _protected_ready(connection, "miss0001")
        _ack(connection, view, claim, order_id="brokerprt3")
        _fill(connection, view, claim, fill_id="fillmiss01", qty="1", order_id="brokerprt3")
        persist_protection_event(
            connection,
            view.admission.handoff_id,
            kind="MISSING",
            payload={"role": "STOP"},
            recorded_at=NOW,
        )
        persist_protection_event(
            connection,
            view.admission.handoff_id,
            kind="GAP",
            payload={"reason": "child_absent"},
            recorded_at=NOW + timedelta(seconds=1),
        )
        gapped = reconstruct_protected_lifecycle_view(connection, view.admission.handoff_id)
        assert gapped.protection_state == "GAP"
        persist_protection_event(
            connection,
            view.admission.handoff_id,
            kind="REJECTED",
            payload={"role": "TARGET_1"},
            recorded_at=NOW + timedelta(seconds=2),
        )
    with pg_engine.begin() as connection:
        _request, _frozen, view, claim = _protected_ready(connection, "simul001")
        _ack(connection, view, claim, order_id="brokerprt4")
        _fill(connection, view, claim, fill_id="fillsim001", qty="1", order_id="brokerprt4")
        _reserve_pair(connection, view, claim)
        _fill(
            connection,
            view,
            claim,
            fill_id="fillsimstp",
            qty="1",
            role="EXIT",
            order_id="brokerstop1",
            reservation_id="resv_stop_01",
            client_order_id="clientstop1",
        )
        second = _fill(
            connection,
            view,
            claim,
            fill_id="fillsimtgt",
            qty="1",
            role="EXIT",
            order_id="brokertgt01",
            reservation_id="resv_tgt_001",
            client_order_id="clienttgt01",
        )
        assert second.frozen is True
        replay = _fill(
            connection,
            view,
            claim,
            fill_id="fillsimstp",
            qty="1",
            role="EXIT",
            order_id="brokerstop1",
            reservation_id="resv_stop_01",
            client_order_id="clientstop1",
        )
        assert replay.replay is True


def test_partial_overfill_cancel_uncertainty_and_delayed_fill(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, _frozen, view, claim = _protected_ready(connection, "part0001")
        _ack(connection, view, claim, order_id="brokerprt5")
        _fill(connection, view, claim, fill_id="fillp00001", qty="0.3", order_id="brokerprt5")
        _fill(connection, view, claim, fill_id="fillp00002", qty="0.7", order_id="brokerprt5")
        _fill(connection, view, claim, fill_id="fillp00003", qty="1", order_id="brokerprt5")
        position = read_position_accounting(connection, view.admission.handoff_id)
        assert position.cumulative_entry_fills == Decimal("1")
        _reserve_pair(connection, view, claim)
        over = _fill(
            connection,
            view,
            claim,
            fill_id="fillover01",
            qty="2",
            role="EXIT",
            order_id="brokerstop1",
            reservation_id="resv_stop_01",
            client_order_id="clientstop1",
        )
        assert over.frozen is True
    with pg_engine.begin() as connection:
        _request, _frozen, view, claim = _protected_ready(connection, "uncert01")
        persist_unknown(
            connection,
            view.admission.handoff_id,
            lease_owner="worker_p",
            claim_generation=claim.claim_generation,
            now=NOW,
        )
        persist_protection_event(
            connection,
            view.admission.handoff_id,
            kind="CANCEL_UNCERTAIN",
            payload={"reason": "cancel_unconfirmed"},
            recorded_at=NOW,
        )
        persist_protection_event(
            connection,
            view.admission.handoff_id,
            kind="UNKNOWN",
            payload={"reason": "broker_unknown"},
            recorded_at=NOW + timedelta(seconds=1),
        )
        view_u = reconstruct_protected_lifecycle_view(connection, view.admission.handoff_id)
        assert view_u.cancellation_uncertain is True
        recovered = recover_handoff(connection, view.admission.handoff_id)
        assert recovered["may_resubmit"] is False


def test_restart_mismatch_authority_live_and_ceilings(pg_engine) -> None:
    with pg_engine.begin() as connection:
        request, frozen = _open_approved(connection, "rstrt001", protected=True)
        view = admit_protected_developmental_handoff(
            connection,
            request,
            grant=grant(daily_risk_id="risk_paper_rstrt01"),
            recorded_at=NOW,
            event_id="event_rstrt001",
        )
        claim = claim_exclusive_attempt(
            connection, view.admission.handoff_id, lease_owner="worker_p", now=NOW
        )
        persist_pre_dispatch(
            connection,
            view.admission.handoff_id,
            lease_owner="worker_p",
            claim_generation=claim.claim_generation,
            now=NOW,
        )
        _ack(connection, view, claim, order_id="brokerprt7")
        _fill(connection, view, claim, fill_id="fillrstrt1", qty="1", order_id="brokerprt7")
        handoff_id = view.admission.handoff_id
        request_id = request
    with pg_engine.begin() as connection:
        reconstructed = reconstruct_protected_lifecycle_view(connection, handoff_id)
        assert reconstructed.handoff_id == handoff_id
        assert Decimal(str(reconstructed.stop_loss_price)) == Decimal("185.00")
        loaded = require_existing_admission(
            connection, request_id, grant=grant(daily_risk_id="risk_paper_rstrt01")
        )
        assert loaded.admission.handoff_id == handoff_id
    with pg_engine.begin() as connection:
        request, _frozen = _open_approved(connection, "mism0001", protected=True)
        admit_protected_developmental_handoff(
            connection,
            request,
            grant=grant(daily_risk_id="risk_paper_mism001"),
            recorded_at=NOW,
            event_id="event_mism0001",
        )
        with pytest.raises(TradeCompletionDurabilityRejected) as account:
            require_existing_admission(
                connection,
                request,
                grant=grant(
                    account_binding="11" * 32, daily_risk_id="risk_paper_mism001"
                ),
            )
        assert account.value.code == "ACCOUNT_BINDING_MISMATCH"
        with pytest.raises(TradeCompletionDurabilityRejected) as campaign:
            require_existing_admission(
                connection,
                request,
                grant=grant(
                    campaign_id="campaign_other_001",
                    daily_risk_id="risk_paper_mism001",
                ),
            )
        assert campaign.value.code == "CAMPAIGN_BINDING_MISMATCH"
        with pytest.raises(TradeCompletionDurabilityRejected) as absent:
            admit_protected_handoff(
                connection,
                request,
                grant=None,
                recorded_at=NOW,
                event_id="event_abs_0001",
            )
        assert absent.value.code == "OPERATIONAL_GRANT_ABSENT"
        with pytest.raises(TradeCompletionDurabilityRejected) as live:
            admit_protected_handoff(
                connection,
                request,
                grant=grant(host="api.alpaca.markets", environment="live"),
                recorded_at=NOW,
                event_id="event_live_001",
            )
        assert live.value.code == "LIVE_DESTINATION_DENIED"
    with pg_engine.begin() as connection:
        for index in range(3):
            suffix = f"ceil000{index}"
            request, _frozen = _open_approved(connection, suffix, protected=True)
            admit_protected_developmental_handoff(
                connection,
                request,
                grant=grant(),
                recorded_at=NOW,
                event_id=f"event_{suffix}",
            )
        request, _frozen = _open_approved(connection, "ceil0003", protected=True)
        with pytest.raises(
            (TradeCompletionDurabilityRejected, TradeCompletionDurabilityConflict)
        ):
            admit_protected_developmental_handoff(
                connection,
                request,
                grant=grant(),
                recorded_at=NOW,
                event_id="event_ceil0003",
            )
        capacity = inspect_admission_capacity(
            connection,
            campaign_id="campaign_paper_001",
            account_namespace="account_synthetic",
            daily_risk_id="risk_paper_000001",
        )
        assert capacity.daily_ceiling == 3
        assert capacity.campaign_ceiling == 8
        assert capacity.option_a_issued is False
        assert capacity.counting_rules_unchanged is True
        assert capacity.close_only_blocked_by_exhausted_entry_capacity is True


def test_distinct_expired_rejected_cancelled_and_missing_prices(pg_engine) -> None:
    with pg_engine.begin() as connection:
        request, _frozen = _open_approved(connection, "expd0001", protected=True)
        view = admit_protected_developmental_handoff(
            connection,
            request,
            grant=grant(daily_risk_id="risk_paper_expd001"),
            recorded_at=NOW,
            event_id="event_expd0001",
        )
        claim = claim_exclusive_attempt(
            connection, view.admission.handoff_id, lease_owner="worker_p", now=NOW
        )
        persist_pre_dispatch(
            connection,
            view.admission.handoff_id,
            lease_owner="worker_p",
            claim_generation=claim.claim_generation,
            now=NOW,
        )
        _ack(connection, view, claim, order_id="brokerprt8")
        record_broker_observation(
            connection,
            view.admission.handoff_id,
            event_id="event_expd_001",
            broker_status="expired",
            broker_order_id="brokerprt8",
            fill_quantity="0",
            observed_at="2026-12-24T16:00:00Z",
            outcome="EXPIRED",
            lease_owner="worker_p",
            claim_generation=claim.claim_generation,
            now=NOW,
        )
        recovered = recover_handoff(connection, view.admission.handoff_id)
        assert recovered["broker_state"] == "EXPIRED"
        assert recovered["last_broker_outcome"] == "EXPIRED"
    with pg_engine.begin() as connection:
        request, _frozen = _open_approved(connection, "rejt0001", protected=True)
        view = admit_protected_developmental_handoff(
            connection,
            request,
            grant=grant(daily_risk_id="risk_paper_rejt001"),
            recorded_at=NOW,
            event_id="event_rejt0001",
        )
        claim = claim_exclusive_attempt(
            connection, view.admission.handoff_id, lease_owner="worker_p", now=NOW
        )
        persist_pre_dispatch(
            connection,
            view.admission.handoff_id,
            lease_owner="worker_p",
            claim_generation=claim.claim_generation,
            now=NOW,
        )
        record_broker_observation(
            connection,
            view.admission.handoff_id,
            event_id="event_rejt_001",
            broker_status="rejected",
            broker_order_id="brokerprt9",
            fill_quantity="0",
            observed_at="2026-12-24T15:00:00Z",
            outcome="REJECTED",
            lease_owner="worker_p",
            claim_generation=claim.claim_generation,
            now=NOW,
        )
        recovered = recover_handoff(connection, view.admission.handoff_id)
        assert recovered["broker_state"] == "REJECTED"
        assert recovered["last_broker_outcome"] == "REJECTED"
    with pg_engine.begin() as connection:
        request, _frozen = _open_approved(connection, "cxl00001", protected=True)
        view = admit_protected_developmental_handoff(
            connection,
            request,
            grant=grant(daily_risk_id="risk_paper_cxl0001"),
            recorded_at=NOW,
            event_id="event_cxl00001",
        )
        claim = claim_exclusive_attempt(
            connection, view.admission.handoff_id, lease_owner="worker_p", now=NOW
        )
        persist_pre_dispatch(
            connection,
            view.admission.handoff_id,
            lease_owner="worker_p",
            claim_generation=claim.claim_generation,
            now=NOW,
        )
        _ack(connection, view, claim, order_id="brokerpr10")
        record_broker_observation(
            connection,
            view.admission.handoff_id,
            event_id="event_cxl_0001",
            broker_status="canceled",
            broker_order_id="brokerpr10",
            fill_quantity="0",
            observed_at="2026-12-24T15:10:00Z",
            outcome="CANCELLED",
            lease_owner="worker_p",
            claim_generation=claim.claim_generation,
            now=NOW,
        )
        recovered = recover_handoff(connection, view.admission.handoff_id)
        assert recovered["broker_state"] == "CANCELLED"
    with pg_engine.begin() as connection:
        request, _frozen = _open_approved(connection, "nopx0001", protected=True)
        view = admit_protected_developmental_handoff(
            connection,
            request,
            grant=grant(daily_risk_id="risk_paper_nopx001"),
            recorded_at=NOW,
            event_id="event_nopx0001",
        )
        claim = claim_exclusive_attempt(
            connection, view.admission.handoff_id, lease_owner="worker_p", now=NOW
        )
        persist_pre_dispatch(
            connection,
            view.admission.handoff_id,
            lease_owner="worker_p",
            claim_generation=claim.claim_generation,
            now=NOW,
        )
        _ack(connection, view, claim, order_id="brokerpr11")
        _fill(connection, view, claim, fill_id="fillnopx01", qty="1", order_id="brokerpr11")
        economics = read_observed_fill_economics(connection, view.admission.handoff_id)
        assert economics["entry_average_price"] is None
        assert economics["realized_paper_pnl"] is None
        stored = connection.execute(
            text(
                "SELECT fill_price FROM lane4a_fill_events WHERE handoff_id = :id"
            ),
            {"id": view.admission.handoff_id},
        ).scalar()
        assert stored is None


def test_broker_ledger_disagreement_freezes(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, _frozen, view, claim = _protected_ready(connection, "dagr0001")
        _ack(connection, view, claim, order_id="brokerpr12")
        _fill(connection, view, claim, fill_id="filldagr01", qty="1", order_id="brokerpr12")
        persist_protection_event(
            connection,
            view.admission.handoff_id,
            kind="FROZEN",
            payload={"reason": "BROKER_LEDGER_DISAGREEMENT"},
            recorded_at=NOW,
        )
        frozen = reconstruct_protected_lifecycle_view(connection, view.admission.handoff_id)
        assert frozen.protection_state == "FROZEN"
        with pytest.raises(TradeCompletionDurabilityRejected) as flat:
            persist_protection_event(
                connection,
                view.admission.handoff_id,
                kind="POSITION_FLAT",
                payload={"confirmed": True},
                recorded_at=NOW + timedelta(seconds=1),
            )
        assert flat.value.code == "POSITION_NOT_FLAT"
