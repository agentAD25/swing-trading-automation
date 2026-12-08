"""Offline broker-correlation checks. They do not open a database socket."""

from __future__ import annotations

import ast
import copy
import threading
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import SQLAlchemyError

from swingtrade.broker_client_order import broker_client_order_id
from swingtrade.domain import ExecutionMode, OrderIntent, Side
from swingtrade.execution_ledger import LedgerConflict, LedgerRejected, LedgerUnavailable
from swingtrade.execution_ledger_correlation import (
    CAMPAIGN_ACCOUNTING,
    LIMIT_ENFORCEMENT,
    REAL_POSTGRESQL_EXECUTION,
    InventoryState,
    RecoveryState,
    RestartClass,
    admit_correlation,
    advance_correlation,
    campaign_admission_count,
    client_order_identity,
    inventory_readiness,
    note_inventory,
    reconcile_correlation,
    record_broker_observation,
    record_unknown_acknowledgement,
)
from swingtrade.persistence import canonical_dispatch_key

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "src" / "swingtrade" / "execution_ledger_correlation.py"


class Row:
    def __init__(self, mapping: dict[str, object]) -> None:
        self._mapping = mapping


class Result:
    def __init__(self, rows: list[Row]) -> None:
        self._rows = rows

    def first(self) -> Row | None:
        return self._rows[0] if self._rows else None

    def one_or_none(self) -> Row | None:
        if len(self._rows) > 1:
            raise AssertionError("multiple rows")
        return self._rows[0] if self._rows else None

    def all(self) -> list[Row]:
        return list(self._rows)


class Savepoint:
    def __init__(self, connection: Connection) -> None:
        connection.lock.acquire()
        self._connection = connection
        self._idempotency = copy.deepcopy(connection.idempotency)
        self._events = copy.deepcopy(connection.events)
        self._open = True

    def commit(self) -> None:
        self._release()

    def rollback(self) -> None:
        self._connection.idempotency = self._idempotency
        self._connection.events = self._events
        self._release()

    def _release(self) -> None:
        if self._open:
            self._open = False
            self._connection.lock.release()


class Connection:
    def __init__(self, published: Published | None = None) -> None:
        self.published = published or Published()
        self.idempotency = copy.deepcopy(self.published.idempotency)
        self.events = copy.deepcopy(self.published.events)
        self.intents = copy.deepcopy(self.published.intents)
        self.fail_event_insert = False
        self.calls = 0
        self.lock_calls = 0
        self.lock = threading.RLock()

    def in_transaction(self) -> bool:
        return True

    def begin_nested(self) -> Savepoint:
        return Savepoint(self)

    def commit(self) -> None:
        self.published.idempotency = copy.deepcopy(self.idempotency)
        self.published.events = copy.deepcopy(self.events)
        self.published.intents = copy.deepcopy(self.intents)

    def rollback(self) -> None:
        self.idempotency = copy.deepcopy(self.published.idempotency)
        self.events = copy.deepcopy(self.published.events)
        self.intents = copy.deepcopy(self.published.intents)

    def execute(self, statement: object, parameters: dict[str, object] | None = None) -> Result:
        self.calls += 1
        compiled = statement.compile(dialect=postgresql.dialect())  # type: ignore[attr-defined]
        sql = str(compiled)
        params = dict(compiled.params)
        if parameters:
            params.update(parameters)
        if "pg_advisory_xact_lock" in sql:
            self.lock_calls += 1
            return Result([Row({"pg_advisory_xact_lock": ""})])
        if sql.startswith("INSERT INTO idempotency_records"):
            key = str(params["key"])
            if key in self.idempotency:
                return Result([])
            self.idempotency[key] = params["canonical_result"]
            return Result([Row({"key": key})])
        if sql.startswith("INSERT INTO domain_events"):
            if self.fail_event_insert:
                raise SQLAlchemyError("event insert failed")
            identity = (params["aggregate_id"], params["aggregate_version"])
            if any(
                event["aggregate_id"] == identity[0] and event["aggregate_version"] == identity[1]
                for event in self.events
            ):
                return Result([])
            self.events.append(
                {
                    "event_id": params["event_id"],
                    "aggregate_type": params["aggregate_type"],
                    "aggregate_id": params["aggregate_id"],
                    "aggregate_version": params["aggregate_version"],
                    "canonical_event": params["canonical_event"],
                }
            )
            return Result([Row({"event_id": params["event_id"]})])
        if sql.startswith("SELECT order_intents"):
            stored = self.intents.get(str(params.get("intent_id_1")))
            if stored is None:
                return Result([])
            return Result([Row(stored)])
        if sql.startswith("SELECT idempotency_records"):
            key = str(params["key_1"])
            if key not in self.idempotency:
                return Result([])
            return Result([Row({"canonical_result": self.idempotency[key]})])
        if "aggregate_id_1" in params:
            intent_id = str(params["aggregate_id_1"])
            return Result(
                [Row(event) for event in self.events if event["aggregate_id"] == intent_id]
            )
        return Result([Row(event) for event in self.events if event["aggregate_version"] == 1])


