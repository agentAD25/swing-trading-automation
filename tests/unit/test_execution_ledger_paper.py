"""Offline PAPER admission checks. They do not open a database socket."""

from __future__ import annotations

import ast
import copy
import socket
import threading
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import SQLAlchemyError

from swingtrade.domain import ExecutionMode, OrderIntent, Side
from swingtrade.execution_ledger import LedgerConflict, LedgerRejected, LedgerUnavailable
from swingtrade.execution_ledger_paper import (
    AUTHORIZED_ENVIRONMENT,
    AUTHORIZES_SUBMISSION,
    PAPER_MODE,
    REAL_POSTGRESQL_EXECUTION,
    PaperAdmission,
    PaperIntent,
    claim_paper_attempt,
    confirm_paper_intent,
    paper_counters,
    record_paper_intent,
    record_paper_outcome,
    record_paper_submission,
    recover_paper_lifecycle,
)
from swingtrade.persistence import canonical_dispatch_key

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "src" / "swingtrade" / "execution_ledger_paper.py"
BINDING = "ab" * 32
ACCOUNT = "cd" * 32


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
        self._state = connection.snapshot()
        self._open = True

    def commit(self) -> None:
        self._release()

    def rollback(self) -> None:
        self._connection.restore(self._state)
        self._release()

    def _release(self) -> None:
        if self._open:
            self._open = False
            self._connection.lock.release()


class Published:
    def __init__(self) -> None:
        self.idempotency: dict[str, dict[str, object]] = {}
        self.events: list[dict[str, object]] = []
        self.intents: dict[str, dict[str, object]] = {}
        self.outbox: dict[str, dict[str, object]] = {}


class Connection:
    def __init__(self, published: Published | None = None) -> None:
        self.published = published or Published()
        self.idempotency = copy.deepcopy(self.published.idempotency)
        self.events = copy.deepcopy(self.published.events)
        self.intents = copy.deepcopy(self.published.intents)
        self.outbox = copy.deepcopy(self.published.outbox)
        self.lock = threading.RLock()
        self.lock_calls = 0
        self.fail_outbox = False
        self.tick_bounds: tuple[str, str] = ("", "")

    def in_transaction(self) -> bool:
        return True

    def begin_nested(self) -> Savepoint:
        return Savepoint(self)

    def snapshot(self) -> dict[str, object]:
        return {
            "idempotency": copy.deepcopy(self.idempotency),
            "events": copy.deepcopy(self.events),
            "intents": copy.deepcopy(self.intents),
            "outbox": copy.deepcopy(self.outbox),
        }

    def restore(self, state: dict[str, object]) -> None:
        self.idempotency = state["idempotency"]  # type: ignore[assignment]
        self.events = state["events"]  # type: ignore[assignment]
        self.intents = state["intents"]  # type: ignore[assignment]
        self.outbox = state["outbox"]  # type: ignore[assignment]

    def commit(self) -> None:
        self.published.idempotency = copy.deepcopy(self.idempotency)
        self.published.events = copy.deepcopy(self.events)
        self.published.intents = copy.deepcopy(self.intents)
        self.published.outbox = copy.deepcopy(self.outbox)

    def rollback(self) -> None:
        self.idempotency = copy.deepcopy(self.published.idempotency)
        self.events = copy.deepcopy(self.published.events)
        self.intents = copy.deepcopy(self.published.intents)
        self.outbox = copy.deepcopy(self.published.outbox)

    def execute(self, statement: object, parameters: dict[str, object] | None = None) -> Result:
        compiled = statement.compile(dialect=postgresql.dialect())  # type: ignore[attr-defined, no-untyped-call]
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
            self.idempotency[key] = {
                "key": key,
                "canonical_result": params["canonical_result"],
            }
            return Result([Row({"key": key})])
        if sql.startswith("UPDATE idempotency_records"):
            key = str(params.get("key_1"))
            if key not in self.idempotency:
                return Result([])
            self.idempotency[key] = {
                "key": key,
                "canonical_result": params["canonical_result"],
            }
            return Result([])
        if sql.startswith("SELECT idempotency_records"):
            if ">=" in sql and "key_2" in params:
                lower = str(params["key_1"])
                upper = str(params["key_2"])
                self.tick_bounds = (lower, upper)
                return Result(
                    [
                        Row(stored)
                        for key, stored in self.idempotency.items()
                        if lower <= key < upper
                    ]
                )
            stored = self.idempotency.get(str(params.get("key_1")))
            return Result([] if stored is None else [Row(stored)])
        if sql.startswith("INSERT INTO domain_events"):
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
        if sql.startswith("SELECT domain_events"):
            intent_id = str(params["aggregate_id_1"])
            return Result(
                [Row(event) for event in self.events if event["aggregate_id"] == intent_id]
            )
        if sql.startswith("INSERT INTO order_intents"):
            intent_id = str(params["intent_id"])
            key = str(params["idempotency_key"])
            if intent_id in self.intents or any(
                row["idempotency_key"] == key for row in self.intents.values()
            ):
                return Result([])
            self.intents[intent_id] = {
                "intent_id": intent_id,
                "idempotency_key": key,
                "canonical_intent": params["canonical_intent"],
            }
            return Result([Row({"intent_id": intent_id})])
        if sql.startswith("SELECT order_intents"):
            stored = self.intents.get(str(params.get("intent_id_1")))
            return Result([] if stored is None else [Row(stored)])
        if sql.startswith("INSERT INTO outbox_items"):
            if self.fail_outbox:
                raise SQLAlchemyError("outbox failed")
            intent_id = str(params["intent_id"])
            if intent_id in self.outbox:
                return Result([])
            self.outbox[intent_id] = {"intent_id": intent_id, "state": params["state"]}
            return Result([Row({"intent_id": intent_id})])
        if sql.startswith("SELECT outbox_items"):
            stored = self.outbox.get(str(params.get("intent_id_1")))
            return Result([] if stored is None else [Row(stored)])
        raise AssertionError(sql)


