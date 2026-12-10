"""Synthetic PAPER order checks. This module opens no order route.

The campaign decision is not effective. ``submit_campaign_order`` accepts no
caller transport and always stops. Synthetic observation uses an injected
fixture and the existing fixture classifier. A process-local journal is not
durable and is not tamper-proof. Lane 4 owns durable outbox persistence.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from decimal import Decimal

from swingtrade.alpaca_paper import PaperClassification, evaluate_paper_fixtures
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.domain import ExecutionMode, OrderIntent, Side

CAMPAIGN_NAME = "OPERATOR_LANE2_ALPACA_PAPER_VALIDATION_CAMPAIGN_AUTHORIZED"
SYMBOL = "AAPL"
MAX_QTY = Decimal("1")
MAX_NOTIONAL = Decimal("500")
MAX_OPEN = 1
MAX_NEW_PER_DAY = 3
MAX_NEW_CAMPAIGN = 8
MAX_POSITION = Decimal("1")
MAX_REPLACE_PER_DAY = 4
MAX_CANCEL_PER_DAY = 8
_FIELDS = frozenset({"client_order_id", "id", "status", "qty", "filled_qty", "remaining_qty"})
_LOCK = threading.Lock()


class _HttpStatus(Exception):
    def __init__(self, status: int) -> None:
        self.status = status


class ScriptedOrderTransport:
    """One injected fixture. It has no network method."""

    __slots__ = ("calls", "entered", "release", "_fault", "_fixture")

    def __init__(self, fixture: dict[str, object], *, fault: str | None = None) -> None:
        self.calls = 0
        self.entered = threading.Event()
        self.release = threading.Event()
        self._fault = fault
        self._fixture = fixture

    def exchange(self, request: dict[str, str]) -> dict[str, object]:
        self.calls += 1
        if self._fault == "timeout":
            raise TimeoutError
        if self._fault is not None and self._fault.startswith("http_"):
            raise _HttpStatus(int(self._fault[5:]))
        if self._fault == "wait":
            self.entered.set()
            self.release.wait(timeout=2)
        delivered = {
            key: value
            for key, value in self._fixture.items()
            if key in _FIELDS and key != "client_order_id"
        }
        delivered["client_order_id"] = request["client_order_id"]
        return delivered


@dataclass(frozen=True)
class OrderLifecycleResult:
    """One synthetic observation. Every execution flag stays false."""

    reason: str
    client_order_id: str
    intent_id: str
    idempotency_key: str
    broker_order_id: str | None
    status: str | None
    filled_qty: Decimal | None
    requested_qty: Decimal | None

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


def submit_campaign_order() -> None:
    """Privileged order entry. No argument can select a host or a transport."""
    from swingtrade.alpaca_paper_campaign import authorize_campaign

    authorize_campaign()
    raise GrantError("ORDER_DURABILITY_UNAVAILABLE")


def mutation_allowed(kind: str, count: int) -> None:
    """Refuse a replace or withdrawal that exceeds the dormant campaign ceiling."""
    if kind == "replace":
        ceiling = MAX_REPLACE_PER_DAY
    elif kind == "withdraw":
        ceiling = MAX_CANCEL_PER_DAY
    else:
        raise GrantError("MUTATION_REJECTED")
    if type(count) is not int or isinstance(count, bool) or count < 0 or count >= ceiling:
        raise GrantError("MUTATION_COUNT_REJECTED")


def observe_scripted(
    intent: OrderIntent,
    transport: ScriptedOrderTransport,
    journal: dict[str, OrderLifecycleResult],
    *,
    symbol: str,
    order_type: str,
    notional: Decimal,
    limit_price: Decimal | None = None,
    open_count: int = 0,
    day_count: int = 0,
    campaign_count: int = 0,
    position: Decimal = Decimal("0"),
    session_attested: bool = False,
    market_open: bool | None = None,
    inventory_known: bool = False,
    open_orders_known: bool = False,
) -> OrderLifecycleResult:
    """Classify one injected fixture. A repeated identity does not exchange again."""
    request = broker_request(
        intent,
        symbol=symbol,
        order_type=order_type,
        notional=notional,
        limit_price=limit_price,
        open_count=open_count,
        day_count=day_count,
        campaign_count=campaign_count,
        position=position,
        session_attested=session_attested,
        market_open=market_open,
        inventory_known=inventory_known,
        open_orders_known=open_orders_known,
    )
    client_order_id = request["client_order_id"]
    if type(transport) is not ScriptedOrderTransport:
        raise GrantError("SYNTHETIC_BOUNDARY_REQUIRED")
    with _LOCK:
        prior = journal.get(client_order_id)
        if prior is not None:
            if prior.reason in {"RECONCILE_BEFORE_RESUBMIT", "SUBMISSION_PENDING"}:
                raise GrantError("RECONCILE_REQUIRED")
            return prior
        journal[client_order_id] = _result(
            intent, client_order_id, "SUBMISSION_PENDING", None, None, None
        )
    try:
        fixture = transport.exchange(request)
    except TimeoutError:
        unknown = _result(intent, client_order_id, "RECONCILE_BEFORE_RESUBMIT", None, None, None)
        with _LOCK:
            journal[client_order_id] = unknown
        return unknown
    except _HttpStatus as error:
        reason, status_name, ambiguous = _http_outcome(error.status)
        stored = _result(
            intent,
            client_order_id,
            "RECONCILE_BEFORE_RESUBMIT" if ambiguous else reason,
            None,
            status_name,
            None,
            Decimal(request["qty"]),
        )
        with _LOCK:
            journal[client_order_id] = stored
        return stored
    evidence = evaluate_paper_fixtures([fixture])
    item = evidence[0]
    if item.classification is PaperClassification.REJECTED:
        reason = item.reason
    elif item.classification is PaperClassification.RECONCILE_BEFORE_RESUBMIT:
        reason = "RECONCILE_BEFORE_RESUBMIT"
    else:
        reason = item.classification.value
    result = _result(
        intent,
        client_order_id,
        reason,
        item.broker_order_id,
        item.status,
        item.filled_qty,
        item.qty,
    )
    with _LOCK:
        journal[client_order_id] = result
    return result


def reconcile_scripted(
    intent: OrderIntent,
    transport: ScriptedOrderTransport,
    journal: dict[str, OrderLifecycleResult],
    *,
    session_attested: bool,
) -> OrderLifecycleResult:
    """Resolve a stored client-order id. This does not start another submission."""
    client_order_id = _client_order_id(intent.idempotency_key)
    if type(transport) is not ScriptedOrderTransport:
        raise GrantError("SYNTHETIC_BOUNDARY_REQUIRED")
    if not session_attested:
        raise GrantError("SESSION_UNATTESTED")
    with _LOCK:
        prior = journal.get(client_order_id)
    if prior is None:
        raise GrantError("RECONCILE_REQUIRED")
    return _follow(intent, client_order_id, prior, transport, journal)


def cancel_scripted(
    intent: OrderIntent,
    transport: ScriptedOrderTransport,
    journal: dict[str, OrderLifecycleResult],
    *,
    session_attested: bool,
    withdraw_count: int,
) -> OrderLifecycleResult:
    """Simulate one targeted cancellation. No broker mutation is sent."""
    mutation_allowed("withdraw", withdraw_count)
    return _mutate(
        intent,
        transport,
        journal,
        session_attested=session_attested,
        expected=("canceled",),
    )


def replace_scripted(
    intent: OrderIntent,
    transport: ScriptedOrderTransport,
    journal: dict[str, OrderLifecycleResult],
    *,
    session_attested: bool,
    replace_count: int,
) -> OrderLifecycleResult:
    """Simulate one replacement of the same client-order id. No broker mutation is sent."""
    mutation_allowed("replace", replace_count)
    return _mutate(
        intent,
        transport,
        journal,
        session_attested=session_attested,
        expected=("new", "pending_new"),
    )


def _follow(
    intent: OrderIntent,
    client_order_id: str,
    prior: OrderLifecycleResult,
    transport: ScriptedOrderTransport,
    journal: dict[str, OrderLifecycleResult],
) -> OrderLifecycleResult:
    try:
        fixture = transport.exchange({"client_order_id": client_order_id, "qty": "1"})
    except TimeoutError:
        return _hold(intent, client_order_id, prior, journal)
    except _HttpStatus as error:
        reason, status_name, ambiguous = _http_outcome(error.status)
        held = _result(
            intent,
            client_order_id,
            "RECONCILE_BEFORE_RESUBMIT" if ambiguous else reason,
            prior.broker_order_id,
            status_name,
            prior.filled_qty,
            prior.requested_qty,
        )
        with _LOCK:
            journal[client_order_id] = held
        return held
    evidence = evaluate_paper_fixtures([fixture])
    item = evidence[0]
    if item.classification is PaperClassification.RECONCILE_BEFORE_RESUBMIT:
        return _hold(intent, client_order_id, prior, journal)
    if item.classification is PaperClassification.REJECTED:
        raise GrantError(item.reason)
    if _regressed(item.filled_qty, prior.filled_qty):
        raise GrantError("FILL_REGRESSION")
    if _broker_changed(prior.broker_order_id, item.broker_order_id):
        raise GrantError("BROKER_ORDER_MISMATCH")
    observed = _result(
        intent,
        client_order_id,
        item.classification.value,
        item.broker_order_id or prior.broker_order_id,
        item.status,
        item.filled_qty if item.filled_qty is not None else prior.filled_qty,
        item.qty if item.qty is not None else prior.requested_qty,
    )
    with _LOCK:
        journal[client_order_id] = observed
    return observed


def _mutate(
    intent: OrderIntent,
    transport: ScriptedOrderTransport,
    journal: dict[str, OrderLifecycleResult],
    *,
    session_attested: bool,
    expected: tuple[str, ...],
) -> OrderLifecycleResult:
    client_order_id = _client_order_id(intent.idempotency_key)
    if type(transport) is not ScriptedOrderTransport:
        raise GrantError("SYNTHETIC_BOUNDARY_REQUIRED")
    if not session_attested:
        raise GrantError("SESSION_UNATTESTED")
    with _LOCK:
        prior = journal.get(client_order_id)
    if prior is None or prior.reason == "RECONCILE_BEFORE_RESUBMIT":
        raise GrantError("RECONCILE_REQUIRED")
    if prior.status in {"filled", "canceled", "expired", "rejected"}:
        raise GrantError("ORDER_NOT_OPEN")
    try:
        fixture = transport.exchange({"client_order_id": client_order_id, "qty": "1"})
    except TimeoutError:
        _hold(intent, client_order_id, prior, journal)
        raise GrantError("RECONCILE_REQUIRED") from None
    except _HttpStatus as error:
        reason, _, ambiguous = _http_outcome(error.status)
        if ambiguous:
            _hold(intent, client_order_id, prior, journal)
            raise GrantError("RECONCILE_REQUIRED") from None
        raise GrantError(reason) from None
    evidence = evaluate_paper_fixtures([fixture])
    item = evidence[0]
    if item.classification is not PaperClassification.OBSERVED or item.status not in expected:
        raise GrantError("LIFECYCLE_STATUS_REJECTED")
    if _regressed(item.filled_qty, prior.filled_qty):
        raise GrantError("FILL_REGRESSION")
    if _broker_changed(prior.broker_order_id, item.broker_order_id):
        raise GrantError("BROKER_ORDER_MISMATCH")
    observed = _result(
        intent,
        client_order_id,
        item.classification.value,
        item.broker_order_id or prior.broker_order_id,
        item.status,
        item.filled_qty if item.filled_qty is not None else prior.filled_qty,
        item.qty if item.qty is not None else prior.requested_qty,
    )
    with _LOCK:
        journal[client_order_id] = observed
    return observed


def _regressed(filled: Decimal | None, prior: Decimal | None) -> bool:
    return filled is not None and prior is not None and filled < prior


def _broker_changed(prior: str | None, observed: str | None) -> bool:
    return prior is not None and observed not in {None, prior}


def _hold(
    intent: OrderIntent,
    client_order_id: str,
    prior: OrderLifecycleResult,
    journal: dict[str, OrderLifecycleResult],
) -> OrderLifecycleResult:
    held = _result(
        intent,
        client_order_id,
        "RECONCILE_BEFORE_RESUBMIT",
        prior.broker_order_id,
        "submission_unknown",
        prior.filled_qty,
        prior.requested_qty,
    )
    with _LOCK:
        journal[client_order_id] = held
    return held


def broker_request(
    intent: OrderIntent,
    *,
    symbol: str,
    order_type: str,
    notional: Decimal,
    limit_price: Decimal | None,
    open_count: int,
    day_count: int,
    campaign_count: int,
    position: Decimal,
    session_attested: bool,
    market_open: bool | None = None,
    inventory_known: bool = False,
    open_orders_known: bool = False,
) -> dict[str, str]:
    """Build one unsent request. Values outside the campaign envelope are refused."""
    if type(intent) is not OrderIntent:
        raise GrantError("INTENT_REJECTED")
    if intent.mode is not ExecutionMode.DRY_RUN:
        raise GrantError("MODE_REJECTED")
    if not session_attested:
        raise GrantError("SESSION_UNATTESTED")
    if market_open is not True:
        raise GrantError("MARKET_CLOSED" if market_open is False else "CLOCK_UNCONFIRMED")
    if not inventory_known:
        raise GrantError("INVENTORY_UNCONFIRMED")
    if not open_orders_known:
        raise GrantError("OPEN_ORDERS_UNCONFIRMED")
    if symbol != SYMBOL or intent.instrument_id != SYMBOL:
        raise GrantError("SYMBOL_REJECTED")
    if order_type != "limit":
        raise GrantError("ORDER_TYPE_REJECTED")
    if intent.quantity != MAX_QTY:
        raise GrantError("QUANTITY_REJECTED")
    if type(notional) is not Decimal or notional <= 0 or notional > MAX_NOTIONAL:
        raise GrantError("NOTIONAL_REJECTED")
    if type(limit_price) is not Decimal or limit_price <= 0 or limit_price > MAX_NOTIONAL:
        raise GrantError("LIMIT_REJECTED")
    if open_count < 0 or open_count >= MAX_OPEN:
        raise GrantError("OPEN_ORDER_REJECTED")
    if day_count < 0 or day_count >= MAX_NEW_PER_DAY:
        raise GrantError("DAY_COUNT_REJECTED")
    if campaign_count < 0 or campaign_count >= MAX_NEW_CAMPAIGN:
        raise GrantError("CAMPAIGN_COUNT_REJECTED")
    if position < 0 or position > MAX_POSITION:
        raise GrantError("POSITION_REJECTED")
    if intent.side is Side.BUY and position != 0:
        raise GrantError("POSITION_REJECTED")
    if intent.side is Side.SELL and position != MAX_POSITION:
        raise GrantError("POSITION_REJECTED")
    if intent.side is not Side.BUY and intent.side is not Side.SELL:
        raise GrantError("SIDE_REJECTED")
    client_order_id = _client_order_id(intent.idempotency_key)
    request = {
        "client_order_id": client_order_id,
        "extended_hours": "false",
        "qty": "1",
        "side": intent.side.value.lower(),
        "symbol": SYMBOL,
        "time_in_force": "day",
        "type": order_type,
    }
    if limit_price is not None:
        request["limit_price"] = format(limit_price, "f")
    return request


def _http_outcome(status: int) -> tuple[str, str, bool]:
    """Classify one HTTP status. 429 and 5xx stay ambiguous; other 4xx are terminal."""
    if status == 401:
        return "HTTP_401", "rejected", False
    if status == 403:
        return "HTTP_403", "rejected", False
    if status == 429:
        return "HTTP_429", "submission_unknown", True
    if 500 <= status <= 599:
        return "HTTP_5XX", "submission_unknown", True
    return "HTTP_STATUS_DENIED", "rejected", False


def broker_client_order_id(idempotency_key: str) -> str:
    """Alpaca client_order_id. This is lane2 plus the order-builder key, not coi1."""
    return _client_order_id(idempotency_key)


def _client_order_id(idempotency_key: str) -> str:
    if idempotency_key == "" or len(idempotency_key) > 100:
        raise GrantError("CLIENT_ORDER_ID_REJECTED")
    if any(not (char.isalnum() or char in {"-", "_"}) for char in idempotency_key):
        raise GrantError("CLIENT_ORDER_ID_REJECTED")
    return f"lane2{idempotency_key}"


def _result(
    intent: OrderIntent,
    client_order_id: str,
    reason: str,
    broker_order_id: str | None,
    status: str | None,
    filled_qty: Decimal | None,
    requested_qty: Decimal | None = None,
) -> OrderLifecycleResult:
    return OrderLifecycleResult(
        reason=reason,
        client_order_id=client_order_id,
        intent_id=intent.intent_id,
        idempotency_key=intent.idempotency_key,
        broker_order_id=broker_order_id,
        status=status,
        filled_qty=filled_qty,
        requested_qty=requested_qty,
    )
