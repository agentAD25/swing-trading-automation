"""Durable broker-correlation records on the existing revision-0004 tables.

The caller owns the connection and the outer transaction. This module does
not commit, roll back that transaction, open a socket, or submit an order.
``inserted is True`` means the rows were written inside the still-open
transaction. A new connection after the caller commits is the durability
proof. ``authorizes_submission`` and ``may_resubmit`` stay false.

Identity is a pure function of the canonical dispatch key, environment,
account namespace, and campaign. The account namespace is a label, not an
account number or credential. LIVE mode is rejected before SQL. Admission
requires the caller's matching ``order_intents`` row. Campaign admission
counting is serialized for the caller's transaction and does not apply a
numeric limit. A stored inventory observation has no freshness timestamp.

Rows use ``idempotency_records`` and ``domain_events``
(``aggregate_type = broker_correlation``). Revision 0004 has no dedicated
broker columns; those two existing tables are sufficient. Real PostgreSQL
execution of this module is ``NOT_RUN`` until a later grant.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from decimal import Decimal
from enum import StrEnum
from typing import Any, Protocol, cast

import psycopg
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError

from swingtrade.domain import DomainValidationError, ExecutionMode, OrderIntent, Side
from swingtrade.execution_ledger import LedgerConflict, LedgerRejected, LedgerUnavailable
from swingtrade.idempotency import canonical_json, idempotency_key, input_digest
from swingtrade.persistence import (
    DomainEventRow,
    IdempotencyRow,
    NonCanonicalIntentKey,
    OrderIntentRow,
    canonical_decimal,
    canonical_dispatch_key,
)

REAL_POSTGRESQL_EXECUTION = "NOT_RUN"
CAMPAIGN_ACCOUNTING = "SERIALIZED_DURABLE_COUNT"
LIMIT_ENFORCEMENT = "CALLER"
ISOLATION_CONTRACT = "READ_COMMITTED"
AUTHORIZES_SUBMISSION = False
AGGREGATE_TYPE = "broker_correlation"
IDENTITY_PREFIX = "coi1"
BINDING_COMPLETE = "COMPLETE"
BINDING_LEGACY = "LEGACY_INSUFFICIENT"
EXCLUSIVE_NONE = "NONE"
EXCLUSIVE_ACQUIRED = "ACQUIRED"
EXCLUSIVE_REPLAY = "REPLAY"
EXCLUSIVE_NOT_FRESH = "NOT_FRESH"
ACK_NONE = "NONE"
ACK_AMBIGUOUS = "AMBIGUOUS"
ACK_ACKNOWLEDGED = "ACKNOWLEDGED"
ACK_REJECTED = "REJECTED"
_TOKEN = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
_DIGEST = re.compile(r"^[0-9a-f]{64}$")
_BROKER_CLIENT = re.compile(r"^lane2[A-Za-z0-9_-]{1,100}$")
_PROVIDER_ORDER = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_AMBIGUOUS = frozenset({"sim", "live", "live_shadow", "paper", "production"})
_ACK = frozenset({ACK_NONE, ACK_AMBIGUOUS, ACK_ACKNOWLEDGED, ACK_REJECTED})
_PROVIDER_STATUS = frozenset(
    {
        "new",
        "partially_filled",
        "filled",
        "canceled",
        "expired",
        "rejected",
        "pending_new",
        "pending_cancel",
        "submission_unknown",
    }
)
_SUPPORTED_ISOLATION = "read committed"
_EVENT = "broker_correlation.admitted.v1"


class RecoveryState(StrEnum):
    DRY_RUN_ADMITTED = "DRY_RUN_ADMITTED"
    ELIGIBLE_UNCLAIMED = "ELIGIBLE_UNCLAIMED"
    CLAIMED = "CLAIMED"
    SUBMISSION_ATTEMPTED = "SUBMISSION_ATTEMPTED"
    SUBMISSION_UNKNOWN = "SUBMISSION_UNKNOWN"
    BROKER_ACKNOWLEDGED = "BROKER_ACKNOWLEDGED"
    REJECTED = "REJECTED"
    TERMINALLY_RECONCILED = "TERMINALLY_RECONCILED"


class InventoryState(StrEnum):
    ABSENT = "ABSENT"
    UNKNOWN = "UNKNOWN"
    STALE = "STALE"
    OPEN = "OPEN"
    CLOSED = "CLOSED"


class RestartClass(StrEnum):
    LOCAL_REPLAY = "LOCAL_REPLAY"
    NOT_SENT = "NOT_SENT"
    RESERVED_NOT_SENT = "RESERVED_NOT_SENT"
    RECONCILE_BEFORE_ANY_SEND = "RECONCILE_BEFORE_ANY_SEND"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    TERMINAL = "TERMINAL"


_ALLOWED: dict[RecoveryState, frozenset[RecoveryState]] = {
    RecoveryState.DRY_RUN_ADMITTED: frozenset({RecoveryState.ELIGIBLE_UNCLAIMED}),
    RecoveryState.ELIGIBLE_UNCLAIMED: frozenset({RecoveryState.CLAIMED}),
    RecoveryState.CLAIMED: frozenset({RecoveryState.SUBMISSION_ATTEMPTED}),
    RecoveryState.SUBMISSION_ATTEMPTED: frozenset(
        {
            RecoveryState.SUBMISSION_UNKNOWN,
            RecoveryState.BROKER_ACKNOWLEDGED,
            RecoveryState.REJECTED,
        }
    ),
    RecoveryState.SUBMISSION_UNKNOWN: frozenset(
        {RecoveryState.BROKER_ACKNOWLEDGED, RecoveryState.REJECTED}
    ),
    RecoveryState.BROKER_ACKNOWLEDGED: frozenset({RecoveryState.TERMINALLY_RECONCILED}),
    RecoveryState.REJECTED: frozenset({RecoveryState.TERMINALLY_RECONCILED}),
    RecoveryState.TERMINALLY_RECONCILED: frozenset(),
}

_RESTART: dict[RecoveryState, RestartClass] = {
    RecoveryState.DRY_RUN_ADMITTED: RestartClass.LOCAL_REPLAY,
    RecoveryState.ELIGIBLE_UNCLAIMED: RestartClass.NOT_SENT,
    RecoveryState.CLAIMED: RestartClass.RESERVED_NOT_SENT,
    RecoveryState.SUBMISSION_ATTEMPTED: RestartClass.RECONCILE_BEFORE_ANY_SEND,
    RecoveryState.SUBMISSION_UNKNOWN: RestartClass.RECONCILE_BEFORE_ANY_SEND,
    RecoveryState.BROKER_ACKNOWLEDGED: RestartClass.ACKNOWLEDGED,
    RecoveryState.REJECTED: RestartClass.TERMINAL,
    RecoveryState.TERMINALLY_RECONCILED: RestartClass.TERMINAL,
}
_CLAIMED_OR_LATER = frozenset(
    {
        RecoveryState.CLAIMED,
        RecoveryState.SUBMISSION_ATTEMPTED,
        RecoveryState.SUBMISSION_UNKNOWN,
        RecoveryState.BROKER_ACKNOWLEDGED,
        RecoveryState.REJECTED,
        RecoveryState.TERMINALLY_RECONCILED,
    }
)


@dataclass(frozen=True)
class CorrelationRecord:
    """One reconciled correlation. Insertion is not a commit or a broker ack."""

    client_order_identity: str
    intent_id: str
    decision_id: str
    dispatch_key: str
    environment: str
    account_namespace: str
    campaign: str
    recovery_state: str
    inventory: str
    restart_class: str
    inserted: bool
    authorizes_submission: bool = False
    may_resubmit: bool = False
    dispatch_eligible: bool = False
    broker_client_order_id: str | None = None
    provider_namespace: str | None = None
    broker_order_id: str | None = None
    broker_status: str | None = None
    filled_qty: str | None = None
    acknowledgement_evidence: str = ACK_NONE
    rejection_classification: str | None = None
    authorized_quantity: str | None = None
    instrument_id: str | None = None
    side: str | None = None
    binding_sufficiency: str = BINDING_LEGACY
    exclusive_attempt: str = EXCLUSIVE_NONE

    def __post_init__(self) -> None:
        if self.authorizes_submission or self.may_resubmit or self.dispatch_eligible:
            raise LedgerRejected()


@dataclass(frozen=True)
class InventoryReadiness:
    """A stored observation. ``known`` is not proof that the broker is fresh."""

    inventory: str
    known: bool
    fresh: bool = False
    dispatch_eligible: bool = False

    def __post_init__(self) -> None:
        if self.fresh or self.dispatch_eligible:
            raise LedgerRejected()


class TransactionSavepoint(Protocol):
    """The nested transaction this module commits. Not the caller's transaction."""

    def commit(self) -> None:
        """Release one savepoint while the caller transaction stays open."""

    def rollback(self) -> None:
        """Undo one savepoint while the caller transaction stays open."""


