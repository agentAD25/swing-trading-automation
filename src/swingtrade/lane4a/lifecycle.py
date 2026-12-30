"""Separated approval, email-delivery, and broker-execution transitions."""

from __future__ import annotations

from swingtrade.lane4a.errors import TradeCompletionDurabilityRejected
from swingtrade.lane4a.types import ApprovalState, BrokerExecutionState, EmailDeliveryState

_APPROVAL: dict[ApprovalState, frozenset[ApprovalState]] = {
    ApprovalState.IDEA_RECORDED: frozenset(
        {ApprovalState.COMPLETION_PENDING, ApprovalState.APPROVAL_REVOKED}
    ),
    ApprovalState.COMPLETION_PENDING: frozenset(
        {
            ApprovalState.APPROVAL_REQUESTED,
            ApprovalState.APPROVAL_EXPIRED,
            ApprovalState.APPROVAL_REVOKED,
        }
    ),
    ApprovalState.APPROVAL_REQUESTED: frozenset(
        {
            ApprovalState.AWAITING_REPLY,
            ApprovalState.APPROVAL_EXPIRED,
            ApprovalState.APPROVAL_REVOKED,
        }
    ),
    ApprovalState.AWAITING_REPLY: frozenset(
        {
            ApprovalState.REPLY_RECEIVED,
            ApprovalState.APPROVAL_EXPIRED,
            ApprovalState.APPROVAL_REVOKED,
            ApprovalState.APPROVAL_REJECTED,
        }
    ),
    ApprovalState.REPLY_RECEIVED: frozenset(
        {
            ApprovalState.REPLY_AUTHENTICATED,
            ApprovalState.APPROVAL_REJECTED,
            ApprovalState.APPROVAL_EXPIRED,
            ApprovalState.APPROVAL_REVOKED,
        }
    ),
    ApprovalState.REPLY_AUTHENTICATED: frozenset(
        {
            ApprovalState.ECONOMICS_COMPLETED,
            ApprovalState.APPROVAL_REJECTED,
            ApprovalState.APPROVAL_EXPIRED,
            ApprovalState.APPROVAL_REVOKED,
        }
    ),
    ApprovalState.ECONOMICS_COMPLETED: frozenset(
        {
            ApprovalState.APPROVAL_ACCEPTED,
            ApprovalState.APPROVAL_REJECTED,
            ApprovalState.APPROVAL_EXPIRED,
            ApprovalState.APPROVAL_REVOKED,
        }
    ),
    ApprovalState.APPROVAL_ACCEPTED: frozenset(
        {
            ApprovalState.ELIGIBILITY_EVALUATED,
            ApprovalState.APPROVAL_REVOKED,
            ApprovalState.APPROVAL_EXPIRED,
        }
    ),
    ApprovalState.ELIGIBILITY_EVALUATED: frozenset(
        {
            ApprovalState.HANDOFF_ADMITTED,
            ApprovalState.HANDOFF_BLOCKED,
            ApprovalState.APPROVAL_REVOKED,
            ApprovalState.APPROVAL_EXPIRED,
        }
    ),
    ApprovalState.HANDOFF_ADMITTED: frozenset(
        {
            ApprovalState.HANDOFF_CONSUMED,
            ApprovalState.HANDOFF_BLOCKED,
            ApprovalState.APPROVAL_REVOKED,
        }
    ),
    ApprovalState.HANDOFF_CONSUMED: frozenset(
        {ApprovalState.ORDER_RECONCILED, ApprovalState.HANDOFF_BLOCKED}
    ),
    ApprovalState.ORDER_RECONCILED: frozenset({ApprovalState.TERMINAL}),
    ApprovalState.HANDOFF_BLOCKED: frozenset({ApprovalState.TERMINAL}),
    ApprovalState.APPROVAL_REJECTED: frozenset({ApprovalState.TERMINAL}),
    ApprovalState.APPROVAL_EXPIRED: frozenset(),
    ApprovalState.APPROVAL_REVOKED: frozenset(),
    ApprovalState.TERMINAL: frozenset(),
}

_EMAIL: dict[EmailDeliveryState, frozenset[EmailDeliveryState]] = {
    EmailDeliveryState.NONE: frozenset({EmailDeliveryState.INTENT_RECORDED}),
    EmailDeliveryState.INTENT_RECORDED: frozenset({EmailDeliveryState.SEND_PENDING}),
    EmailDeliveryState.SEND_PENDING: frozenset(
        {EmailDeliveryState.SENT, EmailDeliveryState.FAILED, EmailDeliveryState.UNKNOWN}
    ),
    EmailDeliveryState.UNKNOWN: frozenset(
        {EmailDeliveryState.SENT, EmailDeliveryState.FAILED, EmailDeliveryState.UNKNOWN}
    ),
    EmailDeliveryState.SENT: frozenset({EmailDeliveryState.ACKNOWLEDGED}),
    EmailDeliveryState.FAILED: frozenset({EmailDeliveryState.SEND_PENDING}),
    EmailDeliveryState.ACKNOWLEDGED: frozenset(),
}

