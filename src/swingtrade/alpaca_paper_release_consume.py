"""Durable one-order PAPER release consumption on revision-0004 tables.

The accepted writer stores intent, digest, attempt, and outcome. It does not
store ``release_id``. This consumer records consume-once release bindings in
the existing ``idempotency_records`` table. That table already provides a
unique key, digest conflict, and caller-owned transactions. This is not a
second ledger and it does not certify ``RELEASE_REPLAY_CERTIFIED``.
"""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_order_sim import MAX_NEW_CAMPAIGN
from swingtrade.execution_ledger import LedgerConflict, LedgerUnavailable
from swingtrade.execution_ledger_paper import AUTHORIZED_ENVIRONMENT
from swingtrade.idempotency import idempotency_key, input_digest
from swingtrade.persistence import IdempotencyRow

RELEASE_OPERATION = "paper_release"
RELEASE_KIND = "paper_release_consume"
AUTHORIZED_POST = "POST https://paper-api.alpaca.markets/v2/orders"
_BINDING_FIELDS = (
    "release_id",
    "environment",
    "account_namespace",
    "campaign_id",
    "instruction_id",
    "economic_digest",
    "intent_id",
    "client_order_id",
    "attempt_id",
    "operation",
)


@dataclass(frozen=True)
class ReleaseBinding:
    """One durable release-to-instruction binding."""

    release_id: str
    environment: str
    account_namespace: str
    campaign_id: str
    instruction_id: str
    economic_digest: str
    intent_id: str
    client_order_id: str
    attempt_id: str
    operation: str = AUTHORIZED_POST
    stop_loss: str = ""
    take_profit: str = ""

    def document(self) -> dict[str, str]:
        payload = {
            "kind": RELEASE_KIND,
            "release_id": self.release_id,
            "environment": self.environment,
            "account_namespace": self.account_namespace,
            "campaign_id": self.campaign_id,
            "instruction_id": self.instruction_id,
            "economic_digest": self.economic_digest,
            "intent_id": self.intent_id,
            "client_order_id": self.client_order_id,
            "attempt_id": self.attempt_id,
            "operation": self.operation,
        }
        if self.stop_loss:
            payload["stop_loss"] = self.stop_loss
        if self.take_profit:
            payload["take_profit"] = self.take_profit
        return payload


@dataclass(frozen=True)
class ReleaseConsumption:
    """Result of one consume-once attempt inside the caller transaction."""

    inserted: bool
    reason: str
    binding: ReleaseBinding


def release_scope(release_id: str) -> str:
    """Return a lowercase token scope derived from the release identity."""

    if type(release_id) is not str or release_id == "":
        raise GrantError("OPERATIONAL_RELEASE_ABSENT")
    digest = hashlib.sha256(release_id.encode("utf-8")).hexdigest()
    return "r" + digest


def release_record_key(release_id: str) -> str:
    """Return the durable idempotency key for one release identity."""

    return idempotency_key(RELEASE_OPERATION, release_scope(release_id), {"release_id": release_id})


def require_binding(binding: ReleaseBinding) -> None:
    """Refuse an incomplete or non-PAPER release binding."""

    document = binding.document()
    for field in _BINDING_FIELDS:
        value = document[field]
        if type(value) is not str or value == "":
            raise GrantError("RELEASE_BINDING_INCOMPLETE")
    if binding.environment != AUTHORIZED_ENVIRONMENT:
        raise GrantError("HOST_DENIED")
    if binding.operation != AUTHORIZED_POST:
        raise GrantError("ROUTE_DENIED")
    if len(binding.economic_digest) != 64:
        raise GrantError("RELEASE_ECONOMICS_MISMATCH")


def classify_stored_binding(stored: Mapping[str, object], binding: ReleaseBinding) -> str:
    """Classify a previously stored release against the requested binding."""

    if stored.get("kind") != RELEASE_KIND:
        return "RELEASE_STORE_CONFLICT"
    if stored.get("release_id") != binding.release_id:
        return "RELEASE_STORE_CONFLICT"
    if stored.get("instruction_id") != binding.instruction_id:
        return "RELEASE_INSTRUCTION_MISMATCH"
    if stored.get("economic_digest") != binding.economic_digest:
        return "RELEASE_ECONOMICS_MISMATCH"
    if stored.get("account_namespace") != binding.account_namespace:
        return "RELEASE_ACCOUNT_MISMATCH"
    if stored.get("campaign_id") != binding.campaign_id:
        return "RELEASE_CAMPAIGN_MISMATCH"
    if stored.get("intent_id") != binding.intent_id:
        return "RELEASE_INSTRUCTION_MISMATCH"
    if stored.get("client_order_id") != binding.client_order_id:
        return "BROKER_IDENTITY_MISMATCH"
    if stored.get("attempt_id") != binding.attempt_id:
        return "RELEASE_ATTEMPT_MISMATCH"
    if stored.get("operation") != binding.operation:
        return "ROUTE_DENIED"
    if stored.get("environment") != binding.environment:
        return "HOST_DENIED"
    if str(stored.get("stop_loss") or "") != binding.stop_loss:
        return "RELEASE_ECONOMICS_MISMATCH"
    if str(stored.get("take_profit") or "") != binding.take_profit:
        return "RELEASE_ECONOMICS_MISMATCH"
    return "OPERATIONAL_RELEASE_REPLAYED"


