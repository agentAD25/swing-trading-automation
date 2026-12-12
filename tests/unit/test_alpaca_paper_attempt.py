"""Offline M10 attempt sequencing. No network, database socket, or order send."""

from __future__ import annotations

import ast
import threading
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import SQLAlchemyError

from swingtrade.alpaca_paper_attempt import (
    PRE_DISPATCH_AUTHORIZATION_REQUIRED,
    UNPERSISTED_OWNERSHIP,
    AttemptDecision,
    ExpectedCommitIdentity,
    build_unsent_request,
    classify_synthetic_response,
    finish_unsent_attempt,
    isolation_contract,
    mutation_refusal,
    record_observed_outcome,
    stage_unsent_attempt,
    submit_paper_order,
)
from swingtrade.alpaca_paper_correlation_consumer import missing_execution_fields
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_observations import parse_individual_order
from swingtrade.domain import ExecutionMode, OrderIntent, Side
from swingtrade.execution_ledger_correlation import (
    RecoveryState,
    admit_correlation,
    advance_correlation,
    claim_exclusive_attempt,
    client_order_identity,
    inventory_readiness,
    reconcile_correlation,
)
from swingtrade.persistence import canonical_dispatch_key
from tests.unit.test_execution_ledger_correlation import Connection, Published, economy, seed

NOW = datetime(2026, 12, 8, 15, 0, tzinfo=UTC)
STARTED = datetime(2026, 12, 8, 14, 0, tzinfo=UTC)
SESSION = STARTED.strftime("%Y-%m-%dT%H:%M:%SZ")
ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "src" / "swingtrade" / "alpaca_paper_attempt.py"


def _intent(intent_id: str = "intent0001", *, side: Side = Side.BUY) -> OrderIntent:
    candidate = OrderIntent(
        intent_id=intent_id,
        run_id="run0001",
        decision_id="decision0001",
        instrument_id="AAPL",
        side=side,
        quantity=Decimal("1"),
        mode=ExecutionMode.DRY_RUN,
        idempotency_key="",
    )
    return replace(candidate, idempotency_key=canonical_dispatch_key(candidate))


def _persist(
    connection: object,
    intent: OrderIntent,
    effective_at: datetime,
    *,
    event_id: str,
    correlation_id: str,
) -> None:
    del effective_at, event_id, correlation_id
    assert isinstance(connection, Connection)
    seed(connection, intent)
    economy(connection, intent)


def _stage(
    connection: Connection,
    intent: OrderIntent | None = None,
    *,
    stem: str = "attempt0001",
    broker_key: str = "order0001",
    campaign: str = "campaign_a",
    account_namespace: str = "acct_a",
    environment: str = "dry_run",
    **overrides: object,
) -> AttemptDecision:
    values: dict[str, object] = {
        "now": NOW,
        "session_started": STARTED,
        "notional": Decimal("180"),
        "limit_price": Decimal("180"),
        "day_count": 0,
        "open_order_count": 0,
        "position_qty": Decimal("0"),
        "cancel_count": 0,
        "replace_count": 0,
        "broker_gets_spent": 0,
        "account_gets_spent": 0,
    }
    values.update(overrides)
    return stage_unsent_attempt(
        connection,
        intent or _intent(),
        environment=environment,
        account_namespace=account_namespace,
        campaign=campaign,
        broker_key=broker_key,
        event_stem=stem,
        persist_intent=_persist,
        **values,  # type: ignore[arg-type]
    )


def _body(**overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "id": "broker0001",
        "client_order_id": "lane2order0001",
        "symbol": "AAPL",
        "side": "buy",
        "type": "limit",
        "time_in_force": "day",
        "qty": "1",
        "filled_qty": "0",
        "status": "new",
        "created_at": "2026-12-08T14:58:00Z",
        "updated_at": "2026-12-08T14:59:00Z",
    }
    body.update(overrides)
    return body


def _observation(**overrides: object) -> object:
    body = _body(**overrides)
    return parse_individual_order(
        body,
        route="order_client",
        lookup_identity=str(body["client_order_id"]),
        observed_at=NOW,
        session_id=SESSION,
        campaign_id="campaign_a",
        account_id="acct_a",
    )


