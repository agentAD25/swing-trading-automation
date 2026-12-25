"""Disposable PostgreSQL Lane 4A execution-accounting tests."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from swingtrade.lane4a.accounting import FillEvent
from swingtrade.lane4a.admission import admit_handoff
from swingtrade.lane4a.consumer import (
    arbitrate_competing_exit,
    claim_exclusive_attempt,
    consumer_contract,
    hold_unknown_exit,
    persist_fill_event,
    persist_pre_dispatch,
    persist_unknown,
    read_position_accounting,
    reconcile_handoff_view,
    release_exit,
    require_admitted_handoff,
    reserve_exit_quantity,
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
):
    return persist_fill_event(
        connection,
        view.admission.handoff_id,
        FillEvent(
            broker_fill_id=fill_id,
            broker_order_id=order_id,
            client_order_id=view.admission.client_order_id,
            role=role,
            cumulative_qty=Decimal(qty),
            observed_at=NOW,
            account_binding=account,
        ),
        lease_owner=owner,
        claim_generation=claim.claim_generation,
    )


def test_consumer_contract_is_v3_and_denies_submission() -> None:
    contract = consumer_contract()
    assert contract.contract_version == CONTRACT_VERSION == "lane4a.trade_completion.3"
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
        with pytest.raises(TradeCompletionDurabilityRejected) as overfill:
            _fill(connection, view, claim, fill_id="fill_d", qty="1.1")
        assert overfill.value.code == "OVERFILL_DENIED"


def test_partial_exit_and_quantity_conservation(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, view, claim = _ready(connection, "exit0001")
        _fill(connection, view, claim, fill_id="entry_full", qty="1")
        reserved = reserve_exit_quantity(
            connection,
            view.admission.handoff_id,
            reservation_id="res_target_1",
            exit_kind="TARGET",
            quantity=Decimal("0.4"),
            coverage_group=None,
            account_binding=ACCOUNT,
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            recorded_at=NOW,
        )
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
        )
        after = read_position_accounting(connection, view.admission.handoff_id)
        assert after.cumulative_exit_fills == Decimal("0.4")
        assert after.open_position == Decimal("0.6")
        assert after.unfilled_entry_qty == Decimal("0")


def test_oco_coverage_is_not_double_counted(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, view, claim = _ready(connection, "oco00001")
        _fill(connection, view, claim, fill_id="entry_full", qty="1")
        reserve_exit_quantity(
            connection,
            view.admission.handoff_id,
            reservation_id="res_stop_oco",
            exit_kind="STOP",
            quantity=Decimal("1"),
            coverage_group="oco_group_1",
            account_binding=ACCOUNT,
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            recorded_at=NOW,
        )
        reserve_exit_quantity(
            connection,
            view.admission.handoff_id,
            reservation_id="res_tgt_oco",
            exit_kind="TARGET",
            quantity=Decimal("1"),
            coverage_group="oco_group_1",
            account_binding=ACCOUNT,
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            recorded_at=NOW,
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
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            recorded_at=NOW,
        )
        held = hold_unknown_exit(
            connection,
            "res_unknown_1",
            account_binding=ACCOUNT,
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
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
            )
        assert caught.value.code == "UNKNOWN_RESERVATION_HELD"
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
            lease_owner="worker_a",
            claim_generation=generation,
            recorded_at=NOW,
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
                lease_owner="worker_a",
                claim_generation=generation,
                recorded_at=NOW,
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
            lease_owner="worker_a",
            claim_generation=generation,
            recorded_at=NOW,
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
            lease_owner="worker_a",
            claim_generation=generation,
            recorded_at=NOW,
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
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            recorded_at=NOW,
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
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            recorded_at=NOW + timedelta(seconds=1),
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
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            recorded_at=NOW + timedelta(seconds=2),
        )
        assert stop.outcome == "WON"
        assert timed.outcome == "LOST"
        assert conditional.outcome == "LOST"
