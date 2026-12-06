"""Offline admission tests. The thread lock is not PostgreSQL isolation evidence."""

from __future__ import annotations

import ast
import copy
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import SQLAlchemyError

from swingtrade.domain import DomainValidationError, ExecutionMode, OrderIntent, Side
from swingtrade.execution_ledger import (
    DRY_RUN_OUTBOX_STATE,
    REAL_POSTGRESQL_EXECUTION,
    UNIMPLEMENTED_OUTBOX_DEPENDENCIES,
    AdmissionOutcome,
    AdmittedIntent,
    DryRunRequired,
    OutboxAssociationRejected,
    PostgresIntentOutboxAdmission,
)
from swingtrade.persistence import (
    DurableObservationError,
    IntentIdentityConflict,
    IntentRepositoryUnavailable,
    NonCanonicalIntentKey,
    OutboxRow,
    canonical_dispatch_key,
    canonical_dry_run_observation,
    materialize_dry_run_observation,
)

NOW = datetime(2024, 1, 1, tzinfo=UTC)
SECRET = "SYNTHETIC_DRIVER_SECRET"
SOURCE = (
    Path(__file__).parents[2] / "src" / "swingtrade" / "execution_ledger.py"
).read_text(encoding="utf-8")


class _Row:
    def __init__(self, mapping: dict[str, object]) -> None:
        self._mapping = mapping


class _Result:
    def __init__(self, rows: list[_Row]) -> None:
        self._rows = rows

    def first(self) -> _Row | None:
        return self._rows[0] if self._rows else None

    def one_or_none(self) -> _Row | None:
        if len(self._rows) > 1:
            raise SQLAlchemyError(SECRET)
        return self._rows[0] if self._rows else None

    def one(self) -> _Row:
        if len(self._rows) != 1:
            raise SQLAlchemyError(SECRET)
        return self._rows[0]


class FakeConnection:
    """In-memory stand-in. Its lock does not prove PostgreSQL isolation."""

    def __init__(self) -> None:
        self.intents: dict[str, dict[str, object]] = {}
        self.outbox: dict[str, dict[str, object]] = {}
        self.statements: list[str] = []
        self.intent_inserts = 0
        self.outbox_inserts = 0
        self.commits = 0
        self.rollbacks = 0
        self.closes = 0
        self.begin_calls = 0
        self.fail_before_outbox = False
        self.lose_acknowledgement = False
        self.driver_error: BaseException | None = None
        self._snapshot: tuple[
            dict[str, dict[str, object]], dict[str, dict[str, object]]
        ] | None = None
        self._txn = threading.Lock()
        self._open = False

    def begin(self) -> None:
        self._txn.acquire()
        self._open = True
        self.begin_calls += 1
        self._snapshot = (copy.deepcopy(self.intents), copy.deepcopy(self.outbox))

    def commit(self) -> None:
        self.commits += 1
        self._snapshot = None
        if self._open:
            self._open = False
            self._txn.release()

    def rollback(self) -> None:
        self.rollbacks += 1
        if self._snapshot is not None:
            self.intents, self.outbox = self._snapshot
        self._snapshot = None
        if self._open:
            self._open = False
            self._txn.release()

    def close(self) -> None:
        self.closes += 1

    def execute(self, statement: object) -> _Result:
        compiled = statement.compile(dialect=postgresql.dialect())  # type: ignore[attr-defined]
        sql = " ".join(str(compiled).lower().split())
        params = dict(compiled.params)
        self.statements.append(sql)
        if self.driver_error is not None:
            raise self.driver_error
        if sql.startswith("insert into order_intents"):
            return self._insert_intent(params)
        if sql.startswith("insert into outbox_items"):
            return self._insert_outbox(params)
        if "from order_intents" in sql:
            return _Result(self._select(self.intents, sql, params))
        if "from outbox_items" in sql:
            return _Result(self._select(self.outbox, sql, params))
        raise AssertionError(sql)

    def _insert_intent(self, params: dict[str, object]) -> _Result:
        key = str(params["idempotency_key"])
        intent_id = str(params["intent_id"])
        if key in self.intents or any(
            row["intent_id"] == intent_id for row in self.intents.values()
        ):
            return _Result([])
        self.intents[key] = dict(params)
        self.intent_inserts += 1
        return _Result([_Row(self.intents[key])])

    def _insert_outbox(self, params: dict[str, object]) -> _Result:
        if self.fail_before_outbox:
            raise psycopg.OperationalError(SECRET)
        intent_id = str(params["intent_id"])
        key = str(params["idempotency_key"])
        if intent_id in self.outbox or any(
            row["idempotency_key"] == key for row in self.outbox.values()
        ):
            return _Result([])
        self.outbox[intent_id] = dict(params)
        self.outbox_inserts += 1
        if self.lose_acknowledgement:
            raise psycopg.OperationalError(SECRET)
        return _Result([_Row(self.outbox[intent_id])])

    def _select(
        self,
        rows: dict[str, dict[str, object]],
        sql: str,
        params: dict[str, object],
    ) -> list[_Row]:
        column = _where_column(sql)
        wanted = _param(params, column)
        found = [row for row in rows.values() if row[column] == wanted]
        return [_Row(row) for row in found]


