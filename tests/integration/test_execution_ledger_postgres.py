"""Real PostgreSQL ledger tests. Skipped unless the isolated-cluster grant is set.

A skip is NOT_RUN. These tests do not truncate application tables and delete
only the synthetic rows they create.
"""

from __future__ import annotations

import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import URL
from sqlalchemy.engine.url import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool

from swingtrade.domain import ExecutionMode, OrderIntent, Side
from swingtrade.execution_ledger import (
    LedgerConflict,
    LedgerUnavailable,
    append_order_event,
    enqueue_outbox,
    load_idempotency,
    load_order_unit,
    load_outbox_state,
    record_dry_run_intent,
    remember_idempotency,
    replay_order_intent,
    transition_outbox,
)
from swingtrade.idempotency import IdempotencyConflict, idempotency_key, input_digest
from swingtrade.persistence import (
    IntentIdentityConflict,
    OrderIntentRow,
    canonical_dispatch_key,
    canonical_dry_run_observation,
    canonical_intent,
)
from swingtrade.state_machine import IntentState, TransitionEvidence

GRANT = "SWINGTRADE_RECEIPT_POSTGRES_GRANT"
NOT_RUN = (
    "Real PostgreSQL ledger durability is NOT_RUN until "
    "SWINGTRADE_RECEIPT_POSTGRES_GRANT=1 and SWINGTRADE_TEST_POSTGRES_URL are set"
)
SYSTEM_IDENTIFIER = "7707684291752896980"
WHEN = datetime(2024, 6, 1, tzinfo=UTC)
RUN_ID = "run_lane4_ledger"


def _authorized() -> bool:
    return os.getenv(GRANT) == "1" and bool(
        os.getenv("SWINGTRADE_TEST_POSTGRES_URL") or os.getenv("STAGE_F_PASSWORD")
    )


pytestmark = pytest.mark.skipif(not _authorized(), reason=NOT_RUN)


def _target_url() -> URL:
    password = os.getenv("STAGE_F_PASSWORD")
    if password:
        return URL.create(
            "postgresql+psycopg",
            username="swingtrade_migrator",
            password=password,
            host="127.0.0.1",
            port=5433,
            database="swingtrade_receipt_test",
        )
    return make_url(os.environ["SWINGTRADE_TEST_POSTGRES_URL"])


