"""Offline M7 readiness. No broker call and no database connection."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from swingtrade.alpaca_paper_broker_read import ReadRetention, observe_broker_read
from swingtrade.alpaca_paper_broker_read import ScriptedBrokerTransport as ScriptedRead
from swingtrade.alpaca_paper_correlation_consumer import (
    MISSING_EXECUTION_FIELDS,
    MemoryLedger,
    bind_identities,
    confirm_admission,
    missing_execution_fields,
    reconcile_after_lost_ack,
)
from swingtrade.alpaca_paper_execution_cycle import rehearse_offline
from swingtrade.alpaca_paper_execution_gate import evaluate_readiness
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_observations import (
    parse_asset,
    parse_clock,
    parse_orders,
    parse_positions,
)
from swingtrade.alpaca_paper_order_sim import (
    MAX_CANCEL_PER_DAY,
    MAX_REPLACE_PER_DAY,
    OrderLifecycleResult,
    ScriptedOrderTransport,
    submit_campaign_order,
)
from swingtrade.domain import ExecutionMode, OrderIntent, Side
from swingtrade.execution_ledger_correlation import CorrelationRecord

NOW = datetime(2026, 12, 8, 15, 0, tzinfo=UTC)
SESSION = "session-0001"
CAMPAIGN = "campaign0001"
ACCOUNT = "accountlabel"
ENVIRONMENT = "dryrun"


def test_three_identities_stay_distinct_and_dispatch_key_is_not_a_broker_id() -> None:
    intent = _intent()
    binding = bind_identities(
        intent,
        broker_key="order0001",
        environment=ENVIRONMENT,
        account_namespace=ACCOUNT,
        campaign=CAMPAIGN,
    )
    assert binding.broker_client_order_id == "lane2order0001"
    assert binding.persistence_identity.startswith("coi1:")
    assert ":" in binding.dispatch_key
    assert binding.dispatch_key != binding.broker_client_order_id
    assert binding.persistence_identity != binding.broker_client_order_id
    assert binding.submit_permitted is False
    with pytest.raises(GrantError) as caught:
        bind_identities(
            intent,
            broker_key=binding.dispatch_key,
            environment=ENVIRONMENT,
            account_namespace=ACCOUNT,
            campaign=CAMPAIGN,
        )
    assert caught.value.reason == "BROKER_IDENTITY_REJECTED"
    with pytest.raises(GrantError) as derived:
        bind_identities(
            intent,
            broker_key=binding.persistence_identity,
            environment=ENVIRONMENT,
            account_namespace=ACCOUNT,
            campaign=CAMPAIGN,
        )
    assert derived.value.reason == "BROKER_IDENTITY_REJECTED"


def test_commit_reread_replay_and_lost_acknowledgement_never_submit() -> None:
    ledger = MemoryLedger()
    assert ledger.real_postgresql == "NOT_RUN"
    early = ledger.open_reader()
    writer = ledger.begin()
    with pytest.raises(GrantError) as still_open:
        writer.reopen()
    assert still_open.value.reason == "TRANSACTION_STILL_OPEN"
    first = confirm_admission(writer, _intent(), **_bind())
    assert first.reason == "DURABLE_FIELD_MISSING"
    assert first.visible is True
    assert first.missing_fields == MISSING_EXECUTION_FIELDS
    assert first.submit_permitted is False
    assert first.durable_order_permitted is False
    assert first.postgresql_accepted is False
    assert first.real_postgresql == "NOT_RUN"
    assert writer.open is False
    assert early.read("intent0001") is None
    confirmed = writer.reopen()
    stored = confirmed.read("intent0001")
    assert stored is not None
    assert stored.broker_client_order_id == "lane2order0001"
    assert confirmed.durable_order_permitted is False
    assert confirmed.real_postgresql == "NOT_RUN"
    assert ledger.writes == 1
    replay = confirm_admission(ledger.begin(), _intent(), **_bind())
    assert replay.reason == "DUPLICATE_REPLAY"
    assert replay.visible is True
    assert replay.resubmit_permitted is False
    assert ledger.writes == 1
    lost = confirm_admission(
        ledger.begin(commit_result="UNKNOWN"), _intent("intent0002"), **_bind("order0002")
    )
    assert lost.reason == "COMMIT_ACK_UNKNOWN"
    assert lost.visible is False
    assert "intent0002" not in ledger.committed
    written = confirm_admission(
        ledger.begin(commit_result="LOST_AFTER_WRITE"), _intent("intent0003"), **_bind("order0003")
    )
    assert written.reason == "COMMIT_ACK_UNKNOWN"
    assert written.visible is True
    assert written.durable_order_permitted is False
    assert ledger.writes == 2
    absent = confirm_admission(
        ledger.begin(commit_result="ROLLED_BACK"), _intent("intent0004"), **_bind("order0004")
    )
    assert absent.reason == "ADMISSION_NOT_COMMITTED"
    assert absent.visible is False
    down = confirm_admission(
        ledger.begin(), _intent("intent0005"), unavailable=True, **_bind("order0005")
    )
    assert down.reason == "DATABASE_UNAVAILABLE"
    assert ledger.writes == 2


def test_cross_campaign_cross_account_and_identity_collision() -> None:
    ledger = MemoryLedger()
    assert confirm_admission(ledger.begin(), _intent(), **_bind()).reason == "DURABLE_FIELD_MISSING"
    cross = confirm_admission(
        ledger.begin(),
        _intent(),
        broker_key="order0001",
        environment=ENVIRONMENT,
        account_namespace=ACCOUNT,
        campaign="othercampaign",
    )
    assert cross.reason == "CROSS_CAMPAIGN"
    account = confirm_admission(
        ledger.begin(),
        _intent(),
        broker_key="order0009",
        environment=ENVIRONMENT,
        account_namespace="otheraccount",
        campaign=CAMPAIGN,
    )
    assert account.reason == "CROSS_ACCOUNT"
    collision = confirm_admission(ledger.begin(), _intent("intent0008"), **_bind())
    assert collision.reason == "BROKER_IDENTITY_COLLISION"
    for _ in range(7):
        confirm_admission(ledger.begin(), _intent(f"intent{_}"), **_bind(f"order{_}"))
    exhausted = confirm_admission(ledger.begin(), _intent("intent9999"), **_bind("order9999"))
    assert exhausted.reason == "CAMPAIGN_COUNT_REJECTED"


def test_restart_lifecycle_does_not_resubmit_an_ambiguous_result() -> None:
    intent = _intent()
    transport = ScriptedOrderTransport(_fixture("new", "0"), fault="timeout")
    journal: dict[str, OrderLifecycleResult] = {}
    first = rehearse_offline(
        intent,
        transport,
        journal,
        restart_class=None,
        broker_client_order_id="lane2order0001",
        **_limits(),
    )
    assert first.reason == "RECONCILE_BEFORE_RESUBMIT"
    assert first.resubmit_permitted is False
    second = rehearse_offline(
        intent,
        transport,
        journal,
        restart_class=None,
        broker_client_order_id="lane2order0001",
        **_limits(),
    )
    assert second.reason == "RECONCILE_REQUIRED"
    assert transport.calls == 1
    restarted = rehearse_offline(
        intent,
        transport,
        journal,
        restart_class="RECONCILE_BEFORE_ANY_SEND",
        broker_client_order_id="lane2order0001",
    )
    assert restarted.reason == "RECONCILE_BEFORE_RESUBMIT"
    assert restarted.resubmit_permitted is False
    assert transport.calls == 1
    held = rehearse_offline(
        intent,
        ScriptedOrderTransport(_fixture("new", "0")),
        journal,
        restart_class="RECONCILE_BEFORE_ANY_SEND",
        broker_client_order_id="lane2order0001",
    )
    assert held.reason == "RECONCILE_BEFORE_RESUBMIT"
    assert held.safe_to_retry is False


def test_http_and_fill_rehearsals_keep_the_same_client_order_id() -> None:
    limited = rehearse_offline(
        _intent(),
        ScriptedOrderTransport(_fixture("new", "0"), fault="http_429"),
        {},
        restart_class=None,
        broker_client_order_id="lane2order0001",
        **_limits(),
    )
    failed = rehearse_offline(
        _intent(),
        ScriptedOrderTransport(_fixture("new", "0"), fault="http_503"),
        {},
        restart_class=None,
        broker_client_order_id="lane2order0001",
        **_limits(),
    )
    assert limited.reason == "RECONCILE_BEFORE_RESUBMIT"
    assert failed.reason == "RECONCILE_BEFORE_RESUBMIT"
    partial = rehearse_offline(
        _intent(),
        ScriptedOrderTransport(_fixture("partially_filled", "0.4")),
        {},
        restart_class=None,
        broker_client_order_id="lane2order0001",
        **_limits(),
    )
    filled = rehearse_offline(
        _intent(),
        ScriptedOrderTransport(_fixture("filled", "1")),
        {},
        restart_class=None,
        broker_client_order_id="lane2order0001",
        **_limits(),
    )
    rejected = rehearse_offline(
        _intent(),
        ScriptedOrderTransport(_fixture("rejected", "0")),
        {},
        restart_class=None,
        broker_client_order_id="lane2order0001",
        **_limits(),
    )
    assert partial.client_order_id == "lane2order0001"
    assert partial.submit_permitted is False
    assert filled.client_order_id == "lane2order0001"
    assert rejected.client_order_id == "lane2order0001"


def test_broker_mismatch_cancel_and_replace_stay_closed() -> None:
    intent = _intent()
    journal: dict[str, OrderLifecycleResult] = {}
    opened = rehearse_offline(
        intent,
        ScriptedOrderTransport(_fixture("new", "0")),
        journal,
        restart_class=None,
        broker_client_order_id="lane2order0001",
        **_limits(),
    )
    assert opened.reason == "OBSERVED"
    mismatch = rehearse_offline(
        intent,
        ScriptedOrderTransport(_fixture("filled", "1", broker="broker-2")),
        journal,
        restart_class="ACKNOWLEDGED",
        broker_client_order_id="lane2order0001",
        **_limits(),
    )
    assert mismatch.reason == "BROKER_ORDER_MISMATCH"
    cancel = rehearse_offline(
        intent,
        ScriptedOrderTransport(_fixture("canceled", "0")),
        journal,
        restart_class=None,
        broker_client_order_id="lane2order0001",
        action="cancel",
        **_limits(withdraw_count=0),
    )
    assert cancel.cancel_permitted is False
    replace = rehearse_offline(
        _intent(),
        ScriptedOrderTransport(_fixture("new", "0")),
        {},
        restart_class=None,
        broker_client_order_id="lane2order0001",
        action="replace",
        **_limits(replace_count=MAX_REPLACE_PER_DAY),
    )
    assert replace.reason == "MUTATION_COUNT_REJECTED"
    assert replace.replace_permitted is False


def test_one_read_retains_typed_evidence_without_a_second_exchange() -> None:
    body = {"timestamp": "2026-12-08T15:00:00Z", "is_open": True}
    transport = ScriptedRead(body)
    decision = observe_broker_read(
        "clock",
        transport,
        spent=0,
        retention=ReadRetention(
            observed_at=NOW,
            session_id=SESSION,
            campaign_id=CAMPAIGN,
            account_id=ACCOUNT,
        ),
    )
    assert decision.reason == "CLOCK_OPEN"
    assert decision.observation is not None
    assert decision.observation.is_open is True
    assert "timestamp" not in repr(decision)
    assert transport.calls == 1


def test_identity_replay_and_conflicting_reread_do_not_admit_again() -> None:
    ledger = MemoryLedger()
    assert confirm_admission(ledger.begin(), _intent(), **_bind()).visible is True
    other_env = confirm_admission(
        ledger.begin(),
        _intent(),
        broker_key="order0001",
        environment="otherenv",
        account_namespace=ACCOUNT,
        campaign=CAMPAIGN,
    )
    assert other_env.reason == "CROSS_ENVIRONMENT"
    other_key = confirm_admission(ledger.begin(), _intent(), **_bind("order0099"))
    assert other_key.reason == "BROKER_KEY_CONFLICT"
    assert ledger.writes == 1
    row = ledger.committed["intent0001"]
    planted = replace(row, intent_id="intent0099", broker_client_order_id="lane2order0099")
    del ledger.committed["intent0001"]
    ledger.by_broker.clear()
    ledger.committed["intent0099"] = planted
    ledger.by_broker[planted.broker_client_order_id] = planted.intent_id
    collided = confirm_admission(ledger.begin(), _intent(), **_bind())
    assert collided.reason == "PERSISTENCE_IDENTITY_COLLISION"
    assert ledger.writes == 1
    restored = MemoryLedger()
    written = confirm_admission(
        restored.begin(commit_result="LOST_AFTER_WRITE"),
        _intent("intent0003"),
        **_bind("order0003"),
    )
    assert written.reason == "COMMIT_ACK_UNKNOWN"
    replay = confirm_admission(restored.begin(), _intent("intent0003"), **_bind("order0003"))
    assert replay.reason == "DUPLICATE_REPLAY"
    assert restored.writes == 1
    reconciled = reconcile_after_lost_ack(restored, _intent("intent0003"), **_bind("order0003"))
    assert reconciled.reason == "COMMIT_ACK_UNKNOWN"
    assert reconciled.visible is True
    assert reconciled.durable_order_permitted is False
    assert reconciled.postgresql_accepted is False
    conflicted = restored.committed["intent0003"]
    restored.committed["intent0003"] = replace(
        conflicted, broker_client_order_id="lane2order0099"
    )
    conflict = reconcile_after_lost_ack(restored, _intent("intent0003"), **_bind("order0003"))
    assert conflict.reason == "CONFLICTING_REREAD"
    assert conflict.submit_permitted is False
    assert restored.writes == 1
    tampered = MemoryLedger()
    tampered.real_postgresql = "ACCEPTED"
    refused = confirm_admission(tampered.begin(), _intent(), **_bind())
    assert refused.reason == "POSTGRESQL_UNACCEPTED"
    assert refused.postgresql_accepted is False
    assert tampered.writes == 0


def test_readiness_reports_the_first_blocker_and_never_permits_submission(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ready = evaluate_readiness(
        _intent(),
        **_gate(),
        ownership_claimed=True,
        historical_claimed=True,
    )
    assert ready.reason == "OWNERSHIP_UNCONFIRMED"
    assert "COMMIT_UNCONFIRMED" in ready.remaining
    assert "DURABLE_FIELD_MISSING" in ready.remaining
    assert "ORDER_DURABILITY_UNAVAILABLE" in ready.remaining
    assert ready.missing_fields == MISSING_EXECUTION_FIELDS
    assert ready.submit_permitted is False
    assert ready.network_permitted is False
    stale = evaluate_readiness(_intent(), **_gate(now=NOW + timedelta(minutes=3)))
    assert stale.reason == "STALE_CLOCK"
    crossed = _gate()
    crossed["asset"].campaign_id = "othercampaign"
    assert evaluate_readiness(_intent(), **crossed).reason == "CAMPAIGN_IDENTITY_MISMATCH"
    other_account = _gate()
    other_account["positions"].account_id = "otheraccount"
    assert evaluate_readiness(_intent(), **other_account).reason == "ACCOUNT_MISMATCH"
    aged = _gate()
    aged["positions"].observed_at = NOW - timedelta(minutes=3)
    aged_decision = evaluate_readiness(_intent(), **aged)
    assert aged_decision.reason == "STALE_OBSERVATION"
    assert aged_decision.submit_permitted is False
    forged = _gate()
    forged["orders"].historical_fills_included = True
    forged_decision = evaluate_readiness(
        _intent(), **forged, historical_claimed=True, ownership_claimed=True
    )
    assert forged_decision.reason == "FORGED_HISTORICAL_FILL"
    assert forged_decision.submit_permitted is False
    limited = evaluate_readiness(_intent(), **_gate(day_count=3))
    assert "DAY_COUNT_REJECTED" in (limited.reason, *limited.remaining)
    record = CorrelationRecord(
        client_order_identity="coi1:dryrun:accountlabel:aa",
        intent_id="intent0001",
        decision_id="decision0001",
        dispatch_key="v1:dispatch:intent0001:aa",
        environment=ENVIRONMENT,
        account_namespace=ACCOUNT,
        campaign=CAMPAIGN,
        recovery_state="DRY_RUN_ADMITTED",
        inventory="ABSENT",
        restart_class="NOT_SENT",
        inserted=True,
    )
    assert missing_execution_fields(record) == MISSING_EXECUTION_FIELDS
    monkeypatch.setattr("swingtrade.alpaca_paper_campaign.authorize_campaign", lambda: None)
    with pytest.raises(GrantError) as caught:
        submit_campaign_order()
    assert caught.value.reason == "ORDER_DURABILITY_UNAVAILABLE"
    invalid = evaluate_readiness(_intent(), **_gate(notional=Decimal("NaN"), day_count=True))
    assert "NOTIONAL_REJECTED" in (invalid.reason, *invalid.remaining)
    assert "DAY_COUNT_REJECTED" in (invalid.reason, *invalid.remaining)
    assert invalid.submit_permitted is False
    infinite = evaluate_readiness(_intent(), **_gate(limit_price=Decimal("Infinity")))
    assert "LIMIT_REJECTED" in (infinite.reason, *infinite.remaining)


@pytest.mark.parametrize(
    ("overrides", "drop", "reason", "action"),
    [
        ({}, "day_count", "DAY_COUNT_UNCONFIRMED", "submit"),
        ({"day_count": True}, None, "DAY_COUNT_REJECTED", "submit"),
        ({"day_count": -1}, None, "DAY_COUNT_REJECTED", "submit"),
        ({"day_count": "0"}, None, "DAY_COUNT_REJECTED", "submit"),
        ({}, "campaign_count", "CAMPAIGN_COUNT_UNCONFIRMED", "submit"),
        ({"campaign_count": True}, None, "CAMPAIGN_COUNT_REJECTED", "submit"),
        ({}, "open_count", "OPEN_ORDER_UNCONFIRMED", "submit"),
        ({"open_count": True}, None, "OPEN_ORDER_REJECTED", "submit"),
        ({}, "position", "POSITION_UNCONFIRMED", "submit"),
        ({"position": Decimal("-1")}, None, "POSITION_REJECTED", "submit"),
        ({"position": Decimal("NaN")}, None, "POSITION_REJECTED", "submit"),
        ({"position": Decimal("Infinity")}, None, "POSITION_REJECTED", "submit"),
        ({}, "limit_price", "LIMIT_UNCONFIRMED", "submit"),
        ({"limit_price": "180"}, None, "LIMIT_REJECTED", "submit"),
        ({"limit_price": Decimal("NaN")}, None, "LIMIT_REJECTED", "submit"),
        ({}, "notional", "NOTIONAL_UNCONFIRMED", "submit"),
        ({"notional": Decimal("-5")}, None, "NOTIONAL_REJECTED", "submit"),
        ({"notional": Decimal("NaN")}, None, "NOTIONAL_REJECTED", "submit"),
        ({"notional": Decimal("Infinity")}, None, "NOTIONAL_REJECTED", "submit"),
        ({"session_attested": False}, None, "SESSION_UNATTESTED", "submit"),
        ({}, "session_attested", "SESSION_UNATTESTED", "submit"),
        ({}, "market_open", "CLOCK_UNCONFIRMED", "submit"),
        ({"market_open": "yes"}, None, "CLOCK_UNCONFIRMED", "submit"),
        ({"market_open": False}, None, "MARKET_CLOSED", "submit"),
        ({}, "inventory_known", "INVENTORY_UNCONFIRMED", "submit"),
        ({"inventory_known": False}, None, "INVENTORY_UNCONFIRMED", "submit"),
        ({}, "open_orders_known", "OPEN_ORDERS_UNCONFIRMED", "submit"),
        ({"open_orders_known": False}, None, "OPEN_ORDERS_UNCONFIRMED", "submit"),
        ({}, None, "ACTION_REJECTED", "transmit"),
    ],
)
def test_missing_or_invalid_limits_do_not_exchange(
    overrides: dict[str, object],
    drop: str | None,
    reason: str,
    action: str,
) -> None:
    limits = _limits(**overrides)
    if drop is not None:
        del limits[drop]
    transport = ScriptedOrderTransport(_fixture("new", "0"))
    journal: dict[str, OrderLifecycleResult] = {}
    decision = rehearse_offline(
        _intent(),
        transport,
        journal,
        restart_class=None,
        broker_client_order_id="lane2order0001",
        action=action,
        **limits,
    )
    assert decision.reason == reason
    assert decision.submit_permitted is False
    assert decision.safe_to_retry is False
    assert transport.calls == 0
    assert journal == {}


def test_invalid_mutation_counts_and_forged_quantities_do_not_exchange() -> None:
    cases = (
        ("replace", "replace_count", None),
        ("replace", "replace_count", True),
        ("replace", "replace_count", -1),
        ("replace", "replace_count", MAX_REPLACE_PER_DAY),
        ("cancel", "withdraw_count", None),
        ("cancel", "withdraw_count", True),
        ("cancel", "withdraw_count", -1),
        ("cancel", "withdraw_count", MAX_CANCEL_PER_DAY),
    )
    for action, name, value in cases:
        limits = _limits()
        if value is not None:
            limits[name] = value
        transport = ScriptedOrderTransport(_fixture("new", "0"))
        decision = rehearse_offline(
            _intent(),
            transport,
            {},
            restart_class=None,
            broker_client_order_id="lane2order0001",
            action=action,
            **limits,
        )
        assert decision.reason == "MUTATION_COUNT_REJECTED"
        assert decision.cancel_permitted is False
        assert decision.replace_permitted is False
        assert transport.calls == 0
    for quantity in (Decimal("-1"), Decimal("NaN"), Decimal("Infinity"), Decimal("2")):
        transport = ScriptedOrderTransport(_fixture("new", "0"))
        forged = rehearse_offline(
            _forged_intent(quantity),
            transport,
            {},
            restart_class=None,
            broker_client_order_id="coi1:dryrun:accountlabel:aa",
            **_limits(),
        )
        assert forged.reason == "BROKER_IDENTITY_REJECTED"
        assert transport.calls == 0
        transport = ScriptedOrderTransport(_fixture("new", "0"))
        decision = rehearse_offline(
            _forged_intent(quantity),
            transport,
            {},
            restart_class=None,
            broker_client_order_id="lane2order0001",
            **_limits(),
        )
        assert decision.reason == "QUANTITY_REJECTED"
        assert transport.calls == 0


def _intent(intent_id: str = "intent0001", key: str = "order0001") -> OrderIntent:
    return OrderIntent(
        intent_id=intent_id,
        run_id="run0001",
        decision_id="decision0001",
        instrument_id="AAPL",
        side=Side.BUY,
        quantity=Decimal("1"),
        mode=ExecutionMode.DRY_RUN,
        idempotency_key=key,
    )


def _forged_intent(quantity: Decimal) -> OrderIntent:
    intent = object.__new__(OrderIntent)
    values: dict[str, object] = {
        "intent_id": "intent0001",
        "run_id": "run0001",
        "decision_id": "decision0001",
        "instrument_id": "AAPL",
        "side": Side.BUY,
        "quantity": quantity,
        "mode": ExecutionMode.DRY_RUN,
        "idempotency_key": "order0001",
    }
    for name, value in values.items():
        object.__setattr__(intent, name, value)
    return intent


def _limits(**overrides: object) -> dict[str, object]:
    """Explicit offline fixture. The rehearsal supplies none of these."""
    values: dict[str, object] = {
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
    values.update(overrides)
    return values


def _bind(broker_key: str = "order0001") -> dict[str, str]:
    return {
        "broker_key": broker_key,
        "environment": ENVIRONMENT,
        "account_namespace": ACCOUNT,
        "campaign": CAMPAIGN,
    }


def _gate(**overrides: object) -> dict[str, object]:
    stamp = "2026-12-08T15:00:00Z"
    bound = {
        "observed_at": NOW,
        "session_id": SESSION,
        "campaign_id": CAMPAIGN,
        "account_id": ACCOUNT,
    }
    values: dict[str, object] = {
        "campaign_effective": True,
        "account_matches": True,
        "session_attested": True,
        "clock": parse_clock({"timestamp": stamp, "is_open": True}, **bound),
        "asset": parse_asset(
            {"symbol": "AAPL", "status": "active", "tradable": True}, **bound
        ),
        "orders": parse_orders([], **bound),
        "positions": parse_positions([], **bound),
        "session_id": SESSION,
        "now": NOW,
        "record": None,
        "commit_confirmed": True,
        "restart_class": "NOT_SENT",
        "broker_client_order_id": "lane2order0001",
        "expected_broker_order_id": None,
        "observed_broker_order_id": None,
        "notional": Decimal("180"),
        "limit_price": Decimal("180"),
        "open_count": 0,
        "day_count": 0,
        "campaign_count": 0,
    }
    values.update(overrides)
    return values


def _fixture(status: str, filled: str, broker: str = "broker-1") -> dict[str, object]:
    return {
        "id": broker,
        "client_order_id": "lane2order0001",
        "status": status,
        "qty": "1",
        "filled_qty": filled,
        "remaining_qty": "0" if filled == "1" else "1",
    }
