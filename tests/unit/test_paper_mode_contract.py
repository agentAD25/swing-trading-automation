"""PAPER is a distinct mode and is refused by every DRY_RUN-only path."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import create_engine

from swingtrade.broker import DryRunAdapter
from swingtrade.config import RuntimeConfig, UnsafeRuntimeError
from swingtrade.domain import ExecutionMode, OrderIntent, Side
from swingtrade.execution_ledger import LedgerRejected, record_dry_run_intent
from swingtrade.execution_ledger_correlation import admit_correlation
from swingtrade.execution_ledger_paper import (
    AUTHORIZES_SUBMISSION,
    PaperIntent,
    record_paper_intent,
)
from swingtrade.persistence import (
    DurableObservationError,
    PersistedIntent,
    PostgresIntentRepository,
    canonical_dispatch_key,
    canonical_economic_intent,
)
from swingtrade.safety import AuthorizationDenied, DispatchAuthorization, authorize_dispatch

WHEN = datetime(2026, 12, 13, tzinfo=UTC)


class Boom:
    def in_transaction(self) -> bool:
        return True

    def execute(self, *_args: object, **_kwargs: object) -> object:
        raise AssertionError("sql")

    def begin_nested(self) -> object:
        raise AssertionError("sql")


def order(mode: ExecutionMode) -> OrderIntent:
    candidate = OrderIntent(
        intent_id="intent_mode_0001",
        run_id="run_mode_0001",
        decision_id="decision_mode_001",
        instrument_id="instrument_equity",
        side=Side.BUY,
        quantity=Decimal("1"),
        mode=mode,
        idempotency_key="pending",
    )
    return replace(candidate, idempotency_key=canonical_dispatch_key(candidate))


def test_enum_adds_paper_without_changing_dry_run_identity() -> None:
    assert ExecutionMode.DRY_RUN.value == "DRY_RUN"
    assert ExecutionMode.PAPER.value == "PAPER"
    dry = canonical_economic_intent(order(ExecutionMode.DRY_RUN))
    paper = canonical_economic_intent(order(ExecutionMode.PAPER))
    assert dry["mode"] == "DRY_RUN"
    assert paper["mode"] == "PAPER"
    assert dry != paper
    assert AUTHORIZES_SUBMISSION is False


def test_generic_repository_refuses_paper_before_sql() -> None:
    def refuse(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("database connection attempted")

    repository = PostgresIntentRepository(
        create_engine("postgresql+psycopg://local@127.0.0.1:9/unused", creator=refuse)
    )
    with pytest.raises(DurableObservationError):
        repository.create_or_get(order(ExecutionMode.PAPER), effective_at=WHEN)


def test_dry_run_writers_and_correlation_refuse_paper_before_sql() -> None:
    paper = order(ExecutionMode.PAPER)
    with pytest.raises(LedgerRejected):
        record_dry_run_intent(
            Boom(),
            paper,
            WHEN,
            event_id="event_mode_000001",
            correlation_id="corr_mode_000001",
        )
    with pytest.raises(LedgerRejected):
        admit_correlation(
            Boom(),
            paper,
            environment="dry_run",
            account_namespace="acct_a",
            campaign="campaign_a",
            event_id="event_mode_000002",
        )


def test_dispatch_broker_runtime_and_request_builder_refuse_paper() -> None:
    paper = order(ExecutionMode.PAPER)
    authorization = DispatchAuthorization(
        run_id=paper.run_id,
        intent_id=paper.intent_id,
        mode=ExecutionMode.PAPER,
        build_id="build_mode",
        environment="local",
        expires_at=WHEN + timedelta(minutes=5),
    )
    with pytest.raises(AuthorizationDenied):
        authorize_dispatch(
            paper,
            authorization,
            build_id="build_mode",
            environment="local",
            now=WHEN,
        )

    class Guard(PostgresIntentRepository):
        def create_or_get(self, intent: OrderIntent, *, effective_at: datetime) -> PersistedIntent:
            raise AssertionError("repository write")

    adapter = DryRunAdapter(
        build_id="build_mode",
        environment="local",
        clock=WHEN,
        repository=Guard(
            create_engine("postgresql+psycopg://local@127.0.0.1:9/unused", creator=lambda: None)
        ),
    )
    with pytest.raises(AuthorizationDenied):
        adapter.dispatch(paper, authorization)
    runtime = RuntimeConfig.model_construct(
        mode=ExecutionMode.PAPER,
        environment="local",
        build_id="development",
        database_url="postgresql+psycopg://local/unused",
        broker_endpoint=None,
        broker_account=None,
        broker_credentials=None,
    )
    with pytest.raises(UnsafeRuntimeError):
        runtime.enforce_offline_boundary()  # type: ignore[operator]


def test_live_modes_stay_refused_and_paper_intent_stays_separate() -> None:
    for mode in (ExecutionMode.LIVE, ExecutionMode.SIM, ExecutionMode.LIVE_SHADOW):
        with pytest.raises(LedgerRejected):
            record_dry_run_intent(
                Boom(),
                order(mode),
                WHEN,
                event_id="event_mode_000003",
                correlation_id="corr_mode_000003",
            )
    with pytest.raises(LedgerRejected):
        record_paper_intent(Boom(), order(ExecutionMode.PAPER), event_id="event_mode_000004")
    assert PaperIntent.__name__ == "PaperIntent"
