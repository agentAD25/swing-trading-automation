"""Offline consumer of an injected persistence snapshot.

The broker client-order id remains ``lane2`` plus the order-builder idempotency
key. A ``coi1`` persistence identifier is not an Alpaca client-order id. An
injected snapshot is not durable storage and cannot authorize an order.
"""

from __future__ import annotations

from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_order_sim import broker_client_order_id
from swingtrade.domain import OrderIntent

# PR #130 at c4c8392c97707d42d14b1e0a79bffae9d0e1cafe does not expose these.
MISSING_DURABLE_CONTRACT = (
    "broker_client_order_id stored separately from coi1",
    "broker_order_id",
    "broker_status",
    "filled_qty",
    "acknowledgement_evidence",
    "restart reconciliation class",
)


class PersistenceSnapshot:
    """Caller-supplied evidence. Construction does not open a database."""

    __slots__ = (
        "acknowledgement",
        "admitted",
        "broker_order_id",
        "broker_status",
        "committed",
        "filled_qty",
        "intent_id",
        "restart_class",
        "stored_client_order_id",
    )

    def __init__(
        self,
        *,
        admitted: bool = False,
        acknowledgement: str = "NONE",
        broker_order_id: str | None = None,
        broker_status: str | None = None,
        filled_qty: str | None = None,
        committed: bool = False,
        intent_id: str | None = None,
        restart_class: str | None = None,
        stored_client_order_id: str | None = None,
    ) -> None:
        self.admitted = admitted
        self.acknowledgement = acknowledgement
        self.broker_order_id = broker_order_id
        self.broker_status = broker_status
        self.filled_qty = filled_qty
        self.committed = committed
        self.intent_id = intent_id
        self.restart_class = restart_class
        self.stored_client_order_id = stored_client_order_id


class ConsumerDecision:
    """One compatibility classification. Submission stays closed."""

    __slots__ = ("client_order_id", "reason")

    def __init__(self, reason: str, client_order_id: str) -> None:
        self.reason = reason
        self.client_order_id = client_order_id

    @property
    def submit_permitted(self) -> bool:
        return False

    @property
    def durable_order_permitted(self) -> bool:
        return False

    @property
    def network_permitted(self) -> bool:
        return False

    def __repr__(self) -> str:
        return f"ConsumerDecision({self.reason})"


def assess_snapshot(intent: OrderIntent, snapshot: PersistenceSnapshot) -> ConsumerDecision:
    """Classify injected evidence. A complete mock still does not permit an order."""
    if type(intent) is not OrderIntent or type(snapshot) is not PersistenceSnapshot:
        raise GrantError("PERSISTENCE_REJECTED")
    client_order_id = broker_client_order_id(intent.idempotency_key)
    if client_order_id.startswith("coi1") or ":" in client_order_id:
        raise GrantError("CLIENT_ORDER_ID_REJECTED")
    if snapshot.intent_id is not None and snapshot.intent_id != intent.intent_id:
        raise GrantError("INTENT_MISMATCH")
    stored = snapshot.stored_client_order_id
    if stored is not None and stored != client_order_id:
        raise GrantError("CLIENT_ORDER_MISMATCH")
    ambiguous = snapshot.acknowledgement == "AMBIGUOUS"
    restart = snapshot.restart_class == "RECONCILE_BEFORE_ANY_SEND"
    if ambiguous or restart:
        return ConsumerDecision("RECONCILE_BEFORE_RESUBMIT", client_order_id)
    if snapshot.admitted and snapshot.broker_order_id is not None:
        return ConsumerDecision("DUPLICATE_SUBMISSION", client_order_id)
    if snapshot.committed is not True:
        return ConsumerDecision("COMMIT_UNCONFIRMED", client_order_id)
    return ConsumerDecision("DURABILITY_UNAVAILABLE", client_order_id)