def client_order_identity(
    intent: OrderIntent,
    *,
    environment: str,
    account_namespace: str,
    campaign: str,
) -> str:
    """Return the restart-stable identity. The same inputs always match."""

    _require_intent(intent)
    _require_namespace(environment, account_namespace, campaign)
    dispatch_key = _dispatch_key(intent)
    digest = _digest(environment, account_namespace, campaign, dispatch_key)
    value = f"{IDENTITY_PREFIX}:{environment}:{account_namespace}:{digest}"
    if len(value) > 128:
        raise LedgerRejected()
    return value


def admit_correlation(
    connection: object,
    intent: OrderIntent,
    *,
    environment: str,
    account_namespace: str,
    campaign: str,
    event_id: str,
    broker_client_order_id: str | None = None,
    provider_namespace: str | None = None,
) -> CorrelationRecord:
    """Insert one first-writer correlation, or replay the identical record."""

    identity = client_order_identity(
        intent,
        environment=environment,
        account_namespace=account_namespace,
        campaign=campaign,
    )
    binding = _optional_binding(
        intent,
        identity=identity,
        environment=environment,
        account_namespace=account_namespace,
        campaign=campaign,
        broker_client_order_id=broker_client_order_id,
        provider_namespace=provider_namespace,
    )
    _require_event_id(event_id)
    _require_transaction(connection)
    _require_persisted_intent(connection, intent)
    if binding is not None:
        _require_economy(connection, intent, binding)
    _campaign_lock(connection, environment, account_namespace, campaign)
    document = _document(
        intent,
        identity=identity,
        environment=environment,
        account_namespace=account_namespace,
        campaign=campaign,
        recovery_state=RecoveryState.DRY_RUN_ADMITTED,
        inventory=InventoryState.ABSENT,
        version=1,
        event_id=event_id,
        binding=binding,
    )
    inserted = _write_admission(connection, document, binding)
    return _record(document, inserted=inserted)


def advance_correlation(
    connection: object,
    intent_id: str,
    proposed: RecoveryState,
    *,
    event_id: str,
    acknowledgement_evidence: str | None = None,
) -> CorrelationRecord:
    """Append one legal recovery edge inside the caller's transaction."""

    if type(proposed) is not RecoveryState:
        raise LedgerRejected()
    if acknowledgement_evidence is not None and acknowledgement_evidence not in _ACK:
        raise LedgerRejected()
    current = reconcile_correlation(connection, intent_id)
    if current is None:
        raise LedgerConflict()
    evidence = (
        current.acknowledgement_evidence
        if acknowledgement_evidence is None
        else acknowledgement_evidence
    )
    if proposed.value == current.recovery_state and evidence == current.acknowledgement_evidence:
        return current
    if (
        proposed.value != current.recovery_state
        and proposed not in _ALLOWED[RecoveryState(current.recovery_state)]
    ):
        raise LedgerConflict()
    _require_event_id(event_id)
    version = _next_version(connection, intent_id)
    document = _document_from_record(
        current,
        proposed,
        version,
        event_id,
        acknowledgement_evidence=evidence,
    )
    inserted = _append_event(connection, document)
    stored = reconcile_correlation(connection, intent_id)
    if stored is None or stored.recovery_state != proposed.value:
        raise LedgerConflict()
    if stored.acknowledgement_evidence != evidence:
        raise LedgerConflict()
    return replace(stored, inserted=inserted)


def record_unknown_acknowledgement(
    connection: object,
    intent_id: str,
    *,
    event_id: str,
) -> CorrelationRecord:
    """Retain an ambiguous broker acknowledgement. This does not resubmit."""

    return advance_correlation(
        connection,
        intent_id,
        RecoveryState.SUBMISSION_UNKNOWN,
        event_id=event_id,
        acknowledgement_evidence=ACK_AMBIGUOUS,
    )


