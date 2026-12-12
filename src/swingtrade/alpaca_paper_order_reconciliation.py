"""Offline reconciliation of one individual Alpaca order observation.

A syntactically recognized ``lane2`` id and a matching lookup are not campaign
ownership. The integrated correlation record does not carry the Alpaca fields
this comparison needs, so ownership and a closing sell stay unconfirmed.
Nothing here opens a socket or submits an order.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from swingtrade.alpaca_paper_broker_read import (
    BrokerReadDecision,
    BrokerReadError,
    ReadRetention,
    ScriptedBrokerTransport,
    observe_broker_read,
)
from swingtrade.alpaca_paper_correlation_consumer import MISSING_EXECUTION_FIELDS
from swingtrade.alpaca_paper_observations import FRESHNESS, IndividualOrderObservation

EVIDENCE_SYNTAX = "A"
EVIDENCE_LOOKUP = "B"
EVIDENCE_DURABLE = "C"
EVIDENCE_HISTORY = "D"

# Extra facts the correlation record also does not store.
DURABLE_CONTRACT_FIELDS = MISSING_EXECUTION_FIELDS + (
    "signed_campaign_id",
    "verified_account_id",
    "observation_timestamp",
)

_BLOCKING = frozenset(
    {
        "TIMEOUT",
        "HTTP_429",
        "HTTP_5XX",
        "RECONCILE_BEFORE_RESUBMIT",
        "ORDER_NOT_FOUND",
        "UNKNOWN_SUBMISSION",
        "RECONCILE_REQUIRED",
    }
)
_STATUS_REASON = {
    "new": "MATCHING_OPEN_ORDER",
    "accepted": "MATCHING_OPEN_ORDER",
    "accepted_for_bidding": "MATCHING_OPEN_ORDER",
    "stopped": "MATCHING_OPEN_ORDER",
    "calculated": "MATCHING_OPEN_ORDER",
    "done_for_day": "MATCHING_OPEN_ORDER",
    "suspended": "MATCHING_OPEN_ORDER",
    "pending_new": "MATCHING_PENDING_ORDER",
    "partially_filled": "PARTIAL_FILL",
    "filled": "COMPLETE_FILL",
    "pending_cancel": "CANCEL_PENDING",
    "canceled": "CANCELED_ORDER",
    "pending_replace": "REPLACE_PENDING",
    "replaced": "REPLACED_ORDER",
    "rejected": "REJECTED_ORDER",
    "expired": "EXPIRED_ORDER",
    "submission_unknown": "UNKNOWN_SUBMISSION",
}
_RANK = {
    "submission_unknown": 0,
    "pending_new": 1,
    "new": 2,
    "accepted": 2,
    "accepted_for_bidding": 2,
    "calculated": 2,
    "stopped": 2,
    "suspended": 2,
    "done_for_day": 2,
    "partially_filled": 3,
    "pending_cancel": 3,
    "pending_replace": 3,
    "filled": 4,
    "canceled": 4,
    "expired": 4,
    "rejected": 4,
    "replaced": 4,
}
_TERMINAL = frozenset({"filled", "canceled", "expired", "rejected", "replaced"})


class ExpectedOrderIdentity:
    """The order this campaign expected. These values are not durable proof."""

    __slots__ = (
        "account_id",
        "broker_order_id",
        "campaign_id",
        "client_order_id",
        "dispatch_key",
        "order_type",
        "persistence_identity",
        "qty",
        "session_id",
        "side",
        "symbol",
        "time_in_force",
    )

    def __init__(
        self,
        *,
        client_order_id: str,
        broker_order_id: str | None,
        symbol: str,
        side: str,
        order_type: str,
        time_in_force: str,
        qty: Decimal,
        session_id: str,
        campaign_id: str,
        account_id: str,
        dispatch_key: str,
        persistence_identity: str,
    ) -> None:
        self.client_order_id = client_order_id
        self.broker_order_id = broker_order_id
        self.symbol = symbol
        self.side = side
        self.order_type = order_type
        self.time_in_force = time_in_force
        self.qty = qty
        self.session_id = session_id
        self.campaign_id = campaign_id
        self.account_id = account_id
        self.dispatch_key = dispatch_key
        self.persistence_identity = persistence_identity

    def __repr__(self) -> str:
        return "ExpectedOrderIdentity()"


class ReconciliationDecision:
    """One offline comparison. Permission flags stay closed."""

    __slots__ = (
        "evidence_level",
        "missing_durable_fields",
        "reason",
        "reconcile_required",
    )

    def __init__(
        self,
        reason: str,
        *,
        evidence_level: str | None,
        reconcile_required: bool,
    ) -> None:
        self.reason = reason
        self.evidence_level = evidence_level
        self.reconcile_required = reconcile_required
        self.missing_durable_fields = DURABLE_CONTRACT_FIELDS

    @property
    def position_flat(self) -> bool:
        return False

    @property
    def campaign_owned(self) -> bool:
        return False

    @property
    def historical_fill_confirmed(self) -> bool:
        return False

    @property
    def connect_allowed(self) -> bool:
        return False

    @property
    def network_permitted(self) -> bool:
        return False

    @property
    def submit_permitted(self) -> bool:
        return False

    @property
    def cancel_permitted(self) -> bool:
        return False

    @property
    def replace_permitted(self) -> bool:
        return False

    @property
    def resubmit_permitted(self) -> bool:
        return False

    @property
    def safe_to_retry(self) -> bool:
        return False

    @property
    def durable_order_permitted(self) -> bool:
        return False

    def __repr__(self) -> str:
        return "ReconciliationDecision()"


def durable_contract_gap(provider: object) -> tuple[str, ...]:
    """Return the Alpaca facts no current provider exposes.

    A correlation record, ``None``, and a caller-built object are the same
    gap. Matching values do not make the object durable.
    """
    del provider
    return DURABLE_CONTRACT_FIELDS


def reconcile_individual_order(
    observation: IndividualOrderObservation | None,
    expected: ExpectedOrderIdentity,
    *,
    now: datetime,
    prior: IndividualOrderObservation | None = None,
    transport_reason: str | None = None,
    historical_claimed: bool = False,
    durable_provider: object = None,
) -> ReconciliationDecision:
    """Compare one observation with the expected order. This does not exchange."""
    del durable_provider
    if transport_reason in {"TIMEOUT", "HTTP_429", "HTTP_5XX"}:
        return _decision(transport_reason, None, required=True)
    if observation is None:
        return _decision("ORDER_NOT_FOUND", None, required=True)
    binding = _binding_reason(observation, expected)
    if binding is not None:
        return _decision(binding, None, required=True)
    level = EVIDENCE_SYNTAX
    conflict = _identity_conflict(observation, expected)
    if conflict is not None:
        return _decision(conflict, level, required=True)
    level = EVIDENCE_LOOKUP
    if now.tzinfo is None or now.utcoffset() is None:
        return _decision("STALE_OBSERVATION", level, required=True)
    if now - observation.observed_at > FRESHNESS or observation.observed_at > now:
        return _decision("STALE_OBSERVATION", level, required=True)
    restart = _restart_reason(observation, prior)
    if restart is not None:
        return _decision(restart, level, required=True)
    if historical_claimed or observation.historical_fills_included or observation.campaign_owned:
        return _decision("FORGED_HISTORICAL_FILL", level, required=True)
    if observation.status == "canceled" and observation.filled_qty > 0:
        return _decision("CANCELED_PARTIAL_FILL", level, required=True)
    reason = _STATUS_REASON.get(observation.status, "UNKNOWN_SUBMISSION")
    required = reason == "UNKNOWN_SUBMISSION"
    return _decision(reason, level, required=required)


def guarded_individual_read(
    route: str,
    transport: ScriptedBrokerTransport,
    journal: dict[str, str],
    *,
    spent: int,
    retention: ReadRetention | None,
    client_order_id: str | None = None,
    order_id: str | None = None,
) -> BrokerReadDecision | ReconciliationDecision:
    """Read one order unless an earlier ambiguous result is already recorded.

    The second call returns without calling the transport.
    """
    key = client_order_id if route == "order_client" else order_id
    if type(key) is not str or key == "":
        raise BrokerReadError("ORDER_UNCONFIRMED")
    if journal.get(key) in _BLOCKING:
        return _decision("RECONCILE_REQUIRED", None, required=True)
    try:
        decision = observe_broker_read(
            route,
            transport,
            spent=spent,
            retention=retention,
            client_order_id=client_order_id,
            order_id=order_id,
        )
    except BrokerReadError as error:
        if error.reason in _BLOCKING:
            journal[key] = error.reason
        raise
    if decision.reason in _BLOCKING:
        journal[key] = decision.reason
    return decision


def _decision(
    reason: str, level: str | None, *, required: bool
) -> ReconciliationDecision:
    return ReconciliationDecision(reason, evidence_level=level, reconcile_required=required)


def _binding_reason(
    observation: IndividualOrderObservation, expected: ExpectedOrderIdentity
) -> str | None:
    if observation.session_id != expected.session_id:
        return "SESSION_MISMATCH"
    if observation.campaign_id != expected.campaign_id:
        return "CAMPAIGN_IDENTITY_MISMATCH"
    if observation.account_id != expected.account_id:
        return "ACCOUNT_MISMATCH"
    if ":" in expected.dispatch_key and expected.client_order_id == expected.dispatch_key:
        return "BROKER_IDENTITY_REJECTED"
    if expected.persistence_identity.startswith("coi1") and (
        expected.client_order_id == expected.persistence_identity
    ):
        return "BROKER_IDENTITY_REJECTED"
    return None


def _identity_conflict(
    observation: IndividualOrderObservation, expected: ExpectedOrderIdentity
) -> str | None:
    if observation.client_order_id != expected.client_order_id:
        return "CLIENT_ORDER_MISMATCH"
    if (
        observation.route == "order_client"
        and observation.lookup_identity != expected.client_order_id
    ):
        return "CLIENT_ORDER_MISMATCH"
    if (
        observation.route == "order_id"
        and expected.broker_order_id is not None
        and observation.lookup_identity != expected.broker_order_id
    ):
        return "BROKER_ORDER_MISMATCH"
    if (
        expected.broker_order_id is not None
        and observation.broker_order_id != expected.broker_order_id
    ):
        return "BROKER_ORDER_MISMATCH"
    if observation.symbol != expected.symbol:
        return "UNEXPECTED_SYMBOL"
    if observation.side != expected.side:
        return "UNEXPECTED_SIDE"
    if observation.order_type != expected.order_type:
        return "UNEXPECTED_ORDER_TYPE"
    if observation.time_in_force != expected.time_in_force:
        return "TIME_IN_FORCE_REJECTED"
    if observation.qty != expected.qty:
        return "CONFLICTING_QUANTITY"
    return None


def _restart_reason(
    observation: IndividualOrderObservation, prior: IndividualOrderObservation | None
) -> str | None:
    if prior is None:
        return None
    if prior.client_order_id != observation.client_order_id:
        return "CONFLICTING_RESTART"
    if prior.broker_order_id != observation.broker_order_id:
        return "CONFLICTING_RESTART"
    prior_rank = _RANK.get(prior.status, 0)
    observed_rank = _RANK.get(observation.status, 0)
    if observed_rank < prior_rank:
        return "STATUS_REGRESSION"
    if prior.qty != observation.qty or prior.filled_qty > observation.filled_qty:
        return "CONFLICTING_QUANTITY"
    if (
        prior.status in _TERMINAL
        and observation.status in _TERMINAL
        and prior.status != observation.status
    ):
        return "CONFLICTING_RESTART"
    return None
