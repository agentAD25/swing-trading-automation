"""Lane 2 caller for the M4B correlation contract.

Depends on PR #135 until that branch is integrated. This module does not open
a database connection and does not submit an order. A ``coi1`` identity is not
an Alpaca client-order id. The canonical dispatch key is not one either.
"""

from __future__ import annotations

from dataclasses import dataclass

from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_order_sim import MAX_NEW_CAMPAIGN, broker_client_order_id
from swingtrade.domain import ExecutionMode, OrderIntent
from swingtrade.execution_ledger import LedgerRejected
from swingtrade.execution_ledger_correlation import (
    REAL_POSTGRESQL_EXECUTION,
    CorrelationRecord,
    client_order_identity,
)
from swingtrade.persistence import NonCanonicalIntentKey, canonical_dispatch_key

# Fields the integrated CorrelationRecord does not store.
MISSING_EXECUTION_FIELDS = (
    "alpaca_client_order_id",
    "broker_order_id",
    "broker_status",
    "filled_qty",
    "acknowledgement_evidence",
    "commit_confirmation",
    "historical_fill",
)


class ConsumerError(GrantError):
    """A Lane 2 correlation refusal. The message is the reason code."""


@dataclass(frozen=True)
class IdentityBinding:
    """Three identities for one intent. They are not interchangeable."""

    dispatch_key: str
    persistence_identity: str
    broker_client_order_id: str

    @property
    def submit_permitted(self) -> bool:
        return False

    def __repr__(self) -> str:
        return "IdentityBinding()"


class AdmissionDecision:
    """One caller outcome. Durable commit is never inferred from insertion."""

    __slots__ = ("missing_fields", "reason")

    def __init__(self, reason: str, missing_fields: tuple[str, ...] = ()) -> None:
        self.reason = reason
        self.missing_fields = missing_fields

    @property
    def submit_permitted(self) -> bool:
        return False

    @property
    def network_permitted(self) -> bool:
        return False

    @property
    def resubmit_permitted(self) -> bool:
        return False

    @property
    def durable_order_permitted(self) -> bool:
        return False

    def __repr__(self) -> str:
        return f"AdmissionDecision({self.reason})"


def bind_identities(
    intent: OrderIntent,
    *,
    broker_key: str,
    environment: str,
    account_namespace: str,
    campaign: str,
) -> IdentityBinding:
    """Separate the dispatch key, the ``coi1`` identity, and the Alpaca id."""
    if type(intent) is not OrderIntent or intent.mode is not ExecutionMode.DRY_RUN:
        raise GrantError("INTENT_REJECTED")
    dispatch_key = canonical_dispatch_key(intent)
    if broker_key == dispatch_key or broker_key.startswith("coi1") or ":" in broker_key:
        raise GrantError("BROKER_IDENTITY_REJECTED")
    try:
        alpaca_id = broker_client_order_id(broker_key)
    except GrantError as error:
        raise GrantError("BROKER_IDENTITY_REJECTED") from error
    canonical = OrderIntent(
        intent_id=intent.intent_id,
        run_id=intent.run_id,
        decision_id=intent.decision_id,
        instrument_id=intent.instrument_id,
        side=intent.side,
        quantity=intent.quantity,
        mode=intent.mode,
        idempotency_key=dispatch_key,
    )
    try:
        persistence_identity = client_order_identity(
            canonical,
            environment=environment,
            account_namespace=account_namespace,
            campaign=campaign,
        )
    except (LedgerRejected, NonCanonicalIntentKey) as error:
        raise GrantError("PERSISTENCE_IDENTITY_REJECTED") from error
    if persistence_identity == alpaca_id or persistence_identity.startswith("lane2"):
        raise GrantError("BROKER_IDENTITY_REJECTED")
    return IdentityBinding(dispatch_key, persistence_identity, alpaca_id)


def missing_execution_fields(record: CorrelationRecord | None) -> tuple[str, ...]:
    """Name the broker evidence the integrated record does not carry."""
    if record is not None and type(record) is not CorrelationRecord:
        raise GrantError("PERSISTENCE_REJECTED")
    absent: list[str] = []
    for field in MISSING_EXECUTION_FIELDS:
        if record is None or not hasattr(record, field):
            absent.append(field)
    return tuple(absent)


class MemoryLedger:
    """Injected transaction fixture. Construction does not open PostgreSQL."""

    def __init__(self) -> None:
        self.committed: dict[str, _Stored] = {}
        self.by_broker: dict[str, str] = {}
        self.real_postgresql = REAL_POSTGRESQL_EXECUTION

    def begin(self, *, commit_result: str = "COMMITTED") -> MemoryTransaction:
        return MemoryTransaction(self, commit_result=commit_result)


class MemoryTransaction:
    """One caller transaction. ``inserted`` stays local until a confirmed commit."""

    def __init__(self, ledger: MemoryLedger, *, commit_result: str) -> None:
        self.ledger = ledger
        self.commit_result = commit_result
        self.open = True
        self._staged: dict[str, _Stored] = {}
        self._rolled_back = False

    def reopen(self) -> MemoryTransaction:
        """A second connection. It sees only rows whose commit was confirmed."""
        if self.open:
            raise ConsumerError("TRANSACTION_STILL_OPEN")
        return MemoryTransaction(self.ledger, commit_result="COMMITTED")