def _expected(**overrides: object) -> ExpectedCommitIdentity:
    intent = _intent()
    values: dict[str, object] = {
        "intent_id": intent.intent_id,
        "dispatch_key": intent.idempotency_key,
        "client_order_identity": client_order_identity(
            intent,
            environment="dry_run",
            account_namespace="acct_a",
            campaign="campaign_a",
        ),
        "broker_client_order_id": "lane2order0001",
        "provider_namespace": "alpaca_paper",
        "environment": "dry_run",
        "account_namespace": "acct_a",
        "campaign": "campaign_a",
        "recovery_state": "SUBMISSION_ATTEMPTED",
        "restart_class": "RECONCILE_BEFORE_ANY_SEND",
    }
    values.update(overrides)
    return ExpectedCommitIdentity(**values)  # type: ignore[arg-type]


def _closed(decision: AttemptDecision) -> None:
    assert decision.connect_allowed is False
    assert decision.submit_permitted is False
    assert decision.network_permitted is False
    assert decision.cancel_permitted is False
    assert decision.replace_permitted is False
    assert decision.resubmit_permitted is False
    assert decision.safe_to_retry is False
    assert decision.durable_order_permitted is False
    assert decision.dispatch_permitted is False
    assert decision.campaign_owned is False
    assert decision.historical_fill_confirmed is False
    assert decision.position_flat is False
    assert decision.labels_prove_broker_ownership is False
    assert decision.missing_ownership == UNPERSISTED_OWNERSHIP
    assert "signed_campaign_id" in decision.missing_ownership
    assert "verified_alpaca_account_uuid" in decision.missing_ownership


def test_staged_attempt_is_unsent_and_a_committed_reread_still_refuses_dispatch() -> None:
    published = Published()
    connection = Connection(published)
    staged = _stage(connection)
    assert staged.reason == "STAGED_UNSENT"
    assert staged.recovery_state == "SUBMISSION_ATTEMPTED"
    assert staged.restart_class == "RECONCILE_BEFORE_ANY_SEND"
    assert staged.exclusive_attempt == "NOT_FRESH"
    _closed(staged)
    assert reconcile_correlation(Connection(published), "intent0001") is None
    finished = finish_unsent_attempt(connection, lambda: Connection(published), _expected())
    assert finished.reason == PRE_DISPATCH_AUTHORIZATION_REQUIRED
    assert finished.recovery_state == "SUBMISSION_ATTEMPTED"
    _closed(finished)
    restarted = reconcile_correlation(Connection(published), "intent0001")
    assert restarted is not None
    assert restarted.broker_client_order_id == "lane2order0001"
    assert restarted.client_order_identity.startswith("coi1:")
    assert restarted.authorizes_submission is False
    again = _stage(Connection(published), stem="attempt0002")
    assert again.reason == "CORRELATION_CONFLICT"
    _closed(again)


def test_missing_counters_block_before_admission_and_limits_do_not_substitute() -> None:
    connection = Connection()
    missing = _stage(connection, day_count=None)
    assert missing.reason == "DAY_COUNT_UNAVAILABLE"
    assert connection.events == []
    _closed(missing)
    assert _stage(Connection(), open_order_count=None).reason == "OPEN_ORDERS_UNAVAILABLE"
    assert _stage(Connection(), position_qty=None).reason == "POSITION_UNAVAILABLE"
    assert _stage(Connection(), cancel_count=None).reason == "CANCEL_COUNT_UNAVAILABLE"
    assert _stage(Connection(), replace_count=None).reason == "REPLACE_COUNT_UNAVAILABLE"
    assert _stage(Connection(), broker_gets_spent=None).reason == "BROKER_BUDGET_UNAVAILABLE"
    assert _stage(Connection(), account_gets_spent=None).reason == "ACCOUNT_BUDGET_UNAVAILABLE"
    assert _stage(Connection(), day_count=3).reason == "DAY_COUNT_REJECTED"
    assert _stage(Connection(), open_order_count=1).reason == "OPEN_ORDER_REJECTED"
    assert _stage(Connection(), cancel_count=8).reason == "CANCEL_COUNT_REJECTED"
    assert _stage(Connection(), replace_count=4).reason == "REPLACE_COUNT_REJECTED"
    assert _stage(Connection(), broker_gets_spent=100).reason == "BROKER_BUDGET_EXHAUSTED"
    assert _stage(Connection(), account_gets_spent=30).reason == "ACCOUNT_BUDGET_EXHAUSTED"
    assert _stage(Connection(), position_qty=Decimal("1")).reason == "POSITION_REJECTED"
    sell = _stage(Connection(), _intent(side=Side.SELL))
    assert sell.reason == "HISTORICAL_FILL_UNCONFIRMED"
    assert sell.campaign_owned is False


