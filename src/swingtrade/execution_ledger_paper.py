"""Durable PAPER admission on the existing revision-0004 tables.

The caller owns the connection and the outer transaction. This module does
not commit that transaction, open a socket, create an engine, or submit an
order. ``inserted is True`` means the rows were written inside the still-open
transaction. Durability is a later read on a new connection after the caller
commits. ``authorizes_submission`` stays false.

``ExecutionMode.PAPER`` exists on this branch. This module still accepts
``PaperIntent`` only. It does not record an ``OrderIntent`` and does not call
``record_dry_run_intent``. The stored mode is the constant ``PAPER``. The only
accepted environment token is ``alpaca_paper``. Real PostgreSQL execution is
``NOT_RUN`` until a later grant.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import psycopg
from sqlalchemy import select, text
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
_BROKER_ORDER_ID = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")
_OBSERVED_AT = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")
_BROKER_STATUSES = frozenset(
    {
        "new",
        "accepted",
        "pending_new",
        "partially_filled",
        "filled",
        "rejected",
        "canceled",
        "expired",
        "unknown",
    }
)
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
    order_type: str = "limit"
    time_in_force: str = "day"
    source_fingerprint: str = ""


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


@dataclass(frozen=True)
class PaperLifecycle:
    """Committed PAPER recovery snapshot. This is not submission authority."""

    intent_id: str
    digest: str
    client_order_id: str
    attempt_state: str
    outcome: str
    fill_quantity: str
    broker_order_id: str
    broker_status: str
    observed_at: str
    restart_class: str
    authorizes_submission: bool


def record_paper_intent(
    connection: object,
    intent: object,
    *,
    event_id: str,
    admission_ceiling: int | None = None,
    campaign_ceiling: int | None = None,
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
            _require_ceilings(connection, document, admission_ceiling, campaign_ceiling)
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
    observed = _current_outcome(connection, intent_id)
    return _counted(connection, found, _admission(found, inserted=False, outcome=observed))


def claim_paper_attempt(connection: object, intent_id: str, *, event_id: str) -> PaperAdmission:
    """Insert one exclusive attempt. A replay is not a new attempt."""

    if not _TOKEN.fullmatch(event_id):
        raise LedgerRejected()
    _require_transaction(connection)
    savepoint = _begin_savepoint(connection)
    try:
        found = _find_intent(connection, intent_id)
        if found is None:
            raise LedgerConflict()
        inserted = _insert_once(
            connection,
            _state_key(intent_id, "exclusive_attempt"),
            _state_document(found, "exclusive_attempt"),
        )
        if inserted:
            _insert_tick(connection, found, "exclusive_attempt")
            _insert_event(connection, found, event_id)
        stored = _admission(found, inserted=inserted, attempt_state="EXCLUSIVE")
        commit = getattr(savepoint, "commit", None)
        if not callable(commit):
            raise LedgerUnavailable()
        commit()
    except (LedgerConflict, LedgerRejected):
        _rollback(savepoint)
        raise
    except (psycopg.Error, SQLAlchemyError):
        _rollback(savepoint)
        raise LedgerUnavailable() from None
    return _counted(connection, found, stored)


def record_paper_submission(connection: object, intent_id: str, *, event_id: str) -> PaperAdmission:
    """Record that a submission was durably noted. This does not send an order."""

    if not _TOKEN.fullmatch(event_id):
        raise LedgerRejected()
    _require_transaction(connection)
    savepoint = _begin_savepoint(connection)
    try:
        found = _find_intent(connection, intent_id)
        if found is None or _load(connection, _state_key(intent_id, "exclusive_attempt")) is None:
            raise LedgerConflict()
        inserted = _insert_once(
            connection,
            _state_key(intent_id, "submission"),
            _state_document(found, "submission"),
        )
        if inserted:
            _insert_tick(connection, found, "submission")
            _insert_event(connection, found, event_id)
        stored = _admission(found, inserted=inserted, attempt_state="SUBMISSION_NOTED")
        commit = getattr(savepoint, "commit", None)
        if not callable(commit):
            raise LedgerUnavailable()
        commit()
    except (LedgerConflict, LedgerRejected):
        _rollback(savepoint)
        raise
    except (psycopg.Error, SQLAlchemyError):
        _rollback(savepoint)
        raise LedgerUnavailable() from None
    if stored.authorizes_submission:
        raise LedgerRejected()
    return _counted(connection, found, stored)


def record_paper_outcome(
    connection: object,
    intent_id: str,
    outcome: str,
    *,
    event_id: str,
    fill_quantity: Decimal | None = None,
    broker_order_id: str | None = None,
    broker_status: str | None = None,
    observed_at: str | None = None,
) -> PaperAdmission:
    """Append a supplied observation. Unknown stays unresolved and is not resent."""

    if outcome not in {"UNKNOWN", "ACKNOWLEDGED", "REJECTED", "FILL"}:
        raise LedgerRejected()
    if not _TOKEN.fullmatch(event_id):
        raise LedgerRejected()
    broker_id = _optional_broker_order_id(broker_order_id)
    status = _optional_broker_status(broker_status)
    observed = _optional_observed_at(observed_at)
    _require_transaction(connection)
    savepoint = _begin_savepoint(connection)
    try:
        found = _find_intent(connection, intent_id)
        if found is None:
            raise LedgerConflict()
        fill = _fill_quantity(found, outcome, fill_quantity)
        current = _current_outcome(connection, intent_id)
        allowed = {
            "NONE": {"UNKNOWN", "ACKNOWLEDGED", "REJECTED", "FILL"},
            "UNKNOWN": {"UNKNOWN", "ACKNOWLEDGED", "REJECTED", "FILL"},
            "ACKNOWLEDGED": {"ACKNOWLEDGED", "FILL"},
            "FILL": {"FILL"},
            "REJECTED": {"REJECTED"},
        }
        if outcome not in allowed.get(current, set()):
            raise LedgerConflict()
        _require_same_broker(connection, intent_id, broker_id)
        observation = _state_document(found, outcome)
        observation["fill_quantity"] = fill
        observation["broker_order_id"] = broker_id
        observation["broker_status"] = status
        observation["observed_at"] = observed
        if outcome == "FILL":
            inserted = _record_fill(connection, found, observation)
        else:
            inserted = _insert_once(connection, _state_key(intent_id, outcome), observation)
        if inserted:
            _insert_event(connection, found, event_id)
            if outcome == "FILL" and _fill_tick_absent(connection, found):
                _insert_tick(connection, found, "fill")
        stored = _admission(found, inserted=inserted, outcome=outcome)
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


def recover_paper_lifecycle(connection: object, intent_id: str, digest: str) -> PaperLifecycle:
    """Read committed PAPER state after restart. This does not write or resubmit."""

    confirmed = confirm_paper_intent(connection, intent_id, digest)
    latest = _latest_observation(connection, intent_id)
    fill = _current_fill_quantity(connection, intent_id)
    attempt = "ADMITTED"
    if _load(connection, _state_key(intent_id, "exclusive_attempt")) is not None:
        attempt = "EXCLUSIVE"
    if _load(connection, _state_key(intent_id, "submission")) is not None:
        attempt = "SUBMISSION_NOTED"
    return PaperLifecycle(
        intent_id=confirmed.intent_id,
        digest=confirmed.digest,
        client_order_id=confirmed.client_order_id,
        attempt_state=attempt,
        outcome=confirmed.outcome,
        fill_quantity=fill,
        broker_order_id=str(latest.get("broker_order_id", "")),
        broker_status=str(latest.get("broker_status", "")),
        observed_at=str(latest.get("observed_at", "")),
        restart_class=_restart_class(confirmed.outcome, fill, confirmed.intent_id, connection),
        authorizes_submission=False,
    )


def paper_counters(
    connection: object, campaign_id: str, session_id: str, daily_risk_id: str
) -> dict[str, int]:
    """Return durable counters. Replay does not change them."""

    if any(not _TOKEN.fullmatch(value) for value in (campaign_id, session_id, daily_risk_id)):
        raise LedgerRejected()
    _require_transaction(connection)
    ticks = _select_ticks(connection, campaign_id)
    return {
        "admissions": _matching(ticks, "admission", campaign_id, session_id, daily_risk_id),
        "exclusive_attempts": _matching(
            ticks, "exclusive_attempt", campaign_id, session_id, daily_risk_id
        ),
        "submissions": _matching(ticks, "submission", campaign_id, session_id, daily_risk_id),
        "fills": _matching(ticks, "fill", campaign_id, session_id, daily_risk_id),
    }


def _document(intent: PaperIntent, event_id: str) -> dict[str, Any]:
    if intent.environment in _REJECTED_ENVIRONMENTS or intent.environment != AUTHORIZED_ENVIRONMENT:
        raise LedgerRejected()
    if intent.side not in {"BUY", "SELL"} or not _SYMBOL.fullmatch(intent.symbol):
        raise LedgerRejected()
    if intent.time_in_force != "day":
        raise LedgerRejected()
    if intent.order_type == "limit":
        if intent.limit_price is None:
            raise LedgerRejected()
    elif intent.order_type == "market":
        if intent.limit_price is not None or intent.side != "SELL":
            raise LedgerRejected()
    else:
        raise LedgerRejected()
    if intent.source_fingerprint != "" and not _DIGEST.fullmatch(intent.source_fingerprint):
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
        "order_type": intent.order_type,
        "quantity": quantity,
        "session_id": intent.session_id,
        "side": intent.side,
        "source_fingerprint": intent.source_fingerprint,
        "symbol": intent.symbol,
        "time_in_force": intent.time_in_force,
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
        "attempt_state": "ADMITTED",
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
    _require_positive_ceiling(ceiling)
    current = paper_counters(
        connection,
        str(document["campaign_id"]),
        str(document["session_id"]),
        str(document["daily_risk_id"]),
    )
    if current["admissions"] >= ceiling:
        raise LedgerConflict()


def _require_positive_ceiling(ceiling: int) -> None:
    if type(ceiling) is not int or ceiling < 1:
        raise LedgerRejected()


def _require_ceilings(
    connection: object,
    document: Mapping[str, Any],
    admission_ceiling: int | None,
    campaign_ceiling: int | None,
) -> None:
    if campaign_ceiling is None:
        _require_ceiling(connection, document, admission_ceiling)
        return
    _require_positive_ceiling(campaign_ceiling)
    if admission_ceiling is not None:
        _require_positive_ceiling(admission_ceiling)
    daily, campaign = _scoped_admission_counts(connection, document)
    if admission_ceiling is not None and daily >= admission_ceiling:
        raise LedgerConflict()
    if campaign >= campaign_ceiling:
        raise LedgerConflict()


def _scoped_admission_counts(connection: object, document: Mapping[str, Any]) -> tuple[int, int]:
    """Count durable admissions for one account, environment, and campaign.

    Daily capacity uses ``daily_risk_id`` across sessions. Campaign capacity
    uses every trading day. Session identity does not reset either count.
    """

    campaign_id = str(document["campaign_id"])
    account_namespace = str(document["account_namespace"])
    environment = str(document["environment"])
    daily_risk_id = str(document["daily_risk_id"])
    daily = 0
    campaign = 0
    for tick in _select_ticks(connection, campaign_id):
        if tick.get("kind") != "tick_admission":
            continue
        intent_id = tick.get("intent_id")
        if type(intent_id) is not str:
            raise LedgerConflict()
        found = _find_intent(connection, intent_id)
        if found is None:
            raise LedgerConflict()
        if (
            found.get("campaign_id") != campaign_id
            or found.get("account_namespace") != account_namespace
            or found.get("environment") != environment
        ):
            continue
        campaign += 1
        if found.get("daily_risk_id") == daily_risk_id:
            daily += 1
    return daily, campaign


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
    _insert_tick(connection, document, "admission")


def _state_key(intent_id: str, kind: str) -> str:
    return idempotency_key("paper_state", intent_id, {"kind": kind})


def _tick_key(campaign_id: str, intent_id: str, kind: str) -> str:
    return idempotency_key(
        "paper_tick",
        campaign_id,
        {"intent_id": intent_id, "kind": f"tick_{kind}"},
    )


def _tick_bounds(campaign_id: str) -> tuple[str, str]:
    prefix = f"v1:paper_tick:{campaign_id}:"
    return prefix, prefix[:-1] + chr(ord(prefix[-1]) + 1)


def _state_document(found: Mapping[str, Any], kind: str) -> dict[str, Any]:
    return {
        "campaign_id": found["campaign_id"],
        "daily_risk_id": found["daily_risk_id"],
        "digest": found["digest"],
        "intent_id": found["intent_id"],
        "kind": kind,
        "mode": PAPER_MODE,
        "session_id": found["session_id"],
    }


def _insert_once(connection: object, key: str, document: dict[str, Any]) -> bool:
    inserted = _insert_idempotency(connection, key, document)
    if inserted:
        return True
    existing = _load(connection, key)
    if existing is None or canonical_json(existing) != canonical_json(document):
        raise LedgerConflict()
    return False


def _insert_tick(connection: object, document: Mapping[str, Any], kind: str) -> None:
    tick = {
        "account_namespace": document["account_namespace"],
        "campaign_id": document["campaign_id"],
        "daily_risk_id": document["daily_risk_id"],
        "environment": document["environment"],
        "intent_id": document["intent_id"],
        "kind": f"tick_{kind}",
        "mode": PAPER_MODE,
        "session_id": document["session_id"],
    }
    if not _insert_idempotency(
        connection,
        _tick_key(str(document["campaign_id"]), str(document["intent_id"]), kind),
        tick,
    ):
        raise LedgerConflict()


def _fill_quantity(found: Mapping[str, Any], outcome: str, fill_quantity: Decimal | None) -> str:
    if outcome != "FILL":
        if fill_quantity is not None:
            raise LedgerRejected()
        return ""
    if type(fill_quantity) is not Decimal:
        raise LedgerRejected()
    try:
        fill = canonical_decimal(fill_quantity)
    except DomainValidationError:
        raise LedgerRejected() from None
    if fill_quantity <= 0:
        raise LedgerRejected()
    if fill_quantity > Decimal(str(found["quantity"])):
        raise LedgerConflict()
    return fill


def _optional_broker_order_id(value: str | None) -> str:
    if value is None or value == "":
        return ""
    if not _BROKER_ORDER_ID.fullmatch(value):
        raise LedgerRejected()
    return value


def _optional_broker_status(value: str | None) -> str:
    if value is None or value == "":
        return ""
    if value not in _BROKER_STATUSES:
        raise LedgerRejected()
    return value


def _optional_observed_at(value: str | None) -> str:
    if value is None or value == "":
        return ""
    if not _OBSERVED_AT.fullmatch(value):
        raise LedgerRejected()
    return value


def _fill_key(intent_id: str, fill_quantity: str) -> str:
    return idempotency_key("paper_fill", intent_id, {"fill_quantity": fill_quantity})


def _fill_bounds(intent_id: str) -> tuple[str, str]:
    prefix = f"v1:paper_fill:{intent_id}:"
    return prefix, prefix[:-1] + chr(ord(prefix[-1]) + 1)


def _select_fills(connection: object, intent_id: str) -> list[dict[str, Any]]:
    lower, upper = _fill_bounds(intent_id)
    statement = select(IdempotencyRow).where(
        IdempotencyRow.key >= lower,
        IdempotencyRow.key < upper,
    )
    rows = _execute(connection, statement).all()
    found: list[dict[str, Any]] = []
    for row in rows:
        mapping = _mapping(row)
        if mapping is None:
            continue
        stored = mapping.get("canonical_result")
        if isinstance(stored, dict) and stored.get("kind") == "FILL":
            found.append(stored)
    return found


def _current_fill_quantity(connection: object, intent_id: str) -> str:
    quantities = [
        Decimal(str(item["fill_quantity"]))
        for item in _select_fills(connection, intent_id)
        if item.get("fill_quantity")
    ]
    if not quantities:
        return ""
    return canonical_decimal(max(quantities))


def _fill_tick_absent(connection: object, found: Mapping[str, Any]) -> bool:
    key = _tick_key(str(found["campaign_id"]), str(found["intent_id"]), "fill")
    return _load(connection, key) is None


def _record_fill(connection: object, found: Mapping[str, Any], observation: dict[str, Any]) -> bool:
    current = _current_fill_quantity(connection, str(found["intent_id"]))
    proposed = Decimal(str(observation["fill_quantity"]))
    if current != "" and proposed < Decimal(current):
        raise LedgerConflict()
    if current != "" and proposed == Decimal(current):
        existing = _load(
            connection, _fill_key(str(found["intent_id"]), str(observation["fill_quantity"]))
        )
        if existing is None or canonical_json(existing) != canonical_json(observation):
            raise LedgerConflict()
        return False
    return _insert_once(
        connection,
        _fill_key(str(found["intent_id"]), str(observation["fill_quantity"])),
        observation,
    )


def _require_same_broker(connection: object, intent_id: str, broker_order_id: str) -> None:
    if broker_order_id == "":
        return
    latest = _latest_observation(connection, intent_id)
    stored = str(latest.get("broker_order_id", ""))
    if stored not in {"", broker_order_id}:
        raise LedgerConflict()


def _latest_observation(connection: object, intent_id: str) -> dict[str, Any]:
    fills = _select_fills(connection, intent_id)
    if fills:
        return max(fills, key=lambda item: Decimal(str(item.get("fill_quantity", "0"))))
    for name in ("REJECTED", "ACKNOWLEDGED", "UNKNOWN"):
        stored = _load(connection, _state_key(intent_id, name))
        if stored is not None:
            return stored
    return {}


def _restart_class(
    outcome: str, fill_quantity: str, intent_id: str, connection: object
) -> str:
    if outcome in {"REJECTED"}:
        return "TERMINAL"
    if outcome == "FILL":
        found = _find_intent(connection, intent_id)
        if found is not None and fill_quantity == str(found.get("quantity", "")):
            return "TERMINAL"
        return "RECONCILE"
    if outcome in {"UNKNOWN", "ACKNOWLEDGED"}:
        return "RECONCILE"
    if _load(connection, _state_key(intent_id, "exclusive_attempt")) is not None:
        return "RECONCILE"
    return "LOCAL_REPLAY"


def _select_ticks(connection: object, campaign_id: str) -> list[dict[str, Any]]:
    lower, upper = _tick_bounds(campaign_id)
    statement = select(IdempotencyRow).where(
        IdempotencyRow.key >= lower,
        IdempotencyRow.key < upper,
    )
    rows = _execute(connection, statement).all()
    found: list[dict[str, Any]] = []
    for row in rows:
        mapping = _mapping(row)
        if mapping is None:
            continue
        stored = mapping.get("canonical_result")
        if isinstance(stored, dict) and str(stored.get("kind", "")).startswith("tick_"):
            found.append(stored)
    return found


def _matching(
    ticks: list[dict[str, Any]], kind: str, campaign_id: str, session_id: str, daily_risk_id: str
) -> int:
    return sum(
        1
        for tick in ticks
        if tick.get("kind") == f"tick_{kind}"
        and tick.get("campaign_id") == campaign_id
        and tick.get("session_id") == session_id
        and tick.get("daily_risk_id") == daily_risk_id
    )


def _current_outcome(connection: object, intent_id: str) -> str:
    if _select_fills(connection, intent_id):
        return "FILL"
    for name in ("REJECTED", "ACKNOWLEDGED", "UNKNOWN"):
        if _load(connection, _state_key(intent_id, name)) is not None:
            return name
    return "NONE"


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


def _admission(
    document: Mapping[str, Any],
    *,
    inserted: bool,
    attempt_state: str | None = None,
    outcome: str | None = None,
) -> PaperAdmission:
    return PaperAdmission(
        intent_id=str(document["intent_id"]),
        idempotency_key=str(document["admission_key"]),
        client_order_id=str(document["client_order_id"]),
        digest=str(document["digest"]),
        inserted=inserted,
        attempt_state=attempt_state or str(document.get("attempt_state", "ADMITTED")),
        outcome=outcome or str(document.get("outcome", "NONE")),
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
    if order is None or outbox is None or _event_count(connection, intent_id) < 1:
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
        "order_type",
        "quantity",
        "session_id",
        "side",
        "source_fingerprint",
        "symbol",
        "time_in_force",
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
    return _event_count(connection, intent_id) + 1


def _event_count(connection: object, intent_id: str) -> int:
    statement = select(DomainEventRow).where(DomainEventRow.aggregate_id == intent_id)
    return len(_execute(connection, statement).all())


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
