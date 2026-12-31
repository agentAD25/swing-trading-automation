"""Executable Lane 4 consumer contract. Does not reimplement persistence."""

from __future__ import annotations

import inspect
from decimal import Decimal

from swingtrade.execution_ledger_paper_close import (
    CONTRACT_VERSION,
    BrokerChildTerminalObservation,
    ChildBrokerObservation,
    CloseReservation,
    NestedBrokerObservation,
    VerifiedCloseRequest,
    authenticated_close_capacity_producer,
    record_broker_child_terminal_observation,
    record_child_broker_observation,
    record_close_reservation,
    record_nested_broker_observation,
    record_verified_close_intent,
    recover_close_capacity,
    release_close_reservation,
    require_close_capacity_reconciled,
)
from swingtrade.execution_ledger_paper_economics import (
    CONTRACT_VERSION as ECONOMICS_CONTRACT,
)
from swingtrade.execution_ledger_paper_economics import (
    FillPriceObservation,
    record_fill_price_observation,
    recover_terminal_economics,
)


def test_frozen_contract_versions() -> None:
    assert CONTRACT_VERSION == "lane4.close_capacity.5"
    assert ECONOMICS_CONTRACT == "lane4.execution_economics.2"


def test_callable_signatures_are_stable() -> None:
    assert list(inspect.signature(authenticated_close_capacity_producer).parameters) == []
    assert list(inspect.signature(record_child_broker_observation).parameters) == [
        "connection",
        "observation",
    ]
    assert list(inspect.signature(record_nested_broker_observation).parameters) == [
        "connection",
        "observation",
    ]
    assert list(inspect.signature(record_broker_child_terminal_observation).parameters) == [
        "connection",
        "observation",
    ]
    assert list(inspect.signature(record_close_reservation).parameters) == [
        "connection",
        "reservation",
    ]
    release = inspect.signature(release_close_reservation)
    assert list(release.parameters) == [
        "connection",
        "reservation",
        "broker_status",
        "observation_id",
    ]
    assert release.parameters["broker_status"].kind is inspect.Parameter.KEYWORD_ONLY
    verified = inspect.signature(record_verified_close_intent)
    assert list(verified.parameters) == ["connection", "request", "event_id"]
    assert verified.parameters["event_id"].kind is inspect.Parameter.KEYWORD_ONLY
    assert list(inspect.signature(recover_close_capacity).parameters) == [
        "connection",
        "parent_intent_id",
        "parent_digest",
    ]
    assert list(inspect.signature(require_close_capacity_reconciled).parameters) == [
        "connection",
        "parent_intent_id",
        "parent_digest",
    ]
    assert list(inspect.signature(record_fill_price_observation).parameters) == [
        "connection",
        "observation",
    ]
    assert list(inspect.signature(recover_terminal_economics).parameters) == [
        "connection",
        "intent_id",
        "digest",
    ]


def test_input_dataclasses_expose_required_fields() -> None:
    child = ChildBrokerObservation(
        observation_id="observe_child_01",
        parent_intent_id="intent_parent_01",
        parent_digest="a" * 64,
        account_binding="b" * 64,
        environment="alpaca_paper",
        symbol="AAPL",
        instrument_id="instrument_equity",
        parent_broker_order_id="brkparent1",
        broker_order_id="brkchild01",
        client_order_id="client_child_01",
        side="SELL",
        quantity=Decimal("1"),
        fill_quantity=Decimal("0"),
        broker_status="new",
        observed_at="2026-12-30T16:01:00Z",
        provenance="BROKER_OBSERVATION",
    )
    nested = NestedBrokerObservation(
        observation_id="observe_nested_1",
        parent_intent_id="intent_parent_01",
        parent_digest="a" * 64,
        account_binding="b" * 64,
        environment="alpaca_paper",
        symbol="AAPL",
        instrument_id="instrument_equity",
        parent_side="BUY",
        child_side="SELL",
        quantity=Decimal("1"),
        parent_broker_order_id="brkparent1",
        parent_broker_status="filled",
        parent_observed_at="2026-12-30T16:00:00Z",
        order_class="oco",
        coverage_group="brkparent1",
        child_broker_order_ids=("brkchild01", "brkchild02"),
        child_client_order_ids=("client_child_01", "client_child_02"),
        observed_at="2026-12-30T16:01:00Z",
        provenance="BROKER_OBSERVATION",
    )
    terminal = BrokerChildTerminalObservation(
        observation_id="observe_term_001",
        parent_intent_id="intent_parent_01",
        parent_digest="a" * 64,
        reservation_id="reserve_0001",
        broker_order_id="brkchild01",
        parent_broker_order_id="brkparent1",
        broker_status="canceled",
        observed_at="2026-12-30T16:04:00Z",
        account_binding="b" * 64,
        environment="alpaca_paper",
        symbol="AAPL",
        instrument_id="instrument_equity",
        side="SELL",
        quantity=Decimal("1"),
        provenance="BROKER_OBSERVATION",
    )
    reservation = CloseReservation(
        reservation_id="reserve_0001",
        parent_intent_id="intent_parent_01",
        quantity=Decimal("1"),
        coverage_group="brkparent1",
        coverage_verified=False,
        broker_order_id="brkchild01",
        account_binding="b" * 64,
    )
    fill = FillPriceObservation(
        intent_id="intent_parent_01",
        digest="a" * 64,
        broker_order_id="brkparent1",
        client_order_id="client_parent_01",
        role="ENTRY",
        side="BUY",
        quantity=Decimal("1"),
        order_type="market",
        cumulative_fill_quantity=Decimal("1"),
        filled_avg_price=Decimal("10.25"),
        observed_at="2026-12-30T16:00:00Z",
        broker_status="filled",
        account_binding="b" * 64,
    )
    assert child.provenance == "BROKER_OBSERVATION"
    assert nested.order_class == "oco"
    assert terminal.frozen_fill_quantity == Decimal("0")
    assert reservation.coverage_verified is False
    assert fill.observation_kind == "CUMULATIVE_AVERAGE"
    assert fill.individual_fill_price is None
    assert "intent" in VerifiedCloseRequest.__dataclass_fields__