def test_duplicate_intent_client_id_and_cross_account_do_not_create_a_second_send() -> None:
    published = Published()
    writer = Connection(published)
    assert _stage(writer).reason == "STAGED_UNSENT"
    writer.commit()
    duplicate_intent = _stage(Connection(published), stem="attempt0002")
    assert duplicate_intent.reason == "CORRELATION_CONFLICT"
    other = _intent("intent0002")
    duplicate_client = _stage(Connection(published), other, stem="attempt0003")
    assert duplicate_client.reason == "CORRELATION_CONFLICT"
    cross_writer = Connection(published)
    cross = _stage(
        cross_writer,
        _intent("intent0003"),
        stem="attempt0004",
        broker_key="order0003",
        account_namespace="acct_b",
        campaign="campaign_b",
    )
    assert cross.reason == "STAGED_UNSENT"
    assert cross.campaign_owned is False
    assert cross.dispatch_permitted is False
    cross_writer.commit()
    replay = _stage(
        Connection(published),
        _intent("intent0003"),
        stem="attempt0005",
        broker_key="order0003",
        account_namespace="acct_a",
        campaign="campaign_a",
    )
    assert replay.reason == "CORRELATION_CONFLICT"
    _closed(replay)


def test_rollback_unavailable_and_lost_commit_ack_refuse_dispatch() -> None:
    published = Published()
    writer = Connection(published)
    assert _stage(writer).reason == "STAGED_UNSENT"
    writer.rollback()
    assert reconcile_correlation(Connection(published), "intent0001") is None
    down = Connection()

    def fail(statement: object, parameters: dict[str, object] | None = None) -> object:
        del statement, parameters
        raise SQLAlchemyError("down")

    down.execute = fail  # type: ignore[method-assign]
    unavailable = _stage(down)
    assert unavailable.reason == "DATABASE_UNAVAILABLE"
    _closed(unavailable)

    class FailedBeforePersistence(Connection):
        def commit(self) -> None:
            raise RuntimeError("before")

    failed_published = Published()
    failed = FailedBeforePersistence(failed_published)
    assert _stage(failed).reason == "STAGED_UNSENT"
    hidden = finish_unsent_attempt(failed, lambda: Connection(failed_published), _expected())
    assert hidden.reason == "COMMIT_ACK_UNKNOWN"
    assert hidden.dispatch_permitted is False
    assert reconcile_correlation(Connection(failed_published), "intent0001") is None

    class LostAck(Connection):
        def commit(self) -> None:
            super().commit()
            raise RuntimeError("ack")

    def reopen() -> Connection:
        raise AssertionError("reader")

    lost_published = Published()
    lost = LostAck(lost_published)
    assert _stage(lost).reason == "STAGED_UNSENT"
    unknown = finish_unsent_attempt(lost, reopen, _expected())
    assert unknown.reason == "COMMIT_ACK_UNKNOWN"
    assert unknown.reason != PRE_DISPATCH_AUTHORIZATION_REQUIRED
    stored = reconcile_correlation(Connection(lost_published), "intent0001")
    assert stored is not None
    assert stored.recovery_state == "SUBMISSION_ATTEMPTED"
    assert stored.authorizes_submission is False


