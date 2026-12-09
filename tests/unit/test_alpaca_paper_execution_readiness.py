"""Offline M7 readiness. No broker call and no database connection."""

from __future__ import annotations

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
    first = confirm_admission(ledger.begin(), _intent(), **_bind())
    assert first.reason == "DURABLE_FIELD_MISSING"
    assert first.missing_fields == MISSING_EXECUTION_FIELDS
    assert first.submit_permitted is False
    replay = confirm_admission(ledger.begin(), _intent(), **_bind())
    assert replay.reason == "DUPLICATE_REPLAY"
    assert replay.resubmit_permitted is False
    lost = confirm_admission(
        ledger.begin(commit_result="UNKNOWN"), _intent("intent0002"), **_bind("order0002")
    )
    assert lost.reason == "COMMIT_ACK_UNKNOWN"
    assert "intent0002" not in ledger.committed
    written = confirm_admission(
        ledger.begin(commit_result="LOST_AFTER_WRITE"), _intent("intent0003"), **_bind("order0003")
    )
    assert written.reason == "COMMIT_ACK_UNKNOWN"
    assert written.durable_order_permitted is False
    absent = confirm_admission(
        ledger.begin(commit_result="ROLLED_BACK"), _intent("intent0004"), **_bind("order0004")
    )
    assert absent.reason == "ADMISSION_NOT_COMMITTED"
    down = confirm_admission(
        ledger.begin(), _intent("intent0005"), unavailable=True, **_bind("order0005")
    )
    assert down.reason == "DATABASE_UNAVAILABLE"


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
    )
    assert first.reason == "RECONCILE_BEFORE_RESUBMIT"
    assert first.resubmit_permitted is False
    second = rehearse_offline(
        intent,
        transport,
        journal,
        restart_class=None,
        broker_client_order_id="lane2order0001",
    )
    assert second.reason == "RECONCILE_REQUIRED"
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
    )
    failed = rehearse_offline(
        _intent(),
        ScriptedOrderTransport(_fixture("new", "0"), fault="http_503"),
        {},
        restart_class=None,
        broker_client_order_id="lane2order0001",
    )
    assert limited.reason == "RECONCILE_BEFORE_RESUBMIT"
    assert failed.reason == "RECONCILE_BEFORE_RESUBMIT"
    partial = rehearse_offline(
        _intent(),
        ScriptedOrderTransport(_fixture("partially_filled", "0.4")),
        {},
        restart_class=None,
        broker_client_order_id="lane2order0001",
    )
    filled = rehearse_offline(
        _intent(),
        ScriptedOrderTransport(_fixture("filled", "1")),
        {},
        restart_class=None,
        broker_client_order_id="lane2order0001",
    )
    rejected = rehearse_offline(
        _intent(),
        ScriptedOrderTransport(_fixture("rejected", "0")),
        {},
        restart_class=None,
        broker_client_order_id="lane2order0001",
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
    )
    assert opened.reason == "OBSERVED"
    mismatch = rehearse_offline(
        intent,
        ScriptedOrderTransport(_fixture("filled", "1", broker="broker-2")),
        journal,
        restart_class="ACKNOWLEDGED",
        broker_client_order_id="lane2order0001",
    )
    assert mismatch.reason == "BROKER_ORDER_MISMATCH"
    cancel = rehearse_offline(
        intent,
        ScriptedOrderTransport(_fixture("canceled", "0")),
        journal,
        restart_class=None,
        broker_client_order_id="lane2order0001",
        action="cancel",
    )
    assert cancel.cancel_permitted is False
    replace = rehearse_offline(
        _intent(),
        ScriptedOrderTransport(_fixture("new", "0")),
        {},
        restart_class=None,
        broker_client_order_id="lane2order0001",
        action="replace",
        replace_count=4,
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


def test_readiness_reports_the_first_blocker_and_never_permits_submission(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ready = evaluate_readiness(_intent(), **_gate())
    assert ready.reason == "OWNERSHIP_UNCONFIRMED"
    assert "DURABLE_FIELD_MISSING" in ready.remaining
    assert "ORDER_DURABILITY_UNAVAILABLE" in ready.remaining
    assert ready.missing_fields == MISSING_EXECUTION_FIELDS
    assert ready.submit_permitted is False
    assert ready.network_permitted is False
    stale = evaluate_readiness(_intent(), **_gate(now=NOW + timedelta(minutes=3)))
    assert stale.reason == "STALE_CLOCK"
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
