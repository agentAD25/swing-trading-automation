"""Offline close-capacity and fill-price checks. No broker and no LIVE."""

from __future__ import annotations

from decimal import Decimal

import pytest

from swingtrade.execution_ledger import LedgerConflict, LedgerRejected
from swingtrade.execution_ledger_paper import (
    record_paper_intent,
    record_paper_outcome,
)
from swingtrade.execution_ledger_paper_close import (
    CLOSE_CAPACITY_DISPOSABLE_TEST_CONTEXT,
    CLOSE_CAPACITY_POLICY_ACCEPTED,
    BrokerChildTerminalObservation,
    ChildBrokerObservation,
    CloseReservation,
    NestedBrokerObservation,
    VerifiedCloseRequest,
    close_capacity_disposable_test_context,
    close_capacity_policy_accepted,
    record_broker_child_terminal_observation,
    record_child_broker_observation,
    record_close_reservation,
    record_nested_broker_observation,
    record_verified_close_intent,
    recover_close_capacity,
    release_close_reservation,
)
from swingtrade.execution_ledger_paper_economics import (
    FillPriceObservation,
    record_fill_price_observation,
    recover_terminal_economics,
)
from tests.unit.test_execution_ledger_paper import ACCOUNT, Connection, paper


def _accept(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "swingtrade.execution_ledger_paper_close.CLOSE_CAPACITY_POLICY_ACCEPTED",
        True,
    )
    monkeypatch.setattr(
        "swingtrade.execution_ledger_paper_close.CLOSE_CAPACITY_DISPOSABLE_TEST_CONTEXT",
        True,
    )
    monkeypatch.setattr(
        "swingtrade.execution_ledger_paper_close.close_capacity_authenticated_producer",
        lambda: True,
    )


def _admit_parent(connection: Connection, serial: int = 1) -> tuple[object, str]:
    intent = paper(
        intent_id=f"intent_parent_{serial:03d}",
        decision_id=f"decision_parent_{serial:03d}",
        client_order_id=f"client_parent_{serial:03d}",
        correlation_id=f"corr_parent_{serial:03d}",
        quantity=Decimal("2"),
    )
    stored = record_paper_intent(
        connection,
        intent,
        event_id=f"event_parent_{serial:03d}",
        admission_ceiling=3,
        campaign_ceiling=8,
    )
    record_paper_outcome(
        connection,
        intent.intent_id,
        "FILL",
        event_id=f"event_fill_{serial:03d}",
        fill_quantity=Decimal("2"),
        broker_order_id=f"brkparent{serial:03d}",
        broker_status="filled",
        observed_at="2026-12-30T15:00:00Z",
    )
    return intent, stored.digest


def _close_intent(serial: int = 1, quantity: str = "2") -> object:
    return paper(
        intent_id=f"intent_close_{serial:03d}",
        decision_id=f"decision_close_{serial:03d}",
        client_order_id=f"client_close_{serial:03d}",
        correlation_id=f"corr_close_{serial:03d}",
        side="SELL",
        quantity=Decimal(quantity),
        limit_price=None,
        order_type="market",
    )


def _request(
    parent: object, digest: str, close: object, **overrides: object
) -> VerifiedCloseRequest:
    values: dict[str, object] = {
        "intent": close,
        "parent_intent_id": parent.intent_id,  # type: ignore[attr-defined]
        "parent_digest": digest,
        "parent_broker_order_id": "brkparent001",
        "filled_quantity": Decimal("2"),
        "open_position_quantity": Decimal("2"),
        "reserved_close_quantity": Decimal("0"),
        "unresolved_exit_quantity": Decimal("0"),
        "broker_identity": "brkparent001",
        "source_authorization": "DISPOSABLE_TEST_CLOSE_AUTHORIZATION",
        "outstanding_broker_child_ids": (),
    }
    values.update(overrides)
    if "open_position_quantity" not in overrides:
        values["open_position_quantity"] = values["filled_quantity"]
    return VerifiedCloseRequest(**values)  # type: ignore[arg-type]


def _child(
    parent: object,
    digest: str,
    *,
    serial: int = 1,
    broker_order_id: str,
    client_order_id: str,
    status: str = "new",
    fill: str = "0",
    observed_at: str = "2026-12-30T15:01:00Z",
    observation_id: str | None = None,
    quantity: str = "2",
) -> ChildBrokerObservation:
    return ChildBrokerObservation(
        observation_id=observation_id or f"observe_chd_{serial:03d}_{broker_order_id[-3:]}",
        parent_intent_id=parent.intent_id,  # type: ignore[attr-defined]
        parent_digest=digest,
        account_binding=ACCOUNT,
        environment="alpaca_paper",
        symbol="AAPL",
        instrument_id="instrument_equity",
        parent_broker_order_id=f"brkparent{serial:03d}",
        broker_order_id=broker_order_id,
        client_order_id=client_order_id,
        side="SELL",
        quantity=Decimal(quantity),
        fill_quantity=Decimal(fill),
        broker_status=status,
        observed_at=observed_at,
        provenance="DISPOSABLE_TEST_OBSERVATION",
    )


def _record_oco_children(
    connection: Connection,
    parent: object,
    digest: str,
    *,
    serial: int = 1,
    children: tuple[str, str] = ("brkstop001", "brktarget01"),
    quantity: str = "2",
) -> None:
    record_child_broker_observation(
        connection,
        _child(
            parent,
            digest,
            serial=serial,
            broker_order_id=children[0],
            client_order_id=f"client_stop_{serial:03d}",
            observation_id=f"observe_stp_{serial:03d}",
            quantity=quantity,
        ),
    )
    record_child_broker_observation(
        connection,
        _child(
            parent,
            digest,
            serial=serial,
            broker_order_id=children[1],
            client_order_id=f"client_tgt_{serial:04d}",
            observation_id=f"observe_tgt_{serial:03d}",
            quantity=quantity,
        ),
    )


def _oco_observation(
    parent: object,
    digest: str,
    *,
    serial: int = 1,
    coverage_group: str | None = None,
    children: tuple[str, str] = ("brkstop001", "brktarget01"),
    quantity: str = "2",
) -> NestedBrokerObservation:
    parent_broker = f"brkparent{serial:03d}"
    return NestedBrokerObservation(
        observation_id=f"observe_oco_{serial:03d}",
        parent_intent_id=parent.intent_id,  # type: ignore[attr-defined]
        parent_digest=digest,
        account_binding=ACCOUNT,
        environment="alpaca_paper",
        symbol="AAPL",
        instrument_id="instrument_equity",
        parent_side="BUY",
        child_side="SELL",
        quantity=Decimal(quantity),
        parent_broker_order_id=parent_broker,
        parent_broker_status="filled",
        parent_observed_at="2026-12-30T15:00:00Z",
        order_class="oco",
        coverage_group=coverage_group or parent_broker,
        child_broker_order_ids=children,
        child_client_order_ids=(f"client_stop_{serial:03d}", f"client_tgt_{serial:04d}"),
        observed_at="2026-12-30T15:02:00Z",
        provenance="DISPOSABLE_TEST_OBSERVATION",
    )