def _token(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _intent(intent_id: str, quantity: str = "2") -> OrderIntent:
    candidate = OrderIntent(
        intent_id=intent_id,
        run_id=RUN_ID,
        decision_id=f"dec_{intent_id}",
        instrument_id=f"ins_{intent_id}",
        side=Side.BUY,
        quantity=Decimal(quantity),
        mode=ExecutionMode.DRY_RUN,
        idempotency_key="",
    )
    return replace(candidate, idempotency_key=canonical_dispatch_key(candidate))


@pytest.fixture
def database():
    parsed = _target_url()
    if (
        parsed.drivername != "postgresql+psycopg"
        or parsed.host != "127.0.0.1"
        or parsed.port != 5433
        or parsed.database != "swingtrade_receipt_test"
        or parsed.username != "swingtrade_migrator"
    ):
        pytest.fail("ledger test refused an unapproved PostgreSQL target")
    engine = create_engine(parsed, poolclass=NullPool, echo=False)
    created: list[str] = []
    keys: list[str] = []
    preserved: int | None = None
    connected = False
    try:
        try:
            opened = engine.connect()
        except Exception:
            pytest.fail("ledger connection failed")
        connected = True
        with opened as connection:
            identity = connection.execute(
                text(
                    "SELECT current_user, current_database(), inet_server_port(), "
                    "(SELECT system_identifier::text FROM pg_control_system())"
                )
            ).one()
            if (
                identity[0] != "swingtrade_migrator"
                or identity[1] != "swingtrade_receipt_test"
                or int(identity[2]) != 5433
                or identity[3] != SYSTEM_IDENTIFIER
            ):
                pytest.fail("ledger test refused an unapproved PostgreSQL identity")
            version = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()
            if version != "0003_durable_dry_run_observation":
                pytest.fail("ledger test refused a database that is not revision 0003")
            preserved = _preserved_count(connection)
        yield engine, created, keys, preserved
    finally:
        if not connected:
            engine.dispose()
        else:
            _cleanup(engine, created, keys, preserved)


def _cleanup(
    engine: object,
    created: list[str],
    keys: list[str],
    preserved: int | None,
) -> None:
    try:
        cleanup = engine.begin()  # type: ignore[attr-defined]
    except Exception:
        engine.dispose()  # type: ignore[attr-defined]
        raise AssertionError("CLEANUP_FAILED") from None
    with cleanup as connection:
        for intent_id in created:
            connection.execute(
                text("DELETE FROM outbox_items WHERE intent_id = :intent_id"),
                {"intent_id": intent_id},
            )
            connection.execute(
                text(
                    "DELETE FROM domain_events WHERE aggregate_type = 'order_intent' "
                    "AND aggregate_id = :intent_id"
                ),
                {"intent_id": intent_id},
            )
            connection.execute(
                text(
                    "DELETE FROM order_intents WHERE intent_id = :intent_id "
                    "AND canonical_intent->>'run_id' = :run_id"
                ),
                {"intent_id": intent_id, "run_id": RUN_ID},
            )
        for key in keys:
            connection.execute(
                text("DELETE FROM idempotency_records WHERE key = :key"),
                {"key": key},
            )
        if preserved is not None and _preserved_count(connection) != preserved:
            raise AssertionError("pre-existing order intent was changed")
    engine.dispose()  # type: ignore[attr-defined]


def _preserved_count(connection: object) -> int:
    execute = connection.execute  # type: ignore[attr-defined]
    return int(
        execute(
            text(
                "SELECT count(*) FROM order_intents "
                "WHERE canonical_intent->>'run_id' IS DISTINCT FROM :run_id"
            ),
            {"run_id": RUN_ID},
        ).scalar_one()
    )


def _record(connection: object, intent: OrderIntent) -> object:
    return record_dry_run_intent(
        connection,
        intent,
        WHEN,
        event_id=f"evt_{intent.intent_id}",
        correlation_id=f"corr_{intent.intent_id}",
    )


def test_unit_commits_and_a_new_connection_replays_it(database) -> None:
    engine, created, keys, _preserved = database
    intent = _intent(_token("lane4led"))
    created.append(intent.intent_id)
    keys.append(intent.idempotency_key)
    with engine.connect() as connection:
        transaction = connection.begin()
        stored = _record(connection, intent)
        assert stored.inserted is True
        transaction.commit()
    with engine.connect() as later:
        transaction = later.begin()
        replayed = _record(later, intent)
        transaction.rollback()
    assert replayed.inserted is False
    with engine.connect() as check:
        counts = check.execute(
            text(
                "SELECT "
                "(SELECT count(*) FROM order_intents WHERE intent_id = :intent_id), "
                "(SELECT count(*) FROM domain_events WHERE aggregate_id = :intent_id), "
                "(SELECT count(*) FROM outbox_items WHERE intent_id = :intent_id), "
                "(SELECT count(*) FROM idempotency_records WHERE key = :key)"
            ),
            {"intent_id": intent.intent_id, "key": intent.idempotency_key},
        ).one()
    assert counts == (1, 1, 1, 1)
    with engine.connect() as check:
        machine = replay_order_intent(check, intent.intent_id)
    assert machine.state is IntentState.CREATED
    assert machine.version == 1


def test_conflicting_intent_does_not_replace_the_first_writer(database) -> None:
    engine, created, keys, _preserved = database
    intent_id = _token("lane4led")
    first = _intent(intent_id, "2")
    second = _intent(intent_id, "3")
    created.append(intent_id)
    keys.extend((first.idempotency_key, second.idempotency_key))
    with engine.connect() as connection:
        transaction = connection.begin()
        _record(connection, first)
        transaction.commit()
    with engine.connect() as connection:
        transaction = connection.begin()
        with pytest.raises(IntentIdentityConflict):
            _record(connection, second)
        transaction.rollback()
    with engine.connect() as check:
        row = check.execute(
            text(
                "SELECT canonical_intent->>'quantity' FROM order_intents "
                "WHERE intent_id = :intent_id"
            ),
            {"intent_id": intent_id},
        ).scalar_one()
    assert row == "2"


def test_rollback_removes_the_whole_unit(database) -> None:
    engine, created, keys, _preserved = database
    intent = _intent(_token("lane4led"))
    created.append(intent.intent_id)
    keys.append(intent.idempotency_key)
    with engine.connect() as connection:
        transaction = connection.begin()
        assert _record(connection, intent).inserted is True
        transaction.rollback()
    with engine.connect() as check:
        remaining = check.execute(
            text("SELECT count(*) FROM order_intents WHERE intent_id = :intent_id"),
            {"intent_id": intent.intent_id},
        ).scalar_one()
    assert int(remaining) == 0


def test_concurrent_units_have_one_winner(database) -> None:
    engine, created, keys, _preserved = database
    intent = _intent(_token("lane4led"))
    created.append(intent.intent_id)
    keys.append(intent.idempotency_key)
    barrier_results: list[bool] = []

    def worker() -> bool:
        with engine.connect() as connection:
            transaction = connection.begin()
            stored = _record(connection, intent)
            transaction.commit()
            return stored.inserted

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(worker) for _slot in (1, 2)]
        barrier_results.extend(future.result() for future in futures)
    assert barrier_results.count(True) == 1
    with engine.connect() as check:
        count = check.execute(
            text("SELECT count(*) FROM order_intents WHERE intent_id = :intent_id"),
            {"intent_id": intent.intent_id},
        ).scalar_one()
    assert int(count) == 1