def test_restart_before_and_after_the_attempt_commit_does_not_send() -> None:
    published = Published()
    writer = Connection(published)
    before = _stage(writer)
    assert before.reason == "STAGED_UNSENT"
    assert reconcile_correlation(Connection(published), "intent0001") is None
    finish_unsent_attempt(writer, lambda: Connection(published), _expected())
    after = reconcile_correlation(Connection(published), "intent0001")
    assert after is not None
    assert after.recovery_state == "SUBMISSION_ATTEMPTED"
    assert after.restart_class == "RECONCILE_BEFORE_ANY_SEND"
    fresh = _stage(Connection(published), stem="attempt0099")
    assert fresh.reason == "CORRELATION_CONFLICT"
    assert fresh.safe_to_retry is False


def test_provider_outcomes_keep_the_broker_id_and_do_not_flatten_a_partial_cancel() -> None:
    connection = Connection()
    assert _stage(connection).reason == "STAGED_UNSENT"
    accepted = record_observed_outcome(
        connection,
        "intent0001",
        _observation(),
        event_id="attempt0001_open",
        bound_session_id=SESSION,
        bound_campaign_id="campaign_a",
        bound_account_id="acct_a",
    )
    assert accepted.reason == "MATCHING_OPEN_ORDER"
    _closed(accepted)
    stored = reconcile_correlation(connection, "intent0001")
    assert stored is not None
    assert stored.broker_order_id == "broker0001"
    assert stored.filled_qty == "0"
    carried = missing_execution_fields(stored)
    assert "broker_order_id" not in carried
    assert "alpaca_client_order_id" not in carried
    assert "historical_fill" in carried
    assert "commit_confirmation" in carried
    partial = record_observed_outcome(
        connection,
        "intent0001",
        _observation(status="partially_filled", filled_qty="0.4"),
        event_id="attempt0001_part",
        bound_session_id=SESSION,
        bound_campaign_id="campaign_a",
        bound_account_id="acct_a",
    )
    assert partial.reason == "PARTIAL_FILL"
    published = connection.published
    connection.commit()
    crashed = reconcile_correlation(Connection(published), "intent0001")
    assert crashed is not None and crashed.filled_qty == "0.4"
    writer = Connection(published)
    conflict = record_observed_outcome(
        writer,
        "intent0001",
        _observation(id="broker9999", status="partially_filled", filled_qty="0.4"),
        event_id="attempt0001_swap",
        bound_session_id=SESSION,
        bound_campaign_id="campaign_a",
        bound_account_id="acct_a",
    )
    assert conflict.reason == "BROKER_ORDER_MISMATCH"
    regressed = record_observed_outcome(
        writer,
        "intent0001",
        _observation(status="new", filled_qty="0"),
        event_id="attempt0001_back",
        bound_session_id=SESSION,
        bound_campaign_id="campaign_a",
        bound_account_id="acct_a",
    )
    assert regressed.reason == "CONFLICTING_QUANTITY"
    canceled = record_observed_outcome(
        writer,
        "intent0001",
        _observation(status="canceled", filled_qty="0.4", updated_at="2026-12-08T14:59:30Z"),
        event_id="attempt0001_stop",
        bound_session_id=SESSION,
        bound_campaign_id="campaign_a",
        bound_account_id="acct_a",
    )
    assert canceled.reason == "CANCELED_PARTIAL_FILL"
    assert canceled.position_flat is False
    readiness = inventory_readiness(writer, "intent0001")
    assert readiness.fresh is False
    assert readiness.dispatch_eligible is False


