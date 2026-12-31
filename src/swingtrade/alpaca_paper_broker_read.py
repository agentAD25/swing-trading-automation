"""Allowlisted PAPER reads other than the completed account GET.

Synthetic observation does not open a network connection. The production functions are
attended entries for the signed campaign. They do not submit, cancel, or
replace an order, and they do not reserve the account-read ledger.
"""

from __future__ import annotations

import json
import re
import sys
import urllib.error
import urllib.request
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from pathlib import Path

from swingtrade.alpaca_paper_account_runtime import (
    MAX_BODY,
    TIMEOUT_SECONDS,
    AccountRuntimeError,
    build_controlled_opener,
    load_privileged_credentials,
)
from swingtrade.alpaca_paper_campaign import (
    PAPER_HOST,
    VerifiedCampaign,
    authorize_campaign,
    classify_route,
    confirm_campaign,
    read_budget_allowed,
    require_attended_session,
)
from swingtrade.alpaca_paper_grant import GrantError, program_data_directory
from swingtrade.alpaca_paper_request_budget import (
    BROKER_DAILY_LIMIT,
    BROKER_LEDGER_ID,
    BoundLedger,
    BudgetError,
    _protect_ledger,
    expected_genesis,
)

_ACCOUNT_URL = f"https://{PAPER_HOST}/v2/account"
_ROUTES = frozenset(
    {"asset", "clock", "calendar", "orders", "positions", "order_client", "order_id"}
)
_ORDER_STATUS = frozenset(
    {
        "new",
        "partially_filled",
        "filled",
        "done_for_day",
        "canceled",
        "expired",
        "replaced",
        "pending_cancel",
        "pending_replace",
        "accepted",
        "pending_new",
        "accepted_for_bidding",
        "stopped",
        "rejected",
        "suspended",
        "calculated",
        "submission_unknown",
    }
)
OPERATIONAL_READS = ("clock", "asset", "orders", "positions")
CALENDAR_OPERATIONAL = False
_TIMESTAMP = re.compile(
    r"^(?P<date>\d{4}-\d{2}-\d{2})T(?P<time>\d{2}:\d{2}:\d{2})"
    r"(?:\.\d{1,9})?(?P<zone>Z|[+-]\d{2}:\d{2})$"
)


class BrokerReadError(RuntimeError):
    """Reason code only. The message does not carry a provider body."""

    def __init__(self, reason: str, retry_disposition: str = "NOT_RETRYABLE") -> None:
        self.reason = reason
        self.retry_disposition = retry_disposition
        super().__init__(reason)


class ReadClassification(StrEnum):
    ACCEPTED = "ACCEPTED"
    DENIED = "DENIED"


class BrokerReadDecision:
    """One read observation. Mutation flags stay closed."""

    __slots__ = ("classification", "observation", "reason", "retry_disposition")

    def __init__(
        self,
        classification: ReadClassification,
        reason: str,
        retry_disposition: str,
        observation: object | None = None,
    ) -> None:
        self.classification = classification
        self.reason = reason
        self.retry_disposition = retry_disposition
        self.observation = observation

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
        return "BrokerReadDecision()"


class ReadRetention:
    """Session labels for one already-fetched body. The repr carries no identifiers."""

    __slots__ = ("account_id", "campaign_id", "observed_at", "session_id")

    def __init__(
        self, *, observed_at: datetime, session_id: str, campaign_id: str, account_id: str
    ) -> None:
        self.observed_at = observed_at
        self.session_id = session_id
        self.campaign_id = campaign_id
        self.account_id = account_id

    def __repr__(self) -> str:
        return "ReadRetention()"


