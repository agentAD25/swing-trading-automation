"""Injected persistence snapshots. No database connection is opened."""

from __future__ import annotations

from decimal import Decimal

import pytest

from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_persistence_consumer import (
    MISSING_DURABLE_CONTRACT,
    ConsumerDecision,
    PersistenceSnapshot,
    assess_snapshot,
)
from swingtrade.domain import ExecutionMode, OrderIntent, Side


def test_consumer_keeps_the_lane2_id_and_rejects_a_coi1_or_dispatch_key() -> None:
    decision = assess_snapshot(_intent("order0001"), PersistenceSnapshot())
    assert isinstance(decision, ConsumerDecision)
    assert decision.client_order_id == "lane2order0001"
    assert decision.reason == "COMMIT_UNCONFIRMED"
    assert decision.submit_permitted is False
    assert decision.durable_order_permitted is False
    with pytest.raises(GrantError) as dispatch:
        assess_snapshot(_intent("v1:dispatch:intent:digest"), PersistenceSnapshot())
    assert dispatch.value.reason == "CLIENT_ORDER_ID_REJECTED"
    with pytest.raises(GrantError) as mismatch:
        assess_snapshot(
            _intent("order0001"),
            PersistenceSnapshot(stored_client_order_id="coi1:paper:account:abc"),
        )
    assert mismatch.value.reason == "CLIENT_ORDER_MISMATCH"


def test_ambiguous_and_duplicate_snapshots_do_not_authorize_another_order() -> None:
    ambiguous = assess_snapshot(
        _intent("order0001"),
        PersistenceSnapshot(acknowledgement="AMBIGUOUS", committed=True),
    )
    duplicate = assess_snapshot(
        _intent("order0001"),
        PersistenceSnapshot(
            admitted=True, broker_order_id="broker1", committed=True, filled_qty="1"
        ),
    )
    ready = assess_snapshot(_intent("order0001"), PersistenceSnapshot(committed=True))
    assert ambiguous.reason == "RECONCILE_BEFORE_RESUBMIT"
    assert duplicate.reason == "DUPLICATE_SUBMISSION"
    assert ready.reason == "DURABILITY_UNAVAILABLE"
    assert all(item.submit_permitted is False for item in (ambiguous, duplicate, ready))
    assert "broker_order_id" in MISSING_DURABLE_CONTRACT
    assert "acknowledgement_evidence" in MISSING_DURABLE_CONTRACT
    assert "coi1" in MISSING_DURABLE_CONTRACT[0]


def _intent(key: str) -> OrderIntent:
    return OrderIntent(
        intent_id=f"intent-{key}",
        run_id="run0001",
        decision_id="decision0001",
        instrument_id="AAPL",
        side=Side.BUY,
        quantity=Decimal("1"),
        mode=ExecutionMode.DRY_RUN,
        idempotency_key=key,
    )