def bind_broker_identity(
    connection: object,
    intent_id: str,
    *,
    broker_client_order_id: str,
    provider_namespace: str,
    event_id: str,
) -> CorrelationRecord:
    """Bind one stored broker identity. This does not invent one for a legacy row."""

    _require_event_id(event_id)
    _require_label(provider_namespace, 32)
    current = reconcile_correlation(connection, intent_id)
    if current is None:
        raise LedgerConflict()
    if current.recovery_state not in {
        RecoveryState.DRY_RUN_ADMITTED.value,
        RecoveryState.ELIGIBLE_UNCLAIMED.value,
    }:
        raise LedgerConflict()
    order = _intent_for_binding(connection, current)
    identity = current.client_order_identity
    broker_id = _require_broker_client_order_id(broker_client_order_id, identity)
    binding = _binding_document(
        intent_id=current.intent_id,
        decision_id=current.decision_id,
        dispatch_key=current.dispatch_key,
        identity=identity,
        environment=current.environment,
        account_namespace=current.account_namespace,
        campaign=current.campaign,
        broker_client_order_id=broker_id,
        provider_namespace=provider_namespace,
        authorized_quantity=_quantity_text(order.quantity),
        instrument_id=order.instrument_id,
        side=order.side.value,
    )
    _require_economy(connection, order, binding)
    if current.binding_sufficiency == BINDING_COMPLETE:
        if (
            current.broker_client_order_id != broker_id
            or current.provider_namespace != provider_namespace
        ):
            raise LedgerConflict()
        return replace(current, inserted=False)
    version = _next_version(connection, intent_id)
    document = _document_from_record(
        current,
        RecoveryState(current.recovery_state),
        version,
        event_id,
        binding=binding,
    )
    _write_binding_event(connection, document, binding)
    stored = reconcile_correlation(connection, intent_id)
    if stored is None or stored.broker_client_order_id != broker_id:
        raise LedgerConflict()
    return replace(stored, inserted=True)


def claim_exclusive_attempt(
    connection: object,
    intent_id: str,
    *,
    event_id: str,
) -> CorrelationRecord:
    """Acquire one exclusive unsent reservation. Replay is not a new acquisition."""

    _require_event_id(event_id)
    current = reconcile_correlation(connection, intent_id)
    if current is None or current.binding_sufficiency != BINDING_COMPLETE:
        raise LedgerConflict()
    claim_event = _state_event(connection, intent_id, RecoveryState.CLAIMED)
    if current.recovery_state == RecoveryState.ELIGIBLE_UNCLAIMED.value:
        stored = _transition(connection, current, RecoveryState.CLAIMED, event_id)
        return replace(stored, exclusive_attempt=EXCLUSIVE_ACQUIRED, inserted=True)
    if (
        claim_event is not None
        and claim_event.get("event_id") == event_id
        and current.recovery_state == RecoveryState.CLAIMED.value
    ):
        return replace(current, exclusive_attempt=EXCLUSIVE_REPLAY, inserted=False)
    raise LedgerConflict()


def record_submission_attempted(
    connection: object,
    intent_id: str,
    *,
    event_id: str,
) -> CorrelationRecord:
    """Commit the pre-send boundary. The record does not permit a send."""

    _require_event_id(event_id)
    current = reconcile_correlation(connection, intent_id)
    if current is None or current.binding_sufficiency != BINDING_COMPLETE:
        raise LedgerConflict()
    attempt = _state_event(connection, intent_id, RecoveryState.SUBMISSION_ATTEMPTED)
    if current.recovery_state == RecoveryState.CLAIMED.value:
        stored = _transition(connection, current, RecoveryState.SUBMISSION_ATTEMPTED, event_id)
        return replace(stored, exclusive_attempt=EXCLUSIVE_NOT_FRESH, inserted=True)
    if attempt is not None and attempt.get("event_id") == event_id:
        return replace(current, exclusive_attempt=EXCLUSIVE_NOT_FRESH, inserted=False)
    raise LedgerConflict()


def record_provider_outcome(
    connection: object,
    intent_id: str,
    *,
    broker_order_id: str,
    broker_status: str,
    filled_qty: str,
    acknowledgement: str,
    event_id: str,
    rejection_classification: str | None = None,
) -> CorrelationRecord:
    """Append caller-classified provider evidence. This does not submit."""

    _require_event_id(event_id)
    current = reconcile_correlation(connection, intent_id)
    if current is None or current.binding_sufficiency != BINDING_COMPLETE:
        raise LedgerConflict()
    _require_current_economy(connection, current)
    observed_id = _require_provider_order_id(broker_order_id, current.broker_client_order_id)
    status = _require_provider_status(broker_status)
    quantity = _require_fill(filled_qty, current.authorized_quantity)
    if current.filled_qty is not None and Decimal(quantity) < Decimal(current.filled_qty):
        raise LedgerConflict()
    if current.broker_order_id is not None and current.broker_order_id != observed_id:
        raise LedgerConflict()
    _require_outcome_pair(status, quantity, current.authorized_quantity, acknowledgement)
    rejection = _require_rejection(acknowledgement, rejection_classification)
    target = _outcome_state(acknowledgement)
    if not _outcome_edge(RecoveryState(current.recovery_state), target):
        raise LedgerConflict()
    if (
        current.broker_order_id == observed_id
        and current.broker_status == status
        and current.filled_qty == quantity
        and current.acknowledgement_evidence == acknowledgement
        and current.rejection_classification == rejection
        and current.recovery_state == target.value
    ):
        return replace(current, inserted=False, exclusive_attempt=EXCLUSIVE_NOT_FRESH)
    version = _next_version(connection, intent_id)
    document = _document_from_record(
        current,
        target,
        version,
        event_id,
        acknowledgement_evidence=acknowledgement,
        broker_order_id=observed_id,
        broker_status=status,
        filled_qty=quantity,
        rejection_classification=rejection,
    )
    binding = _provider_binding(current, observed_id)
    _write_provider_event(connection, document, binding, current.broker_order_id is None)
    stored = reconcile_correlation(connection, intent_id)
    if (
        stored is None
        or stored.broker_order_id != observed_id
        or stored.broker_status != status
        or stored.filled_qty != quantity
        or stored.acknowledgement_evidence != acknowledgement
        or stored.recovery_state != target.value
    ):
        raise LedgerConflict()
    return replace(stored, inserted=True, exclusive_attempt=EXCLUSIVE_NOT_FRESH)