def _where_column(sql: str) -> str:
    where = sql.split(" where ", 1)[1]
    column = where.split(" = ", 1)[0].split(".")[-1]
    return column.strip()


def _param(params: dict[str, object], name: str) -> object:
    matches = [value for key, value in params.items() if key == name or key.startswith(name + "_")]
    if len(matches) != 1:
        raise AssertionError(sorted(params))
    return matches[0]


def make_intent(
    *,
    intent_id: str = "int_1",
    quantity: str = "2",
    mode: ExecutionMode = ExecutionMode.DRY_RUN,
    key: str | None = None,
) -> OrderIntent:
    candidate = OrderIntent(
        intent_id=intent_id,
        run_id="run_1",
        decision_id="dec_1",
        instrument_id="ins_1",
        side=Side.BUY,
        quantity=Decimal(quantity),
        mode=mode,
        idempotency_key="",
    )
    return replace(
        candidate,
        idempotency_key=canonical_dispatch_key(candidate) if key is None else key,
    )


def admit(connection: FakeConnection, intent: OrderIntent) -> AdmittedIntent:
    return PostgresIntentOutboxAdmission(connection).admit(intent, effective_at=NOW)


def test_first_canonical_admission_preserves_dry_run_observation() -> None:
    connection = FakeConnection()
    intent = make_intent()
    admitted = admit(connection, intent)
    assert admitted.outcome is AdmissionOutcome.ADMITTED
    assert admitted.outbox_state == DRY_RUN_OUTBOX_STATE
    assert admitted.intent.canonical_observation == canonical_dry_run_observation(intent, NOW)
    assert materialize_dry_run_observation(admitted.intent).order_id == f"dry_{intent.intent_id}"
    assert connection.intent_inserts == 1
    assert connection.outbox_inserts == 1
    assert connection.commits == 0


def test_same_key_same_payload_replays_without_a_second_insert() -> None:
    connection = FakeConnection()
    first = admit(connection, make_intent())
    replay = admit(connection, make_intent(quantity="2.00"))
    assert replay.outcome is AdmissionOutcome.REPLAY
    assert replay.intent == first.intent
    assert replay.outbox_state == first.outbox_state
    assert connection.intent_inserts == 1
    assert connection.outbox_inserts == 1


def test_same_key_changed_payload_is_rejected_before_sql() -> None:
    connection = FakeConnection()
    original = make_intent()
    changed = replace(original, quantity=Decimal("3"))
    with pytest.raises(NonCanonicalIntentKey):
        admit(connection, changed)
    assert connection.statements == []


def test_same_intent_id_with_conflicting_key_keeps_the_first_pair() -> None:
    connection = FakeConnection()
    first = make_intent()
    admit(connection, first)
    with pytest.raises(IntentIdentityConflict):
        admit(connection, make_intent(quantity="4"))
    assert list(connection.outbox) == [first.intent_id]
    assert connection.outbox[first.intent_id]["idempotency_key"] == first.idempotency_key
    assert connection.outbox_inserts == 1


def test_atomic_pair_and_failure_between_inserts_rolls_both_back() -> None:
    connection = FakeConnection()
    connection.begin()
    connection.fail_before_outbox = True
    with pytest.raises(IntentRepositoryUnavailable) as caught:
        admit(connection, make_intent())
    assert str(caught.value) == "DATABASE_UNAVAILABLE"
    assert SECRET not in str(caught.value)
    assert caught.value.__context__ is None
    assert connection.intent_inserts == 1
    assert connection.outbox_inserts == 0
    assert connection.commits == 0
    connection.rollback()
    assert connection.intents == {}
    assert connection.outbox == {}
    connection.fail_before_outbox = False
    admitted = admit(connection, make_intent())
    assert admitted.outcome is AdmissionOutcome.ADMITTED
    assert connection.intent_inserts == 2
    assert connection.outbox_inserts == 1


def test_duplicate_outbox_and_identity_mismatch_do_not_replace_the_row() -> None:
    connection = FakeConnection()
    intent = make_intent()
    first = admit(connection, intent)
    assert admit(connection, intent).outcome is AdmissionOutcome.REPLAY
    connection.outbox[intent.intent_id]["idempotency_key"] = "v1:dispatch:int_1:other"
    with pytest.raises(OutboxAssociationRejected):
        admit(connection, intent)
    assert connection.outbox[intent.intent_id]["idempotency_key"] == "v1:dispatch:int_1:other"
    assert connection.outbox_inserts == 1
    assert first.intent.idempotency_key == intent.idempotency_key