_BROKER: dict[BrokerExecutionState, frozenset[BrokerExecutionState]] = {
    BrokerExecutionState.NONE: frozenset({BrokerExecutionState.ADMITTED}),
    BrokerExecutionState.ADMITTED: frozenset({BrokerExecutionState.CLAIMED}),
    BrokerExecutionState.CLAIMED: frozenset(
        {BrokerExecutionState.SUBMISSION_NOTED, BrokerExecutionState.UNKNOWN}
    ),
    BrokerExecutionState.SUBMISSION_NOTED: frozenset(
        {
            BrokerExecutionState.UNKNOWN,
            BrokerExecutionState.ACKNOWLEDGED,
            BrokerExecutionState.CANCELLED,
            BrokerExecutionState.REJECTED,
            BrokerExecutionState.EXPIRED,
        }
    ),
    BrokerExecutionState.UNKNOWN: frozenset(
        {
            BrokerExecutionState.UNKNOWN,
            BrokerExecutionState.ACKNOWLEDGED,
            BrokerExecutionState.PARTIAL_FILL,
            BrokerExecutionState.FILLED,
            BrokerExecutionState.CANCELLED,
            BrokerExecutionState.REJECTED,
            BrokerExecutionState.EXPIRED,
            BrokerExecutionState.RECONCILED,
        }
    ),
    BrokerExecutionState.ACKNOWLEDGED: frozenset(
        {
            BrokerExecutionState.PARTIAL_FILL,
            BrokerExecutionState.FILLED,
            BrokerExecutionState.CANCELLED,
            BrokerExecutionState.REJECTED,
            BrokerExecutionState.EXPIRED,
            BrokerExecutionState.PROTECTION_INTENDED,
        }
    ),
    BrokerExecutionState.PARTIAL_FILL: frozenset(
        {
            BrokerExecutionState.PARTIAL_FILL,
            BrokerExecutionState.FILLED,
            BrokerExecutionState.PROTECTION_INTENDED,
            BrokerExecutionState.CANCELLED,
        }
    ),
    BrokerExecutionState.FILLED: frozenset(
        {
            BrokerExecutionState.PROTECTION_INTENDED,
            BrokerExecutionState.TIME_EXIT,
            BrokerExecutionState.CONDITIONAL_EXIT,
            BrokerExecutionState.FLATTENED,
            BrokerExecutionState.RECONCILED,
        }
    ),
    BrokerExecutionState.PROTECTION_INTENDED: frozenset(
        {
            BrokerExecutionState.PROTECTION_ACCEPTED,
            BrokerExecutionState.PROTECTION_INTENDED,
            BrokerExecutionState.TIME_EXIT,
            BrokerExecutionState.FLATTENED,
        }
    ),
    BrokerExecutionState.PROTECTION_ACCEPTED: frozenset(
        {
            BrokerExecutionState.TIME_EXIT,
            BrokerExecutionState.CONDITIONAL_EXIT,
            BrokerExecutionState.FLATTENED,
            BrokerExecutionState.RECONCILED,
            BrokerExecutionState.REPLACED,
        }
    ),
    BrokerExecutionState.TIME_EXIT: frozenset({BrokerExecutionState.RECONCILED}),
    BrokerExecutionState.CONDITIONAL_EXIT: frozenset({BrokerExecutionState.RECONCILED}),
    BrokerExecutionState.FLATTENED: frozenset({BrokerExecutionState.RECONCILED}),
    BrokerExecutionState.CANCELLED: frozenset({BrokerExecutionState.RECONCILED}),
    BrokerExecutionState.REJECTED: frozenset({BrokerExecutionState.RECONCILED}),
    BrokerExecutionState.EXPIRED: frozenset({BrokerExecutionState.RECONCILED}),
    BrokerExecutionState.REPLACED: frozenset(
        {BrokerExecutionState.ACKNOWLEDGED, BrokerExecutionState.UNKNOWN}
    ),
    BrokerExecutionState.RECONCILED: frozenset({BrokerExecutionState.TERMINAL}),
    BrokerExecutionState.TERMINAL: frozenset(),
}


def transition_approval(
    current: ApprovalState, target: ApprovalState, *, reason: str
) -> ApprovalState:
    return _transition(current, target, reason, _APPROVAL)


def transition_email(
    current: EmailDeliveryState, target: EmailDeliveryState, *, reason: str
) -> EmailDeliveryState:
    return _transition(current, target, reason, _EMAIL)


def transition_broker(
    current: BrokerExecutionState, target: BrokerExecutionState, *, reason: str
) -> BrokerExecutionState:
    return _transition(current, target, reason, _BROKER)


def _transition[T](current: T, target: T, reason: str, allowed: dict[T, frozenset[T]]) -> T:
    if reason.strip() == "":
        raise TradeCompletionDurabilityRejected("TRANSITION_REASON_REQUIRED")
    if target is current:
        return current
    if target not in allowed.get(current, frozenset()):
        raise TradeCompletionDurabilityRejected("ILLEGAL_TRANSITION")
    return target
