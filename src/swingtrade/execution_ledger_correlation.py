"""Durable broker-correlation records on the existing revision-0004 tables.

The caller owns the connection and the outer transaction. This module does
not commit, roll back that transaction, open a socket, or submit an order.
``inserted is True`` means the rows were written inside the still-open
transaction. A new connection after the caller commits is the durability
proof. ``authorizes_submission`` and ``may_resubmit`` stay false.

``client_order_identity`` (``coi1``) is the internal persistence id. It is a
pure function of the canonical dispatch key, environment, account namespace,
and campaign. It is not the broker client order id. ``broker_client_order_id``
is the existing broker id, stored separately. The caller supplies the value
from ``broker_client_order_id``. A canonical dispatch key is not a legal input
to that function, and this module does not hash or sanitize one into a
replacement id.

The account namespace is a label, not an account number or credential. LIVE
mode is rejected before SQL. Admission requires the caller's matching
``order_intents`` row. Campaign admission counting is serialized for the
caller's transaction and does not apply a numeric limit. A stored inventory
observation has no freshness timestamp.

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
from typing import Any

import psycopg
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError

from swingtrade.broker_client_order import (
    broker_client_order_id as lane_broker_client_order_id,
)
from swingtrade.domain import DomainValidationError, ExecutionMode, OrderIntent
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
AUTHORIZES_SUBMISSION = False
AGGREGATE_TYPE = "broker_correlation"
IDENTITY_PREFIX = "coi1"
ACK_NONE = "NONE"
ACK_AMBIGUOUS = "AMBIGUOUS"
_TOKEN = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
_DIGEST = re.compile(r"^[0-9a-f]{64}$")
_BROKER_ORDER = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_AMBIGUOUS = frozenset({"sim", "live", "live_shadow", "paper", "production"})
_ACK = frozenset({ACK_NONE, ACK_AMBIGUOUS})
_BROKER_STATUS = frozenset(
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


_OBSERVABLE = frozenset(
    {
        RecoveryState.SUBMISSION_ATTEMPTED,
        RecoveryState.SUBMISSION_UNKNOWN,
        RecoveryState.BROKER_ACKNOWLEDGED,
    }
)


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


@dataclass(frozen=True)
class CorrelationRecord:
    """One reconciled correlation. Insertion is not a commit or a broker ack."""

    client_order_identity: str
    broker_client_order_id: str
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
    broker_order_id: str | None = None
    broker_status: str | None = None
    filled_qty: str | None = None
    acknowledgement_evidence: str = ACK_NONE
    authorizes_submission: bool = False
    may_resubmit: bool = False
    dispatch_eligible: bool = False

    def __post_init__(self) -> None:
        if self.authorizes_submission or self.may_resubmit or self.dispatch_eligible:
            raise LedgerRejected()
        if self.acknowledgement_evidence not in _ACK:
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
    broker_client_order_id: str,
    event_id: str,
) -> CorrelationRecord:
    """Insert one first-writer correlation, or replay the identical record."""

    identity = client_order_identity(
        intent,
        environment=environment,
        account_namespace=account_namespace,
        campaign=campaign,
    )
    broker_id = _require_broker_client_order_id(broker_client_order_id)
    if broker_id == identity:
        raise LedgerRejected()
    _require_event_id(event_id)
    _require_transaction(connection)
    _require_persisted_intent(connection, intent)
    _campaign_lock(connection, environment, account_namespace, campaign)
    document = _document(
        intent,
        identity=identity,
        broker_client_order_id=broker_id,
        environment=environment,
        account_namespace=account_namespace,
        campaign=campaign,
        recovery_state=RecoveryState.DRY_RUN_ADMITTED,
        inventory=InventoryState.ABSENT,
        version=1,
        event_id=event_id,
    )
    inserted = _write_admission(connection, document)
    return _record(document, inserted=inserted)


def advance_correlation(
    connection: object,
    intent_id: str,
    proposed: RecoveryState,
    *,
    event_id: str,
) -> CorrelationRecord:
    """Append one legal recovery edge inside the caller's transaction."""

    return _advance(connection, intent_id, proposed, event_id=event_id)