def _terminal(
    reservation: CloseReservation,
    *,
    observation_id: str,
    broker_status: str,
    frozen: str = "0",
    parent_digest: str = "0" * 64,
    quantity: str = "2",
) -> BrokerChildTerminalObservation:
    return BrokerChildTerminalObservation(
        observation_id=observation_id,
        parent_intent_id=reservation.parent_intent_id,
        parent_digest=parent_digest,
        reservation_id=reservation.reservation_id,
        broker_order_id=reservation.broker_order_id,
        parent_broker_order_id="brkparent001",
        broker_status=broker_status,
        observed_at="2026-12-30T15:04:00Z",
        account_binding=reservation.account_binding,
        environment="alpaca_paper",
        symbol="AAPL",
        instrument_id="instrument_equity",
        side="SELL",
        quantity=Decimal(quantity),
        provenance="DISPOSABLE_TEST_OBSERVATION",
        frozen_fill_quantity=Decimal(frozen),
    )


def test_proposed_close_capacity_is_default_denied() -> None:
    assert CLOSE_CAPACITY_POLICY_ACCEPTED is False
    assert close_capacity_policy_accepted() is False
    assert CLOSE_CAPACITY_DISPOSABLE_TEST_CONTEXT is False
    assert close_capacity_disposable_test_context() is False
    connection = Connection()
    parent, digest = _admit_parent(connection)
    with pytest.raises(LedgerRejected):
        record_verified_close_intent(
            connection,
            _request(parent, digest, _close_intent()),
            event_id="event_close_denied",
        )
    with pytest.raises(LedgerRejected):
        record_child_broker_observation(
            connection,
            _child(
                parent,
                digest,
                broker_order_id="brkstop001",
                client_order_id="client_stop_001",
            ),
        )
    with pytest.raises(LedgerRejected):
        record_nested_broker_observation(connection, _oco_observation(parent, digest))
    reservation = CloseReservation(
        reservation_id="reserve_denied_01",
        parent_intent_id=parent.intent_id,  # type: ignore[attr-defined]
        quantity=Decimal("2"),
        coverage_group="",
        coverage_verified=False,
        broker_order_id="brkstop001",
        account_binding=ACCOUNT,
    )
    with pytest.raises(LedgerRejected):
        record_close_reservation(connection, reservation)
    with pytest.raises(LedgerRejected):
        record_broker_child_terminal_observation(
            connection,
            _terminal(
                reservation,
                observation_id="observe_denied_01",
                broker_status="canceled",
                parent_digest=digest,
            ),
        )


def test_verified_close_does_not_consume_new_exposure_capacity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _accept(monkeypatch)
    connection = Connection()
    for serial in range(1, 4):
        intent = paper(
            intent_id=f"intent_day_{serial:03d}",
            decision_id=f"decision_day_{serial:03d}",
            client_order_id=f"client_day_{serial:03d}",
            correlation_id=f"corr_day_{serial:03d}",
        )
        record_paper_intent(
            connection,
            intent,
            event_id=f"event_day_{serial:03d}",
            admission_ceiling=3,
            campaign_ceiling=8,
        )
    parent = paper(
        intent_id="intent_day_001",
        decision_id="decision_day_001",
        client_order_id="client_day_001",
        correlation_id="corr_day_001",
    )
    record_paper_outcome(
        connection,
        parent.intent_id,
        "FILL",
        event_id="event_day_fill",
        fill_quantity=Decimal("1"),
        broker_order_id="brkparent001",
        broker_status="filled",
        observed_at="2026-12-30T15:00:00Z",
    )
    digest = record_paper_intent(
        connection,
        parent,
        event_id="event_day_001",
        admission_ceiling=3,
        campaign_ceiling=8,
    ).digest
    close = record_verified_close_intent(
        connection,
        _request(parent, digest, _close_intent(quantity="1"), filled_quantity=Decimal("1")),
        event_id="event_close_ok",
    )
    assert close.inserted is True
    replay = record_verified_close_intent(
        connection,
        _request(parent, digest, _close_intent(quantity="1"), filled_quantity=Decimal("1")),
        event_id="event_close_ok",
    )
    assert replay.inserted is False
    view = recover_close_capacity(connection, parent.intent_id, digest)
    assert view.new_exposure_daily == 3
    fourth = paper(
        intent_id="intent_day_004",
        decision_id="decision_day_004",
        client_order_id="client_day_004",
        correlation_id="corr_day_004",
    )
    with pytest.raises(LedgerConflict):
        record_paper_intent(
            connection,
            fourth,
            event_id="event_day_004",
            admission_ceiling=3,
            campaign_ceiling=8,
        )


def test_unverified_sell_still_counts_against_ceilings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _accept(monkeypatch)
    connection = Connection()
    for serial in range(1, 4):
        record_paper_intent(
            connection,
            paper(
                intent_id=f"intent_cap_{serial:03d}",
                decision_id=f"decision_cap_{serial:03d}",
                client_order_id=f"client_cap_{serial:03d}",
                correlation_id=f"corr_cap_{serial:03d}",
            ),
            event_id=f"event_cap_{serial:03d}",
            admission_ceiling=3,
            campaign_ceiling=8,
        )
    with pytest.raises(LedgerConflict):
        record_paper_intent(
            connection,
            paper(
                intent_id="intent_sell_raw",
                decision_id="decision_sell_raw",
                client_order_id="client_sell_raw",
                correlation_id="corr_sell_raw",
                side="SELL",
            ),
            event_id="event_sell_raw",
            admission_ceiling=3,
            campaign_ceiling=8,
        )


def test_oversell_short_and_flat_close_are_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _accept(monkeypatch)
    connection = Connection()
    parent, digest = _admit_parent(connection)
    with pytest.raises(LedgerConflict):
        record_verified_close_intent(
            connection,
            _request(parent, digest, _close_intent(quantity="3")),
            event_id="event_oversell",
        )
    record_verified_close_intent(
        connection,
        _request(parent, digest, _close_intent()),
        event_id="event_close_full",
    )
    record_paper_outcome(
        connection,
        "intent_close_001",
        "FILL",
        event_id="event_close_fill",
        fill_quantity=Decimal("2"),
        broker_order_id="brkclose001",
        broker_status="filled",
        observed_at="2026-12-30T15:05:00Z",
    )
    with pytest.raises(LedgerConflict):
        record_verified_close_intent(
            connection,
            _request(
                parent,
                digest,
                _close_intent(serial=2),
                unresolved_exit_quantity=Decimal("0"),
            ),
            event_id="event_flat",
        )


def test_oco_reservation_counts_once(monkeypatch: pytest.MonkeyPatch) -> None:
    _accept(monkeypatch)
    connection = Connection()
    parent, digest = _admit_parent(connection)
    _record_oco_children(connection, parent, digest)
    record_nested_broker_observation(connection, _oco_observation(parent, digest))
    record_close_reservation(
        connection,
        CloseReservation(
            reservation_id="reserve_stop_001",
            parent_intent_id=parent.intent_id,  # type: ignore[attr-defined]
            quantity=Decimal("2"),
            coverage_group="brkparent001",
            coverage_verified=True,
            broker_order_id="brkstop001",
            account_binding=ACCOUNT,
        ),
    )
    record_close_reservation(
        connection,
        CloseReservation(
            reservation_id="reserve_tgt_0001",
            parent_intent_id=parent.intent_id,  # type: ignore[attr-defined]
            quantity=Decimal("2"),
            coverage_group="brkparent001",
            coverage_verified=True,
            broker_order_id="brktarget01",
            account_binding=ACCOUNT,
        ),
    )
    view = recover_close_capacity(connection, parent.intent_id, digest)  # type: ignore[attr-defined]
    assert view.reserved_quantity == "2"
    with pytest.raises(LedgerConflict):
        record_verified_close_intent(
            connection,
            _request(
                parent,
                digest,
                _close_intent(),
                reserved_close_quantity=Decimal("2"),
                outstanding_broker_child_ids=("brkstop001", "brktarget01"),
            ),
            event_id="event_oco_close",
        )
    held = recover_close_capacity(connection, parent.intent_id, digest)  # type: ignore[attr-defined]
    assert held.reserved_quantity == "2"