def attended_retention(
    *,
    session_started: datetime,
    observed_at: datetime,
    campaign_id: str,
    account_id: str,
) -> ReadRetention:
    """Bind several reads to one attended start. The start is not a copied label.

    The session id is the canonical start timestamp. A later observation time
    does not mint another session. This function does not read a campaign file
    and does not authorize the caller.
    """
    try:
        require_attended_session(session_started, observed_at)
    except GrantError as error:
        raise BrokerReadError(error.reason) from None
    if type(campaign_id) is not str or campaign_id == "":
        raise BrokerReadError("CAMPAIGN_IDENTITY_MISMATCH")
    if type(account_id) is not str or account_id == "":
        raise BrokerReadError("ACCOUNT_MISMATCH")
    return ReadRetention(
        observed_at=observed_at,
        session_id=session_started.strftime("%Y-%m-%dT%H:%M:%SZ"),
        campaign_id=campaign_id,
        account_id=account_id,
    )


class ScriptedBrokerTransport:
    """One injected response. It has no network method."""

    __slots__ = ("body", "calls", "fault", "last_url", "status")

    def __init__(self, body: object = None, *, status: int = 200, fault: str | None = None) -> None:
        self.status = status
        self.body = body
        self.fault = fault
        self.calls = 0
        self.last_url = ""

    def exchange(self, url: str) -> tuple[int, object, bool]:
        self.calls += 1
        self.last_url = url
        if self.fault == "timeout":
            raise TimeoutError
        if self.fault == "transport":
            raise OSError
        if self.fault == "redirect":
            return 302, None, True
        return self.status, self.body, False


class _BrokerGrant:
    """Budget identity for the broker-read ledger. It is not an account-read grant."""

    __slots__ = (
        "account_id",
        "activated_at",
        "daily_ceiling",
        "expires_at",
        "grant_id",
        "ledger_genesis",
        "ledger_id",
        "windows_sid",
        "_live",
    )

    def __init__(self, campaign: VerifiedCampaign) -> None:
        campaign.ensure()
        self._live = True
        self.account_id = campaign.account_id
        self.activated_at = campaign.activated_at
        self.expires_at = campaign.expires_at
        self.grant_id = campaign.grant_id
        self.windows_sid = campaign.windows_sid
        self.ledger_id = BROKER_LEDGER_ID
        self.daily_ceiling = BROKER_DAILY_LIMIT
        self.ledger_genesis = expected_genesis(self.grant_id, self.account_id, self.ledger_id)

    def ensure(self) -> None:
        if not self._live:
            raise BudgetError("LEDGER_BINDING_MISMATCH")


def broker_read_url(
    route: str, *, client_order_id: str | None = None, order_id: str | None = None
) -> str:
    """Build one allowlisted URL. The caller cannot supply a host or a query."""
    if route not in _ROUTES:
        raise BrokerReadError("ROUTE_DENIED")
    origin = f"https://{PAPER_HOST}"
    if route == "asset":
        url = f"{origin}/v2/assets/AAPL"
    elif route == "clock":
        url = f"{origin}/v2/clock"
    elif route == "calendar":
        # The bare path is allowlisted. Alpaca's full calendar exceeds the body cap,
        # and start/end query parameters are not allowlisted, so it is not operational.
        url = f"{origin}/v2/calendar"
    elif route == "orders":
        url = f"{origin}/v2/orders"
    elif route == "positions":
        url = f"{origin}/v2/positions"
    elif route == "order_client":
        if not _lane2_id(client_order_id):
            raise BrokerReadError("CLIENT_ORDER_ID_REJECTED")
        url = f"{origin}/v2/orders:by_client_order_id?client_order_id={client_order_id}"
    else:
        if not _order_token(order_id):
            raise BrokerReadError("ORDER_ID_REJECTED")
        url = f"{origin}/v2/orders/{order_id}?nested=true"
    if url == _ACCOUNT_URL or classify_route("GET", url) != "READ":
        raise BrokerReadError("ROUTE_DENIED")
    return url


def observe_broker_read(
    route: str,
    transport: ScriptedBrokerTransport,
    *,
    spent: int,
    client_order_id: str | None = None,
    order_id: str | None = None,
    retention: ReadRetention | None = None,
) -> BrokerReadDecision:
    """Classify one injected read. A non-200 does not cause a second exchange."""
    url = broker_read_url(route, client_order_id=client_order_id, order_id=order_id)
    try:
        read_budget_allowed("broker", spent)
    except GrantError as error:
        raise BrokerReadError(error.reason) from None
    if type(transport) is not ScriptedBrokerTransport:
        raise BrokerReadError("SYNTHETIC_BOUNDARY_REQUIRED")
    try:
        status, body, redirected = transport.exchange(url)
    except TimeoutError:
        raise BrokerReadError("TIMEOUT") from None
    except OSError:
        raise BrokerReadError("TRANSPORT_EXCEPTION") from None
    return _interpret(
        route,
        status,
        body,
        redirected,
        client_order_id=client_order_id,
        order_id=order_id,
        retention=retention,
    )


