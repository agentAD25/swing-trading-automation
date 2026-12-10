"""Real PostgreSQL correlation durability.

Skipped unless OPERATOR_LANE4_M4B_POSTGRES_TEST_ONLY_AUTHORIZED is exercised
by SWINGTRADE_M4B_POSTGRES_GRANT=1 and SWINGTRADE_TEST_POSTGRES_URL. A skip
is NOT_RUN. These tests do not migrate, restart a service, or submit an order.
"""

from __future__ import annotations

import os
import threading
import time
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.engine.url import make_url
from sqlalchemy.pool import NullPool

from swingtrade.domain import ExecutionMode, OrderIntent, Side
from swingtrade.execution_ledger import LedgerConflict, LedgerRejected, record_dry_run_intent
from swingtrade.execution_ledger_correlation import (
    ACK_ACKNOWLEDGED,
    ACK_AMBIGUOUS,
    BINDING_COMPLETE,
    EXCLUSIVE_NOT_FRESH,
    InventoryState,
    RecoveryState,
    RestartClass,
    admit_correlation,
    advance_correlation,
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
from swingtrade.persistence import canonical_dispatch_key

SYSTEM_IDENTIFIER = "7707684291752896980"
GRANT = "SWINGTRADE_M4B_POSTGRES_GRANT"
NOT_RUN = (
    "Real PostgreSQL correlation durability is NOT_RUN until "
    "SWINGTRADE_M4B_POSTGRES_GRANT=1 and SWINGTRADE_TEST_POSTGRES_URL "
    "name the authorized isolated database"
)
WHEN = datetime(2026, 12, 7, tzinfo=UTC)
ENV = "dry_run"
ACCOUNT = "acct_a"
CAMPAIGN = "campaign_m4b"

live = pytest.mark.skipif(
    not (os.getenv(GRANT) == "1" and bool(os.getenv("SWINGTRADE_TEST_POSTGRES_URL"))),
    reason=NOT_RUN,
)


def _token(prefix: str) -> str:
    return prefix + uuid4().hex[:16]


def _intent(intent_id: str, mode: ExecutionMode = ExecutionMode.DRY_RUN) -> OrderIntent:
    candidate = OrderIntent(
        intent_id=intent_id,
        run_id="run_m4b",
        decision_id="d" + intent_id[-8:],
        instrument_id="ins_m4b",
        side=Side.BUY,
        quantity=Decimal("1"),
        mode=mode,
        idempotency_key="",
    )
    return replace(candidate, idempotency_key=canonical_dispatch_key(candidate))


def _snapshot(engine: Engine) -> dict[str, object]:
    with engine.connect() as connection:
        revision = connection.execute(text("SELECT version_num FROM alembic_version")).scalar()
        intent_ids = connection.execute(text("SELECT intent_id FROM order_intents")).scalars().all()
        counts = connection.execute(
            text(
                "SELECT "
                "(SELECT count(*) FROM order_intents), "
                "(SELECT count(*) FROM domain_events), "
                "(SELECT count(*) FROM idempotency_records), "
                "(SELECT count(*) FROM outbox_items), "
                "(SELECT count(*) FROM instruction_receipts)"
            )
        ).one()
    return {"revision": revision, "intent_ids": tuple(sorted(intent_ids)), "counts": tuple(counts)}


def _cleanup(engine: Engine, intent_ids: list[str]) -> None:
    with engine.begin() as connection:
        for intent_id in intent_ids:
            connection.execute(
                text("DELETE FROM domain_events WHERE aggregate_id = :intent_id"),
                {"intent_id": intent_id},
            )
            connection.execute(
                text("DELETE FROM outbox_items WHERE intent_id = :intent_id"),
                {"intent_id": intent_id},
            )
            connection.execute(
                text(
                    "DELETE FROM idempotency_records "
                    "WHERE canonical_result->>'intent_id' = :intent_id"
                ),
                {"intent_id": intent_id},
            )
            connection.execute(
                text("DELETE FROM order_intents WHERE intent_id = :intent_id"),
                {"intent_id": intent_id},
            )


def _open_engine() -> Engine:
    parsed = make_url(os.environ["SWINGTRADE_TEST_POSTGRES_URL"])
    if (
        parsed.drivername != "postgresql+psycopg"
        or parsed.host != "127.0.0.1"
        or parsed.port != 5433
        or parsed.database != "swingtrade_receipt_test"
        or parsed.username != "swingtrade_migrator"
    ):
        pytest.fail("correlation durability refused an unapproved PostgreSQL target")
    engine = create_engine(os.environ["SWINGTRADE_TEST_POSTGRES_URL"], poolclass=NullPool)
    try:
        with engine.connect() as connection:
            identity = connection.execute(
                text(
                    "SELECT current_user, current_database(), "
                    "inet_server_addr()::text, inet_server_port(), "
                    "(SELECT system_identifier FROM pg_control_system()), "
                    "(SELECT version_num FROM alembic_version)"
                )
            ).one()
    except Exception:
        engine.dispose()
        raise
    if (
        identity[0] != "swingtrade_migrator"
        or identity[1] != "swingtrade_receipt_test"
        or identity[2] not in {"127.0.0.1", "127.0.0.1/32"}
        or identity[3] != 5433
        or str(identity[4]) != SYSTEM_IDENTIFIER
        or identity[5] != "0004_instruction_receipts"
    ):
        engine.dispose()
        pytest.fail("correlation durability refused an unapproved PostgreSQL identity")
    return engine


def _persist(connection: object, order: OrderIntent, suffix: str) -> None:
    record_dry_run_intent(
        connection,
        order,
        WHEN,
        event_id="ei" + suffix,
        correlation_id="ci" + suffix,
    )


def _admit(connection: object, order: OrderIntent, suffix: str, campaign: str = CAMPAIGN):
    return admit_correlation(
        connection,
        order,
        environment=ENV,
        account_namespace=ACCOUNT,
        campaign=campaign,
        event_id="ea" + suffix,
    )


@pytest.fixture
def database():
    engine = _open_engine()
    before = _snapshot(engine)
    created: list[str] = []
    try:
        yield engine, created
    finally:
        _cleanup(engine, created)
        after = _snapshot(engine)
        engine.dispose()
        assert after == before


@live
def test_same_identity_survives_a_new_connection(database) -> None:
    engine, created = database
    suffix = uuid4().hex[:16]
    order = _intent("m4b" + suffix)
    created.append(order.intent_id)
    expected = client_order_identity(
        order, environment=ENV, account_namespace=ACCOUNT, campaign=CAMPAIGN
    )
    with engine.connect() as connection:
        transaction = connection.begin()
        _persist(connection, order, suffix)
        stored = _admit(connection, order, suffix)
        transaction.commit()
    assert stored.client_order_identity == expected
    assert stored.inserted is True
    with engine.connect() as later:
        transaction = later.begin()
        restored = reconcile_correlation(later, order.intent_id)
        transaction.rollback()
    assert restored is not None
    assert restored.client_order_identity == expected
    assert restored.inserted is False
    assert restored.may_resubmit is False
    assert restored.dispatch_eligible is False


@live
def test_concurrent_identical_admissions_have_one_winner(database) -> None:
    engine, created = database
    suffix = uuid4().hex[:16]
    order = _intent("m4b" + suffix)
    created.append(order.intent_id)
    barrier = threading.Barrier(2)
    inserted: list[bool] = []
    errors: list[BaseException] = []

    def writer() -> None:
        try:
            barrier.wait(timeout=10)
            with engine.connect() as connection:
                transaction = connection.begin()
                _persist(connection, order, suffix)
                stored = _admit(connection, order, suffix)
                transaction.commit()
            inserted.append(stored.inserted)
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=writer) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)
    assert errors == []
    assert sorted(inserted) == [False, True]
    with engine.connect() as later:
        transaction = later.begin()
        count = campaign_admission_count(
            later, environment=ENV, account_namespace=ACCOUNT, campaign=CAMPAIGN
        )
        transaction.rollback()
    assert count == 1