def record_unknown_acknowledgement(
    connection: object,
    intent_id: str,
    *,
    event_id: str,
) -> CorrelationRecord:
    """Retain an ambiguous broker acknowledgement. This does not resubmit."""

    return _advance(
        connection,
        intent_id,
        RecoveryState.SUBMISSION_UNKNOWN,
        event_id=event_id,
        acknowledgement_evidence=ACK_AMBIGUOUS,
    )


def record_broker_observation(
    connection: object,
    intent_id: str,
    *,
    broker_order_id: str,
    broker_status: str,
    filled_qty: str,
    event_id: str,
) -> CorrelationRecord:
    """Store a caller-classified broker observation. This does not submit."""

    observed_id, status, quantity = _require_observation(
        broker_order_id, broker_status, filled_qty
    )
    current = reconcile_correlation(connection, intent_id)
    if current is None or RecoveryState(current.recovery_state) not in _OBSERVABLE:
        raise LedgerConflict()
    if observed_id == current.broker_client_order_id:
        raise LedgerRejected()
    if current.broker_order_id is not None and current.broker_order_id != observed_id:
        raise LedgerConflict()
    evidence = current.acknowledgement_evidence
    if status == "submission_unknown":
        evidence = ACK_AMBIGUOUS
    if (
        current.broker_order_id == observed_id
        and current.broker_status == status
        and current.filled_qty == quantity
        and current.acknowledgement_evidence == evidence
    ):
        return current
    if current.filled_qty is not None and Decimal(quantity) < Decimal(current.filled_qty):
        raise LedgerConflict()
    _require_event_id(event_id)
    version = _next_version(connection, intent_id)
    document = _document_from_record(
        current,
        RecoveryState(current.recovery_state),
        version,
        event_id,
        acknowledgement_evidence=evidence,
        broker_order_id=observed_id,
        broker_status=status,
        filled_qty=quantity,
        replace_observation=True,
    )
    inserted = _append_event(connection, document)
    stored = reconcile_correlation(connection, intent_id)
    if (
        stored is None
        or stored.broker_order_id != observed_id
        or stored.broker_status != status
        or stored.filled_qty != quantity
        or stored.acknowledgement_evidence != evidence
    ):
        raise LedgerConflict()
    return replace(stored, inserted=inserted)


def _advance(
    connection: object,
    intent_id: str,
    proposed: RecoveryState,
    *,
    event_id: str,
    acknowledgement_evidence: str | None = None,
) -> CorrelationRecord:
    if type(proposed) is not RecoveryState:
        raise LedgerRejected()
    if acknowledgement_evidence is not None and acknowledgement_evidence not in _ACK:
        raise LedgerRejected()
    current = reconcile_correlation(connection, intent_id)
    if current is None:
        raise LedgerConflict()
    evidence = current.acknowledgement_evidence
    if acknowledgement_evidence is not None:
        if evidence == ACK_AMBIGUOUS and acknowledgement_evidence != ACK_AMBIGUOUS:
            raise LedgerConflict()
        evidence = acknowledgement_evidence
    if (
        proposed.value == current.recovery_state
        and evidence == current.acknowledgement_evidence
    ):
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
    if (
        stored is None
        or stored.recovery_state != proposed.value
        or stored.acknowledgement_evidence != evidence
    ):
        raise LedgerConflict()
    return replace(stored, inserted=inserted)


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
            _require_evidence_continuation(latest, event)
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


