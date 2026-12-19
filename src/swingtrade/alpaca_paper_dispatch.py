"""Alpaca PAPER order-dispatch source. Operational invocation stays denied.

Request construction and response validation are local. The production entry
calls the existing durability stop and route classifier before any credential
read or network connection. A caller boolean cannot open this path.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from decimal import Decimal

from swingtrade.alpaca_paper_campaign import PAPER_HOST, classify_route
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import (
    ApprovedOrder,
    application_role_certified,
    classify_broker_response,
    operational_order_gate,
)
from swingtrade.alpaca_paper_order_sim import SYMBOL
from swingtrade.persistence import canonical_decimal

PAPER_ORDER_URL = f"https://{PAPER_HOST}/v2/orders"
PAPER_LOOKUP_URL = f"https://{PAPER_HOST}/v2/orders:by_client_order_id"
DISPATCH_SOURCE_IMPLEMENTED = True
OPERATIONAL_INVOCATION = "DENIED"


def build_paper_order_request(
    order: ApprovedOrder, *, broker_client_order_id: str
) -> dict[str, str]:
    """Build the exact PAPER limit-order body. This does not send it."""

    if order.host != PAPER_HOST or order.symbol != SYMBOL:
        raise GrantError("HOST_DENIED" if order.host != PAPER_HOST else "UNSUPPORTED_SYMBOL")
    if broker_client_order_id == "" or not broker_client_order_id.startswith("lane2"):
        raise GrantError("CLIENT_ORDER_ID_REJECTED")
    return {
        "symbol": order.symbol,
        "qty": canonical_decimal(order.quantity),
        "side": "buy",
        "type": "limit",
        "time_in_force": "day",
        "limit_price": canonical_decimal(order.limit_price),
        "client_order_id": broker_client_order_id,
    }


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

    operational_order_gate()
    if not application_role_certified():
        raise GrantError("RUNTIME_ROLE_UNCERTIFIED")
    classify_route("POST", PAPER_ORDER_URL)
    if transport is None:
        raise GrantError("TRANSPORT_ABSENT")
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
    transport: Callable[[dict[str, str]], Mapping[str, object]],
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
