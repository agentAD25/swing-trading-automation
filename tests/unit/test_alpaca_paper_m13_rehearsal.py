"""Deterministic offline no-send rehearsal. No socket and no PostgreSQL claim."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from swingtrade.alpaca_paper_attempt import (
    PROVIDER_NAMESPACE,
    ExpectedCommitIdentity,
    finish_unsent_attempt,
    submit_paper_order,
)
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_order_plan import (
    build_paper_order_plan,
    classify_economic_identity,
    classify_injected_outcome,
    prepare_submission,
)
from swingtrade.execution_ledger_correlation import (
    EXCLUSIVE_NOT_FRESH,
    client_order_identity,
    reconcile_correlation,
)
from swingtrade.persistence import canonical_dispatch_key
from tests.unit.test_alpaca_paper_attempt import _closed, _stage
from tests.unit.test_execution_ledger_correlation import Connection, Published

STARTED = datetime(2026, 12, 8, 14, 0, tzinfo=UTC)


def execute_synthetic_rehearsal() -> dict[str, object]:
    """Run the unsent lifecycle on the in-memory correlation double."""

    steps: dict[str, str] = {}
    failed = ""
    plan = build_paper_order_plan(broker_key="order0001", limit_price=Decimal("180"))
    changed = build_paper_order_plan(broker_key="order0001", limit_price=Decimal("181"))
    steps["dispatch_key"] = (
        "MATCH" if canonical_dispatch_key(plan.intent) == plan.dispatch_key else "MISMATCH"
    )
    steps["idempotent"] = classify_economic_identity(plan, plan)
    steps["economic_conflict"] = classify_economic_identity(plan, changed)
    steps["client_order_id_unchanged"] = (
        "SAME" if plan.broker_client_order_id == changed.broker_client_order_id else "CHANGED"
    )
    published = Published()
    writer = Connection(published)
    staged = _stage(
        writer,
        plan.intent,
        broker_key=plan.broker_key,
        limit_price=plan.limit_price,
        notional=plan.limit_price,
        now=datetime(2026, 12, 8, 15, 0, tzinfo=UTC),
        session_started=STARTED,
    )
    steps["staged"] = staged.reason
    _closed(staged)
    confirmed = finish_unsent_attempt(
        writer, lambda: Connection(published), _expected(plan)
    )
    steps["confirmed"] = confirmed.reason
    steps["exclusive_attempt"] = str(confirmed.exclusive_attempt)
    _closed(confirmed)
    duplicate = _stage(
        Connection(published),
        plan.intent,
        broker_key=plan.broker_key,
        limit_price=plan.limit_price,
        notional=plan.limit_price,
        stem="attempt0002",
        now=datetime(2026, 12, 8, 15, 0, tzinfo=UTC),
        session_started=STARTED,
    )
    steps["duplicate"] = duplicate.reason
    _closed(duplicate)
    stored = reconcile_correlation(Connection(published), plan.intent.intent_id)
    steps["restart"] = "ABSENT" if stored is None else stored.recovery_state
    resubmit_closed = stored is not None and not stored.may_resubmit
    steps["restart_resubmit"] = "CLOSED" if resubmit_closed else "OPEN"
    lost_published = Published()

    class LostAck(Connection):
        def commit(self) -> None:
            super().commit()
            raise RuntimeError("ack")

    lost = LostAck(lost_published)
    lost_staged = _stage(
        lost,
        plan.intent,
        broker_key=plan.broker_key,
        limit_price=plan.limit_price,
        notional=plan.limit_price,
        stem="attempt0003",
        now=datetime(2026, 12, 8, 15, 0, tzinfo=UTC),
        session_started=STARTED,
    )
    steps["lost_staged"] = lost_staged.reason

    def reopen() -> Connection:
        raise AssertionError("reader")

    unknown = finish_unsent_attempt(lost, reopen, _expected(plan))
    steps["unknown_ack"] = unknown.reason
    _closed(unknown)
    recovered = reconcile_correlation(Connection(lost_published), plan.intent.intent_id)
    steps["unknown_reconcile"] = "ABSENT" if recovered is None else recovered.recovery_state
    steps["timeout"] = classify_injected_outcome({"status": "new"}, transport_reason="TIMEOUT")
    calls = {"count": 0}

    class Transport:
        def exchange(self, body: object) -> object:
            del body
            calls["count"] += 1
            return {}

    try:
        prepare_submission(plan, Transport())
        steps["prepare"] = "RETURNED"
    except GrantError as error:
        steps["prepare"] = error.reason
    try:
        submit_paper_order()
        steps["submit"] = "RETURNED"
    except GrantError as error:
        steps["submit"] = error.reason
    expected = {
        "dispatch_key": "MATCH",
        "idempotent": "IDEMPOTENT",
        "economic_conflict": "ECONOMIC_IDENTITY_CONFLICT",
        "client_order_id_unchanged": "SAME",
        "staged": "STAGED_UNSENT",
        "confirmed": "PRE_DISPATCH_AUTHORIZATION_REQUIRED",
        "exclusive_attempt": EXCLUSIVE_NOT_FRESH,
        "duplicate": "CORRELATION_CONFLICT",
        "restart": "SUBMISSION_ATTEMPTED",
        "restart_resubmit": "CLOSED",
        "lost_staged": "STAGED_UNSENT",
        "unknown_ack": "COMMIT_ACK_UNKNOWN",
        "unknown_reconcile": "SUBMISSION_ATTEMPTED",
        "timeout": "TIMEOUT",
        "prepare": "ORDER_DURABILITY_UNAVAILABLE",
        "submit": "ORDER_DURABILITY_UNAVAILABLE",
    }
    for name, value in expected.items():
        if steps.get(name) != value:
            failed = name
            break
    if calls["count"] != 0 and failed == "":
        failed = "transport"
    return {
        "broker_io": "NOT_USED",
        "cancel_permitted": False,
        "connect_allowed": False,
        "failed_step": failed,
        "live_read": "NOT_RUN",
        "mode": "SYNTHETIC_OFFLINE",
        "network_permitted": False,
        "postgresql": "NOT_RUN",
        "replace_permitted": False,
        "resubmit_permitted": False,
        "safe_to_retry": False,
        "status": "FAIL" if failed else "PASS",
        "steps": steps,
        "submit_permitted": False,
        "transport_calls": calls["count"],
    }


def _expected(plan: object) -> ExpectedCommitIdentity:
    from swingtrade.alpaca_paper_order_plan import PaperOrderPlan

    if type(plan) is not PaperOrderPlan:
        raise GrantError("INTENT_REJECTED")
    return ExpectedCommitIdentity(
        intent_id=plan.intent.intent_id,
        dispatch_key=plan.dispatch_key,
        client_order_identity=client_order_identity(
            plan.intent,
            environment="dry_run",
            account_namespace="acct_a",
            campaign="campaign_a",
        ),
        broker_client_order_id=plan.broker_client_order_id,
        provider_namespace=PROVIDER_NAMESPACE,
        environment="dry_run",
        account_namespace="acct_a",
        campaign="campaign_a",
        recovery_state="SUBMISSION_ATTEMPTED",
        restart_class="RECONCILE_BEFORE_ANY_SEND",
    )


def test_synthetic_rehearsal_runs_and_stays_offline() -> None:
    result = execute_synthetic_rehearsal()
    assert result["status"] == "PASS"
    assert result["mode"] == "SYNTHETIC_OFFLINE"
    assert result["postgresql"] == "NOT_RUN"
    assert result["broker_io"] == "NOT_USED"
    assert result["transport_calls"] == 0
    assert result["live_read"] == "NOT_RUN"
