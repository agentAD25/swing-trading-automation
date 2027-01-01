"""Offline broker-correlation checks. They do not open a database socket."""

from __future__ import annotations

import ast
import copy
import threading
from collections.abc import Mapping
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Protocol, cast

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError

from swingtrade.domain import ExecutionMode, OrderIntent, Side
from swingtrade.execution_ledger import LedgerConflict, LedgerRejected, LedgerUnavailable
from swingtrade.execution_ledger_correlation import (
    ACK_ACKNOWLEDGED,
    ACK_AMBIGUOUS,
    ACK_REJECTED,
    BINDING_COMPLETE,
    BINDING_LEGACY,
    CAMPAIGN_ACCOUNTING,
    EXCLUSIVE_ACQUIRED,
    EXCLUSIVE_NOT_FRESH,
    EXCLUSIVE_REPLAY,
    LIMIT_ENFORCEMENT,
    REAL_POSTGRESQL_EXECUTION,
    CorrelationRecord,
    InventoryState,
    RecoveryState,
    RestartClass,
    admit_correlation,
    advance_correlation,
    bind_broker_identity,
    campaign_admission_count,
    claim_exclusive_attempt,
    client_order_identity,
    inventory_readiness,
    note_inventory,
    reconcile_correlation,
    record_provider_outcome,
    record_submission_attempted,
    record_unknown_acknowledgement,
)
from swingtrade.persistence import canonical_decimal, canonical_dispatch_key

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "src" / "swingtrade" / "execution_ledger_correlation.py"
_PG_DIALECT = create_engine("postgresql+psycopg://").dialect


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

    def scalar(self) -> object:
        row = self.one_or_none()
        if row is None:
            return None
        return next(iter(row._mapping.values()))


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
        self.isolation = "read committed"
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
        compiled = _compile(statement)
        sql = str(compiled)
        params = dict(compiled.params)
        if parameters:
            params.update(parameters)
        if "transaction_isolation" in sql:
            return Result([Row({"current_setting": self.isolation})])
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


class _CompiledStatement(Protocol):
    params: Mapping[str, object]

    def __str__(self) -> str: ...


class _Compilable(Protocol):
    def compile(self, *, dialect: object) -> _CompiledStatement: ...


def _compile(statement: object) -> _CompiledStatement:
    return cast(_Compilable, statement).compile(dialect=_PG_DIALECT)


def _event_payload(event: dict[str, object]) -> dict[str, object]:
    payload = event["canonical_event"]
    assert isinstance(payload, dict)
    return payload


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


