"""Durable PAPER fill-price observations on revision-0004 tables.

This module does not invent missing averages, open a socket, or authorize
submission. Historical AAPL observed prices remain separate evidence until a
governed import procedure is accepted.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import psycopg
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from swingtrade.domain import DomainValidationError
from swingtrade.execution_ledger import LedgerConflict, LedgerRejected, LedgerUnavailable
from swingtrade.execution_ledger_paper import (
    PAPER_MODE,
    _begin_savepoint,
    _execute,
    _find_intent,
    _insert_idempotency,
    _load,
    _optional_broker_order_id,
    _optional_broker_status,
    _optional_observed_at,
    _require_transaction,
    _rollback,
)
from swingtrade.idempotency import canonical_json, idempotency_key
from swingtrade.persistence import IdempotencyRow, canonical_decimal

CONTRACT_VERSION = "lane4.execution_economics.2"
_TOKEN = re.compile(r"^[a-z][a-z0-9_]{7,63}$")
_DIGEST = re.compile(r"^[0-9a-f]{64}$")
_ROLES = frozenset({"ENTRY", "EXIT"})
_KINDS = frozenset({"CUMULATIVE_AVERAGE", "INDIVIDUAL_FILL"})
_PROVENANCE = frozenset({"BROKER_OBSERVATION", "DISPOSABLE_TEST_OBSERVATION"})
_TERMINAL = frozenset({"filled", "rejected", "canceled", "expired"})


@dataclass(frozen=True)
class FillPriceObservation:
    intent_id: str
    digest: str
    broker_order_id: str
    client_order_id: str
    role: str
    side: str
    quantity: Decimal
    order_type: str
    cumulative_fill_quantity: Decimal
    filled_avg_price: Decimal | None
    observed_at: str
    broker_status: str
    account_binding: str
    observation_kind: str = "CUMULATIVE_AVERAGE"
    provenance: str = "BROKER_OBSERVATION"
    individual_fill_price: Decimal | None = None


@dataclass(frozen=True)
class FillPriceApplyResult:
    intent_id: str
    inserted: bool
    replay: bool
    conflict: bool
    cumulative_fill_quantity: str
    filled_avg_price: str
    broker_status: str
    realized_pnl: str
    incremental_notional: str
    authorizes_submission: bool


@dataclass(frozen=True)
class TerminalEconomics:
    intent_id: str
    role: str
    cumulative_fill_quantity: str
    filled_avg_price: str
    broker_status: str
    observation_count: int
    conflict: bool
    realized_pnl: str
    incremental_notional: str
    authorizes_submission: bool


def record_fill_price_observation(
    connection: object,
    observation: FillPriceObservation,
) -> FillPriceApplyResult:
    """Append one identity-bound broker fill observation. Replay is idempotent."""

    document = _observation_document(observation)
    _require_transaction(connection)
    savepoint = _begin_savepoint(connection)
    inserted = False
    replay = False
    conflicted = False
    latest: dict[str, Any] = document
    pnl = ""
    try:
        found = _find_intent(connection, observation.intent_id)
        if found is None or found.get("digest") != observation.digest:
            raise LedgerConflict()
        if found.get("account_binding") != observation.account_binding:
            raise LedgerConflict()
        if found.get("client_order_id") != observation.client_order_id:
            raise LedgerConflict()
        if found.get("side") != observation.side:
            raise LedgerConflict()
        if Decimal(str(found["quantity"])) != observation.quantity:
            raise LedgerConflict()
        if str(found.get("order_type", "limit")) != observation.order_type:
            raise LedgerConflict()
        if _conflict_recorded(connection, observation.intent_id):
            raise LedgerConflict()
        current = _latest_observation(connection, observation.intent_id)
        key = _observation_key(
            observation.intent_id,
            observation.broker_order_id,
            canonical_decimal(observation.cumulative_fill_quantity),
            observation.observed_at,
        )
        existing = _load(connection, key)
        if existing is not None:
            if canonical_json(existing) != canonical_json(document):
                _record_conflict(connection, observation.intent_id, document, existing)
                conflicted = True
            else:
                replay = True
        else:
            if current is not None:
                try:
                    _require_progression(current, document)
                except LedgerConflict:
                    _record_conflict(connection, observation.intent_id, document, current)
                    conflicted = True
            if not conflicted:
                if not _insert_idempotency(connection, key, document):
                    stored = _load(connection, key)
                    if stored is None or canonical_json(stored) != canonical_json(document):
                        raise LedgerConflict()
                    replay = True
                else:
                    inserted = True
        if conflicted:
            latest = current or document
            pnl = ""
        else:
            latest = _latest_observation(connection, observation.intent_id) or document
            pnl = _realized_pnl(connection, found, latest)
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
    if conflicted:
        raise LedgerConflict()
    return FillPriceApplyResult(
        intent_id=observation.intent_id,
        inserted=inserted,
        replay=replay,
        conflict=False,
        cumulative_fill_quantity=str(latest.get("cumulative_fill_quantity", "")),
        filled_avg_price=str(latest.get("filled_avg_price", "")),
        broker_status=str(latest.get("broker_status", "")),
        realized_pnl=pnl,
        incremental_notional=_incremental_notional(connection, observation.intent_id),
        authorizes_submission=False,
    )


def recover_terminal_economics(
    connection: object,
    intent_id: str,
    digest: str,
) -> TerminalEconomics:
    """Reconstruct terminal fill economics after restart. This does not write."""

    if not _TOKEN.fullmatch(intent_id) or not _DIGEST.fullmatch(digest):
        raise LedgerRejected()
    _require_transaction(connection)
    found = _find_intent(connection, intent_id)
    if found is None or found.get("digest") != digest:
        raise LedgerConflict()
    observations = _select_observations(connection, intent_id)
    latest = _latest_from(observations) or {}
    role = "ENTRY" if found.get("side") == "BUY" else "EXIT"
    return TerminalEconomics(
        intent_id=intent_id,
        role=role,
        cumulative_fill_quantity=str(latest.get("cumulative_fill_quantity", "")),
        filled_avg_price=str(latest.get("filled_avg_price", "")),
        broker_status=str(latest.get("broker_status", "")),
        observation_count=len(observations),
        conflict=_conflict_recorded(connection, intent_id),
        realized_pnl=_realized_pnl(connection, found, latest),
        incremental_notional=_incremental_notional(connection, intent_id),
        authorizes_submission=False,
    )


def _observation_document(observation: FillPriceObservation) -> dict[str, Any]:
    if type(observation) is not FillPriceObservation:
        raise LedgerRejected()
    if not _TOKEN.fullmatch(observation.intent_id):
        raise LedgerRejected()
    if not _DIGEST.fullmatch(observation.digest) or not _DIGEST.fullmatch(
        observation.account_binding
    ):
        raise LedgerRejected()
    if observation.role not in _ROLES or observation.side not in {"BUY", "SELL"}:
        raise LedgerRejected()
    if observation.order_type not in {"limit", "market"}:
        raise LedgerRejected()
    if observation.observation_kind not in _KINDS or observation.provenance not in _PROVENANCE:
        raise LedgerRejected()
    broker_id = _optional_broker_order_id(observation.broker_order_id)
    status = _optional_broker_status(observation.broker_status)
    observed = _optional_observed_at(observation.observed_at)
    if broker_id == "" or status == "" or observed == "":
        raise LedgerRejected()
    if not _TOKEN.fullmatch(observation.client_order_id):
        raise LedgerRejected()
    try:
        quantity = canonical_decimal(observation.quantity)
        cumulative = canonical_decimal(observation.cumulative_fill_quantity)
        average = (
            ""
            if observation.filled_avg_price is None
            else canonical_decimal(observation.filled_avg_price)
        )
        individual = (
            ""
            if observation.individual_fill_price is None
            else canonical_decimal(observation.individual_fill_price)
        )
    except DomainValidationError:
        raise LedgerRejected() from None
    if observation.quantity <= 0 or observation.cumulative_fill_quantity < 0:
        raise LedgerRejected()
    if observation.cumulative_fill_quantity > observation.quantity:
        raise LedgerConflict()
    if observation.filled_avg_price is not None and observation.filled_avg_price <= 0:
        raise LedgerRejected()
    if observation.cumulative_fill_quantity == 0 and observation.filled_avg_price is not None:
        raise LedgerRejected()
    if (
        observation.observation_kind == "INDIVIDUAL_FILL"
        and observation.filled_avg_price is not None
    ):
        raise LedgerRejected()
    if (
        observation.observation_kind == "CUMULATIVE_AVERAGE"
        and observation.individual_fill_price is not None
    ):
        raise LedgerRejected()
    if observation.individual_fill_price is not None and observation.individual_fill_price <= 0:
        raise LedgerRejected()
    return {
        "account_binding": observation.account_binding,
        "broker_order_id": broker_id,
        "broker_status": status,
        "client_order_id": observation.client_order_id,
        "cumulative_fill_quantity": cumulative,
        "digest": observation.digest,
        "filled_avg_price": average,
        "intent_id": observation.intent_id,
        "kind": "FILL_PRICE",
        "mode": PAPER_MODE,
        "observation_kind": observation.observation_kind,
        "observed_at": observed,
        "order_type": observation.order_type,
        "provenance": observation.provenance,
        "quantity": quantity,
        "role": observation.role,
        "side": observation.side,
        "individual_fill_price": individual,
    }


def _require_progression(current: dict[str, Any], proposed: dict[str, Any]) -> None:
    if current.get("broker_order_id") != proposed.get("broker_order_id"):
        raise LedgerConflict()
    previous_qty = Decimal(str(current.get("cumulative_fill_quantity", "0")))
    next_qty = Decimal(str(proposed.get("cumulative_fill_quantity", "0")))
    if next_qty < previous_qty:
        raise LedgerConflict()
    previous_at = str(current.get("observed_at", ""))
    next_at = str(proposed.get("observed_at", ""))
    if next_at < previous_at:
        raise LedgerConflict()
    if next_at == previous_at and next_qty != previous_qty:
        raise LedgerConflict()
    if str(proposed.get("broker_status", "")) == "canceled" and next_qty > previous_qty:
        raise LedgerConflict()
    previous_avg = str(current.get("filled_avg_price", ""))
    next_avg = str(proposed.get("filled_avg_price", ""))
    if next_qty == previous_qty and previous_avg not in {"", next_avg} and next_avg != "":
        raise LedgerConflict()
    previous_status = str(current.get("broker_status", ""))
    next_status = str(proposed.get("broker_status", ""))
    if previous_status in _TERMINAL and next_status != previous_status:
        if not (previous_status == "filled" and next_status == "filled"):
            if next_qty == previous_qty and next_avg in {"", previous_avg}:
                return
            raise LedgerConflict()


def _realized_pnl(connection: object, found: dict[str, Any], latest: dict[str, Any]) -> str:
    if found.get("side") != "SELL":
        return ""
    parent_id = str(found.get("parent_intent_id", ""))
    if parent_id == "":
        return ""
    parent_latest = _latest_observation(connection, parent_id)
    if parent_latest is None:
        return ""
    entry_avg = str(parent_latest.get("filled_avg_price", ""))
    exit_avg = str(latest.get("filled_avg_price", ""))
    exit_qty = str(latest.get("cumulative_fill_quantity", ""))
    if entry_avg == "" or exit_avg == "" or exit_qty == "":
        return ""
    pnl = (Decimal(exit_avg) - Decimal(entry_avg)) * Decimal(exit_qty)
    return canonical_decimal(pnl)


def _incremental_notional(connection: object, intent_id: str) -> str:
    observations = [
        item
        for item in _select_observations(connection, intent_id)
        if item.get("observation_kind", "CUMULATIVE_AVERAGE") == "CUMULATIVE_AVERAGE"
    ]
    if len(observations) < 2:
        return ""
    ordered = sorted(
        observations,
        key=lambda item: (
            Decimal(str(item.get("cumulative_fill_quantity", "0"))),
            str(item.get("observed_at", "")),
        ),
    )
    previous = ordered[-2]
    latest = ordered[-1]
    previous_avg = str(previous.get("filled_avg_price", ""))
    latest_avg = str(latest.get("filled_avg_price", ""))
    if previous_avg == "" or latest_avg == "":
        return ""
    previous_qty = Decimal(str(previous.get("cumulative_fill_quantity", "0")))
    latest_qty = Decimal(str(latest.get("cumulative_fill_quantity", "0")))
    if latest_qty <= previous_qty:
        return ""
    notional = (Decimal(latest_avg) * latest_qty) - (Decimal(previous_avg) * previous_qty)
    return canonical_decimal(notional)


def _observation_key(
    intent_id: str, broker_order_id: str, cumulative: str, observed_at: str
) -> str:
    return idempotency_key(
        "paper_fpx",
        intent_id,
        {
            "broker_order_id": broker_order_id,
            "cumulative_fill_quantity": cumulative,
            "observed_at": observed_at,
        },
    )


def _observation_bounds(intent_id: str) -> tuple[str, str]:
    prefix = f"v1:paper_fpx:{intent_id}:"
    return prefix, prefix[:-1] + chr(ord(prefix[-1]) + 1)


def _select_observations(connection: object, intent_id: str) -> list[dict[str, Any]]:
    lower, upper = _observation_bounds(intent_id)
    statement = select(IdempotencyRow).where(
        IdempotencyRow.key >= lower,
        IdempotencyRow.key < upper,
    )
    found: list[dict[str, Any]] = []
    for row in _execute(connection, statement).all():
        mapping = getattr(row, "_mapping", None)
        if mapping is None:
            continue
        stored = mapping.get("canonical_result")
        if isinstance(stored, dict) and stored.get("kind") == "FILL_PRICE":
            found.append(stored)
    return found


def _latest_observation(connection: object, intent_id: str) -> dict[str, Any] | None:
    return _latest_from(_select_observations(connection, intent_id))


def _latest_from(observations: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not observations:
        return None
    return max(
        observations,
        key=lambda item: (
            Decimal(str(item.get("cumulative_fill_quantity", "0"))),
            str(item.get("observed_at", "")),
        ),
    )


def _conflict_key(intent_id: str) -> str:
    return idempotency_key("paper_fpc", intent_id, {"kind": "FILL_PRICE_CONFLICT"})


def _conflict_recorded(connection: object, intent_id: str) -> bool:
    return _load(connection, _conflict_key(intent_id)) is not None


def _record_conflict(
    connection: object,
    intent_id: str,
    proposed: dict[str, Any],
    existing: dict[str, Any],
) -> None:
    document = {
        "existing": existing,
        "intent_id": intent_id,
        "kind": "FILL_PRICE_CONFLICT",
        "mode": PAPER_MODE,
        "proposed": proposed,
    }
    _insert_idempotency(connection, _conflict_key(intent_id), document)