def test_fill_price_replay_conflict_and_pnl(monkeypatch: pytest.MonkeyPatch) -> None:
    _accept(monkeypatch)
    connection = Connection()
    parent, digest = _admit_parent(connection)
    entry = FillPriceObservation(
        intent_id=parent.intent_id,  # type: ignore[attr-defined]
        digest=digest,
        broker_order_id="brkparent001",
        client_order_id=parent.client_order_id,  # type: ignore[attr-defined]
        role="ENTRY",
        side="BUY",
        quantity=Decimal("2"),
        order_type="limit",
        cumulative_fill_quantity=Decimal("2"),
        filled_avg_price=Decimal("10.5"),
        observed_at="2026-12-30T15:00:00Z",
        broker_status="filled",
        account_binding=ACCOUNT,
    )
    first = record_fill_price_observation(connection, entry)
    replay = record_fill_price_observation(connection, entry)
    assert first.inserted is True
    assert replay.replay is True
    close = _close_intent()
    admitted = record_verified_close_intent(
        connection,
        _request(parent, digest, close),
        event_id="event_close_pnl",
    )
    exit_obs = FillPriceObservation(
        intent_id=close.intent_id,  # type: ignore[attr-defined]
        digest=admitted.digest,
        broker_order_id="brkclose001",
        client_order_id=close.client_order_id,  # type: ignore[attr-defined]
        role="EXIT",
        side="SELL",
        quantity=Decimal("2"),
        order_type="market",
        cumulative_fill_quantity=Decimal("1"),
        filled_avg_price=Decimal("11"),
        observed_at="2026-12-30T15:06:00Z",
        broker_status="partially_filled",
        account_binding=ACCOUNT,
    )
    partial = record_fill_price_observation(connection, exit_obs)
    assert partial.realized_pnl == "0.5"
    conflict = FillPriceObservation(
        intent_id=close.intent_id,  # type: ignore[attr-defined]
        digest=admitted.digest,
        broker_order_id="brkclose001",
        client_order_id=close.client_order_id,  # type: ignore[attr-defined]
        role="EXIT",
        side="SELL",
        quantity=Decimal("2"),
        order_type="market",
        cumulative_fill_quantity=Decimal("1"),
        filled_avg_price=Decimal("12"),
        observed_at="2026-12-30T15:06:00Z",
        broker_status="partially_filled",
        account_binding=ACCOUNT,
    )
    with pytest.raises(LedgerConflict):
        record_fill_price_observation(connection, conflict)
    recovered = recover_terminal_economics(
        connection,
        close.intent_id,  # type: ignore[attr-defined]
        admitted.digest,
    )
    assert recovered.conflict is True


def test_missing_average_is_not_invented() -> None:
    connection = Connection()
    parent, digest = _admit_parent(connection)
    observed = record_fill_price_observation(
        connection,
        FillPriceObservation(
            intent_id=parent.intent_id,  # type: ignore[attr-defined]
            digest=digest,
            broker_order_id="brkparent001",
            client_order_id=parent.client_order_id,  # type: ignore[attr-defined]
            role="ENTRY",
            side="BUY",
            quantity=Decimal("2"),
            order_type="limit",
            cumulative_fill_quantity=Decimal("1"),
            filled_avg_price=None,
            observed_at="2026-12-30T15:07:00Z",
            broker_status="partially_filled",
            account_binding=ACCOUNT,
        ),
    )
    assert observed.filled_avg_price == ""
    assert observed.realized_pnl == ""


def test_campaign_capacity_close_does_not_reset_counters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _accept(monkeypatch)
    connection = Connection()
    parent = None
    digest = ""
    for serial in range(1, 9):
        intent = paper(
            intent_id=f"intent_camp_{serial:03d}",
            decision_id=f"decision_camp_{serial:03d}",
            client_order_id=f"client_camp_{serial:03d}",
            correlation_id=f"corr_camp_{serial:03d}",
            daily_risk_id=f"risk_camp_{serial:06d}",
        )
        stored = record_paper_intent(
            connection,
            intent,
            event_id=f"event_camp_{serial:03d}",
            admission_ceiling=3,
            campaign_ceiling=8,
        )
        if serial == 1:
            parent = intent
            digest = stored.digest
            record_paper_outcome(
                connection,
                intent.intent_id,
                "FILL",
                event_id="event_camp_fill",
                fill_quantity=Decimal("1"),
                broker_order_id="brkparent001",
                broker_status="filled",
                observed_at="2026-12-30T15:00:00Z",
            )
    assert parent is not None
    close = record_verified_close_intent(
        connection,
        _request(parent, digest, _close_intent(quantity="1"), filled_quantity=Decimal("1")),
        event_id="event_camp_close",
    )
    assert close.inserted is True
    view = recover_close_capacity(connection, parent.intent_id, digest)  # type: ignore[attr-defined]
    assert view.new_exposure_campaign == 8
    with pytest.raises(LedgerConflict):
        record_paper_intent(
            connection,
            paper(
                intent_id="intent_camp_009",
                decision_id="decision_camp_009",
                client_order_id="client_camp_009",
                correlation_id="corr_camp_009",
                daily_risk_id="risk_camp_000009",
            ),
            event_id="event_camp_009",
            admission_ceiling=3,
            campaign_ceiling=8,
        )


def test_unverified_close_exemption_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    _accept(monkeypatch)
    connection = Connection()
    parent, digest = _admit_parent(connection)
    with pytest.raises(LedgerRejected):
        record_verified_close_intent(
            connection,
            _request(
                parent,
                digest,
                _close_intent(),
                source_authorization="SELL",
            ),
            event_id="event_unverified",
        )


