"""Synthetic broker reads. No test opens a paper-api socket."""

from __future__ import annotations

import inspect
from datetime import UTC, datetime
from pathlib import Path

import pytest

from swingtrade.alpaca_paper_broker_read import (
    BrokerReadError,
    ScriptedBrokerTransport,
    broker_read_url,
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
