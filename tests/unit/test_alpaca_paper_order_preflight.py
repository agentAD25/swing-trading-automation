"""Offline inventory, preflight, and restart checks. No broker call is made."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from swingtrade.alpaca_paper_broker_read import BrokerReadError
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_observations import (
    parse_asset,
    parse_clock,
    parse_orders,
    parse_positions,
)
from swingtrade.alpaca_paper_order_preflight import (
    OWNERSHIP_EVIDENCE_UNAVAILABLE,
    PreflightDecision,
    campaign_order_confirmed,
    diagnose_order,
)
from swingtrade.alpaca_paper_order_sim import (
    OrderLifecycleResult,
    ScriptedOrderTransport,
    mutation_allowed,
    observe_scripted,
    reconcile_scripted,
)
from swingtrade.alpaca_paper_persistence_consumer import (
    MISSING_DURABLE_CONTRACT,
    PersistenceSnapshot,
    assess_snapshot,
)
from swingtrade.domain import ExecutionMode, OrderIntent, Side

NOW = datetime(2026, 12, 8, 15, 0, tzinfo=UTC)
SESSION = "session-0001"
CAMPAIGN = "campaign-0001"
ACCOUNT = "account-ref"
_UNSET = object()


def test_naive_clock_is_rejected() -> None:
    with pytest.raises(BrokerReadError) as caught:
        parse_clock(
            {"timestamp": "2026-12-08T15:00:00", "is_open": True},
            observed_at=NOW,
            session_id=SESSION,
            campaign_id=CAMPAIGN,
            account_id=ACCOUNT,
        )
    assert caught.value.reason == "CLOCK_UNCONFIRMED"
    assert "2026-12-08" not in repr(caught.value)


def test_closed_market_and_stale_clock_refuse_preflight() -> None:
    assert _diagnose(_ready(open_market=False)).reason == "MARKET_CLOSED"
    clock, asset, orders, positions = _ready()
    decision = diagnose_order(
        _intent(),
        clock=clock,
        asset=asset,
        orders=orders,
        positions=positions,
        persistence=_committed(),
        session_id=SESSION,
        now=NOW + timedelta(minutes=3),
        notional=Decimal("180"),
        limit_price=Decimal("180"),
        day_count=0,
        campaign_count=0,
        campaign_id=CAMPAIGN,
        account_id=ACCOUNT,
    )
    assert decision.reason == "STALE_CLOCK"
    assert decision.submit_permitted is False
    assert decision.safe_to_retry is False


def test_empty_orders_are_distinct_from_an_open_order() -> None:
    assert _diagnose(_ready()).reason == "DURABILITY_UNAVAILABLE"
    parts = _ready()
    parts[2] = parse_orders(
        [_order("new", "0")],
        observed_at=NOW,
        session_id=SESSION,
        campaign_id=CAMPAIGN,
        account_id=ACCOUNT,
    )
    assert parts[2].historical_fills_included is False
    assert parts[2].orders[0].client_id_recognized is True
    assert parts[2].orders[0].campaign_owned is False
    assert _diagnose(parts).reason == "OWNERSHIP_UNCONFIRMED"


def test_unexpected_client_order_and_position_fail_closed() -> None:
    parts = _ready()
    parts[2] = parse_orders(
        [
            {
                "id": "broker-9",
                "client_order_id": "other-order",
                "symbol": "AAPL",
                "status": "new",
                "qty": "1",
                "filled_qty": "0",
            }
        ],
        observed_at=NOW,
        session_id=SESSION,
        campaign_id=CAMPAIGN,
        account_id=ACCOUNT,
    )
    assert _diagnose(parts).reason == "OPEN_ORDERS_UNCONFIRMED"
    parts = _ready()
    parts[3] = parse_positions(
        [{"symbol": "MSFT", "qty": "1"}],
        observed_at=NOW,
        session_id=SESSION,
        campaign_id=CAMPAIGN,
        account_id=ACCOUNT,
    )
    decision = _diagnose(parts)
    assert decision.reason == "INVENTORY_UNCONFIRMED"
    assert "MSFT" not in repr(decision)


def test_a_different_session_cannot_reuse_the_observation() -> None:
    clock, asset, orders, positions = _ready()
    decision = diagnose_order(
        _intent(),
        clock=clock,
        asset=asset,
        orders=orders,
        positions=positions,
        persistence=_committed(),
        session_id="session-0002",
        now=NOW,
        notional=Decimal("180"),
        limit_price=Decimal("180"),
        day_count=0,
        campaign_count=0,
        campaign_id=CAMPAIGN,
        account_id=ACCOUNT,
    )
    assert decision.reason == "SESSION_MISMATCH"


def test_partial_and_complete_fills_change_the_campaign_position() -> None:
    partial = _ready()
    partial[2] = parse_orders(
        [_order("partially_filled", "0.4")],
        observed_at=NOW,
        session_id=SESSION,
        campaign_id=CAMPAIGN,
        account_id=ACCOUNT,
    )
    partial[3] = parse_positions(
        [{"symbol": "AAPL", "qty": "0.4"}],
        observed_at=NOW,
        session_id=SESSION,
        campaign_id=CAMPAIGN,
        account_id=ACCOUNT,
    )
    assert partial[3].qty == Decimal("0.4")
    assert partial[3].flat is False
    assert partial[2].orders[0].open_order is True
    assert partial[2].orders[0].filled_qty == Decimal("0.4")
    assert partial[2].orders[0].campaign_owned is False
    assert _diagnose(partial).reason == "OWNERSHIP_UNCONFIRMED"
    complete = _ready()
    complete[2] = parse_orders(
        [_order("filled", "1")],
        observed_at=NOW,
        session_id=SESSION,
        campaign_id=CAMPAIGN,
        account_id=ACCOUNT,
    )
    complete[3] = parse_positions(
        [{"symbol": "AAPL", "qty": "1"}],
        observed_at=NOW,
        session_id=SESSION,
        campaign_id=CAMPAIGN,
        account_id=ACCOUNT,
    )
    assert complete[2].historical_fills_included is False
    assert _diagnose(complete).reason == "OWNERSHIP_UNCONFIRMED"
    assert _diagnose(complete, side=Side.SELL).reason == "OWNERSHIP_UNCONFIRMED"


def test_duplicate_client_order_id_is_rejected() -> None:
    with pytest.raises(BrokerReadError) as caught:
        parse_orders(
            [_order("new", "0"), _order("accepted", "0")],
            observed_at=NOW,
            session_id=SESSION,
            campaign_id=CAMPAIGN,
            account_id=ACCOUNT,
        )
    assert caught.value.reason == "DUPLICATE_CLIENT_ORDER_ID"


def test_ambiguous_uncommitted_and_mismatched_records_block_resubmission() -> None:
    ready = _ready()
    ambiguous = _diagnose(
        ready,
        persistence=PersistenceSnapshot(
            admitted=True,
            acknowledgement="AMBIGUOUS",
            broker_order_id="broker-1",
            committed=True,
            intent_id="intent-order0001",
            stored_client_order_id="lane2order0001",
        ),
    )
    assert ambiguous.reason == "RECONCILE_BEFORE_RESUBMIT"
    assert ambiguous.resubmit_permitted is False
    assert _diagnose(ready, persistence=PersistenceSnapshot()).reason == "COMMIT_UNCONFIRMED"
    assert _diagnose(ready, persistence=None).reason == "COMMIT_UNCONFIRMED"
    mismatched = _diagnose(
        ready,
        persistence=PersistenceSnapshot(
            committed=True,
            intent_id="intent-other",
            stored_client_order_id="lane2order0001",
        ),
    )
    assert mismatched.reason == "INTENT_MISMATCH"


def test_restart_classes_and_broker_id_change_do_not_resubmit() -> None:
    intent = _intent()
    transport = ScriptedOrderTransport(
        {
            "id": "broker-1",
            "status": "new",
            "qty": "1",
            "filled_qty": "0",
            "remaining_qty": "1",
        }
    )
    journal: dict[str, OrderLifecycleResult] = {}
    first = observe_scripted(intent, transport, journal, **_limits())
    assert first.client_order_id == "lane2order0001"
    assert first.submit_permitted is False
    restart = assess_snapshot(
        intent,
        PersistenceSnapshot(restart_class="RECONCILE_BEFORE_ANY_SEND", committed=True),
    )
    assert restart.reason == "RECONCILE_BEFORE_RESUBMIT"
    with pytest.raises(GrantError) as caught:
        reconcile_scripted(
            intent,
            ScriptedOrderTransport(
                {
                    "id": "broker-2",
                    "status": "filled",
                    "qty": "1",
                    "filled_qty": "1",
                    "remaining_qty": "0",
                }
            ),
            journal,
            session_attested=True,
        )
    assert caught.value.reason == "BROKER_ORDER_MISMATCH"
    assert journal[first.client_order_id].broker_order_id == "broker-1"


def test_envelope_limits_and_a_mock_never_permit_submission() -> None:
    ready = _ready()
    assert _diagnose(ready, day_count=3).reason == "DAY_COUNT_REJECTED"
    assert _diagnose(ready, campaign_count=8).reason == "CAMPAIGN_COUNT_REJECTED"
    clock, asset, orders, positions = ready
    priced = diagnose_order(
        _intent(),
        clock=clock,  # type: ignore[arg-type]
        asset=asset,  # type: ignore[arg-type]
        orders=orders,  # type: ignore[arg-type]
        positions=positions,  # type: ignore[arg-type]
        persistence=_committed(),
        session_id=SESSION,
        now=NOW,
        notional=Decimal("180"),
        limit_price=Decimal("500.01"),
        day_count=0,
        campaign_count=0,
        campaign_id=CAMPAIGN,
        account_id=ACCOUNT,
    )
    assert priced.reason == "LIMIT_REJECTED"
    with pytest.raises(GrantError) as replace:
        mutation_allowed("replace", 4)
    assert replace.value.reason == "MUTATION_COUNT_REJECTED"
    with pytest.raises(GrantError) as cancel:
        mutation_allowed("withdraw", 8)
    assert cancel.value.reason == "MUTATION_COUNT_REJECTED"
    decision = _diagnose(ready)
    assert decision.reason == "DURABILITY_UNAVAILABLE"
    assert decision.client_order_id == "lane2order0001"
    assert decision.submit_permitted is False
    assert decision.network_permitted is False
    assert decision.durable_order_permitted is False
    assert "broker_order_id" in MISSING_DURABLE_CONTRACT
    assert _diagnose(ready, side=Side.SELL).reason == "POSITION_REJECTED"
    assert "historical filled quantity" in OWNERSHIP_EVIDENCE_UNAVAILABLE


def test_prefix_account_and_campaign_identity_do_not_prove_ownership() -> None:
    spoofed = _ready()
    spoofed[2] = parse_orders(
        [_order("new", "0", client_order_id="lane2spoofed0001")],
        observed_at=NOW,
        session_id=SESSION,
        campaign_id=CAMPAIGN,
        account_id=ACCOUNT,
    )
    row = spoofed[2].orders[0]
    assert row.client_id_recognized is True
    assert row.campaign_owned is False
    assert _diagnose(spoofed).reason == "OWNERSHIP_UNCONFIRMED"
    assert campaign_order_confirmed(
        row,
        intent=_intent(),
        campaign_id=CAMPAIGN,
        account_id=ACCOUNT,
        persistence=PersistenceSnapshot(
            committed=True,
            intent_id="intent-order0001",
            stored_client_order_id="lane2spoofed0001",
            broker_order_id="broker-1",
            filled_qty="0",
        ),
    ) is False
    foreign_account = _ready()
    foreign_account[2] = parse_orders(
        [],
        observed_at=NOW,
        session_id=SESSION,
        campaign_id=CAMPAIGN,
        account_id="other-account",
    )
    assert _diagnose(foreign_account).reason == "ACCOUNT_MISMATCH"
    stale = _ready()
    stale[2] = parse_orders(
        [],
        observed_at=NOW,
        session_id=SESSION,
        campaign_id="campaign-stale",
        account_id=ACCOUNT,
    )
    assert _diagnose(stale).reason == "CAMPAIGN_IDENTITY_MISMATCH"


def test_closing_sell_requires_history_and_refuses_conflicts() -> None:
    missing = _ready()
    missing[3] = parse_positions(
        [{"symbol": "AAPL", "qty": "1"}],
        observed_at=NOW,
        session_id=SESSION,
        campaign_id=CAMPAIGN,
        account_id=ACCOUNT,
    )
    decision = _diagnose(missing, side=Side.SELL)
    assert decision.reason == "HISTORICAL_FILL_UNCONFIRMED"
    assert decision.submit_permitted is False
    conflict = _ready()
    conflict[2] = parse_orders(
        [_order("filled", "0.4", broker_order_id="broker-2")],
        observed_at=NOW,
        session_id=SESSION,
        campaign_id=CAMPAIGN,
        account_id=ACCOUNT,
    )
    conflict[3] = parse_positions(
        [{"symbol": "AAPL", "qty": "1"}],
        observed_at=NOW,
        session_id=SESSION,
        campaign_id=CAMPAIGN,
        account_id=ACCOUNT,
    )
    assert _diagnose(conflict, side=Side.SELL).reason == "INVENTORY_UNCONFIRMED"
    matched = PersistenceSnapshot(
        committed=True,
        intent_id="intent-order0001",
        stored_client_order_id="lane2order0001",
        broker_order_id="broker-1",
        filled_qty="1",
    )
    assert campaign_order_confirmed(
        conflict[2].orders[0],
        intent=_intent(Side.SELL),
        campaign_id=CAMPAIGN,
        account_id=ACCOUNT,
        persistence=matched,
    ) is False


def _diagnose(
    parts: list[object],
    *,
    side: Side = Side.BUY,
    persistence: object = _UNSET,
    day_count: int = 0,
    campaign_count: int = 0,
    limit_price: Decimal = Decimal("180"),
) -> PreflightDecision:
    chosen: PersistenceSnapshot | None
    if persistence is _UNSET:
        chosen = _committed()
    else:
        chosen = persistence  # type: ignore[assignment]
    clock, asset, orders, positions = parts
    return diagnose_order(
        _intent(side),
        clock=clock,  # type: ignore[arg-type]
        asset=asset,  # type: ignore[arg-type]
        orders=orders,  # type: ignore[arg-type]
        positions=positions,  # type: ignore[arg-type]
        persistence=chosen,
        session_id=SESSION,
        campaign_id=CAMPAIGN,
        account_id=ACCOUNT,
        now=NOW,
        notional=limit_price,
        limit_price=limit_price,
        day_count=day_count,
        campaign_count=campaign_count,
    )


def _ready(open_market: bool = True) -> list[object]:
    stamp = "2026-12-08T15:00:00Z"
    return [
        parse_clock(
            {"timestamp": stamp, "is_open": open_market},
            observed_at=NOW,
            session_id=SESSION,
            campaign_id=CAMPAIGN,
            account_id=ACCOUNT,
        ),
        parse_asset(
            {"symbol": "AAPL", "status": "active", "tradable": True},
            observed_at=NOW,
            session_id=SESSION,
            campaign_id=CAMPAIGN,
            account_id=ACCOUNT,
        ),
        parse_orders(
            [],
            observed_at=NOW,
            session_id=SESSION,
            campaign_id=CAMPAIGN,
            account_id=ACCOUNT,
        ),
        parse_positions(
            [],
            observed_at=NOW,
            session_id=SESSION,
            campaign_id=CAMPAIGN,
            account_id=ACCOUNT,
        ),
    ]


def _committed() -> PersistenceSnapshot:
    return PersistenceSnapshot(
        committed=True,
        intent_id="intent-order0001",
        stored_client_order_id="lane2order0001",
        acknowledgement="NONE",
    )


def _intent(side: Side = Side.BUY) -> OrderIntent:
    return OrderIntent(
        intent_id="intent-order0001",
        run_id="run0001",
        decision_id="decision0001",
        instrument_id="AAPL",
        side=side,
        quantity=Decimal("1"),
        mode=ExecutionMode.DRY_RUN,
        idempotency_key="order0001",
    )


def _order(
    status: str,
    filled: str,
    client_order_id: str = "lane2order0001",
    broker_order_id: str = "broker-1",
) -> dict[str, str]:
    return {
        "id": broker_order_id,
        "client_order_id": client_order_id,
        "symbol": "AAPL",
        "status": status,
        "qty": "1",
        "filled_qty": filled,
    }


def _limits() -> dict[str, object]:
    return {
        "symbol": "AAPL",
        "order_type": "limit",
        "notional": Decimal("180"),
        "limit_price": Decimal("180"),
        "open_count": 0,
        "day_count": 0,
        "campaign_count": 0,
        "position": Decimal("0"),
        "session_attested": True,
        "market_open": True,
        "inventory_known": True,
        "open_orders_known": True,
    }
