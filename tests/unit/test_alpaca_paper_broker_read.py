"""Synthetic broker reads. No test opens a paper-api socket."""

from __future__ import annotations

import inspect
import io
import sys
import urllib.error
from datetime import UTC, datetime
from pathlib import Path

import pytest

from swingtrade.alpaca_paper_broker_read import (
    MAX_BODY,
    OPERATIONAL_READS,
    BrokerReadError,
    ScriptedBrokerTransport,
    broker_read_url,
    ensure_broker_read_ledger,
    observe_broker_read,
    read_paper_broker,
)
from swingtrade.alpaca_paper_campaign import classify_route
from swingtrade.alpaca_paper_request_budget import (
    BROKER_DAILY_LIMIT,
    BROKER_LEDGER_ID,
    BoundLedger,
    BudgetError,
    expected_genesis,
)


def test_allowlisted_reads_reject_account_queries_and_other_hosts() -> None:
    asset = broker_read_url("asset")
    assert asset == "https://paper-api.alpaca.markets/v2/assets/AAPL"
    assert classify_route("GET", asset) == "READ"
    assert classify_route("GET", broker_read_url("clock")) == "READ"
    assert classify_route("GET", broker_read_url("calendar")) == "READ"
    assert classify_route("GET", broker_read_url("orders")) == "READ"
    assert classify_route("GET", broker_read_url("positions")) == "READ"
    lookup = broker_read_url("order_client", client_order_id="lane2order0001")
    assert lookup.endswith("?client_order_id=lane2order0001")
    assert classify_route("GET", lookup) == "READ"
    assert classify_route("GET", broker_read_url("order_id", order_id="broker1")) == "READ"
    with pytest.raises(BrokerReadError) as account:
        broker_read_url("account")
    assert account.value.reason == "ROUTE_DENIED"
    with pytest.raises(Exception) as query:
        classify_route("GET", "https://paper-api.alpaca.markets/v2/orders?status=open")
    assert query.value.reason == "ROUTE_DENIED"
    with pytest.raises(Exception) as live:
        classify_route("GET", "https://api.alpaca.markets/v2/clock")
    assert live.value.reason == "LIVE_HOST_DENIED"
    parameters = inspect.signature(read_paper_broker).parameters
    assert "url" not in parameters
    assert set(parameters) == {"route", "client_order_id", "order_id"}


def test_scripted_reads_cover_valid_missing_malformed_and_limited_responses() -> None:
    clock = ScriptedBrokerTransport({"is_open": True, "timestamp": "2026-12-08T15:00:00Z"})
    assert observe_broker_read("clock", clock, spent=0).reason == "CLOCK_OPEN"
    assert clock.calls == 1
    flat = observe_broker_read("positions", ScriptedBrokerTransport([]), spent=0)
    assert flat.reason == "POSITIONS_FLAT"
    assert "[]" not in repr(flat)
    with pytest.raises(BrokerReadError) as missing:
        observe_broker_read("clock", ScriptedBrokerTransport({}), spent=0)
    assert missing.value.reason == "MALFORMED_BODY"
    with pytest.raises(BrokerReadError) as malformed:
        observe_broker_read("orders", ScriptedBrokerTransport(b"{"), spent=0)
    assert malformed.value.reason == "MALFORMED_BODY"
    with pytest.raises(BrokerReadError) as unauthorized:
        observe_broker_read("asset", ScriptedBrokerTransport(b"secret-body", status=401), spent=0)
    assert unauthorized.value.reason == "HTTP_401"
    assert "secret-body" not in str(unauthorized.value)
    limited = ScriptedBrokerTransport(b"{}", status=429)
    with pytest.raises(BrokerReadError) as rate:
        observe_broker_read("calendar", limited, spent=0)
    assert rate.value.reason == "HTTP_429"
    assert rate.value.retry_disposition == "SAME_HOST_ELIGIBLE"
    assert limited.calls == 1
    with pytest.raises(BrokerReadError) as exhausted:
        observe_broker_read("clock", ScriptedBrokerTransport({"is_open": False}), spent=100)
    assert exhausted.value.reason == "READ_BUDGET_EXHAUSTED"
    ambiguous = ScriptedBrokerTransport(
        {"status": "submission_unknown", "client_order_id": "lane2order0001", "qty": "1"}
    )
    with pytest.raises(BrokerReadError) as unknown:
        observe_broker_read("order_client", ambiguous, spent=0, client_order_id="lane2order0001")
    assert unknown.value.reason == "RECONCILE_BEFORE_RESUBMIT"
    with pytest.raises(BrokerReadError) as mismatch:
        observe_broker_read(
            "order_client",
            ScriptedBrokerTransport({"status": "new", "client_order_id": "lane2other", "qty": "1"}),
            spent=0,
            client_order_id="lane2order0001",
        )
    assert mismatch.value.reason == "CLIENT_ORDER_MISMATCH"
    with pytest.raises(BrokerReadError) as symbol:
        observe_broker_read(
            "positions",
            ScriptedBrokerTransport([{"symbol": "TSLA", "qty": "1"}]),
            spent=0,
        )
    assert symbol.value.reason == "POSITION_UNCONFIRMED"
    redirected = ScriptedBrokerTransport(fault="redirect")
    with pytest.raises(BrokerReadError) as redirect:
        observe_broker_read("clock", redirected, spent=0)
    assert redirect.value.reason == "REDIRECT_DENIED"
    assert redirected.calls == 1