@live
def test_conflicting_document_keeps_the_first_writer(database) -> None:
    engine, created = database
    suffix = uuid4().hex[:16]
    order = _intent("m4b" + suffix)
    created.append(order.intent_id)
    with engine.connect() as connection:
        transaction = connection.begin()
        _persist(connection, order, suffix)
        first = _admit(connection, order, suffix)
        transaction.commit()
    with engine.connect() as connection:
        transaction = connection.begin()
        with pytest.raises(LedgerConflict):
            admit_correlation(
                connection,
                order,
                environment=ENV,
                account_namespace=ACCOUNT,
                campaign=CAMPAIGN,
                event_id="eb" + suffix,
            )
        transaction.rollback()
    with engine.connect() as later:
        transaction = later.begin()
        restored = reconcile_correlation(later, order.intent_id)
        transaction.rollback()
    assert restored is not None
    assert restored.client_order_identity == first.client_order_identity


@live
def test_campaign_count_serializes_distinct_admissions(database) -> None:
    engine, created = database
    first_suffix = uuid4().hex[:16]
    second_suffix = uuid4().hex[:16]
    first = _intent("m4b" + first_suffix)
    second = _intent("m4b" + second_suffix)
    created.extend([first.intent_id, second.intent_id])
    observed: dict[str, int] = {}
    phase = {"entered": False, "done": False}
    holding = threading.Event()
    release = threading.Event()
    errors: list[BaseException] = []

    def hold() -> None:
        try:
            with engine.connect() as connection:
                transaction = connection.begin()
                _persist(connection, first, first_suffix)
                observed["first"] = campaign_admission_count(
                    connection, environment=ENV, account_namespace=ACCOUNT, campaign=CAMPAIGN
                )
                _admit(connection, first, first_suffix)
                holding.set()
                assert release.wait(timeout=15)
                transaction.commit()
        except BaseException as exc:
            errors.append(exc)

    def wait() -> None:
        try:
            assert holding.wait(timeout=15)
            with engine.connect() as connection:
                transaction = connection.begin()
                _persist(connection, second, second_suffix)
                phase["entered"] = True
                observed["second"] = campaign_admission_count(
                    connection, environment=ENV, account_namespace=ACCOUNT, campaign=CAMPAIGN
                )
                phase["done"] = True
                _admit(connection, second, second_suffix)
                transaction.commit()
        except BaseException as exc:
            errors.append(exc)

    holder = threading.Thread(target=hold)
    holder.start()
    assert holding.wait(timeout=15)
    waiter = threading.Thread(target=wait)
    waiter.start()
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and not phase["entered"]:
        time.sleep(0.05)
    time.sleep(0.4)
    assert phase["entered"] is True
    assert phase["done"] is False
    release.set()
    holder.join(timeout=20)
    waiter.join(timeout=20)
    assert errors == []
    assert observed["first"] == 0
    assert observed["second"] == 1
    with engine.connect() as later:
        transaction = later.begin()
        count = campaign_admission_count(
            later, environment=ENV, account_namespace=ACCOUNT, campaign=CAMPAIGN
        )
        transaction.rollback()
    assert count == 2