def test_timeout_and_http_faults_are_not_recorded_as_rejections() -> None:
    connection = Connection()
    assert _stage(connection).reason == "STAGED_UNSENT"
    before = len(connection.events)
    for reason in ("TIMEOUT", "HTTP_429", "HTTP_5XX"):
        held = record_observed_outcome(
            connection,
            "intent0001",
            None,
            event_id="attempt0001_hold",
            transport_reason=reason,
        )
        assert held.reason == reason
        assert held.safe_to_retry is False
        _closed(held)
    assert len(connection.events) == before
    stored = reconcile_correlation(connection, "intent0001")
    assert stored is not None
    assert stored.recovery_state == "SUBMISSION_ATTEMPTED"
    assert stored.broker_status is None
    unknown = record_observed_outcome(
        connection,
        "intent0001",
        _observation(status="submission_unknown"),
        event_id="attempt0001_unkn",
        bound_session_id=SESSION,
        bound_campaign_id="campaign_a",
        bound_account_id="acct_a",
    )
    assert unknown.reason == "UNKNOWN_SUBMISSION"
    assert unknown.reconcile_required is True
    copied = record_observed_outcome(
        connection,
        "intent0001",
        _observation(status="filled", filled_qty="1", filled_at="2026-12-08T14:59:10Z"),
        event_id="attempt0001_fill",
        bound_session_id="copied-session",
        bound_campaign_id="campaign_a",
        bound_account_id="acct_a",
    )
    assert copied.reason == "SESSION_MISMATCH"
    assert copied.campaign_owned is False