def _write_admission(connection: object, document: dict[str, Any]) -> bool:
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
    client_key = idempotency_key(
        "broker_identity",
        "client_order",
        {"broker_client_order_id": document["broker_client_order_id"]},
    )
    savepoint = _begin_savepoint(connection)
    try:
        identity_inserted = _insert_idempotency(connection, identity_key, document)
        intent_inserted = _insert_idempotency(connection, intent_key, document)
        client_inserted = _insert_idempotency(connection, client_key, document)
        event_inserted = _insert_event(connection, document)
        _require_match(connection, identity_key, document)
        _require_match(connection, intent_key, document)
        _require_match(connection, client_key, document)
        stored = _event_version(connection, document["intent_id"], 1)
        if canonical_json(stored) != canonical_json(document):
            raise LedgerConflict()
        fresh = (identity_inserted, intent_inserted, client_inserted, event_inserted)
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
    broker_client_order_id: str,
    environment: str,
    account_namespace: str,
    campaign: str,
    recovery_state: RecoveryState,
    inventory: InventoryState,
    version: int,
    event_id: str,
) -> dict[str, Any]:
    return _event_document(
        account_namespace=account_namespace,
        acknowledgement_evidence=ACK_NONE,
        version=version,
        broker_client_order_id=broker_client_order_id,
        broker_order_id=None,
        broker_status=None,
        campaign=campaign,
        identity=identity,
        decision_id=intent.decision_id,
        dispatch_key=_dispatch_key(intent),
        environment=environment,
        event_id=event_id,
        filled_qty=None,
        intent_id=intent.intent_id,
        inventory=inventory.value,
        mode=intent.mode.value,
        recovery_state=recovery_state.value,
    )


def _document_from_record(
    current: CorrelationRecord,
    state: RecoveryState,
    version: int,
    event_id: str,
    inventory: InventoryState | None = None,
    *,
    acknowledgement_evidence: str | None = None,
    broker_order_id: str | None = None,
    broker_status: str | None = None,
    filled_qty: str | None = None,
    replace_observation: bool = False,
) -> dict[str, Any]:
    chosen = current.inventory if inventory is None else inventory.value
    evidence = (
        current.acknowledgement_evidence
        if acknowledgement_evidence is None
        else acknowledgement_evidence
    )
    if replace_observation:
        order_id, status, quantity = broker_order_id, broker_status, filled_qty
    else:
        order_id = current.broker_order_id
        status = current.broker_status
        quantity = current.filled_qty
    return _event_document(
        account_namespace=current.account_namespace,
        acknowledgement_evidence=evidence,
        version=version,
        broker_client_order_id=current.broker_client_order_id,
        broker_order_id=order_id,
        broker_status=status,
        campaign=current.campaign,
        identity=current.client_order_identity,
        decision_id=current.decision_id,
        dispatch_key=current.dispatch_key,
        environment=current.environment,
        event_id=event_id,
        filled_qty=quantity,
        intent_id=current.intent_id,
        inventory=chosen,
        mode=ExecutionMode.DRY_RUN.value,
        recovery_state=state.value,
    )


def _event_document(
    *,
    account_namespace: str,
    acknowledgement_evidence: str,
    version: int,
    broker_client_order_id: str,
    broker_order_id: str | None,
    broker_status: str | None,
    campaign: str,
    identity: str,
    decision_id: str,
    dispatch_key: str,
    environment: str,
    event_id: str,
    filled_qty: str | None,
    intent_id: str,
    inventory: str,
    mode: str,
    recovery_state: str,
) -> dict[str, Any]:
    return {
        "account_namespace": account_namespace,
        "acknowledgement_evidence": acknowledgement_evidence,
        "aggregate_version": version,
        "authorizes_submission": False,
        "broker_client_order_id": broker_client_order_id,
        "broker_order_id": broker_order_id,
        "broker_status": broker_status,
        "campaign": campaign,
        "client_order_identity": identity,
        "decision_id": decision_id,
        "dispatch_key": dispatch_key,
        "environment": environment,
        "event_id": event_id,
        "event_type": _EVENT,
        "filled_qty": filled_qty,
        "intent_id": intent_id,
        "inventory": inventory,
        "may_resubmit": False,
        "mode": mode,
        "recovery_state": recovery_state,
    }