class Published:
    def __init__(self) -> None:
        self.idempotency: dict[str, object] = {}
        self.events: list[dict[str, object]] = []
        self.intents: dict[str, dict[str, object]] = {}


class Boom:
    def in_transaction(self) -> bool:
        return True

    def execute(self, *_args: object, **_kwargs: object) -> object:
        raise AssertionError("sql")

    def begin_nested(self) -> object:
        raise AssertionError("sql")


def intent(mode: ExecutionMode = ExecutionMode.DRY_RUN, intent_id: str = "int_m4b") -> OrderIntent:
    candidate = OrderIntent(
        intent_id=intent_id,
        run_id="run_m4b",
        decision_id="dec_m4b",
        instrument_id="ins_m4b",
        side=Side.BUY,
        quantity=Decimal("1"),
        mode=mode,
        idempotency_key="",
    )
    return replace(candidate, idempotency_key=canonical_dispatch_key(candidate))


def seed(connection: Connection, order: OrderIntent) -> None:
    connection.intents[order.intent_id] = {
        "idempotency_key": order.idempotency_key,
        "intent_id": order.intent_id,
        "canonical_intent": {
            "decision_id": order.decision_id,
            "idempotency_key": order.idempotency_key,
            "intent_id": order.intent_id,
            "mode": order.mode.value,
        },
    }


def admit(connection: Connection, order: OrderIntent | None = None, event_id: str = "evt_admit"):
    chosen = order or intent()
    seed(connection, chosen)
    return admit_correlation(
        connection,
        chosen,
        environment="dry_run",
        account_namespace="acct_a",
        campaign="campaign_a",
        broker_client_order_id=broker_client_order_id(chosen.intent_id),
        event_id=event_id,
    )


def test_same_inputs_repeat_and_namespaces_do_not_reuse_identity() -> None:
    first = intent()
    assert client_order_identity(
        first, environment="dry_run", account_namespace="acct_a", campaign="campaign_a"
    ) == client_order_identity(
        first, environment="dry_run", account_namespace="acct_a", campaign="campaign_a"
    )
    baseline = client_order_identity(
        first, environment="dry_run", account_namespace="acct_a", campaign="campaign_a"
    )
    assert (
        client_order_identity(
            first, environment="paper_campaign", account_namespace="acct_a", campaign="campaign_a"
        )
        != baseline
    )
    assert (
        client_order_identity(
            first, environment="dry_run", account_namespace="acct_b", campaign="campaign_a"
        )
        != baseline
    )
    assert (
        client_order_identity(
            first, environment="dry_run", account_namespace="acct_a", campaign="campaign_b"
        )
        != baseline
    )
    for rejected in ("live", "paper", "sim", "live_shadow"):
        with pytest.raises(LedgerRejected):
            client_order_identity(
                first, environment=rejected, account_namespace="acct_a", campaign="campaign_a"
            )


def test_live_modes_are_rejected_before_sql() -> None:
    for mode in (ExecutionMode.LIVE, ExecutionMode.SIM, ExecutionMode.LIVE_SHADOW):
        with pytest.raises(LedgerRejected):
            admit_correlation(
                Boom(),
                intent(mode),
                environment="dry_run",
                account_namespace="acct_a",
                campaign="campaign_a",
                broker_client_order_id=broker_client_order_id("order0001"),
                event_id="evt_live",
            )


def test_duplicate_admission_does_not_create_a_second_order() -> None:
    connection = Connection()
    first = admit(connection)
    second = admit(connection)
    assert first.inserted is True
    assert second.inserted is False
    assert first.client_order_identity == second.client_order_identity
    assert first.authorizes_submission is False
    assert first.may_resubmit is False
    assert first.dispatch_eligible is False
    assert (
        campaign_admission_count(
            connection, environment="dry_run", account_namespace="acct_a", campaign="campaign_a"
        )
        == 1
    )