def test_idempotency_replay_and_digest_conflict(database) -> None:
    engine, _created, keys, _preserved = database
    key = idempotency_key("record", "scope_one", {"value": "1"})
    keys.append(key)
    with engine.connect() as connection:
        transaction = connection.begin()
        assert remember_idempotency(connection, key, {"value": "1"}, {"status": "stored"}) is None
        replay = remember_idempotency(connection, key, {"value": "1"}, {"status": "stored"})
        with pytest.raises(IdempotencyConflict):
            remember_idempotency(connection, key, {"value": "2"}, {"status": "other"})
        transaction.commit()
    assert replay is not None
    assert replay.input_digest
    with engine.connect() as check:
        digest = check.execute(
            text("SELECT input_digest FROM idempotency_records WHERE key = :key"),
            {"key": key},
        ).scalar_one()
    assert digest == replay.input_digest


def test_duplicate_event_version_conflicts_and_identical_event_replays(database) -> None:
    engine, created, _keys, _preserved = database
    intent_id = _token("lane4evt")
    created.append(intent_id)
    original = TransitionEvidence(
        event_id=f"evt_{intent_id}",
        event_type="order_intent.created.v1",
        aggregate_id=intent_id,
        aggregate_version=1,
        prior_state=IntentState.NONE,
        next_state=IntentState.CREATED,
        reason_code="recorded",
        initiating_event_id=f"evt_{intent_id}",
        causation_id=f"evt_{intent_id}",
        correlation_id=f"corr_{intent_id}",
        effective_at=WHEN,
        recorded_at=WHEN,
    )
    conflict = TransitionEvidence(
        event_id=f"evt_{intent_id}_other",
        event_type="order_intent.created.v1",
        aggregate_id=intent_id,
        aggregate_version=1,
        prior_state=IntentState.NONE,
        next_state=IntentState.CREATED,
        reason_code="recorded",
        initiating_event_id=f"evt_{intent_id}_other",
        causation_id=f"evt_{intent_id}_other",
        correlation_id=f"corr_{intent_id}",
        effective_at=WHEN,
        recorded_at=WHEN,
    )
    with engine.connect() as connection:
        transaction = connection.begin()
        assert append_order_event(connection, original) is None
        assert append_order_event(connection, original) == original
        with pytest.raises(LedgerConflict):
            append_order_event(connection, conflict)
        transaction.commit()