@dataclass
class _Stored:
    intent_id: str
    broker_client_order_id: str
    persistence_identity: str
    campaign: str
    account_namespace: str
    environment: str
    restart_class: str


def confirm_admission(
    transaction: MemoryTransaction,
    intent: OrderIntent,
    *,
    broker_key: str,
    environment: str,
    account_namespace: str,
    campaign: str,
    limit: int = MAX_NEW_CAMPAIGN,
    unavailable: bool = False,
) -> AdmissionDecision:
    """Admit, count, commit, and reread. A lost acknowledgement does not resubmit."""
    if unavailable or transaction.commit_result == "UNAVAILABLE":
        transaction.open = False
        return AdmissionDecision("DATABASE_UNAVAILABLE")
    if not transaction.open:
        return AdmissionDecision("TRANSACTION_CLOSED")
    try:
        binding = bind_identities(
            intent,
            broker_key=broker_key,
            environment=environment,
            account_namespace=account_namespace,
            campaign=campaign,
        )
    except GrantError as error:
        _rollback(transaction)
        return AdmissionDecision(error.reason)
    collision = _collision(transaction, binding, intent.intent_id, campaign, account_namespace)
    if collision is not None:
        _rollback(transaction)
        return AdmissionDecision(collision)
    staged = _Stored(
        intent.intent_id,
        binding.broker_client_order_id,
        binding.persistence_identity,
        campaign,
        account_namespace,
        environment,
        "NOT_SENT",
    )
    prior = transaction.ledger.committed.get(intent.intent_id)
    if prior is not None and _same(prior, staged):
        transaction.open = False
        return _after_read(transaction, intent.intent_id, replay=True)
    if prior is not None:
        _rollback(transaction)
        return AdmissionDecision("DUPLICATE_ADMISSION")
    count = sum(
        1
        for row in transaction.ledger.committed.values()
        if row.campaign == campaign and row.account_namespace == account_namespace
    )
    if count >= limit:
        _rollback(transaction)
        return AdmissionDecision("CAMPAIGN_COUNT_REJECTED")
    transaction._staged[intent.intent_id] = staged
    return _commit_and_reread(transaction, intent.intent_id)


def _commit_and_reread(transaction: MemoryTransaction, intent_id: str) -> AdmissionDecision:
    """Commit is durable only when a second connection can read the row."""
    outcome = transaction.commit_result
    if outcome == "ROLLED_BACK":
        _rollback(transaction)
        return AdmissionDecision("ADMISSION_NOT_COMMITTED")
    if outcome == "UNKNOWN":
        transaction.open = False
        transaction._staged.clear()
        return AdmissionDecision("COMMIT_ACK_UNKNOWN")
    if outcome not in {"COMMITTED", "LOST_AFTER_WRITE"}:
        _rollback(transaction)
        return AdmissionDecision("COMMIT_UNCONFIRMED")
    transaction.ledger.committed.update(transaction._staged)
    for row in transaction._staged.values():
        transaction.ledger.by_broker[row.broker_client_order_id] = row.intent_id
    transaction._staged.clear()
    transaction.open = False
    if outcome == "LOST_AFTER_WRITE":
        if transaction.ledger.committed.get(intent_id) is None:
            return AdmissionDecision("ADMISSION_NOT_COMMITTED")
        return AdmissionDecision("COMMIT_ACK_UNKNOWN", missing_execution_fields(None))
    return _after_read(transaction, intent_id, replay=False)


def _after_read(
    transaction: MemoryTransaction, intent_id: str, *, replay: bool
) -> AdmissionDecision:
    visible = transaction.ledger.committed.get(intent_id)
    if visible is None:
        return AdmissionDecision("ADMISSION_NOT_COMMITTED")
    missing = missing_execution_fields(None)
    if replay:
        return AdmissionDecision("DUPLICATE_REPLAY", missing)
    return AdmissionDecision("DURABLE_FIELD_MISSING", missing)


def _collision(
    transaction: MemoryTransaction,
    binding: IdentityBinding,
    intent_id: str,
    campaign: str,
    account_namespace: str,
) -> str | None:
    owner = transaction.ledger.by_broker.get(binding.broker_client_order_id)
    if owner is not None and owner != intent_id:
        return "BROKER_IDENTITY_COLLISION"
    for row in transaction.ledger.committed.values():
        if row.intent_id != intent_id:
            continue
        if row.campaign != campaign:
            return "CROSS_CAMPAIGN"
        if row.account_namespace != account_namespace:
            return "CROSS_ACCOUNT"
    return None


def _same(prior: _Stored, staged: _Stored) -> bool:
    return (
        prior.persistence_identity == staged.persistence_identity
        and prior.broker_client_order_id == staged.broker_client_order_id
        and prior.campaign == staged.campaign
        and prior.account_namespace == staged.account_namespace
    )


def _rollback(transaction: MemoryTransaction) -> None:
    transaction._staged.clear()
    transaction._rolled_back = True
    transaction.open = False