def observe_client_order(broker_client_order_id: str) -> object:
    """Read one PAPER order by client identity. This does not submit."""

    decision = read_paper_broker("order_client", client_order_id=broker_client_order_id)
    if decision.observation is None:
        raise BrokerReadError("ORDER_UNCONFIRMED")
    observation = decision.observation
    broker_order_id = str(getattr(observation, "broker_order_id", "") or "")
    nested_legs = getattr(observation, "nested_legs", ())
    if broker_order_id == "" or nested_legs:
        return observation
    try:
        nested = read_paper_broker("order_id", order_id=broker_order_id)
    except BrokerReadError:
        return observation
    nested_observation = nested.observation
    if nested_observation is None:
        return observation
    if str(getattr(nested_observation, "client_order_id", "") or "") != broker_client_order_id:
        raise BrokerReadError("CLIENT_ORDER_MISMATCH")
    if str(getattr(nested_observation, "broker_order_id", "") or "") != broker_order_id:
        raise BrokerReadError("ORDER_ID_MISMATCH")
    return nested_observation


def read_paper_broker(
    route: str, *, client_order_id: str | None = None, order_id: str | None = None
) -> BrokerReadDecision:
    """Attended broker read. The account GET and the account ledger are not used."""
    if route == "calendar":
        raise BrokerReadError("CALENDAR_NOT_OPERATIONAL")
    url = broker_read_url(route, client_order_id=client_order_id, order_id=order_id)
    grant = _campaign()
    _reserve_broker(grant)
    try:
        material = load_privileged_credentials()
    except AccountRuntimeError as error:
        raise BrokerReadError(error.reason) from None
    status, body, redirected = _exchange(url, material, grant)
    return _interpret(
        route,
        status,
        body,
        redirected,
        client_order_id=client_order_id,
        order_id=order_id,
        retention=_retention(grant),
    )


def ensure_broker_read_ledger() -> str:
    """Create the broker-read ledger when it is absent. An existing ledger is not reset."""
    directory = _broker_directory()
    if (directory / "ledger.json").exists():
        return "BROKER_LEDGER_PRESENT"
    initialize_broker_read_ledger()
    return "BROKER_LEDGER_INITIALIZED"


def initialize_broker_read_ledger() -> None:
    """Create the broker-read ledger once. This does not touch the account ledger."""
    grant = _BrokerGrant(_campaign())
    directory = _broker_directory()
    directory.mkdir(parents=True, exist_ok=True)
    BoundLedger(directory).initialize(grant, datetime.now(UTC))
    _protect_ledger(directory)


def _campaign() -> VerifiedCampaign:
    try:
        grant = authorize_campaign()
        confirm_campaign(grant)
    except GrantError as error:
        raise BrokerReadError(error.reason) from None
    return grant


def _reserve_broker(campaign: VerifiedCampaign) -> int:
    grant = _BrokerGrant(campaign)
    directory = _broker_directory()
    try:
        count = BoundLedger(directory).reserve(grant, datetime.now(UTC))
        _protect_ledger(directory)
    except BudgetError as error:
        raise BrokerReadError(error.reason) from None
    return count


def _broker_directory() -> Path:
    root = program_data_directory() / "swing-trading" / "alpaca-paper-broker-read"
    return root / BROKER_LEDGER_ID