def test_concurrent_admission_keeps_the_first_writer() -> None:
    connection = Connection()
    barrier = threading.Barrier(2)
    results: list[bool] = []

    def writer() -> None:
        barrier.wait(timeout=5)
        results.append(admit(connection).inserted)

    threads = [threading.Thread(target=writer) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)
    assert sorted(results) == [False, True]
    assert len(connection.events) == 1


def test_failed_insert_leaves_no_partial_admission() -> None:
    connection = Connection()
    connection.fail_event_insert = True
    with pytest.raises(LedgerUnavailable):
        admit(connection)
    assert connection.idempotency == {}
    assert connection.events == []
    connection.fail_event_insert = False
    stored = admit(connection)
    assert stored.inserted is True


def test_ambiguous_commit_reconciles_without_resubmission() -> None:
    published = Published()
    writer = Connection(published)
    admitted = admit(writer)
    writer.commit()
    raise_after = Connection(published)
    stored = reconcile_correlation(raise_after, admitted.intent_id)
    assert stored is not None
    assert stored.client_order_identity == admitted.client_order_identity
    assert stored.inserted is False
    replay = admit(Connection(published))
    assert replay.inserted is False
    assert len(published.events) == 1


def test_unknown_acknowledgement_requires_reconciliation() -> None:
    connection = Connection()
    admitted = admit(connection)
    advance_correlation(
        connection,
        admitted.intent_id,
        RecoveryState.ELIGIBLE_UNCLAIMED,
        event_id="evt_eligible",
    )
    advance_correlation(
        connection,
        admitted.intent_id,
        RecoveryState.CLAIMED,
        event_id="evt_claimed",
    )
    advance_correlation(
        connection,
        admitted.intent_id,
        RecoveryState.SUBMISSION_ATTEMPTED,
        event_id="evt_attempt",
    )
    unknown = record_unknown_acknowledgement(connection, admitted.intent_id, event_id="evt_unknown")
    assert unknown.recovery_state == RecoveryState.SUBMISSION_UNKNOWN.value
    assert unknown.restart_class == RestartClass.RECONCILE_BEFORE_ANY_SEND.value
    assert unknown.may_resubmit is False
    assert unknown.acknowledgement_evidence == "AMBIGUOUS"
    assert unknown.client_order_identity == admitted.client_order_identity
    assert unknown.broker_client_order_id == admitted.broker_client_order_id
    with pytest.raises(LedgerConflict):
        advance_correlation(
            connection,
            admitted.intent_id,
            RecoveryState.ELIGIBLE_UNCLAIMED,
            event_id="evt_back",
        )
    assert reconcile_correlation(connection, admitted.intent_id).recovery_state == (
        RecoveryState.SUBMISSION_UNKNOWN.value
    )


def test_restart_sees_the_committed_state_and_campaign_count() -> None:
    published = Published()
    writer = Connection(published)
    first = admit(writer, intent(intent_id="int_one"), event_id="evt_one")
    second = admit(writer, intent(intent_id="int_two"), event_id="evt_two")
    writer.rollback()
    assert reconcile_correlation(Connection(published), first.intent_id) is None
    assert (
        campaign_admission_count(
            Connection(published),
            environment="dry_run",
            account_namespace="acct_a",
            campaign="campaign_a",
        )
        == 0
    )
    writer = Connection(published)
    admit(writer, intent(intent_id="int_one"), event_id="evt_one")
    admit(writer, intent(intent_id="int_two"), event_id="evt_two")
    writer.commit()
    reader = Connection(published)
    restored = reconcile_correlation(reader, "int_one")
    assert restored is not None
    assert restored.client_order_identity == first.client_order_identity
    assert restored.decision_id == "dec_m4b"
    assert (
        campaign_admission_count(
            reader, environment="dry_run", account_namespace="acct_a", campaign="campaign_a"
        )
        == 2
    )
    assert second.intent_id == "int_two"


def test_unknown_and_stale_inventory_fail_closed() -> None:
    connection = Connection()
    admitted = admit(connection)
    assert inventory_readiness(connection, admitted.intent_id).known is False
    stale = note_inventory(
        connection, admitted.intent_id, InventoryState.STALE, event_id="evt_stale"
    )
    assert stale.dispatch_eligible is False
    assert inventory_readiness(connection, admitted.intent_id).known is False
    note_inventory(connection, admitted.intent_id, InventoryState.OPEN, event_id="evt_open")
    ready = inventory_readiness(connection, admitted.intent_id)
    assert ready.known is True
    assert ready.fresh is False
    assert ready.inventory == InventoryState.OPEN.value
    assert ready.dispatch_eligible is False
    note_inventory(
        connection, admitted.intent_id, InventoryState.UNKNOWN, event_id="evt_unknown_inv"
    )
    assert inventory_readiness(connection, admitted.intent_id).known is False


