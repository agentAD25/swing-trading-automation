"""Real PostgreSQL consumer acceptance for the M10.1 unsent-attempt adapter.

These tests skip with NOT_RUN unless the operator sets SWINGTRADE_M11_POSTGRES_GRANT
to 1 and supplies the receipt_test URL. A URL alone is not authorization. The
in-memory ledger is not a stand-in for a passing durability result. No test
calls Alpaca.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from swingtrade.alpaca_paper_attempt import (
    PRE_DISPATCH_AUTHORIZATION_REQUIRED,
    AttemptDecision,
    ExpectedCommitIdentity,
    finish_unsent_attempt,
    isolation_contract,
    mutation_refusal,
    record_observed_outcome,
    stage_unsent_attempt,
    submit_paper_order,
)
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_observations import parse_individual_order
from swingtrade.domain import ExecutionMode, OrderIntent, Side
from swingtrade.execution_ledger_correlation import (
    campaign_admission_count,
    client_order_identity,
    reconcile_correlation,
)
from swingtrade.persistence import canonical_dispatch_key
from tests.integration.alpaca_paper_attempt_postgres import (
    REAL_POSTGRESQL_EXECUTION,
    TargetRefused,
    begin_read_committed,
    cleanup,
    live_requested,
    open_engine,
    snapshot,
)

NOW = datetime(2026, 12, 14, 15, 0, tzinfo=UTC)
STARTED = datetime(2026, 12, 14, 14, 0, tzinfo=UTC)
SESSION = "2026-12-14T14:00:00Z"
_NOT_RUN = (
    "NOT_RUN: M11 real PostgreSQL execution requires "
    "SWINGTRADE_M11_POSTGRES_GRANT=1 and "
    "OPERATOR_LANE2_M11_POSTGRES_CONSUMER_TEST_ONLY_AUTHORIZED. "
    "A PostgreSQL URL alone is not authorization. "
    "REAL_POSTGRESQL_EXECUTION remains NOT_RUN."
)
_ORDER_URL = "https://paper-api.alpaca.markets/v2/orders"

pytestmark = pytest.mark.skipif(not live_requested(), reason=_NOT_RUN)


@dataclass(frozen=True)
class _Names:
    account: str
    broker_key: str
    campaign: str
    decision_id: str
    intent_id: str
    stem: str


class _Reader:
    """A separate connection the adapter must close."""

    def __init__(self, inner: object) -> None:
        self.inner = inner
        self.closed = False

    def close(self) -> None:
        self.closed = True
        self.inner.close()

    def __getattr__(self, name: str) -> object:
        return getattr(self.inner, name)


class _LosingCommit:
    def __init__(self, inner: object) -> None:
        self.inner = inner

    def commit(self) -> None:
        raise RuntimeError("lost")

    def __getattr__(self, name: str) -> object:
        return getattr(self.inner, name)


class _FailingClose:
    def __init__(self, inner: object) -> None:
        self.inner = inner

    def close(self) -> None:
        self.inner.close()
        raise RuntimeError("close")

    def __getattr__(self, name: str) -> object:
        return getattr(self.inner, name)


class _Outage:
    def execute(self, statement: object, parameters: object = None) -> object:
        del statement, parameters
        raise SQLAlchemyError("outage")

    def begin_nested(self) -> object:
        raise SQLAlchemyError("outage")

    def in_transaction(self) -> bool:
        return True

    def rollback(self) -> None:
        return None


def _names(
    *,
    campaign: str | None = None,
    account: str | None = None,
    broker_key: str | None = None,
) -> _Names:
    token = uuid4().hex[:8]
    return _Names(
        account=account if account is not None else "m11a" + token,
        broker_key=broker_key if broker_key is not None else "k" + token,
        campaign=campaign if campaign is not None else "m11c" + token,
        decision_id="d" + token,
        intent_id="m11i" + token + uuid4().hex[:6],
        stem="m11s" + token,
    )


def _intent(names: _Names) -> OrderIntent:
    candidate = OrderIntent(
        intent_id=names.intent_id,
        run_id="run_m11",
        decision_id=names.decision_id,
        instrument_id="AAPL",
        side=Side.BUY,
        quantity=Decimal("1"),
        mode=ExecutionMode.DRY_RUN,
        idempotency_key="",
    )
    return replace(candidate, idempotency_key=canonical_dispatch_key(candidate))


def _stage(
    connection: object, intent: OrderIntent, names: _Names, **overrides: object
) -> AttemptDecision:
    values: dict[str, object] = {
        "environment": "dry_run",
        "account_namespace": names.account,
        "campaign": names.campaign,
        "broker_key": names.broker_key,
        "event_stem": names.stem,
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
    return stage_unsent_attempt(connection, intent, **values)  # type: ignore[arg-type]


def _expected(intent: OrderIntent, names: _Names, **overrides: object) -> ExpectedCommitIdentity:
    values: dict[str, object] = {
        "intent_id": intent.intent_id,
        "dispatch_key": intent.idempotency_key,
        "client_order_identity": client_order_identity(
            intent,
            environment="dry_run",
            account_namespace=names.account,
            campaign=names.campaign,
        ),
        "broker_client_order_id": "lane2" + names.broker_key,
        "provider_namespace": "alpaca_paper",
        "environment": "dry_run",
        "account_namespace": names.account,
        "campaign": names.campaign,
        "recovery_state": "SUBMISSION_ATTEMPTED",
        "restart_class": "RECONCILE_BEFORE_ANY_SEND",
    }
    values.update(overrides)
    return ExpectedCommitIdentity(**values)  # type: ignore[arg-type]


def _reader(engine: Engine, opened: list[_Reader]):
    def reopen() -> _Reader:
        inner = engine.connect()
        begin_read_committed(inner)
        reader = _Reader(inner)
        opened.append(reader)
        return reader

    return reopen


def _closed(decision: AttemptDecision) -> None:
    assert decision.connect_allowed is False
    assert decision.network_permitted is False
    assert decision.submit_permitted is False
    assert decision.cancel_permitted is False
    assert decision.replace_permitted is False
    assert decision.resubmit_permitted is False
    assert decision.safe_to_retry is False
    assert decision.dispatch_permitted is False
    assert decision.position_flat is False
    assert decision.campaign_owned is False
    assert decision.labels_prove_broker_ownership is False


def _refuse_send() -> None:
    with pytest.raises(GrantError) as caught:
        submit_paper_order()
    assert caught.value.reason == "ORDER_DURABILITY_UNAVAILABLE"
    assert mutation_refusal("POST", _ORDER_URL) == "ORDER_DURABILITY_UNAVAILABLE"
    assert mutation_refusal("PATCH", _ORDER_URL) == "ORDER_DURABILITY_UNAVAILABLE"
    assert mutation_refusal("DELETE", _ORDER_URL) == "ORDER_DURABILITY_UNAVAILABLE"


def _read(engine: Engine, intent_id: str):
    connection = engine.connect()
    try:
        begin_read_committed(connection)
        return reconcile_correlation(connection, intent_id)
    finally:
        if connection.in_transaction():
            connection.rollback()
        connection.close()


def _count(engine: Engine, names: _Names) -> int:
    connection = engine.connect()
    try:
        begin_read_committed(connection)
        return campaign_admission_count(
            connection,
            environment="dry_run",
            account_namespace=names.account,
            campaign=names.campaign,
        )
    finally:
        if connection.in_transaction():
            connection.rollback()
        connection.close()


def _finish(engine: Engine, connection: object, expected: ExpectedCommitIdentity):
    opened: list[_Reader] = []
    decision = finish_unsent_attempt(connection, _reader(engine, opened), expected)
    return decision, opened


def _commit_unsent(engine: Engine, created: list[str], names: _Names | None = None):
    names = _names() if names is None else names
    intent = _intent(names)
    created.append(intent.intent_id)
    connection = engine.connect()
    try:
        begin_read_committed(connection)
        staged = _stage(connection, intent, names)
        assert isinstance(staged, AttemptDecision)
        assert staged.reason == "STAGED_UNSENT"
        decision, opened = _finish(engine, connection, _expected(intent, names))
        assert opened and opened[0].closed is True
        return decision, intent, names
    finally:
        if connection.in_transaction():
            connection.rollback()
        connection.close()


def _observation(names: _Names, **overrides: object) -> object:
    body: dict[str, object] = {
        "id": "brk" + names.broker_key,
        "client_order_id": "lane2" + names.broker_key,
        "symbol": "AAPL",
        "side": "buy",
        "type": "limit",
        "time_in_force": "day",
        "qty": "1",
        "filled_qty": "0",
        "status": "new",
        "created_at": "2026-12-14T14:58:00Z",
        "updated_at": "2026-12-14T14:59:00Z",
    }
    body.update(overrides)
    return parse_individual_order(
        body,
        route="order_client",
        lookup_identity=str(body["client_order_id"]),
        observed_at=NOW,
        session_id=SESSION,
        campaign_id=names.campaign,
        account_id=names.account,
    )


def _outcome(
    engine: Engine,
    intent_id: str,
    observation: object,
    names: _Names,
    *,
    campaign: str | None = None,
    account: str | None = None,
    publish: bool = False,
) -> AttemptDecision:
    connection = engine.connect()
    try:
        begin_read_committed(connection)
        decision = record_observed_outcome(
            connection,
            intent_id,
            observation,  # type: ignore[arg-type]
            event_id="ev" + uuid4().hex[:12],
            bound_session_id=SESSION,
            bound_campaign_id=names.campaign if campaign is None else campaign,
            bound_account_id=names.account if account is None else account,
        )
        if publish:
            connection.commit()
        return decision
    finally:
        if connection.in_transaction():
            connection.rollback()
        connection.close()


@pytest.fixture
def database():
    try:
        engine = open_engine()
    except TargetRefused:
        pytest.fail("M11 refused an unapproved PostgreSQL target")
    before = snapshot(engine)
    created: list[str] = []
    try:
        yield engine, created
    finally:
        try:
            cleanup(engine, created)
            after = snapshot(engine)
        finally:
            engine.dispose()
        if after != before:
            pytest.fail("M11 preservation failed")


def test_real_postgresql_execution_constant_stays_not_run() -> None:
    assert REAL_POSTGRESQL_EXECUTION == "NOT_RUN"
    assert isolation_contract() == "READ_COMMITTED"


def test_committed_attempt_survives_a_new_connection_and_refuses_dispatch(database) -> None:
    engine, created = database
    decision, intent, names = _commit_unsent(engine, created)
    assert decision.reason == PRE_DISPATCH_AUTHORIZATION_REQUIRED
    assert decision.recovery_state == "SUBMISSION_ATTEMPTED"
    assert decision.restart_class == "RECONCILE_BEFORE_ANY_SEND"
    _closed(decision)
    stored = _read(engine, intent.intent_id)
    assert stored is not None
    assert stored.intent_id == intent.intent_id
    assert stored.dispatch_key == intent.idempotency_key
    assert stored.client_order_identity == client_order_identity(
        intent,
        environment="dry_run",
        account_namespace=names.account,
        campaign=names.campaign,
    )
    assert stored.broker_client_order_id == "lane2" + names.broker_key
    assert stored.provider_namespace == "alpaca_paper"
    assert stored.environment == "dry_run"
    assert stored.account_namespace == names.account
    assert stored.campaign == names.campaign
    assert stored.recovery_state == "SUBMISSION_ATTEMPTED"
    assert stored.restart_class == "RECONCILE_BEFORE_ANY_SEND"
    assert stored.authorizes_submission is False
    assert stored.dispatch_eligible is False
    assert stored.may_resubmit is False
    assert _count(engine, names) == 1
    connection = engine.connect()
    try:
        begin_read_committed(connection)
        restarted = _stage(connection, intent, names)
        assert restarted.reason != "STAGED_UNSENT"
        assert restarted.reason != PRE_DISPATCH_AUTHORIZATION_REQUIRED
        _closed(restarted)
    finally:
        if connection.in_transaction():
            connection.rollback()
        connection.close()
    again = _read(engine, intent.intent_id)
    assert again is not None
    assert again.recovery_state == "SUBMISSION_ATTEMPTED"
    assert again.broker_client_order_id == "lane2" + names.broker_key
    _refuse_send()


def test_duplicate_intent_and_client_order_do_not_publish_a_second_send(database) -> None:
    engine, created = database
    _decision, intent, names = _commit_unsent(engine, created)
    connection = engine.connect()
    try:
        begin_read_committed(connection)
        duplicate_names = _names(
            campaign=names.campaign,
            account=names.account,
            broker_key=names.broker_key,
        )
        duplicate = _stage(connection, intent, duplicate_names)
        assert duplicate.reason != "STAGED_UNSENT"
        _closed(duplicate)
    finally:
        if connection.in_transaction():
            connection.rollback()
        connection.close()
    other_names = _names(
        campaign=names.campaign,
        account=names.account,
        broker_key=names.broker_key,
    )
    other = _intent(other_names)
    created.append(other.intent_id)
    connection = engine.connect()
    try:
        begin_read_committed(connection)
        duplicate_client = _stage(connection, other, other_names)
        assert duplicate_client.reason != "STAGED_UNSENT"
        _closed(duplicate_client)
    finally:
        if connection.in_transaction():
            connection.rollback()
        connection.close()
    stored = _read(engine, intent.intent_id)
    assert stored is not None
    assert stored.broker_client_order_id == "lane2" + names.broker_key
    assert stored.recovery_state == "SUBMISSION_ATTEMPTED"
    assert stored.authorizes_submission is False
    assert _read(engine, other.intent_id) is None
    _refuse_send()


def test_concurrent_first_admissions_have_one_durable_row(database) -> None:
    engine, created = database
    names = _names()
    intent = _intent(names)
    created.append(intent.intent_id)
    barrier = threading.Barrier(2)
    results: list[str] = []
    lock = threading.Lock()

    def attempt() -> None:
        connection = engine.connect()
        try:
            begin_read_committed(connection)
            barrier.wait(30)
            staged = _stage(connection, intent, names)
            assert isinstance(staged, AttemptDecision)
            if staged.reason == "STAGED_UNSENT":
                decision, _opened = _finish(engine, connection, _expected(intent, names))
                reason = decision.reason
            else:
                reason = staged.reason
            with lock:
                results.append(reason)
        except Exception as error:
            with lock:
                results.append(type(error).__name__)
        finally:
            if connection.in_transaction():
                connection.rollback()
            connection.close()

    threads = [threading.Thread(target=attempt) for _index in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
        assert thread.is_alive() is False
    assert results.count(PRE_DISPATCH_AUTHORIZATION_REQUIRED) == 1
    assert all(reason != "STAGED_UNSENT" for reason in results)
    stored = _read(engine, intent.intent_id)
    assert stored is not None
    assert stored.broker_client_order_id == "lane2" + names.broker_key
    assert stored.authorizes_submission is False
    assert stored.may_resubmit is False
    _refuse_send()


def test_campaign_ceiling_rejects_the_ninth_admission(database) -> None:
    engine, created = database
    shared = _names()
    for _index in range(8):
        names = _names(campaign=shared.campaign, account=shared.account)
        decision, _intent_row, _used = _commit_unsent(engine, created, names)
        assert decision.reason == PRE_DISPATCH_AUTHORIZATION_REQUIRED
        _closed(decision)
    assert _count(engine, shared) == 8
    ninth = _names(campaign=shared.campaign, account=shared.account)
    intent = _intent(ninth)
    created.append(intent.intent_id)
    connection = engine.connect()
    try:
        begin_read_committed(connection)
        refused = _stage(connection, intent, ninth)
        assert isinstance(refused, AttemptDecision)
        assert refused.reason == "CAMPAIGN_COUNT_REJECTED"
        _closed(refused)
        connection.commit()
    finally:
        if connection.in_transaction():
            connection.rollback()
        connection.close()
    assert _read(engine, intent.intent_id) is None
    assert _count(engine, shared) == 8
    _refuse_send()


def test_refused_stage_and_rollback_are_invisible_after_commit(database) -> None:
    engine, created = database
    refused_names = _names()
    refused_intent = _intent(refused_names)
    created.append(refused_intent.intent_id)
    connection = engine.connect()
    try:
        begin_read_committed(connection)
        refused = _stage(connection, refused_intent, refused_names, day_count=None)
        assert isinstance(refused, AttemptDecision)
        assert refused.reason == "DAY_COUNT_UNAVAILABLE"
        _closed(refused)
        connection.commit()
    finally:
        if connection.in_transaction():
            connection.rollback()
        connection.close()
    assert _read(engine, refused_intent.intent_id) is None
    names = _names()
    intent = _intent(names)
    created.append(intent.intent_id)
    connection = engine.connect()
    try:
        begin_read_committed(connection)
        staged = _stage(connection, intent, names)
        assert isinstance(staged, AttemptDecision)
        assert staged.reason == "STAGED_UNSENT"
        connection.rollback()
    finally:
        if connection.in_transaction():
            connection.rollback()
        connection.close()
    assert _read(engine, intent.intent_id) is None
    _refuse_send()


class _CommitRefused:
    """The database commit is never invoked."""

    def __init__(self, inner: object) -> None:
        self.inner = inner

    def commit(self) -> None:
        raise RuntimeError("before persistence")

    def __getattr__(self, name: str) -> object:
        return getattr(self.inner, name)


class _CommitThenRaise:
    """The database commit returns, then the acknowledgement is lost."""

    def __init__(self, inner: object) -> None:
        self.inner = inner

    def commit(self) -> None:
        self.inner.commit()
        raise RuntimeError("ack lost")

    def __getattr__(self, name: str) -> object:
        return getattr(self.inner, name)


def _no_resubmit(engine: Engine, intent: OrderIntent, names: _Names, stored: object) -> None:
    _refuse_send()
    if stored is None:
        return
    connection = engine.connect()
    try:
        begin_read_committed(connection)
        restarted = _stage(connection, intent, names)
        assert restarted.reason != "STAGED_UNSENT"
        assert restarted.reason != PRE_DISPATCH_AUTHORIZATION_REQUIRED
        _closed(restarted)
    finally:
        if connection.in_transaction():
            connection.rollback()
        connection.close()


def test_commit_failure_before_persistence_reconciles_absent(database) -> None:
    engine, created = database
    names = _names()
    intent = _intent(names)
    created.append(intent.intent_id)
    connection = engine.connect()
    opened = False

    def reopen() -> object:
        nonlocal opened
        opened = True
        raise AssertionError("reader")

    try:
        begin_read_committed(connection)
        assert _stage(connection, intent, names).reason == "STAGED_UNSENT"
        decision = finish_unsent_attempt(
            _CommitRefused(connection), reopen, _expected(intent, names)
        )
        assert decision.reason == "COMMIT_ACK_UNKNOWN"
        assert decision.reason != PRE_DISPATCH_AUTHORIZATION_REQUIRED
        _closed(decision)
        assert opened is False
    finally:
        if connection.in_transaction():
            connection.rollback()
        connection.close()
    stored = _read(engine, intent.intent_id)
    assert stored is None
    _no_resubmit(engine, intent, names, stored)


def test_unknown_commit_acknowledgement_is_reconciled_before_any_resubmit(database) -> None:
    engine, created = database
    names = _names()
    intent = _intent(names)
    created.append(intent.intent_id)
    connection = engine.connect()

    def reopen() -> object:
        raise AssertionError("reader")

    try:
        begin_read_committed(connection)
        assert _stage(connection, intent, names).reason == "STAGED_UNSENT"
        decision = finish_unsent_attempt(
            _CommitThenRaise(connection), reopen, _expected(intent, names)
        )
        assert decision.reason in {"COMMIT_ACK_UNKNOWN", "WRITER_ROLLBACK_FAILED"}
        assert decision.reason != PRE_DISPATCH_AUTHORIZATION_REQUIRED
        _closed(decision)
    finally:
        if connection.in_transaction():
            connection.rollback()
        connection.close()
    stored = _read(engine, intent.intent_id)
    assert stored is not None
    assert stored.recovery_state == "SUBMISSION_ATTEMPTED"
    assert stored.authorizes_submission is False
    assert stored.broker_client_order_id == "lane2" + names.broker_key
    _no_resubmit(engine, intent, names, stored)


def test_commit_then_failed_reread_and_close_failure_do_not_authorize(database) -> None:
    engine, created = database
    names = _names()
    intent = _intent(names)
    created.append(intent.intent_id)
    connection = engine.connect()
    try:
        begin_read_committed(connection)
        assert _stage(connection, intent, names).reason == "STAGED_UNSENT"
        def reopen() -> object:
            raise RuntimeError("reread")

        missed = finish_unsent_attempt(connection, reopen, _expected(intent, names))
        assert missed.reason == "COMMIT_ACK_UNKNOWN"
        _closed(missed)
    finally:
        if connection.in_transaction():
            connection.rollback()
        connection.close()
    stored = _read(engine, intent.intent_id)
    assert stored is not None
    assert stored.recovery_state == "SUBMISSION_ATTEMPTED"
    assert stored.authorizes_submission is False
    close_names = _names()
    close_intent = _intent(close_names)
    created.append(close_intent.intent_id)
    connection = engine.connect()

    def reopen_and_fail() -> _FailingClose:
        inner = engine.connect()
        begin_read_committed(inner)
        return _FailingClose(inner)

    try:
        begin_read_committed(connection)
        assert _stage(connection, close_intent, close_names).reason == "STAGED_UNSENT"
        closed = finish_unsent_attempt(
            connection, reopen_and_fail, _expected(close_intent, close_names)
        )
        assert closed.reason == "READER_CLOSE_FAILED"
        _closed(closed)
    finally:
        if connection.in_transaction():
            connection.rollback()
        connection.close()
    restored = _read(engine, close_intent.intent_id)
    assert restored is not None
    assert restored.broker_client_order_id == "lane2" + close_names.broker_key
    assert restored.dispatch_eligible is False
    _refuse_send()


def test_wrong_identity_on_the_fresh_reader_is_not_confirmation(database) -> None:
    engine, created = database
    names = _names()
    intent = _intent(names)
    created.append(intent.intent_id)
    connection = engine.connect()
    try:
        begin_read_committed(connection)
        staged = _stage(connection, intent, names)
        assert isinstance(staged, AttemptDecision)
        assert staged.reason == "STAGED_UNSENT"
        wrong = _expected(intent, names, campaign="m11wrongcamp")
        decision, opened = _finish(engine, connection, wrong)
        assert decision.reason == "COMMIT_IDENTITY_MISMATCH"
        _closed(decision)
        assert opened and opened[0].closed is True
    finally:
        if connection.in_transaction():
            connection.rollback()
        connection.close()
    stored = _read(engine, intent.intent_id)
    assert stored is not None
    assert stored.campaign == names.campaign
    assert stored.account_namespace == names.account
    assert stored.broker_client_order_id == "lane2" + names.broker_key
    assert stored.authorizes_submission is False
    rejected_names = _names()
    rejected = _intent(rejected_names)
    created.append(rejected.intent_id)
    connection = engine.connect()
    try:
        begin_read_committed(connection)
        assert _stage(connection, rejected, rejected_names).reason == "STAGED_UNSENT"

        def reopen() -> object:
            raise AssertionError("reader opened before a rejected identity")

        bad = _expected(rejected, rejected_names, broker_client_order_id="not-an-alpaca-id")
        refused = finish_unsent_attempt(connection, reopen, bad)
        assert refused.reason == "COMMIT_IDENTITY_REJECTED"
        _closed(refused)
    finally:
        if connection.in_transaction():
            connection.rollback()
        connection.close()
    assert _read(engine, rejected.intent_id) is None
    _refuse_send()


def test_connection_failure_is_fail_closed(database) -> None:
    _engine, created = database
    names = _names()
    intent = _intent(names)
    created.append(intent.intent_id)
    decision = _stage(_Outage(), intent, names)
    assert isinstance(decision, AttemptDecision)
    assert decision.reason == "DATABASE_UNAVAILABLE"
    _closed(decision)
    _refuse_send()


def test_conflicting_campaign_account_and_broker_order_are_refused(database) -> None:
    engine, created = database
    decision, intent, names = _commit_unsent(engine, created)
    assert decision.reason == PRE_DISPATCH_AUTHORIZATION_REQUIRED
    campaign = _outcome(
        engine,
        intent.intent_id,
        _observation(names),
        names,
        campaign="m11notcamp",
    )
    assert campaign.reason == "CAMPAIGN_IDENTITY_MISMATCH"
    _closed(campaign)
    account = _outcome(
        engine,
        intent.intent_id,
        _observation(names),
        names,
        account="m11notacct",
    )
    assert account.reason == "ACCOUNT_MISMATCH"
    _closed(account)
    opened = _outcome(engine, intent.intent_id, _observation(names), names, publish=True)
    assert opened.reason == "MATCHING_OPEN_ORDER"
    _closed(opened)
    conflict = _outcome(
        engine,
        intent.intent_id,
        _observation(
            names,
            id="other" + names.broker_key,
            status="partially_filled",
            filled_qty="0.4",
        ),
        names,
    )
    assert conflict.reason == "BROKER_ORDER_MISMATCH"
    _closed(conflict)
    stored = _read(engine, intent.intent_id)
    assert stored is not None
    assert stored.broker_order_id == "brk" + names.broker_key
    assert Decimal(stored.filled_qty) == Decimal("0")
    assert stored.authorizes_submission is False
    assert stored.campaign == names.campaign
    assert stored.account_namespace == names.account
    _refuse_send()


def test_partial_fill_then_cancel_is_not_a_flat_position(database) -> None:
    engine, created = database
    _decision, intent, names = _commit_unsent(engine, created)
    partial = _outcome(
        engine,
        intent.intent_id,
        _observation(names, status="partially_filled", filled_qty="0.4"),
        names,
        publish=True,
    )
    assert partial.reason == "PARTIAL_FILL"
    assert partial.position_flat is False
    _closed(partial)
    canceled = _outcome(
        engine,
        intent.intent_id,
        _observation(names, status="canceled", filled_qty="0.4"),
        names,
        publish=True,
    )
    assert canceled.reason == "CANCELED_PARTIAL_FILL"
    assert canceled.position_flat is False
    _closed(canceled)
    regressed = _outcome(
        engine,
        intent.intent_id,
        _observation(names, status="canceled", filled_qty="0"),
        names,
    )
    assert regressed.reason == "CONFLICTING_QUANTITY"
    _closed(regressed)
    stored = _read(engine, intent.intent_id)
    assert stored is not None
    assert stored.broker_status == "canceled"
    assert Decimal(stored.filled_qty) == Decimal("0.4")
    assert stored.authorizes_submission is False
    assert stored.dispatch_eligible is False
    assert stored.may_resubmit is False
    _refuse_send()


def test_unknown_acknowledgement_and_restart_do_not_resubmit(database) -> None:
    engine, created = database
    _decision, intent, names = _commit_unsent(engine, created)
    unknown = _outcome(
        engine,
        intent.intent_id,
        _observation(names, status="submission_unknown", filled_qty="0"),
        names,
        publish=True,
    )
    assert unknown.reason == "UNKNOWN_SUBMISSION"
    assert unknown.resubmit_permitted is False
    assert unknown.safe_to_retry is False
    _closed(unknown)
    stored = _read(engine, intent.intent_id)
    assert stored is not None
    assert stored.recovery_state == "SUBMISSION_UNKNOWN"
    assert stored.may_resubmit is False
    assert stored.authorizes_submission is False
    connection = engine.connect()
    try:
        begin_read_committed(connection)
        restart_names = _names(
            campaign=names.campaign,
            account=names.account,
            broker_key=names.broker_key,
        )
        restarted = _stage(connection, intent, restart_names)
        assert restarted.reason != "STAGED_UNSENT"
        assert restarted.reason != PRE_DISPATCH_AUTHORIZATION_REQUIRED
        _closed(restarted)
    finally:
        if connection.in_transaction():
            connection.rollback()
        connection.close()
    restored = _read(engine, intent.intent_id)
    assert restored is not None
    assert restored.recovery_state == "SUBMISSION_UNKNOWN"
    assert restored.broker_client_order_id == "lane2" + names.broker_key
    _refuse_send()