def test_partial_stop_and_target_fills_and_late_cancel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _accept(monkeypatch)
    connection = Connection()
    parent, digest = _admit_parent(connection)
    close = _close_intent()
    admitted = record_verified_close_intent(
        connection,
        _request(parent, digest, close),
        event_id="event_partial_close",
    )
    target_parent, target_digest = _admit_parent(connection, serial=2)
    target_close = _close_intent(serial=2)
    target_admitted = record_verified_close_intent(
        connection,
        _request(
            target_parent,
            target_digest,
            target_close,
            parent_broker_order_id="brkparent002",
            broker_identity="brkparent002",
        ),
        event_id="event_target_close",
    )
    target_partial = record_fill_price_observation(
        connection,
        FillPriceObservation(
            intent_id=target_close.intent_id,  # type: ignore[attr-defined]
            digest=target_admitted.digest,
            broker_order_id="brktarget02",
            client_order_id=target_close.client_order_id,  # type: ignore[attr-defined]
            role="EXIT",
            side="SELL",
            quantity=Decimal("2"),
            order_type="market",
            cumulative_fill_quantity=Decimal("1"),
            filled_avg_price=Decimal("10.75"),
            observed_at="2026-12-30T15:08:30Z",
            broker_status="partially_filled",
            account_binding=ACCOUNT,
        ),
    )
    assert target_partial.cumulative_fill_quantity == "1"
    stop = record_fill_price_observation(
        connection,
        FillPriceObservation(
            intent_id=close.intent_id,  # type: ignore[attr-defined]
            digest=admitted.digest,
            broker_order_id="brkstop001",
            client_order_id=close.client_order_id,  # type: ignore[attr-defined]
            role="EXIT",
            side="SELL",
            quantity=Decimal("2"),
            order_type="market",
            cumulative_fill_quantity=Decimal("1"),
            filled_avg_price=Decimal("10.25"),
            observed_at="2026-12-30T15:08:00Z",
            broker_status="partially_filled",
            account_binding=ACCOUNT,
        ),
    )
    assert stop.cumulative_fill_quantity == "1"
    target = record_fill_price_observation(
        connection,
        FillPriceObservation(
            intent_id=close.intent_id,  # type: ignore[attr-defined]
            digest=admitted.digest,
            broker_order_id="brkstop001",
            client_order_id=close.client_order_id,  # type: ignore[attr-defined]
            role="EXIT",
            side="SELL",
            quantity=Decimal("2"),
            order_type="market",
            cumulative_fill_quantity=Decimal("1"),
            filled_avg_price=Decimal("10.25"),
            observed_at="2026-12-30T15:09:00Z",
            broker_status="canceled",
            account_binding=ACCOUNT,
        ),
    )
    assert target.broker_status == "canceled"
    recovered = recover_terminal_economics(
        connection,
        close.intent_id,  # type: ignore[attr-defined]
        admitted.digest,
    )
    assert recovered.cumulative_fill_quantity == "1"
    assert recovered.broker_status == "canceled"
    replay = recover_terminal_economics(
        connection,
        close.intent_id,  # type: ignore[attr-defined]
        admitted.digest,
    )
    assert replay.observation_count == recovered.observation_count


