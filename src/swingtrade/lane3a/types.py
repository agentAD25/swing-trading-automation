"""Shared Lane 3A enumerations and provenance records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class FieldProvenance(StrEnum):
    STATSEDGE_SOURCE = "STATSEDGE_SOURCE"
    OPERATOR_SUPPLIED = "OPERATOR_SUPPLIED"
    SYSTEM_DERIVED = "SYSTEM_DERIVED"
    UNRESOLVED = "UNRESOLVED"


class IdeaClassification(StrEnum):
    TRADE_IDEA_NEEDS_COMPLETION = "TRADE_IDEA_NEEDS_COMPLETION"
    COMPLETE_INSTRUCTION_CANDIDATE = "COMPLETE_INSTRUCTION_CANDIDATE"
    NOT_A_TRADE = "NOT_A_TRADE"
    REJECTED_UNAUTHENTICATED = "REJECTED_UNAUTHENTICATED"
    REJECTED_STALE = "REJECTED_STALE"
    REJECTED_AMBIGUOUS = "REJECTED_AMBIGUOUS"
    REJECTED_AMENDMENT_OR_CANCEL = "REJECTED_AMENDMENT_OR_CANCEL"
    REJECTED_MALFORMED = "REJECTED_MALFORMED"
    DUPLICATE_PROVIDER_MESSAGE = "DUPLICATE_PROVIDER_MESSAGE"


class ApprovalState(StrEnum):
    IDEA_DETECTED = "IDEA_DETECTED"
    COMPLETION_REQUIRED = "COMPLETION_REQUIRED"
    APPROVAL_REQUEST_PREPARED = "APPROVAL_REQUEST_PREPARED"
    APPROVAL_SEND_PENDING = "APPROVAL_SEND_PENDING"
    APPROVAL_SENT = "APPROVAL_SENT"
    AWAITING_OPERATOR_REPLY = "AWAITING_OPERATOR_REPLY"
    REPLY_RECEIVED = "REPLY_RECEIVED"
    REPLY_REJECTED = "REPLY_REJECTED"
    APPROVED = "APPROVED"
    EXPIRED = "EXPIRED"
    CANCELLED = "CANCELLED"
    CONFLICT = "CONFLICT"
    HANDOFF_READY = "HANDOFF_READY"
    HANDOFF_CONSUMED = "HANDOFF_CONSUMED"
    SEND_UNKNOWN = "SEND_UNKNOWN"
    REVOKED = "REVOKED"


class SendOutcome(StrEnum):
    SENT = "SENT"
    FAILED = "FAILED"
    UNKNOWN = "UNKNOWN"


class TimeRuleKind(StrEnum):
    CLOSE_BY_INSTANT = "CLOSE_BY_INSTANT"
    CLOSE_AT_SESSION_END = "CLOSE_AT_SESSION_END"
    CANCEL_UNFILLED_ENTRY_AFTER = "CANCEL_UNFILLED_ENTRY_AFTER"
    EXIT_IF_TARGET_NOT_REACHED_BY = "EXIT_IF_TARGET_NOT_REACHED_BY"
    EXIT_AFTER_MAX_HOLDING = "EXIT_AFTER_MAX_HOLDING"
    EVALUATE_CONDITION_AT = "EVALUATE_CONDITION_AT"
    CANCEL_PROTECTIVE_AFTER_CLOSE = "CANCEL_PROTECTIVE_AFTER_CLOSE"


SCHEMA_VERSION = "lane3a.completion.1"
PAPER_HOST = "paper-api.alpaca.markets"
LIVE_HOST = "api.alpaca.markets"
PLACEHOLDER_RECIPIENT = "operator-approval@example.invalid"
PLACEHOLDER_REPLY_TO = "approval-replies@example.invalid"
MAX_REPLY_BYTES = 16_384
REQUIRED_COMPLETION_FIELDS = (
    "instrument",
    "side",
    "quantity",
    "entry_order_type",
    "entry_limit_price",
    "time_in_force",
    "entry_valid_until",
    "stop_loss_price",
    "take_profit_targets",
)


@dataclass(frozen=True)
class ProvenancedValue:
    """One economic or identity field with an immutable provenance label."""

    value: str
    provenance: FieldProvenance

    def present(self) -> bool:
        return self.value not in {"", "NONE", "UNRESOLVED"}
