"""Caller-owned persistence for events, idempotency, and the outbox.

This module does not commit or roll back the caller's transaction, retry a
write, open a socket, or dispatch an order. ``None`` from an append means
the statement inserted a row inside the still-open transaction.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import psycopg
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError

from swingtrade.domain import ExecutionMode, OrderIntent, utc_instant
from swingtrade.idempotency import (
    IdempotencyConflict,
    IdempotencyRecord,
    canonical_json,
    idempotency_key,
    input_digest,
)
from swingtrade.persistence import (
    DomainEventRow,
    DurableObservationError,
    IdempotencyRow,
    IntentIdentityConflict,
    NonCanonicalIntentKey,
    OrderIntentRow,
    OutboxRow,
    PersistedIntent,
    _stored_dispatch_key,
    canonical_dry_run_observation,
    canonical_economic_intent,
    canonical_intent,
    materialize_dry_run_observation,
)
from swingtrade.state_machine import (
    IntentState,
    OrderIntentStateMachine,
    TransitionConflict,
    TransitionEvidence,
)

_KEY = re.compile(r"^v1:[a-z0-9_]+:[a-z0-9_]+:[0-9a-f]{64}$")
_DIGEST = re.compile(r"^[0-9a-f]{64}$")
_AGGREGATE_TYPE = "order_intent"
_CREATED_EVENT = "order_intent.created.v1"
_DISPATCHED = "order_intent.dispatched.v1"
_PERSISTED_STATES = {
    IntentState.CREATED,
    IntentState.VALIDATED,
    IntentState.DISPATCH_PENDING,
    IntentState.BLOCKED,
    IntentState.CANCELLED_BEFORE_DISPATCH,
    IntentState.OPERATOR_REVIEW,
}
_OUTBOX_TRANSITIONS = {
    IntentState.CREATED: {
        IntentState.VALIDATED,
        IntentState.BLOCKED,
        IntentState.CANCELLED_BEFORE_DISPATCH,
        IntentState.OPERATOR_REVIEW,
    },
    IntentState.VALIDATED: {
        IntentState.DISPATCH_PENDING,
        IntentState.CANCELLED_BEFORE_DISPATCH,
        IntentState.OPERATOR_REVIEW,
    },
    IntentState.DISPATCH_PENDING: {IntentState.OPERATOR_REVIEW},
}


class LedgerRejected(Exception):
    """The value is not a canonical ledger record. No SQL was required."""

    def __init__(self) -> None:
        super().__init__("LEDGER_REJECTED")


class LedgerConflict(Exception):
    """A durable identity already holds different content."""

    def __init__(self) -> None:
        super().__init__("LEDGER_CONFLICT")


class LedgerUnavailable(Exception):
    """The storage outcome is unknown. The message is a stable code."""

    def __init__(self) -> None:
        super().__init__("LEDGER_UNAVAILABLE")


@dataclass(frozen=True)
class DryRunPersistence:
    """One reconciled DRY_RUN intent, event, idempotency row, and outbox row."""

    intent_id: str
    idempotency_key: str
    event_id: str
    outbox_state: str
    inserted: bool


def append_order_event(
    connection: object, evidence: TransitionEvidence
) -> TransitionEvidence | None:
    """Insert one order-intent event. An identical event replays."""

    projected = _project_event(evidence)
    _require_transaction(connection)
    try:
        inserted = _savepoint_insert(
            connection,
            insert(DomainEventRow)
            .values(
                event_id=evidence.event_id,
                aggregate_type=_AGGREGATE_TYPE,
                aggregate_id=evidence.aggregate_id,
                aggregate_version=evidence.aggregate_version,
                canonical_event=projected,
            )
            .on_conflict_do_nothing()
            .returning(DomainEventRow.event_id),
        )
        if inserted:
            return None
        existing = _select_event(connection, evidence)
        if existing is None:
            raise LedgerUnavailable()
        if canonical_json(existing) != canonical_json(projected):
            raise LedgerConflict()
        return evidence
    except (LedgerConflict, LedgerUnavailable, LedgerRejected):
        raise
    except (psycopg.Error, SQLAlchemyError):
        unavailable = True
    else:
        unavailable = False
    if unavailable:
        raise LedgerUnavailable()
    raise LedgerUnavailable()


def load_order_events(connection: object, aggregate_id: str) -> tuple[TransitionEvidence, ...]:
    """Return the committed order-intent stream in version order."""

    if type(aggregate_id) is not str or aggregate_id == "":
        raise LedgerRejected()
    try:
        rows = _execute(
            connection,
            select(DomainEventRow)
            .where(
                DomainEventRow.aggregate_type == _AGGREGATE_TYPE,
                DomainEventRow.aggregate_id == aggregate_id,
            )
            .order_by(DomainEventRow.aggregate_version),
        ).all()
    except (psycopg.Error, SQLAlchemyError):
        unavailable = True
    else:
        unavailable = False
    if unavailable:
        raise LedgerUnavailable()
    return tuple(_evidence_from_row(row) for row in rows)


def replay_order_intent(connection: object, aggregate_id: str) -> OrderIntentStateMachine:
    """Apply the stored stream. The same events always reach the same state."""

    machine = OrderIntentStateMachine(aggregate_id)
    for evidence in load_order_events(connection, aggregate_id):
        try:
            machine.apply(evidence)
        except TransitionConflict:
            conflict = True
        else:
            conflict = False
        if conflict:
            raise LedgerConflict()
    return machine


def remember_idempotency(
    connection: object,
    key: str,
    business_input: object,
    result: Mapping[str, Any],
) -> IdempotencyRecord[dict[str, Any]] | None:
    """Insert one canonical result. The same digest replays; a different one conflicts."""

    digest = _digest_for(key, business_input, result)
    _require_transaction(connection)
    stored_result = dict(result)
    try:
        inserted = _savepoint_insert(
            connection,
            insert(IdempotencyRow)
            .values(key=key, input_digest=digest, canonical_result=stored_result)
            .on_conflict_do_nothing()
            .returning(IdempotencyRow.key),
        )
        if inserted:
            return None
        existing = _one_mapping(connection, select(IdempotencyRow).where(IdempotencyRow.key == key))
        if existing is None:
            raise LedgerUnavailable()
        if existing["input_digest"] != digest or canonical_json(
            existing["canonical_result"]
        ) != canonical_json(stored_result):
            raise IdempotencyConflict("idempotency key reused with different input")
        return IdempotencyRecord(digest, dict(existing["canonical_result"]))
    except (IdempotencyConflict, LedgerUnavailable, LedgerRejected):
        raise
    except (psycopg.Error, SQLAlchemyError):
        unavailable = True
    else:
        unavailable = False
    if unavailable:
        raise LedgerUnavailable()
    raise LedgerUnavailable()


def enqueue_outbox(connection: object, intent_id: str, idempotency_key: str) -> str | None:
    """Insert the CREATED outbox row. An identical row replays."""

    _outbox_identity(intent_id, idempotency_key)
    _require_transaction(connection)
    try:
        inserted = _savepoint_insert(
            connection,
            insert(OutboxRow)
            .values(
                intent_id=intent_id,
                idempotency_key=idempotency_key,
                state=IntentState.CREATED.value,
            )
            .on_conflict_do_nothing()
            .returning(OutboxRow.intent_id),
        )
        existing = _outbox_row(connection, intent_id, idempotency_key)
        if inserted:
            if existing is None:
                raise LedgerUnavailable()
            return None
        if existing is None or existing["state"] != IntentState.CREATED.value:
            raise LedgerConflict()
        return IntentState.CREATED.value
    except (LedgerConflict, LedgerUnavailable, LedgerRejected):
        raise
    except (psycopg.Error, SQLAlchemyError):
        unavailable = True
    else:
        unavailable = False
    if unavailable:
        raise LedgerUnavailable()
    raise LedgerUnavailable()


def transition_outbox(
    connection: object, intent_id: str, idempotency_key: str, next_state: IntentState
) -> str:
    """Move one outbox row along the pre-dispatch state machine."""

    _outbox_identity(intent_id, idempotency_key)
    if next_state is IntentState.DISPATCHED or next_state not in _PERSISTED_STATES:
        raise LedgerRejected()
    _require_transaction(connection)
    try:
        current = _outbox_row(connection, intent_id, idempotency_key)
        if current is None:
            raise LedgerConflict()
        current_state = IntentState(current["state"])
        if current_state is next_state:
            return next_state.value
        if next_state not in _OUTBOX_TRANSITIONS.get(current_state, set()):
            raise LedgerConflict()
        updated = _execute(
            connection,
            update(OutboxRow)
            .where(
                OutboxRow.intent_id == intent_id,
                OutboxRow.idempotency_key == idempotency_key,
                OutboxRow.state == current_state.value,
            )
            .values(state=next_state.value)
            .returning(OutboxRow.state),
        ).first()
        if updated is not None:
            return next_state.value
        raced = _outbox_row(connection, intent_id, idempotency_key)
        if raced is not None and raced["state"] == next_state.value:
            return next_state.value
        raise LedgerConflict()
    except (LedgerConflict, LedgerRejected):
        raise
    except (psycopg.Error, SQLAlchemyError, ValueError):
        unavailable = True
    else:
        unavailable = False
    if unavailable:
        raise LedgerUnavailable()
    raise LedgerUnavailable()


def record_dry_run_intent(
    connection: object,
    intent: OrderIntent,
    effective_at: datetime,
    *,
    event_id: str,
    correlation_id: str,
    reason_code: str = "recorded",
) -> DryRunPersistence:
    """Write the intent, created event, idempotency row, and outbox row together."""

    if type(intent) is not OrderIntent or intent.mode is not ExecutionMode.DRY_RUN:
        raise LedgerRejected()
    evidence = TransitionEvidence(
        event_id=event_id,
        event_type=_CREATED_EVENT,
        aggregate_id=intent.intent_id,
        aggregate_version=1,
        prior_state=IntentState.NONE,
        next_state=IntentState.CREATED,
        reason_code=reason_code,
        initiating_event_id=event_id,
        causation_id=event_id,
        correlation_id=correlation_id,
        effective_at=effective_at,
        recorded_at=effective_at,
    )
    _require_transaction(connection)
    savepoint = _begin_savepoint(connection)
    inserted_intent = False
    event_result: TransitionEvidence | None = None
    domain_error: Exception | None = None
    unexpected: Exception | None = None
    unavailable = False
    completed = False
    try:
        inserted_intent = _write_intent(connection, intent, effective_at)
        event_result = append_order_event(connection, evidence)
        economic = canonical_economic_intent(intent)
        remember_idempotency(connection, intent.idempotency_key, economic, canonical_intent(intent))
        enqueue_outbox(connection, intent.intent_id, intent.idempotency_key)
        savepoint.commit()
        completed = True
    except (
        IntentIdentityConflict,
        NonCanonicalIntentKey,
        DurableObservationError,
        LedgerConflict,
        LedgerRejected,
        IdempotencyConflict,
    ) as error:
        domain_error = error
        unavailable = _rollback_failed(savepoint)
    except (psycopg.Error, SQLAlchemyError):
        unavailable = True
        _rollback_failed(savepoint)
    except Exception as error:
        unexpected = error
        unavailable = _rollback_failed(savepoint)
    if unavailable:
        raise LedgerUnavailable()
    if domain_error is not None:
        raise domain_error
    if unexpected is not None:
        raise unexpected
    if not completed:
        raise LedgerUnavailable()
    return DryRunPersistence(
        intent_id=intent.intent_id,
        idempotency_key=intent.idempotency_key,
        event_id=event_id,
        outbox_state=IntentState.CREATED.value,
        inserted=inserted_intent and event_result is None,
    )


def load_idempotency(connection: object, key: str) -> IdempotencyRecord[dict[str, Any]] | None:
    """Read one stored result. This does not insert or retry a write."""

    if type(key) is not str or _KEY.fullmatch(key) is None:
        raise LedgerRejected()
    try:
        existing = _one_mapping(connection, select(IdempotencyRow).where(IdempotencyRow.key == key))
    except (psycopg.Error, SQLAlchemyError):
        unavailable = True
    else:
        unavailable = False
    if unavailable:
        raise LedgerUnavailable()
    if existing is None:
        return None
    digest = existing["input_digest"]
    result = existing["canonical_result"]
    if type(digest) is not str or _DIGEST.fullmatch(digest) is None or not isinstance(result, dict):
        raise LedgerUnavailable()
    return IdempotencyRecord(digest, dict(result))


def load_outbox_state(connection: object, intent_id: str) -> str | None:
    """Read one outbox state. A missing row is absent, not an unknown commit."""

    if type(intent_id) is not str or intent_id == "":
        raise LedgerRejected()
    try:
        existing = _one_mapping(
            connection, select(OutboxRow).where(OutboxRow.intent_id == intent_id)
        )
    except (psycopg.Error, SQLAlchemyError):
        unavailable = True
    else:
        unavailable = False
    if unavailable:
        raise LedgerUnavailable()
    if existing is None:
        return None
    state = existing["state"]
    if type(state) is not str or state not in {item.value for item in _PERSISTED_STATES}:
        raise LedgerUnavailable()
    return state


def load_order_unit(connection: object, intent_id: str) -> DryRunPersistence | None:
    """Reconcile the four stored rows. None means all four are absent."""

    if type(intent_id) is not str or intent_id == "":
        raise LedgerRejected()
    try:
        intent_row = _one_mapping(
            connection, select(OrderIntentRow).where(OrderIntentRow.intent_id == intent_id)
        )
        outbox = _one_mapping(connection, select(OutboxRow).where(OutboxRow.intent_id == intent_id))
    except (psycopg.Error, SQLAlchemyError):
        unavailable = True
    else:
        unavailable = False
    if unavailable:
        raise LedgerUnavailable()
    events = load_order_events(connection, intent_id)
    if intent_row is None and outbox is None and not events:
        return None
    if intent_row is None or outbox is None or not events:
        raise LedgerConflict()
    key = intent_row["idempotency_key"]
    if type(key) is not str or _KEY.fullmatch(key) is None or outbox["idempotency_key"] != key:
        raise LedgerConflict()
    stored = load_idempotency(connection, key)
    payload = intent_row["canonical_intent"]
    if (
        stored is None
        or not isinstance(payload, dict)
        or canonical_json(stored.result) != canonical_json(payload)
        or intent_row["input_digest"] != input_digest(payload)
        or payload.get("mode") != ExecutionMode.DRY_RUN.value
        or events[0].aggregate_version != 1
        or events[0].event_type != _CREATED_EVENT
    ):
        raise LedgerConflict()
    replay_order_intent(connection, intent_id)
    return DryRunPersistence(
        intent_id=intent_id,
        idempotency_key=key,
        event_id=events[0].event_id,
        outbox_state=str(outbox["state"]),
        inserted=False,
    )


def _write_intent(connection: object, intent: OrderIntent, effective_at: datetime) -> bool:
    economic = canonical_economic_intent(intent)
    expected_key = idempotency_key("dispatch", intent.intent_id, economic)
    if intent.idempotency_key != expected_key:
        raise NonCanonicalIntentKey("supplied intent key does not match canonical dispatch input")
    payload = canonical_intent(intent)
    digest = input_digest(payload)
    observation = canonical_dry_run_observation(intent, effective_at)
    inserted = _savepoint_insert(
        connection,
        insert(OrderIntentRow)
        .values(
            idempotency_key=intent.idempotency_key,
            intent_id=intent.intent_id,
            input_digest=digest,
            canonical_intent=payload,
            canonical_observation=observation,
        )
        .on_conflict_do_nothing()
        .returning(OrderIntentRow.idempotency_key),
    )
    row = _one_mapping(
        connection,
        select(OrderIntentRow).where(OrderIntentRow.idempotency_key == intent.idempotency_key),
    )
    if row is None:
        row = _one_mapping(
            connection,
            select(OrderIntentRow).where(OrderIntentRow.intent_id == intent.intent_id),
        )
    if row is None:
        raise LedgerUnavailable()
    persisted = PersistedIntent(
        row["idempotency_key"],
        row["intent_id"],
        row["input_digest"],
        row["canonical_intent"],
        row["canonical_observation"],
    )
    stored_key = _stored_dispatch_key(persisted.canonical_intent)
    if (
        persisted.idempotency_key != stored_key
        or persisted.canonical_intent.get("idempotency_key") != stored_key
    ):
        raise NonCanonicalIntentKey("durable intent row contains a noncanonical dispatch key")
    if not isinstance(persisted.canonical_observation, dict):
        raise DurableObservationError("durable intent row lacks a canonical DRY_RUN observation")
    materialize_dry_run_observation(persisted)
    if (
        persisted.idempotency_key,
        persisted.intent_id,
        persisted.input_digest,
        persisted.canonical_intent,
    ) != (intent.idempotency_key, intent.intent_id, digest, payload):
        raise IntentIdentityConflict(
            "idempotency key or intent id reused with different canonical intent"
        )
    return inserted


def _project_event(evidence: TransitionEvidence) -> dict[str, Any]:
    if (
        evidence.event_type == _DISPATCHED
        or evidence.next_state is IntentState.DISPATCHED
        or evidence.prior_state is IntentState.DISPATCHED
    ):
        raise LedgerRejected()
    if evidence.event_type == "":
        raise LedgerRejected()
    return {
        "aggregate_id": evidence.aggregate_id,
        "aggregate_type": _AGGREGATE_TYPE,
        "aggregate_version": evidence.aggregate_version,
        "causation_id": evidence.causation_id,
        "correlation_id": evidence.correlation_id,
        "effective_at": _instant(evidence.effective_at),
        "event_id": evidence.event_id,
        "event_type": evidence.event_type,
        "initiating_event_id": evidence.initiating_event_id,
        "next_state": evidence.next_state.value,
        "prior_state": evidence.prior_state.value,
        "reason_code": evidence.reason_code,
        "recorded_at": _instant(evidence.recorded_at),
    }


def _instant(value: datetime) -> str:
    utc_instant(value)
    return value.isoformat(timespec="microseconds").replace("+00:00", "Z")


def _evidence_from_row(row: object) -> TransitionEvidence:
    mapping = getattr(row, "_mapping", None)
    if not isinstance(mapping, Mapping):
        raise LedgerUnavailable()
    payload = mapping["canonical_event"]
    if not isinstance(payload, dict):
        raise LedgerUnavailable()
    try:
        evidence = TransitionEvidence(
            event_id=payload["event_id"],
            event_type=payload["event_type"],
            aggregate_id=payload["aggregate_id"],
            aggregate_version=payload["aggregate_version"],
            prior_state=IntentState(payload["prior_state"]),
            next_state=IntentState(payload["next_state"]),
            reason_code=payload["reason_code"],
            initiating_event_id=payload["initiating_event_id"],
            causation_id=payload["causation_id"],
            correlation_id=payload["correlation_id"],
            effective_at=_parse_instant(payload["effective_at"]),
            recorded_at=_parse_instant(payload["recorded_at"]),
        )
    except (KeyError, TypeError, ValueError, TransitionConflict):
        unavailable = True
    else:
        unavailable = False
    if unavailable:
        raise LedgerUnavailable()
    if canonical_json(_project_event(evidence)) != canonical_json(payload):
        raise LedgerConflict()
    if mapping["event_id"] != evidence.event_id:
        raise LedgerConflict()
    if mapping["aggregate_version"] != evidence.aggregate_version:
        raise LedgerConflict()
    return evidence


def _parse_instant(value: object) -> datetime:
    if type(value) is not str:
        raise LedgerUnavailable()
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _select_event(connection: object, evidence: TransitionEvidence) -> dict[str, Any] | None:
    by_id = _one_mapping(
        connection, select(DomainEventRow).where(DomainEventRow.event_id == evidence.event_id)
    )
    if by_id is not None:
        payload = by_id["canonical_event"]
        if not isinstance(payload, dict):
            raise LedgerUnavailable()
        return payload
    by_version = _one_mapping(
        connection,
        select(DomainEventRow).where(
            DomainEventRow.aggregate_type == _AGGREGATE_TYPE,
            DomainEventRow.aggregate_id == evidence.aggregate_id,
            DomainEventRow.aggregate_version == evidence.aggregate_version,
        ),
    )
    if by_version is None:
        return None
    payload = by_version["canonical_event"]
    if not isinstance(payload, dict):
        raise LedgerUnavailable()
    return payload


def _digest_for(key: object, business_input: object, result: object) -> str:
    digest = input_digest(business_input)
    if (
        type(key) is not str
        or _KEY.fullmatch(key) is None
        or _DIGEST.fullmatch(digest) is None
        or not isinstance(result, Mapping)
    ):
        raise LedgerRejected()
    return digest


def _outbox_identity(intent_id: object, idempotency_key: object) -> None:
    if (
        type(intent_id) is not str
        or intent_id == ""
        or type(idempotency_key) is not str
        or _KEY.fullmatch(idempotency_key) is None
    ):
        raise LedgerRejected()


def _outbox_row(connection: object, intent_id: str, idempotency_key: str) -> dict[str, Any] | None:
    by_intent = _one_mapping(connection, select(OutboxRow).where(OutboxRow.intent_id == intent_id))
    by_key = _one_mapping(
        connection, select(OutboxRow).where(OutboxRow.idempotency_key == idempotency_key)
    )
    if by_intent is None and by_key is None:
        return None
    if by_intent is None or by_key is None or by_intent["intent_id"] != by_key["intent_id"]:
        raise LedgerConflict()
    return by_intent


def _require_transaction(connection: Any) -> None:
    in_transaction = getattr(connection, "in_transaction", None)
    if not callable(in_transaction):
        raise LedgerUnavailable()
    try:
        active = in_transaction()
    except (psycopg.Error, SQLAlchemyError):
        unavailable = True
    else:
        unavailable = False
    if unavailable:
        raise LedgerUnavailable()
    if active is not True:
        raise LedgerRejected()


def _rollback_failed(savepoint: object) -> bool:
    rollback = getattr(savepoint, "rollback", None)
    if not callable(rollback):
        return True
    try:
        rollback()
    except (psycopg.Error, SQLAlchemyError):
        return True
    return False


def _begin_savepoint(connection: Any) -> Any:
    begin_nested = getattr(connection, "begin_nested", None)
    if not callable(begin_nested):
        raise LedgerUnavailable()
    try:
        savepoint = begin_nested()
    except (psycopg.Error, SQLAlchemyError):
        unavailable = True
    else:
        unavailable = False
    if unavailable:
        raise LedgerUnavailable()
    return savepoint


def _savepoint_insert(connection: object, statement: object) -> bool:
    savepoint = _begin_savepoint(connection)
    try:
        inserted = _execute(connection, statement).first() is not None
        savepoint.commit()
        return inserted
    except (psycopg.Error, SQLAlchemyError):
        savepoint.rollback()
        raise
    except Exception:
        savepoint.rollback()
        raise


def _execute(connection: Any, statement: object) -> Any:
    execute = getattr(connection, "execute", None)
    if not callable(execute):
        raise LedgerUnavailable()
    return execute(statement)


def _one_mapping(connection: object, statement: object) -> dict[str, Any] | None:
    row = _execute(connection, statement).one_or_none()
    if row is None:
        return None
    mapping = getattr(row, "_mapping", None)
    if not isinstance(mapping, Mapping):
        raise LedgerUnavailable()
    return dict(mapping)
