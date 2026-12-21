"""Attended PAPER observation collection. Caller environment values are not facts.

Production collection uses the existing campaign-gated account and broker
reads. This module does not submit, cancel, or replace an order.
"""

from __future__ import annotations

from datetime import UTC
from decimal import Decimal

from swingtrade.alpaca_paper_account_runtime import AccountRuntimeError, read_paper_account
from swingtrade.alpaca_paper_broker_read import BrokerReadError, read_paper_broker
from swingtrade.alpaca_paper_campaign import authorize_campaign
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import ObservationSet
from swingtrade.alpaca_paper_observations import (
    AssetObservation,
    ClockObservation,
    OrdersObservation,
    PositionsObservation,
)
from swingtrade.alpaca_paper_order_sim import SYMBOL


def collect_operational_observations(
    *,
    day_count: int,
    campaign_count: int,
) -> ObservationSet:
    """Collect current PAPER account and market facts after campaign authorization."""

    grant = authorize_campaign()
    try:
        account = read_paper_account()
    except (AccountRuntimeError, GrantError) as error:
        reason = getattr(error, "reason", "ACCOUNT_OBSERVATION_UNAVAILABLE")
        raise GrantError(str(reason)) from None
    if account.classification.value != "ACCEPTED":
        raise GrantError(account.reason)
    try:
        clock = read_paper_broker("clock")
        asset = read_paper_broker("asset")
        orders = read_paper_broker("orders")
        positions = read_paper_broker("positions")
    except (BrokerReadError, GrantError) as error:
        reason = getattr(error, "reason", "BROKER_OBSERVATION_UNAVAILABLE")
        raise GrantError(str(reason)) from None
    clock_obs = clock.observation
    asset_obs = asset.observation
    orders_obs = orders.observation
    positions_obs = positions.observation
    if not isinstance(clock_obs, ClockObservation):
        raise GrantError("MARKET_NOT_TRADABLE")
    if not isinstance(asset_obs, AssetObservation):
        raise GrantError("MARKET_NOT_TRADABLE")
    if not isinstance(orders_obs, OrdersObservation):
        raise GrantError("OPEN_ORDER_LIMIT")
    if not isinstance(positions_obs, PositionsObservation):
        raise GrantError("POSITION_LIMIT")
    if asset_obs.symbol != SYMBOL:
        raise GrantError("UNSUPPORTED_SYMBOL")
    open_orders = sum(1 for item in orders_obs.orders if item.open_order)
    position = positions_obs.qty if not positions_obs.flat else Decimal("0")
    observed_at = max(
        clock_obs.observed_at,
        asset_obs.observed_at,
        orders_obs.observed_at,
        positions_obs.observed_at,
    )
    if observed_at.tzinfo is None:
        observed_at = observed_at.replace(tzinfo=UTC)
    return ObservationSet(
        account_id=grant.account_id,
        clock_open=clock_obs.is_open,
        asset_tradable=asset_obs.tradable and asset_obs.active,
        position=position,
        open_orders=open_orders,
        day_count=day_count,
        campaign_count=campaign_count,
        observed_at=observed_at,
    )