def note_inventory(
    connection: object,
    intent_id: str,
    inventory: InventoryState,
    *,
    event_id: str,
) -> CorrelationRecord:
    """Record explicit inventory. Unknown and stale stay fail-closed."""

    if type(inventory) is not InventoryState or inventory is InventoryState.ABSENT:
        raise LedgerRejected()
    current = reconcile_correlation(connection, intent_id)
    if current is None:
        raise LedgerConflict()
    if inventory.value == current.inventory:
        return current
    _require_event_id(event_id)
    version = _next_version(connection, intent_id)
    document = _document_from_record(
        current,
        RecoveryState(current.recovery_state),
        version,
        event_id,
        inventory=inventory,
    )
    inserted = _append_event(connection, document)
    stored = reconcile_correlation(connection, intent_id)
    if stored is None or stored.inventory != inventory.value:
        raise LedgerConflict()
    return replace(stored, inserted=inserted)


def reconcile_correlation(connection: object, intent_id: str) -> CorrelationRecord | None:
    """Fold the committed stream. None means the correlation is absent."""

    if type(intent_id) is not str or intent_id == "":
        raise LedgerRejected()
    _require_transaction(connection)
    events = _load_events(connection, intent_id)
    if not events:
        return None
    expected = 1
    latest: dict[str, Any] | None = None
    for event in events:
        if event.get("aggregate_version") != expected:
            raise LedgerConflict()
        if latest is not None:
            _require_same_binding(latest, event)
            previous = RecoveryState(str(latest["recovery_state"]))
            proposed = RecoveryState(str(event["recovery_state"]))
            if proposed != previous and proposed not in _ALLOWED[previous]:
                raise LedgerConflict()
        latest = event
        expected += 1
    if latest is None:
        return None
    _assert_identity(latest)
    return _record(latest, inserted=False)


def campaign_admission_count(
    connection: object,
    *,
    environment: str,
    account_namespace: str,
    campaign: str,
) -> int:
    """Count admitted correlations. Replay does not increment the count."""

    _require_namespace(environment, account_namespace, campaign)
    _require_transaction(connection)
    _campaign_lock(connection, environment, account_namespace, campaign)
    rows = _load_admissions(connection)
    return sum(
        1
        for row in rows
        if row.get("environment") == environment
        and row.get("account_namespace") == account_namespace
        and row.get("campaign") == campaign
    )


def inventory_readiness(connection: object, intent_id: str) -> InventoryReadiness:
    """Unknown, stale, and absent inventory are not known."""

    current = reconcile_correlation(connection, intent_id)
    if current is None:
        return InventoryReadiness(InventoryState.ABSENT.value, False)
    known = current.inventory in {InventoryState.OPEN.value, InventoryState.CLOSED.value}
    return InventoryReadiness(current.inventory, known, False)


def _write_admission(
    connection: object,
    document: dict[str, Any],
    binding: dict[str, Any] | None = None,
) -> bool:
    identity_key = idempotency_key(
        "broker_identity",
        "binding",
        {"client_order_identity": document["client_order_identity"]},
    )
    intent_key = idempotency_key(
        "broker_identity",
        "intent",
        {
            "account_namespace": document["account_namespace"],
            "campaign": document["campaign"],
            "environment": document["environment"],
            "intent_id": document["intent_id"],
        },
    )
    client_key = None if binding is None else _client_binding_key(binding)
    savepoint = _begin_savepoint(connection)
    try:
        identity_inserted = _insert_idempotency(connection, identity_key, document)
        intent_inserted = _insert_idempotency(connection, intent_key, document)
        client_inserted = True
        if client_key is not None and binding is not None:
            client_inserted = _insert_idempotency(connection, client_key, binding)
        event_inserted = _insert_event(connection, document)
        _require_match(connection, identity_key, document)
        _require_match(connection, intent_key, document)
        if client_key is not None and binding is not None:
            _require_match(connection, client_key, binding)
        stored = _event_version(connection, document["intent_id"], 1)
        if canonical_json(stored) != canonical_json(document):
            raise LedgerConflict()
        fresh = [identity_inserted, intent_inserted, event_inserted]
        if binding is not None:
            fresh.append(client_inserted)
        if any(fresh) and not all(fresh):
            raise LedgerConflict()
        savepoint.commit()
        return all(fresh)
    except (LedgerConflict, LedgerRejected):
        _rollback(savepoint)
        raise
    except (psycopg.Error, SQLAlchemyError):
        _rollback(savepoint)
        raise LedgerUnavailable() from None
    except Exception:
        _rollback(savepoint)
        raise


def _append_event(connection: object, document: dict[str, Any]) -> bool:
    savepoint = _begin_savepoint(connection)
    try:
        inserted = _insert_event(connection, document)
        stored = _event_version(connection, document["intent_id"], document["aggregate_version"])
        if canonical_json(stored) != canonical_json(document):
            raise LedgerConflict()
        savepoint.commit()
        return inserted
    except (LedgerConflict, LedgerRejected):
        _rollback(savepoint)
        raise
    except (psycopg.Error, SQLAlchemyError):
        _rollback(savepoint)
        raise LedgerUnavailable() from None
    except Exception:
        _rollback(savepoint)
        raise


def _document(
    intent: OrderIntent,
    *,
    identity: str,
    environment: str,
    account_namespace: str,
    campaign: str,
    recovery_state: RecoveryState,
    inventory: InventoryState,
    version: int,
    event_id: str,
    binding: dict[str, Any] | None = None,
) -> dict[str, Any]:
    document = {
        "account_namespace": account_namespace,
        "aggregate_version": version,
        "authorizes_submission": False,
        "campaign": campaign,
        "client_order_identity": identity,
        "decision_id": intent.decision_id,
        "dispatch_key": _dispatch_key(intent),
        "environment": environment,
        "event_id": event_id,
        "event_type": _EVENT,
        "intent_id": intent.intent_id,
        "inventory": inventory.value,
        "may_resubmit": False,
        "mode": intent.mode.value,
        "recovery_state": recovery_state.value,
    }
    if binding is not None:
        document.update(_public_binding(binding))
        document["acknowledgement_evidence"] = ACK_NONE
    return document


