"""Multi-order fill, reservation binding, OCO, and release-evidence tests.

Synthetic quantity 10 is an accounting fixture only and does not expand
campaign authorization.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from swingtrade.lane4a.accounting import ExitObservation, FillEvent, NativeOcoEvidence
from swingtrade.lane4a.consumer import (
    arbitrate_competing_exit,
    bind_exit_order,
    hold_unknown_exit,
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


def _seed_qty(connection, handoff_id: str, qty: str = "10") -> None:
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


def _fill(
    connection,
    view,
    claim,
    *,
    fill_id,
    qty,
    role,
    order_id,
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


def _native_oco(connection, view, claim, coverage, reservation_a, reservation_b):
    return persist_native_oco_evidence(
        connection,
        NativeOcoEvidence(
            evidence_id=f"oco_{reservation_a}",
            handoff_id=view.admission.handoff_id,
            coverage_group=coverage,
            account_binding=ACCOUNT,
            reservation_id_a=reservation_a,
            reservation_id_b=reservation_b,
            client_order_id_a=reservation_a,
            client_order_id_b=reservation_b,
            broker_order_id_a="",
            broker_order_id_b="",
            observed_at=NOW,
        ),
        lease_owner="worker_a",
        claim_generation=claim.claim_generation,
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


def test_independent_exit_orders_use_per_order_cumulative_qty(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, view, claim = _ready(connection, "finda0001")
        _seed_qty(connection, view.admission.handoff_id)
        _fill(
            connection,
            view,
            claim,
            fill_id="entry10",
            qty="10",
            role="ENTRY",
            order_id="brokerentry10",
        )
        _reserve(connection, view, claim, "res_tgt_a", "TARGET", "5")
        _reserve(connection, view, claim, "res_tgt_b", "TARGET", "3")
        _bind(connection, claim, "res_tgt_a", "brokertgta01")
        _bind(connection, claim, "res_tgt_b", "brokertgtb01")
        first = _fill(
            connection,
            view,
            claim,
            fill_id="tgta4",
            qty="4",
            role="EXIT",
            order_id="brokertgta01",
            client_id="res_tgt_a",
            reservation_id="res_tgt_a",
        )
        second = _fill(
            connection,
            view,
            claim,
            fill_id="tgtb3",
            qty="3",
            role="EXIT",
            order_id="brokertgtb01",
            client_id="res_tgt_b",
            reservation_id="res_tgt_b",
        )
        snapshot = read_position_accounting(connection, view.admission.handoff_id)
        later = _fill(
            connection,
            view,
            claim,
            fill_id="tgta5",
            qty="5",
            role="EXIT",
            order_id="brokertgta01",
            client_id="res_tgt_a",
            reservation_id="res_tgt_a",
        )
        after = read_position_accounting(connection, view.admission.handoff_id)
        delayed = _fill(
            connection,
            view,
            claim,
            fill_id="tgta4b",
            qty="4",
            role="EXIT",
            order_id="brokertgta01",
            client_id="res_tgt_a",
            reservation_id="res_tgt_a",
        )
        replay = _fill(
            connection,
            view,
            claim,
            fill_id="tgtb3",
            qty="3",
            role="EXIT",
            order_id="brokertgtb01",
            client_id="res_tgt_b",
            reservation_id="res_tgt_b",
        )
        assert first.applied_delta == Decimal("4")
        assert second.applied_delta == Decimal("3")
        assert snapshot.open_position == Decimal("3")
        assert later.applied_delta == Decimal("1")
        assert after.open_position == Decimal("2")
        assert delayed.applied_delta == Decimal("0")
        assert replay.replay is True


def test_exit_fill_consumes_bound_reservation_not_creation_order(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, view, claim = _ready(connection, "findb0001")
        _seed_qty(connection, view.admission.handoff_id)
        _fill(
            connection,
            view,
            claim,
            fill_id="entry10",
            qty="10",
            role="ENTRY",
            order_id="brokerentry10",
        )
        _reserve(connection, view, claim, "res_stop_first", "STOP", "4")
        _reserve(connection, view, claim, "res_tgt_second", "TARGET", "3")
        _bind(connection, claim, "res_stop_first", "brokerstop001")
        _bind(connection, claim, "res_tgt_second", "brokertarget1")
        _fill(
            connection,
            view,
            claim,
            fill_id="tgtfill",
            qty="3",
            role="EXIT",
            order_id="brokertarget1",
            client_id="res_tgt_second",
            reservation_id="res_tgt_second",
        )
        stop = connection.execute(
            text(
                "SELECT state, quantity FROM lane4a_exit_reservations "
                "WHERE reservation_id = 'res_stop_first'"
            )
        ).mappings().one()
        target = connection.execute(
            text(
                "SELECT state FROM lane4a_exit_reservations "
                "WHERE reservation_id = 'res_tgt_second'"
            )
        ).scalar()
        assert stop["state"] == "RESERVED"
        assert Decimal(str(stop["quantity"])) == Decimal("4")
        assert target == "FILLED"


def test_oco_fill_does_not_infer_sibling_cancellation(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, view, claim = _ready(connection, "findc0001")
        _fill(
            connection,
            view,
            claim,
            fill_id="entry1",
            qty="1",
            role="ENTRY",
            order_id="brokerentry1",
        )
        _native_oco(connection, view, claim, "oco_find_1", "res_stop_oco", "res_tgt_oco")
        _reserve(connection, view, claim, "res_stop_oco", "STOP", "1", "oco_find_1")
        _reserve(connection, view, claim, "res_tgt_oco", "TARGET", "1", "oco_find_1")
        _bind(connection, claim, "res_stop_oco", "brokerstop001")
        _bind(connection, claim, "res_tgt_oco", "brokertgt0001")
        persist_coverage_evidence(
            connection,
            view.admission.handoff_id,
            coverage_group="oco_find_1",
            reservation_ids=("res_stop_oco", "res_tgt_oco"),
            account_binding=ACCOUNT,
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            now=NOW,
        )
        _fill(
            connection,
            view,
            claim,
            fill_id="stopfill",
            qty="1",
            role="EXIT",
            order_id="brokerstop001",
            client_id="res_stop_oco",
            reservation_id="res_stop_oco",
        )
        sibling = connection.execute(
            text(
                "SELECT state FROM lane4a_exit_reservations "
                "WHERE reservation_id = 'res_tgt_oco'"
            )
        ).scalar()
        snapshot = read_position_accounting(connection, view.admission.handoff_id)
        assert sibling in {"RESERVED", "UNKNOWN"}
        assert snapshot.outstanding_exit_reservations == Decimal("1")


def test_caller_reason_alone_cannot_release_reservation(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, view, claim = _ready(connection, "findd0001")
        _fill(
            connection,
            view,
            claim,
            fill_id="entry1",
            qty="1",
            role="ENTRY",
            order_id="brokerentry1",
        )
        _reserve(connection, view, claim, "res_rel_1", "STOP", "1")
        with pytest.raises(TradeCompletionDurabilityRejected) as caught:
            release_exit(
                connection,
                "res_rel_1",
                account_binding=ACCOUNT,
                lease_owner="worker_a",
                claim_generation=claim.claim_generation,
                reason="CANCELLED",
                now=NOW,
            )
        assert caught.value.code == "RELEASE_EVIDENCE_REQUIRED"
        snapshot = read_position_accounting(connection, view.admission.handoff_id)
        assert snapshot.outstanding_exit_reservations == Decimal("1")


def test_reservation_replay_rejects_changed_coverage_group(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, view, claim = _ready(connection, "finde0001")
        _fill(
            connection,
            view,
            claim,
            fill_id="entry1",
            qty="1",
            role="ENTRY",
            order_id="brokerentry1",
        )
        _reserve(connection, view, claim, "res_cov_1", "STOP", "1")
        with pytest.raises(TradeCompletionDurabilityConflict) as caught:
            reserve_exit_quantity(
                connection,
                view.admission.handoff_id,
                reservation_id="res_cov_1",
                exit_kind="STOP",
                quantity=Decimal("1"),
                coverage_group="oco_changed",
                account_binding=ACCOUNT,
                client_order_id="res_cov_1",
                lease_owner="worker_a",
                claim_generation=claim.claim_generation,
                recorded_at=NOW,
                now=NOW,
            )
        assert caught.value.code == "EXIT_RESERVATION_CONFLICT"


def test_unknown_reservation_releases_only_with_confirmed_evidence(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, view, claim = _ready(connection, "findg0001")
        _fill(
            connection,
            view,
            claim,
            fill_id="entry1",
            qty="1",
            role="ENTRY",
            order_id="brokerentry1",
        )
        _reserve(connection, view, claim, "res_unk_rel", "STOP", "1")
        _bind(connection, claim, "res_unk_rel", "brokerunkrel1")
        persist_exit_observation(
            connection,
            ExitObservation(
                observation_id="obs_unk_cancel",
                reservation_id="res_unk_rel",
                broker_order_id="brokerunkrel1",
                client_order_id="res_unk_rel",
                kind="CANCELLED",
                observed_at=NOW,
                account_binding=ACCOUNT,
            ),
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            now=NOW,
        )
        released = release_exit(
            connection,
            "res_unk_rel",
            account_binding=ACCOUNT,
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            reason="CANCELLED",
            now=NOW,
            observation_id="obs_unk_cancel",
        )
        snapshot = read_position_accounting(connection, view.admission.handoff_id)
        assert released.state == "CANCELLED"
        assert snapshot.outstanding_exit_reservations == Decimal("0")


def test_unexpected_sibling_fill_freezes_execution(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, view, claim = _ready(connection, "findh0001")
        _fill(
            connection,
            view,
            claim,
            fill_id="entry1",
            qty="1",
            role="ENTRY",
            order_id="brokerentry1",
        )
        _native_oco(connection, view, claim, "oco_sib_1", "res_stop_sib", "res_tgt_sib")
        _reserve(connection, view, claim, "res_stop_sib", "STOP", "1", "oco_sib_1")
        _reserve(connection, view, claim, "res_tgt_sib", "TARGET", "1", "oco_sib_1")
        _bind(connection, claim, "res_stop_sib", "brokerstopsib")
        _bind(connection, claim, "res_tgt_sib", "brokertgtsib")
        persist_coverage_evidence(
            connection,
            view.admission.handoff_id,
            coverage_group="oco_sib_1",
            reservation_ids=("res_stop_sib", "res_tgt_sib"),
            account_binding=ACCOUNT,
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            now=NOW,
        )
        _fill(
            connection,
            view,
            claim,
            fill_id="stopfill",
            qty="1",
            role="EXIT",
            order_id="brokerstopsib",
            client_id="res_stop_sib",
            reservation_id="res_stop_sib",
        )
        unexpected = _fill(
            connection,
            view,
            claim,
            fill_id="tgtfill",
            qty="1",
            role="EXIT",
            order_id="brokertgtsib",
            client_id="res_tgt_sib",
            reservation_id="res_tgt_sib",
        )
        snapshot = read_position_accounting(connection, view.admission.handoff_id)
        discrepancy = connection.execute(
            text("SELECT kind FROM lane4a_accounting_discrepancies")
        ).scalar()
        assert unexpected.frozen is True
        assert snapshot.execution_frozen is True
        assert discrepancy == "EXIT_OVERFILL_OR_COVERAGE"
        with pytest.raises(TradeCompletionDurabilityRejected) as frozen:
            _reserve(connection, view, claim, "res_timed_x", "TIMED", "1")
        assert frozen.value.code == "EXECUTION_FROZEN"


def test_concurrent_fill_and_release_serialize(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, view, claim = _ready(connection, "findi0001")
        _fill(
            connection,
            view,
            claim,
            fill_id="entry1",
            qty="1",
            role="ENTRY",
            order_id="brokerentry1",
        )
        _reserve(connection, view, claim, "res_conc_1", "STOP", "1")
        _bind(connection, claim, "res_conc_1", "brokerconc001")
        persist_exit_observation(
            connection,
            ExitObservation(
                observation_id="obs_conc_cancel",
                reservation_id="res_conc_1",
                broker_order_id="brokerconc001",
                client_order_id="res_conc_1",
                kind="CANCELLED",
                observed_at=NOW,
                account_binding=ACCOUNT,
            ),
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            now=NOW,
        )
        handoff_id = view.admission.handoff_id
        generation = claim.claim_generation
        client_id = "res_conc_1"
    first = pg_engine.connect()
    second = pg_engine.connect()
    tx1 = first.begin()
    tx2 = second.begin()
    try:
        persist_fill_event(
            first,
            handoff_id,
            FillEvent(
                broker_fill_id="concfill",
                broker_order_id="brokerconc001",
                client_order_id=client_id,
                role="EXIT",
                cumulative_qty=Decimal("1"),
                observed_at=NOW,
                account_binding=ACCOUNT,
                reservation_id="res_conc_1",
            ),
            lease_owner="worker_a",
            claim_generation=generation,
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
            release_exit(
                second,
                "res_conc_1",
                account_binding=ACCOUNT,
                lease_owner="worker_a",
                claim_generation=generation,
                reason="CANCELLED",
                now=NOW,
                observation_id="obs_conc_cancel",
            )
        tx1.commit()
        tx2.rollback()
    finally:
        first.close()
        second.close()
    with pg_engine.begin() as connection:
        snapshot = read_position_accounting(connection, handoff_id)
        assert snapshot.open_position == Decimal("0")
        assert snapshot.cumulative_exit_fills == Decimal("1")


def test_conflicting_order_identity_and_cross_handoff_fill_are_rejected(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request_a, view_a, claim_a = _ready(connection, "findj0001")
        _request_b, view_b, claim_b = _ready(connection, "findj0002")
        _fill(
            connection,
            view_a,
            claim_a,
            fill_id="entrya",
            qty="1",
            role="ENTRY",
            order_id="brokerentrya",
        )
        _fill(
            connection,
            view_b,
            claim_b,
            fill_id="entryb",
            qty="1",
            role="ENTRY",
            order_id="brokerentryb",
        )
        _reserve(connection, view_a, claim_a, "res_id_a", "STOP", "1")
        _bind(connection, claim_a, "res_id_a", "brokershared1")
        with pytest.raises(TradeCompletionDurabilityRejected) as unbound:
            _fill(
                connection,
                view_a,
                claim_a,
                fill_id="unknownfill",
                qty="1",
                role="EXIT",
                order_id="brokerunknown",
                client_id="res_missing",
                reservation_id="res_missing",
            )
        assert unbound.value.code == "EXIT_RESERVATION_ABSENT"
        with pytest.raises(TradeCompletionDurabilityRejected) as mismatch:
            _fill(
                connection,
                view_a,
                claim_a,
                fill_id="mismatchfill",
                qty="1",
                role="EXIT",
                order_id="brokerother01",
                client_id="res_id_a",
                reservation_id="res_id_a",
            )
        assert mismatch.value.code == "BROKER_IDENTITY_CONFLICT"
        _reserve(connection, view_b, claim_b, "res_id_b", "STOP", "1")
        with pytest.raises(
            (TradeCompletionDurabilityConflict, TradeCompletionDurabilityRejected)
        ) as cross:
            bind_exit_order(
                connection,
                "res_id_b",
                broker_order_id="brokershared1",
                client_order_id="res_id_b",
                account_binding=ACCOUNT,
                lease_owner="worker_a",
                claim_generation=claim_b.claim_generation,
                now=NOW,
            )
        assert cross.value.code == "BROKER_IDENTITY_CONFLICT"
        applied = _fill(
            connection,
            view_a,
            claim_a,
            fill_id="sharedfill",
            qty="1",
            role="EXIT",
            order_id="brokershared1",
            client_id="res_id_a",
            reservation_id="res_id_a",
        )
        with pytest.raises(TradeCompletionDurabilityConflict) as replay:
            persist_fill_event(
                connection,
                view_b.admission.handoff_id,
                FillEvent(
                    broker_fill_id="sharedfill",
                    broker_order_id="brokershared1",
                    client_order_id="res_id_a",
                    role="EXIT",
                    cumulative_qty=Decimal("1"),
                    observed_at=NOW,
                    account_binding=ACCOUNT,
                    reservation_id="res_id_a",
                ),
                lease_owner="worker_a",
                claim_generation=claim_b.claim_generation,
                now=NOW,
            )
        stop_b = connection.execute(
            text(
                "SELECT state, quantity FROM lane4a_exit_reservations "
                "WHERE reservation_id = 'res_id_b'"
            )
        ).mappings().one()
        assert applied.applied_delta == Decimal("1")
        assert replay.value.code == "FILL_EVENT_HANDOFF_CONFLICT"
        assert stop_b["state"] == "RESERVED"
        assert Decimal(str(stop_b["quantity"])) == Decimal("1")


def test_independent_exit_overfill_freezes_without_consuming_other_reservation(
    pg_engine,
) -> None:
    with pg_engine.begin() as connection:
        _request, view, claim = _ready(connection, "findk0001")
        _seed_qty(connection, view.admission.handoff_id)
        _fill(
            connection,
            view,
            claim,
            fill_id="entry10",
            qty="10",
            role="ENTRY",
            order_id="brokerentry10",
        )
        _reserve(connection, view, claim, "res_over_a", "TARGET", "6")
        _reserve(connection, view, claim, "res_over_b", "TARGET", "4")
        _bind(connection, claim, "res_over_a", "brokerovera01")
        _bind(connection, claim, "res_over_b", "brokeroverb01")
        _fill(
            connection,
            view,
            claim,
            fill_id="overa6",
            qty="6",
            role="EXIT",
            order_id="brokerovera01",
            client_id="res_over_a",
            reservation_id="res_over_a",
        )
        over = _fill(
            connection,
            view,
            claim,
            fill_id="overb5",
            qty="5",
            role="EXIT",
            order_id="brokeroverb01",
            client_id="res_over_b",
            reservation_id="res_over_b",
        )
        snapshot = read_position_accounting(connection, view.admission.handoff_id)
        other = connection.execute(
            text(
                "SELECT state, quantity FROM lane4a_exit_reservations "
                "WHERE reservation_id = 'res_over_b'"
            )
        ).mappings().one()
        assert over.frozen is True
        assert over.applied_delta == Decimal("0")
        assert snapshot.execution_frozen is True
        assert snapshot.open_position == Decimal("4")
        assert other["state"] == "RESERVED"
        assert Decimal(str(other["quantity"])) == Decimal("4")


def test_partial_oco_unknown_pending_and_confirmed_sibling_cancel(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, view, claim = _ready(connection, "findl0001")
        _fill(
            connection,
            view,
            claim,
            fill_id="entry1",
            qty="1",
            role="ENTRY",
            order_id="brokerentry1",
        )
        _native_oco(
            connection, view, claim, "oco_part_1", "res_stop_part", "res_tgt_part"
        )
        _reserve(connection, view, claim, "res_stop_part", "STOP", "1", "oco_part_1")
        _reserve(connection, view, claim, "res_tgt_part", "TARGET", "1", "oco_part_1")
        _bind(connection, claim, "res_stop_part", "brokerstopprt")
        _bind(connection, claim, "res_tgt_part", "brokertgtpart")
        persist_coverage_evidence(
            connection,
            view.admission.handoff_id,
            coverage_group="oco_part_1",
            reservation_ids=("res_stop_part", "res_tgt_part"),
            account_binding=ACCOUNT,
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            now=NOW,
        )
        partial = _fill(
            connection,
            view,
            claim,
            fill_id="stoppart",
            qty="0.4",
            role="EXIT",
            order_id="brokerstopprt",
            client_id="res_stop_part",
            reservation_id="res_stop_part",
        )
        persist_exit_observation(
            connection,
            ExitObservation(
                observation_id="obs_sib_pending",
                reservation_id="res_tgt_part",
                broker_order_id="brokertgtpart",
                client_order_id="res_tgt_part",
                kind="CANCEL_PENDING",
                observed_at=NOW,
                account_binding=ACCOUNT,
            ),
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            now=NOW,
        )
        held = hold_unknown_exit(
            connection,
            "res_tgt_part",
            account_binding=ACCOUNT,
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            now=NOW,
        )
        after_partial = read_position_accounting(connection, view.admission.handoff_id)
        timed = arbitrate_competing_exit(
            connection,
            view.admission.handoff_id,
            trigger_kind="TIMED",
            reservation_id="res_timed_part",
            exit_kind="TIMED",
            quantity=Decimal("1"),
            coverage_group=None,
            account_binding=ACCOUNT,
            client_order_id="res_timed_part",
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            recorded_at=NOW,
            now=NOW,
        )
        assert partial.applied_delta == Decimal("0.4")
        assert held.state == "UNKNOWN"
        assert after_partial.open_position == Decimal("0.6")
        assert after_partial.outstanding_exit_reservations == Decimal("1")
        assert timed.outcome == "LOST"
        persist_exit_observation(
            connection,
            ExitObservation(
                observation_id="obs_sib_cancel",
                reservation_id="res_tgt_part",
                broker_order_id="brokertgtpart",
                client_order_id="res_tgt_part",
                kind="CANCELLED",
                observed_at=NOW,
                account_binding=ACCOUNT,
            ),
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            now=NOW,
        )
        released = release_exit(
            connection,
            "res_tgt_part",
            account_binding=ACCOUNT,
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            reason="CANCELLED",
            now=NOW,
            observation_id="obs_sib_cancel",
        )
        after_cancel = read_position_accounting(connection, view.admission.handoff_id)
        assert released.state == "CANCELLED"
        assert after_cancel.outstanding_exit_reservations == Decimal("0.6")


def test_restart_preserves_unresolved_oco_sibling(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, view, claim = _ready(connection, "findm0001")
        _fill(
            connection,
            view,
            claim,
            fill_id="entry1",
            qty="1",
            role="ENTRY",
            order_id="brokerentry1",
        )
        _native_oco(connection, view, claim, "oco_rst_1", "res_stop_rst", "res_tgt_rst")
        _reserve(connection, view, claim, "res_stop_rst", "STOP", "1", "oco_rst_1")
        _reserve(connection, view, claim, "res_tgt_rst", "TARGET", "1", "oco_rst_1")
        _bind(connection, claim, "res_stop_rst", "brokerstoprst")
        _bind(connection, claim, "res_tgt_rst", "brokertgtrst")
        persist_coverage_evidence(
            connection,
            view.admission.handoff_id,
            coverage_group="oco_rst_1",
            reservation_ids=("res_stop_rst", "res_tgt_rst"),
            account_binding=ACCOUNT,
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            now=NOW,
        )
        _fill(
            connection,
            view,
            claim,
            fill_id="stoprst",
            qty="1",
            role="EXIT",
            order_id="brokerstoprst",
            client_id="res_stop_rst",
            reservation_id="res_stop_rst",
        )
        handoff_id = view.admission.handoff_id
    with pg_engine.begin() as connection:
        recovered = reconcile_handoff_view(connection, handoff_id)
        sibling = connection.execute(
            text(
                "SELECT state FROM lane4a_exit_reservations "
                "WHERE reservation_id = 'res_tgt_rst'"
            )
        ).scalar()
        snapshot = recovered["position"]
        assert sibling == "RESERVED"
        assert snapshot.open_position == Decimal("0")
        assert snapshot.outstanding_exit_reservations == Decimal("1")
        assert recovered["may_resubmit"] is False


def test_cancel_replace_keeps_exposure_until_confirmed(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, view, claim = _ready(connection, "findn0001")
        _fill(
            connection,
            view,
            claim,
            fill_id="entry1",
            qty="1",
            role="ENTRY",
            order_id="brokerentry1",
        )
        _reserve(connection, view, claim, "res_old_cr", "STOP", "1")
        _bind(connection, claim, "res_old_cr", "brokeroldcr01")
        pending = start_cancel_replace(
            connection,
            "res_old_cr",
            replacement_reservation_id="res_new_cr",
            replacement_client_order_id="res_new_cr",
            account_binding=ACCOUNT,
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            recorded_at=NOW,
            now=NOW,
        )
        held = read_position_accounting(connection, view.admission.handoff_id)
        with pytest.raises(TradeCompletionDurabilityRejected) as early:
            release_exit(
                connection,
                "res_old_cr",
                account_binding=ACCOUNT,
                lease_owner="worker_a",
                claim_generation=claim.claim_generation,
                reason="REPLACED",
                now=NOW,
            )
        _bind(connection, claim, "res_new_cr", "brokernewcr01")
        persist_exit_observation(
            connection,
            ExitObservation(
                observation_id="obs_cr_replaced",
                reservation_id="res_old_cr",
                broker_order_id="brokeroldcr01",
                client_order_id="res_old_cr",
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
            "res_old_cr",
            account_binding=ACCOUNT,
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            reason="REPLACED",
            now=NOW,
            observation_id="obs_cr_replaced",
        )
        after = read_position_accounting(connection, view.admission.handoff_id)
        assert pending.state == "REPLACE_PENDING"
        assert held.outstanding_exit_reservations == Decimal("2")
        assert early.value.code == "RELEASE_EVIDENCE_REQUIRED"
        assert released.state == "RELEASED"
        assert after.outstanding_exit_reservations == Decimal("1")


def test_reservation_and_arbitration_replay_reject_changed_payload(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, view, claim = _ready(connection, "findo0001")
        _fill(
            connection,
            view,
            claim,
            fill_id="entry1",
            qty="1",
            role="ENTRY",
            order_id="brokerentry1",
        )
        first = _reserve(connection, view, claim, "res_replay_1", "STOP", "1")
        replay = _reserve(connection, view, claim, "res_replay_1", "STOP", "1")
        with pytest.raises(TradeCompletionDurabilityConflict) as qty:
            reserve_exit_quantity(
                connection,
                view.admission.handoff_id,
                reservation_id="res_replay_1",
                exit_kind="STOP",
                quantity=Decimal("0.5"),
                coverage_group=None,
                account_binding=ACCOUNT,
                client_order_id="res_replay_1",
                lease_owner="worker_a",
                claim_generation=claim.claim_generation,
                recorded_at=NOW,
                now=NOW,
            )
        lost = arbitrate_competing_exit(
            connection,
            view.admission.handoff_id,
            trigger_kind="STOP",
            reservation_id="res_arb_pay",
            exit_kind="STOP",
            quantity=Decimal("1"),
            coverage_group=None,
            account_binding=ACCOUNT,
            client_order_id="res_arb_pay",
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            recorded_at=NOW,
            now=NOW,
        )
        replay_arb = arbitrate_competing_exit(
            connection,
            view.admission.handoff_id,
            trigger_kind="STOP",
            reservation_id="res_arb_pay",
            exit_kind="STOP",
            quantity=Decimal("1"),
            coverage_group=None,
            account_binding=ACCOUNT,
            client_order_id="res_arb_pay",
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            recorded_at=NOW,
            now=NOW,
        )
        assert first.reservation_id == replay.reservation_id
        assert qty.value.code == "EXIT_RESERVATION_CONFLICT"
        assert lost.outcome == "LOST"
        assert replay_arb.replay is True
        with pytest.raises(TradeCompletionDurabilityConflict) as payload:
            arbitrate_competing_exit(
                connection,
                view.admission.handoff_id,
                trigger_kind="STOP",
                reservation_id="res_arb_pay",
                exit_kind="STOP",
                quantity=Decimal("0.5"),
                coverage_group=None,
                account_binding=ACCOUNT,
                client_order_id="res_arb_pay",
                lease_owner="worker_a",
                claim_generation=claim.claim_generation,
                recorded_at=NOW,
                now=NOW,
            )
        assert payload.value.code == "ARBITRATION_CONFLICT"