def test_production_read_stops_before_the_network(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_campaign.program_data_directory",
        lambda: tmp_path / "absent-program-data",
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_broker_read._exchange",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("network")),
    )
    with pytest.raises(BrokerReadError) as caught:
        read_paper_broker("clock")
    assert caught.value.reason in {
        "CAMPAIGN_NOT_INSTALLED",
        "GRANT_NOT_INSTALLED",
        "RUNTIME_PLATFORM_DENIED",
    }


def test_broker_ledger_uses_one_hundred_and_account_ledgers_stay_at_thirty(tmp_path: Path) -> None:
    when = datetime(2026, 12, 8, 15, tzinfo=UTC)
    grant = _Grant(ledger_id=BROKER_LEDGER_ID, ceiling=BROKER_DAILY_LIMIT)
    ledger = BoundLedger(tmp_path / BROKER_LEDGER_ID)
    ledger.initialize(grant, when)
    assert ledger.reserve(grant, when) == 1
    account = _Grant(ledger_id="acctstyle1", ceiling=100)
    with pytest.raises(BudgetError) as rejected:
        BoundLedger(tmp_path / "acctstyle1").initialize(account, when)
        BoundLedger(tmp_path / "acctstyle1").reserve(account, when)
    assert rejected.value.reason == "LEDGER_MALFORMED"


def test_clock_accepts_explicit_offsets_and_rejects_naive_values() -> None:
    for stamp in (
        "2026-12-08T15:00:00Z",
        "2026-12-08T15:00:00+00:00",
        "2026-12-08T10:00:00-05:00",
        "2019-08-24T14:15:22.123456Z",
    ):
        decision = observe_broker_read(
            "clock",
            ScriptedBrokerTransport({"is_open": True, "timestamp": stamp, "next_open": stamp}),
            spent=0,
        )
        assert decision.reason == "CLOCK_OPEN"
        assert "next_open" not in repr(decision)
    for stamp in (
        "2026-12-08T15:00:00",
        "2026-12-08T15:00:00z",
        "2026-12-08T15:00:00+0000",
        "2026-12-08T15:00:00+24:00",
        "2026-12-08T15:00:00-05:60",
        "2026-13-01T00:00:00Z",
    ):
        with pytest.raises(BrokerReadError) as caught:
            observe_broker_read(
                "clock",
                ScriptedBrokerTransport({"is_open": False, "timestamp": stamp}),
                spent=0,
            )
        assert caught.value.reason == "CLOCK_UNCONFIRMED"


def test_calendar_stays_non_operational_and_queries_stay_denied() -> None:
    assert "calendar" not in OPERATIONAL_READS
    with pytest.raises(BrokerReadError) as closed:
        read_paper_broker("calendar")
    assert closed.value.reason == "CALENDAR_NOT_OPERATIONAL"
    with pytest.raises(Exception) as query:
        classify_route(
            "GET",
            "https://paper-api.alpaca.markets/v2/calendar?start=2026-12-08&end=2026-12-08",
        )
    assert query.value.reason == "ROUTE_DENIED"
    wide = [{"date": "2026-12-08", "open": "09:30", "close": "16:00"} for _ in range(33)]
    with pytest.raises(BrokerReadError) as oversized:
        observe_broker_read("calendar", ScriptedBrokerTransport(wide), spent=0)
    assert oversized.value.reason == "RESPONSE_TOO_LARGE"
    bounded = observe_broker_read(
        "calendar",
        ScriptedBrokerTransport([{"date": "2026-12-08", "open": "09:30", "close": "16:00"}]),
        spent=0,
    )
    assert bounded.reason == "CALENDAR_OBSERVED"