def _document_from_record(
    current: CorrelationRecord,
    state: RecoveryState,
    version: int,
    event_id: str,
    inventory: InventoryState | None = None,
    acknowledgement_evidence: str | None = None,
    binding: dict[str, Any] | None = None,
    broker_order_id: str | None = None,
    broker_status: str | None = None,
    filled_qty: str | None = None,
    rejection_classification: str | None = None,
) -> dict[str, Any]:
    chosen = current.inventory if inventory is None else inventory.value
    document = {
        "account_namespace": current.account_namespace,
        "aggregate_version": version,
        "authorizes_submission": False,
        "campaign": current.campaign,
        "client_order_identity": current.client_order_identity,
        "decision_id": current.decision_id,
        "dispatch_key": current.dispatch_key,
        "environment": current.environment,
        "event_id": event_id,
        "event_type": _EVENT,
        "intent_id": current.intent_id,
        "inventory": chosen,
        "may_resubmit": False,
        "mode": ExecutionMode.DRY_RUN.value,
        "recovery_state": state.value,
    }
    if binding is not None:
        document.update(_public_binding(binding))
    else:
        document.update(_carried_binding(current))
    evidence = (
        current.acknowledgement_evidence
        if acknowledgement_evidence is None
        else acknowledgement_evidence
    )
    if evidence != ACK_NONE:
        document["acknowledgement_evidence"] = evidence
    elif current.binding_sufficiency == BINDING_COMPLETE or binding is not None:
        document["acknowledgement_evidence"] = ACK_NONE
    if broker_order_id is not None:
        document["broker_order_id"] = broker_order_id
    elif current.broker_order_id is not None:
        document["broker_order_id"] = current.broker_order_id
    if broker_status is not None:
        document["broker_status"] = broker_status
    elif current.broker_status is not None:
        document["broker_status"] = current.broker_status
    if filled_qty is not None:
        document["filled_qty"] = filled_qty
    elif current.filled_qty is not None:
        document["filled_qty"] = current.filled_qty
    rejection = (
        current.rejection_classification
        if rejection_classification is None
        else rejection_classification
    )
    if rejection is not None:
        document["rejection_classification"] = rejection
    return document


def _record(document: dict[str, Any], *, inserted: bool) -> CorrelationRecord:
    state = RecoveryState(str(document["recovery_state"]))
    if document.get("authorizes_submission") is True or document.get("may_resubmit") is True:
        raise LedgerConflict()
    evidence = document.get("acknowledgement_evidence", ACK_NONE)
    if evidence not in _ACK:
        raise LedgerConflict()
    sufficiency = _sufficiency(document)
    exclusive = EXCLUSIVE_NOT_FRESH if state in _CLAIMED_OR_LATER else EXCLUSIVE_NONE
    return CorrelationRecord(
        client_order_identity=str(document["client_order_identity"]),
        intent_id=str(document["intent_id"]),
        decision_id=str(document["decision_id"]),
        dispatch_key=str(document["dispatch_key"]),
        environment=str(document["environment"]),
        account_namespace=str(document["account_namespace"]),
        campaign=str(document["campaign"]),
        recovery_state=state.value,
        inventory=str(document["inventory"]),
        restart_class=_RESTART[state].value,
        inserted=inserted,
        broker_client_order_id=_optional_text(document, "broker_client_order_id"),
        provider_namespace=_optional_text(document, "provider_namespace"),
        broker_order_id=_optional_text(document, "broker_order_id"),
        broker_status=_optional_text(document, "broker_status"),
        filled_qty=_optional_text(document, "filled_qty"),
        acknowledgement_evidence=str(evidence),
        rejection_classification=_optional_text(document, "rejection_classification"),
        authorized_quantity=_optional_text(document, "authorized_quantity"),
        instrument_id=_optional_text(document, "instrument_id"),
        side=_optional_text(document, "side"),
        binding_sufficiency=sufficiency,
        exclusive_attempt=exclusive,
    )


def _assert_identity(document: dict[str, Any]) -> None:
    digest = _digest(
        str(document["environment"]),
        str(document["account_namespace"]),
        str(document["campaign"]),
        str(document["dispatch_key"]),
    )
    expected = (
        f"{IDENTITY_PREFIX}:{document['environment']}:{document['account_namespace']}:{digest}"
    )
    if document.get("client_order_identity") != expected:
        raise LedgerConflict()


def _require_same_binding(previous: dict[str, Any], event: dict[str, Any]) -> None:
    fields = (
        "account_namespace",
        "campaign",
        "client_order_identity",
        "decision_id",
        "dispatch_key",
        "environment",
        "intent_id",
        "mode",
    )
    if any(previous.get(field) != event.get(field) for field in fields):
        raise LedgerConflict()
    if event.get("may_resubmit") is not False or event.get("authorizes_submission") is not False:
        raise LedgerConflict()
    previous_broker = previous.get("broker_client_order_id")
    if previous_broker is not None:
        for field in (
            "authorized_quantity",
            "broker_client_order_id",
            "instrument_id",
            "provider_namespace",
            "side",
        ):
            if previous.get(field) != event.get(field):
                raise LedgerConflict()
        if previous.get("broker_order_id") is not None and event.get(
            "broker_order_id"
        ) != previous.get("broker_order_id"):
            raise LedgerConflict()
        _require_fill_order(previous.get("filled_qty"), event.get("filled_qty"))


def _require_intent(intent: OrderIntent) -> None:
    if type(intent) is not OrderIntent or intent.mode is not ExecutionMode.DRY_RUN:
        raise LedgerRejected()


def _dispatch_key(intent: OrderIntent) -> str:
    key = canonical_dispatch_key(intent)
    if intent.idempotency_key != key:
        raise NonCanonicalIntentKey("supplied intent key does not match canonical dispatch input")
    return key


def _require_namespace(environment: str, account_namespace: str, campaign: str) -> None:
    _require_label(environment, 16)
    _require_label(account_namespace, 32)
    _require_label(campaign, 32)


def _require_label(value: str, limit: int) -> None:
    if (
        type(value) is not str
        or len(value) > limit
        or value in _AMBIGUOUS
        or value.startswith("live")
        or _TOKEN.fullmatch(value) is None
    ):
        raise LedgerRejected()


def _require_event_id(event_id: str) -> None:
    if type(event_id) is not str or _TOKEN.fullmatch(event_id) is None:
        raise LedgerRejected()


def _digest(environment: str, account_namespace: str, campaign: str, dispatch_key: str) -> str:
    preimage = f"coi1\n{environment}\n{account_namespace}\n{campaign}\n{dispatch_key}"
    try:
        encoded = preimage.encode("ascii")
    except UnicodeEncodeError:
        raise LedgerRejected() from None
    digest = hashlib.sha256(encoded).hexdigest()
    if _DIGEST.fullmatch(digest) is None:
        raise LedgerRejected()
    return digest