def _exchange(
    url: str, material: tuple[bytes, bytes], grant: VerifiedCampaign
) -> tuple[int, object, bool]:
    if url == _ACCOUNT_URL:
        raise BrokerReadError("ACCOUNT_GET_NOT_USED")
    request = urllib.request.Request(url, method="GET")
    key, secret = material
    request.add_header("APCA-API-KEY-ID", key.decode("ascii"))
    request.add_header("APCA-API-SECRET-KEY", secret.decode("ascii"))
    opener = build_controlled_opener()
    try:
        confirm_campaign(grant)
    except GrantError as error:
        raise BrokerReadError(error.reason) from None
    if sys.platform != "win32":
        raise BrokerReadError("RUNTIME_PLATFORM_DENIED")
    try:
        # One attempt. A 429 or 5xx is returned to the caller and is not retried here.
        response = opener.open(request, timeout=TIMEOUT_SECONDS)
    except TimeoutError:
        raise BrokerReadError("TIMEOUT") from None
    except urllib.error.HTTPError as error:
        payload = error.read(MAX_BODY + 1)
        if len(payload) > MAX_BODY:
            raise BrokerReadError("RESPONSE_TOO_LARGE") from None
        return int(error.code), payload, False
    except urllib.error.URLError as error:
        if isinstance(error.reason, TimeoutError):
            raise BrokerReadError("TIMEOUT") from None
        raise BrokerReadError("TRANSPORT_EXCEPTION") from None
    if response is None:
        raise BrokerReadError("TRANSPORT_EXCEPTION")
    with response:
        payload = response.read(MAX_BODY + 1)
        status = int(response.status)
    if len(payload) > MAX_BODY:
        raise BrokerReadError("RESPONSE_TOO_LARGE")
    return status, payload, False


def _retention(grant: object) -> ReadRetention | None:
    """Bind one read to the attended session already checked on this grant.

    A grant that was not issued by campaign verification does not create a
    session. The session id is the attended start, not the time of this GET.
    """
    if type(grant) is not VerifiedCampaign:
        return None
    started = grant.session_started
    session_id = grant.session_id
    if type(started) is not datetime or type(session_id) is not str or session_id == "":
        return None
    observed_at = datetime.now(UTC)
    try:
        require_attended_session(started, observed_at)
    except GrantError as error:
        raise BrokerReadError(error.reason) from None
    if session_id != started.strftime("%Y-%m-%dT%H:%M:%SZ"):
        raise BrokerReadError("SESSION_MISMATCH")
    return ReadRetention(
        observed_at=observed_at,
        session_id=session_id,
        campaign_id=grant.grant_id,
        account_id=grant.account_id,
    )


def _interpret(
    route: str,
    status: int,
    body: object,
    redirected: bool,
    *,
    client_order_id: str | None,
    order_id: str | None,
    retention: ReadRetention | None = None,
) -> BrokerReadDecision:
    if redirected or 300 <= status < 400:
        raise BrokerReadError("REDIRECT_DENIED")
    if status == 404 and route in {"order_client", "order_id"}:
        return BrokerReadDecision(
            ReadClassification.ACCEPTED, "ORDER_NOT_FOUND", "NOT_REQUIRED", None
        )
    http_reason = _http_reason(status)
    if http_reason is not None:
        eligible = http_reason in {"HTTP_429", "HTTP_5XX"}
        disposition = "SAME_HOST_ELIGIBLE" if eligible else "NOT_RETRYABLE"
        raise BrokerReadError(http_reason, disposition)
    parsed = _parsed(body)
    reason = _route_reason(route, parsed, client_order_id=client_order_id, order_id=order_id)
    observation = (
        _retain(
            route,
            parsed,
            retention,
            client_order_id=client_order_id,
            order_id=order_id,
        )
        if retention is not None
        else None
    )
    return BrokerReadDecision(ReadClassification.ACCEPTED, reason, "NOT_REQUIRED", observation)


