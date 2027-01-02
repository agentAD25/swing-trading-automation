"""Explicit approval-request transitions. Restarts do not resend mail."""

from __future__ import annotations

from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.types import ApprovalState

_ALLOWED: dict[ApprovalState, frozenset[ApprovalState]] = {
    ApprovalState.IDEA_DETECTED: frozenset(
        {ApprovalState.COMPLETION_REQUIRED, ApprovalState.CANCELLED, ApprovalState.CONFLICT}
    ),
    ApprovalState.COMPLETION_REQUIRED: frozenset(
        {
            ApprovalState.APPROVAL_REQUEST_PREPARED,
            ApprovalState.CANCELLED,
            ApprovalState.EXPIRED,
            ApprovalState.CONFLICT,
        }
    ),
    ApprovalState.APPROVAL_REQUEST_PREPARED: frozenset(
        {ApprovalState.APPROVAL_SEND_PENDING, ApprovalState.CANCELLED, ApprovalState.EXPIRED}
    ),
    ApprovalState.APPROVAL_SEND_PENDING: frozenset(
        {
            ApprovalState.APPROVAL_SENT,
            ApprovalState.SEND_UNKNOWN,
            ApprovalState.CANCELLED,
        }
    ),
    ApprovalState.SEND_UNKNOWN: frozenset(
        {ApprovalState.APPROVAL_SENT, ApprovalState.SEND_UNKNOWN, ApprovalState.CANCELLED}
    ),
    ApprovalState.APPROVAL_SENT: frozenset({ApprovalState.AWAITING_OPERATOR_REPLY}),
    ApprovalState.AWAITING_OPERATOR_REPLY: frozenset(
        {
            ApprovalState.REPLY_RECEIVED,
            ApprovalState.EXPIRED,
            ApprovalState.CANCELLED,
            ApprovalState.CONFLICT,
            ApprovalState.REVOKED,
        }
    ),
    ApprovalState.REPLY_RECEIVED: frozenset(
        {
            ApprovalState.APPROVED,
            ApprovalState.REPLY_REJECTED,
            ApprovalState.CANCELLED,
            ApprovalState.CONFLICT,
            ApprovalState.EXPIRED,
        }
    ),
    ApprovalState.REPLY_REJECTED: frozenset(
        {ApprovalState.AWAITING_OPERATOR_REPLY, ApprovalState.CANCELLED, ApprovalState.EXPIRED}
    ),
    ApprovalState.APPROVED: frozenset(
        {ApprovalState.HANDOFF_READY, ApprovalState.REVOKED, ApprovalState.CONFLICT}
    ),
    ApprovalState.HANDOFF_READY: frozenset(
        {ApprovalState.HANDOFF_CONSUMED, ApprovalState.REVOKED, ApprovalState.CONFLICT}
    ),
    ApprovalState.HANDOFF_CONSUMED: frozenset({ApprovalState.REVOKED}),
    ApprovalState.EXPIRED: frozenset(),
    ApprovalState.CANCELLED: frozenset(),
    ApprovalState.CONFLICT: frozenset(),
    ApprovalState.REVOKED: frozenset(),
}


def transition(current: ApprovalState, target: ApprovalState, *, reason: str) -> ApprovalState:
    if reason.strip() == "":
        raise TradeCompletionRejected("TRANSITION_REASON_REQUIRED")
    allowed = _ALLOWED.get(current, frozenset())
    if target not in allowed:
        raise TradeCompletionRejected("ILLEGAL_TRANSITION")
    return target