def test_synthetic_concurrent_first_writer_is_not_postgresql_proof() -> None:
    """Both workers start before either result is read. The lock is not isolation."""

    connection = FakeConnection()
    intent = make_intent()
    started = threading.Barrier(2, timeout=5)

    def worker() -> AdmittedIntent:
        started.wait(timeout=5)
        connection.begin()
        try:
            result = PostgresIntentOutboxAdmission(connection).admit(intent, effective_at=NOW)
        except Exception:
            connection.rollback()
            raise
        connection.commit()
        return result

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(worker) for _ in range(2)]
        results = [future.result(timeout=10) for future in futures]
    assert {item.outcome for item in results} == {
        AdmissionOutcome.ADMITTED,
        AdmissionOutcome.REPLAY,
    }
    assert connection.intent_inserts == 1
    assert connection.outbox_inserts == 1
    assert REAL_POSTGRESQL_EXECUTION == "NOT_RUN"


def test_invalid_economic_data_and_malformed_rows_do_not_dispatch() -> None:
    with pytest.raises(DomainValidationError):
        make_intent(quantity="-1")
    connection = FakeConnection()
    with pytest.raises(DryRunRequired):
        admit(connection, make_intent(mode=ExecutionMode.LIVE, key="unchecked"))
    with pytest.raises(ValueError):
        admit(connection, make_intent(intent_id="Not-A-Token"))
    assert connection.statements == []
    intent = make_intent()
    connection.intents[intent.idempotency_key] = {
        "idempotency_key": intent.idempotency_key,
        "intent_id": intent.intent_id,
        "input_digest": "0" * 64,
        "canonical_intent": "malformed",
        "canonical_observation": {},
    }
    with pytest.raises(NonCanonicalIntentKey):
        admit(connection, intent)
    assert connection.outbox_inserts == 0
    connection.intents.clear()
    admit(connection, intent)
    connection.outbox[intent.intent_id]["state"] = "LEASED"
    with pytest.raises(OutboxAssociationRejected):
        admit(connection, intent)
    assert connection.outbox[intent.intent_id]["state"] == "LEASED"


def test_lost_acknowledgement_retries_without_economic_dispatch() -> None:
    connection = FakeConnection()
    connection.lose_acknowledgement = True
    with pytest.raises(IntentRepositoryUnavailable) as caught:
        admit(connection, make_intent())
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None
    assert SECRET not in repr(caught.value)
    connection.lose_acknowledgement = False
    replay = admit(connection, make_intent())
    assert replay.outcome is AdmissionOutcome.REPLAY
    assert connection.intent_inserts == 1
    assert connection.outbox_inserts == 1
    assert connection.commits == 0
    assert replay.intent.canonical_observation["order_id"] == "dry_int_1"


@pytest.mark.parametrize(
    "error",
    [psycopg.OperationalError(SECRET), SQLAlchemyError(SECRET)],
)
def test_driver_exceptions_are_sanitized(error: BaseException) -> None:
    connection = FakeConnection()
    connection.driver_error = error
    with pytest.raises(IntentRepositoryUnavailable) as caught:
        admit(connection, make_intent())
    assert str(caught.value) == "DATABASE_UNAVAILABLE"
    assert SECRET not in str(caught.value)
    assert caught.value.__context__ is None
    assert connection.commits == 0
    assert connection.closes == 0


def test_module_has_no_provider_credential_or_broker_path() -> None:
    tree = ast.parse(SOURCE)
    imported = {
        node.module
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module is not None
    }
    imported.update(
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    )
    forbidden = ("alpaca", "gmail", "google", "tradestation", "broker", "create_engine")
    assert all(not any(word in name for word in forbidden) for name in imported)
    calls = {
        node.func.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    }
    assert {"begin", "commit", "rollback", "close", "create_or_get"}.isdisjoint(calls)
    assert "5432" not in SOURCE
    assert all(
        name not in OutboxRow.__table__.columns for name in UNIMPLEMENTED_OUTBOX_DEPENDENCIES
    )


def test_malformed_observation_is_not_replaced() -> None:
    connection = FakeConnection()
    intent = make_intent()
    admit(connection, intent)
    connection.intents[intent.idempotency_key]["canonical_observation"] = {"state": "FILLED"}
    with pytest.raises(DurableObservationError):
        admit(connection, intent)
    assert connection.outbox[intent.intent_id]["state"] == DRY_RUN_OUTBOX_STATE
    assert connection.outbox_inserts == 1