@live
def test_uncommitted_admission_is_invisible_and_rollback_removes_it(database) -> None:
    engine, created = database
    suffix = uuid4().hex[:16]
    order = _intent("m4b" + suffix)
    created.append(order.intent_id)
    with engine.connect() as writer:
        transaction = writer.begin()
        _persist(writer, order, suffix)
        _admit(writer, order, suffix)
        with engine.connect() as reader:
            read = reader.begin()
            assert reconcile_correlation(reader, order.intent_id) is None
            read.rollback()
        transaction.rollback()
    with engine.connect() as later:
        transaction = later.begin()
        assert reconcile_correlation(later, order.intent_id) is None
        transaction.rollback()


@live
def test_lost_commit_acknowledgement_reconciles_without_a_second_order(database) -> None:
    engine, created = database
    suffix = uuid4().hex[:16]
    order = _intent("m4b" + suffix)
    created.append(order.intent_id)
    with engine.connect() as writer:
        transaction = writer.begin()
        _persist(writer, order, suffix)
        stored = _admit(writer, order, suffix)
        transaction.commit()
    with engine.connect() as later:
        transaction = later.begin()
        restored = reconcile_correlation(later, order.intent_id)
        replay = _admit(later, order, suffix)
        transaction.commit()
    assert restored is not None
    assert restored.client_order_identity == stored.client_order_identity
    assert replay.inserted is False


