"""Offline ledger checks. These tests do not open a database socket."""

from __future__ import annotations

import ast
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy.exc import SQLAlchemyError

from swingtrade.domain import ExecutionMode, OrderIntent, Side
from swingtrade.execution_ledger import (
    LedgerRejected,
    LedgerUnavailable,
    append_order_event,
    record_dry_run_intent,
    transition_outbox,
)
from swingtrade.persistence import canonical_dispatch_key
from swingtrade.state_machine import IntentState, TransitionEvidence

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "src" / "swingtrade" / "execution_ledger.py"
WHEN = datetime(2024, 6, 1, tzinfo=UTC)


class Boom:
    def in_transaction(self) -> bool:
        return True

    def execute(self, *_args: object, **_kwargs: object) -> object:
        raise AssertionError("sql")

    def begin_nested(self) -> object:
        raise AssertionError("sql")


def _intent(mode: ExecutionMode = ExecutionMode.DRY_RUN) -> OrderIntent:
    candidate = OrderIntent(
        intent_id="int_ledger_offline",
        run_id="run_lane4_ledger",
        decision_id="dec_ledger_offline",
        instrument_id="ins_ledger_offline",
        side=Side.BUY,
        quantity=Decimal("2"),
        mode=mode,
        idempotency_key="",
    )
    return replace(candidate, idempotency_key=canonical_dispatch_key(candidate))


def test_live_and_sim_intents_are_rejected_before_sql() -> None:
    for mode in (ExecutionMode.LIVE, ExecutionMode.SIM, ExecutionMode.LIVE_SHADOW):
        with pytest.raises(LedgerRejected):
            record_dry_run_intent(
                Boom(),
                _intent(mode),
                WHEN,
                event_id="evt_offline_live",
                correlation_id="corr_offline_live",
            )


def test_dispatched_event_is_rejected_before_sql() -> None:
    evidence = TransitionEvidence(
        event_id="evt_offline_dispatched",
        event_type="order_intent.dispatched.v1",
        aggregate_id="int_ledger_offline",
        aggregate_version=1,
        prior_state=IntentState.DISPATCH_PENDING,
        next_state=IntentState.DISPATCHED,
        reason_code="recorded",
        initiating_event_id="evt_offline_dispatched",
        causation_id="evt_offline_dispatched",
        correlation_id="corr_offline",
        effective_at=WHEN,
        recorded_at=WHEN,
    )
    with pytest.raises(LedgerRejected):
        append_order_event(Boom(), evidence)


def test_dispatched_outbox_state_is_rejected_before_sql() -> None:
    with pytest.raises(LedgerRejected):
        transition_outbox(
            Boom(),
            "int_ledger_offline",
            "v1:dispatch:int_ledger_offline:" + ("ab" * 32),
            IntentState.DISPATCHED,
        )


def test_writes_require_an_open_caller_transaction() -> None:
    class Idle(Boom):
        def in_transaction(self) -> bool:
            return False

    with pytest.raises(LedgerRejected):
        record_dry_run_intent(
            Idle(),
            _intent(),
            WHEN,
            event_id="evt_offline_idle",
            correlation_id="corr_offline_idle",
        )


def test_a_failed_write_is_not_retried() -> None:
    class Once:
        def __init__(self) -> None:
            self.calls = 0

        def in_transaction(self) -> bool:
            return True

        def begin_nested(self) -> object:
            return self

        def commit(self) -> None:
            return None

        def rollback(self) -> None:
            return None

        def execute(self, *_args: object, **_kwargs: object) -> object:
            self.calls += 1
            raise SQLAlchemyError()

    connection = Once()
    with pytest.raises(LedgerUnavailable) as caught:
        record_dry_run_intent(
            connection,
            _intent(),
            WHEN,
            event_id="evt_offline_once",
            correlation_id="corr_offline_once",
        )
    assert connection.calls == 1
    assert str(caught.value) == "LEDGER_UNAVAILABLE"
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None


def test_module_does_not_dispatch_or_commit_the_caller_transaction() -> None:
    source = SOURCE.read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr == "commit":
            owner = node.value
            if isinstance(owner, ast.Name) and owner.id == "connection":
                raise AssertionError("caller commit")
        if isinstance(node, ast.Name) and node.id in {"create_engine", "urlopen"}:
            raise AssertionError(node.id)
    for prohibited in ("alpaca", "broker", "submit_order", "psycopg.connect"):
        assert prohibited not in source
