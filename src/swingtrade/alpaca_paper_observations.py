"""Typed PAPER observations. Parsing does not open a socket or print a body."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from swingtrade.alpaca_paper_broker_read import BrokerReadError, _explicit_timestamp, _lane2_id

FRESHNESS = timedelta(minutes=2)
_OPEN = frozenset(
    {
        "new",
        "partially_filled",
        "accepted",
        "pending_new",
        "pending_cancel",
        "pending_replace",
        "accepted_for_bidding",
        "stopped",
        "calculated",
    }
)
_KNOWN = _OPEN | {
    "filled",
    "canceled",
    "expired",
    "replaced",
    "done_for_day",
    "rejected",
    "suspended",
    "submission_unknown",
}


class ClockObservation:
    """One market-clock reading bound to the session that observed it."""

    __slots__ = ("is_open", "observed_at", "provider_at", "session_id")

    def __init__(
        self,
        *,
        provider_at: datetime,
        is_open: bool,
        observed_at: datetime,
        session_id: str,
    ) -> None:
        self.provider_at = provider_at
        self.is_open = is_open
        self.observed_at = observed_at
        self.session_id = session_id

    def __repr__(self) -> str:
        return "ClockObservation()"


class AssetObservation:
    """One AAPL asset reading. Extra provider fields are not retained."""

    __slots__ = ("active", "observed_at", "session_id", "symbol", "tradable")

    def __init__(
        self,
        *,
        symbol: str,
        active: bool,
        tradable: bool,
        observed_at: datetime,
        session_id: str,
    ) -> None:
        self.symbol = symbol
        self.active = active
        self.tradable = tradable
        self.observed_at = observed_at
        self.session_id = session_id

    def __repr__(self) -> str:
        return "AssetObservation()"


class OrderEvidence:
    """One order row. The repr does not include identifiers."""

    __slots__ = (
        "broker_order_id",
        "campaign_owned",
        "client_order_id",
        "filled_qty",
        "open_order",
        "qty",
        "status",
    )

    def __init__(
        self,
        *,
        broker_order_id: str,
        client_order_id: str,
        status: str,
        qty: Decimal,
        filled_qty: Decimal,
        campaign_owned: bool,
        open_order: bool,
    ) -> None:
        self.broker_order_id = broker_order_id
        self.client_order_id = client_order_id
        self.status = status
        self.qty = qty
        self.filled_qty = filled_qty
        self.campaign_owned = campaign_owned
        self.open_order = open_order

    def __repr__(self) -> str:
        return "OrderEvidence()"


class OrdersObservation:
    """The order list from one session. Unrecognized rows are not campaign orders."""

    __slots__ = ("observed_at", "orders", "session_id", "unrecognized")

    def __init__(
        self,
        *,
        orders: tuple[OrderEvidence, ...],
        unrecognized: bool,
        observed_at: datetime,
        session_id: str,
    ) -> None:
        self.orders = orders
        self.unrecognized = unrecognized
        self.observed_at = observed_at
        self.session_id = session_id

    def __repr__(self) -> str:
        return "OrdersObservation()"


class PositionsObservation:
    """Position evidence. An unrelated position is not treated as campaign-owned."""

    __slots__ = (
        "campaign_owned",
        "flat",
        "observed_at",
        "qty",
        "session_id",
        "symbol",
        "unexpected",
    )

    def __init__(
        self,
        *,
        symbol: str | None,
        qty: Decimal,
        flat: bool,
        unexpected: bool,
        campaign_owned: bool,
        observed_at: datetime,
        session_id: str,
    ) -> None:
        self.symbol = symbol
        self.qty = qty
        self.flat = flat
        self.unexpected = unexpected
        self.campaign_owned = campaign_owned
        self.observed_at = observed_at
        self.session_id = session_id

    def __repr__(self) -> str:
        return "PositionsObservation()"


def parse_clock(body: object, *, observed_at: datetime, session_id: str) -> ClockObservation:
    """Classify one clock document. A naive timestamp is rejected."""
    _require_session(observed_at, session_id)
    if not isinstance(body, dict) or type(body.get("is_open")) is not bool:
        raise BrokerReadError("MALFORMED_BODY")
    if not _explicit_timestamp(body.get("timestamp")):
        raise BrokerReadError("CLOCK_UNCONFIRMED")
    return ClockObservation(
        provider_at=_aware(str(body.get("timestamp"))),
        is_open=body["is_open"],
        observed_at=observed_at,
        session_id=session_id,
    )


def parse_asset(body: object, *, observed_at: datetime, session_id: str) -> AssetObservation:
    """Accept only an AAPL asset document. Other symbols are rejected."""
    _require_session(observed_at, session_id)
    if not isinstance(body, dict) or body.get("symbol") != "AAPL":
        raise BrokerReadError("ASSET_REJECTED")
    if type(body.get("tradable")) is not bool or type(body.get("status")) is not str:
        raise BrokerReadError("MALFORMED_BODY")
    return AssetObservation(
        symbol="AAPL",
        active=body["status"] == "active",
        tradable=body["tradable"] is True,
        observed_at=observed_at,
        session_id=session_id,
    )


def parse_orders(body: object, *, observed_at: datetime, session_id: str) -> OrdersObservation:
    """Classify an order list. A duplicate or unknown row fails closed."""
    _require_session(observed_at, session_id)
    if not isinstance(body, list):
        raise BrokerReadError("MALFORMED_BODY")
    if len(body) > 32:
        raise BrokerReadError("RESPONSE_TOO_LARGE")
    found: list[OrderEvidence] = []
    seen: set[str] = set()
    unrecognized = False
    for item in body:
        evidence = _order(item)
        if evidence.client_order_id in seen:
            raise BrokerReadError("DUPLICATE_CLIENT_ORDER_ID")
        seen.add(evidence.client_order_id)
        if evidence.status == "submission_unknown" or not evidence.campaign_owned:
            unrecognized = True
        found.append(evidence)
    return OrdersObservation(
        orders=tuple(found),
        unrecognized=unrecognized,
        observed_at=observed_at,
        session_id=session_id,
    )


def parse_positions(
    body: object, *, observed_at: datetime, session_id: str
) -> PositionsObservation:
    """Classify positions. Only a flat book or one AAPL quantity is recognizable."""
    _require_session(observed_at, session_id)
    if not isinstance(body, list):
        raise BrokerReadError("MALFORMED_BODY")
    if len(body) > 32:
        raise BrokerReadError("RESPONSE_TOO_LARGE")
    if body == []:
        return PositionsObservation(
            symbol=None,
            qty=Decimal("0"),
            flat=True,
            unexpected=False,
            campaign_owned=False,
            observed_at=observed_at,
            session_id=session_id,
        )
    if len(body) != 1 or not isinstance(body[0], dict):
        return _unexpected(observed_at, session_id)
    item = body[0]
    if item.get("symbol") != "AAPL":
        return _unexpected(observed_at, session_id)
    try:
        qty = _decimal(item.get("qty"))
    except BrokerReadError:
        raise BrokerReadError("INVENTORY_UNCONFIRMED") from None
    if qty > Decimal("1"):
        return _unexpected(observed_at, session_id)
    return PositionsObservation(
        symbol="AAPL",
        qty=qty,
        flat=qty == 0,
        unexpected=False,
        campaign_owned=False,
        observed_at=observed_at,
        session_id=session_id,
    )


def _unexpected(observed_at: datetime, session_id: str) -> PositionsObservation:
    return PositionsObservation(
        symbol=None,
        qty=Decimal("0"),
        flat=False,
        unexpected=True,
        campaign_owned=False,
        observed_at=observed_at,
        session_id=session_id,
    )


def _order(body: object) -> OrderEvidence:
    if not isinstance(body, dict):
        raise BrokerReadError("MALFORMED_BODY")
    status = body.get("status")
    if type(status) is not str or status not in _KNOWN:
        raise BrokerReadError("MALFORMED_BODY")
    client = body.get("client_order_id")
    broker = body.get("id")
    if type(client) is not str or type(broker) is not str or broker == "":
        raise BrokerReadError("ORDER_UNCONFIRMED")
    raw_qty = body.get("qty")
    raw_filled = body.get("filled_qty")
    qty = _decimal(raw_qty) if raw_qty is not None else None
    filled = _decimal(raw_filled) if raw_filled is not None else Decimal("0")
    if qty is None:
        raise BrokerReadError("ORDER_UNCONFIRMED")
    owned = _lane2_id(client) and body.get("symbol") == "AAPL"
    return OrderEvidence(
        broker_order_id=broker,
        client_order_id=client,
        status=status,
        qty=qty,
        filled_qty=filled,
        campaign_owned=owned,
        open_order=status in _OPEN,
    )


def _decimal(value: object) -> Decimal:
    if type(value) is not str:
        raise BrokerReadError("MALFORMED_BODY")
    try:
        number = Decimal(value)
    except InvalidOperation:
        raise BrokerReadError("MALFORMED_BODY") from None
    if not number.is_finite() or number < 0:
        raise BrokerReadError("MALFORMED_BODY")
    return number


def _aware(value: str) -> datetime:
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise BrokerReadError("CLOCK_UNCONFIRMED")
    return parsed


def _require_session(observed_at: datetime, session_id: str) -> None:
    if (
        type(observed_at) is not datetime
        or observed_at.tzinfo is None
        or observed_at.utcoffset() is None
        or type(session_id) is not str
        or session_id == ""
    ):
        raise BrokerReadError("SESSION_UNATTESTED")
