"""Alpaca equity capability bounds used by Lane 2A. Not operational proof."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from swingtrade.lane2a.contract import ApprovedTradeHandoff
from swingtrade.lane2a.errors import Lane2ARejected

# First-party Alpaca docs, accessed 2026-12-24:
# https://docs.alpaca.markets/docs/orders-at-alpaca
# https://docs.alpaca.markets/reference/postorder
# Equity order_class: simple, oco, oto, bracket.
# Bracket/OCO: TIF day or gtc; extended hours unsupported; one take-profit + one stop.
# Bracket children activate only after the parent is completely filled.
# OTO: one protective child. Premarket bracket/OTO/OCO is unsupported.
# Premarket simple LIMIT DAY may queue; a queued entry is not active protection.


@dataclass(frozen=True)
class ProtectionPlan:
    model: str
    native: bool
    whole_share_required: bool
    single_target_only: bool
    children_after_full_fill: bool
    reason: str


def classify_protection(handoff: ApprovedTradeHandoff) -> ProtectionPlan:
    """Select a broker-compatible protection model or fail closed."""

    if not handoff.protection_requested():
        return ProtectionPlan(
            model="NONE",
            native=True,
            whole_share_required=False,
            single_target_only=True,
            children_after_full_fill=False,
            reason="ENTRY_ONLY",
        )
    if handoff.quantity != handoff.quantity.to_integral_value():
        raise Lane2ARejected("BRACKET_FRACTIONAL_UNSUPPORTED")
    if handoff.time_in_force not in {"DAY", "GTC"}:
        raise Lane2ARejected("BRACKET_TIF_UNSUPPORTED")
    if handoff.entry_order_type not in {"LIMIT", "MARKET"}:
        raise Lane2ARejected("BRACKET_ORDER_TYPE_UNSUPPORTED")
    has_stop = handoff.stop_loss_price is not None
    has_target = bool(handoff.take_profit_targets)
    if not has_stop and not has_target:
        raise Lane2ARejected("PROTECTION_INCOMPLETE")
    if has_stop != has_target:
        return ProtectionPlan(
            model="OTO",
            native=True,
            whole_share_required=True,
            single_target_only=True,
            children_after_full_fill=True,
            reason="ALPACA_NATIVE_OTO",
        )
    if len(handoff.take_profit_targets) == 1:
        return ProtectionPlan(
            model="BRACKET",
            native=True,
            whole_share_required=True,
            single_target_only=True,
            children_after_full_fill=True,
            reason="ALPACA_NATIVE_BRACKET",
        )
    return ProtectionPlan(
        model="SEQUENTIAL_OCO_AFTER_FILL",
        native=False,
        whole_share_required=True,
        single_target_only=False,
        children_after_full_fill=True,
        reason="ALPACA_BRACKET_SINGLE_TARGET_ONLY",
    )


def require_whole_share_allocation(quantity: Decimal, allocations: tuple[Decimal, ...]) -> None:
    if quantity != quantity.to_integral_value():
        raise Lane2ARejected("BRACKET_FRACTIONAL_UNSUPPORTED")
    for item in allocations:
        if item != item.to_integral_value():
            raise Lane2ARejected("TARGET_ROUNDING_UNRESOLVED")
    if sum(allocations, Decimal("0")) > quantity:
        raise Lane2ARejected("OVERFILL_DENIED")
