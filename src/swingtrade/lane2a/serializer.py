"""Lane 2A broker serializer. Production Lane 2 transport is not modified.

This module publishes the exact request shape Lane 2 must later serialize
after a protected policy is accepted. Until then the production serializer
stays simple LIMIT DAY BUY.
"""

from __future__ import annotations

from decimal import Decimal

from swingtrade.lane2a.contract import ApprovedTradeHandoff
from swingtrade.lane2a.errors import Lane2ARejected
from swingtrade.persistence import canonical_decimal

PROTECTED_ORDER_CLASSES = frozenset({"bracket", "oto", "oco"})
SIMPLE_ORDER_CLASS = "simple"
SUPPORTED_EXIT_TYPES = frozenset({"LIMIT"})
SUPPORTED_EXIT_TIF = frozenset({"DAY", "GTC"})


def serialize_entry(handoff: ApprovedTradeHandoff, client_id: str, model: str) -> dict[str, object]:
    """Serialize one entry. Economics come only from the admitted handoff."""

    request: dict[str, object] = {
        "symbol": handoff.instrument,
        "qty": canonical_decimal(handoff.quantity),
        "side": "buy" if handoff.side == "BUY" else "sell",
        "type": "limit",
        "time_in_force": handoff.time_in_force.lower(),
        "limit_price": canonical_decimal(handoff.entry_limit_price),
        "client_order_id": client_id,
    }
    if model == "BRACKET":
        if not handoff.take_profit_targets or handoff.stop_loss_price is None:
            raise Lane2ARejected("PROTECTION_INCOMPLETE")
        target = handoff.take_profit_targets[0]
        request["order_class"] = "bracket"
        request["take_profit"] = {"limit_price": canonical_decimal(target.price)}
        request["stop_loss"] = {"stop_price": canonical_decimal(handoff.stop_loss_price)}
        request["extended_hours"] = False
    elif model == "OTO":
        request["order_class"] = "oto"
        if handoff.stop_loss_price is not None:
            request["stop_loss"] = {"stop_price": canonical_decimal(handoff.stop_loss_price)}
        if handoff.take_profit_targets:
            request["take_profit"] = {
                "limit_price": canonical_decimal(handoff.take_profit_targets[0].price)
            }
        if "stop_loss" not in request and "take_profit" not in request:
            raise Lane2ARejected("PROTECTION_INCOMPLETE")
    elif model == "SEQUENTIAL_OCO_AFTER_FILL":
        request["order_class"] = SIMPLE_ORDER_CLASS
    elif model == "NONE":
        pass
    else:
        raise Lane2ARejected("PROTECTION_MODEL_UNSUPPORTED")
    return request


def require_exit_quantity(
    quantity: Decimal,
    *,
    approved_quantity: Decimal,
    confirmed_filled: Decimal,
    open_position: Decimal,
    available_capacity: Decimal,
    whole_share: bool,
) -> Decimal:
    """Reject unsupported, excessive, or non-finite exit quantities."""

    if not quantity.is_finite() or quantity <= 0:
        raise Lane2ARejected("QUANTITY_REJECTED")
    if whole_share and quantity != quantity.to_integral_value():
        raise Lane2ARejected("BRACKET_FRACTIONAL_UNSUPPORTED")
    bounds = (approved_quantity, confirmed_filled, open_position, available_capacity)
    if any((not bound.is_finite()) or bound < 0 for bound in bounds):
        raise Lane2ARejected("QUANTITY_REJECTED")
    if quantity > approved_quantity:
        raise Lane2ARejected("OVERSELL_DENIED")
    if quantity > confirmed_filled or quantity > open_position or quantity > available_capacity:
        raise Lane2ARejected("OVERSELL_DENIED")
    return quantity