def test_two_attempts_and_host_bypass_cannot_send() -> None:
    connection = Connection()
    barrier = threading.Barrier(2)
    found: list[AttemptDecision] = []

    def once(stem: str) -> None:
        barrier.wait(timeout=5)
        found.append(_stage(connection, stem=stem))

    threads = [
        threading.Thread(target=once, args=("attempt0001",)),
        threading.Thread(target=once, args=("attempt0002",)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)
    assert len(found) == 2
    assert [item.reason for item in found].count("STAGED_UNSENT") == 1
    assert [item.reason for item in found].count("CORRELATION_CONFLICT") == 1
    assert all(item.submit_permitted is False for item in found)
    assert mutation_refusal("POST", "https://paper-api.alpaca.markets/v2/orders") == (
        "ORDER_DURABILITY_UNAVAILABLE"
    )
    assert mutation_refusal("POST", "https://api.alpaca.markets/v2/orders") == "LIVE_HOST_DENIED"
    assert mutation_refusal("DELETE", "https://paper-api.alpaca.markets/v2/orders/broker0001") == (
        "ORDER_DURABILITY_UNAVAILABLE"
    )
    request_intent = replace(_intent(), idempotency_key="order0001")
    request = build_unsent_request(
        request_intent,
        notional=Decimal("180"),
        limit_price=Decimal("180"),
        open_count=0,
        day_count=0,
        campaign_count=0,
        position=Decimal("0"),
        session_attested=True,
        market_open=True,
    )
    assert request["symbol"] == "AAPL"
    assert request["type"] == "limit"
    assert request["time_in_force"] == "day"
    assert request["qty"] == "1"
    assert request["sendable"] == "false"
    assert request["inventory_verified"] == "false"
    assert request["open_orders_verified"] == "false"
    assert "inventory_known=True" not in SOURCE.read_text(encoding="utf-8")
    synthetic = classify_synthetic_response({"status": "filled", "filled_qty": "1"})
    assert synthetic.reason == "COMPLETE_FILL"
    assert synthetic.submit_permitted is False
    timeout = classify_synthetic_response(None, transport_reason="TIMEOUT")
    assert timeout.reason == "TIMEOUT"
    with pytest.raises(GrantError) as closed:
        submit_paper_order()
    assert closed.value.reason == "ORDER_DURABILITY_UNAVAILABLE"
    assert isolation_contract() == "READ_COMMITTED"
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    assert "urlopen" not in names
    assert "socket" not in names


def test_session_expiry_and_campaign_ceiling_stop_before_a_new_admission() -> None:
    expired = _stage(Connection(), now=STARTED + timedelta(hours=2, seconds=1))
    assert expired.reason == "SESSION_EXPIRED"
    assert expired.dispatch_permitted is False
    published = Published()
    for index in range(8):
        writer = Connection(published)
        decision = _stage(
            writer,
            _intent(f"intent{index}"),
            stem=f"stem{index}",
            broker_key=f"order{index}",
        )
        assert decision.reason == "STAGED_UNSENT"
        writer.commit()
    blocked = _stage(
        Connection(published),
        _intent("intent0009"),
        stem="stem0009",
        broker_key="order0009",
    )
    assert blocked.reason == "CAMPAIGN_COUNT_REJECTED"
    _closed(blocked)


def test_client_order_mismatch_writes_no_provider_outcome() -> None:
    published = Published()
    writer = Connection(published)
    assert _stage(writer).reason == "STAGED_UNSENT"
    writer.commit()
    restarted = Connection(published)
    before = len(restarted.events)
    mismatched = record_observed_outcome(
        restarted,
        "intent0001",
        _observation(client_order_id="lane2order9999", id="broker0001"),
        event_id="attempt0001_badclient",
        bound_session_id=SESSION,
        bound_campaign_id="campaign_a",
        bound_account_id="acct_a",
    )
    assert mismatched.reason == "CLIENT_ORDER_MISMATCH"
    assert len(restarted.events) == before
    _closed(mismatched)
    unstored = record_observed_outcome(
        restarted,
        "intent0001",
        _observation(client_order_id="lane2order9999"),
        event_id="attempt0001_noid",
        bound_session_id=SESSION,
        bound_campaign_id="campaign_a",
        bound_account_id="acct_a",
    )
    assert unstored.reason == "CLIENT_ORDER_MISMATCH"
    assert len(restarted.events) == before
    accepted = record_observed_outcome(
        restarted,
        "intent0001",
        _observation(),
        event_id="attempt0001_open",
        bound_session_id=SESSION,
        bound_campaign_id="campaign_a",
        bound_account_id="acct_a",
    )
    assert accepted.reason == "MATCHING_OPEN_ORDER"
    accepted_count = len(restarted.events)
    assert accepted_count > before
    swapped = record_observed_outcome(
        restarted,
        "intent0001",
        _observation(id="broker9999"),
        event_id="attempt0001_swap",
        bound_session_id=SESSION,
        bound_campaign_id="campaign_a",
        bound_account_id="acct_a",
    )
    assert swapped.reason == "BROKER_ORDER_MISMATCH"
    assert len(restarted.events) == accepted_count
    other_account = record_observed_outcome(
        restarted,
        "intent0001",
        _observation(),
        event_id="attempt0001_acct",
        bound_session_id=SESSION,
        bound_campaign_id="campaign_a",
        bound_account_id="acct_b",
    )
    assert other_account.reason == "ACCOUNT_MISMATCH"
    other_campaign = record_observed_outcome(
        restarted,
        "intent0001",
        _observation(),
        event_id="attempt0001_camp",
        bound_session_id=SESSION,
        bound_campaign_id="campaign_b",
        bound_account_id="acct_a",
    )
    assert other_campaign.reason == "CAMPAIGN_IDENTITY_MISMATCH"
    assert len(restarted.events) == accepted_count
    restarted.commit()
    conflict = record_observed_outcome(
        Connection(published),
        "intent0001",
        _observation(client_order_id="lane2order9999"),
        event_id="attempt0001_restart",
        bound_session_id=SESSION,
        bound_campaign_id="campaign_a",
        bound_account_id="acct_a",
    )
    assert conflict.reason == "CLIENT_ORDER_MISMATCH"
    stored = reconcile_correlation(Connection(published), "intent0001")
    assert stored is not None
    assert stored.broker_order_id == "broker0001"
    assert stored.recovery_state != "SUBMISSION_ATTEMPTED"


def test_claimed_replay_does_not_record_a_submission() -> None:
    connection = Connection()
    chosen = _intent()
    _persist(connection, chosen, NOW, event_id="unused", correlation_id="unused")
    admit_correlation(
        connection,
        chosen,
        environment="dry_run",
        account_namespace="acct_a",
        campaign="campaign_a",
        event_id="attempt0001_admit",
        broker_client_order_id="lane2order0001",
        provider_namespace="alpaca_paper",
    )
    advance_correlation(
        connection,
        chosen.intent_id,
        RecoveryState.ELIGIBLE_UNCLAIMED,
        event_id="attempt0001_elig",
    )
    claim_exclusive_attempt(connection, chosen.intent_id, event_id="attempt0001_claim")
    before = len(connection.events)
    replayed = _stage(connection)
    assert replayed.reason == "EXCLUSIVE_ATTEMPT_REJECTED"
    assert replayed.safe_to_retry is False
    _closed(replayed)
    stored = reconcile_correlation(connection, chosen.intent_id)
    assert stored is not None
    assert stored.recovery_state == "CLAIMED"
    assert stored.restart_class == "RESERVED_NOT_SENT"
    assert len(connection.events) == before
    connection.commit()
    durable = reconcile_correlation(Connection(connection.published), chosen.intent_id)
    assert durable is not None
    assert durable.recovery_state == "CLAIMED"


def test_refused_stage_rolls_back_before_a_later_commit() -> None:
    class FailLate(Connection):
        def __init__(self) -> None:
            super().__init__()
            self.inserts = 0

        def execute(self, statement: object, parameters: dict[str, object] | None = None) -> object:
            compiled = statement.compile(dialect=postgresql.dialect())  # type: ignore[attr-defined]
            if str(compiled).startswith("INSERT INTO domain_events"):
                self.inserts += 1
                if self.inserts >= 2:
                    raise SQLAlchemyError("late")
            return super().execute(statement, parameters)

    connection = FailLate()
    refused = _stage(connection)
    assert refused.reason == "DATABASE_UNAVAILABLE"
    assert connection.events == []
    connection.commit()
    assert reconcile_correlation(Connection(connection.published), "intent0001") is None
    bare = Connection()
    bare.begin_nested = None  # type: ignore[method-assign]
    blocked = _stage(bare)
    assert blocked.reason == "TRANSACTION_BOUNDARY_UNAVAILABLE"
    assert bare.events == []


def test_malformed_quantities_are_not_treated_as_zero() -> None:
    assert classify_synthetic_response({"status": "canceled"}).reason == "MALFORMED_BODY"
    assert classify_synthetic_response({"status": "canceled", "filled_qty": "NaN"}).reason == (
        "MALFORMED_BODY"
    )
    assert classify_synthetic_response(
        {"status": "partially_filled", "filled_qty": "Infinity"}
    ).reason == "MALFORMED_BODY"
    assert classify_synthetic_response({"status": "canceled", "filled_qty": "-1"}).reason == (
        "MALFORMED_BODY"
    )
    assert classify_synthetic_response({"status": "filled", "filled_qty": "nope"}).reason == (
        "MALFORMED_BODY"
    )
    assert classify_synthetic_response({"status": "filled", "filled_qty": "2"}).reason == (
        "MALFORMED_BODY"
    )
    assert classify_synthetic_response({"status": "canceled", "filled_qty": "0"}).reason == (
        "CANCELED_ORDER"
    )
    held = classify_synthetic_response(
        {"status": "canceled", "filled_qty": "NaN"}, transport_reason="TIMEOUT"
    )
    assert held.reason == "TIMEOUT"
    assert held.submit_permitted is False


class _ClosingReader(Connection):
    def __init__(
        self,
        published: Published,
        *,
        fail_read: bool = False,
        fail_close: bool = False,
    ) -> None:
        super().__init__(published)
        self.closed = False
        self.fail_read = fail_read
        self.fail_close = fail_close

    def execute(self, statement: object, parameters: dict[str, object] | None = None) -> object:
        if self.fail_read:
            raise SQLAlchemyError("reread")
        return super().execute(statement, parameters)

    def close(self) -> None:
        self.closed = True
        if self.fail_close:
            raise RuntimeError("close")


def test_finish_rejects_a_swapped_committed_identity() -> None:
    published = Published()
    writer = Connection(published)
    assert _stage(writer).reason == "STAGED_UNSENT"
    real = _expected()
    swapped = _expected(
        client_order_identity=real.client_order_identity[:-1] + "a",
        broker_client_order_id="lane2order9999",
        dispatch_key=real.dispatch_key[:-1] + "b",
    )
    opened: list[_ClosingReader] = []

    def reopen() -> _ClosingReader:
        reader = _ClosingReader(published)
        opened.append(reader)
        return reader

    decision = finish_unsent_attempt(writer, reopen, swapped)
    assert decision.reason == "COMMIT_IDENTITY_MISMATCH"
    assert opened[0].closed is True
    _closed(decision)
    stored = reconcile_correlation(Connection(published), "intent0001")
    assert stored is not None
    assert stored.intent_id == real.intent_id
    assert stored.dispatch_key == real.dispatch_key
    assert stored.client_order_identity == real.client_order_identity
    assert stored.broker_client_order_id == "lane2order0001"
    assert stored.provider_namespace == "alpaca_paper"
    assert decision.reason != PRE_DISPATCH_AUTHORIZATION_REQUIRED


def test_finish_rejects_a_different_campaign_or_account_label() -> None:
    published = Published()
    writer = Connection(published)
    assert _stage(writer).reason == "STAGED_UNSENT"
    opened: list[_ClosingReader] = []

    def reopen() -> _ClosingReader:
        reader = _ClosingReader(published)
        opened.append(reader)
        return reader

    decision = finish_unsent_attempt(
        writer,
        reopen,
        _expected(campaign="campaign_b", account_namespace="acct_b"),
    )
    assert decision.reason == "COMMIT_IDENTITY_MISMATCH"
    assert opened[0].closed is True
    assert decision.labels_prove_broker_ownership is False
    assert decision.campaign_owned is False
    stored = reconcile_correlation(Connection(published), "intent0001")
    assert stored is not None
    assert stored.campaign == "campaign_a"
    assert stored.account_namespace == "acct_a"


def test_failed_reread_closes_the_reader_and_does_not_confirm() -> None:
    published = Published()
    writer = Connection(published)
    assert _stage(writer).reason == "STAGED_UNSENT"
    opened: list[_ClosingReader] = []

    def reopen() -> _ClosingReader:
        reader = _ClosingReader(published, fail_read=True)
        opened.append(reader)
        return reader

    decision = finish_unsent_attempt(writer, reopen, _expected())
    assert decision.reason == "DATABASE_UNAVAILABLE"
    assert opened[0].closed is True
    assert decision.dispatch_permitted is False
    opened = _ClosingReader(published)

    def explode() -> object:
        raise RuntimeError("reopen")

    lost = finish_unsent_attempt(Connection(published), explode, _expected())
    assert lost.reason == "COMMIT_ACK_UNKNOWN"
    assert opened.closed is False
    _closed(lost)


def test_reader_close_failure_refuses_confirmation() -> None:
    published = Published()
    writer = Connection(published)
    assert _stage(writer).reason == "STAGED_UNSENT"
    opened: list[_ClosingReader] = []

    def reopen() -> _ClosingReader:
        reader = _ClosingReader(published, fail_close=True)
        opened.append(reader)
        return reader

    decision = finish_unsent_attempt(writer, reopen, _expected())
    assert decision.reason == "READER_CLOSE_FAILED"
    assert opened[0].closed is True
    assert decision.reason != PRE_DISPATCH_AUTHORIZATION_REQUIRED
    _closed(decision)
    stored = reconcile_correlation(Connection(published), "intent0001")
    assert stored is not None
    assert stored.recovery_state == "SUBMISSION_ATTEMPTED"


def test_lost_commit_rolls_the_writer_back_without_confirming() -> None:
    class Stuck(Connection):
        def commit(self) -> None:
            raise RuntimeError("lost")

        def rollback(self) -> None:
            raise RuntimeError("stuck")

    published = Published()
    writer = Stuck(published)
    assert _stage(writer).reason == "STAGED_UNSENT"
    decision = finish_unsent_attempt(writer, lambda: Connection(published), _expected())
    assert decision.reason == "WRITER_ROLLBACK_FAILED"
    assert decision.dispatch_permitted is False
    assert reconcile_correlation(Connection(published), "intent0001") is None