def _retain(
    route: str,
    parsed: object,
    retention: ReadRetention,
    *,
    client_order_id: str | None,
    order_id: str | None,
) -> object | None:
    """Type one body that was already parsed. This does not exchange again."""
    from swingtrade.alpaca_paper_observations import (
        parse_asset,
        parse_clock,
        parse_individual_order,
        parse_orders,
        parse_positions,
    )

    observed_at = retention.observed_at
    session_id = retention.session_id
    campaign_id = retention.campaign_id
    account_id = retention.account_id
    if route == "clock":
        return parse_clock(
            parsed,
            observed_at=observed_at,
            session_id=session_id,
            campaign_id=campaign_id,
            account_id=account_id,
        )
    if route == "asset":
        return parse_asset(
            parsed,
            observed_at=observed_at,
            session_id=session_id,
            campaign_id=campaign_id,
            account_id=account_id,
        )
    if route == "orders":
        return parse_orders(
            parsed,
            observed_at=observed_at,
            session_id=session_id,
            campaign_id=campaign_id,
            account_id=account_id,
        )
    if route == "positions":
        return parse_positions(
            parsed,
            observed_at=observed_at,
            session_id=session_id,
            campaign_id=campaign_id,
            account_id=account_id,
        )
    if route in {"order_client", "order_id"}:
        return parse_individual_order(
            parsed,
            route=route,
            lookup_identity=client_order_id if route == "order_client" else order_id,
            observed_at=observed_at,
            session_id=session_id,
            campaign_id=campaign_id,
            account_id=account_id,
        )
    return None


def _http_reason(status: int) -> str | None:
    if status == 200:
        return None
    if status == 401:
        return "HTTP_401"
    if status == 403:
        return "HTTP_403"
    if status == 429:
        return "HTTP_429"
    if 500 <= status <= 599:
        return "HTTP_5XX"
    return "HTTP_STATUS_DENIED"


def _parsed(body: object) -> object:
    if isinstance(body, (bytes, bytearray)):
        if len(body) > MAX_BODY:
            raise BrokerReadError("RESPONSE_TOO_LARGE")
        try:
            body = json.loads(bytes(body).decode("utf-8"), object_pairs_hook=_pairs)
        except BrokerReadError:
            raise
        except (UnicodeError, json.JSONDecodeError):
            raise BrokerReadError("MALFORMED_BODY") from None
    if isinstance(body, str):
        raise BrokerReadError("MALFORMED_BODY")
    return body


def _route_reason(
    route: str, body: object, *, client_order_id: str | None, order_id: str | None
) -> str:
    if route == "clock":
        return _clock(body)
    if route == "asset":
        return _asset(body)
    if route == "calendar":
        return _calendar(body)
    if route == "orders":
        return _orders(body)
    if route == "positions":
        return _positions(body)
    if route == "order_client":
        return _one_order(body, client_order_id=client_order_id, order_id=None)
    return _one_order(body, client_order_id=None, order_id=order_id)


def _clock(body: object) -> str:
    if not isinstance(body, dict) or type(body.get("is_open")) is not bool:
        raise BrokerReadError("MALFORMED_BODY")
    if not _explicit_timestamp(body.get("timestamp")):
        raise BrokerReadError("CLOCK_UNCONFIRMED")
    return "CLOCK_OPEN" if body["is_open"] else "CLOCK_CLOSED"