def test_outbox_transition_is_deterministic_and_does_not_dispatch(database) -> None:
    engine, created, _keys, _preserved = database
    intent_id = _token("lane4box")
    created.append(intent_id)
    key = idempotency_key("dispatch", intent_id, {"intent_id": intent_id})
    with engine.connect() as connection:
        transaction = connection.begin()
        assert enqueue_outbox(connection, intent_id, key) is None
        assert enqueue_outbox(connection, intent_id, key) == IntentState.CREATED.value
        with pytest.raises(LedgerConflict):
            transition_outbox(connection, intent_id, key, IntentState.DISPATCH_PENDING)
        assert (
            transition_outbox(connection, intent_id, key, IntentState.VALIDATED)
            == IntentState.VALIDATED.value
        )
        assert (
            transition_outbox(connection, intent_id, key, IntentState.VALIDATED)
            == IntentState.VALIDATED.value
        )
        transaction.commit()
    with engine.connect() as check:
        state = check.execute(
            text("SELECT state FROM outbox_items WHERE intent_id = :intent_id"),
            {"intent_id": intent_id},
        ).scalar_one()
    assert state == "VALIDATED"


def test_closed_connection_is_sanitized(database) -> None:
    engine, _created, _keys, _preserved = database
    intent = _intent(_token("lane4led"))
    connection = engine.connect()
    transaction = connection.begin()
    connection.invalidate()
    try:
        with pytest.raises(LedgerUnavailable) as caught:
            _record(connection, intent)
    finally:
        try:
            transaction.close()
        except SQLAlchemyError:
            pass
    assert str(caught.value) == "LEDGER_UNAVAILABLE"
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None


@pytest.mark.skipif(
    os.getenv("SWINGTRADE_LEDGER_RESTART_GRANT") != "1",
    reason=(
        "Attended ledger restart persistence is NOT_RUN until "
        "SWINGTRADE_LEDGER_RESTART_GRANT=1. This test does not start a service"
    ),
)
def test_attended_restart_round_trip(database) -> None:
    from pathlib import Path

    phase = os.getenv("SWINGTRADE_LEDGER_RESTART_PHASE")
    marker = Path(r"D:\SwingTrade\stage-f-session\ledger-restart-id.txt")
    engine, created, keys, _preserved = database
    if phase == "write":
        intent = _intent("lane4led_restart")
        created.append(intent.intent_id)
        keys.append(intent.idempotency_key)
        with engine.connect() as connection:
            transaction = connection.begin()
            assert _record(connection, intent).inserted is True
            transaction.commit()
        marker.write_text(intent.intent_id, encoding="utf-8")
        created.clear()
        keys.clear()
        return
    if phase == "read":
        intent_id = marker.read_text(encoding="utf-8").strip()
        created.append(intent_id)
        with engine.connect() as connection:
            machine = replay_order_intent(connection, intent_id)
            state = connection.execute(
                text("SELECT state FROM outbox_items WHERE intent_id = :intent_id"),
                {"intent_id": intent_id},
            ).scalar_one()
            key = connection.execute(
                text(
                    "SELECT idempotency_key FROM order_intents "
                    "WHERE intent_id = :intent_id "
                    "AND canonical_intent->>'run_id' = :run_id"
                ),
                {"intent_id": intent_id, "run_id": RUN_ID},
            ).scalar_one()
        keys.append(key)
        assert machine.state is IntentState.CREATED
        assert state == "CREATED"
        return
    pytest.skip(
        "Set SWINGTRADE_LEDGER_RESTART_PHASE to write or read around an attended "
        "service restart. This test does not start PostgreSQL."
    )


def test_ambiguous_commit_is_reconciled_by_a_later_read(database) -> None:
    engine, created, keys, _preserved = database
    intent = _intent(_token("lane4led"))
    created.append(intent.intent_id)
    keys.append(intent.idempotency_key)
    calls = 0
    connection = engine.connect()
    try:
        transaction = connection.begin()
        calls += 1
        assert _record(connection, intent).inserted is True
        transaction.commit()
        raise RuntimeError("commit acknowledgement lost")
    except RuntimeError:
        assert calls == 1
    finally:
        connection.close()
    with engine.connect() as later:
        payload = later.execute(
            text("SELECT canonical_intent FROM order_intents WHERE intent_id = :intent_id"),
            {"intent_id": intent.intent_id},
        ).scalar_one()
    assert payload == canonical_intent(intent)


