"""Proposed verified-close capacity. Default denied until Operator acceptance.

This module does not submit an order, open a socket, or authorize LIVE.
``record_paper_intent`` continues to count every new SELL against the existing
3/day and 8/campaign ceilings. A verified risk-reducing close uses a separate
tick and does not consume new-exposure capacity, but only after the proposed
policy is accepted. Until then every close-capacity mutation fail-closes.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, cast

import psycopg
from sqlalchemy import create_engine, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool

from swingtrade.domain import DomainValidationError
from swingtrade.execution_ledger import LedgerConflict, LedgerRejected, LedgerUnavailable
from swingtrade.execution_ledger_paper import (
    AUTHORIZED_ENVIRONMENT,
    PAPER_MODE,
    PaperAdmission,
    PaperIntent,
    _admission,
    _begin_savepoint,
    _campaign_lock,
    _current_fill_quantity,
    _current_outcome,
    _document,
    _execute,
    _find_intent,
    _insert_event,
    _insert_idempotency,
    _insert_order,
    _insert_outbox,
    _insert_tick,
    _latest_observation,
    _load,
    _optional_broker_status,
    _optional_observed_at,
    _require_binding,
    _require_same,
    _require_transaction,
    _rollback,
    paper_counters,
)
from swingtrade.idempotency import canonical_json, idempotency_key
from swingtrade.persistence import IdempotencyRow, canonical_decimal

CONTRACT_VERSION = "lane4.close_capacity.7"
PROPOSED_DECISION = "OPERATOR_LANE4_NEW_EXPOSURE_ADMISSION_CEILING_OPTION_A"
CLOSE_CAPACITY_POLICY_ACCEPTED = False
CLOSE_CAPACITY_DISPOSABLE_TEST_CONTEXT = False
NEW_EXPOSURE_DAILY_CEILING = 3
NEW_EXPOSURE_CAMPAIGN_CEILING = 8
_CLOSE_AUTHORIZATIONS = frozenset(
    {
        "OPERATOR_LANE2_ATTENDED_CLOSE_ONLY_SELL_AUTHORIZED",
        "OPERATOR_LANE2_UNATTENDED_CLOSE_ONLY_SELL_AUTHORIZED",
        "DISPOSABLE_TEST_CLOSE_AUTHORIZATION",
    }
)
_TOKEN_PARENT = re.compile(r"^[a-z][a-z0-9_]{7,63}$")
_DIGEST = re.compile(r"^[0-9a-f]{64}$")
_BROKER = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")
_SYMBOL = re.compile(r"^[A-Z][A-Z0-9.]{0,8}$")
_ORDER_CLASSES = frozenset({"simple", "bracket", "oto", "oco"})
_NATIVE_GROUP_CLASSES = frozenset({"oco", "bracket"})
_OPERATIONAL_PROVENANCE = "BROKER_OBSERVATION"
_DISPOSABLE_PROVENANCE = "DISPOSABLE_TEST_OBSERVATION"
_AUTHENTICATED_PRODUCER: ContextVar[bool] = ContextVar(
    "close_capacity_authenticated_producer",
    default=False,
)
_TERMINAL = frozenset({"filled", "canceled", "expired", "rejected"})
_LIVE_STATUS_RANK = {
    "unknown": 0,
    "pending_new": 1,
    "accepted": 2,
    "new": 2,
    "partially_filled": 3,
}
_CHILD_STATUSES = frozenset(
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


@dataclass(frozen=True)
class VerifiedCloseRequest:
    """Risk-reducing close. ``side=SELL`` alone is not verification."""

    intent: PaperIntent
    parent_intent_id: str
    parent_digest: str
    parent_broker_order_id: str
    filled_quantity: Decimal
    open_position_quantity: Decimal
    reserved_close_quantity: Decimal
    unresolved_exit_quantity: Decimal
    broker_identity: str
    source_authorization: str
    coverage_group: str = ""
    coverage_verified: bool = False
    outstanding_broker_child_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class CloseReservation:
    reservation_id: str
    parent_intent_id: str
    quantity: Decimal
    coverage_group: str
    coverage_verified: bool
    broker_order_id: str
    account_binding: str


@dataclass(frozen=True)
class ChildBrokerObservation:
    """Durable child receipt bound to a parent fill. A caller label is not authentication."""

    observation_id: str
    parent_intent_id: str
    parent_digest: str
    account_binding: str
    environment: str
    symbol: str
    instrument_id: str
    parent_broker_order_id: str
    broker_order_id: str
    client_order_id: str
    side: str
    quantity: Decimal
    fill_quantity: Decimal
    broker_status: str
    observed_at: str
    provenance: str


@dataclass(frozen=True)
class NestedBrokerObservation:
    """Lane 2 nested parent/child identities. Caller coverage flags are not proof."""

    observation_id: str
    parent_intent_id: str
    parent_digest: str
    account_binding: str
    environment: str
    symbol: str
    instrument_id: str
    parent_side: str
    child_side: str
    quantity: Decimal
    parent_broker_order_id: str
    parent_broker_status: str
    parent_observed_at: str
    order_class: str
    coverage_group: str
    child_broker_order_ids: tuple[str, ...]
    child_client_order_ids: tuple[str, ...]
    observed_at: str
    provenance: str


@dataclass(frozen=True)
class BrokerChildTerminalObservation:
    """Broker-authoritative terminal child observation. A cancel request is not terminal."""

    observation_id: str
    parent_intent_id: str
    parent_digest: str
    reservation_id: str
    broker_order_id: str
    parent_broker_order_id: str
    broker_status: str
    observed_at: str
    account_binding: str
    environment: str
    symbol: str
    instrument_id: str
    side: str
    quantity: Decimal
    provenance: str
    frozen_fill_quantity: Decimal = Decimal("0")


@dataclass(frozen=True)
class CloseCapacityView:
    parent_intent_id: str
    parent_filled_quantity: str
    closed_quantity: str
    reserved_quantity: str
    unresolved_quantity: str
    remaining_close_quantity: str
    new_exposure_daily: int
    new_exposure_campaign: int
    policy_accepted: bool
    authorizes_submission: bool


def close_capacity_policy_accepted() -> bool:
    return CLOSE_CAPACITY_POLICY_ACCEPTED is True


def close_capacity_disposable_test_context() -> bool:
    return CLOSE_CAPACITY_DISPOSABLE_TEST_CONTEXT is True


def close_capacity_authenticated_producer() -> bool:
    """Trusted-producer authorization. This is not broker-origin authenticity."""

    return _AUTHENTICATED_PRODUCER.get() is True


@contextmanager
def authenticated_close_capacity_producer() -> Iterator[None]:
    """Lane 2 enters this only after an authenticated broker read and parse."""

    token = _AUTHENTICATED_PRODUCER.set(True)
    try:
        yield
    finally:
        _AUTHENTICATED_PRODUCER.reset(token)


def record_close_reservation(
    connection: object,
    reservation: CloseReservation,
) -> CloseReservation:
    """Persist one durable close reservation. Replay of identical bytes is idempotent."""

    _require_policy()
    _require_reservation(reservation)
    _require_transaction(connection)
    savepoint = _begin_savepoint(connection)
    try:
        parent = _require_parent(connection, reservation.parent_intent_id, None)
        _campaign_lock_from_parent(connection, parent)
        _require_unfrozen(connection, reservation.parent_intent_id)
        proven = _require_reservation_coverage(connection, parent, reservation)
        document = {
            "account_binding": reservation.account_binding,
            "broker_order_id": reservation.broker_order_id,
            "coverage_group": reservation.coverage_group,
            "coverage_verified": proven,
            "kind": "CLOSE_RESERVATION",
            "mode": PAPER_MODE,
            "parent_intent_id": reservation.parent_intent_id,
            "quantity": canonical_decimal(reservation.quantity),
            "reservation_id": reservation.reservation_id,
        }
        key = _reservation_key(reservation.parent_intent_id, reservation.reservation_id)
        existing = _load(connection, key)
        if existing is not None:
            if canonical_json(existing) != canonical_json(document):
                raise LedgerConflict()
        elif not _insert_idempotency(connection, key, document):
            raise LedgerConflict()
        _require_capacity(
            connection,
            parent,
            close_quantity=Decimal("0"),
            claimed_reserved=None,
            claimed_unresolved=None,
        )
        commit = getattr(savepoint, "commit", None)
        if not callable(commit):
            raise LedgerUnavailable()
        commit()
    except (LedgerConflict, LedgerRejected, LedgerUnavailable, DomainValidationError):
        _rollback(savepoint)
        raise
    except (psycopg.Error, SQLAlchemyError):
        _rollback(savepoint)
        raise LedgerUnavailable() from None
    return reservation


def record_verified_close_intent(
    connection: object,
    request: VerifiedCloseRequest,
    *,
    event_id: str,
) -> PaperAdmission:
    """Admit one verified close without consuming new-exposure ceilings."""

    _require_policy()
    if type(request) is not VerifiedCloseRequest or type(request.intent) is not PaperIntent:
        raise LedgerRejected()
    if request.intent.side != "SELL":
        raise LedgerRejected()
    if request.source_authorization not in _CLOSE_AUTHORIZATIONS:
        raise LedgerRejected()
    if request.intent.environment != AUTHORIZED_ENVIRONMENT:
        raise LedgerRejected()
    document = _document(request.intent, event_id)
    document["admission_key"] = idempotency_key(
        "paper_close", request.intent.intent_id, {"digest": document["digest"]}
    )
    document["idempotency_key"] = document["admission_key"]
    document["capacity_class"] = "VERIFIED_CLOSE"
    document["parent_intent_id"] = request.parent_intent_id
    _require_transaction(connection)
    savepoint = _begin_savepoint(connection)
    try:
        _campaign_lock(connection, request.intent)
        existing = _load(connection, document["admission_key"])
        binding = _load(connection, document["binding_key"])
        if existing is not None:
            _require_same(existing, document)
            _require_binding(binding, document)
            if existing.get("parent_intent_id") != request.parent_intent_id:
                raise LedgerConflict()
            stored = _admission(existing, inserted=False)
        else:
            if binding is not None:
                raise LedgerConflict()
            parent = _require_parent(connection, request.parent_intent_id, request.parent_digest)
            _require_parent_match(parent, request)
            _require_parent_broker(connection, parent, request)
            _require_unfrozen(connection, request.parent_intent_id)
            _require_close_fill_consistency(connection, request.parent_intent_id)
            _require_open_position(connection, request)
            _require_broker_children(connection, request)
            if _reserved_quantity(connection, request.parent_intent_id) > 0:
                raise LedgerConflict()
            _require_capacity(
                connection,
                parent,
                close_quantity=request.intent.quantity,
                claimed_reserved=request.reserved_close_quantity,
                claimed_unresolved=request.unresolved_exit_quantity,
                consume_reservation=True,
            )
            if request.filled_quantity != Decimal(
                _current_fill_quantity(connection, request.parent_intent_id) or "0"
            ):
                raise LedgerConflict()
            _insert_close_unit(connection, document)
            index = {
                "intent_id": request.intent.intent_id,
                "kind": "CLOSE_INDEX",
                "parent_intent_id": request.parent_intent_id,
            }
            if not _insert_idempotency(
                connection,
                _close_index_key(request.parent_intent_id, request.intent.intent_id),
                index,
            ):
                raise LedgerConflict()
            stored = _admission(
                _load_required_close(connection, document["admission_key"]),
                inserted=True,
            )
        counts = paper_counters(
            connection,
            request.intent.campaign_id,
            request.intent.session_id,
            request.intent.daily_risk_id,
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


def recover_close_capacity(
    connection: object,
    parent_intent_id: str,
    parent_digest: str,
) -> CloseCapacityView:
    """Read durable close capacity. This does not write or reset counters."""

    _require_transaction(connection)
    parent = _require_parent(connection, parent_intent_id, parent_digest)
    _require_close_fill_consistency(connection, parent_intent_id)
    filled = Decimal(_current_fill_quantity(connection, parent_intent_id) or "0")
    closed = _closed_quantity(connection, parent_intent_id)
    reserved = _reserved_quantity(connection, parent_intent_id)
    unresolved = _unresolved_quantity(connection, parent_intent_id)
    protective = _protective_fill_quantity(connection, parent_intent_id)
    remaining = filled - closed - reserved - unresolved - protective
    if remaining < 0:
        remaining = Decimal("0")
    daily, campaign = _new_exposure_counts(connection, parent)
    return CloseCapacityView(
        parent_intent_id=parent_intent_id,
        parent_filled_quantity=canonical_decimal(filled),
        closed_quantity=canonical_decimal(closed),
        reserved_quantity=canonical_decimal(reserved),
        unresolved_quantity=canonical_decimal(unresolved),
        remaining_close_quantity=canonical_decimal(remaining),
        new_exposure_daily=daily,
        new_exposure_campaign=campaign,
        policy_accepted=close_capacity_policy_accepted(),
        authorizes_submission=False,
    )


def require_close_capacity_reconciled(
    connection: object,
    parent_intent_id: str,
    parent_digest: str,
) -> CloseCapacityView:
    """Refuse admission when a late fill is durable but the freeze is absent.

    ``LedgerUnavailable`` is not evidence that close capacity is safe. Callers
    must re-observe broker children and retry late-fill persistence before any
    further close admission when freeze durability is unresolved.
    """

    view = recover_close_capacity(connection, parent_intent_id, parent_digest)
    filled = Decimal(view.parent_filled_quantity)
    closed = Decimal(view.closed_quantity)
    protective = _protective_fill_quantity(connection, parent_intent_id)
    if closed + protective > filled:
        raise LedgerConflict()
    if _load(connection, _freeze_key(parent_intent_id)) is not None:
        return view
    latest_by_child: dict[str, dict[str, Any]] = {}
    for document in _range_documents(connection, f"v1:paper_cchh:{parent_intent_id}:"):
        broker_id = str(document.get("broker_order_id", ""))
        if broker_id == "":
            continue
        current = latest_by_child.get(broker_id)
        if current is None or str(current.get("observed_at", "")) <= str(
            document.get("observed_at", "")
        ):
            latest_by_child[broker_id] = document
    terminal_fill: dict[str, Decimal] = {}
    for document in _range_documents(connection, f"v1:paper_cchh:{parent_intent_id}:"):
        broker_id = str(document.get("broker_order_id", ""))
        status = str(document.get("broker_status", ""))
        fill = Decimal(str(document.get("fill_quantity", "0")))
        if status in {"canceled", "expired", "rejected"}:
            terminal_fill[broker_id] = max(terminal_fill.get(broker_id, Decimal("0")), fill)
    for broker_id, document in latest_by_child.items():
        prior = terminal_fill.get(broker_id)
        if prior is None:
            continue
        if Decimal(str(document.get("fill_quantity", "0"))) > prior:
            raise LedgerConflict()
    return view


def _require_policy() -> None:
    if not close_capacity_policy_accepted():
        raise LedgerRejected()


def _require_reservation(reservation: CloseReservation) -> None:
    if type(reservation) is not CloseReservation:
        raise LedgerRejected()
    if not _TOKEN_PARENT.fullmatch(reservation.reservation_id):
        raise LedgerRejected()
    if not _TOKEN_PARENT.fullmatch(reservation.parent_intent_id):
        raise LedgerRejected()
    if not _DIGEST.fullmatch(reservation.account_binding):
        raise LedgerRejected()
    if reservation.broker_order_id != "" and not _BROKER.fullmatch(reservation.broker_order_id):
        raise LedgerRejected()
    try:
        quantity = canonical_decimal(reservation.quantity)
    except DomainValidationError:
        raise LedgerRejected() from None
    if reservation.quantity <= 0 or quantity == "":
        raise LedgerRejected()
    if reservation.coverage_verified and reservation.coverage_group == "":
        raise LedgerRejected()
    if reservation.coverage_group != "" and not (
        _TOKEN_PARENT.fullmatch(reservation.coverage_group)
        or _BROKER.fullmatch(reservation.coverage_group)
    ):
        raise LedgerRejected()


def _require_parent(
    connection: object, parent_intent_id: str, parent_digest: str | None
) -> dict[str, Any]:
    if not _TOKEN_PARENT.fullmatch(parent_intent_id):
        raise LedgerRejected()
    if parent_digest is not None and not _DIGEST.fullmatch(parent_digest):
        raise LedgerRejected()
    parent = _find_intent(connection, parent_intent_id)
    if parent is None:
        raise LedgerConflict()
    if parent_digest is not None and parent.get("digest") != parent_digest:
        raise LedgerConflict()
    if parent.get("side") != "BUY" or parent.get("mode") != PAPER_MODE:
        raise LedgerRejected()
    return parent


def _require_parent_match(parent: dict[str, Any], request: VerifiedCloseRequest) -> None:
    intent = request.intent
    if (
        parent.get("account_namespace") != intent.account_namespace
        or parent.get("account_binding") != intent.account_binding
        or parent.get("campaign_id") != intent.campaign_id
        or parent.get("campaign_binding") != intent.campaign_binding
        or parent.get("symbol") != intent.symbol
        or parent.get("environment") != intent.environment
    ):
        raise LedgerConflict()
    if request.parent_broker_order_id == "" or not _BROKER.fullmatch(
        request.parent_broker_order_id
    ):
        raise LedgerRejected()
    if request.broker_identity != request.parent_broker_order_id:
        raise LedgerRejected()
    if intent.quantity <= 0:
        raise LedgerRejected()


def _require_parent_broker(
    connection: object, parent: dict[str, Any], request: VerifiedCloseRequest
) -> None:
    latest = _latest_observation(connection, str(parent["intent_id"]))
    stored_broker = str(latest.get("broker_order_id", "") or parent.get("broker_order_id", ""))
    if stored_broker == "":
        raise LedgerConflict()
    if stored_broker != request.parent_broker_order_id:
        raise LedgerConflict()


def _require_unfrozen(connection: object, parent_intent_id: str) -> None:
    if _current_outcome(connection, parent_intent_id) == "UNKNOWN":
        raise LedgerConflict()
    if _load(connection, _freeze_key(parent_intent_id)) is not None:
        raise LedgerConflict()
    for document in _close_documents(connection, parent_intent_id):
        if _current_outcome(connection, str(document["intent_id"])) == "UNKNOWN":
            raise LedgerConflict()


def _require_open_position(connection: object, request: VerifiedCloseRequest) -> None:
    filled = Decimal(_current_fill_quantity(connection, request.parent_intent_id) or "0")
    closed = _closed_quantity(connection, request.parent_intent_id)
    protective = _protective_fill_quantity(connection, request.parent_intent_id)
    open_quantity = filled - closed - protective
    if open_quantity < 0:
        raise LedgerConflict()
    if request.open_position_quantity != open_quantity:
        raise LedgerConflict()
    if request.intent.quantity > open_quantity:
        raise LedgerConflict()


def _require_broker_children(connection: object, request: VerifiedCloseRequest) -> None:
    released = _released_reservation_ids(connection, request.parent_intent_id)
    stored = tuple(
        sorted(
            str(document.get("broker_order_id", ""))
            for document in _reservation_documents(connection, request.parent_intent_id)
            if str(document.get("broker_order_id", "")) != ""
            and str(document.get("reservation_id", "")) not in released
        )
    )
    claimed = tuple(sorted(request.outstanding_broker_child_ids))
    if claimed != stored:
        raise LedgerConflict()


def _require_capacity(
    connection: object,
    parent: dict[str, Any],
    *,
    close_quantity: Decimal,
    claimed_reserved: Decimal | None,
    claimed_unresolved: Decimal | None,
    consume_reservation: bool = False,
) -> None:
    parent_id = str(parent["intent_id"])
    _require_close_fill_consistency(connection, parent_id)
    filled = Decimal(_current_fill_quantity(connection, parent_id) or "0")
    if filled <= 0:
        raise LedgerConflict()
    closed = _closed_quantity(connection, parent_id)
    reserved = _reserved_quantity(connection, parent_id)
    unresolved = _unresolved_quantity(connection, parent_id)
    protective = _protective_fill_quantity(connection, parent_id)
    if claimed_reserved is not None and claimed_reserved != reserved:
        raise LedgerConflict()
    if claimed_unresolved is not None and claimed_unresolved != unresolved:
        raise LedgerConflict()
    held = Decimal("0") if consume_reservation else reserved
    remaining = filled - closed - held - unresolved - protective
    if remaining < 0:
        raise LedgerConflict()
    if remaining <= 0 and close_quantity > 0:
        raise LedgerConflict()
    if close_quantity > remaining:
        raise LedgerConflict()
    if closed + held + unresolved + protective + close_quantity > filled:
        raise LedgerConflict()


def _closed_quantity(connection: object, parent_intent_id: str) -> Decimal:
    total = Decimal("0")
    for document in _close_documents(connection, parent_intent_id):
        fill = _current_fill_quantity(connection, str(document["intent_id"]))
        if fill:
            total += Decimal(fill)
    return total


def _close_intent_broker_ids(connection: object, parent_intent_id: str) -> set[str]:
    found: set[str] = set()
    for document in _close_documents(connection, parent_intent_id):
        latest = _latest_observation(connection, str(document["intent_id"]))
        broker_id = str(latest.get("broker_order_id", ""))
        if broker_id != "":
            found.add(broker_id)
    return found


def _protective_fill_quantity(connection: object, parent_intent_id: str) -> Decimal:
    seen: set[str] = set()
    counted_elsewhere = _close_intent_broker_ids(connection, parent_intent_id)
    total = Decimal("0")
    for document in _range_documents(connection, f"v1:paper_cchh:{parent_intent_id}:"):
        broker_id = str(document.get("broker_order_id", ""))
        if broker_id == "" or broker_id in seen:
            continue
        latest = _latest_child(connection, parent_intent_id, broker_id)
        if latest is None:
            continue
        seen.add(broker_id)
        if broker_id in counted_elsewhere:
            continue
        total += Decimal(str(latest.get("fill_quantity", "0")))
    return total


def _unresolved_quantity(connection: object, parent_intent_id: str) -> Decimal:
    total = Decimal("0")
    for document in _close_documents(connection, parent_intent_id):
        fill = _current_fill_quantity(connection, str(document["intent_id"]))
        quantity = Decimal(str(document["quantity"]))
        filled = Decimal(fill) if fill else Decimal("0")
        if filled < quantity:
            total += quantity - filled
    return total


def _reserved_quantity(connection: object, parent_intent_id: str) -> Decimal:
    grouped: dict[str, Decimal] = {}
    ungrouped = Decimal("0")
    released = _released_reservation_ids(connection, parent_intent_id)
    for document in _reservation_documents(connection, parent_intent_id):
        if str(document.get("reservation_id", "")) in released:
            continue
        quantity = Decimal(str(document["quantity"]))
        group = str(document.get("coverage_group", ""))
        if _group_coverage_proven(connection, parent_intent_id, group, document):
            current = grouped.get(group, Decimal("0"))
            if quantity > current:
                grouped[group] = quantity
        else:
            ungrouped += quantity
    return ungrouped + sum(grouped.values(), Decimal("0"))


def _close_documents(connection: object, parent_intent_id: str) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for index in _range_documents(connection, f"v1:paper_cidx:{parent_intent_id}:"):
        intent_id = index.get("intent_id")
        if type(intent_id) is not str:
            raise LedgerConflict()
        stored = _find_intent(connection, intent_id)
        if stored is None:
            raise LedgerConflict()
        found.append(stored)
    return found


def _reservation_documents(connection: object, parent_intent_id: str) -> list[dict[str, Any]]:
    return [
        document
        for document in _range_documents(connection, f"v1:paper_cres:{parent_intent_id}:")
        if document.get("kind") == "CLOSE_RESERVATION"
    ]


def _range_documents(connection: object, prefix: str) -> list[dict[str, Any]]:
    statement = select(IdempotencyRow).where(
        IdempotencyRow.key >= prefix,
        IdempotencyRow.key < prefix[:-1] + chr(ord(prefix[-1]) + 1),
    )
    found: list[dict[str, Any]] = []
    for row in _execute(connection, statement).all():
        mapping = getattr(row, "_mapping", None)
        if mapping is None:
            continue
        stored = mapping.get("canonical_result")
        if isinstance(stored, dict):
            found.append(stored)
    return found


def _new_exposure_counts(
    connection: object, parent: dict[str, Any]
) -> tuple[int, int]:
    from swingtrade.execution_ledger_paper import _scoped_admission_counts

    return _scoped_admission_counts(connection, parent)


def _campaign_lock_from_parent(connection: object, parent: dict[str, Any]) -> None:
    intent = PaperIntent(
        intent_id=str(parent["intent_id"]),
        decision_id=str(parent["decision_id"]),
        instrument_id=str(parent["instrument_id"]),
        symbol=str(parent["symbol"]),
        side=str(parent["side"]),
        quantity=Decimal(str(parent["quantity"])),
        limit_price=(
            None
            if parent.get("limit_price") in {"", None}
            else Decimal(str(parent["limit_price"]))
        ),
        client_order_id=str(parent["client_order_id"]),
        campaign_id=str(parent["campaign_id"]),
        campaign_binding=str(parent["campaign_binding"]),
        account_namespace=str(parent["account_namespace"]),
        account_binding=str(parent["account_binding"]),
        session_id=str(parent["session_id"]),
        daily_risk_id=str(parent["daily_risk_id"]),
        correlation_id=str(parent["correlation_id"]),
        environment=str(parent["environment"]),
        order_type=str(parent.get("order_type", "limit")),
        time_in_force=str(parent.get("time_in_force", "day")),
        source_fingerprint=str(parent.get("source_fingerprint", "")),
    )
    _campaign_lock(connection, intent)


def _reservation_key(parent_intent_id: str, reservation_id: str) -> str:
    return idempotency_key(
        "paper_cres",
        parent_intent_id,
        {"reservation_id": reservation_id},
    )


def _close_index_key(parent_intent_id: str, intent_id: str) -> str:
    return idempotency_key(
        "paper_cidx",
        parent_intent_id,
        {"intent_id": intent_id},
    )


def _insert_close_unit(connection: object, document: dict[str, Any]) -> None:
    """Write one verified close without changing the accepted production writer."""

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
    _insert_tick(connection, document, "close")


def release_close_reservation(
    connection: object,
    reservation: CloseReservation,
    *,
    broker_status: str,
    observation_id: str,
) -> CloseReservation:
    """Release a reservation only after broker-authoritative terminal evidence."""

    _require_policy()
    _require_reservation(reservation)
    if broker_status not in _TERMINAL:
        raise LedgerRejected()
    if not _TOKEN_PARENT.fullmatch(observation_id):
        raise LedgerRejected()
    _require_transaction(connection)
    savepoint = _begin_savepoint(connection)
    try:
        parent = _require_parent(connection, reservation.parent_intent_id, None)
        _campaign_lock_from_parent(connection, parent)
        _require_unfrozen(connection, reservation.parent_intent_id)
        stored = _load(
            connection,
            _reservation_key(reservation.parent_intent_id, reservation.reservation_id),
        )
        if stored is None:
            raise LedgerConflict()
        if str(stored.get("broker_order_id", "")) != reservation.broker_order_id:
            raise LedgerConflict()
        _require_terminal_release_proof(
            connection,
            reservation,
            broker_status=broker_status,
            observation_id=observation_id,
        )
        document = {
            "broker_order_id": reservation.broker_order_id,
            "broker_status": broker_status,
            "kind": "CLOSE_RESERVATION_RELEASE",
            "mode": PAPER_MODE,
            "observation_id": observation_id,
            "parent_intent_id": reservation.parent_intent_id,
            "reservation_id": reservation.reservation_id,
        }
        key = _release_key(reservation.parent_intent_id, reservation.reservation_id)
        existing = _load(connection, key)
        if existing is not None:
            if canonical_json(existing) != canonical_json(document):
                raise LedgerConflict()
        elif not _insert_idempotency(connection, key, document):
            raise LedgerConflict()
        commit = getattr(savepoint, "commit", None)
        if not callable(commit):
            raise LedgerUnavailable()
        commit()
    except (LedgerConflict, LedgerRejected, LedgerUnavailable, DomainValidationError):
        _rollback(savepoint)
        raise
    except (psycopg.Error, SQLAlchemyError):
        _rollback(savepoint)
        raise LedgerUnavailable() from None
    return reservation


def _released_reservation_ids(connection: object, parent_intent_id: str) -> set[str]:
    released: set[str] = set()
    for document in _range_documents(connection, f"v1:paper_crrl:{parent_intent_id}:"):
        reservation_id = document.get("reservation_id")
        if document.get("kind") == "CLOSE_RESERVATION_RELEASE" and type(reservation_id) is str:
            released.add(reservation_id)
    return released


def _release_key(parent_intent_id: str, reservation_id: str) -> str:
    return idempotency_key(
        "paper_crrl",
        parent_intent_id,
        {"reservation_id": reservation_id},
    )


def record_child_broker_observation(
    connection: object,
    observation: ChildBrokerObservation,
) -> ChildBrokerObservation:
    """Persist one durable child receipt bound to the parent fill observation."""

    _require_policy()
    document = _child_document(observation)
    _require_transaction(connection)
    savepoint = _begin_savepoint(connection)
    freeze_committed = False
    savepoint_closed = False
    try:
        parent = _require_parent(
            connection, observation.parent_intent_id, observation.parent_digest
        )
        _campaign_lock_from_parent(connection, parent)
        _require_unfrozen(connection, observation.parent_intent_id)
        _require_parent_observation_binding(connection, parent, observation)
        _require_known_nested_child(
            connection, observation.parent_intent_id, observation.broker_order_id
        )
        latest = _latest_child(
            connection, observation.parent_intent_id, observation.broker_order_id
        )
        history_key = _child_history_key(
            observation.parent_intent_id,
            observation.broker_order_id,
            observation.observation_id,
        )
        existing_history = _load(connection, history_key)
        if existing_history is not None:
            if canonical_json(existing_history) != canonical_json(document):
                raise LedgerConflict()
        else:
            if latest is not None:
                current_fill = Decimal(str(latest.get("fill_quantity", "0")))
                incoming_fill = Decimal(str(document["fill_quantity"]))
                if incoming_fill < current_fill:
                    raise LedgerConflict()
                if str(latest.get("observed_at", "")) > observation.observed_at:
                    raise LedgerConflict()
                if str(latest.get("client_order_id", "")) != observation.client_order_id:
                    raise LedgerConflict()
                _require_same_timestamp_progress(latest, observation, incoming_fill, current_fill)
                if (
                    str(latest.get("broker_status", "")) in {"canceled", "expired", "rejected"}
                    and incoming_fill > current_fill
                ):
                    _rollback(savepoint)
                    savepoint_closed = True
                    _persist_late_fill_durably(
                        connection,
                        history_key,
                        document,
                        observation.parent_intent_id,
                        observation.broker_order_id,
                    )
                    freeze_committed = True
                    raise LedgerConflict()
                if (
                    str(latest.get("broker_status", "")) == "filled"
                    and observation.broker_status != "filled"
                ):
                    raise LedgerConflict()
            if not _insert_idempotency(connection, history_key, document):
                raise LedgerConflict()
            first_key = _child_key(observation.parent_intent_id, observation.broker_order_id)
            if _load(connection, first_key) is None and not _insert_idempotency(
                connection, first_key, document
            ):
                raise LedgerConflict()
        commit = getattr(savepoint, "commit", None)
        if not callable(commit):
            raise LedgerUnavailable()
        commit()
    except (LedgerConflict, LedgerRejected, LedgerUnavailable, DomainValidationError):
        if not freeze_committed and not savepoint_closed:
            _rollback(savepoint)
        raise
    except (psycopg.Error, SQLAlchemyError):
        if not savepoint_closed:
            _rollback(savepoint)
        raise LedgerUnavailable() from None
    return observation


def record_nested_broker_observation(
    connection: object,
    observation: NestedBrokerObservation,
) -> NestedBrokerObservation:
    """Persist Lane 2 nested parent/child identities. This does not parse broker payloads."""

    _require_policy()
    document = _nested_document(observation)
    _require_transaction(connection)
    savepoint = _begin_savepoint(connection)
    try:
        parent = _require_parent(
            connection, observation.parent_intent_id, observation.parent_digest
        )
        _campaign_lock_from_parent(connection, parent)
        _require_unfrozen(connection, observation.parent_intent_id)
        _require_parent_observation_binding(connection, parent, observation)
        _require_nested_child_receipts(connection, observation)
        key = _nested_key(observation.parent_intent_id, observation.observation_id)
        existing = _load(connection, key)
        if existing is not None:
            if canonical_json(existing) != canonical_json(document):
                raise LedgerConflict()
        else:
            current = _latest_nested(
                connection, observation.parent_intent_id, observation.coverage_group
            )
            if current is not None:
                if str(current.get("observed_at", "")) > observation.observed_at:
                    raise LedgerConflict()
                if tuple(current.get("child_broker_order_ids", ())) != tuple(
                    document["child_broker_order_ids"]
                ):
                    raise LedgerConflict()
            if not _insert_idempotency(connection, key, document):
                raise LedgerConflict()
        commit = getattr(savepoint, "commit", None)
        if not callable(commit):
            raise LedgerUnavailable()
        commit()
    except (LedgerConflict, LedgerRejected, LedgerUnavailable, DomainValidationError):
        _rollback(savepoint)
        raise
    except (psycopg.Error, SQLAlchemyError):
        _rollback(savepoint)
        raise LedgerUnavailable() from None
    return observation


def record_broker_child_terminal_observation(
    connection: object,
    observation: BrokerChildTerminalObservation,
) -> BrokerChildTerminalObservation:
    """Persist one broker-authoritative terminal child observation."""

    _require_policy()
    document = _terminal_document(observation)
    _require_transaction(connection)
    savepoint = _begin_savepoint(connection)
    try:
        parent = _require_parent(
            connection, observation.parent_intent_id, observation.parent_digest
        )
        _campaign_lock_from_parent(connection, parent)
        _require_unfrozen(connection, observation.parent_intent_id)
        _require_parent_identity(parent, observation)
        stored = _load(
            connection,
            _reservation_key(observation.parent_intent_id, observation.reservation_id),
        )
        if stored is None:
            raise LedgerConflict()
        if str(stored.get("broker_order_id", "")) != observation.broker_order_id:
            raise LedgerConflict()
        _require_terminal_durable_binding(connection, parent, observation)
        key = _terminal_key(
            observation.parent_intent_id,
            observation.reservation_id,
            observation.observation_id,
        )
        existing = _load(connection, key)
        if existing is not None:
            if canonical_json(existing) != canonical_json(document):
                raise LedgerConflict()
        else:
            current = _latest_terminal(
                connection, observation.parent_intent_id, observation.reservation_id
            )
            if current is not None:
                if str(current.get("observed_at", "")) > observation.observed_at:
                    raise LedgerConflict()
                if str(current.get("broker_status", "")) != observation.broker_status:
                    raise LedgerConflict()
            if not _insert_idempotency(connection, key, document):
                raise LedgerConflict()
        commit = getattr(savepoint, "commit", None)
        if not callable(commit):
            raise LedgerUnavailable()
        commit()
    except (LedgerConflict, LedgerRejected, LedgerUnavailable, DomainValidationError):
        _rollback(savepoint)
        raise
    except (psycopg.Error, SQLAlchemyError):
        _rollback(savepoint)
        raise LedgerUnavailable() from None
    return observation


def _require_provenance(value: str) -> None:
    if value == _OPERATIONAL_PROVENANCE:
        if not close_capacity_authenticated_producer():
            raise LedgerRejected()
        return
    if value == _DISPOSABLE_PROVENANCE and close_capacity_disposable_test_context():
        return
    raise LedgerRejected()


def _require_same_timestamp_progress(
    latest: dict[str, Any],
    observation: ChildBrokerObservation,
    incoming_fill: Decimal,
    current_fill: Decimal,
) -> None:
    if str(latest.get("observed_at", "")) != observation.observed_at:
        return
    latest_status = str(latest.get("broker_status", ""))
    if latest_status == observation.broker_status and incoming_fill == current_fill:
        return
    if incoming_fill > current_fill:
        return
    if observation.broker_status in _TERMINAL and incoming_fill == current_fill:
        return
    latest_rank = _LIVE_STATUS_RANK.get(latest_status)
    incoming_rank = _LIVE_STATUS_RANK.get(observation.broker_status)
    if (
        latest_rank is not None
        and incoming_rank is not None
        and incoming_rank > latest_rank
        and incoming_fill == current_fill
    ):
        return
    raise LedgerConflict()


def _durable_engine(connection: object) -> object | None:
    engine = getattr(connection, "engine", None)
    connect = getattr(engine, "connect", None)
    if engine is not None and callable(connect):
        return cast(object, engine)
    return None


def _nullpool_durable_engine(engine: object) -> object:
    url = getattr(engine, "url", None)
    if url is None:
        raise LedgerUnavailable()
    return create_engine(
        url,
        poolclass=NullPool,
        connect_args={"connect_timeout": 5},
    )


def _late_fill_freeze_document(parent_intent_id: str, broker_order_id: str) -> dict[str, Any]:
    return {
        "broker_order_id": broker_order_id,
        "kind": "CLOSE_CAPACITY_FREEZE",
        "mode": PAPER_MODE,
        "parent_intent_id": parent_intent_id,
        "reason": "LATE_FILL_AFTER_TERMINAL",
    }


def _write_late_fill_rows(
    connection: object,
    history_key: str,
    document: dict[str, Any],
    freeze_key: str,
    freeze: dict[str, Any],
) -> None:
    existing_history = _load(connection, history_key)
    if existing_history is not None:
        if canonical_json(existing_history) != canonical_json(document):
            raise LedgerConflict()
    elif not _insert_idempotency(connection, history_key, document):
        stored = _load(connection, history_key)
        if stored is None or canonical_json(stored) != canonical_json(document):
            raise LedgerConflict()
    existing_freeze = _load(connection, freeze_key)
    if existing_freeze is None:
        if not _insert_idempotency(connection, freeze_key, freeze):
            stored_freeze = _load(connection, freeze_key)
            if stored_freeze is None or canonical_json(stored_freeze) != canonical_json(freeze):
                raise LedgerConflict()
    elif canonical_json(existing_freeze) != canonical_json(freeze):
        raise LedgerConflict()


def _confirm_late_fill_durable(
    engine: object,
    history_key: str,
    document: dict[str, Any],
    freeze_key: str,
    freeze: dict[str, Any],
) -> None:
    connect = getattr(engine, "connect", None)
    if not callable(connect):
        raise LedgerUnavailable()
    with connect() as confirmation:
        transaction = confirmation.begin()
        try:
            stored_history = _load(confirmation, history_key)
            stored_freeze = _load(confirmation, freeze_key)
            if stored_history is None or stored_freeze is None:
                raise LedgerUnavailable()
            if canonical_json(stored_history) != canonical_json(document):
                raise LedgerConflict()
            if canonical_json(stored_freeze) != canonical_json(freeze):
                raise LedgerConflict()
        finally:
            rollback = getattr(transaction, "rollback", None)
            if callable(rollback):
                rollback()


def _persist_late_fill_on_engine(
    engine: object,
    history_key: str,
    document: dict[str, Any],
    freeze_key: str,
    freeze: dict[str, Any],
) -> None:
    durable_engine = _nullpool_durable_engine(engine)
    connect = getattr(durable_engine, "connect", None)
    dispose = getattr(durable_engine, "dispose", None)
    if not callable(connect):
        raise LedgerUnavailable()
    committed = False
    try:
        try:
            with connect() as durable:
                transaction = durable.begin()
                try:
                    _write_late_fill_rows(durable, history_key, document, freeze_key, freeze)
                    commit = getattr(transaction, "commit", None)
                    if not callable(commit):
                        raise LedgerUnavailable()
                    commit()
                    committed = True
                except (LedgerConflict, LedgerRejected, LedgerUnavailable, DomainValidationError):
                    rollback = getattr(transaction, "rollback", None)
                    if callable(rollback):
                        rollback()
                    raise
                except (psycopg.Error, SQLAlchemyError):
                    rollback = getattr(transaction, "rollback", None)
                    if callable(rollback):
                        rollback()
                    raise LedgerUnavailable() from None
        except (LedgerConflict, LedgerRejected, LedgerUnavailable):
            if not committed:
                try:
                    _confirm_late_fill_durable(
                        durable_engine, history_key, document, freeze_key, freeze
                    )
                    return
                except (LedgerConflict, LedgerRejected, LedgerUnavailable):
                    raise
            raise
        except (psycopg.Error, SQLAlchemyError):
            try:
                _confirm_late_fill_durable(
                    durable_engine, history_key, document, freeze_key, freeze
                )
                return
            except (LedgerConflict, LedgerRejected, LedgerUnavailable):
                raise LedgerUnavailable() from None
        _confirm_late_fill_durable(durable_engine, history_key, document, freeze_key, freeze)
    finally:
        if callable(dispose):
            dispose()


def _persist_late_fill_in_memory(
    connection: object,
    history_key: str,
    document: dict[str, Any],
    freeze_key: str,
    freeze: dict[str, Any],
) -> bool:
    published = getattr(connection, "published", None)
    working = getattr(connection, "idempotency", None)
    published_rows = getattr(published, "idempotency", None)
    if not isinstance(published_rows, dict) or not isinstance(working, dict):
        return False
    _write_late_fill_rows(connection, history_key, document, freeze_key, freeze)
    for key in (history_key, freeze_key):
        if key in working:
            published_rows[key] = copy.deepcopy(working[key])
    return True


def _persist_late_fill_durably(
    connection: object,
    history_key: str,
    document: dict[str, Any],
    parent_intent_id: str,
    broker_order_id: str,
) -> None:
    freeze_key = _freeze_key(parent_intent_id)
    freeze = _late_fill_freeze_document(parent_intent_id, broker_order_id)
    engine = _durable_engine(connection)
    if engine is not None:
        _persist_late_fill_on_engine(engine, history_key, document, freeze_key, freeze)
        return
    if _persist_late_fill_in_memory(connection, history_key, document, freeze_key, freeze):
        return
    raise LedgerUnavailable()


def _require_quantity(value: Decimal) -> str:
    try:
        encoded = canonical_decimal(value)
    except DomainValidationError:
        raise LedgerRejected() from None
    if value <= 0 or encoded == "":
        raise LedgerRejected()
    return encoded


def _child_document(observation: ChildBrokerObservation) -> dict[str, Any]:
    if type(observation) is not ChildBrokerObservation:
        raise LedgerRejected()
    if not _TOKEN_PARENT.fullmatch(observation.observation_id):
        raise LedgerRejected()
    if not _TOKEN_PARENT.fullmatch(observation.parent_intent_id):
        raise LedgerRejected()
    if not _TOKEN_PARENT.fullmatch(observation.client_order_id):
        raise LedgerRejected()
    if not _TOKEN_PARENT.fullmatch(observation.instrument_id):
        raise LedgerRejected()
    if not _DIGEST.fullmatch(observation.parent_digest) or not _DIGEST.fullmatch(
        observation.account_binding
    ):
        raise LedgerRejected()
    if not _BROKER.fullmatch(observation.parent_broker_order_id):
        raise LedgerRejected()
    if not _BROKER.fullmatch(observation.broker_order_id):
        raise LedgerRejected()
    if observation.broker_order_id == observation.parent_broker_order_id:
        raise LedgerRejected()
    if observation.environment != AUTHORIZED_ENVIRONMENT:
        raise LedgerRejected()
    if not _SYMBOL.fullmatch(observation.symbol):
        raise LedgerRejected()
    if observation.side != "SELL":
        raise LedgerRejected()
    _require_provenance(observation.provenance)
    status = _optional_broker_status(observation.broker_status)
    if status not in _CHILD_STATUSES:
        raise LedgerRejected()
    observed = _optional_observed_at(observation.observed_at)
    if observed == "":
        raise LedgerRejected()
    quantity = _require_quantity(observation.quantity)
    try:
        filled = canonical_decimal(observation.fill_quantity)
    except DomainValidationError:
        raise LedgerRejected() from None
    if observation.fill_quantity < 0 or filled == "":
        raise LedgerRejected()
    if observation.fill_quantity > observation.quantity:
        raise LedgerRejected()
    if status == "filled" and observation.fill_quantity != observation.quantity:
        raise LedgerRejected()
    return {
        "account_binding": observation.account_binding,
        "broker_order_id": observation.broker_order_id,
        "broker_status": status,
        "client_order_id": observation.client_order_id,
        "environment": observation.environment,
        "fill_quantity": filled,
        "instrument_id": observation.instrument_id,
        "kind": "CHILD_BROKER_OBSERVATION",
        "mode": PAPER_MODE,
        "observation_id": observation.observation_id,
        "observed_at": observed,
        "parent_broker_order_id": observation.parent_broker_order_id,
        "parent_digest": observation.parent_digest,
        "parent_intent_id": observation.parent_intent_id,
        "provenance": observation.provenance,
        "quantity": quantity,
        "side": observation.side,
        "symbol": observation.symbol,
    }


def _nested_document(observation: NestedBrokerObservation) -> dict[str, Any]:
    if type(observation) is not NestedBrokerObservation:
        raise LedgerRejected()
    if not _TOKEN_PARENT.fullmatch(observation.observation_id):
        raise LedgerRejected()
    if not _TOKEN_PARENT.fullmatch(observation.parent_intent_id):
        raise LedgerRejected()
    if not _TOKEN_PARENT.fullmatch(observation.instrument_id):
        raise LedgerRejected()
    if not _DIGEST.fullmatch(observation.parent_digest) or not _DIGEST.fullmatch(
        observation.account_binding
    ):
        raise LedgerRejected()
    if not _BROKER.fullmatch(observation.parent_broker_order_id):
        raise LedgerRejected()
    if observation.environment != AUTHORIZED_ENVIRONMENT:
        raise LedgerRejected()
    if not _SYMBOL.fullmatch(observation.symbol):
        raise LedgerRejected()
    if observation.parent_side != "BUY" or observation.child_side != "SELL":
        raise LedgerRejected()
    if observation.parent_broker_status != "filled":
        raise LedgerRejected()
    if observation.order_class not in _ORDER_CLASSES:
        raise LedgerRejected()
    _require_provenance(observation.provenance)
    observed = _optional_observed_at(observation.observed_at)
    parent_observed = _optional_observed_at(observation.parent_observed_at)
    if observed == "" or parent_observed == "":
        raise LedgerRejected()
    if observed < parent_observed:
        raise LedgerRejected()
    quantity = _require_quantity(observation.quantity)
    children = tuple(observation.child_broker_order_ids)
    clients = tuple(observation.child_client_order_ids)
    if len(children) != len(clients) or len(set(children)) != len(children):
        raise LedgerRejected()
    if observation.parent_broker_order_id in children:
        raise LedgerRejected()
    for child in children:
        if not _BROKER.fullmatch(child):
            raise LedgerRejected()
    for client in clients:
        if not _TOKEN_PARENT.fullmatch(client):
            raise LedgerRejected()
    if observation.order_class == "oco":
        if observation.coverage_group != observation.parent_broker_order_id:
            raise LedgerRejected()
        if len(children) != 2:
            raise LedgerRejected()
    elif observation.order_class == "bracket":
        if observation.coverage_group != "":
            raise LedgerRejected()
        if len(children) != 2:
            raise LedgerRejected()
    elif observation.coverage_group != "":
        raise LedgerRejected()
    return {
        "account_binding": observation.account_binding,
        "child_broker_order_ids": list(children),
        "child_client_order_ids": list(clients),
        "child_side": observation.child_side,
        "coverage_group": observation.coverage_group,
        "environment": observation.environment,
        "instrument_id": observation.instrument_id,
        "kind": "NESTED_BROKER_OBSERVATION",
        "mode": PAPER_MODE,
        "observation_id": observation.observation_id,
        "observed_at": observed,
        "order_class": observation.order_class,
        "parent_broker_order_id": observation.parent_broker_order_id,
        "parent_broker_status": observation.parent_broker_status,
        "parent_digest": observation.parent_digest,
        "parent_intent_id": observation.parent_intent_id,
        "parent_observed_at": parent_observed,
        "parent_side": observation.parent_side,
        "provenance": observation.provenance,
        "quantity": quantity,
        "symbol": observation.symbol,
    }


def _terminal_document(observation: BrokerChildTerminalObservation) -> dict[str, Any]:
    if type(observation) is not BrokerChildTerminalObservation:
        raise LedgerRejected()
    if not _TOKEN_PARENT.fullmatch(observation.observation_id):
        raise LedgerRejected()
    if not _TOKEN_PARENT.fullmatch(observation.parent_intent_id):
        raise LedgerRejected()
    if not _TOKEN_PARENT.fullmatch(observation.reservation_id):
        raise LedgerRejected()
    if not _TOKEN_PARENT.fullmatch(observation.instrument_id):
        raise LedgerRejected()
    if not _DIGEST.fullmatch(observation.parent_digest) or not _DIGEST.fullmatch(
        observation.account_binding
    ):
        raise LedgerRejected()
    if not _BROKER.fullmatch(observation.broker_order_id):
        raise LedgerRejected()
    if not _BROKER.fullmatch(observation.parent_broker_order_id):
        raise LedgerRejected()
    if observation.environment != AUTHORIZED_ENVIRONMENT:
        raise LedgerRejected()
    if not _SYMBOL.fullmatch(observation.symbol):
        raise LedgerRejected()
    if observation.side != "SELL":
        raise LedgerRejected()
    _require_provenance(observation.provenance)
    status = _optional_broker_status(observation.broker_status)
    if status not in _TERMINAL:
        raise LedgerRejected()
    observed = _optional_observed_at(observation.observed_at)
    if observed == "":
        raise LedgerRejected()
    quantity = _require_quantity(observation.quantity)
    try:
        frozen = canonical_decimal(observation.frozen_fill_quantity)
    except DomainValidationError:
        raise LedgerRejected() from None
    if observation.frozen_fill_quantity < 0 or frozen == "":
        raise LedgerRejected()
    if observation.frozen_fill_quantity > observation.quantity:
        raise LedgerRejected()
    if status == "filled" and observation.frozen_fill_quantity != observation.quantity:
        raise LedgerRejected()
    return {
        "account_binding": observation.account_binding,
        "broker_order_id": observation.broker_order_id,
        "broker_status": status,
        "environment": observation.environment,
        "frozen_fill_quantity": frozen,
        "instrument_id": observation.instrument_id,
        "kind": "BROKER_CHILD_TERMINAL",
        "mode": PAPER_MODE,
        "observation_id": observation.observation_id,
        "observed_at": observed,
        "parent_broker_order_id": observation.parent_broker_order_id,
        "parent_digest": observation.parent_digest,
        "parent_intent_id": observation.parent_intent_id,
        "provenance": observation.provenance,
        "quantity": quantity,
        "reservation_id": observation.reservation_id,
        "side": observation.side,
        "symbol": observation.symbol,
    }


def _require_reservation_coverage(
    connection: object, parent: dict[str, Any], reservation: CloseReservation
) -> bool:
    if parent.get("account_binding") != reservation.account_binding:
        raise LedgerConflict()
    if reservation.coverage_group == "":
        if reservation.coverage_verified:
            raise LedgerRejected()
        return False
    evidence = _latest_native_coverage(
        connection, reservation.parent_intent_id, reservation.coverage_group
    )
    if evidence is None or str(evidence.get("order_class", "")) not in _NATIVE_GROUP_CLASSES:
        raise LedgerConflict()
    if str(evidence.get("parent_broker_order_id", "")) != reservation.coverage_group:
        raise LedgerConflict()
    if str(evidence.get("account_binding", "")) != reservation.account_binding:
        raise LedgerConflict()
    children = tuple(str(item) for item in evidence.get("child_broker_order_ids", ()))
    if reservation.broker_order_id not in children:
        raise LedgerConflict()
    if reservation.coverage_verified is not True:
        raise LedgerConflict()
    if not _child_receipts_complete(connection, reservation.parent_intent_id, children):
        raise LedgerConflict()
    return True


def _group_coverage_proven(
    connection: object,
    parent_intent_id: str,
    group: str,
    document: dict[str, Any],
) -> bool:
    if group == "":
        return False
    evidence = _latest_native_coverage(connection, parent_intent_id, group)
    if evidence is None or str(evidence.get("order_class", "")) not in _NATIVE_GROUP_CLASSES:
        return False
    if str(evidence.get("parent_broker_order_id", "")) != group:
        return False
    if str(evidence.get("account_binding", "")) != str(document.get("account_binding", "")):
        return False
    children = tuple(str(item) for item in evidence.get("child_broker_order_ids", ()))
    if str(document.get("broker_order_id", "")) not in children:
        return False
    return _child_receipts_complete(connection, parent_intent_id, children)


def _require_terminal_release_proof(
    connection: object,
    reservation: CloseReservation,
    *,
    broker_status: str,
    observation_id: str,
) -> None:
    latest = _latest_terminal(
        connection, reservation.parent_intent_id, reservation.reservation_id
    )
    if latest is None:
        raise LedgerConflict()
    if str(latest.get("observation_id", "")) != observation_id:
        raise LedgerConflict()
    if str(latest.get("broker_status", "")) != broker_status:
        raise LedgerConflict()
    if str(latest.get("broker_order_id", "")) != reservation.broker_order_id:
        raise LedgerConflict()
    if str(latest.get("account_binding", "")) != reservation.account_binding:
        raise LedgerConflict()
    child = _latest_child(connection, reservation.parent_intent_id, reservation.broker_order_id)
    if child is None:
        raise LedgerConflict()
    if str(child.get("broker_status", "")) != broker_status:
        raise LedgerConflict()
    if Decimal(str(child.get("fill_quantity", "0"))) != Decimal(
        str(latest.get("frozen_fill_quantity", "0"))
    ):
        raise LedgerConflict()


def _require_close_fill_consistency(connection: object, parent_intent_id: str) -> None:
    for document in _close_documents(connection, parent_intent_id):
        intent_id = str(document["intent_id"])
        current = Decimal(_current_fill_quantity(connection, intent_id) or "0")
        for reservation in _reservation_documents(connection, parent_intent_id):
            latest = _latest_terminal(
                connection, parent_intent_id, str(reservation.get("reservation_id", ""))
            )
            if latest is None:
                continue
            if str(latest.get("broker_status", "")) not in {"canceled", "expired", "rejected"}:
                continue
            frozen = Decimal(str(latest.get("frozen_fill_quantity", "0")))
            child = _latest_child(
                connection, parent_intent_id, str(reservation.get("broker_order_id", ""))
            )
            child_fill = Decimal(str(child.get("fill_quantity", "0"))) if child else Decimal("0")
            if (current > frozen or child_fill > frozen) and str(
                reservation.get("broker_order_id", "")
            ) == str(_latest_observation(connection, intent_id).get("broker_order_id", "")):
                raise LedgerConflict()
            if child is not None and child_fill > frozen:
                raise LedgerConflict()


def _require_parent_identity(
    parent: dict[str, Any],
    observation: ChildBrokerObservation | NestedBrokerObservation | BrokerChildTerminalObservation,
) -> None:
    if parent.get("account_binding") != observation.account_binding:
        raise LedgerConflict()
    if parent.get("environment") != observation.environment:
        raise LedgerConflict()
    if parent.get("symbol") != observation.symbol:
        raise LedgerConflict()
    if parent.get("instrument_id") != observation.instrument_id:
        raise LedgerConflict()


def _sibling_filled_quantity(
    connection: object, parent_intent_id: str, broker_order_id: str
) -> Decimal:
    seen: set[str] = set()
    total = Decimal("0")
    for document in _range_documents(connection, f"v1:paper_cchh:{parent_intent_id}:"):
        sibling_id = str(document.get("broker_order_id", ""))
        if sibling_id in {"", broker_order_id} or sibling_id in seen:
            continue
        latest = _latest_child(connection, parent_intent_id, sibling_id)
        if latest is None:
            continue
        seen.add(sibling_id)
        total += Decimal(str(latest.get("fill_quantity", "0")))
    return total


def _require_child_protective_quantity(
    connection: object,
    parent_intent_id: str,
    observation: ChildBrokerObservation,
    filled: Decimal,
) -> None:
    if observation.quantity > filled:
        raise LedgerConflict()
    if observation.quantity == filled:
        return
    sibling_filled = _sibling_filled_quantity(
        connection, parent_intent_id, observation.broker_order_id
    )
    if sibling_filled <= 0:
        raise LedgerConflict()
    if observation.broker_status in {"canceled", "expired", "rejected"}:
        return
    remaining = filled - sibling_filled
    if remaining <= 0 or observation.quantity != remaining:
        raise LedgerConflict()


def _require_known_nested_child(
    connection: object, parent_intent_id: str, broker_order_id: str
) -> None:
    nested_docs = list(_range_documents(connection, f"v1:paper_cnst:{parent_intent_id}:"))
    if not nested_docs:
        return
    allowed: set[str] = set()
    for document in nested_docs:
        allowed.update(str(item) for item in document.get("child_broker_order_ids", ()))
    if broker_order_id not in allowed:
        raise LedgerConflict()


def _require_parent_observation_binding(
    connection: object,
    parent: dict[str, Any],
    observation: ChildBrokerObservation | NestedBrokerObservation,
) -> None:
    _require_parent_identity(parent, observation)
    parent_id = str(parent["intent_id"])
    if _current_outcome(connection, parent_id) != "FILL":
        raise LedgerConflict()
    latest = _latest_observation(connection, parent_id)
    stored_broker = str(latest.get("broker_order_id", "") or parent.get("broker_order_id", ""))
    if stored_broker == "" or stored_broker != observation.parent_broker_order_id:
        raise LedgerConflict()
    filled = Decimal(_current_fill_quantity(connection, parent_id) or "0")
    if filled <= 0:
        raise LedgerConflict()
    if isinstance(observation, NestedBrokerObservation):
        if observation.quantity != filled:
            raise LedgerConflict()
    else:
        _require_child_protective_quantity(connection, parent_id, observation, filled)
    parent_observed = str(latest.get("observed_at", ""))
    claimed_parent_observed = (
        observation.parent_observed_at
        if isinstance(observation, NestedBrokerObservation)
        else parent_observed
    )
    if parent_observed != "" and claimed_parent_observed != parent_observed:
        raise LedgerConflict()
    if parent_observed != "" and observation.observed_at < parent_observed:
        raise LedgerConflict()
    parent_status = (
        observation.parent_broker_status
        if isinstance(observation, NestedBrokerObservation)
        else "filled"
    )
    stored_status = str(latest.get("broker_status", "") or "filled")
    if parent_status != "filled" or stored_status not in {"", "filled"}:
        raise LedgerConflict()


def _require_nested_child_receipts(
    connection: object, observation: NestedBrokerObservation
) -> None:
    for broker_id, client_id in zip(
        observation.child_broker_order_ids,
        observation.child_client_order_ids,
        strict=True,
    ):
        child = _latest_child(connection, observation.parent_intent_id, broker_id)
        if child is None:
            raise LedgerConflict()
        if str(child.get("client_order_id", "")) != client_id:
            raise LedgerConflict()
        if str(child.get("parent_broker_order_id", "")) != observation.parent_broker_order_id:
            raise LedgerConflict()
        if str(child.get("account_binding", "")) != observation.account_binding:
            raise LedgerConflict()
        if str(child.get("symbol", "")) != observation.symbol:
            raise LedgerConflict()
        if str(child.get("environment", "")) != observation.environment:
            raise LedgerConflict()
        child_quantity = Decimal(str(child.get("quantity", "0")))
        if child_quantity <= 0 or child_quantity > observation.quantity:
            raise LedgerConflict()
        if str(child.get("observed_at", "")) > observation.observed_at:
            raise LedgerConflict()


def _child_receipts_complete(
    connection: object, parent_intent_id: str, children: tuple[str, ...]
) -> bool:
    if len(children) != 2:
        return False
    for broker_id in children:
        if _latest_child(connection, parent_intent_id, broker_id) is None:
            return False
    return True


def _require_terminal_durable_binding(
    connection: object,
    parent: dict[str, Any],
    observation: BrokerChildTerminalObservation,
) -> None:
    latest_parent = _latest_observation(connection, str(parent["intent_id"]))
    stored_parent_broker = str(
        latest_parent.get("broker_order_id", "") or parent.get("broker_order_id", "")
    )
    if stored_parent_broker != observation.parent_broker_order_id:
        raise LedgerConflict()
    child = _latest_child(connection, observation.parent_intent_id, observation.broker_order_id)
    if child is None:
        raise LedgerConflict()
    if str(child.get("broker_status", "")) != observation.broker_status:
        raise LedgerConflict()
    if Decimal(str(child.get("fill_quantity", "0"))) != observation.frozen_fill_quantity:
        raise LedgerConflict()
    if str(child.get("observed_at", "")) > observation.observed_at:
        raise LedgerConflict()
    if str(child.get("account_binding", "")) != observation.account_binding:
        raise LedgerConflict()
    close_intent = _close_intent_for_broker(
        connection, observation.parent_intent_id, observation.broker_order_id
    )
    if close_intent is None:
        return
    close_id = str(close_intent["intent_id"])
    if _current_outcome(connection, close_id) == "UNKNOWN":
        raise LedgerConflict()
    latest_close = _latest_observation(connection, close_id)
    close_broker = str(latest_close.get("broker_order_id", ""))
    if close_broker not in {"", observation.broker_order_id}:
        raise LedgerConflict()
    close_status = str(latest_close.get("broker_status", ""))
    close_fill = Decimal(_current_fill_quantity(connection, close_id) or "0")
    if close_fill > observation.frozen_fill_quantity:
        raise LedgerConflict()
    if close_status in _TERMINAL and close_status != observation.broker_status:
        raise LedgerConflict()
    if observation.broker_status == "filled" and close_fill != observation.quantity:
        raise LedgerConflict()
    if close_status == "" and close_fill == 0 and observation.broker_status == "filled":
        raise LedgerConflict()


def _close_intent_for_broker(
    connection: object, parent_intent_id: str, broker_order_id: str
) -> dict[str, Any] | None:
    for document in _close_documents(connection, parent_intent_id):
        latest = _latest_observation(connection, str(document["intent_id"]))
        if str(latest.get("broker_order_id", "")) == broker_order_id:
            return document
    return None


def _latest_child(
    connection: object, parent_intent_id: str, broker_order_id: str
) -> dict[str, Any] | None:
    found = [
        document
        for document in _range_documents(
            connection, f"v1:paper_cchh:{parent_intent_id}:"
        )
        if document.get("kind") == "CHILD_BROKER_OBSERVATION"
        and str(document.get("broker_order_id", "")) == broker_order_id
    ]
    if not found:
        stored = _load(connection, _child_key(parent_intent_id, broker_order_id))
        return stored
    return max(found, key=lambda item: str(item.get("observed_at", "")))


def _latest_nested(
    connection: object, parent_intent_id: str, coverage_group: str
) -> dict[str, Any] | None:
    found = [
        document
        for document in _range_documents(connection, f"v1:paper_cnst:{parent_intent_id}:")
        if document.get("kind") == "NESTED_BROKER_OBSERVATION"
        and str(document.get("coverage_group", "")) == coverage_group
    ]
    if not found:
        return None
    return max(found, key=lambda item: str(item.get("observed_at", "")))


def _latest_native_coverage(
    connection: object, parent_intent_id: str, coverage_group: str
) -> dict[str, Any] | None:
    if coverage_group == "":
        return None
    evidence = _latest_nested(connection, parent_intent_id, coverage_group)
    if evidence is not None:
        return evidence
    found = [
        document
        for document in _range_documents(connection, f"v1:paper_cnst:{parent_intent_id}:")
        if document.get("kind") == "NESTED_BROKER_OBSERVATION"
        and str(document.get("order_class", "")) == "bracket"
        and str(document.get("coverage_group", "")) == ""
        and str(document.get("parent_broker_order_id", "")) == coverage_group
    ]
    if not found:
        return None
    return max(found, key=lambda item: str(item.get("observed_at", "")))


def _latest_terminal(
    connection: object, parent_intent_id: str, reservation_id: str
) -> dict[str, Any] | None:
    found = [
        document
        for document in _range_documents(
            connection, f"v1:paper_ctrm:{parent_intent_id}:"
        )
        if document.get("kind") == "BROKER_CHILD_TERMINAL"
        and str(document.get("reservation_id", "")) == reservation_id
    ]
    if not found:
        return None
    return max(found, key=lambda item: str(item.get("observed_at", "")))


def _freeze_key(parent_intent_id: str) -> str:
    return idempotency_key("paper_cfrz", parent_intent_id, {"kind": "CLOSE_CAPACITY_FREEZE"})


def _child_key(parent_intent_id: str, broker_order_id: str) -> str:
    return idempotency_key(
        "paper_cchd",
        parent_intent_id,
        {"broker_order_id": broker_order_id},
    )


def _child_history_key(
    parent_intent_id: str, broker_order_id: str, observation_id: str
) -> str:
    return idempotency_key(
        "paper_cchh",
        parent_intent_id,
        {"broker_order_id": broker_order_id, "observation_id": observation_id},
    )


def _nested_key(parent_intent_id: str, observation_id: str) -> str:
    return idempotency_key(
        "paper_cnst",
        parent_intent_id,
        {"observation_id": observation_id},
    )


def _terminal_key(parent_intent_id: str, reservation_id: str, observation_id: str) -> str:
    return idempotency_key(
        "paper_ctrm",
        parent_intent_id,
        {"observation_id": observation_id, "reservation_id": reservation_id},
    )


def _load_required_close(connection: object, key: str) -> dict[str, Any]:
    stored = _load(connection, key)
    if stored is None:
        raise LedgerUnavailable()
    return stored