def _explicit_timestamp(value: object) -> bool:
    """Accept RFC 3339 timestamps that carry Z or a numeric offset. Naive values fail."""
    if type(value) is not str or not value.isascii():
        return False
    found = _TIMESTAMP.fullmatch(value)
    if found is None:
        return False
    try:
        datetime.strptime(f"{found.group('date')}T{found.group('time')}", "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        return False
    zone = found.group("zone")
    if zone == "Z":
        return True
    hours = int(zone[1:3])
    minutes = int(zone[4:6])
    return hours <= 23 and minutes <= 59


def _asset(body: object) -> str:
    if not isinstance(body, dict) or body.get("symbol") != "AAPL":
        raise BrokerReadError("ASSET_REJECTED")
    if type(body.get("tradable")) is not bool or type(body.get("status")) is not str:
        raise BrokerReadError("MALFORMED_BODY")
    if body["tradable"] is not True or body["status"] != "active":
        return "ASSET_NOT_READY"
    return "ASSET_OBSERVED"


def _calendar(body: object) -> str:
    if not isinstance(body, list):
        raise BrokerReadError("MALFORMED_BODY")
    if len(body) > 32:
        raise BrokerReadError("RESPONSE_TOO_LARGE")
    if body == []:
        return "CALENDAR_EMPTY"
    for item in body:
        if not isinstance(item, dict) or not _date(item.get("date")):
            raise BrokerReadError("MALFORMED_BODY")
    return "CALENDAR_OBSERVED"


def _orders(body: object) -> str:
    if not isinstance(body, list):
        raise BrokerReadError("MALFORMED_BODY")
    if len(body) > 32:
        raise BrokerReadError("RESPONSE_TOO_LARGE")
    for item in body:
        _listed_order(item)
    return "ORDERS_OBSERVED"


def _listed_order(body: object) -> None:
    if not isinstance(body, dict) or body.get("symbol") != "AAPL":
        raise BrokerReadError("ORDERS_UNCONFIRMED")
    if not _lane2_id(body.get("client_order_id")) or body.get("qty") is None:
        raise BrokerReadError("ORDERS_UNCONFIRMED")
    _one_order(body, client_order_id=str(body.get("client_order_id")), order_id=None)


def _positions(body: object) -> str:
    if not isinstance(body, list):
        raise BrokerReadError("MALFORMED_BODY")
    if len(body) > 32:
        raise BrokerReadError("RESPONSE_TOO_LARGE")
    if body == []:
        return "POSITIONS_FLAT"
    for item in body:
        if not isinstance(item, dict) or item.get("symbol") != "AAPL":
            raise BrokerReadError("POSITION_UNCONFIRMED")
        _decimal(item.get("qty"))
    return "POSITIONS_OBSERVED"


def _one_order(body: object, *, client_order_id: str | None, order_id: str | None) -> str:
    if not isinstance(body, dict):
        raise BrokerReadError("MALFORMED_BODY")
    status = body.get("status")
    if status == "submission_unknown":
        raise BrokerReadError("RECONCILE_BEFORE_RESUBMIT", "NOT_RETRYABLE")
    if type(status) is not str or status not in _ORDER_STATUS:
        raise BrokerReadError("MALFORMED_BODY")
    symbol = body.get("symbol")
    if symbol is not None and symbol != "AAPL":
        raise BrokerReadError("SYMBOL_REJECTED")
    qty = None
    filled = None
    if "qty" in body:
        if body.get("qty") is None:
            raise BrokerReadError("ORDER_UNCONFIRMED")
        qty = _decimal(body.get("qty"))
    if "filled_qty" in body and body.get("filled_qty") is not None:
        filled = _decimal(body.get("filled_qty"))
    if qty is not None and filled is not None and filled > qty:
        raise BrokerReadError("FILLED_EXCEEDS_QTY")
    found_client = body.get("client_order_id")
    if client_order_id is not None and found_client != client_order_id:
        raise BrokerReadError("CLIENT_ORDER_MISMATCH")
    found_order = body.get("id")
    if order_id is not None and found_order != order_id:
        raise BrokerReadError("ORDER_ID_MISMATCH")
    if found_client is not None and not _lane2_id(found_client):
        raise BrokerReadError("CLIENT_ORDER_ID_REJECTED")
    return "ORDER_OBSERVED"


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


def _date(value: object) -> bool:
    if type(value) is not str or len(value) != 10 or value[4] != "-" or value[7] != "-":
        return False
    return value.replace("-", "").isdigit()


def _pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    found: dict[str, object] = {}
    for key, value in pairs:
        if key in found:
            raise BrokerReadError("DUPLICATE_FIELD")
        found[key] = value
    return found


def _lane2_id(value: object) -> bool:
    if type(value) is not str or not value.isascii() or not value.startswith("lane2"):
        return False
    suffix = value[5:]
    if suffix == "" or len(suffix) > 100:
        return False
    return all(character.isalnum() or character in {"-", "_"} for character in suffix)


def _order_token(value: object) -> bool:
    if type(value) is not str or not value.isascii() or value in {"", "by_client_order_id"}:
        return False
    if len(value) > 64:
        return False
    return all(character.isalnum() or character in {"-", "_"} for character in value)
