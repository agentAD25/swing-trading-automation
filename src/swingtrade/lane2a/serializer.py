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


def serialize_oco_exit(
    handoff: ApprovedTradeHandoff, client_id: str, quantity: Decimal
) -> dict[str, object]:
    """Serialize a native OCO exit after a verified fill. Not two independent SELLs."""

    if handoff.stop_loss_price is None or len(handoff.take_profit_targets) != 1:
        raise Lane2ARejected("PROTECTION_INCOMPLETE")
    if quantity != handoff.quantity and quantity <= 0:
        raise Lane2ARejected("QUANTITY_REJECTED")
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


def serialize_close_exit(
    handoff: ApprovedTradeHandoff, client_id: str, quantity: Decimal
) -> dict[str, object]:
    """Serialize a timed close after resting protection has been resolved."""

    return {
        "symbol": handoff.instrument,
        "qty": canonical_decimal(quantity),
        "side": "sell" if handoff.side == "BUY" else "buy",
        "type": "limit",
        "time_in_force": handoff.time_in_force.lower(),
        "limit_price": canonical_decimal(handoff.entry_limit_price),
        "client_order_id": client_id,
        "order_class": SIMPLE_ORDER_CLASS,
    }


def order_class_of(request: dict[str, object]) -> str:
    raw = request.get("order_class", SIMPLE_ORDER_CLASS)
    return str(raw or SIMPLE_ORDER_CLASS)
