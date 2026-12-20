"""Offline order rehearsal. Ambiguous outcomes do not exchange a second time.

This is not a production transport. ``submit_campaign_order`` stays closed.

The symbol and limit-day type are the campaign envelope. A missing or invalid
count, price, position, quantity, session, clock, or inventory flag is
rejected. This module does not substitute zero, a price, or an attested
session.
"""

from __future__ import annotations

from decimal import Decimal

from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_order_sim import (
    OrderLifecycleResult,
    ScriptedOrderTransport,
    cancel_scripted,
    observe_scripted,
    reconcile_scripted,
    replace_scripted,
)
from swingtrade.domain import OrderIntent

_ACTIONS = frozenset({"submit", "cancel", "replace", "reconcile"})


class CycleDecision:
    """One rehearsed transition. No flag opens a broker network connection."""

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

    def __repr__(self) -> str:
        return f"CycleDecision({self.reason})"


def rehearse_offline(
    intent: OrderIntent,
    transport: ScriptedOrderTransport,
    journal: dict[str, OrderLifecycleResult],
    *,
    restart_class: str | None,
    broker_client_order_id: str,
    action: str = "submit",
    **limits: object,
) -> CycleDecision:
    """Classify one scripted lifecycle step. Invalid input does not exchange."""
    if type(intent) is not OrderIntent:
        return CycleDecision("INTENT_REJECTED")
    if broker_client_order_id.startswith("coi1") or ":" in broker_client_order_id:
        return CycleDecision("BROKER_IDENTITY_REJECTED")
    if restart_class == "RECONCILE_BEFORE_ANY_SEND":
        return CycleDecision("RECONCILE_BEFORE_RESUBMIT", broker_client_order_id)
    if action not in _ACTIONS:
        return CycleDecision("ACTION_REJECTED")
    context = _context(limits)
    if context is not None:
        return CycleDecision(context)
    if action == "cancel":
        return _cancel(intent, transport, journal, limits)
    if action == "replace":
        return _replace(intent, transport, journal, limits)
    if restart_class == "ACKNOWLEDGED" or action == "reconcile":
        return _guard(
            lambda: reconcile_scripted(intent, transport, journal, session_attested=True)
        )
    return _submit(intent, transport, journal, limits)


def _cancel(
    intent: OrderIntent,
    transport: ScriptedOrderTransport,
    journal: dict[str, OrderLifecycleResult],
    limits: dict[str, object],
) -> CycleDecision:
    count = _mutation_count(limits, "withdraw_count")
    if count is None:
        return CycleDecision("MUTATION_COUNT_REJECTED")
    return _guard(
        lambda: cancel_scripted(
            intent,
            transport,
            journal,
            session_attested=True,
            withdraw_count=count,
        )
    )


def _replace(
    intent: OrderIntent,
    transport: ScriptedOrderTransport,
    journal: dict[str, OrderLifecycleResult],
    limits: dict[str, object],
) -> CycleDecision:
    count = _mutation_count(limits, "replace_count")
    if count is None:
        return CycleDecision("MUTATION_COUNT_REJECTED")
    return _guard(
        lambda: replace_scripted(
            intent,
            transport,
            journal,
            session_attested=True,
            replace_count=count,
        )
    )


def _submit(
    intent: OrderIntent,
    transport: ScriptedOrderTransport,
    journal: dict[str, OrderLifecycleResult],
    limits: dict[str, object],
) -> CycleDecision:
    quantity = _quantity(intent)
    if quantity is not None:
        return CycleDecision(quantity)
    priced = _prices(limits)
    if isinstance(priced, str):
        return CycleDecision(priced)
    counted = _counts(limits)
    if isinstance(counted, str):
        return CycleDecision(counted)
    notional, limit_price, position = priced
    open_count, day_count, campaign_count = counted
    observed = _guard(
        lambda: observe_scripted(
            intent,
            transport,
            journal,
            symbol="AAPL",
            order_type="limit",
            notional=notional,
            limit_price=limit_price,
            open_count=open_count,
            day_count=day_count,
            campaign_count=campaign_count,
            position=position,
            session_attested=True,
            market_open=True,
            inventory_known=True,
            open_orders_known=True,
        )
    )
    if observed.reason in {"RECONCILE_BEFORE_RESUBMIT", "HTTP_429", "HTTP_5XX"}:
        return CycleDecision("RECONCILE_BEFORE_RESUBMIT", observed.client_order_id)
    return observed


def _context(limits: dict[str, object]) -> str | None:
    if limits.get("session_attested") is not True:
        return "SESSION_UNATTESTED"
    if "market_open" not in limits:
        return "CLOCK_UNCONFIRMED"
    if limits["market_open"] is False:
        return "MARKET_CLOSED"
    if limits["market_open"] is not True:
        return "CLOCK_UNCONFIRMED"
    if limits.get("inventory_known") is not True:
        return "INVENTORY_UNCONFIRMED"
    if limits.get("open_orders_known") is not True:
        return "OPEN_ORDERS_UNCONFIRMED"
    return None


def _quantity(intent: OrderIntent) -> str | None:
    quantity = intent.quantity
    if type(quantity) is not Decimal or not quantity.is_finite() or quantity != Decimal("1"):
        return "QUANTITY_REJECTED"
    return None


def _prices(
    limits: dict[str, object],
) -> tuple[Decimal, Decimal, Decimal] | str:
    found: list[Decimal] = []
    for name, missing, rejected in (
        ("notional", "NOTIONAL_UNCONFIRMED", "NOTIONAL_REJECTED"),
        ("limit_price", "LIMIT_UNCONFIRMED", "LIMIT_REJECTED"),
        ("position", "POSITION_UNCONFIRMED", "POSITION_REJECTED"),
    ):
        if name not in limits:
            return missing
        value = limits[name]
        if type(value) is not Decimal or not value.is_finite():
            return rejected
        found.append(value)
    return found[0], found[1], found[2]


def _counts(limits: dict[str, object]) -> tuple[int, int, int] | str:
    found: list[int] = []
    for name, missing, rejected in (
        ("open_count", "OPEN_ORDER_UNCONFIRMED", "OPEN_ORDER_REJECTED"),
        ("day_count", "DAY_COUNT_UNCONFIRMED", "DAY_COUNT_REJECTED"),
        ("campaign_count", "CAMPAIGN_COUNT_UNCONFIRMED", "CAMPAIGN_COUNT_REJECTED"),
    ):
        if name not in limits:
            return missing
        value = limits[name]
        if type(value) is not int or value < 0:
            return rejected
        found.append(value)
    return found[0], found[1], found[2]


def _mutation_count(limits: dict[str, object], name: str) -> int | None:
    if name not in limits:
        return None
    value = limits[name]
    if type(value) is not int or value < 0:
        return None
    return value


def _guard(call: object) -> CycleDecision:
    if not callable(call):
        return CycleDecision("LIFECYCLE_REJECTED")
    try:
        result = call()
    except GrantError as error:
        return CycleDecision(error.reason)
    if not isinstance(result, OrderLifecycleResult):
        return CycleDecision("LIFECYCLE_REJECTED")
    return CycleDecision(result.reason, result.client_order_id)
