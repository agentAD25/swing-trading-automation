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
    OrderEvidence,
    OrdersObservation,
    PositionsObservation,
)
from swingtrade.alpaca_paper_order_sim import broker_request
from swingtrade.alpaca_paper_persistence_consumer import (
    PersistenceSnapshot,
    assess_snapshot,
)
from swingtrade.domain import OrderIntent, Side

# A mock snapshot cannot supply these. PR #130 still has no ownership binding.
OWNERSHIP_EVIDENCE_UNAVAILABLE = (
    "verified campaign binding",
    "verified account binding",
    "intent identity",
    "broker order id",
    "historical filled quantity",
)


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
    campaign_id: str,
    account_id: str,
) -> PreflightDecision:
    """Combine one session's observations with the existing order envelope."""
    if type(intent) is not OrderIntent:
        raise GrantError("INTENT_REJECTED")
    reason = _observation_reason(
        clock,
        asset,
        orders,
        positions,
        intent=intent,
        session_id=session_id,
        campaign_id=campaign_id,
        account_id=account_id,
        now=now,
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
    if not orders.historical_fills_included and intent.side is Side.SELL:
        blocked = _sell_block(orders, positions)
        if blocked is not None:
            return PreflightDecision(blocked)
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


def campaign_order_confirmed(
    order: object,
    *,
    intent: OrderIntent,
    campaign_id: str,
    account_id: str,
    persistence: PersistenceSnapshot | None,
) -> bool:
    """Matching synthetic identifiers are not a verified campaign binding."""
    if type(order) is not OrderEvidence or persistence is None:
        return False
    matched = (
        order.client_id_recognized
        and persistence.stored_client_order_id == order.client_order_id
        and persistence.broker_order_id == order.broker_order_id
        and persistence.intent_id == intent.intent_id
        and campaign_id != ""
        and account_id != ""
    )
    if not matched:
        return False
    return False


def _observation_reason(
    clock: ClockObservation,
    asset: AssetObservation,
    orders: OrdersObservation,
    positions: PositionsObservation,
    *,
    intent: OrderIntent,
    session_id: str,
    campaign_id: str,
    account_id: str,
    now: datetime,
) -> str | None:
    readings = (clock, asset, orders, positions)
    if any(item.session_id != session_id for item in readings):
        return "SESSION_MISMATCH"
    if any(item.campaign_id != campaign_id for item in readings):
        return "CAMPAIGN_IDENTITY_MISMATCH"
    if any(item.account_id != account_id for item in readings):
        return "ACCOUNT_MISMATCH"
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
    recognized = [
        item for item in orders.orders if item.client_id_recognized and not item.campaign_owned
    ]
    if recognized:
        if intent.side is Side.SELL and _fills_conflict(orders, positions):
            return "INVENTORY_UNCONFIRMED"
        return "OWNERSHIP_UNCONFIRMED"
    if intent.side is not Side.SELL and _campaign_position(orders, positions) is None:
        return "INVENTORY_UNCONFIRMED"
    return None


def _sell_block(orders: OrdersObservation, positions: PositionsObservation) -> str | None:
    """A closing sell needs a historical fill. The open-order list is not one."""
    if positions.flat:
        return None
    if _fills_conflict(orders, positions):
        return "INVENTORY_UNCONFIRMED"
    if not orders.historical_fills_included:
        return "HISTORICAL_FILL_UNCONFIRMED"
    return "OWNERSHIP_UNCONFIRMED"


def _fills_conflict(orders: OrdersObservation, positions: PositionsObservation) -> bool:
    visible = sum((item.filled_qty for item in orders.orders), Decimal("0"))
    return visible > 0 and visible != positions.qty


def _campaign_position(
    orders: OrdersObservation, positions: PositionsObservation
) -> Decimal | None:
    """Only a flat book is known. Open-order fills do not prove a campaign share."""
    visible = sum((item.filled_qty for item in orders.orders), Decimal("0"))
    if positions.flat and visible == 0 and positions.qty == 0:
        return Decimal("0")
    return None


def _stale(now: datetime, observed: datetime) -> bool:
    if now.tzinfo is None or observed.tzinfo is None:
        return True
    return now - observed > FRESHNESS or observed - now > FRESHNESS