@live
def test_unknown_acknowledgement_and_competing_versions_fail_closed(database) -> None:
    engine, created = database
    suffix = uuid4().hex[:16]
    order = _intent("m4b" + suffix)
    created.append(order.intent_id)
    with engine.connect() as connection:
        transaction = connection.begin()
        _persist(connection, order, suffix)
        _admit(connection, order, suffix)
        advance_correlation(
            connection, order.intent_id, RecoveryState.ELIGIBLE_UNCLAIMED, event_id="eu" + suffix
        )
        advance_correlation(
            connection, order.intent_id, RecoveryState.CLAIMED, event_id="ec" + suffix
        )
        advance_correlation(
            connection,
            order.intent_id,
            RecoveryState.SUBMISSION_ATTEMPTED,
            event_id="es" + suffix,
        )
        unknown = record_unknown_acknowledgement(
            connection, order.intent_id, event_id="ek" + suffix
        )
        transaction.commit()
    assert unknown.recovery_state == RecoveryState.SUBMISSION_UNKNOWN.value
    assert unknown.restart_class == RestartClass.RECONCILE_BEFORE_ANY_SEND.value
    assert unknown.may_resubmit is False
    barrier = threading.Barrier(2)
    errors: list[BaseException] = []

    def advance(event_id: str) -> None:
        try:
            barrier.wait(timeout=10)
            with engine.connect() as connection:
                transaction = connection.begin()
                advance_correlation(
                    connection,
                    order.intent_id,
                    RecoveryState.BROKER_ACKNOWLEDGED,
                    event_id=event_id,
                )
                transaction.commit()
        except BaseException as exc:
            errors.append(exc)

    threads = [
        threading.Thread(target=advance, args=("ek1" + suffix[:14],)),
        threading.Thread(target=advance, args=("ek2" + suffix[:14],)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)
    assert len(errors) == 1
    assert isinstance(errors[0], LedgerConflict)
    with engine.connect() as later:
        transaction = later.begin()
        restored = reconcile_correlation(later, order.intent_id)
        with pytest.raises(LedgerConflict):
            advance_correlation(
                later,
                order.intent_id,
                RecoveryState.ELIGIBLE_UNCLAIMED,
                event_id="eback" + suffix[:12],
            )
        transaction.rollback()
    assert restored is not None
    assert restored.recovery_state == RecoveryState.BROKER_ACKNOWLEDGED.value
    assert restored.may_resubmit is False


@live
def test_event_projection_disagreement_fails_the_count(database) -> None:
    engine, created = database
    suffix = uuid4().hex[:16]
    order = _intent("m4b" + suffix)
    created.append(order.intent_id)
    with engine.connect() as connection:
        transaction = connection.begin()
        _persist(connection, order, suffix)
        _admit(connection, order, suffix)
        transaction.commit()
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE domain_events SET canonical_event = jsonb_set("
                "canonical_event::jsonb, '{aggregate_version}', '9'::jsonb)::json "
                "WHERE aggregate_id = :intent_id AND aggregate_type = 'broker_correlation' "
                "AND aggregate_version = 1"
            ),
            {"intent_id": order.intent_id},
        )
    with engine.connect() as later:
        transaction = later.begin()
        with pytest.raises(LedgerConflict):
            reconcile_correlation(later, order.intent_id)
        with pytest.raises(LedgerConflict):
            campaign_admission_count(
                later, environment=ENV, account_namespace=ACCOUNT, campaign=CAMPAIGN
            )
        transaction.rollback()


@live
def test_unknown_and_stale_inventory_are_not_fresh(database) -> None:
    engine, created = database
    suffix = uuid4().hex[:16]
    order = _intent("m4b" + suffix)
    created.append(order.intent_id)
    with engine.connect() as connection:
        transaction = connection.begin()
        _persist(connection, order, suffix)
        _admit(connection, order, suffix)
        absent = inventory_readiness(connection, order.intent_id)
        note_inventory(connection, order.intent_id, InventoryState.STALE, event_id="et" + suffix)
        stale = inventory_readiness(connection, order.intent_id)
        note_inventory(connection, order.intent_id, InventoryState.OPEN, event_id="eo" + suffix)
        opened = inventory_readiness(connection, order.intent_id)
        note_inventory(connection, order.intent_id, InventoryState.UNKNOWN, event_id="en" + suffix)
        unknown = inventory_readiness(connection, order.intent_id)
        transaction.commit()
    assert absent.known is False
    assert stale.known is False and stale.fresh is False
    assert opened.known is True and opened.fresh is False and opened.dispatch_eligible is False
    assert unknown.known is False and unknown.fresh is False
    with engine.connect() as later:
        transaction = later.begin()
        restored = inventory_readiness(later, order.intent_id)
        transaction.rollback()
    assert restored.known is False
    assert restored.fresh is False
    assert restored.dispatch_eligible is False


