"""Execution readiness. Injected evidence cannot open the live order path.

M7 depends on the PR #135 preflight until that pull request is integrated.
``ORDER_DURABILITY_UNAVAILABLE`` stays in the result. Caller assertions of
ownership, historical fills, and commit confirmation are ignored.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from swingtrade.alpaca_paper_correlation_consumer import missing_execution_fields
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_observations import (
    FRESHNESS,
    AssetObservation,
    ClockObservation,
    OrdersObservation,
    PositionsObservation,
)
from swingtrade.alpaca_paper_order_preflight import campaign_order_confirmed
from swingtrade.alpaca_paper_order_sim import broker_request
from swingtrade.domain import OrderIntent, Side
from swingtrade.execution_ledger_correlation import CorrelationRecord


class ReadinessDecision:
    """The first blocker, then every other unmet condition. Submission stays closed."""

    __slots__ = ("missing_fields", "reason", "remaining")

    def __init__(
        self, reason: str, remaining: tuple[str, ...], missing_fields: tuple[str, ...]
    ) -> None:
        self.reason = reason
        self.remaining = remaining
        self.missing_fields = missing_fields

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
        return f"ReadinessDecision({self.reason})"


def evaluate_readiness(
    intent: OrderIntent,
    *,
    campaign_effective: bool,
    account_matches: bool,
    session_attested: bool,
    clock: ClockObservation | None,
    asset: AssetObservation | None,
    orders: OrdersObservation | None,
    positions: PositionsObservation | None,
    session_id: str,
    now: datetime,
    record: CorrelationRecord | None,
    commit_confirmed: bool,
    restart_class: str | None,
    broker_client_order_id: str | None,
    expected_broker_order_id: str | None,
    observed_broker_order_id: str | None,
    notional: Decimal,
    limit_price: Decimal,
    open_count: int,
    day_count: int,
    campaign_count: int,
    ownership_claimed: bool = False,
    historical_claimed: bool = False,
) -> ReadinessDecision:
    """Collect every blocker. The first one is the reported reason."""
    del ownership_claimed, historical_claimed, commit_confirmed
    blockers: list[str] = []
    if type(intent) is not OrderIntent:
        blockers.append("INTENT_REJECTED")
    if not campaign_effective:
        blockers.append("EFFECTIVE_CAMPAIGN_ABSENT")
    if not account_matches:
        blockers.append("ACCOUNT_MISMATCH")
    if not session_attested:
        blockers.append("SESSION_UNATTESTED")
    blockers.extend(_market(clock, asset, orders, positions, session_id=session_id, now=now))
    if type(intent) is OrderIntent and intent.side is Side.SELL:
        blockers.append("HISTORICAL_FILL_UNCONFIRMED")
    if type(intent) is OrderIntent and not campaign_order_confirmed(
        None,
        intent=intent,
        campaign_id=session_id,
        account_id=session_id,
        persistence=None,
    ):
        blockers.append("OWNERSHIP_UNCONFIRMED")
    blockers.extend(
        _envelope(
            intent,
            asset,
            orders,
            positions,
            notional=notional,
            limit_price=limit_price,
            open_count=open_count,
            day_count=day_count,
            campaign_count=campaign_count,
            session_attested=session_attested,
            market_open=clock.is_open if clock is not None else None,
        )
    )
    if restart_class == "RECONCILE_BEFORE_ANY_SEND":
        blockers.append("RECONCILE_BEFORE_RESUBMIT")
    blockers.append("COMMIT_UNCONFIRMED")
    if (
        expected_broker_order_id is not None
        and observed_broker_order_id not in {None, expected_broker_order_id}
    ):
        blockers.append("BROKER_ORDER_MISMATCH")
    if broker_client_order_id is None or broker_client_order_id.startswith("coi1"):
        blockers.append("BROKER_IDENTITY_REJECTED")
    missing = missing_execution_fields(record)
    if missing:
        blockers.append("DURABLE_FIELD_MISSING")
    blockers.append("ORDER_DURABILITY_UNAVAILABLE")
    unique = tuple(dict.fromkeys(blockers))
    return ReadinessDecision(unique[0], unique[1:], missing)


def _market(
    clock: ClockObservation | None,
    asset: AssetObservation | None,
    orders: OrdersObservation | None,
    positions: PositionsObservation | None,
    *,
    session_id: str,
    now: datetime,
) -> list[str]:
    found: list[str] = []
    if clock is None or asset is None or orders is None or positions is None:
        found.append("INVENTORY_UNCONFIRMED")
        return found
    readings = (clock, asset, orders, positions)
    if any(item.session_id != session_id for item in readings):
        found.append("SESSION_MISMATCH")
    campaign_ids = {item.campaign_id for item in readings}
    account_ids = {item.account_id for item in readings}
    if len(campaign_ids) != 1 or "" in campaign_ids:
        found.append("CAMPAIGN_IDENTITY_MISMATCH")
    if len(account_ids) != 1 or "" in account_ids:
        found.append("ACCOUNT_MISMATCH")
    if _stale(now, clock.observed_at) or _stale(now, clock.provider_at):
        found.append("STALE_CLOCK")
    elif clock.is_open is not True:
        found.append("MARKET_CLOSED")
    if any(_stale(now, item.observed_at) for item in (asset, orders, positions)):
        found.append("STALE_OBSERVATION")
    if not asset.tradable or not asset.active or asset.symbol != "AAPL":
        found.append("ASSET_NOT_READY")
    if orders.historical_fills_included:
        found.append("FORGED_HISTORICAL_FILL")
    elif orders.unrecognized:
        found.append("OPEN_ORDERS_UNCONFIRMED")
    if positions.unexpected:
        found.append("INVENTORY_UNCONFIRMED")
    return found


def _envelope(
    intent: OrderIntent,
    asset: AssetObservation | None,
    orders: OrdersObservation | None,
    positions: PositionsObservation | None,
    *,
    notional: Decimal,
    limit_price: Decimal,
    open_count: int,
    day_count: int,
    campaign_count: int,
    session_attested: bool,
    market_open: bool | None,
) -> list[str]:
    if (
        type(intent) is not OrderIntent
        or asset is None
        or orders is None
        or positions is None
    ):
        return []
    found: list[str] = []
    if type(open_count) is not int:
        found.append("OPEN_ORDER_REJECTED")
    if type(day_count) is not int:
        found.append("DAY_COUNT_REJECTED")
    if type(campaign_count) is not int:
        found.append("CAMPAIGN_COUNT_REJECTED")
    if type(notional) is not Decimal or not notional.is_finite():
        found.append("NOTIONAL_REJECTED")
    if type(limit_price) is not Decimal or not limit_price.is_finite():
        found.append("LIMIT_REJECTED")
    if type(intent.quantity) is not Decimal or not intent.quantity.is_finite():
        found.append("QUANTITY_REJECTED")
    if found:
        return found
    position = Decimal("0") if positions.flat else Decimal("1")
    open_orders_known = not orders.unrecognized and not orders.historical_fills_included
    try:
        broker_request(
            intent,
            symbol=asset.symbol,
            order_type="limit",
            notional=notional,
            limit_price=limit_price,
            open_count=open_count,
            day_count=day_count,
            campaign_count=campaign_count,
            position=position,
            session_attested=session_attested,
            market_open=market_open,
            inventory_known=not positions.unexpected,
            open_orders_known=open_orders_known,
        )
    except GrantError as error:
        return [error.reason]
    return []


def _stale(now: datetime, observed: datetime) -> bool:
    if now.tzinfo is None or observed.tzinfo is None:
        return True
    return now - observed > FRESHNESS or observed - now > FRESHNESS