def _campaign_lock(
    connection: object, environment: str, account_namespace: str, campaign: str
) -> None:
    """Serialize one campaign until the caller commits. This is not a limit."""

    digest = hashlib.sha256(
        f"campaign\n{environment}\n{account_namespace}\n{campaign}".encode("ascii")
    ).digest()
    key1 = int.from_bytes(digest[:4], "big", signed=True)
    key2 = int.from_bytes(digest[4:8], "big", signed=True)
    _execute(
        connection,
        text("SELECT pg_advisory_xact_lock(:key1, :key2)"),
        {"key1": key1, "key2": key2},
    )


def _require_persisted_intent(connection: object, intent: OrderIntent) -> None:
    row = _execute(
        connection, select(OrderIntentRow).where(OrderIntentRow.intent_id == intent.intent_id)
    ).one_or_none()
    if row is None:
        raise LedgerConflict()
    mapping = getattr(row, "_mapping", None)
    if not isinstance(mapping, Mapping):
        raise LedgerUnavailable()
    payload = mapping["canonical_intent"]
    if (
        mapping["idempotency_key"] != intent.idempotency_key
        or mapping["intent_id"] != intent.intent_id
        or not isinstance(payload, dict)
        or payload.get("intent_id") != intent.intent_id
        or payload.get("idempotency_key") != intent.idempotency_key
        or payload.get("decision_id") != intent.decision_id
        or payload.get("mode") != ExecutionMode.DRY_RUN.value
    ):
        raise LedgerConflict()


def _require_transaction(connection: object) -> None:
    probe = getattr(connection, "in_transaction", None)
    if not callable(probe):
        raise LedgerUnavailable()
    try:
        active = probe()
    except (psycopg.Error, SQLAlchemyError):
        raise LedgerUnavailable() from None
    if active is not True:
        raise LedgerRejected()
    _require_supported_isolation(connection)


def _begin_savepoint(connection: object) -> TransactionSavepoint:
    begin = getattr(connection, "begin_nested", None)
    if not callable(begin):
        raise LedgerUnavailable()
    try:
        savepoint = begin()
    except (psycopg.Error, SQLAlchemyError):
        raise LedgerUnavailable() from None
    commit = getattr(savepoint, "commit", None)
    rollback = getattr(savepoint, "rollback", None)
    if not callable(commit) or not callable(rollback):
        raise LedgerUnavailable()
    return cast(TransactionSavepoint, savepoint)


def _rollback(savepoint: TransactionSavepoint) -> None:
    rollback = getattr(savepoint, "rollback", None)
    if not callable(rollback):
        raise LedgerUnavailable()
    try:
        rollback()
    except (psycopg.Error, SQLAlchemyError):
        raise LedgerUnavailable() from None


def _execute(
    connection: object, statement: object, parameters: dict[str, Any] | None = None
) -> Any:
    execute = getattr(connection, "execute", None)
    if not callable(execute):
        raise LedgerUnavailable()
    try:
        if parameters is None:
            return execute(statement)
        return execute(statement, parameters)
    except (psycopg.Error, SQLAlchemyError):
        raise


def _insert_idempotency(connection: object, key: str, document: dict[str, Any]) -> bool:
    statement = (
        insert(IdempotencyRow)
        .values(key=key, input_digest=input_digest(document), canonical_result=document)
        .on_conflict_do_nothing()
        .returning(IdempotencyRow.key)
    )
    return _execute(connection, statement).first() is not None


def _require_match(connection: object, key: str, document: dict[str, Any]) -> None:
    row = _execute(
        connection, select(IdempotencyRow).where(IdempotencyRow.key == key)
    ).one_or_none()
    if row is None:
        raise LedgerUnavailable()
    mapping = getattr(row, "_mapping", None)
    if not isinstance(mapping, Mapping):
        raise LedgerUnavailable()
    stored = mapping["canonical_result"]
    if canonical_json(stored) != canonical_json(document):
        raise LedgerConflict()


def _insert_event(connection: object, document: dict[str, Any]) -> bool:
    statement = (
        insert(DomainEventRow)
        .values(
            event_id=document["event_id"],
            aggregate_type=AGGREGATE_TYPE,
            aggregate_id=document["intent_id"],
            aggregate_version=document["aggregate_version"],
            canonical_event=document,
        )
        .on_conflict_do_nothing()
        .returning(DomainEventRow.event_id)
    )
    return _execute(connection, statement).first() is not None


def _event_version(connection: object, intent_id: str, version: int) -> dict[str, Any]:
    for event in _load_events(connection, intent_id):
        if event.get("aggregate_version") == version:
            return event
    raise LedgerConflict()


def _next_version(connection: object, intent_id: str) -> int:
    events = _load_events(connection, intent_id)
    if not events:
        raise LedgerConflict()
    return int(events[-1]["aggregate_version"]) + 1


def _load_events(connection: object, intent_id: str) -> list[dict[str, Any]]:
    rows = _execute(
        connection,
        select(DomainEventRow)
        .where(
            DomainEventRow.aggregate_type == AGGREGATE_TYPE,
            DomainEventRow.aggregate_id == intent_id,
        )
        .order_by(DomainEventRow.aggregate_version),
    ).all()
    return [_event_from_row(row) for row in rows]


def _load_admissions(connection: object) -> list[dict[str, Any]]:
    rows = _execute(
        connection,
        select(DomainEventRow).where(
            DomainEventRow.aggregate_type == AGGREGATE_TYPE,
            DomainEventRow.aggregate_version == 1,
        ),
    ).all()
    return [_event_from_row(row) for row in rows]


def _event_from_row(row: object) -> dict[str, Any]:
    mapping = getattr(row, "_mapping", None)
    if not isinstance(mapping, Mapping):
        raise LedgerUnavailable()
    event = mapping["canonical_event"]
    if not isinstance(event, dict):
        raise LedgerConflict()
    if (
        mapping.get("aggregate_type") != AGGREGATE_TYPE
        or mapping.get("aggregate_id") != event.get("intent_id")
        or mapping.get("aggregate_version") != event.get("aggregate_version")
        or mapping.get("event_id") != event.get("event_id")
    ):
        raise LedgerConflict()
    return event


def _require_supported_isolation(connection: object) -> None:
    result = _execute(connection, text("SELECT current_setting('transaction_isolation')"))
    scalar = getattr(result, "scalar", None)
    if not callable(scalar):
        raise LedgerUnavailable()
    try:
        value = scalar()
    except (psycopg.Error, SQLAlchemyError):
        raise LedgerUnavailable() from None
    if type(value) is not str or value.strip().lower() != _SUPPORTED_ISOLATION:
        raise LedgerRejected()