@live
def test_reused_event_id_does_not_leave_a_partial_admission(database) -> None:
    engine, created = database
    first_suffix = uuid4().hex[:16]
    second_suffix = uuid4().hex[:16]
    first = _intent("m4b" + first_suffix)
    second = _intent("m4b" + second_suffix)
    created.extend([first.intent_id, second.intent_id])
    with engine.connect() as connection:
        transaction = connection.begin()
        _persist(connection, first, first_suffix)
        _admit(connection, first, first_suffix)
        transaction.commit()
    with engine.connect() as connection:
        transaction = connection.begin()
        _persist(connection, second, second_suffix)
        with pytest.raises(LedgerConflict):
            admit_correlation(
                connection,
                second,
                environment=ENV,
                account_namespace=ACCOUNT,
                campaign=CAMPAIGN,
                event_id="ea" + first_suffix,
            )
        transaction.rollback()
    with engine.connect() as later:
        transaction = later.begin()
        assert reconcile_correlation(later, second.intent_id) is None
        assert reconcile_correlation(later, first.intent_id) is not None
        transaction.rollback()


@live
def test_live_mode_is_rejected_before_a_correlation_write(database) -> None:
    engine, created = database
    suffix = uuid4().hex[:16]
    order = _intent("m4b" + suffix, ExecutionMode.LIVE)
    created.append(order.intent_id)
    with engine.connect() as connection:
        transaction = connection.begin()
        with pytest.raises(LedgerRejected):
            _admit(connection, order, suffix)
        transaction.rollback()
    with engine.connect() as later:
        transaction = later.begin()
        assert reconcile_correlation(later, order.intent_id) is None
        transaction.rollback()


def _broker(suffix: str) -> str:
    return "lane2" + suffix


@live
def test_broker_identity_survives_restart_and_conflicts_across_campaigns(database) -> None:
    engine, created = database
    first_suffix = uuid4().hex[:16]
    second_suffix = uuid4().hex[:16]
    third_suffix = uuid4().hex[:16]
    first = _intent("m4b" + first_suffix)
    second = _intent("m4b" + second_suffix)
    third = _intent("m4b" + third_suffix)
    created.extend([first.intent_id, second.intent_id, third.intent_id])
    broker_id = _broker(first_suffix)
    with engine.connect() as connection:
        transaction = connection.begin()
        _persist(connection, first, first_suffix)
        stored = admit_correlation(
            connection,
            first,
            environment=ENV,
            account_namespace=ACCOUNT,
            campaign=CAMPAIGN,
            event_id="ea" + first_suffix,
            broker_client_order_id=broker_id,
            provider_namespace="broker_a",
        )
        transaction.commit()
    assert stored.binding_sufficiency == BINDING_COMPLETE
    assert stored.broker_client_order_id == broker_id
    with engine.connect() as later:
        transaction = later.begin()
        restored = reconcile_correlation(later, first.intent_id)
        transaction.rollback()
    assert restored is not None
    assert restored.broker_client_order_id == broker_id
    assert restored.client_order_identity == stored.client_order_identity
    with engine.connect() as connection:
        transaction = connection.begin()
        _persist(connection, second, second_suffix)
        with pytest.raises(LedgerConflict):
            admit_correlation(
                connection,
                second,
                environment=ENV,
                account_namespace=ACCOUNT,
                campaign="campaign_b",
                event_id="ea" + second_suffix,
                broker_client_order_id=broker_id,
                provider_namespace="broker_a",
            )
        transaction.rollback()
    with engine.connect() as connection:
        transaction = connection.begin()
        _persist(connection, third, third_suffix)
        isolated = admit_correlation(
            connection,
            third,
            environment=ENV,
            account_namespace="acct_b",
            campaign=CAMPAIGN,
            event_id="ea" + third_suffix,
            broker_client_order_id=broker_id,
            provider_namespace="broker_a",
        )
        transaction.commit()
    assert isolated.broker_client_order_id == broker_id
    assert isolated.account_namespace == "acct_b"


