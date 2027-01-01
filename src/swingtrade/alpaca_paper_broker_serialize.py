"""Native Alpaca PAPER order serialization. This module never submits.

First-party payload rules, accessed 2026-12-30:
https://docs.alpaca.markets/reference/postorder
https://docs.alpaca.markets/docs/orders-at-alpaca

Equity ``order_class`` values are simple, bracket, oto, and oco.
``extended_hours`` is a JSON boolean and is valid only for LIMIT DAY or GTC.
Bracket, OTO, and OCO reject extended hours. Child stops stay inactive until
the parent is completely filled. An unactivated child is not live protection.
Protective serialization is engineering support. It is not a grant.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from swingtrade.alpaca_paper_campaign import LIVE_HOST, PAPER_HOST
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_order_sim import SYMBOL
from swingtrade.persistence import canonical_decimal

SIMPLE_LIMIT_FIELDS = frozenset(
    {
        "symbol",
        "qty",
        "side",
        "type",
        "time_in_force",
        "limit_price",
        "extended_hours",
        "client_order_id",
    }
)
SIMPLE_MARKET_FIELDS = frozenset(
    {
        "symbol",
        "qty",
        "side",
        "type",
        "time_in_force",
        "extended_hours",
        "client_order_id",
    }
)
BRACKET_FIELDS = frozenset(
    {
        "symbol",
        "qty",
        "side",
        "type",
        "time_in_force",
        "limit_price",
        "client_order_id",
        "order_class",
        "take_profit",
        "stop_loss",
        "extended_hours",
    }
)
OTO_FIELDS = frozenset(
    {
        "symbol",
        "qty",
        "side",
        "type",
        "time_in_force",
        "limit_price",
        "client_order_id",
        "order_class",
        "take_profit",
        "stop_loss",
        "extended_hours",
    }
)
OCO_FIELDS = frozenset(
    {
        "symbol",
        "qty",
        "side",
        "type",
        "time_in_force",
        "limit_price",
        "client_order_id",
        "order_class",
        "take_profit",
        "stop_loss",
    }
)
UNSUPPORTED_FIELDS = frozenset(
    {
        "notional",
        "trail_price",
        "trail_percent",
        "legs",
        "advanced_instructions",
        "position_intent",
        "event_outcome",
        "expires_at",
    }
)
NATIVE_ORDER_CLASSES = frozenset({"simple", "bracket", "oto", "oco", ""})
CHILD_STOP_TYPES = frozenset({"stop", "stop_limit"})
INACTIVE_CHILD_STATUSES = frozenset(
    {"held", "pending_new", "accepted", "new", "pending_replace"}
)
LIVE_CHILD_STATUSES = frozenset({"accepted", "new", "partially_filled"})
LANE2A_PROTECTIVE_ROUTES_ENABLED = False


@dataclass(frozen=True)
class SessionEligibility:
    """Queued regular-session work is distinct from extended-hours execution."""

    queued_regular_session: bool
    extended_hours_execution: bool
    reason: str


@dataclass(frozen=True)
class ChildOrderView:
    """One nested child. Status alone is not live protection."""

    role: str
    status: str
    order_type: str
    client_order_id: str
    broker_order_id: str
    live_protection: bool
    quantity: Decimal | None = None
    fill_quantity: Decimal | None = None


def require_protective_routes_disabled() -> None:
    """Protective broker routes stay closed until a later explicit grant."""

    if LANE2A_PROTECTIVE_ROUTES_ENABLED:
        raise GrantError("PROTECTIVE_FLAG_UNEXPECTED")
    raise GrantError("PROTECTIVE_ROUTES_DISABLED")


def classify_session_eligibility(
    *,
    order_type: str,
    time_in_force: str,
    extended_hours: bool,
    order_class: str = "simple",
    session: str,
) -> SessionEligibility:
    """Distinguish a queued regular-session order from extended-hours execution."""

    native_class = order_class or "simple"
    if native_class in {"bracket", "oto", "oco"} and extended_hours:
        raise GrantError("EXTENDED_HOURS_UNSUPPORTED")
    if extended_hours and (order_type != "limit" or time_in_force not in {"day", "gtc"}):
        raise GrantError("EXTENDED_HOURS_UNSUPPORTED")
    if session == "premarket":
        if extended_hours and order_type == "limit" and native_class in {"simple", ""}:
            return SessionEligibility(False, True, "EXTENDED_HOURS_ELIGIBLE")
        return SessionEligibility(True, False, "QUEUED_REGULAR_SESSION")
    if session == "regular":
        return SessionEligibility(False, False, "REGULAR_SESSION")
    if session in {"afterhours", "closed"}:
        if extended_hours and order_type == "limit" and native_class in {"simple", ""}:
            return SessionEligibility(False, True, "EXTENDED_HOURS_ELIGIBLE")
        return SessionEligibility(True, False, "QUEUED_NEXT_REGULAR_SESSION")
    raise GrantError("SESSION_REJECTED")


def serialize_simple_limit_day(
    *,
    symbol: str,
    quantity: Decimal,
    side: str,
    limit_price: Decimal,
    client_order_id: str,
    extended_hours: bool = False,
    host: str = PAPER_HOST,
) -> dict[str, object]:
    """Serialize one simple LIMIT DAY body. Extended hours stay boolean false by default."""

    _require_common(
        symbol=symbol,
        quantity=quantity,
        side=side,
        client_order_id=client_order_id,
        host=host,
    )
    if limit_price <= 0:
        raise GrantError("LIMIT_PRICE_REJECTED")
    body: dict[str, object] = {
        "symbol": symbol,
        "qty": canonical_decimal(quantity),
        "side": _side(side),
        "type": "limit",
        "time_in_force": "day",
        "limit_price": canonical_decimal(limit_price),
        "extended_hours": bool(extended_hours),
        "client_order_id": client_order_id,
    }
    _require_fields(body, SIMPLE_LIMIT_FIELDS)
    return body


def serialize_simple_market_sell(
    *,
    symbol: str,
    quantity: Decimal,
    client_order_id: str,
    host: str = PAPER_HOST,
) -> dict[str, object]:
    """Serialize the attended MARKET close body. Extended hours stay JSON false."""

    _require_common(
        symbol=symbol, quantity=quantity, side="SELL", client_order_id=client_order_id, host=host
    )
    body: dict[str, object] = {
        "symbol": symbol,
        "qty": canonical_decimal(quantity),
        "side": "sell",
        "type": "market",
        "time_in_force": "day",
        "extended_hours": False,
        "client_order_id": client_order_id,
    }
    _require_fields(body, SIMPLE_MARKET_FIELDS)
    return body


def serialize_bracket(
    *,
    symbol: str,
    quantity: Decimal,
    side: str,
    client_order_id: str,
    take_profit_limit: Decimal,
    stop_price: Decimal,
    entry_type: str = "limit",
    limit_price: Decimal | None = None,
    stop_limit: Decimal | None = None,
    time_in_force: str = "day",
    host: str = PAPER_HOST,
) -> dict[str, object]:
    """Serialize a native bracket. Children stay inactive until the parent fills."""

    _require_common(
        symbol=symbol,
        quantity=quantity,
        side=side,
        client_order_id=client_order_id,
        host=host,
    )
    _require_tif(time_in_force)
    _require_whole_share(quantity)
    if take_profit_limit <= 0 or stop_price <= 0:
        raise GrantError("PROTECTION_INCOMPLETE")
    if side == "BUY" and take_profit_limit <= stop_price:
        raise GrantError("BRACKET_PRICE_REJECTED")
    if side == "SELL" and take_profit_limit >= stop_price:
        raise GrantError("BRACKET_PRICE_REJECTED")
    body: dict[str, object] = {
        "symbol": symbol,
        "qty": canonical_decimal(quantity),
        "side": _side(side),
        "type": _entry_type(entry_type),
        "time_in_force": time_in_force,
        "client_order_id": client_order_id,
        "order_class": "bracket",
        "take_profit": {"limit_price": canonical_decimal(take_profit_limit)},
        "stop_loss": _stop_loss(stop_price, stop_limit),
        "extended_hours": False,
    }
    if body["type"] == "limit":
        if limit_price is None or limit_price <= 0:
            raise GrantError("LIMIT_PRICE_REQUIRED")
        body["limit_price"] = canonical_decimal(limit_price)
    _require_fields(body, BRACKET_FIELDS, optional={"limit_price"})
    return body


def serialize_oto(
    *,
    symbol: str,
    quantity: Decimal,
    side: str,
    client_order_id: str,
    entry_type: str = "limit",
    limit_price: Decimal | None = None,
    take_profit_limit: Decimal | None = None,
    stop_price: Decimal | None = None,
    stop_limit: Decimal | None = None,
    time_in_force: str = "day",
    host: str = PAPER_HOST,
) -> dict[str, object]:
    """Serialize a native OTO. Exactly one protective child is required."""

    _require_common(
        symbol=symbol,
        quantity=quantity,
        side=side,
        client_order_id=client_order_id,
        host=host,
    )
    _require_tif(time_in_force)
    _require_whole_share(quantity)
    if (take_profit_limit is None) == (stop_price is None):
        raise GrantError("OTO_CHILD_REQUIRED")
    body: dict[str, object] = {
        "symbol": symbol,
        "qty": canonical_decimal(quantity),
        "side": _side(side),
        "type": _entry_type(entry_type),
        "time_in_force": time_in_force,
        "client_order_id": client_order_id,
        "order_class": "oto",
        "extended_hours": False,
    }
    if body["type"] == "limit":
        if limit_price is None or limit_price <= 0:
            raise GrantError("LIMIT_PRICE_REQUIRED")
        body["limit_price"] = canonical_decimal(limit_price)
    if take_profit_limit is not None:
        if take_profit_limit <= 0:
            raise GrantError("PROTECTION_INCOMPLETE")
        body["take_profit"] = {"limit_price": canonical_decimal(take_profit_limit)}
    if stop_price is not None:
        if stop_price <= 0:
            raise GrantError("PROTECTION_INCOMPLETE")
        body["stop_loss"] = _stop_loss(stop_price, stop_limit)
    _require_fields(body, OTO_FIELDS, optional={"limit_price", "take_profit", "stop_loss"})
    return body


def serialize_oco(
    *,
    symbol: str,
    quantity: Decimal,
    side: str,
    client_order_id: str,
    take_profit_limit: Decimal,
    stop_price: Decimal,
    stop_limit: Decimal | None = None,
    time_in_force: str = "day",
    host: str = PAPER_HOST,
) -> dict[str, object]:
    """Serialize a native OCO exit pair. Type is always limit."""

    _require_common(
        symbol=symbol,
        quantity=quantity,
        side=side,
        client_order_id=client_order_id,
        host=host,
    )
    _require_tif(time_in_force)
    _require_whole_share(quantity)
    if take_profit_limit <= 0 or stop_price <= 0:
        raise GrantError("PROTECTION_INCOMPLETE")
    body: dict[str, object] = {
        "symbol": symbol,
        "qty": canonical_decimal(quantity),
        "side": _side(side),
        "type": "limit",
        "time_in_force": time_in_force,
        "limit_price": canonical_decimal(take_profit_limit),
        "client_order_id": client_order_id,
        "order_class": "oco",
        "take_profit": {"limit_price": canonical_decimal(take_profit_limit)},
        "stop_loss": _stop_loss(stop_price, stop_limit),
    }
    _require_fields(body, OCO_FIELDS)
    return body


def recover_order_class(payload: Mapping[str, object]) -> str:
    """Recover the provider-native order class from a broker payload."""

    raw = payload.get("order_class")
    if raw in {None, ""}:
        return "simple"
    if type(raw) is not str or raw not in NATIVE_ORDER_CLASSES:
        raise GrantError("ORDER_CLASS_REJECTED")
    return "simple" if raw == "" else raw


def inspect_child_orders(
    payload: Mapping[str, object],
    *,
    parent_filled: bool,
) -> tuple[ChildOrderView, ...]:
    """Inspect nested provider children. An unactivated stop is not live protection."""

    legs = payload.get("legs")
    if legs is None:
        return ()
    if not isinstance(legs, list):
        raise GrantError("CHILD_ORDER_MALFORMED")
    views: list[ChildOrderView] = []
    for item in legs:
        if not isinstance(item, dict):
            raise GrantError("CHILD_ORDER_MALFORMED")
        status = str(item.get("status") or "")
        order_type = str(item.get("type") or "")
        role = _child_role(item)
        live = (
            parent_filled
            and status in LIVE_CHILD_STATUSES
            and status not in {"held", "pending_new"}
        )
        if not parent_filled:
            live = False
        views.append(
            ChildOrderView(
                role=role,
                status=status,
                order_type=order_type,
                client_order_id=str(item.get("client_order_id") or ""),
                broker_order_id=str(item.get("id") or ""),
                live_protection=live,
                quantity=_optional_child_decimal(item.get("qty")),
                fill_quantity=_optional_child_decimal(item.get("filled_qty")),
            )
        )
    return tuple(views)


def describe_child_stop_protection(
    children: tuple[ChildOrderView, ...],
    *,
    parent_filled: bool,
) -> str:
    """Never describe an unactivated child stop as live protection."""

    stops = [child for child in children if child.role == "stop_loss"]
    if not parent_filled:
        return "PROTECTION_PENDING"
    if not stops:
        return "PROTECTION_GAP"
    if any(child.live_protection for child in stops):
        return "PROTECTED"
    return "PROTECTION_GAP"


def _require_common(
    *,
    symbol: str,
    quantity: Decimal,
    side: str,
    client_order_id: str,
    host: str,
) -> None:
    if host == LIVE_HOST:
        raise GrantError("LIVE_HOST_DENIED")
    if host != PAPER_HOST:
        raise GrantError("HOST_DENIED")
    if symbol != SYMBOL:
        raise GrantError("UNSUPPORTED_SYMBOL")
    if quantity <= 0:
        raise GrantError("QUANTITY_REJECTED")
    if side not in {"BUY", "SELL"}:
        raise GrantError("SHORT_SALE_DENIED")
    from swingtrade.alpaca_paper_broker_identity import require_lane2_broker_client_order_id

    require_lane2_broker_client_order_id(client_order_id)


def _require_fields(
    body: Mapping[str, object],
    allowed: frozenset[str],
    *,
    optional: set[str] | None = None,
) -> None:
    extra = set(body) - allowed
    if extra or (UNSUPPORTED_FIELDS & set(body)):
        raise GrantError("BROKER_PAYLOAD_UNSUPPORTED")
    missing = allowed - set(body) - (optional or set())
    if missing:
        raise GrantError("BROKER_PAYLOAD_INCOMPLETE")
    if "extended_hours" in body and type(body["extended_hours"]) is not bool:
        raise GrantError("EXTENDED_HOURS_REJECTED")


def _require_tif(time_in_force: str) -> None:
    if time_in_force not in {"day", "gtc"}:
        raise GrantError("TIF_REJECTED")


def _require_whole_share(quantity: Decimal) -> None:
    if quantity != quantity.to_integral_value():
        raise GrantError("BRACKET_FRACTIONAL_UNSUPPORTED")


def _side(side: str) -> str:
    return "sell" if side == "SELL" else "buy"


def _entry_type(entry_type: str) -> str:
    value = entry_type.lower()
    if value not in {"limit", "market"}:
        raise GrantError("ORDER_TYPE_REJECTED")
    return value


def _stop_loss(stop_price: Decimal, stop_limit: Decimal | None) -> dict[str, str]:
    payload = {"stop_price": canonical_decimal(stop_price)}
    if stop_limit is not None:
        if stop_limit <= 0:
            raise GrantError("PROTECTION_INCOMPLETE")
        payload["limit_price"] = canonical_decimal(stop_limit)
    return payload


def _optional_child_decimal(value: object) -> Decimal | None:
    if value in {None, ""}:
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise GrantError("CHILD_ORDER_MALFORMED") from None
    if parsed < 0:
        raise GrantError("CHILD_ORDER_MALFORMED")
    return parsed


def _child_role(item: Mapping[str, object]) -> str:
    order_type = str(item.get("type") or "")
    order_class = str(item.get("order_class") or "")
    if order_type in CHILD_STOP_TYPES or order_class in {"stop_loss", "stop"}:
        return "stop_loss"
    if order_type == "limit":
        return "take_profit"
    return "unknown"
