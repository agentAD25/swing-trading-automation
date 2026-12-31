"""Typed PAPER observations. Parsing does not open a socket or print a body."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from swingtrade.alpaca_paper_broker_read import (
    BrokerReadError,
    _explicit_timestamp,
    _lane2_id,
    _order_token,
)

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


class NestedLegObservation:
    """One authenticated nested broker child. Caller-created legs are not proof."""

    __slots__ = (
        "broker_order_id",
        "client_order_id",
        "filled_avg_price",
        "filled_qty",
        "order_type",
        "qty",
        "side",
        "status",
        "symbol",
    )

    def __init__(
        self,
        *,
        broker_order_id: str,
        client_order_id: str,
        symbol: str | None,
        side: str | None,
        order_type: str | None,
        qty: Decimal,
        filled_qty: Decimal,
        status: str,
        filled_avg_price: Decimal | None,
    ) -> None:
        self.broker_order_id = broker_order_id
        self.client_order_id = client_order_id
        self.symbol = symbol
        self.side = side
        self.order_type = order_type
        self.qty = qty
        self.filled_qty = filled_qty
        self.status = status
        self.filled_avg_price = filled_avg_price

    def as_payload(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "id": self.broker_order_id,
            "client_order_id": self.client_order_id,
            "qty": format(self.qty, "f"),
            "filled_qty": format(self.filled_qty, "f"),
            "status": self.status,
        }
        if self.symbol is not None:
            payload["symbol"] = self.symbol
        if self.side is not None:
            payload["side"] = self.side
        if self.order_type is not None:
            payload["type"] = self.order_type
        if self.filled_avg_price is not None:
            payload["filled_avg_price"] = format(self.filled_avg_price, "f")
        return payload

    def __repr__(self) -> str:
        return "NestedLegObservation()"


class ClockObservation:
    """One market-clock reading bound to the session that observed it."""

    __slots__ = ("account_id", "campaign_id", "is_open", "observed_at", "provider_at", "session_id")

    def __init__(
        self,
        *,
        provider_at: datetime,
        is_open: bool,
        observed_at: datetime,
        session_id: str,
        campaign_id: str,
        account_id: str,
    ) -> None:
        self.provider_at = provider_at
        self.is_open = is_open
        self.observed_at = observed_at
        self.session_id = session_id
        self.campaign_id = campaign_id
        self.account_id = account_id

    def __repr__(self) -> str:
        return "ClockObservation()"


class AssetObservation:
    """One AAPL asset reading. Extra provider fields are not retained."""

    __slots__ = (
        "account_id",
        "active",
        "campaign_id",
        "observed_at",
        "session_id",
        "symbol",
        "tradable",
    )

    def __init__(
        self,
        *,
        symbol: str,
        active: bool,
        tradable: bool,
        observed_at: datetime,
        session_id: str,
        campaign_id: str,
        account_id: str,
    ) -> None:
        self.symbol = symbol
        self.active = active
        self.tradable = tradable
        self.observed_at = observed_at
        self.session_id = session_id
        self.campaign_id = campaign_id
        self.account_id = account_id

    def __repr__(self) -> str:
        return "AssetObservation()"


class OrderEvidence:
    """One open-order row. A lane2 prefix is not campaign ownership."""

    __slots__ = (
        "broker_order_id",
        "campaign_owned",
        "client_id_recognized",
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
        client_id_recognized: bool,
        open_order: bool,
    ) -> None:
        self.broker_order_id = broker_order_id
        self.client_order_id = client_order_id
        self.status = status
        self.qty = qty
        self.filled_qty = filled_qty
        self.client_id_recognized = client_id_recognized
        self.campaign_owned = False
        self.open_order = open_order

    def __repr__(self) -> str:
        return "OrderEvidence()"


class OrdersObservation:
    """Open-order inventory from one session. This is not a historical fill record."""

    __slots__ = (
        "account_id",
        "campaign_id",
        "historical_fills_included",
        "observed_at",
        "orders",
        "session_id",
        "unrecognized",
    )

    def __init__(
        self,
        *,
        orders: tuple[OrderEvidence, ...],
        unrecognized: bool,
        observed_at: datetime,
        session_id: str,
        campaign_id: str,
        account_id: str,
    ) -> None:
        self.orders = orders
        self.unrecognized = unrecognized
        self.observed_at = observed_at
        self.session_id = session_id
        self.campaign_id = campaign_id
        self.account_id = account_id
        self.historical_fills_included = False

    def __repr__(self) -> str:
        return "OrdersObservation()"


class PositionsObservation:
    """Position evidence. An unrelated position is not treated as campaign-owned."""

    __slots__ = (
        "account_id",
        "campaign_id",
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
        observed_at: datetime,
        session_id: str,
        campaign_id: str,
        account_id: str,
    ) -> None:
        self.symbol = symbol
        self.qty = qty
        self.flat = flat
        self.unexpected = unexpected
        self.campaign_owned = False
        self.observed_at = observed_at
        self.session_id = session_id
        self.campaign_id = campaign_id
        self.account_id = account_id

    def __repr__(self) -> str:
        return "PositionsObservation()"


def parse_clock(
    body: object,
    *,
    observed_at: datetime,
    session_id: str,
    campaign_id: str,
    account_id: str,
) -> ClockObservation:
    """Classify one clock document. A naive timestamp is rejected."""
    _require_session(observed_at, session_id, campaign_id, account_id)
    if not isinstance(body, dict) or type(body.get("is_open")) is not bool:
        raise BrokerReadError("MALFORMED_BODY")
    if not _explicit_timestamp(body.get("timestamp")):
        raise BrokerReadError("CLOCK_UNCONFIRMED")
    return ClockObservation(
        provider_at=_aware(str(body.get("timestamp"))),
        is_open=body["is_open"],
        observed_at=observed_at,
        session_id=session_id,
        campaign_id=campaign_id,
        account_id=account_id,
    )


def parse_asset(
    body: object,
    *,
    observed_at: datetime,
    session_id: str,
    campaign_id: str,
    account_id: str,
) -> AssetObservation:
    """Accept only an AAPL asset document. Other symbols are rejected."""
    _require_session(observed_at, session_id, campaign_id, account_id)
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
        campaign_id=campaign_id,
        account_id=account_id,
    )


def parse_orders(
    body: object,
    *,
    observed_at: datetime,
    session_id: str,
    campaign_id: str,
    account_id: str,
) -> OrdersObservation:
    """Classify open-order inventory. A lane2 prefix does not prove ownership."""
    _require_session(observed_at, session_id, campaign_id, account_id)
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
        if evidence.status == "submission_unknown" or not evidence.client_id_recognized:
            unrecognized = True
        found.append(evidence)
    return OrdersObservation(
        orders=tuple(found),
        unrecognized=unrecognized,
        observed_at=observed_at,
        session_id=session_id,
        campaign_id=campaign_id,
        account_id=account_id,
    )


def parse_positions(
    body: object,
    *,
    observed_at: datetime,
    session_id: str,
    campaign_id: str,
    account_id: str,
) -> PositionsObservation:
    """Classify positions. A quantity is not campaign-owned by itself."""
    _require_session(observed_at, session_id, campaign_id, account_id)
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
            observed_at=observed_at,
            session_id=session_id,
            campaign_id=campaign_id,
            account_id=account_id,
        )
    if len(body) != 1 or not isinstance(body[0], dict):
        return _unexpected(observed_at, session_id, campaign_id, account_id)
    item = body[0]
    if item.get("symbol") != "AAPL":
        return _unexpected(observed_at, session_id, campaign_id, account_id)
    try:
        qty = _decimal(item.get("qty"))
    except BrokerReadError:
        raise BrokerReadError("INVENTORY_UNCONFIRMED") from None
    if qty > Decimal("1"):
        return _unexpected(observed_at, session_id, campaign_id, account_id)
    return PositionsObservation(
        symbol="AAPL",
        qty=qty,
        flat=qty == 0,
        unexpected=False,
        observed_at=observed_at,
        session_id=session_id,
        campaign_id=campaign_id,
        account_id=account_id,
    )


def _unexpected(
    observed_at: datetime, session_id: str, campaign_id: str, account_id: str
) -> PositionsObservation:
    return PositionsObservation(
        symbol=None,
        qty=Decimal("0"),
        flat=False,
        unexpected=True,
        observed_at=observed_at,
        session_id=session_id,
        campaign_id=campaign_id,
        account_id=account_id,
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
    return OrderEvidence(
        broker_order_id=broker,
        client_order_id=client,
        status=status,
        qty=qty,
        filled_qty=filled,
        client_id_recognized=_lane2_id(client) and body.get("symbol") == "AAPL",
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


def _require_session(
    observed_at: datetime, session_id: str, campaign_id: str, account_id: str
) -> None:
    if (
        type(observed_at) is not datetime
        or observed_at.tzinfo is None
        or observed_at.utcoffset() is None
        or type(session_id) is not str
        or session_id == ""
    ):
        raise BrokerReadError("SESSION_UNATTESTED")
    if type(campaign_id) is not str or campaign_id == "":
        raise BrokerReadError("CAMPAIGN_IDENTITY_MISMATCH")
    if type(account_id) is not str or account_id == "":
        raise BrokerReadError("ACCOUNT_MISMATCH")


class IndividualOrderObservation:
    """One individual-order lookup. Provider facts stay distinct from local context.

    ``campaign_owned`` and ``historical_fills_included`` stay false. A matching
    lookup is not campaign ownership and is not a historical fill record.
    """

    __slots__ = (
        "account_id",
        "broker_order_id",
        "campaign_id",
        "campaign_owned",
        "client_order_id",
        "filled_at",
        "filled_avg_price",
        "filled_qty",
        "historical_fills_included",
        "lookup_identity",
        "nested_legs",
        "observed_at",
        "order_class",
        "order_type",
        "provider_created_at",
        "provider_updated_at",
        "qty",
        "route",
        "session_id",
        "side",
        "status",
        "symbol",
        "time_in_force",
    )

    def __init__(
        self,
        *,
        route: str,
        lookup_identity: str,
        client_order_id: str,
        broker_order_id: str,
        symbol: str | None,
        side: str | None,
        order_type: str | None,
        time_in_force: str | None,
        qty: Decimal,
        filled_qty: Decimal,
        status: str,
        provider_created_at: datetime | None,
        provider_updated_at: datetime | None,
        filled_at: datetime | None,
        filled_avg_price: Decimal | None,
        observed_at: datetime,
        session_id: str,
        campaign_id: str,
        account_id: str,
        order_class: str | None = None,
        nested_legs: tuple[NestedLegObservation, ...] = (),
    ) -> None:
        self.route = route
        self.lookup_identity = lookup_identity
        self.client_order_id = client_order_id
        self.broker_order_id = broker_order_id
        self.symbol = symbol
        self.side = side
        self.order_type = order_type
        self.time_in_force = time_in_force
        self.qty = qty
        self.filled_qty = filled_qty
        self.status = status
        self.provider_created_at = provider_created_at
        self.provider_updated_at = provider_updated_at
        self.filled_at = filled_at
        self.filled_avg_price = filled_avg_price
        self.observed_at = observed_at
        self.session_id = session_id
        self.campaign_id = campaign_id
        self.account_id = account_id
        self.order_class = order_class
        self.nested_legs = nested_legs
        self.campaign_owned = False
        self.historical_fills_included = False

    def __repr__(self) -> str:
        return "IndividualOrderObservation()"


def parse_individual_order(
    body: object,
    *,
    route: str,
    lookup_identity: str | None,
    observed_at: datetime,
    session_id: str,
    campaign_id: str,
    account_id: str,
) -> IndividualOrderObservation:
    """Type one already-fetched order document. Missing provider values stay absent."""
    _require_session(observed_at, session_id, campaign_id, account_id)
    if route not in {"order_client", "order_id"}:
        raise BrokerReadError("ROUTE_DENIED")
    if type(lookup_identity) is not str or lookup_identity == "":
        raise BrokerReadError("ORDER_UNCONFIRMED")
    if not isinstance(body, dict):
        raise BrokerReadError("MALFORMED_BODY")
    status = body.get("status")
    if type(status) is not str or status not in _KNOWN:
        raise BrokerReadError("MALFORMED_BODY")
    client = body.get("client_order_id")
    broker = body.get("id")
    if not _lane2_id(client):
        raise BrokerReadError("CLIENT_ORDER_ID_REJECTED")
    if not _order_token(broker):
        raise BrokerReadError("ORDER_ID_REJECTED")
    if route == "order_client" and client != lookup_identity:
        raise BrokerReadError("CLIENT_ORDER_MISMATCH")
    if route == "order_id" and broker != lookup_identity:
        raise BrokerReadError("ORDER_ID_MISMATCH")
    symbol = _supplied_symbol(body)
    side = _supplied_choice(body, "side", frozenset({"buy", "sell"}))
    order_type = _supplied_choice(
        body, "type", frozenset({"market", "limit", "stop", "stop_limit"})
    )
    time_in_force = _supplied_choice(
        body, "time_in_force", frozenset({"day", "gtc", "opg", "cls", "ioc", "fok"})
    )
    if "qty" not in body or body.get("qty") is None:
        raise BrokerReadError("ORDER_UNCONFIRMED")
    qty = _decimal(body.get("qty"))
    if qty <= 0:
        raise BrokerReadError("MALFORMED_BODY")
    if "filled_qty" not in body or body.get("filled_qty") is None:
        raise BrokerReadError("ORDER_UNCONFIRMED")
    filled = _decimal(body.get("filled_qty"))
    if filled > qty:
        raise BrokerReadError("FILLED_EXCEEDS_QTY")
    _status_quantity(status, qty, filled)
    created = _supplied_time(body, "created_at", observed_at)
    updated = _supplied_time(body, "updated_at", observed_at)
    filled_at = _supplied_time(body, "filled_at", observed_at)
    filled_avg_price = None
    if "filled_avg_price" in body and body.get("filled_avg_price") is not None:
        filled_avg_price = _decimal(body.get("filled_avg_price"))
        if filled_avg_price <= 0:
            raise BrokerReadError("MALFORMED_BODY")
    if created is not None and updated is not None and updated < created:
        raise BrokerReadError("TIMESTAMP_REJECTED")
    if created is not None and filled_at is not None and filled_at < created:
        raise BrokerReadError("TIMESTAMP_REJECTED")
    if filled == 0 and filled_at is not None:
        raise BrokerReadError("TIMESTAMP_REJECTED")
    order_class = _supplied_order_class(body)
    nested_legs = _supplied_nested_legs(body)
    return IndividualOrderObservation(
        route=route,
        lookup_identity=lookup_identity,
        client_order_id=str(client),
        broker_order_id=str(broker),
        symbol=symbol,
        side=side,
        order_type=order_type,
        time_in_force=time_in_force,
        qty=qty,
        filled_qty=filled,
        status=status,
        provider_created_at=created,
        provider_updated_at=updated,
        filled_at=filled_at,
        filled_avg_price=filled_avg_price,
        observed_at=observed_at,
        session_id=session_id,
        campaign_id=campaign_id,
        account_id=account_id,
        order_class=order_class,
        nested_legs=nested_legs,
    )


def nested_payload(observation: IndividualOrderObservation) -> dict[str, object]:
    """Rebuild an inspectable nested payload from one authenticated observation."""

    payload: dict[str, object] = {
        "id": observation.broker_order_id,
        "client_order_id": observation.client_order_id,
        "status": observation.status,
        "qty": format(observation.qty, "f"),
        "filled_qty": format(observation.filled_qty, "f"),
        "legs": [leg.as_payload() for leg in observation.nested_legs],
    }
    if observation.order_class is not None:
        payload["order_class"] = observation.order_class
    if observation.symbol is not None:
        payload["symbol"] = observation.symbol
    if observation.side is not None:
        payload["side"] = observation.side
    return payload


def _supplied_order_class(body: dict[str, object]) -> str | None:
    if "order_class" not in body or body.get("order_class") in {None, ""}:
        return None
    value = body.get("order_class")
    if type(value) is not str or value not in {"simple", "bracket", "oto", "oco"}:
        raise BrokerReadError("MALFORMED_BODY")
    return value


def _supplied_nested_legs(body: dict[str, object]) -> tuple[NestedLegObservation, ...]:
    if "legs" not in body or body.get("legs") is None:
        return ()
    legs = body.get("legs")
    if not isinstance(legs, list):
        raise BrokerReadError("MALFORMED_BODY")
    parsed: list[NestedLegObservation] = []
    seen: set[str] = set()
    for item in legs:
        if not isinstance(item, dict):
            raise BrokerReadError("MALFORMED_BODY")
        broker = item.get("id")
        client = item.get("client_order_id")
        status = item.get("status")
        if not _order_token(broker):
            raise BrokerReadError("ORDER_ID_REJECTED")
        if type(client) is not str or client == "" or not client.isascii() or len(client) > 128:
            raise BrokerReadError("CLIENT_ORDER_ID_REJECTED")
        if type(status) is not str or status == "":
            raise BrokerReadError("MALFORMED_BODY")
        if str(broker) in seen:
            raise BrokerReadError("MALFORMED_BODY")
        seen.add(str(broker))
        if "qty" not in item or item.get("qty") is None:
            raise BrokerReadError("ORDER_UNCONFIRMED")
        if "filled_qty" not in item or item.get("filled_qty") is None:
            raise BrokerReadError("ORDER_UNCONFIRMED")
        qty = _decimal(item.get("qty"))
        filled = _decimal(item.get("filled_qty"))
        if qty <= 0 or filled > qty:
            raise BrokerReadError("MALFORMED_BODY")
        average = None
        if "filled_avg_price" in item and item.get("filled_avg_price") is not None:
            average = _decimal(item.get("filled_avg_price"))
            if average <= 0:
                raise BrokerReadError("MALFORMED_BODY")
        parsed.append(
            NestedLegObservation(
                broker_order_id=str(broker),
                client_order_id=client,
                symbol=_supplied_symbol(item),
                side=_supplied_choice(item, "side", frozenset({"buy", "sell"})),
                order_type=_supplied_choice(
                    item, "type", frozenset({"market", "limit", "stop", "stop_limit"})
                ),
                qty=qty,
                filled_qty=filled,
                status=status,
                filled_avg_price=average,
            )
        )
    return tuple(parsed)


def _supplied_symbol(body: dict[str, object]) -> str | None:
    if "symbol" not in body or body.get("symbol") is None:
        return None
    symbol = body.get("symbol")
    if type(symbol) is not str or symbol == "":
        raise BrokerReadError("MALFORMED_BODY")
    if symbol != "AAPL":
        raise BrokerReadError("SYMBOL_REJECTED")
    return symbol


def _supplied_choice(body: dict[str, object], key: str, allowed: frozenset[str]) -> str | None:
    if key not in body or body.get(key) is None:
        return None
    value = body.get(key)
    if type(value) is not str or value not in allowed:
        raise BrokerReadError("MALFORMED_BODY")
    return value


def _supplied_time(body: dict[str, object], key: str, observed_at: datetime) -> datetime | None:
    if key not in body or body.get(key) is None:
        return None
    raw = body.get(key)
    if not _explicit_timestamp(raw):
        raise BrokerReadError("TIMESTAMP_REJECTED")
    parsed = _aware(str(raw))
    if parsed > observed_at + FRESHNESS:
        raise BrokerReadError("TIMESTAMP_REJECTED")
    return parsed


def _status_quantity(status: str, qty: Decimal, filled: Decimal) -> None:
    if status == "partially_filled" and not (Decimal("0") < filled < qty):
        raise BrokerReadError("MALFORMED_BODY")
    if status == "filled" and filled != qty:
        raise BrokerReadError("MALFORMED_BODY")
    if status in {"new", "pending_new", "accepted", "accepted_for_bidding"} and filled != 0:
        raise BrokerReadError("MALFORMED_BODY")