@live
def test_provider_outcome_and_attempt_boundary_survive_a_new_connection(database) -> None:
    engine, created = database
    suffix = uuid4().hex[:16]
    order = _intent("m4b" + suffix)
    created.append(order.intent_id)
    with engine.connect() as connection:
        transaction = connection.begin()
        _persist(connection, order, suffix)
        admitted = admit_correlation(
            connection,
            order,
            environment=ENV,
            account_namespace=ACCOUNT,
            campaign=CAMPAIGN,
            event_id="ea" + suffix,
            broker_client_order_id=_broker(suffix),
            provider_namespace="broker_a",
        )
        advance_correlation(
            connection,
            admitted.intent_id,
            RecoveryState.ELIGIBLE_UNCLAIMED,
            event_id="el" + suffix,
        )
        claimed = claim_exclusive_attempt(connection, admitted.intent_id, event_id="cl" + suffix)
        attempted = record_submission_attempted(
            connection, admitted.intent_id, event_id="at" + suffix
        )
        transaction.commit()
    assert claimed.exclusive_attempt == "ACQUIRED"
    assert attempted.restart_class == RestartClass.RECONCILE_BEFORE_ANY_SEND.value
    with engine.connect() as later:
        transaction = later.begin()
        restored = reconcile_correlation(later, order.intent_id)
        with pytest.raises(LedgerConflict):
            claim_exclusive_attempt(later, order.intent_id, event_id="nw" + suffix)
        unknown = record_provider_outcome(
            later,
            order.intent_id,
            broker_order_id="ord" + suffix,
            broker_status="submission_unknown",
            filled_qty="0",
            acknowledgement=ACK_AMBIGUOUS,
            event_id="un" + suffix,
        )
        transaction.commit()
    assert restored is not None
    assert restored.recovery_state == RecoveryState.SUBMISSION_ATTEMPTED.value
    assert restored.exclusive_attempt == EXCLUSIVE_NOT_FRESH
    assert unknown.recovery_state == RecoveryState.SUBMISSION_UNKNOWN.value
    assert unknown.authorizes_submission is False
    with engine.connect() as fresh:
        transaction = fresh.begin()
        durable = reconcile_correlation(fresh, order.intent_id)
        acknowledged = record_provider_outcome(
            fresh,
            order.intent_id,
            broker_order_id="ord" + suffix,
            broker_status="filled",
            filled_qty="1",
            acknowledgement=ACK_ACKNOWLEDGED,
            event_id="ok" + suffix,
        )
        with pytest.raises(LedgerConflict):
            record_provider_outcome(
                fresh,
                order.intent_id,
                broker_order_id="other" + suffix,
                broker_status="filled",
                filled_qty="1",
                acknowledgement=ACK_ACKNOWLEDGED,
                event_id="bad" + suffix,
            )
        transaction.commit()
    assert durable is not None
    assert durable.broker_order_id == "ord" + suffix
    assert acknowledged.filled_qty == "1"
    assert acknowledged.may_resubmit is False


@live
def test_repeatable_read_fails_closed_and_read_committed_can_count_then_admit(database) -> None:
    engine, created = database
    suffix = uuid4().hex[:16]
    order = _intent("m4b" + suffix)
    created.append(order.intent_id)
    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
        with connection.begin():
            _persist(connection, order, suffix)
            with pytest.raises(LedgerRejected):
                admit_correlation(
                    connection,
                    order,
                    environment=ENV,
                    account_namespace=ACCOUNT,
                    campaign=CAMPAIGN,
                    event_id="ea" + suffix,
                    broker_client_order_id=_broker(suffix),
                    provider_namespace="broker_a",
                )
    with engine.connect() as connection:
        transaction = connection.begin()
        _persist(connection, order, suffix)
        observed = campaign_admission_count(
            connection, environment=ENV, account_namespace=ACCOUNT, campaign=CAMPAIGN
        )
        stored = admit_correlation(
            connection,
            order,
            environment=ENV,
            account_namespace=ACCOUNT,
            campaign=CAMPAIGN,
            event_id="ea" + suffix,
            broker_client_order_id=_broker(suffix),
            provider_namespace="broker_a",
        )
        counted = campaign_admission_count(
            connection, environment=ENV, account_namespace=ACCOUNT, campaign=CAMPAIGN
        )
        transaction.commit()
    assert stored.inserted is True
    assert counted == observed + 1
