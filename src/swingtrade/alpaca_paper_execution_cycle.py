"""Offline order rehearsal. Ambiguous outcomes do not exchange a second time.

This is not a production transport. ``submit_campaign_order`` stays closed.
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


class CycleDecision:
    """One rehearsed transition. No flag opens a broker socket."""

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
    """Classify one scripted lifecycle step. A second submission is refused."""
    if broker_client_order_id.startswith("coi1") or ":" in broker_client_order_id:
        return CycleDecision("BROKER_IDENTITY_REJECTED")
    if restart_class == "RECONCILE_BEFORE_ANY_SEND":
        return CycleDecision("RECONCILE_BEFORE_RESUBMIT", broker_client_order_id)
    if action == "cancel":
        return _guard(
            lambda: cancel_scripted(
                intent, transport, journal, session_attested=True, withdraw_count=0
            )
        )
    if action == "replace":
        count = limits.get("replace_count", 0)
        return _guard(
            lambda: replace_scripted(
                intent,
                transport,
                journal,
                session_attested=True,
                replace_count=count if type(count) is int else 0,
            )
        )
    if restart_class == "ACKNOWLEDGED" or action == "reconcile":
        return _guard(
            lambda: reconcile_scripted(intent, transport, journal, session_attested=True)
        )
    observed = _guard(
        lambda: observe_scripted(
            intent,
            transport,
            journal,
            symbol="AAPL",
            order_type="limit",
            notional=_decimal(limits.get("notional"), "180"),
            limit_price=_decimal(limits.get("limit_price"), "180"),
            open_count=_count(limits.get("open_count", 0)),
            day_count=_count(limits.get("day_count", 0)),
            campaign_count=_count(limits.get("campaign_count", 0)),
            position=_decimal(limits.get("position"), "0"),
            session_attested=True,
            market_open=True,
            inventory_known=True,
            open_orders_known=True,
        )
    )
    if observed.reason in {"RECONCILE_BEFORE_RESUBMIT", "HTTP_429", "HTTP_5XX"}:
        return CycleDecision("RECONCILE_BEFORE_RESUBMIT", broker_client_order_id)
    return observed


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


def _decimal(value: object, default: str) -> Decimal:
    if isinstance(value, Decimal):
        return value
    return Decimal(default)


def _count(value: object) -> int:
    if type(value) is int and not isinstance(value, bool):
        return value
    return 0
