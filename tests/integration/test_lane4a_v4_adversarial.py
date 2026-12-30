"""Adversarial Lane 4A v4 accounting checks.

Synthetic quantities are accounting fixtures only and do not expand
campaign authorization.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from swingtrade.lane4a.accounting import ExitObservation, FillEvent, NativeOcoEvidence
from swingtrade.lane4a.consumer import (
    bind_exit_order,
    persist_coverage_evidence,
    persist_exit_observation,
    persist_fill_event,
    persist_native_oco_evidence,
    read_position_accounting,
    reconcile_handoff_view,
    release_exit,
    reserve_exit_quantity,
    start_cancel_replace,
)
from swingtrade.lane4a.errors import (
    TradeCompletionDurabilityConflict,
    TradeCompletionDurabilityRejected,
    TradeCompletionDurabilityUnavailable,
)
from tests.integration.lane4a_postgres_support import engine, prepare, truncate_lane4a
from tests.integration.test_lane4a_accounting_postgres import _ready
from tests.unit.lane4a_support import ACCOUNT, NOW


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


def _fill(
    connection,
    view,
    claim,
    *,
    fill_id,
    qty,
    role="ENTRY",
    order_id="brokerentry1",
    client_id=None,
    reservation_id=None,
):
    return persist_fill_event(
        connection,
        view.admission.handoff_id,
        FillEvent(
            broker_fill_id=fill_id,
            broker_order_id=order_id,
            client_order_id=client_id or view.admission.client_order_id,
            role=role,
            cumulative_qty=Decimal(qty),
            observed_at=NOW,
            account_binding=ACCOUNT,
            reservation_id=reservation_id,
        ),
        lease_owner="worker_a",
        claim_generation=claim.claim_generation,
        now=NOW,
    )


def _reserve(connection, view, claim, reservation_id, kind, qty, coverage=None):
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


def _bind(connection, claim, reservation_id, broker_order_id):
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


def _seed_qty(connection, handoff_id: str, qty: str) -> None:
    connection.execute(
        text(
            "UPDATE lane4a_position_accounting SET requested_entry_qty = :qty "
            "WHERE handoff_id = :id"
        ),
        {"qty": qty, "id": handoff_id},
    )
    connection.execute(
        text(
            "UPDATE lane4a_execution_handoffs SET requested_entry_qty = :qty "
            "WHERE handoff_id = :id"
        ),
        {"qty": qty, "id": handoff_id},
    )


def test_same_arbitrary_coverage_group_cannot_overreserve(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, view, claim = _ready(connection, "adva0001")
        _fill(connection, view, claim, fill_id="entry1", qty="1")
        _reserve(connection, view, claim, "res_adv_a1", "STOP", "1", "arb_group_a")
        with pytest.raises(TradeCompletionDurabilityRejected) as caught:
            _reserve(connection, view, claim, "res_adv_a2", "TARGET", "1", "arb_group_a")
        snapshot = read_position_accounting(connection, view.admission.handoff_id)
        assert caught.value.code == "OVERFILL_DENIED"
        assert snapshot.outstanding_exit_reservations == Decimal("1")
        assert snapshot.remaining_available_exit_qty == Decimal("0")


def test_different_arbitrary_coverage_groups_cannot_overreserve(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, view, claim = _ready(connection, "advb0001")
        _fill(connection, view, claim, fill_id="entry1", qty="1")
        _reserve(connection, view, claim, "res_adv_b1", "STOP", "1", "arb_group_b1")
        with pytest.raises(TradeCompletionDurabilityRejected) as caught:
            _reserve(connection, view, claim, "res_adv_b2", "TARGET", "1", "arb_group_b2")
        snapshot = read_position_accounting(connection, view.admission.handoff_id)
        assert caught.value.code == "OVERFILL_DENIED"
        assert snapshot.outstanding_exit_reservations == Decimal("1")


def test_duplicate_reservation_id_in_group_replays_or_conflicts(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, view, claim = _ready(connection, "advc0001")
        _fill(connection, view, claim, fill_id="entry1", qty="1")
        first = _reserve(connection, view, claim, "res_adv_c1", "STOP", "1", "arb_group_c")
        replay = _reserve(connection, view, claim, "res_adv_c1", "STOP", "1", "arb_group_c")
        assert first.reservation_id == replay.reservation_id
        with pytest.raises(TradeCompletionDurabilityConflict) as caught:
            reserve_exit_quantity(
                connection,
                view.admission.handoff_id,
                reservation_id="res_adv_c1",
                exit_kind="TARGET",
                quantity=Decimal("1"),
                coverage_group="arb_group_c",
                account_binding=ACCOUNT,
                client_order_id="res_adv_c1",
                lease_owner="worker_a",
                claim_generation=claim.claim_generation,
                recorded_at=NOW,
                now=NOW,
            )
        assert caught.value.code == "EXIT_RESERVATION_CONFLICT"


def test_bound_orders_alone_do_not_verify_native_oco(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, view, claim = _ready(connection, "advd0001")
        _fill(connection, view, claim, fill_id="entry1", qty="1")
        persist_native_oco_evidence(
            connection,
            NativeOcoEvidence(
                evidence_id="oco_adv_d",
                handoff_id=view.admission.handoff_id,
                coverage_group="caller_oco",
                account_binding=ACCOUNT,
                reservation_id_a="res_adv_d1",
                reservation_id_b="res_adv_d2",
                client_order_id_a="res_adv_d1",
                client_order_id_b="res_adv_d2",
                broker_order_id_a="brokeradvd01",
                broker_order_id_b="brokeradvd02",
                observed_at=NOW,
            ),
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            now=NOW,
        )
        _reserve(connection, view, claim, "res_adv_d1", "STOP", "1", "caller_oco")
        _reserve(connection, view, claim, "res_adv_d2", "TARGET", "1", "caller_oco")
        _bind(connection, claim, "res_adv_d1", "brokeradvd01")
        _bind(connection, claim, "res_adv_d2", "brokeradvd02")
        with pytest.raises(TradeCompletionDurabilityRejected) as missing:
            persist_coverage_evidence(
                connection,
                view.admission.handoff_id,
                coverage_group="other_group",
                reservation_ids=("res_adv_d1", "res_adv_d2"),
                account_binding=ACCOUNT,
                lease_owner="worker_a",
                claim_generation=claim.claim_generation,
                now=NOW,
            )
        unbound = read_position_accounting(connection, view.admission.handoff_id)
        persist_coverage_evidence(
            connection,
            view.admission.handoff_id,
            coverage_group="caller_oco",
            reservation_ids=("res_adv_d1", "res_adv_d2"),
            account_binding=ACCOUNT,
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            now=NOW,
        )
        after = read_position_accounting(connection, view.admission.handoff_id)
        verified = connection.execute(
            text(
                "SELECT COUNT(*) FROM lane4a_exit_reservations "
                "WHERE coverage_verified IS TRUE"
            )
        ).scalar()
        assert missing.value.code in {
            "NATIVE_OCO_EVIDENCE_REQUIRED",
            "COVERAGE_EVIDENCE_REQUIRED",
        }
        assert unbound.outstanding_exit_reservations == Decimal("2")
        assert verified == 2
        assert after.outstanding_exit_reservations == Decimal("1")


def test_caller_group_without_native_evidence_cannot_dedupe(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, view, claim = _ready(connection, "advd0002")
        _fill(connection, view, claim, fill_id="entry1", qty="1")
        _reserve(connection, view, claim, "res_adv_d3", "STOP", "0.5", "caller_half")
        _reserve(connection, view, claim, "res_adv_d4", "TARGET", "0.5", "caller_half")
        _bind(connection, claim, "res_adv_d3", "brokeradvd03")
        _bind(connection, claim, "res_adv_d4", "brokeradvd04")
        with pytest.raises(TradeCompletionDurabilityRejected) as caught:
            persist_coverage_evidence(
                connection,
                view.admission.handoff_id,
                coverage_group="caller_half",
                reservation_ids=("res_adv_d3", "res_adv_d4"),
                account_binding=ACCOUNT,
                lease_owner="worker_a",
                claim_generation=claim.claim_generation,
                now=NOW,
            )
        snapshot = read_position_accounting(connection, view.admission.handoff_id)
        verified = connection.execute(
            text(
                "SELECT COUNT(*) FROM lane4a_exit_reservations "
                "WHERE coverage_verified IS TRUE"
            )
        ).scalar()
        assert caught.value.code == "NATIVE_OCO_EVIDENCE_REQUIRED"
        assert verified == 0
        assert snapshot.outstanding_exit_reservations == Decimal("1.0")


def test_concurrent_grouped_reservations_cannot_overreserve(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, view, claim = _ready(connection, "adve0001")
        _fill(connection, view, claim, fill_id="entry1", qty="1")
        handoff_id = view.admission.handoff_id
        generation = claim.claim_generation
    first = pg_engine.connect()
    second = pg_engine.connect()
    tx1 = first.begin()
    tx2 = second.begin()
    try:
        reserve_exit_quantity(
            first,
            handoff_id,
            reservation_id="res_adv_e1",
            exit_kind="STOP",
            quantity=Decimal("1"),
            coverage_group="arb_group_e",
            account_binding=ACCOUNT,
            client_order_id="res_adv_e1",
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
            reserve_exit_quantity(
                second,
                handoff_id,
                reservation_id="res_adv_e2",
                exit_kind="TARGET",
                quantity=Decimal("1"),
                coverage_group="arb_group_e",
                account_binding=ACCOUNT,
                client_order_id="res_adv_e2",
                lease_owner="worker_a",
                claim_generation=generation,
                recorded_at=NOW,
                now=NOW,
            )
        tx1.commit()
        tx2.rollback()
    finally:
        first.close()
        second.close()
    with pg_engine.begin() as connection:
        with pytest.raises(TradeCompletionDurabilityRejected) as caught:
            reserve_exit_quantity(
                connection,
                handoff_id,
                reservation_id="res_adv_e2",
                exit_kind="TARGET",
                quantity=Decimal("1"),
                coverage_group="arb_group_e",
                account_binding=ACCOUNT,
                client_order_id="res_adv_e2",
                lease_owner="worker_a",
                claim_generation=generation,
                recorded_at=NOW,
                now=NOW,
            )
        snapshot = read_position_accounting(connection, handoff_id)
        assert caught.value.code == "OVERFILL_DENIED"
        assert snapshot.outstanding_exit_reservations == Decimal("1")


def test_individual_reservation_overfill_freezes_and_preserves_observation(
    pg_engine,
) -> None:
    with pg_engine.begin() as connection:
        _request, view, claim = _ready(connection, "advf0001")
        _seed_qty(connection, view.admission.handoff_id, "10")
        _fill(
            connection,
            view,
            claim,
            fill_id="entry10",
            qty="10",
            order_id="brokerentry10",
        )
        _reserve(connection, view, claim, "res_adv_ta", "TARGET", "2")
        _reserve(connection, view, claim, "res_adv_tb", "TARGET", "4")
        _bind(connection, claim, "res_adv_ta", "brokeradvta1")
        _bind(connection, claim, "res_adv_tb", "brokeradvtb1")
        over = _fill(
            connection,
            view,
            claim,
            fill_id="tgta3",
            qty="3",
            role="EXIT",
            order_id="brokeradvta1",
            client_id="res_adv_ta",
            reservation_id="res_adv_ta",
        )
        snapshot = read_position_accounting(connection, view.admission.handoff_id)
        observed = connection.execute(
            text(
                "SELECT cumulative_qty, incremental_qty, applied FROM lane4a_fill_events "
                "WHERE broker_order_id = 'brokeradvta1'"
            )
        ).mappings().one()
        accepted = connection.execute(
            text(
                "SELECT accepted_cumulative_qty FROM lane4a_broker_order_accounting "
                "WHERE broker_order_id = 'brokeradvta1' AND role = 'EXIT'"
            )
        ).scalar()
        discrepancy = connection.execute(
            text("SELECT kind FROM lane4a_accounting_discrepancies")
        ).scalar()
        target_a = connection.execute(
            text(
                "SELECT quantity, filled_quantity, state FROM lane4a_exit_reservations "
                "WHERE reservation_id = 'res_adv_ta'"
            )
        ).mappings().one()
        target_b = connection.execute(
            text(
                "SELECT quantity, state FROM lane4a_exit_reservations "
                "WHERE reservation_id = 'res_adv_tb'"
            )
        ).mappings().one()
        assert over.frozen is True
        assert over.applied_delta == Decimal("0")
        assert snapshot.execution_frozen is True
        assert snapshot.open_position == Decimal("10")
        assert snapshot.cumulative_exit_fills == Decimal("0")
        assert Decimal(str(observed["cumulative_qty"])) == Decimal("3")
        assert observed["applied"] is False
        assert Decimal(str(accepted or "0")) == Decimal("0")
        assert discrepancy == "RESERVATION_OVERFILL"
        assert Decimal(str(target_a["quantity"])) == Decimal("2")
        assert Decimal(str(target_a["filled_quantity"])) == Decimal("0")
        assert target_a["state"] == "RESERVED"
        assert Decimal(str(target_b["quantity"])) == Decimal("4")
        assert target_b["state"] == "RESERVED"


def test_delayed_fill_after_confirmed_cancellation_is_preserved(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, view, claim = _ready(connection, "advg0001")
        _fill(connection, view, claim, fill_id="entry1", qty="1")
        _reserve(connection, view, claim, "res_adv_g1", "STOP", "1")
        _bind(connection, claim, "res_adv_g1", "brokeradvg01")
        persist_exit_observation(
            connection,
            ExitObservation(
                observation_id="obs_adv_g_cancel",
                reservation_id="res_adv_g1",
                broker_order_id="brokeradvg01",
                client_order_id="res_adv_g1",
                kind="CANCELLED",
                observed_at=NOW,
                account_binding=ACCOUNT,
            ),
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            now=NOW,
        )
        release_exit(
            connection,
            "res_adv_g1",
            account_binding=ACCOUNT,
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            reason="CANCELLED",
            now=NOW,
            observation_id="obs_adv_g_cancel",
        )
        late = _fill(
            connection,
            view,
            claim,
            fill_id="latefillg",
            qty="1",
            role="EXIT",
            order_id="brokeradvg01",
            client_id="res_adv_g1",
            reservation_id="res_adv_g1",
        )
        stored = connection.execute(
            text(
                "SELECT cumulative_qty FROM lane4a_fill_events "
                "WHERE broker_order_id = 'brokeradvg01'"
            )
        ).scalar()
        recovered = reconcile_handoff_view(connection, view.admission.handoff_id)
        snapshot = recovered["position"]
        assert stored == "1" or Decimal(str(stored)) == Decimal("1")
        assert late.inserted is True
        assert snapshot.execution_frozen is True
        assert recovered["may_resubmit"] is False


def test_fill_during_cancel_replace_is_preserved(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, view, claim = _ready(connection, "advh0001")
        _fill(connection, view, claim, fill_id="entry1", qty="1")
        _reserve(connection, view, claim, "res_adv_h1", "STOP", "1")
        _bind(connection, claim, "res_adv_h1", "brokeradvh01")
        start_cancel_replace(
            connection,
            "res_adv_h1",
            replacement_reservation_id="res_adv_h2",
            replacement_client_order_id="res_adv_h2",
            account_binding=ACCOUNT,
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            recorded_at=NOW,
            now=NOW,
        )
        filled = _fill(
            connection,
            view,
            claim,
            fill_id="fillh1",
            qty="1",
            role="EXIT",
            order_id="brokeradvh01",
            client_id="res_adv_h1",
            reservation_id="res_adv_h1",
        )
        snapshot = read_position_accounting(connection, view.admission.handoff_id)
        assert filled.applied_delta == Decimal("1")
        assert snapshot.open_position == Decimal("0")
        assert snapshot.cumulative_exit_fills == Decimal("1")


def test_filled_observation_before_fill_does_not_erase_later_fill(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, view, claim = _ready(connection, "advi0001")
        _fill(connection, view, claim, fill_id="entry1", qty="1")
        _reserve(connection, view, claim, "res_adv_i1", "STOP", "1")
        _bind(connection, claim, "res_adv_i1", "brokeradvi01")
        persist_exit_observation(
            connection,
            ExitObservation(
                observation_id="obs_adv_i_filled",
                reservation_id="res_adv_i1",
                broker_order_id="brokeradvi01",
                client_order_id="res_adv_i1",
                kind="FILLED",
                observed_at=NOW,
                account_binding=ACCOUNT,
            ),
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            now=NOW,
        )
        released = release_exit(
            connection,
            "res_adv_i1",
            account_binding=ACCOUNT,
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            reason="FILLED",
            now=NOW,
            observation_id="obs_adv_i_filled",
        )
        later = _fill(
            connection,
            view,
            claim,
            fill_id="filli1",
            qty="1",
            role="EXIT",
            order_id="brokeradvi01",
            client_id="res_adv_i1",
            reservation_id="res_adv_i1",
        )
        snapshot = read_position_accounting(connection, view.admission.handoff_id)
        stored = connection.execute(
            text(
                "SELECT cumulative_qty FROM lane4a_fill_events "
                "WHERE broker_order_id = 'brokeradvi01'"
            )
        ).scalar()
        assert released.state == "FILLED"
        assert later.inserted is True
        assert Decimal(str(stored)) == Decimal("1")
        assert snapshot.cumulative_exit_fills == Decimal("1")
        assert snapshot.open_position == Decimal("0")


def test_conflicting_terminal_observation_payload_is_rejected(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, view, claim = _ready(connection, "advj0001")
        _fill(connection, view, claim, fill_id="entry1", qty="1")
        _reserve(connection, view, claim, "res_adv_j1", "STOP", "1")
        _bind(connection, claim, "res_adv_j1", "brokeradvj01")
        persist_exit_observation(
            connection,
            ExitObservation(
                observation_id="obs_adv_j_term",
                reservation_id="res_adv_j1",
                broker_order_id="brokeradvj01",
                client_order_id="res_adv_j1",
                kind="CANCELLED",
                observed_at=NOW,
                account_binding=ACCOUNT,
            ),
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            now=NOW,
        )
        with pytest.raises(TradeCompletionDurabilityConflict) as caught:
            persist_exit_observation(
                connection,
                ExitObservation(
                    observation_id="obs_adv_j_term",
                    reservation_id="res_adv_j1",
                    broker_order_id="brokeradvj01",
                    client_order_id="res_adv_j1",
                    kind="FILLED",
                    observed_at=NOW,
                    account_binding=ACCOUNT,
                ),
                lease_owner="worker_a",
                claim_generation=claim.claim_generation,
                now=NOW,
            )
        persist_exit_observation(
            connection,
            ExitObservation(
                observation_id="obs_adv_j_fill",
                reservation_id="res_adv_j1",
                broker_order_id="brokeradvj01",
                client_order_id="res_adv_j1",
                kind="FILLED",
                observed_at=NOW,
                account_binding=ACCOUNT,
            ),
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            now=NOW,
        )
        snapshot = read_position_accounting(connection, view.admission.handoff_id)
        kinds = {
            row[0]
            for row in connection.execute(
                text("SELECT kind FROM lane4a_exit_observations")
            )
        }
        assert caught.value.code == "EXIT_OBSERVATION_CONFLICT"
        assert kinds == {"CANCELLED", "FILLED"}
        assert snapshot.execution_frozen is True
        assert snapshot.outstanding_exit_reservations == Decimal("1")


def test_restart_after_unknown_commit_preserves_fill_evidence(pg_engine) -> None:
    connection = pg_engine.connect()
    tx = connection.begin()
    _request, view, claim = _ready(connection, "advk0001")
    _fill(connection, view, claim, fill_id="entry1", qty="1")
    _reserve(connection, view, claim, "res_adv_k1", "STOP", "1")
    _bind(connection, claim, "res_adv_k1", "brokeradvk01")
    _fill(
        connection,
        view,
        claim,
        fill_id="fillk1",
        qty="1",
        role="EXIT",
        order_id="brokeradvk01",
        client_id="res_adv_k1",
        reservation_id="res_adv_k1",
    )
    handoff_id = view.admission.handoff_id
    tx.commit()
    connection.close()
    with pg_engine.begin() as reader:
        recovered = reconcile_handoff_view(reader, handoff_id)
        snapshot = recovered["position"]
        stored = reader.execute(
            text(
                "SELECT cumulative_qty FROM lane4a_fill_events "
                "WHERE broker_order_id = 'brokeradvk01'"
            )
        ).scalar()
        assert Decimal(str(stored)) == Decimal("1")
        assert snapshot.cumulative_exit_fills == Decimal("1")
        assert snapshot.open_position == Decimal("0")
        assert recovered["may_resubmit"] is False