def test_conflicting_stored_identity_is_rejected() -> None:
    connection = Connection()
    admitted = admit(connection)
    connection.events[0]["canonical_event"]["client_order_identity"] = "coi1:dry_run:acct_a:" + (
        "ab" * 32
    )
    with pytest.raises(LedgerConflict):
        reconcile_correlation(connection, admitted.intent_id)


def test_admission_requires_the_persisted_order_intent() -> None:
    connection = Connection()
    order = intent()
    with pytest.raises(LedgerConflict):
        admit_correlation(
            connection,
            order,
            environment="dry_run",
            account_namespace="acct_a",
            campaign="campaign_a",
            broker_client_order_id=broker_client_order_id(order.intent_id),
            event_id="evt_missing_intent",
        )
    seed(connection, order)
    connection.intents[order.intent_id]["idempotency_key"] = "v1:dispatch:wrong:" + ("cd" * 32)
    with pytest.raises(LedgerConflict):
        admit_correlation(
            connection,
            order,
            environment="dry_run",
            account_namespace="acct_a",
            campaign="campaign_a",
            broker_client_order_id=broker_client_order_id(order.intent_id),
            event_id="evt_wrong_intent",
        )
    assert connection.events == []


def test_campaign_count_takes_a_lock_and_does_not_encode_a_limit() -> None:
    connection = Connection()
    stored = admit(connection)
    assert connection.lock_calls == 1
    assert (
        campaign_admission_count(
            connection, environment="dry_run", account_namespace="acct_a", campaign="campaign_a"
        )
        == 1
    )
    assert connection.lock_calls == 2
    assert stored.dispatch_eligible is False
    source = SOURCE.read_text(encoding="utf-8")
    assert CAMPAIGN_ACCOUNTING == "SERIALIZED_DURABLE_COUNT"
    assert LIMIT_ENFORCEMENT == "CALLER"
    assert "pg_advisory_xact_lock" in source
    assert "eight" not in source


def test_row_projection_disagreement_fails_closed() -> None:
    connection = Connection()
    admitted = admit(connection)
    connection.events[0]["canonical_event"]["aggregate_version"] = 2
    with pytest.raises(LedgerConflict):
        reconcile_correlation(connection, admitted.intent_id)
    with pytest.raises(LedgerConflict):
        campaign_admission_count(
            connection, environment="dry_run", account_namespace="acct_a", campaign="campaign_a"
        )
    connection.events[0]["canonical_event"] = "malformed"
    with pytest.raises(LedgerConflict):
        campaign_admission_count(
            connection, environment="dry_run", account_namespace="acct_a", campaign="campaign_a"
        )


def test_identity_stays_within_the_broker_parser_ceiling() -> None:
    order = intent()
    environment = "e" + ("n" * 15)
    account = "a" + ("c" * 31)
    value = client_order_identity(
        order, environment=environment, account_namespace=account, campaign="campaign_a"
    )
    assert len(value) <= 128
    assert value.startswith(f"coi1:{environment}:{account}:")
    with pytest.raises(LedgerRejected):
        client_order_identity(
            order,
            environment=environment + "x",
            account_namespace=account,
            campaign="campaign_a",
        )


@pytest.mark.skip(reason="REAL_POSTGRESQL_EXECUTION is NOT_RUN; M4B has no database grant")
def test_real_postgresql_correlation_durability() -> None:
    raise AssertionError("real PostgreSQL was not authorized")


def _attempted(connection: Connection, admitted):
    advance_correlation(
        connection,
        admitted.intent_id,
        RecoveryState.ELIGIBLE_UNCLAIMED,
        event_id="evt_eligible_obs",
    )
    advance_correlation(
        connection, admitted.intent_id, RecoveryState.CLAIMED, event_id="evt_claimed_obs"
    )
    return advance_correlation(
        connection,
        admitted.intent_id,
        RecoveryState.SUBMISSION_ATTEMPTED,
        event_id="evt_attempt_obs",
    )