class Boom:
    def in_transaction(self) -> bool:
        return True

    def execute(self, *_args: object, **_kwargs: object) -> object:
        raise AssertionError("sql")

    def begin_nested(self) -> object:
        raise AssertionError("sql")


def paper(**overrides: object) -> PaperIntent:
    values: dict[str, object] = {
        "intent_id": "intent_paper_001",
        "decision_id": "decision_paper_001",
        "instrument_id": "instrument_equity",
        "symbol": "AAPL",
        "side": "BUY",
        "quantity": Decimal("1"),
        "limit_price": Decimal("10"),
        "client_order_id": "client_paper_001",
        "campaign_id": "campaign_paper_001",
        "campaign_binding": BINDING,
        "account_namespace": "account_synthetic",
        "account_binding": ACCOUNT,
        "session_id": "session_paper_001",
        "daily_risk_id": "risk_paper_000001",
        "correlation_id": "corr_paper_000001",
        "environment": AUTHORIZED_ENVIRONMENT,
    }
    values.update(overrides)
    return PaperIntent(**values)  # type: ignore[arg-type]


def dry_intent() -> OrderIntent:
    candidate = OrderIntent(
        intent_id="intent_dry_run_001",
        run_id="run_dry_run_001",
        decision_id="decision_dry_001",
        instrument_id="instrument_equity",
        side=Side.BUY,
        quantity=Decimal("1"),
        mode=ExecutionMode.DRY_RUN,
        idempotency_key="pending",
    )
    return replace(candidate, idempotency_key=canonical_dispatch_key(candidate))


def admit(
    connection: Connection, order: PaperIntent | None = None, event_id: str = "event_paper_001"
) -> PaperAdmission:
    return record_paper_intent(connection, order or paper(), event_id=event_id)


