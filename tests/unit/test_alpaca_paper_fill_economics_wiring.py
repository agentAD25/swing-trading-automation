"""Fill-economics identity binding and default-denied verified-close wiring."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import pytest

from swingtrade.alpaca_paper_fill_economics import observation_from_authenticated_broker
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import identities, require_prerequisites
from swingtrade.alpaca_paper_verified_close import (
    VERIFIED_CLOSE_RUNTIME_ENABLED,
    admit_verified_close,
    build_verified_close_request,
    release_verified_close_reservation,
    reserve_verified_close,
    verified_close_runtime_enabled,
)
from swingtrade.execution_ledger_paper_close import (
    CLOSE_CAPACITY_POLICY_ACCEPTED,
    CloseReservation,
    VerifiedCloseRequest,
)
from tests.unit.test_alpaca_paper_close_only_sell import _close_order, _context
from tests.unit.test_alpaca_paper_lifecycle import (
    _NOW,
    MemoryLedger,
    _observed,
    _order,
    _run,
    _session,
)
from tests.unit.test_execution_ledger_paper import paper


def test_verified_close_runtime_stays_default_denied() -> None:
    assert VERIFIED_CLOSE_RUNTIME_ENABLED is False
    assert CLOSE_CAPACITY_POLICY_ACCEPTED is False
    assert verified_close_runtime_enabled() is False


def test_missing_average_stays_unknown() -> None:
    order = _order()
    intent, _identity, broker_id = identities(order, observed_at=_NOW)
    payload = observation_from_authenticated_broker(
        order=order,
        intent=intent,
        digest="a" * 64,
        observation=SimpleNamespace(
            client_order_id=broker_id,
            broker_order_id="paper-econ-1",
            status="filled",
            symbol="AAPL",
            side="buy",
            qty=Decimal("1"),
            filled_qty=Decimal("1"),
            filled_avg_price=None,
            observed_at=_NOW,
        ),
        broker_client_order_id=broker_id,
        observed_at=_NOW,
    )
    assert payload is not None
    assert payload.filled_avg_price is None
    assert payload.client_order_id == intent.client_order_id
    assert payload.client_order_id != broker_id
    assert payload.provenance == "BROKER_OBSERVATION"
    assert payload.account_binding == intent.account_binding


def test_broker_lane2_identity_mismatch_fails_closed() -> None:
    order = _order()
    intent, _identity, broker_id = identities(order, observed_at=_NOW)
    with pytest.raises(GrantError) as caught:
        observation_from_authenticated_broker(
            order=order,
            intent=intent,
            digest="a" * 64,
            observation={
                "client_order_id": "lane2foreign0001",
                "id": "paper-econ-1",
                "status": "filled",
                "filled_qty": "1",
                "filled_avg_price": "338.10",
            },
            broker_client_order_id=broker_id,
        )
    assert caught.value.reason == "BROKER_IDENTITY_CONFLICT"


def test_zero_fill_is_not_persisted() -> None:
    order = _order()
    intent, _identity, broker_id = identities(order, observed_at=_NOW)
    payload = observation_from_authenticated_broker(
        order=order,
        intent=intent,
        digest="a" * 64,
        observation={
            "client_order_id": broker_id,
            "id": "paper-econ-1",
            "status": "accepted",
            "filled_qty": "0",
        },
        broker_client_order_id=broker_id,
        observed_at=_NOW,
    )
    assert payload is None


def test_close_only_sell_skips_new_exposure_exhaustion() -> None:
    require_prerequisites(
        _close_order(),
        _session(),
        _observed(position=Decimal("1"), day_count=3, campaign_count=8),
        now=_NOW,
        verified_close=True,
    )


def test_new_exposure_still_blocks_buy_when_limits_exhausted() -> None:
    with pytest.raises(GrantError) as caught:
        require_prerequisites(
            _order(),
            _session(),
            _observed(day_count=3),
            now=_NOW,
        )
    assert caught.value.reason == "RISK_LIMIT_EXHAUSTED"


def test_exhausted_close_only_sell_stays_default_denied() -> None:
    ledger = MemoryLedger()
    parent, _links = _run(ledger, order=_order(instruction_id="direct_aapl_replacement_01"))
    assert parent.reason == "ACKNOWLEDGED"
    with pytest.raises(GrantError) as caught:
        _run(
            ledger,
            order=_close_order(),
            observed=_observed(position=Decimal("1"), day_count=3, campaign_count=8),
            close_context=_context(),
        )
    assert caught.value.reason == "VERIFIED_CLOSE_RUNTIME_DENIED"


def test_verified_close_still_requires_inventory() -> None:
    with pytest.raises(GrantError) as caught:
        require_prerequisites(
            _close_order(),
            _session(),
            _observed(position=Decimal("0"), day_count=3),
            now=_NOW,
            verified_close=True,
        )
    assert caught.value.reason == "ZERO_AVAILABLE_LONG"


def test_admit_verified_close_is_default_denied() -> None:
    intent = paper(side="SELL", quantity=Decimal("1"), limit_price=None, order_type="market")
    request = VerifiedCloseRequest(
        intent=intent,
        parent_intent_id="intent_parent_001",
        parent_digest="b" * 64,
        parent_broker_order_id="brkparent001",
        filled_quantity=Decimal("1"),
        open_position_quantity=Decimal("1"),
        reserved_close_quantity=Decimal("0"),
        unresolved_exit_quantity=Decimal("0"),
        broker_identity="brkparent001",
        source_authorization="DISPOSABLE_TEST_CLOSE_AUTHORIZATION",
        coverage_verified=True,
        coverage_group="caller-claimed",
    )
    with pytest.raises(GrantError) as caught:
        admit_verified_close(object(), request, event_id="event_close_denied")
    assert caught.value.reason == "VERIFIED_CLOSE_RUNTIME_DENIED"


def test_caller_coverage_flag_is_not_nested_broker_proof() -> None:
    intent = paper(side="SELL", quantity=Decimal("1"), limit_price=None, order_type="market")
    built = build_verified_close_request(
        intent=intent,
        parent_intent_id="intent_parent_001",
        parent_digest="b" * 64,
        parent_broker_order_id="brkparent001",
        filled_quantity=Decimal("1"),
        open_position_quantity=Decimal("1"),
        reserved_close_quantity=Decimal("0"),
        unresolved_exit_quantity=Decimal("0"),
        broker_identity="brkparent001",
        source_authorization="DISPOSABLE_TEST_CLOSE_AUTHORIZATION",
        nested_broker_observation=None,
    )
    assert built.coverage_verified is False
    reservation = CloseReservation(
        reservation_id="reserve_close_001",
        parent_intent_id="intent_parent_001",
        quantity=Decimal("1"),
        coverage_group="caller-claimed",
        coverage_verified=True,
        broker_order_id="brkparent001",
        account_binding=intent.account_binding,
    )
    with pytest.raises(GrantError) as caught:
        reserve_verified_close(object(), reservation)
    assert caught.value.reason == "VERIFIED_CLOSE_RUNTIME_DENIED"


def test_cancellation_assertion_without_broker_evidence_is_refused() -> None:
    intent = paper(side="SELL", quantity=Decimal("1"), limit_price=None, order_type="market")
    reservation = CloseReservation(
        reservation_id="reserve_close_001",
        parent_intent_id="intent_parent_001",
        quantity=Decimal("1"),
        coverage_group="",
        coverage_verified=False,
        broker_order_id="brkparent001",
        account_binding=intent.account_binding,
    )
    with pytest.raises(GrantError) as caught:
        release_verified_close_reservation(
            object(),
            reservation,
            broker_status="canceled",
            observation_id="caller-observation",
            authenticated_observation=None,
        )
    assert caught.value.reason == "VERIFIED_CLOSE_RUNTIME_DENIED"


def test_nested_broker_legs_can_mint_coverage() -> None:
    intent = paper(side="SELL", quantity=Decimal("1"), limit_price=None, order_type="market")
    built = build_verified_close_request(
        intent=intent,
        parent_intent_id="intent_parent_001",
        parent_digest="b" * 64,
        parent_broker_order_id="brkparent001",
        filled_quantity=Decimal("1"),
        open_position_quantity=Decimal("1"),
        reserved_close_quantity=Decimal("0"),
        unresolved_exit_quantity=Decimal("0"),
        broker_identity="brkparent001",
        source_authorization="DISPOSABLE_TEST_CLOSE_AUTHORIZATION",
        nested_broker_observation={
            "id": "parentbroker1",
            "order_class": "bracket",
            "legs": [{"id": "childstop1"}, {"id": "childtake1"}],
        },
    )
    assert built.coverage_verified is True
    assert built.coverage_group == "parentbroker1"
    assert built.outstanding_broker_child_ids == ("childstop1", "childtake1")