def _record(document: dict[str, Any], *, inserted: bool) -> CorrelationRecord:
    required = (
        "acknowledgement_evidence",
        "broker_client_order_id",
        "broker_order_id",
        "broker_status",
        "filled_qty",
    )
    if any(field not in document for field in required):
        raise LedgerConflict()
    evidence = document["acknowledgement_evidence"]
    if evidence not in _ACK:
        raise LedgerConflict()
    state = RecoveryState(str(document["recovery_state"]))
    return CorrelationRecord(
        client_order_identity=str(document["client_order_identity"]),
        broker_client_order_id=str(document["broker_client_order_id"]),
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
        broker_order_id=_optional_text(document["broker_order_id"]),
        broker_status=_optional_text(document["broker_status"]),
        filled_qty=_optional_text(document["filled_qty"]),
        acknowledgement_evidence=str(evidence),
    )


def _optional_text(value: object) -> str | None:
    if value is None:
        return None
    if type(value) is not str:
        raise LedgerConflict()
    return value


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
    try:
        broker_id = _require_broker_client_order_id(document.get("broker_client_order_id"))
    except LedgerRejected:
        raise LedgerConflict() from None
    if broker_id == expected:
        raise LedgerConflict()


def _require_same_binding(previous: dict[str, Any], event: dict[str, Any]) -> None:
    fields = (
        "account_namespace",
        "broker_client_order_id",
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



def _require_broker_client_order_id(value: object) -> str:
    if type(value) is not str or not value.startswith("lane2"):
        raise LedgerRejected()
    try:
        expected = lane_broker_client_order_id(value[5:])
    except ValueError:
        raise LedgerRejected() from None
    if expected != value:
        raise LedgerRejected()
    return value


def _require_observation(
    broker_order_id: object, broker_status: object, filled_qty: object
) -> tuple[str, str, str]:
    if type(broker_order_id) is not str or _BROKER_ORDER.fullmatch(broker_order_id) is None:
        raise LedgerRejected()
    if broker_order_id.startswith("lane2") or broker_order_id.startswith(IDENTITY_PREFIX):
        raise LedgerRejected()
    if type(broker_status) is not str or broker_status not in _BROKER_STATUS:
        raise LedgerRejected()
    if type(filled_qty) is not str:
        raise LedgerRejected()
    try:
        canonical = canonical_decimal(filled_qty)
    except (DomainValidationError, ValueError, ArithmeticError):
        raise LedgerRejected() from None
    if canonical != filled_qty or Decimal(canonical) < 0:
        raise LedgerRejected()
    return broker_order_id, broker_status, canonical


def _require_evidence_continuation(previous: dict[str, Any], event: dict[str, Any]) -> None:
    fields = ("acknowledgement_evidence", "broker_order_id", "broker_status", "filled_qty")
    if any(field not in previous or field not in event for field in fields):
        raise LedgerConflict()
    previous_order = previous["broker_order_id"]
    if previous_order is not None and event["broker_order_id"] != previous_order:
        raise LedgerConflict()
    if previous["broker_status"] is not None and event["broker_status"] is None:
        raise LedgerConflict()
    previous_ack = previous["acknowledgement_evidence"]
    if previous_ack == ACK_AMBIGUOUS and event["acknowledgement_evidence"] != ACK_AMBIGUOUS:
        raise LedgerConflict()
    if previous_ack not in _ACK or event["acknowledgement_evidence"] not in _ACK:
        raise LedgerConflict()
    previous_qty = previous["filled_qty"]
    if previous_qty is not None and (
        event["filled_qty"] is None
        or Decimal(str(event["filled_qty"])) < Decimal(str(previous_qty))
    ):
        raise LedgerConflict()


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


def _begin_savepoint(connection: object) -> object:
    begin = getattr(connection, "begin_nested", None)
    if not callable(begin):
        raise LedgerUnavailable()
    try:
        return begin()
    except (psycopg.Error, SQLAlchemyError):
        raise LedgerUnavailable() from None


def _rollback(savepoint: object) -> None:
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
