"""Offline order preflight. A coherent snapshot still does not permit an order.

This is separate from the installation inspection in ``alpaca_paper_preflight``.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_observations import (
    FRESHNESS,
    AssetObservation,
    ClockObservation,
    OrdersObservation,
    PositionsObservation,
)
from swingtrade.alpaca_paper_order_sim import broker_request
from swingtrade.alpaca_paper_persistence_consumer import (
    PersistenceSnapshot,
    assess_snapshot,
)
from swingtrade.domain import OrderIntent


class PreflightDecision:
    """One diagnostic. Production submission stays closed."""

    __slots__ = ("client_order_id", "reason")

    def __init__(self, reason: str, client_order_id: str | None = None) -> None:
        self.reason = reason
        self.client_order_id = client_order_id

    @property
    def connect_allowed(self) -> bool:
        return False

    @property
    def network_permitted(self) -> bool:
        return False

    @property
    def submit_permitted(self) -> bool:
        return False

    @property
    def cancel_permitted(self) -> bool:
        return False

    @property
    def replace_permitted(self) -> bool:
        return False

    @property
    def resubmit_permitted(self) -> bool:
        return False

    @property
    def safe_to_retry(self) -> bool:
        return False

    @property
    def durable_order_permitted(self) -> bool:
        return False

    def __repr__(self) -> str:
        return f"PreflightDecision({self.reason})"


def diagnose_order(
    intent: OrderIntent,
    *,
    clock: ClockObservation,
    asset: AssetObservation,
    orders: OrdersObservation,
    positions: PositionsObservation,
    persistence: PersistenceSnapshot | None,
    session_id: str,
    now: datetime,
    notional: Decimal,
    limit_price: Decimal,
    day_count: int,
    campaign_count: int,
) -> PreflightDecision:
    """Combine one session's observations with the existing order envelope."""
    if type(intent) is not OrderIntent:
        raise GrantError("INTENT_REJECTED")
    reason = _observation_reason(
        clock, asset, orders, positions, session_id=session_id, now=now
    )
    if reason is not None:
        return PreflightDecision(reason)
    if persistence is None:
        return PreflightDecision("COMMIT_UNCONFIRMED")
    try:
        consumed = assess_snapshot(intent, persistence)
    except GrantError as error:
        return PreflightDecision(error.reason)
    if consumed.reason != "DURABILITY_UNAVAILABLE":
        return PreflightDecision(consumed.reason, consumed.client_order_id)
    owned = [item for item in orders.orders if item.campaign_owned]
    open_count = sum(1 for item in owned if item.open_order)
    position = _campaign_position(orders, positions)
    if position is None:
        return PreflightDecision("INVENTORY_UNCONFIRMED")
    try:
        request = broker_request(
            intent,
            symbol=asset.symbol,
            order_type="limit",
            notional=notional,
            limit_price=limit_price,
            open_count=open_count,
            day_count=day_count,
            campaign_count=campaign_count,
            position=position,
            session_attested=True,
            market_open=clock.is_open,
            inventory_known=True,
            open_orders_known=True,
        )
    except GrantError as error:
        return PreflightDecision(error.reason)
    return PreflightDecision("DURABILITY_UNAVAILABLE", str(request["client_order_id"]))


def _observation_reason(
    clock: ClockObservation,
    asset: AssetObservation,
    orders: OrdersObservation,
    positions: PositionsObservation,
    *,
    session_id: str,
    now: datetime,
) -> str | None:
    readings = (clock, asset, orders, positions)
    if any(item.session_id != session_id for item in readings):
        return "SESSION_MISMATCH"
    if _stale(now, clock.observed_at) or _stale(now, clock.provider_at):
        return "STALE_CLOCK"
    if any(_stale(now, item.observed_at) for item in (asset, orders, positions)):
        return "STALE_OBSERVATION"
    if not asset.tradable or not asset.active or asset.symbol != "AAPL":
        return "ASSET_NOT_READY"
    if clock.is_open is not True:
        return "MARKET_CLOSED"
    if orders.unrecognized:
        return "OPEN_ORDERS_UNCONFIRMED"
    if positions.unexpected:
        return "INVENTORY_UNCONFIRMED"
    if _campaign_position(orders, positions) is None:
        return "INVENTORY_UNCONFIRMED"
    return None


def _campaign_position(
    orders: OrdersObservation, positions: PositionsObservation
) -> Decimal | None:
    """A share is campaign-owned only when a lane2 fill accounts for it."""
    filled = sum(
        (item.filled_qty for item in orders.orders if item.campaign_owned),
        Decimal("0"),
    )
    if positions.flat:
        if filled == 0 and positions.qty == 0:
            return Decimal("0")
        return None
    if filled == positions.qty and filled > 0:
        return positions.qty
    return None


def _stale(now: datetime, observed: datetime) -> bool:
    if now.tzinfo is None or observed.tzinfo is None:
        return True
    return now - observed > FRESHNESS or observed - now > FRESHNESS