def serialize_oco_exit(
    handoff: ApprovedTradeHandoff,
    client_id: str,
    quantity: Decimal,
    *,
    confirmed_filled: Decimal | None = None,
    open_position: Decimal | None = None,
    available_capacity: Decimal | None = None,
) -> dict[str, object]:
    """Serialize a native OCO exit after a verified fill. Not two independent SELLs."""

    if handoff.stop_loss_price is None or len(handoff.take_profit_targets) != 1:
        raise Lane2ARejected("PROTECTION_INCOMPLETE")
    filled = handoff.quantity if confirmed_filled is None else confirmed_filled
    opened = filled if open_position is None else open_position
    available = opened if available_capacity is None else available_capacity
    require_exit_quantity(
        quantity,
        approved_quantity=handoff.quantity,
        confirmed_filled=filled,
        open_position=opened,
        available_capacity=available,
        whole_share=True,
    )
    target = handoff.take_profit_targets[0]
    return {
        "symbol": handoff.instrument,
        "qty": canonical_decimal(quantity),
        "side": "sell" if handoff.side == "BUY" else "buy",
        "type": "limit",
        "time_in_force": handoff.time_in_force.lower(),
        "limit_price": canonical_decimal(target.price),
        "client_order_id": client_id,
        "order_class": "oco",
        "take_profit": {"limit_price": canonical_decimal(target.price)},
        "stop_loss": {"stop_price": canonical_decimal(handoff.stop_loss_price)},
    }


def serialize_target_exit(
    handoff: ApprovedTradeHandoff,
    client_id: str,
    quantity: Decimal,
    *,
    limit_price: Decimal,
    confirmed_filled: Decimal,
    open_position: Decimal,
    available_capacity: Decimal,
) -> dict[str, object]:
    """Serialize a modeled target exit from an approved target price."""

    if not limit_price.is_finite() or limit_price <= 0:
        raise Lane2ARejected("TARGET_PRICE_UNAUTHORIZED")
    require_exit_quantity(
        quantity,
        approved_quantity=handoff.quantity,
        confirmed_filled=confirmed_filled,
        open_position=open_position,
        available_capacity=available_capacity,
        whole_share=True,
    )
    return {
        "symbol": handoff.instrument,
        "qty": canonical_decimal(quantity),
        "side": "sell" if handoff.side == "BUY" else "buy",
        "type": "limit",
        "time_in_force": handoff.time_in_force.lower(),
        "limit_price": canonical_decimal(limit_price),
        "client_order_id": client_id,
        "order_class": SIMPLE_ORDER_CLASS,
    }


def serialize_close_exit(
    handoff: ApprovedTradeHandoff,
    client_id: str,
    quantity: Decimal,
    *,
    close_limit_price: Decimal | None = None,
    order_type: str | None = None,
    time_in_force: str | None = None,
    confirmed_filled: Decimal | None = None,
    open_position: Decimal | None = None,
    available_capacity: Decimal | None = None,
) -> dict[str, object]:
    """Serialize a timed close only with independently approved close economics."""

    if close_limit_price is None:
        raise Lane2ARejected("TIMED_CLOSE_PRICE_UNAUTHORIZED")
    if order_type is None or order_type not in SUPPORTED_EXIT_TYPES:
        raise Lane2ARejected("TIMED_CLOSE_ORDER_TYPE_UNAUTHORIZED")
    if time_in_force is None or time_in_force not in SUPPORTED_EXIT_TIF:
        raise Lane2ARejected("TIMED_CLOSE_TIF_UNAUTHORIZED")
    if not close_limit_price.is_finite() or close_limit_price <= 0:
        raise Lane2ARejected("TIMED_CLOSE_PRICE_UNAUTHORIZED")
    filled = handoff.quantity if confirmed_filled is None else confirmed_filled
    opened = filled if open_position is None else open_position
    available = opened if available_capacity is None else available_capacity
    require_exit_quantity(
        quantity,
        approved_quantity=handoff.quantity,
        confirmed_filled=filled,
        open_position=opened,
        available_capacity=available,
        whole_share=True,
    )
    return {
        "symbol": handoff.instrument,
        "qty": canonical_decimal(quantity),
        "side": "sell" if handoff.side == "BUY" else "buy",
        "type": "limit",
        "time_in_force": time_in_force.lower(),
        "limit_price": canonical_decimal(close_limit_price),
        "client_order_id": client_id,
        "order_class": SIMPLE_ORDER_CLASS,
    }


def order_class_of(request: dict[str, object]) -> str:
    raw = request.get("order_class", SIMPLE_ORDER_CLASS)
    return str(raw or SIMPLE_ORDER_CLASS)
