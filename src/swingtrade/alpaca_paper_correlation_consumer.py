"""Lane 2 caller for the M4B correlation contract.

Depends on PR #135 until that branch is integrated. This module does not open
a database connection and does not submit an order. A ``coi1`` identity is not
an Alpaca client-order id. The canonical dispatch key is not one either.

A commit is visible only when a reader opened after the writer closes can
retrieve it. That visibility is not execution eligibility, and this in-memory
fixture cannot report PostgreSQL acceptance. ``REAL_POSTGRESQL_EXECUTION``
stays ``NOT_RUN``.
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
    """One caller outcome. A visible synthetic row is still not an order."""

    __slots__ = ("missing_fields", "reason", "visible")

    def __init__(
        self,
        reason: str,
        missing_fields: tuple[str, ...] = (),
        *,
        visible: bool = False,
    ) -> None:
        self.reason = reason
        self.missing_fields = missing_fields
        self.visible = visible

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

    @property
    def postgresql_accepted(self) -> bool:
        return False

    @property
    def real_postgresql(self) -> str:
        return REAL_POSTGRESQL_EXECUTION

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
        if record is None or not _broker_fact_present(record, field):
            absent.append(field)
    return tuple(absent)


def _broker_fact_present(record: CorrelationRecord, field: str) -> bool:
    """A stored M4B.2 value counts. An empty default does not."""
    if field == "alpaca_client_order_id":
        value = getattr(record, "broker_client_order_id", None)
        return type(value) is str and value != ""
    if not hasattr(record, field):
        return False
    value = getattr(record, field)
    if field == "acknowledgement_evidence":
        return value not in {None, "", "NONE"}
    return type(value) is str and value != ""


class MemoryLedger:
    """Injected transaction fixture. Construction does not open PostgreSQL."""

    def __init__(self) -> None:
        self.committed: dict[str, _Stored] = {}
        self.by_broker: dict[str, str] = {}
        self.writes = 0
        self.real_postgresql = REAL_POSTGRESQL_EXECUTION

    def begin(self, *, commit_result: str = "COMMITTED") -> MemoryTransaction:
        return MemoryTransaction(self, commit_result=commit_result)

    def open_reader(self) -> MemoryReader:
        """A new connection. It copies only rows already committed."""
        return MemoryReader(self.committed)


class MemoryReader:
    """Reads one snapshot. It cannot admit, commit, or accept PostgreSQL."""

    def __init__(self, rows: dict[str, _Stored]) -> None:
        self._rows = dict(rows)

    @property
    def real_postgresql(self) -> str:
        return REAL_POSTGRESQL_EXECUTION

    @property
    def durable_order_permitted(self) -> bool:
        return False

    def read(self, intent_id: str) -> _Stored | None:
        return self._rows.get(intent_id)

    def rows(self) -> tuple[_Stored, ...]:
        return tuple(self._rows.values())


class MemoryTransaction:
    """One writer. After it closes, only a separate reader can confirm a row."""

    def __init__(self, ledger: MemoryLedger, *, commit_result: str) -> None:
        self.ledger = ledger
        self.commit_result = commit_result
        self.open = True
        self._staged: dict[str, _Stored] = {}
        self._rolled_back = False

    def reopen(self) -> MemoryReader:
        """Open a reader. The writer cannot confirm a row it has not closed."""
        if self.open:
            raise ConsumerError("TRANSACTION_STILL_OPEN")
        return self.ledger.open_reader()


@dataclass(frozen=True)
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
    """Admit, count, commit, then reread on another connection."""
    if transaction.ledger.real_postgresql != REAL_POSTGRESQL_EXECUTION:
        _rollback(transaction)
        return AdmissionDecision("POSTGRESQL_UNACCEPTED")
    if unavailable or transaction.commit_result == "UNAVAILABLE":
        _rollback(transaction)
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
    snapshot = transaction.ledger.open_reader()
    collision = _collision(
        snapshot,
        binding,
        intent.intent_id,
        campaign,
        account_namespace,
        environment,
    )
    if collision is not None:
        _rollback(transaction)
        return AdmissionDecision(collision)
    expected = _Stored(
        intent.intent_id,
        binding.broker_client_order_id,
        binding.persistence_identity,
        campaign,
        account_namespace,
        environment,
        "NOT_SENT",
    )
    prior = snapshot.read(intent.intent_id)
    if prior is not None and _same(prior, expected):
        _rollback(transaction)
        return _replay(transaction.ledger.open_reader(), intent.intent_id, expected)
    if prior is not None:
        _rollback(transaction)
        return AdmissionDecision("CONFLICTING_REREAD")
    count = sum(
        1
        for row in snapshot.rows()
        if row.campaign == campaign and row.account_namespace == account_namespace
    )
    if count >= limit:
        _rollback(transaction)
        return AdmissionDecision("CAMPAIGN_COUNT_REJECTED")
    transaction._staged[intent.intent_id] = expected
    return _commit_and_reread(transaction, intent.intent_id, expected)


def reconcile_after_lost_ack(
    ledger: MemoryLedger,
    intent: OrderIntent,
    *,
    broker_key: str,
    environment: str,
    account_namespace: str,
    campaign: str,
) -> AdmissionDecision:
    """Reread after a lost acknowledgement. This does not admit or submit."""
    if ledger.real_postgresql != REAL_POSTGRESQL_EXECUTION:
        return AdmissionDecision("POSTGRESQL_UNACCEPTED")
    before = ledger.writes
    try:
        binding = bind_identities(
            intent,
            broker_key=broker_key,
            environment=environment,
            account_namespace=account_namespace,
            campaign=campaign,
        )
    except GrantError as error:
        return AdmissionDecision(error.reason)
    expected = _Stored(
        intent.intent_id,
        binding.broker_client_order_id,
        binding.persistence_identity,
        campaign,
        account_namespace,
        environment,
        "NOT_SENT",
    )
    decision = _reconcile_reader(
        ledger.open_reader(),
        intent.intent_id,
        expected,
        lost=True,
    )
    if ledger.writes != before:
        return AdmissionDecision("DUPLICATE_ADMISSION")
    return decision


def _replay(reader: MemoryReader, intent_id: str, expected: _Stored) -> AdmissionDecision:
    decision = _reconcile_reader(reader, intent_id, expected, lost=False)
    if decision.reason == "DURABLE_FIELD_MISSING" and decision.visible:
        return AdmissionDecision("DUPLICATE_REPLAY", decision.missing_fields, visible=True)
    return decision


def _commit_and_reread(
    transaction: MemoryTransaction,
    intent_id: str,
    expected: _Stored,
) -> AdmissionDecision:
    """Commit or roll back, then ask a new reader. The writer is not that reader."""
    outcome = transaction.commit_result
    staged = dict(transaction._staged)
    if outcome == "ROLLED_BACK":
        _rollback(transaction)
        if transaction.ledger.open_reader().read(intent_id) is not None:
            return AdmissionDecision("CONFLICTING_REREAD")
        return AdmissionDecision("ADMISSION_NOT_COMMITTED")
    if outcome == "UNKNOWN":
        _rollback(transaction)
        return _reconcile_reader(transaction.ledger.open_reader(), intent_id, expected, lost=True)
    if outcome not in {"COMMITTED", "LOST_AFTER_WRITE"}:
        _rollback(transaction)
        return AdmissionDecision("COMMIT_UNCONFIRMED")
    transaction.ledger.committed.update(staged)
    for row in staged.values():
        transaction.ledger.by_broker[row.broker_client_order_id] = row.intent_id
    transaction.ledger.writes += 1
    transaction._staged.clear()
    transaction.open = False
    return _reconcile_reader(
        transaction.ledger.open_reader(),
        intent_id,
        expected,
        lost=outcome == "LOST_AFTER_WRITE",
    )


def _reconcile_reader(
    reader: MemoryReader,
    intent_id: str,
    expected: _Stored,
    *,
    lost: bool,
) -> AdmissionDecision:
    """Compare one snapshot with the expected identities. Never inserts."""
    if reader.real_postgresql != REAL_POSTGRESQL_EXECUTION or reader.durable_order_permitted:
        return AdmissionDecision("POSTGRESQL_UNACCEPTED")
    visible = reader.read(intent_id)
    if visible is None:
        if lost:
            return AdmissionDecision("COMMIT_ACK_UNKNOWN")
        return AdmissionDecision("ADMISSION_NOT_COMMITTED")
    if not _matches(visible, expected):
        return AdmissionDecision("CONFLICTING_REREAD")
    missing = missing_execution_fields(None)
    if lost:
        return AdmissionDecision("COMMIT_ACK_UNKNOWN", missing, visible=True)
    return AdmissionDecision("DURABLE_FIELD_MISSING", missing, visible=True)


def _collision(
    reader: MemoryReader,
    binding: IdentityBinding,
    intent_id: str,
    campaign: str,
    account_namespace: str,
    environment: str,
) -> str | None:
    for row in reader.rows():
        same_broker = row.broker_client_order_id == binding.broker_client_order_id
        same_persistence = row.persistence_identity == binding.persistence_identity
        if same_broker and row.intent_id != intent_id:
            return "BROKER_IDENTITY_COLLISION"
        if same_persistence and row.intent_id != intent_id:
            return "PERSISTENCE_IDENTITY_COLLISION"
    for row in reader.rows():
        if row.intent_id != intent_id:
            continue
        if row.environment != environment:
            return "CROSS_ENVIRONMENT"
        if row.campaign != campaign:
            return "CROSS_CAMPAIGN"
        if row.account_namespace != account_namespace:
            return "CROSS_ACCOUNT"
        if row.broker_client_order_id != binding.broker_client_order_id:
            return "BROKER_KEY_CONFLICT"
    return None


def _matches(visible: _Stored, expected: _Stored) -> bool:
    return _same(visible, expected)


def _same(prior: _Stored, staged: _Stored) -> bool:
    return (
        prior.intent_id == staged.intent_id
        and prior.persistence_identity == staged.persistence_identity
        and prior.broker_client_order_id == staged.broker_client_order_id
        and prior.campaign == staged.campaign
        and prior.account_namespace == staged.account_namespace
        and prior.environment == staged.environment
    )


def _rollback(transaction: MemoryTransaction) -> None:
    transaction._staged.clear()
    transaction._rolled_back = True
    transaction.open = False