def admit(
    connection: Connection, order: OrderIntent | None = None, event_id: str = "evt_admit"
) -> CorrelationRecord:
    chosen = order or intent()
    seed(connection, chosen)
    return admit_correlation(
        connection,
        chosen,
        environment="dry_run",
        account_namespace="acct_a",
        campaign="campaign_a",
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
    assert unknown.client_order_identity == admitted.client_order_identity
    with pytest.raises(LedgerConflict):
        advance_correlation(
            connection,
            admitted.intent_id,
            RecoveryState.ELIGIBLE_UNCLAIMED,
            event_id="evt_back",
        )
    restored = reconcile_correlation(connection, admitted.intent_id)
    assert restored is not None
    assert restored.recovery_state == RecoveryState.SUBMISSION_UNKNOWN.value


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
    _event_payload(connection.events[0])["client_order_identity"] = "coi1:dry_run:acct_a:" + (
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
    _event_payload(connection.events[0])["aggregate_version"] = 2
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


def economy(connection: Connection, order: OrderIntent) -> None:
    payload = connection.intents[order.intent_id]["canonical_intent"]
    assert isinstance(payload, dict)
    payload["quantity"] = canonical_decimal(order.quantity)
    payload["side"] = order.side.value
    payload["instrument_id"] = order.instrument_id
    payload["run_id"] = order.run_id


def admit_bound(
    connection: Connection,
    order: OrderIntent | None = None,
    *,
    event_id: str = "evt_admit",
    broker_client_order_id: str = "lane2orderA",
    provider_namespace: str = "broker_a",
    campaign: str = "campaign_a",
    account_namespace: str = "acct_a",
    environment: str = "dry_run",
) -> CorrelationRecord:
    chosen = order or intent()
    seed(connection, chosen)
    economy(connection, chosen)
    return admit_correlation(
        connection,
        chosen,
        environment=environment,
        account_namespace=account_namespace,
        campaign=campaign,
        event_id=event_id,
        broker_client_order_id=broker_client_order_id,
        provider_namespace=provider_namespace,
    )


def prepare_attempt(
    connection: Connection, order: OrderIntent | None = None
) -> tuple[CorrelationRecord, CorrelationRecord, CorrelationRecord]:
    admitted = admit_bound(connection, order)
    advance_correlation(
        connection,
        admitted.intent_id,
        RecoveryState.ELIGIBLE_UNCLAIMED,
        event_id="evt_eligible",
    )
    claimed = claim_exclusive_attempt(connection, admitted.intent_id, event_id="evt_claim")
    attempted = record_submission_attempted(connection, admitted.intent_id, event_id="evt_attempt")
    return admitted, claimed, attempted


def test_legacy_admission_loads_without_fabricated_provider_fields() -> None:
    connection = Connection()
    admitted = admit(connection)
    assert admitted.binding_sufficiency == BINDING_LEGACY
    assert admitted.broker_client_order_id is None
    assert admitted.broker_order_id is None
    assert admitted.filled_qty is None
    assert admitted.acknowledgement_evidence == "NONE"
    restored = reconcile_correlation(connection, admitted.intent_id)
    assert restored is not None
    assert restored.binding_sufficiency == BINDING_LEGACY
    assert "broker_client_order_id" not in _event_payload(connection.events[0])
    with pytest.raises(LedgerConflict):
        claim_exclusive_attempt(connection, admitted.intent_id, event_id="evt_claim")


def test_broker_identity_is_stored_and_replays_without_recompute() -> None:
    connection = Connection()
    admitted = admit_bound(connection)
    assert admitted.binding_sufficiency == BINDING_COMPLETE
    assert admitted.broker_client_order_id == "lane2orderA"
    assert admitted.client_order_identity.startswith("coi1:")
    replay = admit_bound(connection)
    assert replay.inserted is False
    assert replay.broker_client_order_id == "lane2orderA"
    published = Published()
    writer = Connection(published)
    stored = admit_bound(writer, intent(intent_id="int_keep"), event_id="evt_keep")
    writer.commit()
    restored = reconcile_correlation(Connection(published), stored.intent_id)
    assert restored is not None
    assert restored.broker_client_order_id == "lane2orderA"
    assert restored.inserted is False


def test_conflicting_broker_identity_is_rejected_across_intents_and_campaigns() -> None:
    connection = Connection()
    admit_bound(connection, intent(intent_id="int_one"), event_id="evt_one")
    with pytest.raises(LedgerConflict):
        admit_bound(
            connection,
            intent(intent_id="int_two"),
            event_id="evt_two",
            campaign="campaign_b",
        )
    assert len(connection.events) == 1
    isolated = admit_bound(
        connection,
        intent(intent_id="int_three"),
        event_id="evt_three",
        broker_client_order_id="lane2orderB",
        account_namespace="acct_b",
        campaign="campaign_b",
    )
    assert isolated.broker_client_order_id == "lane2orderB"
    other_environment = admit_bound(
        connection,
        intent(intent_id="int_four"),
        event_id="evt_four",
        environment="dry_alt",
        campaign="campaign_c",
    )
    assert other_environment.environment == "dry_alt"


def test_explicit_bind_does_not_upgrade_a_legacy_event() -> None:
    connection = Connection()
    admitted = admit(connection)
    economy(connection, intent())
    bound = bind_broker_identity(
        connection,
        admitted.intent_id,
        broker_client_order_id="lane2orderA",
        provider_namespace="broker_a",
        event_id="evt_bind",
    )
    assert bound.binding_sufficiency == BINDING_COMPLETE
    assert _event_payload(connection.events[0]).get("broker_client_order_id") is None
    assert _event_payload(connection.events[1])["broker_client_order_id"] == "lane2orderA"
    with pytest.raises(LedgerConflict):
        bind_broker_identity(
            connection,
            admitted.intent_id,
            broker_client_order_id="lane2orderB",
            provider_namespace="broker_a",
            event_id="evt_other",
        )


def test_provider_order_identity_is_first_writer_and_fill_rules_fail_closed() -> None:
    connection = Connection()
    admitted, _claimed, attempted = prepare_attempt(connection)
    assert attempted.restart_class == RestartClass.RECONCILE_BEFORE_ANY_SEND.value
    assert attempted.exclusive_attempt == EXCLUSIVE_NOT_FRESH
    observed = record_provider_outcome(
        connection,
        admitted.intent_id,
        broker_order_id="brokerorder1",
        broker_status="new",
        filled_qty="0",
        acknowledgement=ACK_ACKNOWLEDGED,
        event_id="evt_observed",
    )
    assert observed.broker_order_id == "brokerorder1"
    assert observed.recovery_state == RecoveryState.BROKER_ACKNOWLEDGED.value
    replay = record_provider_outcome(
        connection,
        admitted.intent_id,
        broker_order_id="brokerorder1",
        broker_status="new",
        filled_qty="0",
        acknowledgement=ACK_ACKNOWLEDGED,
        event_id="evt_replay",
    )
    assert replay.inserted is False
    record_provider_outcome(
        connection,
        admitted.intent_id,
        broker_order_id="brokerorder1",
        broker_status="partially_filled",
        filled_qty="0.5",
        acknowledgement=ACK_ACKNOWLEDGED,
        event_id="evt_partial_fill",
    )
    with pytest.raises(LedgerConflict):
        record_provider_outcome(
            connection,
            admitted.intent_id,
            broker_order_id="brokerorder1",
            broker_status="partially_filled",
            filled_qty="0.25",
            acknowledgement=ACK_ACKNOWLEDGED,
            event_id="evt_regressed",
        )
    with pytest.raises(LedgerConflict):
        record_provider_outcome(
            connection,
            admitted.intent_id,
            broker_order_id="brokerorder2",
            broker_status="new",
            filled_qty="0",
            acknowledgement=ACK_ACKNOWLEDGED,
            event_id="evt_other_order",
        )
    with pytest.raises(LedgerRejected):
        record_provider_outcome(
            connection,
            admitted.intent_id,
            broker_order_id="brokerorder1",
            broker_status="not_a_status",
            filled_qty="0",
            acknowledgement=ACK_ACKNOWLEDGED,
            event_id="evt_bad_status",
        )
    for rejected in ("-1", "NaN", "Infinity"):
        with pytest.raises(LedgerRejected):
            record_provider_outcome(
                connection,
                admitted.intent_id,
                broker_order_id="brokerorder1",
                broker_status="filled",
                filled_qty=rejected,
                acknowledgement=ACK_ACKNOWLEDGED,
                event_id="evt_bad_fill",
            )
    with pytest.raises(LedgerConflict):
        record_provider_outcome(
            connection,
            admitted.intent_id,
            broker_order_id="brokerorder1",
            broker_status="filled",
            filled_qty="2",
            acknowledgement=ACK_ACKNOWLEDGED,
            event_id="evt_excess",
        )


def test_unknown_and_rejection_outcomes_do_not_authorize_resubmission() -> None:
    connection = Connection()
    admitted, _claimed, _attempted = prepare_attempt(connection)
    unknown = record_provider_outcome(
        connection,
        admitted.intent_id,
        broker_order_id="brokerorder1",
        broker_status="submission_unknown",
        filled_qty="0",
        acknowledgement=ACK_AMBIGUOUS,
        event_id="evt_unknown_outcome",
    )
    assert unknown.recovery_state == RecoveryState.SUBMISSION_UNKNOWN.value
    assert unknown.restart_class == RestartClass.RECONCILE_BEFORE_ANY_SEND.value
    assert unknown.authorizes_submission is False
    rejected = record_provider_outcome(
        connection,
        admitted.intent_id,
        broker_order_id="brokerorder1",
        broker_status="rejected",
        filled_qty="0",
        acknowledgement=ACK_REJECTED,
        rejection_classification="provider_rejected",
        event_id="evt_rejected",
    )
    assert rejected.recovery_state == RecoveryState.REJECTED.value
    assert rejected.rejection_classification == "provider_rejected"
    assert rejected.may_resubmit is False
    with pytest.raises(LedgerConflict):
        claim_exclusive_attempt(connection, admitted.intent_id, event_id="evt_reclaim")


def test_exclusive_attempt_is_not_fresh_for_a_competing_or_restarted_consumer() -> None:
    connection = Connection()
    admitted = admit_bound(connection)
    advance_correlation(
        connection,
        admitted.intent_id,
        RecoveryState.ELIGIBLE_UNCLAIMED,
        event_id="evt_eligible",
    )
    barrier = threading.Barrier(2)
    acquired: list[str] = []
    errors: list[BaseException] = []

    def claim(event_id: str) -> None:
        try:
            barrier.wait(timeout=5)
            stored = claim_exclusive_attempt(connection, admitted.intent_id, event_id=event_id)
            acquired.append(stored.exclusive_attempt)
        except BaseException as exc:
            errors.append(exc)

    threads = [
        threading.Thread(target=claim, args=("evt_claim_a",)),
        threading.Thread(target=claim, args=("evt_claim_b",)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)
    assert acquired == [EXCLUSIVE_ACQUIRED]
    assert len(errors) == 1
    assert isinstance(errors[0], LedgerConflict)
    claims = [
        event
        for event in connection.events
        if _event_payload(event)["recovery_state"] == RecoveryState.CLAIMED.value
    ]
    assert len(claims) == 1
    replay = claim_exclusive_attempt(
        connection, admitted.intent_id, event_id=str(claims[0]["event_id"])
    )
    assert replay.exclusive_attempt == EXCLUSIVE_REPLAY
    assert replay.inserted is False
    attempted = record_submission_attempted(connection, admitted.intent_id, event_id="evt_attempt")
    assert attempted.exclusive_attempt == EXCLUSIVE_NOT_FRESH
    published = connection.published
    connection.commit()
    restarted = reconcile_correlation(Connection(published), admitted.intent_id)
    assert restarted is not None
    assert restarted.recovery_state == RecoveryState.SUBMISSION_ATTEMPTED.value
    assert restarted.restart_class == RestartClass.RECONCILE_BEFORE_ANY_SEND.value
    assert restarted.exclusive_attempt == EXCLUSIVE_NOT_FRESH
    with pytest.raises(LedgerConflict):
        claim_exclusive_attempt(Connection(published), admitted.intent_id, event_id="evt_fresh")
    with pytest.raises(LedgerConflict):
        record_submission_attempted(
            Connection(published), admitted.intent_id, event_id="evt_second_attempt"
        )


def test_uncommitted_attempt_is_absent_and_partial_outcome_rolls_back() -> None:
    published = Published()
    writer = Connection(published)
    admitted, _claimed, attempted = prepare_attempt(writer)
    assert attempted.recovery_state == RecoveryState.SUBMISSION_ATTEMPTED.value
    assert reconcile_correlation(Connection(published), admitted.intent_id) is None
    writer.commit()
    durable = reconcile_correlation(Connection(published), admitted.intent_id)
    assert durable is not None
    assert durable.recovery_state == RecoveryState.SUBMISSION_ATTEMPTED.value
    writer.fail_event_insert = True
    with pytest.raises(LedgerUnavailable):
        record_provider_outcome(
            writer,
            admitted.intent_id,
            broker_order_id="brokerorder1",
            broker_status="new",
            filled_qty="0",
            acknowledgement=ACK_ACKNOWLEDGED,
            event_id="evt_partial",
        )
    restored = reconcile_correlation(writer, admitted.intent_id)
    assert restored is not None
    assert restored.broker_order_id is None
    assert restored.recovery_state == RecoveryState.SUBMISSION_ATTEMPTED.value


def test_repeatable_read_is_rejected_before_campaign_accounting() -> None:
    connection = Connection()
    connection.isolation = "repeatable read"
    with pytest.raises(LedgerRejected):
        campaign_admission_count(
            connection,
            environment="dry_run",
            account_namespace="acct_a",
            campaign="campaign_a",
        )
    assert connection.lock_calls == 0


def test_campaign_count_and_admission_share_one_read_committed_transaction() -> None:
    connection = Connection()
    assert (
        campaign_admission_count(
            connection, environment="dry_run", account_namespace="acct_a", campaign="campaign_a"
        )
        == 0
    )
    admit_bound(connection, intent(intent_id="int_count"), event_id="evt_count")
    assert (
        campaign_admission_count(
            connection, environment="dry_run", account_namespace="acct_a", campaign="campaign_a"
        )
        == 1
    )


def test_inventory_remains_unfresh_after_provider_observation() -> None:
    connection = Connection()
    admitted, _claimed, _attempted = prepare_attempt(connection)
    record_provider_outcome(
        connection,
        admitted.intent_id,
        broker_order_id="brokerorder1",
        broker_status="filled",
        filled_qty="1",
        acknowledgement=ACK_ACKNOWLEDGED,
        event_id="evt_filled",
    )
    readiness = inventory_readiness(connection, admitted.intent_id)
    assert readiness.fresh is False
    assert readiness.dispatch_eligible is False
    assert readiness.known is False
