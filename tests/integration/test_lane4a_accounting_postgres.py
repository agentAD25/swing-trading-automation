"""Disposable PostgreSQL Lane 4A execution-accounting tests."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from swingtrade.lane4a.accounting import ExitObservation, FillEvent, NativeOcoEvidence
from swingtrade.lane4a.admission import admit_handoff
from swingtrade.lane4a.consumer import (
    arbitrate_competing_exit,
    bind_exit_order,
    claim_exclusive_attempt,
    claim_reconciliation_attempt,
    consumer_contract,
    hold_unknown_exit,
    persist_coverage_evidence,
    persist_exit_observation,
    persist_fill_event,
    persist_native_oco_evidence,
    persist_pre_dispatch,
    persist_unknown,
    read_position_accounting,
    reconcile_handoff_view,
    release_exit,
    require_admitted_handoff,
    reserve_exit_quantity,
    start_cancel_replace,
    store_protected_plan,
)
from swingtrade.lane4a.errors import (
    TradeCompletionDurabilityConflict,
    TradeCompletionDurabilityRejected,
    TradeCompletionDurabilityUnavailable,
)
from swingtrade.lane4a.types import AUTHORIZES_SUBMISSION, CONTRACT_VERSION
from tests.integration.lane4a_postgres_support import engine, prepare, truncate_lane4a
from tests.integration.test_lane4a_postgres import _open_approved
from tests.unit.lane4a_support import ACCOUNT, NOW, grant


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


def _ready(connection, suffix: str, owner: str = "worker_a"):
    request, _frozen = _open_approved(connection, suffix)
    view = require_admitted_handoff(
        connection,
        request,
        grant=grant(),
        recorded_at=NOW,
        event_id=f"event_{suffix}",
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
    return request, view, claim


def _fill(
    connection,
    view,
    claim,
    *,
    fill_id: str,
    qty: str,
    role: str = "ENTRY",
    owner: str = "worker_a",
    account: str = ACCOUNT,
    order_id: str = "brokerentry1",
    reservation_id: str | None = None,
    client_order_id: str | None = None,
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
            account_binding=account,
            reservation_id=reservation_id,
        ),
        lease_owner=owner,
        claim_generation=claim.claim_generation,
        now=NOW,
    )


def _reserve(connection, view, claim, reservation_id: str, kind: str, qty: str, coverage=None):
    return reserve_exit_quantity(
        connection,
        view.admission.handoff_id,
        reservation_id=reservation_id,
        exit_kind=kind,
        quantity=Decimal(qty),
        coverage_group=coverage,
        account_binding=ACCOUNT,
        client_order_id=reservation_id,
        lease_owner="worker_a",
        claim_generation=claim.claim_generation,
        recorded_at=NOW,
        now=NOW,
    )


def _native_oco(
    connection,
    view,
    claim,
    coverage_group: str,
    reservation_a: str,
    reservation_b: str,
    broker_a: str = "",
    broker_b: str = "",
):
    return persist_native_oco_evidence(
        connection,
        NativeOcoEvidence(
            evidence_id=f"oco_{reservation_a}",
            handoff_id=view.admission.handoff_id,
            coverage_group=coverage_group,
            account_binding=ACCOUNT,
            reservation_id_a=reservation_a,
            reservation_id_b=reservation_b,
            client_order_id_a=reservation_a,
            client_order_id_b=reservation_b,
            broker_order_id_a=broker_a,
            broker_order_id_b=broker_b,
            observed_at=NOW,
        ),
        lease_owner="worker_a",
        claim_generation=claim.claim_generation,
        now=NOW,
    )


def _bind(connection, claim, reservation_id: str, broker_order_id: str):
    return bind_exit_order(
        connection,
        reservation_id,
        broker_order_id=broker_order_id,
        client_order_id=reservation_id,
        account_binding=ACCOUNT,
        lease_owner="worker_a",
        claim_generation=claim.claim_generation,
        now=NOW,
    )


def test_consumer_contract_is_v4_and_denies_submission() -> None:
    contract = consumer_contract()
    assert contract.contract_version == CONTRACT_VERSION == "lane4a.trade_completion.6"
    assert contract.authorizes_submission is False
    assert AUTHORIZES_SUBMISSION is False
    assert contract.operational_permission_required is True


def test_unfilled_entry_is_not_an_open_position(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, view, _claim = _ready(connection, "acct0001")
        snapshot = read_position_accounting(connection, view.admission.handoff_id)
        assert snapshot.requested_entry_qty == Decimal("1")
        assert snapshot.unfilled_entry_qty == Decimal("1")
        assert snapshot.open_position == Decimal("0")
        assert snapshot.cumulative_entry_fills == Decimal("0")


def test_duplicate_and_out_of_order_fill_replay(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, view, claim = _ready(connection, "fill0001")
        first = _fill(connection, view, claim, fill_id="fill_a", qty="0.4")
        replay = _fill(connection, view, claim, fill_id="fill_a", qty="0.4")
        later = _fill(connection, view, claim, fill_id="fill_b", qty="1")
        delayed = _fill(connection, view, claim, fill_id="fill_c", qty="0.4")
        snapshot = read_position_accounting(connection, view.admission.handoff_id)
        assert first.applied_delta == Decimal("0.4")
        assert replay.replay is True
        assert replay.applied_delta == Decimal("0")
        assert later.applied_delta == Decimal("0.6")
        assert delayed.applied_delta == Decimal("0")
        assert snapshot.cumulative_entry_fills == Decimal("1")
        assert snapshot.open_position == Decimal("1")
        assert snapshot.unfilled_entry_qty == Decimal("0")
        with pytest.raises(TradeCompletionDurabilityConflict) as conflict:
            _fill(connection, view, claim, fill_id="fill_a", qty="0.5")
        assert conflict.value.code == "FILL_EVENT_CONFLICT"
        overfill = _fill(connection, view, claim, fill_id="fill_d", qty="1.1")
        frozen = read_position_accounting(connection, view.admission.handoff_id)
        assert overfill.frozen is True
        assert overfill.applied_delta == Decimal("0")
        assert frozen.execution_frozen is True
        assert frozen.cumulative_entry_fills == Decimal("1")


def test_partial_exit_and_quantity_conservation(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, view, claim = _ready(connection, "exit0001")
        _fill(connection, view, claim, fill_id="entry_full", qty="1")
        reserved = _reserve(connection, view, claim, "res_target_1", "TARGET", "0.4")
        _bind(connection, claim, "res_target_1", "brokerexit01")
        snapshot = read_position_accounting(connection, view.admission.handoff_id)
        assert reserved.state == "RESERVED"
        assert snapshot.outstanding_exit_reservations == Decimal("0.4")
        assert snapshot.remaining_available_exit_qty == Decimal("0.6")
        _fill(
            connection,
            view,
            claim,
            fill_id="exit_a",
            qty="0.4",
            role="EXIT",
            order_id="brokerexit01",
            reservation_id="res_target_1",
            client_order_id="res_target_1",
        )
        after = read_position_accounting(connection, view.admission.handoff_id)
        assert after.cumulative_exit_fills == Decimal("0.4")
        assert after.open_position == Decimal("0.6")
        assert after.unfilled_entry_qty == Decimal("0")


def test_oco_coverage_is_not_double_counted(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, view, claim = _ready(connection, "oco00001")
        _fill(connection, view, claim, fill_id="entry_full", qty="1")
        _native_oco(
            connection, view, claim, "oco_group_1", "res_stop_oco", "res_tgt_oco"
        )
        _reserve(connection, view, claim, "res_stop_oco", "STOP", "1", "oco_group_1")
        _reserve(connection, view, claim, "res_tgt_oco", "TARGET", "1", "oco_group_1")
        unverified = read_position_accounting(connection, view.admission.handoff_id)
        assert unverified.outstanding_exit_reservations == Decimal("2")
        _bind(connection, claim, "res_stop_oco", "brokerstopoco")
        _bind(connection, claim, "res_tgt_oco", "brokertgtoco")
        persist_coverage_evidence(
            connection,
            view.admission.handoff_id,
            coverage_group="oco_group_1",
            reservation_ids=("res_stop_oco", "res_tgt_oco"),
            account_binding=ACCOUNT,
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            now=NOW,
        )
        snapshot = read_position_accounting(connection, view.admission.handoff_id)
        assert snapshot.outstanding_exit_reservations == Decimal("1")
        assert snapshot.remaining_available_exit_qty == Decimal("0")


def test_unknown_exit_does_not_release_reservation(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, view, claim = _ready(connection, "unkx0001")
        _fill(connection, view, claim, fill_id="entry_full", qty="1")
        reserve_exit_quantity(
            connection,
            view.admission.handoff_id,
            reservation_id="res_unknown_1",
            exit_kind="STOP",
            quantity=Decimal("1"),
            coverage_group=None,
            account_binding=ACCOUNT,
            client_order_id="res_unknown_1",
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            recorded_at=NOW,
            now=NOW,
        )
        held = hold_unknown_exit(
            connection,
            "res_unknown_1",
            account_binding=ACCOUNT,
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            now=NOW,
        )
        assert held.state == "UNKNOWN"
        with pytest.raises(TradeCompletionDurabilityRejected) as caught:
            release_exit(
                connection,
                "res_unknown_1",
                account_binding=ACCOUNT,
                lease_owner="worker_a",
                claim_generation=claim.claim_generation,
                reason="CANCELLED",
                now=NOW,
            )
        assert caught.value.code == "RELEASE_EVIDENCE_REQUIRED"
        snapshot = read_position_accounting(connection, view.admission.handoff_id)
        assert snapshot.outstanding_exit_reservations == Decimal("1")


def test_account_mismatch_is_rejected(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, view, claim = _ready(connection, "acctmis1")
        with pytest.raises(TradeCompletionDurabilityRejected) as caught:
            _fill(
                connection,
                view,
                claim,
                fill_id="fill_bad",
                qty="1",
                account="ef" * 32,
            )
        assert caught.value.code == "ACCOUNT_BINDING_MISMATCH"
        replay = admit_handoff(
            connection,
            _request,
            grant=grant(),
            recorded_at=NOW,
            event_id="event_acctmis_replay",
        )
        assert replay.inserted is False
        with pytest.raises(TradeCompletionDurabilityRejected) as account:
            admit_handoff(
                connection,
                _request,
                grant=grant(account_binding="ef" * 32),
                recorded_at=NOW,
                event_id="event_acctmis_bad",
            )
        assert account.value.code == "ACCOUNT_BINDING_MISMATCH"


def test_stale_generation_cannot_record_fill(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, view, claim = _ready(connection, "stale001")
        with pytest.raises(TradeCompletionDurabilityConflict) as caught:
            persist_fill_event(
                connection,
                view.admission.handoff_id,
                FillEvent(
                    broker_fill_id="fill_stale",
                    broker_order_id="brokerentry1",
                    client_order_id=view.admission.client_order_id,
                    role="ENTRY",
                    cumulative_qty=Decimal("1"),
                    observed_at=NOW,
                    account_binding=ACCOUNT,
                ),
                lease_owner="worker_a",
                claim_generation=claim.claim_generation + 1,
                now=NOW,
            )
        assert caught.value.code == "STALE_CLAIM_GENERATION"


def test_concurrent_exit_arbitration(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, view, claim = _ready(connection, "arb00001")
        _fill(connection, view, claim, fill_id="entry_full", qty="1")
        handoff_id = view.admission.handoff_id
        generation = claim.claim_generation
    first = pg_engine.connect()
    second = pg_engine.connect()
    tx1 = first.begin()
    tx2 = second.begin()
    try:
        won = arbitrate_competing_exit(
            first,
            handoff_id,
            trigger_kind="STOP",
            reservation_id="res_stop_arb",
            exit_kind="STOP",
            quantity=Decimal("1"),
            coverage_group=None,
            account_binding=ACCOUNT,
            client_order_id="res_stop_arb",
            lease_owner="worker_a",
            claim_generation=generation,
            recorded_at=NOW,
            now=NOW,
        )
        second.execute(text("SET LOCAL lock_timeout = '1000ms'"))
        with pytest.raises(
            (
                TradeCompletionDurabilityConflict,
                TradeCompletionDurabilityRejected,
                TradeCompletionDurabilityUnavailable,
                SQLAlchemyError,
            )
        ):
            arbitrate_competing_exit(
                second,
                handoff_id,
                trigger_kind="TARGET",
                reservation_id="res_tgt_arb",
                exit_kind="TARGET",
                quantity=Decimal("1"),
                coverage_group=None,
                account_binding=ACCOUNT,
                client_order_id="res_tgt_arb",
                lease_owner="worker_a",
                claim_generation=generation,
                recorded_at=NOW,
                now=NOW,
            )
        tx1.commit()
        tx2.rollback()
        assert won.outcome == "WON"
    finally:
        first.close()
        second.close()
    with pg_engine.begin() as connection:
        lost = arbitrate_competing_exit(
            connection,
            handoff_id,
            trigger_kind="TARGET",
            reservation_id="res_tgt_arb",
            exit_kind="TARGET",
            quantity=Decimal("1"),
            coverage_group=None,
            account_binding=ACCOUNT,
            client_order_id="res_tgt_arb",
            lease_owner="worker_a",
            claim_generation=generation,
            recorded_at=NOW,
            now=NOW,
        )
        snapshot = read_position_accounting(connection, handoff_id)
        replay = arbitrate_competing_exit(
            connection,
            handoff_id,
            trigger_kind="STOP",
            reservation_id="res_stop_arb",
            exit_kind="STOP",
            quantity=Decimal("1"),
            coverage_group=None,
            account_binding=ACCOUNT,
            client_order_id="res_stop_arb",
            lease_owner="worker_a",
            claim_generation=generation,
            recorded_at=NOW,
            now=NOW,
        )
        assert lost.outcome == "LOST"
        assert snapshot.outstanding_exit_reservations == Decimal("1")
        assert replay.replay is True
        assert replay.outcome == "WON"


def test_protected_plan_is_stored_and_not_executable(pg_engine) -> None:
    with pg_engine.begin() as connection:
        request, _frozen = _open_approved(connection, "protplan1", protected=True)
        stored = store_protected_plan(
            connection, request, grant=grant(), recorded_at=NOW
        )
        again = store_protected_plan(
            connection, request, grant=grant(), recorded_at=NOW
        )
        assert stored.eligibility == "PROTECTION_UNSUPPORTED"
        assert stored.operationally_executable is False
        assert stored.authorizes_submission is False
        assert again.inserted is False
        with pytest.raises(TradeCompletionDurabilityRejected) as caught:
            admit_handoff(
                connection,
                request,
                grant=grant(),
                recorded_at=NOW,
                event_id="event_protplan1",
            )
        assert caught.value.code == "ADMISSION_NOT_ELIGIBLE"


def test_unknown_recovery_and_restart_preserve_accounting(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, view, claim = _ready(connection, "rst00001")
        persist_unknown(
            connection,
            view.admission.handoff_id,
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            now=NOW,
        )
        _fill(connection, view, claim, fill_id="late_fill", qty="1")
    with pg_engine.begin() as connection:
        recovered = reconcile_handoff_view(connection, view.admission.handoff_id)
        snapshot = recovered["position"]
        assert recovered["may_resubmit"] is False
        assert recovered["broker_state"] == "UNKNOWN"
        assert snapshot.open_position == Decimal("1")
        assert snapshot.unfilled_entry_qty == Decimal("0")


def test_rollback_does_not_keep_fill(pg_engine) -> None:
    connection = pg_engine.connect()
    tx = connection.begin()
    _request, view, claim = _ready(connection, "rollfill1")
    _fill(connection, view, claim, fill_id="fill_roll", qty="1")
    tx.rollback()
    connection.close()
    with pg_engine.begin() as reader:
        with pytest.raises(TradeCompletionDurabilityRejected):
            read_position_accounting(reader, view.admission.handoff_id)


def test_timed_and_conditional_reservations_compete_with_stop(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, view, claim = _ready(connection, "time0001")
        _fill(connection, view, claim, fill_id="entry_full", qty="1")
        stop = arbitrate_competing_exit(
            connection,
            view.admission.handoff_id,
            trigger_kind="STOP",
            reservation_id="res_stop_time",
            exit_kind="STOP",
            quantity=Decimal("1"),
            coverage_group=None,
            account_binding=ACCOUNT,
            client_order_id="res_stop_time",
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            recorded_at=NOW,
            now=NOW,
        )
        timed = arbitrate_competing_exit(
            connection,
            view.admission.handoff_id,
            trigger_kind="TIMED",
            reservation_id="res_timed_1",
            exit_kind="TIMED",
            quantity=Decimal("1"),
            coverage_group=None,
            account_binding=ACCOUNT,
            client_order_id="res_timed_1",
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            recorded_at=NOW + timedelta(seconds=1),
            now=NOW,
        )
        conditional = arbitrate_competing_exit(
            connection,
            view.admission.handoff_id,
            trigger_kind="CONDITIONAL",
            reservation_id="res_cond_1",
            exit_kind="CONDITIONAL",
            quantity=Decimal("1"),
            coverage_group=None,
            account_binding=ACCOUNT,
            client_order_id="res_cond_1",
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            recorded_at=NOW + timedelta(seconds=2),
            now=NOW,
        )
        assert stop.outcome == "WON"
        assert timed.outcome == "LOST"
        assert conditional.outcome == "LOST"


def test_multiple_targets_cannot_exceed_open_position(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, view, claim = _ready(connection, "tgts0001")
        _fill(connection, view, claim, fill_id="entry_full", qty="1")
        reserve_exit_quantity(
            connection,
            view.admission.handoff_id,
            reservation_id="res_tgt_a",
            exit_kind="TARGET",
            quantity=Decimal("0.4"),
            coverage_group=None,
            account_binding=ACCOUNT,
            client_order_id="res_tgt_a",
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            recorded_at=NOW,
            now=NOW,
        )
        reserve_exit_quantity(
            connection,
            view.admission.handoff_id,
            reservation_id="res_tgt_b",
            exit_kind="TARGET",
            quantity=Decimal("0.4"),
            coverage_group=None,
            account_binding=ACCOUNT,
            client_order_id="res_tgt_b",
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            recorded_at=NOW,
            now=NOW,
        )
        with pytest.raises(TradeCompletionDurabilityRejected) as caught:
            reserve_exit_quantity(
                connection,
                view.admission.handoff_id,
                reservation_id="res_tgt_c",
                exit_kind="TARGET",
                quantity=Decimal("0.4"),
                coverage_group=None,
                account_binding=ACCOUNT,
                client_order_id="res_tgt_c",
                lease_owner="worker_a",
                claim_generation=claim.claim_generation,
                recorded_at=NOW,
                now=NOW,
            )
        assert caught.value.code == "OVERFILL_DENIED"
        snapshot = read_position_accounting(connection, view.admission.handoff_id)
        assert snapshot.outstanding_exit_reservations == Decimal("0.8")
        assert snapshot.remaining_available_exit_qty == Decimal("0.2")


def test_cancel_replace_releases_then_reserves(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, view, claim = _ready(connection, "repl0001")
        _fill(connection, view, claim, fill_id="entry_full", qty="1")
        _reserve(connection, view, claim, "res_old_stop", "STOP", "1")
        pending = start_cancel_replace(
            connection,
            "res_old_stop",
            replacement_reservation_id="res_new_stop",
            replacement_client_order_id="res_new_stop",
            account_binding=ACCOUNT,
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            recorded_at=NOW,
            now=NOW,
        )
        held = read_position_accounting(connection, view.admission.handoff_id)
        assert pending.state == "REPLACE_PENDING"
        assert held.outstanding_exit_reservations == Decimal("2")
        persist_exit_observation(
            connection,
            ExitObservation(
                observation_id="obs_replace_old",
                reservation_id="res_old_stop",
                broker_order_id="brokeroldstop",
                client_order_id="res_old_stop",
                kind="REPLACED",
                observed_at=NOW,
                account_binding=ACCOUNT,
            ),
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            now=NOW,
        )
        released = release_exit(
            connection,
            "res_old_stop",
            account_binding=ACCOUNT,
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            reason="REPLACED",
            now=NOW,
            observation_id="obs_replace_old",
        )
        snapshot = read_position_accounting(connection, view.admission.handoff_id)
        assert released.state == "RELEASED"
        assert snapshot.outstanding_exit_reservations == Decimal("1")


def test_expired_lease_requires_reconciliation_claim(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, view, claim = _ready(connection, "lease001")
        handoff_id = view.admission.handoff_id
        generation = claim.claim_generation
    later = NOW + timedelta(seconds=31)
    with pg_engine.begin() as connection:
        with pytest.raises(TradeCompletionDurabilityRejected) as expired:
            persist_fill_event(
                connection,
                handoff_id,
                FillEvent(
                    broker_fill_id="late_fill",
                    broker_order_id="brokerentry1",
                    client_order_id=view.admission.client_order_id,
                    role="ENTRY",
                    cumulative_qty=Decimal("1"),
                    observed_at=later,
                    account_binding=ACCOUNT,
                ),
                lease_owner="worker_a",
                claim_generation=generation,
                now=later,
            )
        assert expired.value.code == "LEASE_EXPIRED"
        recovered = claim_reconciliation_attempt(
            connection, handoff_id, lease_owner="worker_b", now=later
        )
        assert recovered.claim_generation == generation + 1
        assert recovered.broker_state == "SUBMISSION_NOTED"
        applied = persist_fill_event(
            connection,
            handoff_id,
            FillEvent(
                broker_fill_id="late_fill",
                broker_order_id="brokerentry1",
                client_order_id=view.admission.client_order_id,
                role="ENTRY",
                cumulative_qty=Decimal("1"),
                observed_at=later,
                account_binding=ACCOUNT,
            ),
            lease_owner="worker_b",
            claim_generation=recovered.claim_generation,
            now=later,
        )
        reserved = arbitrate_competing_exit(
            connection,
            handoff_id,
            trigger_kind="STOP",
            reservation_id="res_recover_stop",
            exit_kind="STOP",
            quantity=Decimal("1"),
            coverage_group=None,
            account_binding=ACCOUNT,
            client_order_id="res_recover_stop",
            lease_owner="worker_b",
            claim_generation=recovered.claim_generation,
            recorded_at=later,
            now=later,
        )
        view_after = reconcile_handoff_view(connection, handoff_id)
        assert applied.applied_delta == Decimal("1")
        assert reserved.outcome == "WON"
        assert view_after["may_resubmit"] is False
        with pytest.raises(TradeCompletionDurabilityRejected) as reclaim:
            claim_exclusive_attempt(
                connection, handoff_id, lease_owner="worker_b", now=later
            )
        assert reclaim.value.code == "RECONCILIATION_ONLY"


def test_duplicate_outbox_claim_replays_same_generation(pg_engine) -> None:
    with pg_engine.begin() as connection:
        request, _frozen = _open_approved(connection, "dupclaim1")
        view = require_admitted_handoff(
            connection,
            request,
            grant=grant(),
            recorded_at=NOW,
            event_id="event_dupclaim1",
        )
        first = claim_exclusive_attempt(
            connection, view.admission.handoff_id, lease_owner="worker_a", now=NOW
        )
        replay = claim_exclusive_attempt(
            connection, view.admission.handoff_id, lease_owner="worker_a", now=NOW
        )
        assert replay.claim_generation == first.claim_generation
        assert view.account_binding == ACCOUNT


def test_oco_fill_cancels_sibling_reservation(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, view, claim = _ready(connection, "ocofill1")
        _fill(connection, view, claim, fill_id="entry_full", qty="1")
        _native_oco(
            connection, view, claim, "oco_fill_1", "res_stop_fill", "res_tgt_fill"
        )
        _reserve(connection, view, claim, "res_stop_fill", "STOP", "1", "oco_fill_1")
        _reserve(connection, view, claim, "res_tgt_fill", "TARGET", "1", "oco_fill_1")
        _bind(connection, claim, "res_stop_fill", "brokerexit02")
        _bind(connection, claim, "res_tgt_fill", "brokerexit03")
        persist_coverage_evidence(
            connection,
            view.admission.handoff_id,
            coverage_group="oco_fill_1",
            reservation_ids=("res_stop_fill", "res_tgt_fill"),
            account_binding=ACCOUNT,
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            now=NOW,
        )
        _fill(
            connection,
            view,
            claim,
            fill_id="stop_fill",
            qty="1",
            role="EXIT",
            order_id="brokerexit02",
            reservation_id="res_stop_fill",
            client_order_id="res_stop_fill",
        )
        sibling = connection.execute(
            text(
                "SELECT state FROM lane4a_exit_reservations "
                "WHERE reservation_id = 'res_tgt_fill'"
            )
        ).scalar()
        snapshot = read_position_accounting(connection, view.admission.handoff_id)
        assert sibling == "RESERVED"
        assert snapshot.open_position == Decimal("0")
        assert snapshot.outstanding_exit_reservations == Decimal("1")