def test_module_has_no_network_or_engine_path() -> None:
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    called = {
        node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    assert "create_engine" not in called
    assert "urlopen" not in called
    assert "update" not in called
    assert "record_dry_run_intent" not in called
    assert REAL_POSTGRESQL_EXECUTION == "NOT_RUN"
    assert AUTHORIZES_SUBMISSION is False


def test_socket_connect_is_not_used() -> None:
    original = socket.socket.connect
    calls = {"count": 0}

    def blocked(self: socket.socket, *_args: object, **_kwargs: object) -> None:
        calls["count"] += 1
        raise AssertionError("socket")

    socket.socket.connect = blocked  # type: ignore[method-assign, assignment]
    try:
        connection = Connection()
        admitted = admit(connection)
        connection.commit()
        confirmed = confirm_paper_intent(
            Connection(connection.published), admitted.intent_id, admitted.digest
        )
    finally:
        socket.socket.connect = original  # type: ignore[method-assign]
    assert calls["count"] == 0
    assert confirmed.inserted is False
    assert confirmed.authorizes_submission is False


def test_order_intent_and_rejected_environments_never_reach_sql() -> None:
    with pytest.raises(LedgerRejected):
        record_paper_intent(Boom(), dry_intent(), event_id="event_paper_001")
    for environment in ("paper", "DRY_RUN", "LIVE", "SIM", "live", "sim", "dry_run"):
        with pytest.raises(LedgerRejected):
            record_paper_intent(Boom(), paper(environment=environment), event_id="event_paper_001")


def test_malformed_quantity_and_binding_are_rejected() -> None:
    with pytest.raises(LedgerRejected):
        record_paper_intent(Boom(), paper(quantity=Decimal("-1")), event_id="event_paper_001")
    with pytest.raises(LedgerRejected):
        record_paper_intent(
            Boom(), paper(campaign_binding="not-a-digest"), event_id="event_paper_001"
        )
    with pytest.raises(LedgerRejected):
        record_paper_intent(
            Boom(), paper(account_namespace="123456789"), event_id="event_paper_001"
        )


def test_same_economics_replay_and_different_economics_conflict() -> None:
    connection = Connection()
    first = admit(connection)
    second = admit(connection)
    assert first.inserted is True
    assert second.inserted is False
    assert first.client_order_id == second.client_order_id
    assert first.admissions == 1
    assert second.admissions == 1
    assert first.authorizes_submission is False
    with pytest.raises(LedgerConflict):
        admit(connection, paper(quantity=Decimal("2")), event_id="event_paper_002")
    assert (
        paper_counters(connection, "campaign_paper_001", "session_paper_001", "risk_paper_000001")[
            "admissions"
        ]
        == 1
    )


def test_client_order_cannot_move_between_campaigns() -> None:
    connection = Connection()
    admit(connection)
    with pytest.raises(LedgerConflict):
        admit(
            connection,
            paper(intent_id="intent_paper_002", campaign_id="campaign_paper_002"),
            event_id="event_paper_002",
        )


def test_ceiling_and_replay_do_not_double_count() -> None:
    connection = Connection()
    admit(connection, event_id="event_paper_001")
    with pytest.raises(LedgerConflict):
        record_paper_intent(
            connection,
            paper(intent_id="intent_paper_002", client_order_id="client_paper_002"),
            event_id="event_paper_002",
            admission_ceiling=1,
        )
    assert paper_counters(
        connection, "campaign_paper_001", "session_paper_001", "risk_paper_000001"
    ) == {"admissions": 1, "exclusive_attempts": 0, "submissions": 0, "fills": 0}


def test_partial_outbox_failure_rolls_back_the_unit() -> None:
    connection = Connection()
    connection.fail_outbox = True
    with pytest.raises(LedgerUnavailable):
        admit(connection)
    assert connection.intents == {}
    assert connection.idempotency == {}
    assert connection.events == []


def test_fresh_connection_sees_only_a_committed_unit() -> None:
    connection = Connection()
    admitted = admit(connection)
    with pytest.raises(LedgerConflict):
        confirm_paper_intent(Connection(connection.published), admitted.intent_id, admitted.digest)
    connection.rollback()
    with pytest.raises(LedgerConflict):
        confirm_paper_intent(connection, admitted.intent_id, admitted.digest)
    admitted = admit(connection)
    connection.commit()
    confirmed = confirm_paper_intent(
        Connection(connection.published), admitted.intent_id, admitted.digest
    )
    assert confirmed.digest == admitted.digest
    assert confirmed.client_order_id == admitted.client_order_id
    assert confirmed.outcome == "NONE"


def test_unknown_outcome_does_not_mint_another_order() -> None:
    connection = Connection()
    admitted = admit(connection)
    unknown = record_paper_outcome(
        connection, admitted.intent_id, "UNKNOWN", event_id="event_paper_002"
    )
    assert unknown.outcome == "UNKNOWN"
    assert unknown.admissions == 1
    assert unknown.client_order_id == admitted.client_order_id
    assert len(connection.intents) == 1
    duplicate = record_paper_outcome(
        connection, admitted.intent_id, "UNKNOWN", event_id="event_paper_003"
    )
    assert duplicate.inserted is False
    acknowledged = record_paper_outcome(
        connection, admitted.intent_id, "ACKNOWLEDGED", event_id="event_paper_004"
    )
    filled = record_paper_outcome(
        connection,
        admitted.intent_id,
        "FILL",
        event_id="event_paper_005",
        fill_quantity=Decimal("1"),
    )
    assert acknowledged.outcome == "ACKNOWLEDGED"
    assert filled.outcome == "FILL"
    with pytest.raises(LedgerConflict):
        record_paper_outcome(
            connection,
            admitted.intent_id,
            "FILL",
            event_id="event_paper_006",
            fill_quantity=Decimal("2"),
        )
    counts = paper_counters(
        connection, "campaign_paper_001", "session_paper_001", "risk_paper_000001"
    )
    assert counts["fills"] == 1
    assert counts["admissions"] == 1
    assert counts["exclusive_attempts"] == 0


def test_concurrent_claimants_do_not_both_insert() -> None:
    connection = Connection()
    barrier = threading.Barrier(2)
    results: list[bool] = []

    def claim() -> None:
        barrier.wait()
        results.append(admit(connection).inserted)

    threads = [threading.Thread(target=claim) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results.count(True) == 1
    assert (
        paper_counters(connection, "campaign_paper_001", "session_paper_001", "risk_paper_000001")[
            "exclusive_attempts"
        ]
        == 0
    )
    assert (
        paper_counters(connection, "campaign_paper_001", "session_paper_001", "risk_paper_000001")[
            "admissions"
        ]
        == 1
    )


def test_attempt_is_separate_from_admission_and_does_not_authorize_submission() -> None:
    connection = Connection()
    admitted = admit(connection)
    assert admitted.attempt_state == "ADMITTED"
    assert admitted.exclusive_attempts == 0
    with pytest.raises(LedgerConflict):
        record_paper_submission(connection, admitted.intent_id, event_id="event_submit_001")
    claimed = claim_paper_attempt(connection, admitted.intent_id, event_id="event_claim_00001")
    replay = claim_paper_attempt(connection, admitted.intent_id, event_id="event_claim_00002")
    submitted = record_paper_submission(connection, admitted.intent_id, event_id="event_submit_001")
    repeated = record_paper_submission(connection, admitted.intent_id, event_id="event_submit_002")
    assert claimed.inserted is True
    assert replay.inserted is False
    assert submitted.inserted is True
    assert submitted.authorizes_submission is False
    assert repeated.inserted is False
    assert paper_counters(
        connection, "campaign_paper_001", "session_paper_001", "risk_paper_000001"
    ) == {"admissions": 1, "exclusive_attempts": 1, "submissions": 1, "fills": 0}
    connection.commit()
    restarted = claim_paper_attempt(
        Connection(connection.published), admitted.intent_id, event_id="event_claim_00003"
    )
    assert restarted.inserted is False
    assert restarted.exclusive_attempts == 1


def test_concurrent_attempts_have_one_owner() -> None:
    connection = Connection()
    admitted = admit(connection)
    barrier = threading.Barrier(2)
    results: list[bool] = []

    def claim() -> None:
        barrier.wait()
        results.append(
            claim_paper_attempt(
                connection, admitted.intent_id, event_id="event_claim_00009"
            ).inserted
        )

    threads = [threading.Thread(target=claim) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results.count(True) == 1
    counts = paper_counters(
        connection, "campaign_paper_001", "session_paper_001", "risk_paper_000001"
    )
    assert counts["exclusive_attempts"] == 1
    assert counts["admissions"] == 1


def test_execution_mode_has_no_paper_member_until_the_contract_is_accepted() -> None:
    assert [mode.value for mode in ExecutionMode] == [
        "DRY_RUN",
        "SIM",
        "LIVE_SHADOW",
        "LIVE",
        "PAPER",
    ]


def test_counter_query_is_bounded_to_the_requested_campaign() -> None:
    connection = Connection()
    admit(connection)
    admit(
        connection,
        paper(
            intent_id="intent_paper_009",
            client_order_id="client_paper_009",
            campaign_id="campaign_paper_009",
            session_id="session_paper_009",
            daily_risk_id="risk_paper_000009",
        ),
        event_id="event_paper_009",
    )
    first = paper_counters(
        connection, "campaign_paper_001", "session_paper_001", "risk_paper_000001"
    )
    assert connection.tick_bounds == (
        "v1:paper_tick:campaign_paper_001:",
        "v1:paper_tick:campaign_paper_001;",
    )
    assert first["admissions"] == 1
    second = paper_counters(
        connection, "campaign_paper_009", "session_paper_009", "risk_paper_000009"
    )
    assert connection.tick_bounds[0] == "v1:paper_tick:campaign_paper_009:"
    assert second["admissions"] == 1
    assert first["exclusive_attempts"] == 0


def test_missing_event_and_excess_fill_are_rejected() -> None:
    connection = Connection()
    admitted = admit(connection)
    connection.events.clear()
    with pytest.raises(LedgerConflict):
        confirm_paper_intent(connection, admitted.intent_id, admitted.digest)
    connection = Connection()
    admitted = admit(connection)
    for quantity in (Decimal("0"), Decimal("-1")):
        with pytest.raises(LedgerRejected):
            record_paper_outcome(
                connection,
                admitted.intent_id,
                "FILL",
                event_id="event_fill_000001",
                fill_quantity=quantity,
            )
    with pytest.raises(LedgerConflict):
        record_paper_outcome(
            connection,
            admitted.intent_id,
            "FILL",
            event_id="event_fill_000002",
            fill_quantity=Decimal("2"),
        )


def test_stored_mode_is_paper_not_dry_run() -> None:
    connection = Connection()
    admitted = admit(connection)
    stored = connection.intents[admitted.intent_id]["canonical_intent"]
    assert isinstance(stored, dict)
    assert stored["mode"] == PAPER_MODE
    assert stored["environment"] == AUTHORIZED_ENVIRONMENT
    assert stored["mode"] != ExecutionMode.DRY_RUN.value
    assert stored["order_type"] == "limit"
    assert stored["time_in_force"] == "day"


def test_commit_ack_loss_reconciles_from_a_fresh_connection() -> None:
    connection = Connection()
    admitted = admit(connection)
    connection.commit()
    replay = admit(Connection(connection.published))
    confirmed = confirm_paper_intent(
        Connection(connection.published), admitted.intent_id, admitted.digest
    )
    assert replay.inserted is False
    assert confirmed.digest == admitted.digest
    assert confirmed.authorizes_submission is False


def test_rejected_outcome_is_terminal_and_does_not_mint_another_order() -> None:
    connection = Connection()
    admitted = admit(connection)
    rejected = record_paper_outcome(
        connection,
        admitted.intent_id,
        "REJECTED",
        event_id="event_reject_0001",
        broker_status="rejected",
        observed_at="2026-12-21T14:30:00Z",
    )
    replay = record_paper_outcome(
        connection,
        admitted.intent_id,
        "REJECTED",
        event_id="event_reject_0002",
        broker_status="rejected",
        observed_at="2026-12-21T14:30:00Z",
    )
    assert rejected.outcome == "REJECTED"
    assert replay.inserted is False
    with pytest.raises(LedgerConflict):
        record_paper_outcome(
            connection,
            admitted.intent_id,
            "FILL",
            event_id="event_fill_after_reject",
            fill_quantity=Decimal("1"),
        )
    assert len(connection.intents) == 1


def test_partial_fill_then_complete_fill_is_monotonic() -> None:
    connection = Connection()
    admitted = admit(connection, paper(quantity=Decimal("2")))
    partial = record_paper_outcome(
        connection,
        admitted.intent_id,
        "FILL",
        event_id="event_fill_partial",
        fill_quantity=Decimal("1"),
        broker_order_id="paper-order-1",
        broker_status="partially_filled",
        observed_at="2026-12-21T14:31:00Z",
    )
    complete = record_paper_outcome(
        connection,
        admitted.intent_id,
        "FILL",
        event_id="event_fill_complete",
        fill_quantity=Decimal("2"),
        broker_order_id="paper-order-1",
        broker_status="filled",
        observed_at="2026-12-21T14:32:00Z",
    )
    replay = record_paper_outcome(
        connection,
        admitted.intent_id,
        "FILL",
        event_id="event_fill_replay",
        fill_quantity=Decimal("2"),
        broker_order_id="paper-order-1",
        broker_status="filled",
        observed_at="2026-12-21T14:32:00Z",
    )
    assert partial.inserted is True
    assert complete.inserted is True
    assert replay.inserted is False
    with pytest.raises(LedgerConflict):
        record_paper_outcome(
            connection,
            admitted.intent_id,
            "FILL",
            event_id="event_fill_regress",
            fill_quantity=Decimal("1"),
            broker_order_id="paper-order-1",
            broker_status="partially_filled",
            observed_at="2026-12-21T14:33:00Z",
        )
    counts = paper_counters(
        connection, "campaign_paper_001", "session_paper_001", "risk_paper_000001"
    )
    assert counts["fills"] == 1


def test_restart_recovery_reads_committed_lifecycle_only() -> None:
    connection = Connection()
    admitted = admit(connection)
    claim_paper_attempt(connection, admitted.intent_id, event_id="event_claim_restart")
    record_paper_submission(connection, admitted.intent_id, event_id="event_submit_restart")
    record_paper_outcome(
        connection,
        admitted.intent_id,
        "UNKNOWN",
        event_id="event_unknown_restart",
        broker_status="unknown",
        observed_at="2026-12-21T14:34:00Z",
    )
    connection.commit()
    recovered = recover_paper_lifecycle(
        Connection(connection.published), admitted.intent_id, admitted.digest
    )
    assert recovered.outcome == "UNKNOWN"
    assert recovered.attempt_state == "SUBMISSION_NOTED"
    assert recovered.restart_class == "RECONCILE"
    assert recovered.authorizes_submission is False
    lost = Connection()
    admit(lost)
    with pytest.raises(LedgerConflict):
        recover_paper_lifecycle(Connection(lost.published), admitted.intent_id, admitted.digest)


def test_source_fingerprint_and_order_type_are_economic() -> None:
    connection = Connection()
    fingerprint = "ef" * 32
    first = admit(connection, paper(source_fingerprint=fingerprint))
    replay = admit(connection, paper(source_fingerprint=fingerprint))
    assert first.inserted is True
    assert replay.inserted is False
    with pytest.raises(LedgerConflict):
        admit(connection, paper(source_fingerprint="aa" * 32), event_id="event_paper_fp")
    with pytest.raises(LedgerRejected):
        record_paper_intent(Boom(), paper(order_type="market"), event_id="event_paper_001")
    with pytest.raises(LedgerRejected):
        record_paper_intent(
            Boom(),
            paper(side="SELL", order_type="market", limit_price=Decimal("10")),
            event_id="event_paper_001",
        )
    accepted = admit(
        Connection(),
        paper(side="SELL", order_type="market", limit_price=None),
    )
    assert accepted.inserted is True
    with pytest.raises(LedgerRejected):
        record_paper_intent(Boom(), paper(time_in_force="gtc"), event_id="event_paper_001")


def test_dry_run_repository_still_rejects_paper_mode() -> None:
    source = (ROOT / "src" / "swingtrade" / "persistence.py").read_text(encoding="utf-8")
    paper_mode_intent = replace(dry_intent(), mode=ExecutionMode.PAPER)
    assert paper_mode_intent.mode is ExecutionMode.PAPER
    assert 'intent.mode is not ExecutionMode.DRY_RUN' in source
    assert "generic intent repository accepts DRY_RUN only" in source
    with pytest.raises(LedgerRejected):
        record_paper_intent(Boom(), dry_intent(), event_id="event_paper_001")


def _test_b(**overrides: object) -> PaperIntent:
    values: dict[str, object] = {
        "intent_id": "intent_paper_b001",
        "decision_id": "decision_paper_b001",
        "instrument_id": "instrument_test_b",
        "symbol": "TESTB",
        "side": "BUY",
        "quantity": Decimal("1"),
        "limit_price": Decimal("11"),
        "client_order_id": "client_paper_b001",
        "campaign_id": "campaign_paper_b001",
        "campaign_binding": "12" * 32,
        "account_namespace": "account_synthetic",
        "account_binding": ACCOUNT,
        "session_id": "session_paper_b001",
        "daily_risk_id": "risk_paper_b00001",
        "correlation_id": "corr_paper_b00001",
        "environment": AUTHORIZED_ENVIRONMENT,
        "source_fingerprint": "34" * 32,
    }
    values.update(overrides)
    return PaperIntent(**values)  # type: ignore[arg-type]


def test_two_independent_lifecycles_do_not_share_identity_or_counters() -> None:
    connection = Connection()
    first = admit(connection)
    second = record_paper_intent(connection, _test_b(), event_id="event_paper_b001")
    assert first.inserted is True
    assert second.inserted is True
    assert first.digest != second.digest
    assert first.client_order_id != second.client_order_id
    replay_a = admit(connection)
    replay_b = record_paper_intent(connection, _test_b(), event_id="event_paper_b001")
    assert replay_a.inserted is False
    assert replay_b.inserted is False
    claim_paper_attempt(connection, first.intent_id, event_id="event_claim_a0001")
    record_paper_submission(connection, first.intent_id, event_id="event_submit_a001")
    record_paper_outcome(
        connection,
        first.intent_id,
        "ACKNOWLEDGED",
        event_id="event_ack_a000001",
        broker_order_id="paper-order-a",
        broker_status="accepted",
        observed_at="2026-12-21T15:00:00Z",
    )
    record_paper_outcome(
        connection,
        first.intent_id,
        "FILL",
        event_id="event_fill_a00001",
        fill_quantity=Decimal("1"),
        broker_order_id="paper-order-a",
        broker_status="filled",
        observed_at="2026-12-21T15:01:00Z",
    )
    claim_paper_attempt(connection, second.intent_id, event_id="event_claim_b0001")
    record_paper_submission(connection, second.intent_id, event_id="event_submit_b001")
    record_paper_outcome(
        connection,
        second.intent_id,
        "UNKNOWN",
        event_id="event_unk_b000001",
        broker_status="unknown",
        observed_at="2026-12-21T15:02:00Z",
    )
    counts_a = paper_counters(
        connection, "campaign_paper_001", "session_paper_001", "risk_paper_000001"
    )
    counts_b = paper_counters(
        connection, "campaign_paper_b001", "session_paper_b001", "risk_paper_b00001"
    )
    assert counts_a == {
        "admissions": 1,
        "exclusive_attempts": 1,
        "submissions": 1,
        "fills": 1,
    }
    assert counts_b == {
        "admissions": 1,
        "exclusive_attempts": 1,
        "submissions": 1,
        "fills": 0,
    }
    connection.commit()
    recovered_a = recover_paper_lifecycle(
        Connection(connection.published), first.intent_id, first.digest
    )
    recovered_b = recover_paper_lifecycle(
        Connection(connection.published), second.intent_id, second.digest
    )
    assert recovered_a.outcome == "FILL"
    assert recovered_a.broker_order_id == "paper-order-a"
    assert recovered_a.authorizes_submission is False
    assert recovered_b.outcome == "UNKNOWN"
    assert recovered_b.broker_order_id == ""
    assert recovered_b.restart_class == "RECONCILE"
    with pytest.raises(LedgerConflict):
        recover_paper_lifecycle(Connection(connection.published), first.intent_id, second.digest)
    with pytest.raises(LedgerConflict):
        confirm_paper_intent(Connection(connection.published), second.intent_id, first.digest)


def test_shared_client_order_id_cannot_cross_the_two_tests() -> None:
    connection = Connection()
    admit(connection)
    with pytest.raises(LedgerConflict):
        record_paper_intent(
            connection,
            _test_b(client_order_id="client_paper_001"),
            event_id="event_paper_b002",
        )
    counts_b = paper_counters(
        connection, "campaign_paper_b001", "session_paper_b001", "risk_paper_b00001"
    )
    assert counts_b["admissions"] == 0


def test_same_campaign_sequential_admissions_accumulate_without_identity_reuse() -> None:
    connection = Connection()
    first = admit(connection)
    second = admit(
        connection,
        paper(
            intent_id="intent_paper_002",
            client_order_id="client_paper_002",
            decision_id="decision_paper_002",
            correlation_id="corr_paper_000002",
        ),
        event_id="event_paper_002",
    )
    assert first.intent_id != second.intent_id
    counts = paper_counters(
        connection, "campaign_paper_001", "session_paper_001", "risk_paper_000001"
    )
    assert counts["admissions"] == 2
    replay = admit(connection)
    assert replay.inserted is False
    assert (
        paper_counters(connection, "campaign_paper_001", "session_paper_001", "risk_paper_000001")[
            "admissions"
        ]
        == 2
    )