def _optional_binding(
    intent: OrderIntent,
    *,
    identity: str,
    environment: str,
    account_namespace: str,
    campaign: str,
    broker_client_order_id: str | None,
    provider_namespace: str | None,
) -> dict[str, Any] | None:
    if broker_client_order_id is None and provider_namespace is None:
        return None
    if broker_client_order_id is None or provider_namespace is None:
        raise LedgerRejected()
    _require_label(provider_namespace, 32)
    return _binding_document(
        intent_id=intent.intent_id,
        decision_id=intent.decision_id,
        dispatch_key=_dispatch_key(intent),
        identity=identity,
        environment=environment,
        account_namespace=account_namespace,
        campaign=campaign,
        broker_client_order_id=_require_broker_client_order_id(broker_client_order_id, identity),
        provider_namespace=provider_namespace,
        authorized_quantity=_quantity_text(intent.quantity),
        instrument_id=intent.instrument_id,
        side=intent.side.value,
    )


def _binding_document(
    *,
    intent_id: str,
    decision_id: str,
    dispatch_key: str,
    identity: str,
    environment: str,
    account_namespace: str,
    campaign: str,
    broker_client_order_id: str,
    provider_namespace: str,
    authorized_quantity: str,
    instrument_id: str,
    side: str,
) -> dict[str, Any]:
    return {
        "account_namespace": account_namespace,
        "authorized_quantity": authorized_quantity,
        "broker_client_order_id": broker_client_order_id,
        "campaign": campaign,
        "client_order_identity": identity,
        "decision_id": decision_id,
        "dispatch_key": dispatch_key,
        "environment": environment,
        "instrument_id": instrument_id,
        "intent_id": intent_id,
        "provider_namespace": provider_namespace,
        "side": side,
    }


def _public_binding(binding: dict[str, Any]) -> dict[str, Any]:
    return {
        "authorized_quantity": binding["authorized_quantity"],
        "binding_sufficiency": BINDING_COMPLETE,
        "broker_client_order_id": binding["broker_client_order_id"],
        "instrument_id": binding["instrument_id"],
        "provider_namespace": binding["provider_namespace"],
        "side": binding["side"],
    }


def _carried_binding(current: CorrelationRecord) -> dict[str, Any]:
    if current.binding_sufficiency != BINDING_COMPLETE:
        return {}
    return {
        "authorized_quantity": current.authorized_quantity,
        "binding_sufficiency": BINDING_COMPLETE,
        "broker_client_order_id": current.broker_client_order_id,
        "instrument_id": current.instrument_id,
        "provider_namespace": current.provider_namespace,
        "side": current.side,
    }


def _client_binding_key(binding: dict[str, Any]) -> str:
    return idempotency_key(
        "broker_identity",
        "client_order",
        {
            "account_namespace": binding["account_namespace"],
            "broker_client_order_id": binding["broker_client_order_id"],
            "environment": binding["environment"],
            "provider_namespace": binding["provider_namespace"],
        },
    )


def _provider_binding(current: CorrelationRecord, broker_order_id: str) -> dict[str, Any]:
    return {
        "account_namespace": current.account_namespace,
        "broker_order_id": broker_order_id,
        "environment": current.environment,
        "intent_id": current.intent_id,
        "provider_namespace": current.provider_namespace,
    }


def _provider_binding_key(binding: dict[str, Any]) -> str:
    return idempotency_key(
        "broker_identity",
        "provider_order",
        {
            "account_namespace": binding["account_namespace"],
            "broker_order_id": binding["broker_order_id"],
            "environment": binding["environment"],
            "provider_namespace": binding["provider_namespace"],
        },
    )


def _require_broker_client_order_id(value: str, identity: str) -> str:
    if type(value) is not str or _BROKER_CLIENT.fullmatch(value) is None or value == identity:
        raise LedgerRejected()
    return value


def _require_provider_order_id(value: str, broker_client_order_id: str | None) -> str:
    if (
        type(value) is not str
        or _PROVIDER_ORDER.fullmatch(value) is None
        or value == broker_client_order_id
    ):
        raise LedgerRejected()
    return value


def _require_provider_status(value: str) -> str:
    if type(value) is not str or value not in _PROVIDER_STATUS:
        raise LedgerRejected()
    return value


def _quantity_text(value: Decimal) -> str:
    try:
        rendered = canonical_decimal(value)
    except (DomainValidationError, ValueError):
        raise LedgerRejected() from None
    if Decimal(rendered) <= 0:
        raise LedgerRejected()
    return rendered


def _require_fill(value: str, authorized: str | None) -> str:
    if authorized is None:
        raise LedgerConflict()
    try:
        rendered = canonical_decimal(value)
        quantity = Decimal(rendered)
        limit = Decimal(authorized)
    except (DomainValidationError, ValueError, ArithmeticError):
        raise LedgerRejected() from None
    if quantity < 0:
        raise LedgerRejected()
    if quantity > limit:
        raise LedgerConflict()
    return rendered


def _require_outcome_pair(
    status: str,
    quantity: str,
    authorized: str | None,
    acknowledgement: str,
) -> None:
    if acknowledgement not in _ACK or acknowledgement == ACK_NONE or authorized is None:
        raise LedgerRejected()
    filled = Decimal(quantity)
    limit = Decimal(authorized)
    if status == "submission_unknown" and acknowledgement != ACK_AMBIGUOUS:
        raise LedgerRejected()
    if acknowledgement == ACK_AMBIGUOUS and status != "submission_unknown":
        raise LedgerRejected()
    if status == "rejected" and acknowledgement != ACK_REJECTED:
        raise LedgerRejected()
    if acknowledgement == ACK_REJECTED and status != "rejected":
        raise LedgerRejected()
    if status in {"new", "pending_new"} and filled != 0:
        raise LedgerConflict()
    if status == "partially_filled" and not 0 < filled < limit:
        raise LedgerConflict()
    if status == "filled" and filled != limit:
        raise LedgerConflict()


def _require_rejection(acknowledgement: str, rejection: str | None) -> str | None:
    if acknowledgement == ACK_REJECTED:
        if type(rejection) is not str or _TOKEN.fullmatch(rejection) is None:
            raise LedgerRejected()
        return rejection
    if rejection is not None:
        raise LedgerRejected()
    return None