def _counts(connection: object, intent_id: str, key: str) -> tuple[int, int, int, int]:
    execute = connection.execute  # type: ignore[attr-defined]
    row = execute(
        text(
            "SELECT "
            "(SELECT count(*) FROM order_intents WHERE intent_id = :intent_id), "
            "(SELECT count(*) FROM domain_events WHERE aggregate_id = :intent_id), "
            "(SELECT count(*) FROM outbox_items WHERE intent_id = :intent_id), "
            "(SELECT count(*) FROM idempotency_records WHERE key = :key)"
        ),
        {"intent_id": intent_id, "key": key},
    ).one()
    return (int(row[0]), int(row[1]), int(row[2]), int(row[3]))


def test_failed_outbox_write_rolls_back_the_other_three_records(database) -> None:
    class OutboxFailure:
        def __init__(self, connection: object) -> None:
            self._connection = connection
            self.calls = 0
            self.outbox_calls = 0

        def in_transaction(self) -> bool:
            return bool(self._connection.in_transaction())  # type: ignore[attr-defined]

        def begin_nested(self) -> object:
            return self._connection.begin_nested()  # type: ignore[attr-defined]

        def execute(self, statement: object, *args: object, **kwargs: object) -> object:
            self.calls += 1
            table = getattr(statement, "table", None)
            if getattr(table, "name", "") == "outbox_items":
                self.outbox_calls += 1
                raise SQLAlchemyError()
            return self._connection.execute(statement, *args, **kwargs)  # type: ignore[attr-defined]

    engine, created, keys, _preserved = database
    intent = _intent(_token("lane4led"))
    created.append(intent.intent_id)
    keys.append(intent.idempotency_key)
    with engine.connect() as connection:
        transaction = connection.begin()
        proxy = OutboxFailure(connection)
        with pytest.raises(LedgerUnavailable) as caught:
            _record(proxy, intent)
        remaining = _counts(connection, intent.intent_id, intent.idempotency_key)
        transaction.commit()
    assert str(caught.value) == "LEDGER_UNAVAILABLE"
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None
    assert proxy.outbox_calls == 1
    assert proxy.calls < 12
    assert remaining == (0, 0, 0, 0)
    with engine.connect() as later:
        assert _counts(later, intent.intent_id, intent.idempotency_key) == (0, 0, 0, 0)


def test_concurrent_event_versions_keep_one_winner(database) -> None:
    engine, created, _keys, _preserved = database
    intent_id = _token("lane4evt")
    created.append(intent_id)
    event_ids = (f"evt_{intent_id}_a", f"evt_{intent_id}_b")

    def worker(event_id: str) -> bool:
        evidence = TransitionEvidence(
            event_id=event_id,
            event_type="order_intent.created.v1",
            aggregate_id=intent_id,
            aggregate_version=1,
            prior_state=IntentState.NONE,
            next_state=IntentState.CREATED,
            reason_code="recorded",
            initiating_event_id=event_id,
            causation_id=event_id,
            correlation_id=f"corr_{intent_id}",
            effective_at=WHEN,
            recorded_at=WHEN,
        )
        with engine.connect() as connection:
            transaction = connection.begin()
            try:
                inserted = append_order_event(connection, evidence) is None
            except LedgerConflict:
                transaction.rollback()
                return False
            transaction.commit()
            return inserted

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(worker, event_ids))
    assert results.count(True) == 1
    with engine.connect() as check:
        stored = (
            check.execute(
                text(
                    "SELECT event_id FROM domain_events WHERE aggregate_id = :intent_id "
                    "ORDER BY aggregate_version"
                ),
                {"intent_id": intent_id},
            )
            .scalars()
            .all()
        )
    assert stored == [event_ids[0]] or stored == [event_ids[1]]