def test_internal_identity_is_stored_apart_from_the_broker_id() -> None:
    connection = Connection()
    admitted = admit(connection)
    assert admitted.client_order_identity.startswith("coi1:")
    assert admitted.broker_client_order_id == "lane2int_m4b"
    assert admitted.broker_client_order_id != admitted.client_order_identity
    assert admitted.broker_order_id is None
    assert admitted.acknowledgement_evidence == "NONE"
    assert admitted.authorizes_submission is False
    with pytest.raises(ValueError):
        broker_client_order_id(admitted.dispatch_key)
    with pytest.raises(LedgerRejected):
        admit_correlation(
            Boom(),
            intent(),
            environment="dry_run",
            account_namespace="acct_a",
            campaign="campaign_a",
            broker_client_order_id=admitted.client_order_identity,
            event_id="evt_coi",
        )
    with pytest.raises(LedgerRejected):
        admit_correlation(
            Boom(),
            intent(),
            environment="dry_run",
            account_namespace="acct_a",
            campaign="campaign_a",
            broker_client_order_id="lane2" + admitted.dispatch_key,
            event_id="evt_dispatch",
        )
    other = intent(intent_id="int_other")
    seed(connection, other)
    with pytest.raises(LedgerConflict):
        admit_correlation(
            connection,
            other,
            environment="dry_run",
            account_namespace="acct_a",
            campaign="campaign_a",
            broker_client_order_id=admitted.broker_client_order_id,
            event_id="evt_reuse",
        )


def test_broker_observation_and_ambiguous_evidence_survive_restart() -> None:
    published = Published()
    connection = Connection(published)
    admitted = admit(connection)
    with pytest.raises(LedgerConflict):
        record_broker_observation(
            connection,
            admitted.intent_id,
            broker_order_id="brokerorder1",
            broker_status="new",
            filled_qty="0",
            event_id="evt_too_soon",
        )
    _attempted(connection, admitted)
    observed = record_broker_observation(
        connection,
        admitted.intent_id,
        broker_order_id="brokerorder1",
        broker_status="new",
        filled_qty="0",
        event_id="evt_obs",
    )
    assert observed.broker_order_id == "brokerorder1"
    assert observed.broker_status == "new"
    assert observed.filled_qty == "0"
    assert observed.may_resubmit is False
    unknown = record_unknown_acknowledgement(
        connection, admitted.intent_id, event_id="evt_ambiguous_obs"
    )
    assert unknown.acknowledgement_evidence == "AMBIGUOUS"
    assert unknown.broker_order_id == "brokerorder1"
    assert unknown.restart_class == RestartClass.RECONCILE_BEFORE_ANY_SEND.value
    filled = record_broker_observation(
        connection,
        admitted.intent_id,
        broker_order_id="brokerorder1",
        broker_status="partially_filled",
        filled_qty="1",
        event_id="evt_fill",
    )
    assert filled.filled_qty == "1"
    assert filled.acknowledgement_evidence == "AMBIGUOUS"
    assert filled.authorizes_submission is False
    with pytest.raises(LedgerConflict):
        record_broker_observation(
            connection,
            admitted.intent_id,
            broker_order_id="brokerorder2",
            broker_status="filled",
            filled_qty="1",
            event_id="evt_other_broker",
        )
    with pytest.raises(LedgerConflict):
        record_broker_observation(
            connection,
            admitted.intent_id,
            broker_order_id="brokerorder1",
            broker_status="new",
            filled_qty="0",
            event_id="evt_decrease",
        )
    connection.commit()
    restored = reconcile_correlation(Connection(published), admitted.intent_id)
    assert restored is not None
    assert restored.broker_client_order_id == "lane2int_m4b"
    assert restored.broker_order_id == "brokerorder1"
    assert restored.broker_status == "partially_filled"
    assert restored.filled_qty == "1"
    assert restored.acknowledgement_evidence == "AMBIGUOUS"
    assert restored.may_resubmit is False
    assert restored.dispatch_eligible is False


def test_module_does_not_open_a_broker_or_database_path() -> None:
    source = SOURCE.read_text(encoding="utf-8")
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Attribute) and node.attr == "urlopen":
            raise AssertionError(node.attr)
        if (
            isinstance(node, ast.Attribute)
            and node.attr == "commit"
            and isinstance(node.value, ast.Name)
            and node.value.id == "connection"
        ):
            raise AssertionError(node.attr)
        if isinstance(node, ast.Name) and node.id in {"create_engine", "urlopen"}:
            raise AssertionError(node.id)
    for prohibited in ("psycopg.connect", "alpaca", "submit_order", "PAPER_VALIDATION"):
        assert prohibited not in source
    assert REAL_POSTGRESQL_EXECUTION == "NOT_RUN"