class MemoryReleaseStore:
    """Offline consume-once stand-in. Not durable certification."""

    def __init__(self) -> None:
        self.rows: dict[str, dict[str, str]] = {}
        self._lock = threading.Lock()
        self._pending: dict[int, dict[str, dict[str, str]]] = {}

    def consume(self, connection: object, binding: ReleaseBinding) -> ReleaseConsumption:
        require_binding(binding)
        key = release_record_key(binding.release_id)
        document = binding.document()
        with self._lock:
            pending = self._pending.setdefault(id(connection), {})
            existing = pending.get(key) or self.rows.get(key)
            if existing is None:
                for owner, rows in self._pending.items():
                    if owner != id(connection) and key in rows:
                        return ReleaseConsumption(False, "COMMIT_UNCONFIRMED", binding)
                pending[key] = document
                return ReleaseConsumption(True, "RELEASE_CONSUMED", binding)
            reason = classify_stored_binding(existing, binding)
            return ReleaseConsumption(False, reason, binding)

    def confirm(self, connection: object, binding: ReleaseBinding) -> str:
        del connection
        require_binding(binding)
        stored = self.rows.get(release_record_key(binding.release_id))
        if stored is None:
            return "COMMIT_UNCONFIRMED"
        reason = classify_stored_binding(stored, binding)
        if reason == "OPERATIONAL_RELEASE_REPLAYED":
            return "RELEASE_CONSUMED"
        return reason

    def commit(self, connection: object) -> None:
        with self._lock:
            pending = self._pending.pop(id(connection), {})
            self.rows.update(pending)

    def list_consume_records(self, connection: object | None = None) -> tuple[dict[str, str], ...]:
        del connection
        return tuple(self.rows.values())

    def rollback(self, connection: object) -> None:
        with self._lock:
            self._pending.pop(id(connection), None)


def consume_release(connection: object, binding: ReleaseBinding) -> ReleaseConsumption:
    """Insert one release binding. The caller owns commit and confirmation."""

    require_binding(binding)
    consume = getattr(connection, "consume_release", None)
    if callable(consume):
        result = consume(binding)
        if isinstance(result, ReleaseConsumption):
            return result
        raise GrantError("RELEASE_STORE_CONFLICT")
    document = binding.document()
    key = release_record_key(binding.release_id)
    statement = (
        insert(IdempotencyRow)
        .values(key=key, input_digest=input_digest(document), canonical_result=document)
        .on_conflict_do_nothing()
        .returning(IdempotencyRow.key)
    )
    inserted = _execute(connection, statement).first() is not None
    if inserted:
        return ReleaseConsumption(True, "RELEASE_CONSUMED", binding)
    stored = load_release(connection, binding.release_id)
    if stored is None:
        raise LedgerUnavailable()
    return ReleaseConsumption(False, classify_stored_binding(stored, binding), binding)


def load_release(connection: object, release_id: str) -> dict[str, Any] | None:
    """Read one committed or in-transaction release binding."""

    loader = getattr(connection, "load_release", None)
    if callable(loader):
        stored = loader(release_id)
        return stored if isinstance(stored, dict) else None
    key = release_record_key(release_id)
    row = _execute(
        connection, select(IdempotencyRow).where(IdempotencyRow.key == key)
    ).one_or_none()
    if row is None:
        return None
    mapping = getattr(row, "_mapping", row)
    stored = mapping.get("canonical_result") if hasattr(mapping, "get") else None
    if not isinstance(stored, dict):
        raise LedgerUnavailable()
    return stored


def confirm_release(connection: object, binding: ReleaseBinding) -> str:
    """Confirm committed consumption on an independent connection."""

    require_binding(binding)
    stored = load_release(connection, binding.release_id)
    if stored is None:
        return "COMMIT_UNCONFIRMED"
    reason = classify_stored_binding(stored, binding)
    if reason == "OPERATIONAL_RELEASE_REPLAYED":
        return "RELEASE_CONSUMED"
    return reason


def refuse_replayed_release(consumption: ReleaseConsumption) -> None:
    """A consumed release cannot authorize another POST."""

    if consumption.inserted and consumption.reason == "RELEASE_CONSUMED":
        return
    raise GrantError(consumption.reason)


def campaign_capacity_blocks_new_admission(campaign_count: int) -> bool:
    """Release replay cannot allocate another campaign admission."""

    return campaign_count >= MAX_NEW_CAMPAIGN


def _execute(connection: object, statement: object) -> Any:
    execute = getattr(connection, "execute", None)
    if not callable(execute):
        raise LedgerConflict()
    try:
        return execute(statement)
    except Exception:
        raise LedgerUnavailable() from None