def test_concurrent_outbox_transitions_keep_one_state(database) -> None:
    engine, created, _keys, _preserved = database
    intent_id = _token("lane4box")
    created.append(intent_id)
    key = idempotency_key("dispatch", intent_id, {"intent_id": intent_id})
    with engine.connect() as connection:
        transaction = connection.begin()
        assert enqueue_outbox(connection, intent_id, key) is None
        transaction.commit()

    def worker(state: IntentState) -> str:
        with engine.connect() as connection:
            transaction = connection.begin()
            try:
                transition_outbox(connection, intent_id, key, state)
            except LedgerConflict:
                transaction.rollback()
                return "conflict"
            transaction.commit()
            return state.value

    requested = (IntentState.VALIDATED, IntentState.BLOCKED)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(worker, requested))
    assert results.count("conflict") == 1
    winner = next(item for item in results if item != "conflict")
    with engine.connect() as check:
        assert load_outbox_state(check, intent_id) == winner


def test_event_stream_replays_to_the_same_state(database) -> None:
    engine, created, keys, _preserved = database
    intent = _intent(_token("lane4led"))
    created.append(intent.intent_id)
    keys.append(intent.idempotency_key)
    created_event = f"evt_{intent.intent_id}"
    with engine.connect() as connection:
        transaction = connection.begin()
        assert _record(connection, intent).inserted is True
        transaction.commit()
    validated = TransitionEvidence(
        event_id=f"{created_event}_validated",
        event_type="order_intent.validated.v1",
        aggregate_id=intent.intent_id,
        aggregate_version=2,
        prior_state=IntentState.CREATED,
        next_state=IntentState.VALIDATED,
        reason_code="validated",
        initiating_event_id=created_event,
        causation_id=created_event,
        correlation_id=f"corr_{intent.intent_id}",
        effective_at=WHEN,
        recorded_at=WHEN,
    )
    with engine.connect() as connection:
        transaction = connection.begin()
        assert append_order_event(connection, validated) is None
        transaction.commit()
    with engine.connect() as first:
        machine = replay_order_intent(first, intent.intent_id)
    with engine.connect() as second:
        again = replay_order_intent(second, intent.intent_id)
    assert machine.state is IntentState.VALIDATED
    assert machine.version == 2
    assert (again.state, again.version) == (machine.state, machine.version)
    with engine.connect() as check:
        unit = load_order_unit(check, intent.intent_id)
    assert unit is not None
    assert unit.inserted is False
    assert unit.event_id == created_event
    assert unit.outbox_state == IntentState.CREATED.value


def test_idempotency_is_readable_after_the_connection_closes(database) -> None:
    engine, _created, keys, _preserved = database
    scope = _token("scope")
    key = idempotency_key("record", scope, {"value": "1"})
    keys.append(key)
    connection = engine.connect()
    try:
        transaction = connection.begin()
        assert remember_idempotency(connection, key, {"value": "1"}, {"status": "stored"}) is None
        transaction.commit()
    finally:
        connection.close()
    with engine.connect() as later:
        loaded = load_idempotency(later, key)
    with engine.connect() as writer:
        transaction = writer.begin()
        with pytest.raises(IdempotencyConflict):
            remember_idempotency(writer, key, {"value": "2"}, {"status": "other"})
        transaction.rollback()
    with engine.connect() as check:
        digest = check.execute(
            text("SELECT input_digest FROM idempotency_records WHERE key = :key"),
            {"key": key},
        ).scalar_one()
    assert loaded is not None
    assert digest == loaded.input_digest == input_digest({"value": "1"})


def test_partial_unit_conflicts_and_an_absent_unit_is_empty(database) -> None:
    engine, created, keys, _preserved = database
    missing = _token("lane4led")
    with engine.connect() as connection:
        assert load_order_unit(connection, missing) is None
        assert load_outbox_state(connection, missing) is None
    intent = _intent(_token("lane4led"))
    created.append(intent.intent_id)
    keys.append(intent.idempotency_key)
    payload = canonical_intent(intent)
    with engine.begin() as connection:
        connection.execute(
            insert(OrderIntentRow).values(
                idempotency_key=intent.idempotency_key,
                intent_id=intent.intent_id,
                input_digest=input_digest(payload),
                canonical_intent=payload,
                canonical_observation=canonical_dry_run_observation(intent, WHEN),
            )
        )
    with engine.connect() as connection:
        with pytest.raises(LedgerConflict):
            load_order_unit(connection, intent.intent_id)
        assert _counts(connection, intent.intent_id, intent.idempotency_key) == (1, 0, 0, 0)
