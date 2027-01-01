"""Alpaca PAPER order-dispatch source. Operational invocation is gated.

Request construction and response validation are local. Generic
``classify_route`` remains fail-closed for PAPER POST. Production POST is
reachable only through ``authorize_production_order_route`` after the
operational gate and application-role certification. A caller boolean or
PAPER hostname cannot open this path. Synthetic transport is an in-memory
boundary and cannot open a network connection.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from decimal import Decimal

from swingtrade.alpaca_paper_account_runtime import (
    MAX_BODY,
    TIMEOUT_SECONDS,
    build_controlled_opener,
    load_privileged_credentials,
)
from swingtrade.alpaca_paper_campaign import LIVE_HOST, PAPER_HOST, classify_route
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import (
    ApprovedOrder,
    application_role_certified,
    classify_broker_response,
    operational_order_gate,
)
from swingtrade.alpaca_paper_order_sim import SYMBOL

PAPER_ORDER_URL = f"https://{PAPER_HOST}/v2/orders"
PAPER_LOOKUP_URL = f"https://{PAPER_HOST}/v2/orders:by_client_order_id"
DISPATCH_SOURCE_IMPLEMENTED = True
OPERATIONAL_INVOCATION = "GATED"
PROVIDER_TRANSPORT_IMPLEMENTED = True


def authorize_production_order_route(method: str, url: str) -> str:
    """Authorize one production PAPER POST after operational gates.

    Generic ``classify_route`` remains fail-closed for every caller. Supplying
    the PAPER hostname is not POST authority.
    """

    operational_order_gate()
    if not application_role_certified():
        raise GrantError("RUNTIME_ROLE_UNCERTIFIED")
    if type(method) is not str or type(url) is not str:
        raise GrantError("ROUTE_DENIED")
    host, separator, _remainder = url.removeprefix("https://").partition("/")
    if separator != "/" or host == LIVE_HOST:
        raise GrantError("LIVE_HOST_DENIED" if host == LIVE_HOST else "ROUTE_DENIED")
    if host != PAPER_HOST or method != "POST" or url != PAPER_ORDER_URL:
        raise GrantError("ROUTE_DENIED")
    return "ORDER"


def require_production_dispatch_ready(*, credentials_required: bool) -> None:
    """Refuse production mutation until dispatch, route, and credentials are ready."""

    authorize_production_order_route("POST", PAPER_ORDER_URL)
    if not credentials_required:
        return
    from swingtrade.alpaca_paper_one_time_enrollment import broker_targets_present

    if not broker_targets_present():
        raise GrantError("CREDENTIAL_UNAVAILABLE")


class SyntheticPaperTransport:
    """In-memory PAPER provider boundary. This class has no network method."""

    synthetic_boundary = True

    def __init__(
        self,
        responder: Callable[[dict[str, str]], Mapping[str, object]],
        *,
        fault: str | None = None,
    ) -> None:
        self.calls: list[dict[str, str]] = []
        self._responder = responder
        self._fault = fault

    def exchange(self, request: dict[str, str]) -> Mapping[str, object]:
        self.calls.append(dict(request))
        if self._fault == "timeout":
            raise TimeoutError
        return self._responder(request)

    def __call__(self, method: str, url: str, payload: bytes) -> Mapping[str, object]:
        if type(method) is not str or type(url) is not str:
            raise GrantError("ROUTE_DENIED")
        host, separator, _remainder = url.removeprefix("https://").partition("/")
        if separator != "/" or host == LIVE_HOST:
            raise GrantError("LIVE_HOST_DENIED" if host == LIVE_HOST else "ROUTE_DENIED")
        if host != PAPER_HOST or method != "POST" or url != PAPER_ORDER_URL:
            raise GrantError("ROUTE_DENIED")
        body = json.loads(payload.decode("utf-8"))
        if type(body) is not dict:
            raise GrantError("REQUEST_REJECTED")
        request = {str(key): str(value) for key, value in body.items()}
        return self.exchange(request)


def paper_https_order_transport(method: str, url: str, payload: bytes) -> Mapping[str, object]:
    """Authenticated PAPER HTTPS transport. Production gates run before custody."""

    authorize_production_order_route(method, url)
    key, secret = load_privileged_credentials()
    request = urllib.request.Request(url, data=payload, method="POST")
    request.add_header("APCA-API-KEY-ID", key.decode("ascii"))
    request.add_header("APCA-API-SECRET-KEY", secret.decode("ascii"))
    request.add_header("Content-Type", "application/json")
    opener = build_controlled_opener()
    try:
        with opener.open(request, timeout=TIMEOUT_SECONDS) as response:
            raw = response.read(MAX_BODY + 1)
    except TimeoutError:
        raise
    except urllib.error.URLError:
        raise GrantError("TRANSPORT_EXCEPTION") from None
    if len(raw) > MAX_BODY:
        raise GrantError("RESPONSE_TOO_LARGE")
    parsed = json.loads(raw.decode("utf-8"))
    if type(parsed) is not dict:
        raise GrantError("BROKER_RESPONSE_REJECTED")
    return parsed


def build_paper_order_request(
    order: ApprovedOrder, *, broker_client_order_id: str
) -> dict[str, object]:
    """Build the exact PAPER order body. This does not send it."""

    if order.host != PAPER_HOST or order.symbol != SYMBOL:
        raise GrantError("HOST_DENIED" if order.host != PAPER_HOST else "UNSUPPORTED_SYMBOL")
    from swingtrade.alpaca_paper_broker_identity import require_lane2_broker_client_order_id

    require_lane2_broker_client_order_id(broker_client_order_id)
    if order.side not in {"BUY", "SELL"}:
        raise GrantError("SHORT_SALE_DENIED")
    from swingtrade.alpaca_paper_broker_serialize import (
        LANE2A_PROTECTIVE_ROUTES_ENABLED,
        serialize_bracket,
        serialize_simple_limit_day,
        serialize_simple_market_sell,
    )
    from swingtrade.alpaca_paper_lifecycle import protection_complete

    if order.order_type == "MARKET":
        if order.side != "SELL" or order.limit_price is not None:
            raise GrantError("ORDER_TYPE_REJECTED")
        return serialize_simple_market_sell(
            symbol=order.symbol,
            quantity=order.quantity,
            client_order_id=broker_client_order_id,
            host=order.host,
        )
    if order.order_type != "LIMIT" or order.limit_price is None:
        raise GrantError("ORDER_TYPE_REJECTED")
    stop_price = order.stop_price
    take_profit_limit = order.take_profit_limit
    if protection_complete(order) and stop_price is not None and take_profit_limit is not None:
        if not LANE2A_PROTECTIVE_ROUTES_ENABLED:
            raise GrantError("PROTECTIVE_ROUTES_DISABLED")
        return serialize_bracket(
            symbol=order.symbol,
            quantity=order.quantity,
            side=order.side,
            client_order_id=broker_client_order_id,
            take_profit_limit=take_profit_limit,
            stop_price=stop_price,
            entry_type="limit",
            limit_price=order.limit_price,
            time_in_force="day",
            host=order.host,
        )
    if order.stop_price is not None or order.take_profit_limit is not None:
        raise GrantError("PROTECTION_INCOMPLETE")
    body = serialize_simple_limit_day(
        symbol=order.symbol,
        quantity=order.quantity,
        side=order.side,
        limit_price=order.limit_price,
        client_order_id=broker_client_order_id,
        extended_hours=False,
        host=order.host,
    )
    # Current certified LIMIT DAY dispatch omits the default-false field.
    body.pop("extended_hours", None)
    return body


def paper_order_lookup_url(broker_client_order_id: str) -> str:
    """Authorized status lookup URL. This function does not fetch."""

    if broker_client_order_id == "":
        raise GrantError("CLIENT_ORDER_ID_REJECTED")
    return f"{PAPER_LOOKUP_URL}?client_order_id={broker_client_order_id}"


def validate_paper_order_response(
    response: Mapping[str, object],
    *,
    broker_client_order_id: str,
    quantity: Decimal,
) -> tuple[str, Decimal | None, str | None]:
    """Validate identity, economics, and provider order id."""

    outcome, fill = classify_broker_response(
        response,
        expected_client_order_id=broker_client_order_id,
        expected_symbol=SYMBOL,
        expected_quantity=quantity,
    )
    provider_id = response.get("id")
    if provider_id is not None and (type(provider_id) is not str or provider_id == ""):
        raise GrantError("BROKER_IDENTITY_CONFLICT")
    return outcome, fill, provider_id if type(provider_id) is str else None


def dispatch_paper_order(
    order: ApprovedOrder,
    *,
    broker_client_order_id: str,
    transport: Callable[[str, str, bytes], Mapping[str, object]] | None = None,
) -> Mapping[str, object]:
    """Production POST. The durability gate and route classifier run first."""

    authorize_production_order_route("POST", PAPER_ORDER_URL)
    if transport is None:
        transport = paper_https_order_transport
    if type(transport) is SyntheticPaperTransport:
        raise GrantError("SYNTHETIC_BOUNDARY_REQUIRED")
    body = build_paper_order_request(order, broker_client_order_id=broker_client_order_id)
    encoded = json.dumps(body, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return transport("POST", PAPER_ORDER_URL, encoded)


def dispatch_synthetic_paper_order(
    order: ApprovedOrder,
    *,
    broker_client_order_id: str,
    transport: SyntheticPaperTransport,
) -> Mapping[str, object]:
    """Synthetic provider exchange. This is not operational authorization."""

    if type(transport) is not SyntheticPaperTransport:
        raise GrantError("SYNTHETIC_BOUNDARY_REQUIRED")
    body = build_paper_order_request(order, broker_client_order_id=broker_client_order_id)
    encoded = json.dumps(body, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return transport("POST", PAPER_ORDER_URL, encoded)


def reconcile_paper_order(
    *,
    broker_client_order_id: str,
    transport: Callable[[str, str], Mapping[str, object]] | None = None,
) -> Mapping[str, object]:
    """Status lookup stays closed until the same operational gates pass."""

    operational_order_gate()
    url = paper_order_lookup_url(broker_client_order_id)
    classify_route("GET", url)
    if transport is None:
        raise GrantError("TRANSPORT_ABSENT")
    return transport("GET", url)


def rehearse_fixture_exchange(
    transport: Callable[[dict[str, object]], Mapping[str, object]],
    order: ApprovedOrder,
    *,
    broker_client_order_id: str,
) -> tuple[str, Decimal | None, str | None]:
    """Offline fixture exchange. This is not an authenticated Alpaca request."""

    request = build_paper_order_request(order, broker_client_order_id=broker_client_order_id)
    response = transport(request)
    return validate_paper_order_response(
        response,
        broker_client_order_id=broker_client_order_id,
        quantity=order.quantity,
    )
