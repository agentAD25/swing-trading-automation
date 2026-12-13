"""Durable PAPER admission on the existing revision-0004 tables.

The caller owns the connection and the outer transaction. This module does
not commit that transaction, open a socket, create an engine, or submit an
order. ``inserted is True`` means the rows were written inside the still-open
transaction. Durability is a later read on a new connection after the caller
commits. ``authorizes_submission`` stays false.

``ExecutionMode`` has no PAPER member. This module does not record a
``OrderIntent`` and does not call ``record_dry_run_intent``. The stored mode
is the constant ``PAPER``. The only accepted environment token is
``alpaca_paper``. Real PostgreSQL execution is ``NOT_RUN`` until a later grant.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import psycopg
from sqlalchemy import select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError

from swingtrade.domain import DomainValidationError, OrderIntent
from swingtrade.execution_ledger import LedgerConflict, LedgerRejected, LedgerUnavailable
from swingtrade.idempotency import canonical_json, idempotency_key, input_digest
from swingtrade.persistence import (
    DomainEventRow,
    IdempotencyRow,
    OrderIntentRow,
    OutboxRow,
    canonical_decimal,
)

PAPER_MODE = "PAPER"
AUTHORIZED_ENVIRONMENT = "alpaca_paper"
AUTHORIZES_SUBMISSION = False
REAL_POSTGRESQL_EXECUTION = "NOT_RUN"
AGGREGATE_TYPE = "paper_admission"
_TOKEN = re.compile(r"^[a-z][a-z0-9_]{7,63}$")
_SYMBOL = re.compile(r"^[A-Z][A-Z0-9.]{0,8}$")
_DIGEST = re.compile(r"^[0-9a-f]{64}$")
_REJECTED_ENVIRONMENTS = frozenset(
    {"paper", "dry_run", "live", "sim", "live_shadow", "production", "DRY_RUN", "LIVE", "SIM"}
)


@dataclass(frozen=True)
class PaperIntent:
    """PAPER economics. This is not an ``OrderIntent`` and not a DRY_RUN row."""

    intent_id: str
    decision_id: str
    instrument_id: str
    symbol: str
    side: str
    quantity: Decimal
    limit_price: Decimal | None
    client_order_id: str
    campaign_id: str
    campaign_binding: str
    account_namespace: str
    account_binding: str
    session_id: str
    daily_risk_id: str
    correlation_id: str
    environment: str


@dataclass(frozen=True)
class PaperAdmission:
    intent_id: str
    idempotency_key: str
    client_order_id: str
    digest: str
    inserted: bool
    attempt_state: str
    outcome: str
    admissions: int
    exclusive_attempts: int
    authorizes_submission: bool


def record_paper_intent(
    connection: object,
    intent: object,
    *,
    event_id: str,
    admission_ceiling: int | None = None,
) -> PaperAdmission:
    """Insert one PAPER unit, or replay the identical economics."""

    if type(intent) is OrderIntent or type(intent) is not PaperIntent:
        raise LedgerRejected()
    document = _document(intent, event_id)
    _require_transaction(connection)
    savepoint = _begin_savepoint(connection)
    try:
        _campaign_lock(connection, intent)
        existing = _load(connection, document["admission_key"])
        binding = _load(connection, document["binding_key"])
        if existing is not None:
            _require_same(existing, document)
            _require_binding(binding, document)
            stored = _admission(existing, inserted=False)
        else:
            if binding is not None:
                raise LedgerConflict()
            _require_ceiling(connection, document, admission_ceiling)
            _insert_unit(connection, document)
            stored = _admission(
                _load_required(connection, document["admission_key"]), inserted=True
            )
        counts = paper_counters(
            connection, intent.campaign_id, intent.session_id, intent.daily_risk_id
        )
        stored = PaperAdmission(
            intent_id=stored.intent_id,
            idempotency_key=stored.idempotency_key,
            client_order_id=stored.client_order_id,
            digest=stored.digest,
            inserted=stored.inserted,
            attempt_state=stored.attempt_state,
            outcome=stored.outcome,
            admissions=counts["admissions"],
            exclusive_attempts=counts["exclusive_attempts"],
            authorizes_submission=False,
        )
        commit = getattr(savepoint, "commit", None)
        if not callable(commit):
            raise LedgerUnavailable()
        commit()
    except (LedgerConflict, LedgerRejected, LedgerUnavailable):
        _rollback(savepoint)
        raise
    except (psycopg.Error, SQLAlchemyError):
        _rollback(savepoint)
        raise LedgerUnavailable() from None
    return stored


def confirm_paper_intent(connection: object, intent_id: str, digest: str) -> PaperAdmission:
    """Read a committed PAPER unit. This does not write or resubmit."""

    if not _DIGEST.fullmatch(digest) or not _TOKEN.fullmatch(intent_id):
        raise LedgerRejected()
    _require_transaction(connection)
    found = _find_intent(connection, intent_id)
    if found is None or found.get("digest") != digest:
        raise LedgerConflict()
    _require_complete(connection, found)
    return _counted(connection, found, _admission(found, inserted=False))


def record_paper_outcome(
    connection: object,
    intent_id: str,
    outcome: str,
    *,
    event_id: str,
    fill_quantity: Decimal | None = None,
) -> PaperAdmission:
    """Persist a supplied observation. Unknown stays unresolved and is not resent."""

    if outcome not in {"UNKNOWN", "ACKNOWLEDGED", "FILL"}:
        raise LedgerRejected()
    if not _TOKEN.fullmatch(event_id):
        raise LedgerRejected()
    _require_transaction(connection)
    savepoint = _begin_savepoint(connection)
    try:
        found = _find_intent(connection, intent_id)
        if found is None:
            raise LedgerConflict()
        fill = "" if fill_quantity is None else canonical_decimal(fill_quantity)
        current = str(found.get("outcome"))
        current_fill = str(found.get("fill_quantity", ""))
        allowed = {
            "NONE": {"UNKNOWN", "ACKNOWLEDGED", "FILL"},
            "UNKNOWN": {"UNKNOWN", "ACKNOWLEDGED", "FILL"},
            "ACKNOWLEDGED": {"ACKNOWLEDGED", "FILL"},
            "FILL": {"FILL"},
        }
        if outcome not in allowed.get(current, set()):
            raise LedgerConflict()
        if outcome == "FILL" and current == "FILL" and current_fill != fill:
            raise LedgerConflict()
        if current == outcome and current_fill == fill:
            stored = _admission(found, inserted=False)
        else:
            revised = dict(found)
            revised["outcome"] = outcome
            revised["fill_quantity"] = fill
            revised["event_id"] = event_id
            _replace(connection, str(found["admission_key"]), revised)
            _insert_event(connection, revised, event_id)
            if outcome == "FILL" and current != "FILL":
                _increment_fills(connection, revised)
            stored = _admission(revised, inserted=True)
        commit = getattr(savepoint, "commit", None)
        if not callable(commit):
            raise LedgerUnavailable()
        commit()
    except (LedgerConflict, LedgerRejected, DomainValidationError):
        _rollback(savepoint)
        raise
    except (psycopg.Error, SQLAlchemyError):
        _rollback(savepoint)
        raise LedgerUnavailable() from None
    if stored.authorizes_submission:
        raise LedgerRejected()
    return _counted(connection, found, stored)


def paper_counters(
    connection: object, campaign_id: str, session_id: str, daily_risk_id: str
) -> dict[str, int]:
    """Return durable counters. Replay does not change them."""

    if any(not _TOKEN.fullmatch(value) for value in (campaign_id, session_id, daily_risk_id)):
        raise LedgerRejected()
    _require_transaction(connection)
    key = _counter_key(campaign_id, session_id, daily_risk_id)
    document = _load(connection, key)
    if document is None:
        return {"admissions": 0, "exclusive_attempts": 0, "fills": 0}
    return {
        "admissions": _count(document.get("admissions")),
        "exclusive_attempts": _count(document.get("exclusive_attempts")),
        "fills": _count(document.get("fills")),
    }


def _document(intent: PaperIntent, event_id: str) -> dict[str, Any]:
    if intent.environment in _REJECTED_ENVIRONMENTS or intent.environment != AUTHORIZED_ENVIRONMENT:
        raise LedgerRejected()
    if intent.side not in {"BUY", "SELL"} or not _SYMBOL.fullmatch(intent.symbol):
        raise LedgerRejected()
    labels = (
        intent.intent_id,
        intent.decision_id,
        intent.instrument_id,
        intent.client_order_id,
        intent.campaign_id,
        intent.account_namespace,
        intent.session_id,
        intent.daily_risk_id,
        intent.correlation_id,
        event_id,
    )
    if any(not _TOKEN.fullmatch(value) for value in labels):
        raise LedgerRejected()
    if not _DIGEST.fullmatch(intent.campaign_binding) or not _DIGEST.fullmatch(
        intent.account_binding
    ):
        raise LedgerRejected()
    try:
        quantity = canonical_decimal(intent.quantity)
        limit = "" if intent.limit_price is None else canonical_decimal(intent.limit_price)
    except DomainValidationError:
        raise LedgerRejected() from None
    if intent.quantity <= 0 or (intent.limit_price is not None and intent.limit_price <= 0):
        raise LedgerRejected()
    economic = {
        "account_binding": intent.account_binding,
        "account_namespace": intent.account_namespace,
        "campaign_binding": intent.campaign_binding,
        "campaign_id": intent.campaign_id,
        "client_order_id": intent.client_order_id,
        "correlation_id": intent.correlation_id,
        "daily_risk_id": intent.daily_risk_id,
        "decision_id": intent.decision_id,
        "environment": AUTHORIZED_ENVIRONMENT,
        "instrument_id": intent.instrument_id,
        "intent_id": intent.intent_id,
        "limit_price": limit,
        "mode": PAPER_MODE,
        "quantity": quantity,
        "session_id": intent.session_id,
        "side": intent.side,
        "symbol": intent.symbol,
    }
    digest = input_digest(economic)
    admission_key = idempotency_key("paper_admit", intent.intent_id, economic)
    binding_key = idempotency_key(
        "paper_client",
        intent.account_namespace,
        {
            "client_order_id": intent.client_order_id,
            "environment": AUTHORIZED_ENVIRONMENT,
        },
    )
    return {
        **economic,
        "admission_key": admission_key,
        "attempt_state": "EXCLUSIVE",
        "authorizes_submission": False,
        "binding_key": binding_key,
        "digest": digest,
        "event_id": event_id,
        "fill_quantity": "",
        "idempotency_key": admission_key,
        "outcome": "NONE",
    }


def _require_same(existing: Mapping[str, Any], document: Mapping[str, Any]) -> None:
    if existing.get("digest") != document["digest"] or existing.get("mode") != PAPER_MODE:
        raise LedgerConflict()
    if existing.get("client_order_id") != document["client_order_id"]:
        raise LedgerConflict()


def _require_binding(binding: Mapping[str, Any] | None, document: Mapping[str, Any]) -> None:
    if binding is None:
        raise LedgerConflict()
    if (
        binding.get("intent_id") != document["intent_id"]
        or binding.get("digest") != document["digest"]
    ):
        raise LedgerConflict()


def _require_ceiling(connection: object, document: Mapping[str, Any], ceiling: int | None) -> None:
    if ceiling is None:
        return
    if type(ceiling) is not int or ceiling < 1:
        raise LedgerRejected()
    current = paper_counters(
        connection,
        str(document["campaign_id"]),
        str(document["session_id"]),
        str(document["daily_risk_id"]),
    )
    if current["admissions"] >= ceiling:
        raise LedgerConflict()


def _insert_unit(connection: object, document: dict[str, Any]) -> None:
    inserted = _insert_idempotency(connection, document["admission_key"], document)
    if not inserted:
        raise LedgerConflict()
    binding = {
        "digest": document["digest"],
        "intent_id": document["intent_id"],
        "mode": PAPER_MODE,
    }
    if not _insert_idempotency(connection, document["binding_key"], binding):
        raise LedgerConflict()
    _insert_order(connection, document)
    _insert_event(connection, document, str(document["event_id"]))
    _insert_outbox(connection, document)
    _increment_counter(connection, document)


def _increment_counter(connection: object, document: Mapping[str, Any]) -> None:
    key = _counter_key(
        str(document["campaign_id"]),
        str(document["session_id"]),
        str(document["daily_risk_id"]),
    )
    current = _load(connection, key)
    admissions = 1 if current is None else _count(current.get("admissions")) + 1
    attempts = 1 if current is None else _count(current.get("exclusive_attempts")) + 1
    fills = 0 if current is None else _count(current.get("fills"))
    revised = {
        "admissions": admissions,
        "campaign_id": document["campaign_id"],
        "daily_risk_id": document["daily_risk_id"],
        "exclusive_attempts": attempts,
        "fills": fills,
        "mode": PAPER_MODE,
        "session_id": document["session_id"],
    }
    if current is None:
        if not _insert_idempotency(connection, key, revised):
            raise LedgerConflict()
        return
    _replace(connection, key, revised)


def _increment_fills(connection: object, document: Mapping[str, Any]) -> None:
    key = _counter_key(
        str(document["campaign_id"]),
        str(document["session_id"]),
        str(document["daily_risk_id"]),
    )
    current = _load_required(connection, key)
    revised = dict(current)
    revised["fills"] = _count(current.get("fills")) + 1
    _replace(connection, key, revised)


def _counter_key(campaign_id: str, session_id: str, daily_risk_id: str) -> str:
    return idempotency_key(
        "paper_count",
        campaign_id,
        {"daily_risk_id": daily_risk_id, "session_id": session_id},
    )


def _counted(
    connection: object, document: Mapping[str, Any], stored: PaperAdmission
) -> PaperAdmission:
    counts = paper_counters(
        connection,
        str(document["campaign_id"]),
        str(document["session_id"]),
        str(document["daily_risk_id"]),
    )
    return PaperAdmission(
        intent_id=stored.intent_id,
        idempotency_key=stored.idempotency_key,
        client_order_id=stored.client_order_id,
        digest=stored.digest,
        inserted=stored.inserted,
        attempt_state=stored.attempt_state,
        outcome=stored.outcome,
        admissions=counts["admissions"],
        exclusive_attempts=counts["exclusive_attempts"],
        authorizes_submission=False,
    )


def _admission(document: Mapping[str, Any], *, inserted: bool) -> PaperAdmission:
    return PaperAdmission(
        intent_id=str(document["intent_id"]),
        idempotency_key=str(document["admission_key"]),
        client_order_id=str(document["client_order_id"]),
        digest=str(document["digest"]),
        inserted=inserted,
        attempt_state=str(document.get("attempt_state", "EXCLUSIVE")),
        outcome=str(document.get("outcome", "NONE")),
        admissions=_count(document.get("admissions", 0)),
        exclusive_attempts=_count(document.get("exclusive_attempts", 0)),
        authorizes_submission=False,
    )


def _count(value: object) -> int:
    if type(value) is not int or value < 0:
        raise LedgerConflict()
    return value


def _require_complete(connection: object, document: Mapping[str, Any]) -> None:
    intent_id = str(document["intent_id"])
    order = _load_order(connection, intent_id)
    outbox = _load_outbox(connection, intent_id)
    if order is None or outbox is None:
        raise LedgerConflict()
    if order.get("mode") != PAPER_MODE or outbox.get("state") != "CREATED":
        raise LedgerConflict()
    if canonical_json(order) != canonical_json({key: document[key] for key in _economic_keys()}):
        raise LedgerConflict()


def _economic_keys() -> tuple[str, ...]:
    return (
        "account_binding",
        "account_namespace",
        "campaign_binding",
        "campaign_id",
        "client_order_id",
        "correlation_id",
        "daily_risk_id",
        "decision_id",
        "environment",
        "instrument_id",
        "intent_id",
        "limit_price",
        "mode",
        "quantity",
        "session_id",
        "side",
        "symbol",
    )


def _find_intent(connection: object, intent_id: str) -> dict[str, Any] | None:
    if not _TOKEN.fullmatch(intent_id):
        raise LedgerRejected()
    statement = select(OrderIntentRow).where(OrderIntentRow.intent_id == intent_id)
    row = _mapping(_execute(connection, statement).one_or_none())
    if row is None:
        return None
    payload = row.get("canonical_intent")
    if not isinstance(payload, dict) or payload.get("mode") != PAPER_MODE:
        raise LedgerConflict()
    key = payload.get("admission_key")
    if type(key) is not str:
        raise LedgerConflict()
    return _load(connection, key)


def _campaign_lock(connection: object, intent: PaperIntent) -> None:
    digest = hashlib.sha256(
        f"paper\n{intent.environment}\n{intent.account_namespace}\n{intent.campaign_id}".encode(
            "ascii"
        )
    ).digest()
    _execute(
        connection,
        text("SELECT pg_advisory_xact_lock(:key1, :key2)"),
        {
            "key1": int.from_bytes(digest[:4], "big", signed=True),
            "key2": int.from_bytes(digest[4:8], "big", signed=True),
        },
    )


def _insert_idempotency(connection: object, key: str, document: dict[str, Any]) -> bool:
    statement = (
        insert(IdempotencyRow)
        .values(key=key, input_digest=input_digest(document), canonical_result=document)
        .on_conflict_do_nothing()
        .returning(IdempotencyRow.key)
    )
    return _execute(connection, statement).first() is not None


def _replace(connection: object, key: str, document: dict[str, Any]) -> None:
    statement = (
        update(IdempotencyRow)
        .where(IdempotencyRow.key == key)
        .values(input_digest=input_digest(document), canonical_result=document)
    )
    _execute(connection, statement)


def _load(connection: object, key: str) -> dict[str, Any] | None:
    row = _mapping(
        _execute(connection, select(IdempotencyRow).where(IdempotencyRow.key == key)).one_or_none()
    )
    if row is None:
        return None
    stored = row.get("canonical_result")
    if not isinstance(stored, dict):
        raise LedgerUnavailable()
    return stored


def _load_required(connection: object, key: str) -> dict[str, Any]:
    stored = _load(connection, key)
    if stored is None:
        raise LedgerUnavailable()
    return stored


def _insert_order(connection: object, document: dict[str, Any]) -> None:
    economic = {key: document[key] for key in _economic_keys()}
    payload = {**economic, "admission_key": document["admission_key"]}
    statement = (
        insert(OrderIntentRow)
        .values(
            idempotency_key=document["admission_key"],
            intent_id=document["intent_id"],
            input_digest=document["digest"],
            canonical_intent=payload,
            canonical_observation={"mode": PAPER_MODE, "state": "ADMITTED"},
        )
        .on_conflict_do_nothing()
        .returning(OrderIntentRow.intent_id)
    )
    if _execute(connection, statement).first() is None:
        raise LedgerConflict()


def _load_order(connection: object, intent_id: str) -> dict[str, Any] | None:
    row = _mapping(
        _execute(
            connection, select(OrderIntentRow).where(OrderIntentRow.intent_id == intent_id)
        ).one_or_none()
    )
    if row is None:
        return None
    payload = row.get("canonical_intent")
    if not isinstance(payload, dict):
        raise LedgerUnavailable()
    return {key: payload[key] for key in _economic_keys() if key in payload}


def _insert_event(connection: object, document: Mapping[str, Any], event_id: str) -> None:
    version = _next_version(connection, str(document["intent_id"]))
    statement = (
        insert(DomainEventRow)
        .values(
            event_id=event_id,
            aggregate_type=AGGREGATE_TYPE,
            aggregate_id=document["intent_id"],
            aggregate_version=version,
            canonical_event=dict(document),
        )
        .on_conflict_do_nothing()
        .returning(DomainEventRow.event_id)
    )
    if _execute(connection, statement).first() is None:
        raise LedgerConflict()


def _next_version(connection: object, intent_id: str) -> int:
    statement = select(DomainEventRow).where(DomainEventRow.aggregate_id == intent_id)
    rows = _execute(connection, statement).all()
    return len(rows) + 1


def _insert_outbox(connection: object, document: Mapping[str, Any]) -> None:
    statement = (
        insert(OutboxRow)
        .values(
            intent_id=document["intent_id"],
            idempotency_key=document["admission_key"],
            state="CREATED",
        )
        .on_conflict_do_nothing()
        .returning(OutboxRow.intent_id)
    )
    if _execute(connection, statement).first() is None:
        raise LedgerConflict()


def _load_outbox(connection: object, intent_id: str) -> dict[str, Any] | None:
    row = _mapping(
        _execute(
            connection, select(OutboxRow).where(OutboxRow.intent_id == intent_id)
        ).one_or_none()
    )
    if row is None:
        return None
    return {"state": row.get("state")}


def _mapping(row: object) -> dict[str, Any] | None:
    if row is None:
        return None
    mapping = getattr(row, "_mapping", None)
    if not isinstance(mapping, Mapping):
        raise LedgerUnavailable()
    return dict(mapping)


def _require_transaction(connection: object) -> None:
    probe = getattr(connection, "in_transaction", None)
    if not callable(probe) or probe() is not True:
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
    if callable(rollback):
        rollback()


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