def test_unknown_parent_and_missing_parent_are_frozen(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _accept(monkeypatch)
    connection = Connection()
    intent = paper(
        intent_id="intent_parent_unk",
        decision_id="decision_parent_unk",
        client_order_id="client_parent_unk",
        correlation_id="corr_parent_unk",
        quantity=Decimal("2"),
    )
    stored = record_paper_intent(
        connection,
        intent,
        event_id="event_parent_unk",
        admission_ceiling=3,
        campaign_ceiling=8,
    )
    record_paper_outcome(
        connection,
        intent.intent_id,
        "UNKNOWN",
        event_id="event_parent_unknown",
        broker_order_id="brkparent001",
        broker_status="unknown",
        observed_at="2026-12-30T15:00:00Z",
    )
    with pytest.raises(LedgerConflict):
        record_verified_close_intent(
            connection,
            _request(intent, stored.digest, _close_intent()),
            event_id="event_close_unknown",
        )
    with pytest.raises((LedgerConflict, LedgerRejected)):
        record_verified_close_intent(
            connection,
            _request(
                intent,
                stored.digest,
                _close_intent(serial=9),
                parent_intent_id="intent_missing_001",
            ),
            event_id="event_close_missing",
        )


def test_cancel_request_does_not_release_reservation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _accept(monkeypatch)
    connection = Connection()
    parent, digest = _admit_parent(connection)
    reservation = CloseReservation(
        reservation_id="reserve_stop_009",
        parent_intent_id=parent.intent_id,  # type: ignore[attr-defined]
        quantity=Decimal("2"),
        coverage_group="",
        coverage_verified=False,
        broker_order_id="brkstop009",
        account_binding=ACCOUNT,
    )
    record_close_reservation(connection, reservation)
    with pytest.raises(LedgerRejected):
        release_close_reservation(
            connection,
            reservation,
            broker_status="pending_cancel",
            observation_id="observe_cancel_req",
        )
    with pytest.raises(LedgerConflict):
        release_close_reservation(
            connection,
            reservation,
            broker_status="canceled",
            observation_id="observe_cancel_term",
        )
    view = recover_close_capacity(connection, parent.intent_id, digest)  # type: ignore[attr-defined]
    assert view.reserved_quantity == "2"
    with pytest.raises(LedgerConflict):
        record_broker_child_terminal_observation(
            connection,
            _terminal(
                reservation,
                observation_id="observe_cancel_term",
                broker_status="canceled",
                parent_digest=digest,
            ),
        )
    record_child_broker_observation(
        connection,
        _child(
            parent,
            digest,
            broker_order_id="brkstop009",
            client_order_id="client_stop_009",
            status="canceled",
            observation_id="observe_chd_009",
        ),
    )
    record_broker_child_terminal_observation(
        connection,
        _terminal(
            reservation,
            observation_id="observe_cancel_term",
            broker_status="canceled",
            parent_digest=digest,
        ),
    )
    release_close_reservation(
        connection,
        reservation,
        broker_status="canceled",
        observation_id="observe_cancel_term",
    )
    released = recover_close_capacity(
        connection,
        parent.intent_id,  # type: ignore[attr-defined]
        digest,
    )
    assert released.reserved_quantity == "0"


def test_out_of_order_and_canceled_fill_increase_conflict(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _accept(monkeypatch)
    connection = Connection()
    parent, digest = _admit_parent(connection)
    record_fill_price_observation(
        connection,
        FillPriceObservation(
            intent_id=parent.intent_id,  # type: ignore[attr-defined]
            digest=digest,
            broker_order_id="brkparent001",
            client_order_id=parent.client_order_id,  # type: ignore[attr-defined]
            role="ENTRY",
            side="BUY",
            quantity=Decimal("2"),
            order_type="limit",
            cumulative_fill_quantity=Decimal("2"),
            filled_avg_price=Decimal("10"),
            observed_at="2026-12-30T15:10:00Z",
            broker_status="filled",
            account_binding=ACCOUNT,
        ),
    )
    with pytest.raises(LedgerConflict):
        record_fill_price_observation(
            connection,
            FillPriceObservation(
                intent_id=parent.intent_id,  # type: ignore[attr-defined]
                digest=digest,
                broker_order_id="brkparent001",
                client_order_id=parent.client_order_id,  # type: ignore[attr-defined]
                role="ENTRY",
                side="BUY",
                quantity=Decimal("2"),
                order_type="limit",
                cumulative_fill_quantity=Decimal("1"),
                filled_avg_price=Decimal("10"),
                observed_at="2026-12-30T15:09:00Z",
                broker_status="partially_filled",
                account_binding=ACCOUNT,
            ),
        )


def test_incremental_notional_uses_cumulative_difference(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _accept(monkeypatch)
    connection = Connection()
    parent, digest = _admit_parent(connection)
    record_fill_price_observation(
        connection,
        FillPriceObservation(
            intent_id=parent.intent_id,  # type: ignore[attr-defined]
            digest=digest,
            broker_order_id="brkparent001",
            client_order_id=parent.client_order_id,  # type: ignore[attr-defined]
            role="ENTRY",
            side="BUY",
            quantity=Decimal("2"),
            order_type="limit",
            cumulative_fill_quantity=Decimal("1"),
            filled_avg_price=Decimal("10"),
            observed_at="2026-12-30T15:00:00Z",
            broker_status="partially_filled",
            account_binding=ACCOUNT,
        ),
    )
    second = record_fill_price_observation(
        connection,
        FillPriceObservation(
            intent_id=parent.intent_id,  # type: ignore[attr-defined]
            digest=digest,
            broker_order_id="brkparent001",
            client_order_id=parent.client_order_id,  # type: ignore[attr-defined]
            role="ENTRY",
            side="BUY",
            quantity=Decimal("2"),
            order_type="limit",
            cumulative_fill_quantity=Decimal("2"),
            filled_avg_price=Decimal("11"),
            observed_at="2026-12-30T15:01:00Z",
            broker_status="filled",
            account_binding=ACCOUNT,
        ),
    )
    assert second.incremental_notional == "12"


def test_buy_close_and_short_creation_are_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _accept(monkeypatch)
    connection = Connection()
    parent, digest = _admit_parent(connection)
    buy_close = paper(
        intent_id="intent_close_buy",
        decision_id="decision_close_buy",
        client_order_id="client_close_buy",
        correlation_id="corr_close_buy",
        side="BUY",
        quantity=Decimal("2"),
        limit_price=None,
        order_type="market",
    )
    with pytest.raises(LedgerRejected):
        record_verified_close_intent(
            connection,
            _request(parent, digest, buy_close),
            event_id="event_close_buy",
        )


def test_canceled_status_cannot_increase_fill_quantity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _accept(monkeypatch)
    connection = Connection()
    parent, digest = _admit_parent(connection)
    record_fill_price_observation(
        connection,
        FillPriceObservation(
            intent_id=parent.intent_id,  # type: ignore[attr-defined]
            digest=digest,
            broker_order_id="brkparent001",
            client_order_id=parent.client_order_id,  # type: ignore[attr-defined]
            role="ENTRY",
            side="BUY",
            quantity=Decimal("2"),
            order_type="limit",
            cumulative_fill_quantity=Decimal("1"),
            filled_avg_price=Decimal("10"),
            observed_at="2026-12-30T15:00:00Z",
            broker_status="partially_filled",
            account_binding=ACCOUNT,
        ),
    )
    with pytest.raises(LedgerConflict):
        record_fill_price_observation(
            connection,
            FillPriceObservation(
                intent_id=parent.intent_id,  # type: ignore[attr-defined]
                digest=digest,
                broker_order_id="brkparent001",
                client_order_id=parent.client_order_id,  # type: ignore[attr-defined]
                role="ENTRY",
                side="BUY",
                quantity=Decimal("2"),
                order_type="limit",
                cumulative_fill_quantity=Decimal("2"),
                filled_avg_price=Decimal("10"),
                observed_at="2026-12-30T15:02:00Z",
                broker_status="canceled",
                account_binding=ACCOUNT,
            ),
        )


def test_forged_coverage_without_nested_proof_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _accept(monkeypatch)
    connection = Connection()
    parent, digest = _admit_parent(connection)
    with pytest.raises(LedgerConflict):
        record_close_reservation(
            connection,
            CloseReservation(
                reservation_id="reserve_forged_01",
                parent_intent_id=parent.intent_id,  # type: ignore[attr-defined]
                quantity=Decimal("2"),
                coverage_group="brkparent001",
                coverage_verified=True,
                broker_order_id="brkstop001",
                account_binding=ACCOUNT,
            ),
        )
    with pytest.raises(LedgerConflict):
        record_nested_broker_observation(connection, _oco_observation(parent, digest))
    _record_oco_children(connection, parent, digest)
    record_nested_broker_observation(connection, _oco_observation(parent, digest))
    with pytest.raises(LedgerConflict):
        record_close_reservation(
            connection,
            CloseReservation(
                reservation_id="reserve_mismatch1",
                parent_intent_id=parent.intent_id,  # type: ignore[attr-defined]
                quantity=Decimal("2"),
                coverage_group="brkparent001",
                coverage_verified=True,
                broker_order_id="brkother001",
                account_binding=ACCOUNT,
            ),
        )


def test_unrelated_and_stale_terminal_observations_are_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _accept(monkeypatch)
    connection = Connection()
    parent, digest = _admit_parent(connection)
    reservation = CloseReservation(
        reservation_id="reserve_stop_010",
        parent_intent_id=parent.intent_id,  # type: ignore[attr-defined]
        quantity=Decimal("2"),
        coverage_group="",
        coverage_verified=False,
        broker_order_id="brkstop010",
        account_binding=ACCOUNT,
    )
    record_close_reservation(connection, reservation)
    with pytest.raises(LedgerConflict):
        record_broker_child_terminal_observation(
            connection,
            BrokerChildTerminalObservation(
                observation_id="observe_unrelated1",
                parent_intent_id=parent.intent_id,  # type: ignore[attr-defined]
                parent_digest=digest,
                reservation_id=reservation.reservation_id,
                broker_order_id="brkother010",
                parent_broker_order_id="brkparent001",
                broker_status="canceled",
                observed_at="2026-12-30T15:04:00Z",
                account_binding=ACCOUNT,
                environment="alpaca_paper",
                symbol="AAPL",
                instrument_id="instrument_equity",
                side="SELL",
                quantity=Decimal("2"),
                provenance="DISPOSABLE_TEST_OBSERVATION",
            ),
        )
    record_child_broker_observation(
        connection,
        _child(
            parent,
            digest,
            broker_order_id="brkstop010",
            client_order_id="client_stop_010",
            status="canceled",
            observation_id="observe_chd_010",
        ),
    )
    record_broker_child_terminal_observation(
        connection,
        _terminal(
            reservation,
            observation_id="observe_cancel_new",
            broker_status="canceled",
            parent_digest=digest,
        ),
    )
    with pytest.raises(LedgerConflict):
        record_broker_child_terminal_observation(
            connection,
            BrokerChildTerminalObservation(
                observation_id="observe_cancel_old",
                parent_intent_id=reservation.parent_intent_id,
                parent_digest=digest,
                reservation_id=reservation.reservation_id,
                broker_order_id=reservation.broker_order_id,
                parent_broker_order_id="brkparent001",
                broker_status="canceled",
                observed_at="2026-12-30T15:03:00Z",
                account_binding=ACCOUNT,
                environment="alpaca_paper",
                symbol="AAPL",
                instrument_id="instrument_equity",
                side="SELL",
                quantity=Decimal("2"),
                provenance="DISPOSABLE_TEST_OBSERVATION",
            ),
        )
    recover_close_capacity(connection, parent.intent_id, digest)  # type: ignore[attr-defined]


def test_isolated_option_a_close_when_both_ceilings_exhausted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _accept(monkeypatch)
    connection = Connection()
    parent = None
    digest = ""
    for serial in range(1, 9):
        intent = paper(
            intent_id=f"intent_both_{serial:03d}",
            decision_id=f"decision_both_{serial:03d}",
            client_order_id=f"client_both_{serial:03d}",
            correlation_id=f"corr_both_{serial:03d}",
            daily_risk_id="risk_both_000001" if serial <= 3 else f"risk_both_{serial:06d}",
        )
        stored = record_paper_intent(
            connection,
            intent,
            event_id=f"event_both_{serial:03d}",
            admission_ceiling=3,
            campaign_ceiling=8,
        )
        if serial == 1:
            parent = intent
            digest = stored.digest
            record_paper_outcome(
                connection,
                intent.intent_id,
                "FILL",
                event_id="event_both_fill",
                fill_quantity=Decimal("1"),
                broker_order_id="brkparent001",
                broker_status="filled",
                observed_at="2026-12-30T15:00:00Z",
            )
    assert parent is not None
    close = record_verified_close_intent(
        connection,
        _request(parent, digest, _close_intent(quantity="1"), filled_quantity=Decimal("1")),
        event_id="event_both_close",
    )
    assert close.inserted is True
    view = recover_close_capacity(connection, parent.intent_id, digest)  # type: ignore[attr-defined]
    assert view.new_exposure_daily == 3
    assert view.new_exposure_campaign == 8
    with pytest.raises(LedgerConflict):
        record_paper_intent(
            connection,
            paper(
                intent_id="intent_both_sell",
                decision_id="decision_both_sell",
                client_order_id="client_both_sell",
                correlation_id="corr_both_sell",
                side="SELL",
                daily_risk_id="risk_both_000009",
            ),
            event_id="event_both_sell",
            admission_ceiling=3,
            campaign_ceiling=8,
        )


def test_forged_caller_observations_cannot_prove_coverage_or_release(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "swingtrade.execution_ledger_paper_close.CLOSE_CAPACITY_POLICY_ACCEPTED",
        True,
    )
    monkeypatch.setattr(
        "swingtrade.execution_ledger_paper_close.CLOSE_CAPACITY_DISPOSABLE_TEST_CONTEXT",
        True,
    )
    monkeypatch.setattr(
        "swingtrade.execution_ledger_paper_close.close_capacity_authenticated_producer",
        lambda: True,
    )
    connection = Connection()
    parent, digest = _admit_parent(connection)
    forged_nested = _oco_observation(
        parent,
        digest,
        children=("brkfakechild1", "brkfakechild2"),
    )
    with pytest.raises(LedgerConflict):
        record_nested_broker_observation(connection, forged_nested)
    reservation = CloseReservation(
        reservation_id="reserve_fraud_01",
        parent_intent_id=parent.intent_id,  # type: ignore[attr-defined]
        quantity=Decimal("2"),
        coverage_group="",
        coverage_verified=False,
        broker_order_id="brkfakechild1",
        account_binding=ACCOUNT,
    )
    record_close_reservation(connection, reservation)
    with pytest.raises(LedgerConflict):
        record_broker_child_terminal_observation(
            connection,
            BrokerChildTerminalObservation(
                observation_id="observe_fraud_t1",
                parent_intent_id=parent.intent_id,  # type: ignore[attr-defined]
                parent_digest=digest,
                reservation_id=reservation.reservation_id,
                broker_order_id=reservation.broker_order_id,
                parent_broker_order_id="brkparent001",
                broker_status="canceled",
                observed_at="2026-12-30T15:04:00Z",
                account_binding=ACCOUNT,
                environment="alpaca_paper",
                symbol="AAPL",
                instrument_id="instrument_equity",
                side="SELL",
                quantity=Decimal("2"),
                provenance="BROKER_OBSERVATION",
            ),
        )
    with pytest.raises(LedgerConflict):
        release_close_reservation(
            connection,
            reservation,
            broker_status="canceled",
            observation_id="observe_fraud_t1",
        )
    view = recover_close_capacity(connection, parent.intent_id, digest)  # type: ignore[attr-defined]
    assert view.reserved_quantity == "2"


def test_disposable_provenance_is_rejected_outside_test_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "swingtrade.execution_ledger_paper_close.CLOSE_CAPACITY_POLICY_ACCEPTED",
        True,
    )
    connection = Connection()
    parent, digest = _admit_parent(connection)
    with pytest.raises(LedgerRejected):
        record_child_broker_observation(
            connection,
            _child(
                parent,
                digest,
                broker_order_id="brkstop001",
                client_order_id="client_stop_001",
            ),
        )


def test_late_fill_after_cancel_freezes_close_capacity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _accept(monkeypatch)
    connection = Connection()
    parent, digest = _admit_parent(connection)
    record_child_broker_observation(
        connection,
        _child(
            parent,
            digest,
            broker_order_id="brkstop001",
            client_order_id="client_stop_001",
            status="canceled",
            fill="1",
            observation_id="observe_chd_can",
        ),
    )
    connection.commit()
    with pytest.raises(LedgerConflict):
        record_child_broker_observation(
            connection,
            _child(
                parent,
                digest,
                broker_order_id="brkstop001",
                client_order_id="client_stop_001",
                status="filled",
                fill="2",
                observed_at="2026-12-30T15:06:00Z",
                observation_id="observe_chd_late",
            ),
        )
    connection.rollback()
    with pytest.raises(LedgerConflict):
        record_verified_close_intent(
            connection,
            _request(parent, digest, _close_intent()),
            event_id="event_frozen_close",
        )


def test_fixture_parser_binds_nested_children_before_reservation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from swingtrade.alpaca_paper_broker_serialize import inspect_child_orders

    _accept(monkeypatch)
    connection = Connection()
    parent, digest = _admit_parent(connection)
    payload = {
        "id": "brkparent001",
        "order_class": "oco",
        "status": "filled",
        "legs": [
            {
                "id": "brkstop001",
                "client_order_id": "client_stop_001",
                "type": "stop",
                "status": "new",
            },
            {
                "id": "brktarget01",
                "client_order_id": "client_tgt_0001",
                "type": "limit",
                "status": "new",
            },
        ],
    }
    children = inspect_child_orders(payload, parent_filled=True)
    assert tuple(child.broker_order_id for child in children) == ("brkstop001", "brktarget01")
    _record_oco_children(connection, parent, digest)
    record_nested_broker_observation(connection, _oco_observation(parent, digest))
    record_close_reservation(
        connection,
        CloseReservation(
            reservation_id="reserve_parse_01",
            parent_intent_id=parent.intent_id,  # type: ignore[attr-defined]
            quantity=Decimal("2"),
            coverage_group="brkparent001",
            coverage_verified=True,
            broker_order_id=children[0].broker_order_id,
            account_binding=ACCOUNT,
        ),
    )
    view = recover_close_capacity(connection, parent.intent_id, digest)  # type: ignore[attr-defined]
    assert view.reserved_quantity == "2"
    assert view.authorizes_submission is False


def test_live_environment_close_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    _accept(monkeypatch)
    connection = Connection()
    parent, digest = _admit_parent(connection)
    live = paper(
        intent_id="intent_close_live",
        decision_id="decision_close_live",
        client_order_id="client_close_live",
        correlation_id="corr_close_live",
        side="SELL",
        environment="LIVE",
        limit_price=None,
        order_type="market",
        quantity=Decimal("2"),
    )
    with pytest.raises(LedgerRejected):
        record_verified_close_intent(
            connection,
            _request(parent, digest, live),
            event_id="event_close_live",
        )


def test_operational_child_receipt_requires_authenticated_producer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "swingtrade.execution_ledger_paper_close.CLOSE_CAPACITY_POLICY_ACCEPTED",
        True,
    )
    connection = Connection()
    parent, digest = _admit_parent(connection)
    observation = ChildBrokerObservation(
        observation_id="observe_prod_001",
        parent_intent_id=parent.intent_id,  # type: ignore[attr-defined]
        parent_digest=digest,
        account_binding=ACCOUNT,
        environment="alpaca_paper",
        symbol="AAPL",
        instrument_id="instrument_equity",
        parent_broker_order_id="brkparent001",
        broker_order_id="brkstop001",
        client_order_id="client_stop_001",
        side="SELL",
        quantity=Decimal("2"),
        fill_quantity=Decimal("0"),
        broker_status="new",
        observed_at="2026-12-30T15:01:00Z",
        provenance="BROKER_OBSERVATION",
    )
    with pytest.raises(LedgerRejected):
        record_child_broker_observation(connection, observation)
    from swingtrade.execution_ledger_paper_close import authenticated_close_capacity_producer

    with authenticated_close_capacity_producer():
        stored = record_child_broker_observation(connection, observation)
    assert stored.broker_order_id == "brkstop001"


def test_same_timestamp_status_regression_is_conflict(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _accept(monkeypatch)
    connection = Connection()
    parent, digest = _admit_parent(connection)
    record_child_broker_observation(
        connection,
        _child(
            parent,
            digest,
            broker_order_id="brkstop001",
            client_order_id="client_stop_001",
            status="partially_filled",
            fill="1",
            observation_id="observe_chd_part",
        ),
    )
    with pytest.raises(LedgerConflict):
        record_child_broker_observation(
            connection,
            _child(
                parent,
                digest,
                broker_order_id="brkstop001",
                client_order_id="client_stop_001",
                status="new",
                fill="1",
                observation_id="observe_chd_back",
            ),
        )


def test_lane2_inspect_child_orders_producer_fixture(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from swingtrade.alpaca_paper_broker_serialize import inspect_child_orders
    from swingtrade.execution_ledger_paper_close import authenticated_close_capacity_producer

    monkeypatch.setattr(
        "swingtrade.execution_ledger_paper_close.CLOSE_CAPACITY_POLICY_ACCEPTED",
        True,
    )
    connection = Connection()
    parent, digest = _admit_parent(connection)
    payload = {
        "id": "brkparent001",
        "status": "filled",
        "legs": [
            {
                "id": "brkstop001",
                "client_order_id": "client_stop_001",
                "type": "stop",
                "status": "new",
            }
        ],
    }
    views = inspect_child_orders(payload, parent_filled=True)
    observation = ChildBrokerObservation(
        observation_id="observe_l2fx_001",
        parent_intent_id=parent.intent_id,  # type: ignore[attr-defined]
        parent_digest=digest,
        account_binding=ACCOUNT,
        environment="alpaca_paper",
        symbol="AAPL",
        instrument_id="instrument_equity",
        parent_broker_order_id="brkparent001",
        broker_order_id=views[0].broker_order_id,
        client_order_id=views[0].client_order_id,
        side="SELL",
        quantity=Decimal("2"),
        fill_quantity=Decimal("0"),
        broker_status=views[0].status,
        observed_at="2026-12-30T15:01:00Z",
        provenance="BROKER_OBSERVATION",
    )
    with pytest.raises(LedgerRejected):
        record_child_broker_observation(connection, observation)
    with authenticated_close_capacity_producer():
        record_child_broker_observation(connection, observation)


def test_adjusted_sibling_quantity_and_replacement_fail_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _accept(monkeypatch)
    connection = Connection()
    parent, digest = _admit_parent(connection)

    def child(
        oid: str, bid: str, cid: str, qty: str, fill: str, status: str, stamp: str
    ) -> ChildBrokerObservation:
        return ChildBrokerObservation(
            observation_id=oid,
            parent_intent_id=parent.intent_id,  # type: ignore[attr-defined]
            parent_digest=digest,
            account_binding=ACCOUNT,
            environment="alpaca_paper",
            symbol="AAPL",
            instrument_id="instrument_equity",
            parent_broker_order_id="brkparent001",
            broker_order_id=bid,
            client_order_id=cid,
            side="SELL",
            quantity=Decimal(qty),
            fill_quantity=Decimal(fill),
            broker_status=status,
            observed_at=stamp,
            provenance="DISPOSABLE_TEST_OBSERVATION",
        )

    record_child_broker_observation(
        connection,
        child(
            "observe_t001",
            "brktgt001",
            "client_tgt_001",
            "2",
            "0",
            "new",
            "2026-12-30T15:01:00Z",
        ),
    )
    record_child_broker_observation(
        connection,
        child(
            "observe_s001",
            "brkstp001",
            "client_stp_001",
            "2",
            "0",
            "new",
            "2026-12-30T15:01:00Z",
        ),
    )
    with pytest.raises(LedgerConflict):
        record_child_broker_observation(
            connection,
            child(
                "observe_s002",
                "brkstp001",
                "client_stp_001",
                "1",
                "0",
                "new",
                "2026-12-30T15:01:30Z",
            ),
        )
    record_child_broker_observation(
        connection,
        child(
            "observe_t002",
            "brktgt001",
            "client_tgt_001",
            "2",
            "1",
            "partially_filled",
            "2026-12-30T15:02:00Z",
        ),
    )
    record_child_broker_observation(
        connection,
        child(
            "observe_s003",
            "brkstp001",
            "client_stp_001",
            "1",
            "0",
            "new",
            "2026-12-30T15:02:30Z",
        ),
    )
    record_nested_broker_observation(
        connection,
        NestedBrokerObservation(
            observation_id="observe_n001",
            parent_intent_id=parent.intent_id,  # type: ignore[attr-defined]
            parent_digest=digest,
            account_binding=ACCOUNT,
            environment="alpaca_paper",
            symbol="AAPL",
            instrument_id="instrument_equity",
            parent_side="BUY",
            child_side="SELL",
            quantity=Decimal("2"),
            parent_broker_order_id="brkparent001",
            parent_broker_status="filled",
            parent_observed_at="2026-12-30T15:00:00Z",
            order_class="oco",
            coverage_group="brkparent001",
            child_broker_order_ids=("brktgt001", "brkstp001"),
            child_client_order_ids=("client_tgt_001", "client_stp_001"),
            observed_at="2026-12-30T15:03:00Z",
            provenance="DISPOSABLE_TEST_OBSERVATION",
        ),
    )
    with pytest.raises(LedgerConflict):
        record_child_broker_observation(
            connection,
            child(
                "observe_r001",
                "brkrepl001",
                "client_rpl_001",
                "1",
                "0",
                "new",
                "2026-12-30T15:03:30Z",
            ),
        )


def _bracket_observation(
    parent: object,
    digest: str,
    *,
    serial: int = 1,
    coverage_group: str = "",
    children: tuple[str, str] = ("brkstop001", "brktarget01"),
    quantity: str = "2",
    account_binding: str = ACCOUNT,
) -> NestedBrokerObservation:
    parent_broker = f"brkparent{serial:03d}"
    return NestedBrokerObservation(
        observation_id=f"observe_brk_{serial:03d}",
        parent_intent_id=parent.intent_id,  # type: ignore[attr-defined]
        parent_digest=digest,
        account_binding=account_binding,
        environment="alpaca_paper",
        symbol="AAPL",
        instrument_id="instrument_equity",
        parent_side="BUY",
        child_side="SELL",
        quantity=Decimal(quantity),
        parent_broker_order_id=parent_broker,
        parent_broker_status="filled",
        parent_observed_at="2026-12-30T15:00:00Z",
        order_class="bracket",
        coverage_group=coverage_group,
        child_broker_order_ids=children,
        child_client_order_ids=(f"client_stop_{serial:03d}", f"client_tgt_{serial:04d}"),
        observed_at="2026-12-30T15:02:00Z",
        provenance="DISPOSABLE_TEST_OBSERVATION",
    )


def test_native_bracket_siblings_share_covered_position(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _accept(monkeypatch)
    connection = Connection()
    parent, digest = _admit_parent(connection)
    _record_oco_children(connection, parent, digest)
    record_nested_broker_observation(connection, _bracket_observation(parent, digest))
    record_close_reservation(
        connection,
        CloseReservation(
            reservation_id="reserve_brk_stop",
            parent_intent_id=parent.intent_id,  # type: ignore[attr-defined]
            quantity=Decimal("2"),
            coverage_group="brkparent001",
            coverage_verified=True,
            broker_order_id="brkstop001",
            account_binding=ACCOUNT,
        ),
    )
    record_close_reservation(
        connection,
        CloseReservation(
            reservation_id="reserve_brk_tgt1",
            parent_intent_id=parent.intent_id,  # type: ignore[attr-defined]
            quantity=Decimal("2"),
            coverage_group="brkparent001",
            coverage_verified=True,
            broker_order_id="brktarget01",
            account_binding=ACCOUNT,
        ),
    )
    view = recover_close_capacity(connection, parent.intent_id, digest)  # type: ignore[attr-defined]
    assert view.reserved_quantity == "2"
    assert view.remaining_close_quantity == "0"


def test_unverified_forged_or_mismatched_bracket_siblings_are_denied(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _accept(monkeypatch)
    connection = Connection()
    parent, digest = _admit_parent(connection)
    _record_oco_children(connection, parent, digest)
    with pytest.raises(LedgerRejected):
        record_nested_broker_observation(
            connection,
            _bracket_observation(parent, digest, coverage_group="brkparent001"),
        )
    record_nested_broker_observation(connection, _bracket_observation(parent, digest))
    with pytest.raises(LedgerConflict):
        record_close_reservation(
            connection,
            CloseReservation(
                reservation_id="reserve_unverified",
                parent_intent_id=parent.intent_id,  # type: ignore[attr-defined]
                quantity=Decimal("2"),
                coverage_group="brkparent001",
                coverage_verified=False,
                broker_order_id="brkstop001",
                account_binding=ACCOUNT,
            ),
        )
    with pytest.raises(LedgerConflict):
        record_close_reservation(
            connection,
            CloseReservation(
                reservation_id="reserve_mismatch1",
                parent_intent_id=parent.intent_id,  # type: ignore[attr-defined]
                quantity=Decimal("2"),
                coverage_group="brkother001",
                coverage_verified=True,
                broker_order_id="brkstop001",
                account_binding=ACCOUNT,
            ),
        )
    with pytest.raises(LedgerConflict):
        record_close_reservation(
            connection,
            CloseReservation(
                reservation_id="reserve_wrongacct",
                parent_intent_id=parent.intent_id,  # type: ignore[attr-defined]
                quantity=Decimal("2"),
                coverage_group="brkparent001",
                coverage_verified=True,
                broker_order_id="brkstop001",
                account_binding="c" * 64,
            ),
        )
    record_close_reservation(
        connection,
        CloseReservation(
            reservation_id="reserve_indep_001",
            parent_intent_id=parent.intent_id,  # type: ignore[attr-defined]
            quantity=Decimal("2"),
            coverage_group="",
            coverage_verified=False,
            broker_order_id="brkindep001",
            account_binding=ACCOUNT,
        ),
    )
    with pytest.raises(LedgerConflict):
        record_close_reservation(
            connection,
            CloseReservation(
                reservation_id="reserve_indep_002",
                parent_intent_id=parent.intent_id,  # type: ignore[attr-defined]
                quantity=Decimal("2"),
                coverage_group="",
                coverage_verified=False,
                broker_order_id="brkindep002",
                account_binding=ACCOUNT,
            ),
        )
    view = recover_close_capacity(connection, parent.intent_id, digest)  # type: ignore[attr-defined]
    assert view.reserved_quantity == "2"


def test_bracket_partial_fill_and_flat_block_further_close(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _accept(monkeypatch)
    connection = Connection()
    parent, digest = _admit_parent(connection)
    _record_oco_children(connection, parent, digest)
    record_nested_broker_observation(connection, _bracket_observation(parent, digest))
    record_close_reservation(
        connection,
        CloseReservation(
            reservation_id="reserve_part_stop",
            parent_intent_id=parent.intent_id,  # type: ignore[attr-defined]
            quantity=Decimal("2"),
            coverage_group="brkparent001",
            coverage_verified=True,
            broker_order_id="brkstop001",
            account_binding=ACCOUNT,
        ),
    )
    record_close_reservation(
        connection,
        CloseReservation(
            reservation_id="reserve_part_tgt1",
            parent_intent_id=parent.intent_id,  # type: ignore[attr-defined]
            quantity=Decimal("2"),
            coverage_group="brkparent001",
            coverage_verified=True,
            broker_order_id="brktarget01",
            account_binding=ACCOUNT,
        ),
    )
    record_child_broker_observation(
        connection,
        _child(
            parent,
            digest,
            broker_order_id="brktarget01",
            client_order_id="client_tgt_0001",
            status="partially_filled",
            fill="1",
            observed_at="2026-12-30T15:03:00Z",
            observation_id="observe_tgt_part",
        ),
    )
    record_child_broker_observation(
        connection,
        _child(
            parent,
            digest,
            broker_order_id="brkstop001",
            client_order_id="client_stop_001",
            quantity="1",
            observed_at="2026-12-30T15:03:30Z",
            observation_id="observe_stp_adj1",
        ),
    )
    partial = recover_close_capacity(connection, parent.intent_id, digest)  # type: ignore[attr-defined]
    assert partial.reserved_quantity == "2"
    assert partial.remaining_close_quantity == "0"
    with pytest.raises(LedgerConflict):
        record_verified_close_intent(
            connection,
            _request(
                parent,
                digest,
                _close_intent(serial=3, quantity="2"),
                reserved_close_quantity=Decimal("2"),
                open_position_quantity=Decimal("1"),
                outstanding_broker_child_ids=("brkstop001", "brktarget01"),
            ),
            event_id="event_close_partial",
        )
    record_child_broker_observation(
        connection,
        _child(
            parent,
            digest,
            broker_order_id="brktarget01",
            client_order_id="client_tgt_0001",
            status="filled",
            fill="2",
            observed_at="2026-12-30T15:04:00Z",
            observation_id="observe_tgt_fill",
        ),
    )
    record_child_broker_observation(
        connection,
        _child(
            parent,
            digest,
            broker_order_id="brkstop001",
            client_order_id="client_stop_001",
            status="canceled",
            quantity="1",
            observed_at="2026-12-30T15:04:30Z",
            observation_id="observe_stp_can1",
        ),
    )
    flat = recover_close_capacity(connection, parent.intent_id, digest)  # type: ignore[attr-defined]
    assert flat.remaining_close_quantity == "0"
    with pytest.raises(LedgerConflict):
        record_verified_close_intent(
            connection,
            _request(
                parent,
                digest,
                _close_intent(serial=4, quantity="1"),
                reserved_close_quantity=Decimal("2"),
                open_position_quantity=Decimal("0"),
                outstanding_broker_child_ids=("brkstop001", "brktarget01"),
            ),
            event_id="event_close_flat",
        )