def test_documented_shapes_ignore_extra_fields_and_reject_bad_identity() -> None:
    asset = {
        "id": "doc-asset",
        "class": "us_equity",
        "exchange": "NASDAQ",
        "symbol": "AAPL",
        "name": "Example",
        "status": "active",
        "tradable": True,
        "marginable": True,
        "account_id": "not-printed",
    }
    decision = observe_broker_read("asset", ScriptedBrokerTransport(asset), spent=0)
    assert decision.reason == "ASSET_OBSERVED"
    assert "not-printed" not in repr(decision)
    order = {
        "id": "broker1",
        "client_order_id": "lane2order0001",
        "symbol": "AAPL",
        "status": "accepted",
        "qty": "1",
        "filled_qty": "0",
        "type": "limit",
        "side": "buy",
        "asset_id": "doc-asset",
    }
    listed = observe_broker_read("orders", ScriptedBrokerTransport([order]), spent=0)
    assert listed.reason == "ORDERS_OBSERVED"
    assert "doc-asset" not in repr(listed)
    foreign = dict(order)
    foreign["client_order_id"] = "eb9e2aaa-f71a-4f51-b5b4-52a6c565dad4"
    with pytest.raises(BrokerReadError) as unconfirmed:
        observe_broker_read("orders", ScriptedBrokerTransport([foreign]), spent=0)
    assert unconfirmed.value.reason == "ORDERS_UNCONFIRMED"
    null_qty = dict(order)
    null_qty["qty"] = None
    with pytest.raises(BrokerReadError) as missing_qty:
        observe_broker_read("orders", ScriptedBrokerTransport([null_qty]), spent=0)
    assert missing_qty.value.reason == "ORDERS_UNCONFIRMED"
    position = {
        "asset_id": "doc-asset",
        "symbol": "AAPL",
        "qty": "1",
        "side": "long",
        "market_value": "180.0",
    }
    held = observe_broker_read("positions", ScriptedBrokerTransport([position]), spent=0)
    assert held.reason == "POSITIONS_OBSERVED"
    assert "180.0" not in repr(held)
    duplicate = b'{"is_open":true,"timestamp":"2026-12-08T15:00:00Z","is_open":false}'
    with pytest.raises(BrokerReadError) as repeated:
        observe_broker_read("clock", ScriptedBrokerTransport(duplicate), spent=0)
    assert repeated.value.reason == "DUPLICATE_FIELD"
    blob = b'{"is_open":true,"timestamp":"2026-12-08T15:00:00Z"}' + b" " * MAX_BODY
    with pytest.raises(BrokerReadError) as huge:
        observe_broker_read("clock", ScriptedBrokerTransport(blob), spent=0)
    assert huge.value.reason == "RESPONSE_TOO_LARGE"
    for token in ("../account", "by_client_order_id", "x" * 65, "id with space"):
        with pytest.raises(BrokerReadError) as identity:
            broker_read_url("order_id", order_id=token)
        assert identity.value.reason == "ORDER_ID_REJECTED"


def test_network_adapter_opens_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    limited = urllib.error.HTTPError(
        "https://paper-api.alpaca.markets/v2/clock", 429, "no", None, io.BytesIO(b"{}")
    )
    opener = _Once(limited)
    _patch_closed_network(monkeypatch, opener)
    with pytest.raises(BrokerReadError) as caught:
        read_paper_broker("clock")
    assert caught.value.reason == "HTTP_429"
    assert opener.calls == 1
    success = _Once(_Response(b'{"is_open":false,"timestamp":"2026-12-08T15:00:00-05:00"}'))
    _patch_closed_network(monkeypatch, success)
    assert read_paper_broker("clock").reason == "CLOCK_CLOSED"
    assert success.calls == 1


def test_broker_ledger_initialize_does_not_reset_an_existing_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_broker_read.program_data_directory",
        lambda: tmp_path,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_broker_read._campaign",
        lambda: _Grant(ledger_id=BROKER_LEDGER_ID, ceiling=BROKER_DAILY_LIMIT),
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_broker_read._protect_ledger", lambda directory: None
    )
    assert ensure_broker_read_ledger() == "BROKER_LEDGER_INITIALIZED"
    assert ensure_broker_read_ledger() == "BROKER_LEDGER_PRESENT"
    grant = _Grant(ledger_id=BROKER_LEDGER_ID, ceiling=BROKER_DAILY_LIMIT)
    ledger = BoundLedger(tmp_path / "swing-trading" / "alpaca-paper-broker-read" / BROKER_LEDGER_ID)
    assert ledger.reserve(grant, datetime.now(UTC)) == 1


class _Once:
    def __init__(self, outcome: object) -> None:
        self.outcome = outcome
        self.calls = 0

    def open(self, request: object, timeout: float) -> object:
        del request, timeout
        self.calls += 1
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


class _Response:
    def __init__(self, payload: bytes) -> None:
        self.payload = payload
        self.status = 200

    def read(self, size: int) -> bytes:
        del size
        return self.payload

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *args: object) -> None:
        return None


def _patch_closed_network(monkeypatch: pytest.MonkeyPatch, opener: _Once) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr("swingtrade.alpaca_paper_broker_read.authorize_campaign", lambda: object())
    monkeypatch.setattr("swingtrade.alpaca_paper_broker_read.confirm_campaign", lambda grant: None)
    monkeypatch.setattr("swingtrade.alpaca_paper_broker_read._reserve_broker", lambda campaign: 1)
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_broker_read.load_privileged_credentials",
        lambda: (b"key-id", b"secret"),
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_broker_read.build_controlled_opener", lambda: opener
    )


class _Grant:
    def __init__(self, *, ledger_id: str, ceiling: int) -> None:
        self.account_id = "account-test"
        self.activated_at = datetime(2026, 12, 7, tzinfo=UTC)
        self.expires_at = datetime(2026, 12, 21, tzinfo=UTC)
        self.grant_id = "grant-test"
        self.ledger_id = ledger_id
        self.daily_ceiling = ceiling
        self.windows_sid = "S-1-5-21-1-1-1-1"
        self.ledger_genesis = expected_genesis(self.grant_id, self.account_id, self.ledger_id)

    def ensure(self) -> None:
        return None
