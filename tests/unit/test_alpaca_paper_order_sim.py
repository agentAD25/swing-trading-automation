"""Synthetic campaign order checks. No transport leaves the process."""

from __future__ import annotations

import inspect
from decimal import Decimal
from pathlib import Path
from threading import Thread

import pytest

from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_order_sim import (
    OrderLifecycleResult,
    ScriptedOrderTransport,
    broker_client_order_id,
    broker_request,
    cancel_scripted,
    mutation_allowed,
    observe_scripted,
    reconcile_scripted,
    replace_scripted,
    submit_campaign_order,
)
from swingtrade.domain import ExecutionMode, OrderIntent, Side


def test_production_order_entry_is_closed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assert inspect.signature(submit_campaign_order).parameters == {}
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_campaign.program_data_directory",
        lambda: tmp_path / "absent-program-data",
    )
    with pytest.raises(GrantError) as caught:
        submit_campaign_order()
    assert caught.value.reason in {
        "CAMPAIGN_NOT_INSTALLED",
        "GRANT_NOT_INSTALLED",
        "RUNTIME_PLATFORM_DENIED",
    }


def test_durable_order_stop_remains_after_campaign_authorization(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("swingtrade.alpaca_paper_campaign.authorize_campaign", lambda: None)
    with pytest.raises(GrantError) as caught:
        submit_campaign_order()
    assert caught.value.reason == "ORDER_DURABILITY_UNAVAILABLE"


def test_accepted_buy_replays_without_a_second_exchange() -> None:
    intent = _intent()
    transport = ScriptedOrderTransport(
        {"id": "broker1", "status": "new", "qty": "1", "filled_qty": "0", "remaining_qty": "1"}
    )
    journal: dict[str, OrderLifecycleResult] = {}
    first = observe_scripted(intent, transport, journal, **_limits())
    second = observe_scripted(intent, transport, journal, **_limits())
    assert first.reason == "OBSERVED"
    assert first.status == "new"
    assert first.client_order_id == "lane2order0001"
    assert first.intent_id == intent.intent_id
    assert first.idempotency_key == intent.idempotency_key
    assert second is first
    assert transport.calls == 1
    assert first.submit_permitted is False
    assert first.safe_to_retry is False


def test_rejected_partial_filled_and_canceled_fixtures() -> None:
    rejected = _observe({"id": "broker1", "status": "rejected", "qty": "1"})
    partial = _observe(
        {
            "id": "broker2",
            "status": "partially_filled",
            "qty": "1",
            "filled_qty": "0.4",
            "remaining_qty": "0.6",
        }
    )
    filled = _observe(
        {"id": "broker3", "status": "filled", "qty": "1", "filled_qty": "1", "remaining_qty": "0"}
    )
    canceled = _observe({"id": "broker4", "status": "canceled", "qty": "1", "filled_qty": "0"})
    assert rejected.reason == "CLASSIFIED" or rejected.status == "rejected"
    assert rejected.status == "rejected"
    assert partial.status == "partially_filled"
    assert partial.filled_qty == Decimal("0.4")
    assert filled.status == "filled"
    assert canceled.status == "canceled"
    assert canceled.cancel_permitted is False


def test_unknown_submission_requires_reconciliation() -> None:
    intent = _intent()
    transport = ScriptedOrderTransport({"status": "submission_unknown", "qty": "1"})
    journal: dict[str, OrderLifecycleResult] = {}
    first = observe_scripted(intent, transport, journal, **_limits())
    assert first.reason == "RECONCILE_BEFORE_RESUBMIT"
    with pytest.raises(GrantError) as caught:
        observe_scripted(intent, transport, journal, **_limits())
    assert caught.value.reason == "RECONCILE_REQUIRED"
    assert transport.calls == 1


def test_http_status_is_classified_once_and_ambiguous_statuses_block_resubmit() -> None:
    denied = _intent()
    denied_transport = ScriptedOrderTransport({}, fault="http_401")
    denied_journal: dict[str, OrderLifecycleResult] = {}
    first = observe_scripted(denied, denied_transport, denied_journal, **_limits())
    replay = observe_scripted(denied, denied_transport, denied_journal, **_limits())
    assert first.reason == "HTTP_401"
    assert first.status == "rejected"
    assert replay is first
    assert denied_transport.calls == 1
    assert first.submit_permitted is False
    ambiguous = _intent(key="order0002")
    ambiguous_transport = ScriptedOrderTransport({}, fault="http_503")
    ambiguous_journal: dict[str, OrderLifecycleResult] = {}
    unknown = observe_scripted(ambiguous, ambiguous_transport, ambiguous_journal, **_limits())
    assert unknown.reason == "RECONCILE_BEFORE_RESUBMIT"
    with pytest.raises(GrantError) as caught:
        observe_scripted(ambiguous, ambiguous_transport, ambiguous_journal, **_limits())
    assert caught.value.reason == "RECONCILE_REQUIRED"
    assert ambiguous_transport.calls == 1
    limited = _intent(key="order0003")
    limited_transport = ScriptedOrderTransport({}, fault="http_429")
    limited_journal: dict[str, OrderLifecycleResult] = {}
    assert observe_scripted(limited, limited_transport, limited_journal, **_limits()).reason == (
        "RECONCILE_BEFORE_RESUBMIT"
    )
    assert limited_transport.calls == 1


def test_reconciliation_updates_a_fill_and_a_restart_does_not_submit_again() -> None:
    intent = _intent()
    opened = ScriptedOrderTransport(
        {"id": "broker1", "status": "new", "qty": "1", "filled_qty": "0", "remaining_qty": "1"}
    )
    journal: dict[str, OrderLifecycleResult] = {}
    first = observe_scripted(intent, opened, journal, **_limits())
    restarted = dict(journal)
    replay = observe_scripted(intent, opened, restarted, **_limits())
    assert replay.client_order_id == first.client_order_id == broker_client_order_id("order0001")
    assert opened.calls == 1
    lookup = ScriptedOrderTransport(
        {"id": "broker1", "status": "filled", "qty": "1", "filled_qty": "1", "remaining_qty": "0"}
    )
    resolved = reconcile_scripted(intent, lookup, restarted, session_attested=True)
    assert resolved.status == "filled"
    assert resolved.filled_qty == Decimal("1")
    assert resolved.broker_order_id == "broker1"
    regression = ScriptedOrderTransport(
        {
            "id": "broker1",
            "status": "partially_filled",
            "qty": "1",
            "filled_qty": "0.2",
            "remaining_qty": "0.8",
        }
    )
    with pytest.raises(GrantError) as caught:
        reconcile_scripted(intent, regression, restarted, session_attested=True)
    assert caught.value.reason == "FILL_REGRESSION"
    assert restarted[first.client_order_id].status == "filled"


def test_cancel_and_replace_stay_on_the_same_client_order_and_do_not_open_a_route() -> None:
    intent = _intent()
    journal: dict[str, OrderLifecycleResult] = {}
    observe_scripted(
        intent,
        ScriptedOrderTransport(
            {"id": "broker1", "status": "new", "qty": "1", "filled_qty": "0", "remaining_qty": "1"}
        ),
        journal,
        **_limits(),
    )
    replaced = replace_scripted(
        intent,
        ScriptedOrderTransport(
            {
                "id": "broker1",
                "status": "pending_new",
                "qty": "1",
                "filled_qty": "0",
                "remaining_qty": "1",
            }
        ),
        journal,
        session_attested=True,
        replace_count=0,
    )
    assert replaced.client_order_id == "lane2order0001"
    assert replaced.status == "pending_new"
    canceled = cancel_scripted(
        intent,
        ScriptedOrderTransport(
            {"id": "broker1", "status": "canceled", "qty": "1", "filled_qty": "0"}
        ),
        journal,
        session_attested=True,
        withdraw_count=0,
    )
    assert canceled.status == "canceled"
    assert canceled.cancel_permitted is False
    with pytest.raises(GrantError) as closed:
        cancel_scripted(
            intent,
            ScriptedOrderTransport(
            {"id": "broker1", "status": "canceled", "qty": "1", "filled_qty": "0"}
        ),
            journal,
            session_attested=True,
            withdraw_count=1,
        )
    assert closed.value.reason == "ORDER_NOT_OPEN"
    stale = _intent(key="order0008")
    unknown_journal: dict[str, OrderLifecycleResult] = {}
    observe_scripted(
        stale, ScriptedOrderTransport({}, fault="timeout"), unknown_journal, **_limits()
    )
    with pytest.raises(GrantError) as blocked:
        cancel_scripted(
            stale,
            ScriptedOrderTransport({"status": "canceled", "qty": "1", "filled_qty": "0"}),
            unknown_journal,
            session_attested=True,
            withdraw_count=0,
        )
    assert blocked.value.reason == "RECONCILE_REQUIRED"


def test_timeout_is_unknown_and_does_not_retry() -> None:
    intent = _intent()
    transport = ScriptedOrderTransport({}, fault="timeout")
    journal: dict[str, OrderLifecycleResult] = {}
    first = observe_scripted(intent, transport, journal, **_limits())
    assert first.reason == "RECONCILE_BEFORE_RESUBMIT"
    with pytest.raises(GrantError) as caught:
        observe_scripted(intent, transport, journal, **_limits())
    assert caught.value.reason == "RECONCILE_REQUIRED"
    assert transport.calls == 1


def test_limits_refuse_before_exchange() -> None:
    intent = _intent(side=Side.SELL)
    transport = ScriptedOrderTransport({"status": "new", "qty": "1"})
    journal: dict[str, OrderLifecycleResult] = {}
    limits = _limits()
    limits["position"] = Decimal("0")
    with pytest.raises(GrantError) as caught:
        observe_scripted(intent, transport, journal, **limits)
    assert caught.value.reason == "POSITION_REJECTED"
    assert transport.calls == 0
    assert journal == {}
    live = _intent()
    object.__setattr__(live, "mode", ExecutionMode.LIVE)
    with pytest.raises(GrantError) as mode:
        broker_request(live, **_limits())
    assert mode.value.reason == "MODE_REJECTED"
    mutation_allowed("replace", 3)
    mutation_allowed("withdraw", 7)
    with pytest.raises(GrantError) as replace:
        mutation_allowed("replace", 4)
    assert replace.value.reason == "MUTATION_COUNT_REJECTED"


def test_market_clock_and_unknown_inventory_are_refused() -> None:
    market = _limits()
    market["order_type"] = "market"
    market["limit_price"] = None
    with pytest.raises(GrantError) as kind:
        broker_request(_intent(), **market)  # type: ignore[arg-type]
    assert kind.value.reason == "ORDER_TYPE_REJECTED"
    closed = _limits()
    closed["market_open"] = False
    with pytest.raises(GrantError) as clock:
        broker_request(_intent(), **closed)  # type: ignore[arg-type]
    assert clock.value.reason == "MARKET_CLOSED"
    unknown = _limits()
    unknown["inventory_known"] = False
    with pytest.raises(GrantError) as inventory:
        broker_request(_intent(), **unknown)  # type: ignore[arg-type]
    assert inventory.value.reason == "INVENTORY_UNCONFIRMED"


def test_overlapping_submission_exchanges_once() -> None:
    intent = _intent()
    transport = ScriptedOrderTransport(
        {"id": "broker9", "status": "new", "qty": "1", "filled_qty": "0", "remaining_qty": "1"},
        fault="wait",
    )
    journal: dict[str, OrderLifecycleResult] = {}
    errors: list[str] = []

    def once() -> None:
        try:
            observe_scripted(intent, transport, journal, **_limits())
        except GrantError as error:
            errors.append(error.reason)

    first = Thread(target=once)
    second = Thread(target=once)
    first.start()
    second.start()
    assert transport.entered.wait(2)
    transport.release.set()
    first.join()
    second.join()
    assert transport.calls == 1
    assert errors == ["RECONCILE_REQUIRED"]


def _observe(fixture: dict[str, object]) -> OrderLifecycleResult:
    return observe_scripted(
        _intent(key=str(fixture["id"])),
        ScriptedOrderTransport(fixture),
        {},
        **_limits(),
    )


def _intent(side: Side = Side.BUY, key: str = "order0001") -> OrderIntent:
    return OrderIntent(
        intent_id=f"intent-{key}",
        run_id="run0001",
        decision_id="decision0001",
        instrument_id="AAPL",
        side=side,
        quantity=Decimal("1"),
        mode=ExecutionMode.DRY_RUN,
        idempotency_key=key,
    )


def _limits() -> dict[str, object]:
    return {
        "symbol": "AAPL",
        "order_type": "limit",
        "notional": Decimal("180"),
        "limit_price": Decimal("180"),
        "open_count": 0,
        "day_count": 0,
        "campaign_count": 0,
        "position": Decimal("0"),
        "session_attested": True,
        "market_open": True,
        "inventory_known": True,
        "open_orders_known": True,
    }