def _outcome_state(acknowledgement: str) -> RecoveryState:
    if acknowledgement == ACK_AMBIGUOUS:
        return RecoveryState.SUBMISSION_UNKNOWN
    if acknowledgement == ACK_REJECTED:
        return RecoveryState.REJECTED
    if acknowledgement == ACK_ACKNOWLEDGED:
        return RecoveryState.BROKER_ACKNOWLEDGED
    raise LedgerRejected()


def _outcome_edge(current: RecoveryState, target: RecoveryState) -> bool:
    if current == target:
        return current in {
            RecoveryState.SUBMISSION_UNKNOWN,
            RecoveryState.BROKER_ACKNOWLEDGED,
            RecoveryState.REJECTED,
        }
    return target in _ALLOWED[current]


def _require_fill_order(previous: object, proposed: object) -> None:
    if previous is None:
        return
    if type(previous) is not str or type(proposed) is not str:
        raise LedgerConflict()
    try:
        if Decimal(proposed) < Decimal(previous):
            raise LedgerConflict()
    except (ArithmeticError, ValueError):
        raise LedgerConflict() from None


def _sufficiency(document: dict[str, Any]) -> str:
    broker = document.get("broker_client_order_id")
    if broker is None:
        if (
            document.get("broker_order_id") is not None
            or document.get("provider_namespace") is not None
        ):
            raise LedgerConflict()
        return BINDING_LEGACY
    if (
        document.get("binding_sufficiency") != BINDING_COMPLETE
        or type(document.get("provider_namespace")) is not str
        or type(document.get("authorized_quantity")) is not str
        or type(document.get("instrument_id")) is not str
        or type(document.get("side")) is not str
    ):
        raise LedgerConflict()
    return BINDING_COMPLETE


def _optional_text(document: dict[str, Any], key: str) -> str | None:
    value = document.get(key)
    if value is None:
        return None
    if type(value) is not str:
        raise LedgerConflict()
    return value


def _intent_for_binding(connection: object, current: CorrelationRecord) -> OrderIntent:
    row = _load_intent_row(connection, current.intent_id)
    payload = row["canonical_intent"]
    if not isinstance(payload, dict):
        raise LedgerConflict()
    try:
        order = OrderIntent(
            intent_id=current.intent_id,
            run_id=str(payload.get("run_id", "run_bound")),
            decision_id=current.decision_id,
            instrument_id=str(payload.get("instrument_id")),
            side=Side(str(payload.get("side"))),
            quantity=Decimal(canonical_decimal(str(payload.get("quantity")))),
            mode=ExecutionMode.DRY_RUN,
            idempotency_key=current.dispatch_key,
        )
    except (DomainValidationError, ValueError, ArithmeticError):
        raise LedgerConflict() from None
    return order


def _require_current_economy(connection: object, current: CorrelationRecord) -> None:
    order = _intent_for_binding(connection, current)
    if (
        _quantity_text(order.quantity) != current.authorized_quantity
        or order.side.value != current.side
        or order.instrument_id != current.instrument_id
    ):
        raise LedgerConflict()


def _require_economy(connection: object, intent: OrderIntent, binding: dict[str, Any]) -> None:
    row = _load_intent_row(connection, intent.intent_id)
    payload = row["canonical_intent"]
    if not isinstance(payload, dict):
        raise LedgerConflict()
    if (
        payload.get("quantity") != binding["authorized_quantity"]
        or payload.get("side") != binding["side"]
        or payload.get("instrument_id") != binding["instrument_id"]
        or payload.get("decision_id") != binding["decision_id"]
        or payload.get("intent_id") != binding["intent_id"]
    ):
        raise LedgerConflict()


def _load_intent_row(connection: object, intent_id: str) -> Mapping[str, Any]:
    row = _execute(
        connection, select(OrderIntentRow).where(OrderIntentRow.intent_id == intent_id)
    ).one_or_none()
    if row is None:
        raise LedgerConflict()
    mapping = getattr(row, "_mapping", None)
    if not isinstance(mapping, Mapping):
        raise LedgerUnavailable()
    return mapping


def _state_event(connection: object, intent_id: str, state: RecoveryState) -> dict[str, Any] | None:
    for event in _load_events(connection, intent_id):
        if event.get("recovery_state") == state.value:
            return event
    return None


def _transition(
    connection: object,
    current: CorrelationRecord,
    proposed: RecoveryState,
    event_id: str,
) -> CorrelationRecord:
    if proposed not in _ALLOWED[RecoveryState(current.recovery_state)]:
        raise LedgerConflict()
    version = _next_version(connection, current.intent_id)
    document = _document_from_record(current, proposed, version, event_id)
    inserted = _append_event(connection, document)
    stored = reconcile_correlation(connection, current.intent_id)
    if stored is None or stored.recovery_state != proposed.value or inserted is not True:
        raise LedgerConflict()
    return stored


def _write_binding_event(
    connection: object, document: dict[str, Any], binding: dict[str, Any]
) -> None:
    key = _client_binding_key(binding)
    savepoint = _begin_savepoint(connection)
    try:
        _insert_idempotency(connection, key, binding)
        _require_match(connection, key, binding)
        inserted = _insert_event(connection, document)
        stored = _event_version(connection, document["intent_id"], document["aggregate_version"])
        if inserted is not True or canonical_json(stored) != canonical_json(document):
            raise LedgerConflict()
        savepoint.commit()
    except (LedgerConflict, LedgerRejected):
        _rollback(savepoint)
        raise
    except (psycopg.Error, SQLAlchemyError):
        _rollback(savepoint)
        raise LedgerUnavailable() from None
    except Exception:
        _rollback(savepoint)
        raise


def _write_provider_event(
    connection: object,
    document: dict[str, Any],
    binding: dict[str, Any],
    first_binding: bool,
) -> None:
    key = _provider_binding_key(binding)
    savepoint = _begin_savepoint(connection)
    try:
        inserted_binding = True
        if first_binding:
            inserted_binding = _insert_idempotency(connection, key, binding)
        _require_match(connection, key, binding)
        inserted = _insert_event(connection, document)
        stored = _event_version(connection, document["intent_id"], document["aggregate_version"])
        if (
            inserted is not True
            or inserted_binding is not True
            or canonical_json(stored) != canonical_json(document)
        ):
            raise LedgerConflict()
        savepoint.commit()
    except (LedgerConflict, LedgerRejected):
        _rollback(savepoint)
        raise
    except (psycopg.Error, SQLAlchemyError):
        _rollback(savepoint)
        raise LedgerUnavailable() from None
    except Exception:
        _rollback(savepoint)
        raise
