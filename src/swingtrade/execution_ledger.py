"""Admit one canonical OrderIntent and its outbox row in the caller's transaction.

The caller owns ``begin``, ``commit``, ``rollback``, and ``close``. This adapter
never opens an engine and never commits. A driver failure becomes
``DATABASE_UNAVAILABLE`` with no chained exception, so the caller cannot tell
whether the transaction landed and must not dispatch.

``DRY_RUN_ADMITTED`` records only that the pair was admitted. It is not a lease,
a submission claim, a broker order id, a fill, or a recovery checkpoint.
``outbox_items`` has no columns for those facts. Adding them would be a new
revision, and this module does not execute or author one.

Importing this module does not contact a database. ``REAL_POSTGRESQL_EXECUTION``
stays ``NOT_RUN``. A fake connection is not durability evidence.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any

import psycopg
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError

from swingtrade.domain import ExecutionMode, OrderIntent
from swingtrade.idempotency import input_digest
from swingtrade.persistence import (
    DurableObservationError,
    IntentIdentityConflict,
    IntentRepositoryUnavailable,
    NonCanonicalIntentKey,
    OrderIntentRow,
    OutboxRow,
    PersistedIntent,
    _stored_dispatch_key,
    canonical_dispatch_key,
    canonical_dry_run_observation,
    canonical_intent,
    materialize_dry_run_observation,
)

REAL_POSTGRESQL_EXECUTION = "NOT_RUN"
DRY_RUN_OUTBOX_STATE = "DRY_RUN_ADMITTED"
UNIMPLEMENTED_OUTBOX_DEPENDENCIES = (
    "lease_owner",
    "lease_expires_at",
    "submission_claim",
    "broker_order_id",
    "fill_quantity",
    "recovery_checkpoint",
)


class AdmissionOutcome(StrEnum):
    ADMITTED = "ADMITTED"
    REPLAY = "REPLAY"


class DryRunRequired(RuntimeError):
    """Admission accepts only the DRY_RUN execution mode."""

    def __init__(self) -> None:
        super().__init__("DRY_RUN_REQUIRED")


class OutboxAssociationRejected(RuntimeError):
    """The stored outbox row does not belong to the canonical intent."""

    def __init__(self) -> None:
        super().__init__("OUTBOX_ASSOCIATION_REJECTED")


@dataclass(frozen=True)
class AdmittedIntent:
    outcome: AdmissionOutcome
    intent: PersistedIntent
    outbox_state: str


class PostgresIntentOutboxAdmission:
    """Insert or replay an intent and its outbox row on one open connection."""

    def __init__(self, connection: object) -> None:
        self._connection = connection

    def admit(self, intent: OrderIntent, *, effective_at: datetime) -> AdmittedIntent:
        _require_canonical(intent)
        try:
            admitted = self._admit(intent, effective_at)
        except (
            IntentIdentityConflict,
            NonCanonicalIntentKey,
            DurableObservationError,
            OutboxAssociationRejected,
        ):
            raise
        except (psycopg.Error, SQLAlchemyError):
            admitted = None
            rejected = True
        else:
            rejected = False
        if rejected or admitted is None:
            raise IntentRepositoryUnavailable("DATABASE_UNAVAILABLE")
        return admitted

    def _admit(self, intent: OrderIntent, effective_at: datetime) -> AdmittedIntent:
        payload = canonical_intent(intent)
        digest = input_digest(payload)
        observation = canonical_dry_run_observation(intent, effective_at)
        values = {
            "idempotency_key": intent.idempotency_key,
            "intent_id": intent.intent_id,
            "input_digest": digest,
            "canonical_intent": payload,
            "canonical_observation": observation,
        }
        inserted = insert(OrderIntentRow).values(**values).on_conflict_do_nothing()
        intent_write = _execute(
            self._connection,
            inserted.returning(OrderIntentRow.idempotency_key),
        )
        intent_inserted = _first(intent_write) is not None
        stored = self._load_intent(intent)
        persisted = _persisted_intent(stored)
        _require_stored_intent(persisted, intent, digest, payload)
        outbox_write = _execute(
            self._connection,
            insert(OutboxRow)
            .values(
                intent_id=persisted.intent_id,
                idempotency_key=persisted.idempotency_key,
                state=DRY_RUN_OUTBOX_STATE,
            )
            .on_conflict_do_nothing()
            .returning(OutboxRow.intent_id),
        )
        outbox_inserted = _first(outbox_write) is not None
        state = _require_outbox(self._load_outbox(persisted), persisted)
        outcome = (
            AdmissionOutcome.ADMITTED
            if intent_inserted or outbox_inserted
            else AdmissionOutcome.REPLAY
        )
        return AdmittedIntent(outcome, persisted, state)

    def _load_intent(self, intent: OrderIntent) -> object:
        by_key = _execute(
            self._connection,
            select(OrderIntentRow).where(
                OrderIntentRow.idempotency_key == intent.idempotency_key
            ),
        )
        row = _one_or_none(by_key)
        if row is not None:
            return row
        by_id = _execute(
            self._connection,
            select(OrderIntentRow).where(OrderIntentRow.intent_id == intent.intent_id),
        )
        return _one(by_id)

    def _load_outbox(self, persisted: PersistedIntent) -> object:
        by_intent = _execute(
            self._connection,
            select(OutboxRow).where(OutboxRow.intent_id == persisted.intent_id),
        )
        row = _one_or_none(by_intent)
        if row is not None:
            return row
        by_key = _execute(
            self._connection,
            select(OutboxRow).where(OutboxRow.idempotency_key == persisted.idempotency_key),
        )
        found = _one_or_none(by_key)
        if found is None:
            raise OutboxAssociationRejected()
        return found


def _require_canonical(intent: OrderIntent) -> None:
    if type(intent) is not OrderIntent:
        raise NonCanonicalIntentKey("supplied intent is not canonical")
    if intent.mode is not ExecutionMode.DRY_RUN:
        raise DryRunRequired()
    expected = canonical_dispatch_key(intent)
    if intent.idempotency_key != expected:
        raise NonCanonicalIntentKey(
            "supplied intent key does not match canonical dispatch input"
        )


def _require_stored_intent(
    persisted: PersistedIntent,
    intent: OrderIntent,
    digest: str,
    payload: dict[str, Any],
) -> None:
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
    ) != (
        intent.idempotency_key,
        intent.intent_id,
        digest,
        payload,
    ):
        raise IntentIdentityConflict(
            "idempotency key or intent id reused with different canonical intent"
        )


def _persisted_intent(row: object) -> PersistedIntent:
    mapping = getattr(row, "_mapping", None)
    if not isinstance(mapping, Mapping):
        raise NonCanonicalIntentKey("stored canonical intent is not an object")
    try:
        return PersistedIntent(
            mapping["idempotency_key"],
            mapping["intent_id"],
            mapping["input_digest"],
            mapping["canonical_intent"],
            mapping["canonical_observation"],
        )
    except (KeyError, TypeError):
        raise NonCanonicalIntentKey("stored canonical intent is not an object") from None


def _require_outbox(row: object, persisted: PersistedIntent) -> str:
    mapping = getattr(row, "_mapping", None)
    if not isinstance(mapping, Mapping):
        raise OutboxAssociationRejected()
    try:
        intent_id = mapping["intent_id"]
        key = mapping["idempotency_key"]
        state = mapping["state"]
    except KeyError:
        raise OutboxAssociationRejected() from None
    if (
        type(intent_id) is not str
        or type(key) is not str
        or type(state) is not str
        or intent_id != persisted.intent_id
        or key != persisted.idempotency_key
        or state != DRY_RUN_OUTBOX_STATE
    ):
        raise OutboxAssociationRejected()
    return state


def _execute(connection: object, statement: object) -> object:
    execute = getattr(connection, "execute", None)
    if not callable(execute):
        raise IntentRepositoryUnavailable("DATABASE_UNAVAILABLE")
    return execute(statement)


def _first(result: object) -> object:
    first = getattr(result, "first", None)
    if not callable(first):
        raise IntentRepositoryUnavailable("DATABASE_UNAVAILABLE")
    return first()


def _one(result: object) -> object:
    one = getattr(result, "one", None)
    if not callable(one):
        raise IntentRepositoryUnavailable("DATABASE_UNAVAILABLE")
    return one()


def _one_or_none(result: object) -> object:
    one_or_none = getattr(result, "one_or_none", None)
    if not callable(one_or_none):
        raise IntentRepositoryUnavailable("DATABASE_UNAVAILABLE")
    return one_or_none()
