"""Provider-neutral outbound email transport. Development uses a mock only."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from swingtrade.gmail_credential.identity import CANONICAL_TARGET, NATIVE_BACKEND_ENABLED
from swingtrade.lane3a.composer import ApprovalEmail
from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.gate import workflow_enabled
from swingtrade.lane3a.types import SendOutcome


@dataclass(frozen=True)
class SendResult:
    outcome: SendOutcome
    outgoing_message_id: str
    provider_ack_id: str | None
    reason: str


class EmailTransport(Protocol):
    def send(self, message: ApprovalEmail) -> SendResult:
        """Attempt one send. Unknown outcomes must not be treated as SENT."""


@dataclass
class MockEmailTransport:
    """In-memory transport. It never opens a socket or reads credentials."""

    sent: dict[str, ApprovalEmail] = field(default_factory=dict)
    fail_next: bool = False
    unknown_next: bool = False
    network_calls: int = 0

    def send(self, message: ApprovalEmail) -> SendResult:
        if self.fail_next:
            self.fail_next = False
            return SendResult(
                SendOutcome.FAILED, message.outgoing_message_id, None, "MOCK_SEND_FAILED"
            )
        if self.unknown_next:
            self.unknown_next = False
            self.sent[message.outgoing_message_id] = message
            return SendResult(
                SendOutcome.UNKNOWN,
                message.outgoing_message_id,
                None,
                "MOCK_SEND_UNACKNOWLEDGED",
            )
        existing = self.sent.get(message.outgoing_message_id)
        if existing is not None:
            return SendResult(
                SendOutcome.SENT,
                message.outgoing_message_id,
                "mock-ack-" + message.outgoing_message_id,
                "IDEMPOTENT_REPLAY",
            )
        self.sent[message.outgoing_message_id] = message
        return SendResult(
            SendOutcome.SENT,
            message.outgoing_message_id,
            "mock-ack-" + message.outgoing_message_id,
            "MOCK_SENT",
        )

    def reconcile(self, outgoing_message_id: str) -> SendResult:
        """Reconcile an UNKNOWN send using the stable outgoing identity."""

        if outgoing_message_id in self.sent:
            return SendResult(
                SendOutcome.SENT,
                outgoing_message_id,
                "mock-ack-" + outgoing_message_id,
                "RECONCILED_SENT",
            )
        return SendResult(SendOutcome.UNKNOWN, outgoing_message_id, None, "DELIVERY_UNCONFIRMED")


@dataclass(frozen=True)
class InboundReply:
    message_id: str
    in_reply_to: str
    from_header: str
    body: str
    mime_raw: bytes | None = None


@dataclass
class MockReplyInbox:
    """In-memory reply channel. It never opens a mailbox or reads credentials."""

    replies: list[InboundReply] = field(default_factory=list)
    network_calls: int = 0

    def deliver(self, reply: InboundReply) -> None:
        self.replies.append(reply)

    def fetch(self, in_reply_to: str) -> tuple[InboundReply, ...]:
        return tuple(item for item in self.replies if item.in_reply_to == in_reply_to)


@dataclass
class FailClosedGmailTransport:
    """Separately named Gmail adapter. Live send and reply intake stay denied."""

    custody_target: str = CANONICAL_TARGET
    network_calls: int = 0
    send_authorized: bool = False
    reply_intake_authorized: bool = False

    def send(self, message: ApprovalEmail) -> SendResult:
        del message
        if not workflow_enabled():
            raise TradeCompletionRejected("TRADE_COMPLETION_EMAIL_WORKFLOW_DISABLED")
        if NATIVE_BACKEND_ENABLED:
            raise TradeCompletionRejected("COMPETING_CREDENTIAL_BACKEND_DENIED")
        if self.custody_target != CANONICAL_TARGET:
            raise TradeCompletionRejected("CREDENTIAL_TARGET_REJECTED")
        raise TradeCompletionRejected("GMAIL_SEND_UNAUTHORIZED")

    def reconcile(self, outgoing_message_id: str) -> SendResult:
        del outgoing_message_id
        raise TradeCompletionRejected("GMAIL_SEND_UNAUTHORIZED")

    def fetch_replies(self, in_reply_to: str) -> tuple[InboundReply, ...]:
        del in_reply_to
        if not workflow_enabled():
            raise TradeCompletionRejected("TRADE_COMPLETION_EMAIL_WORKFLOW_DISABLED")
        raise TradeCompletionRejected("GMAIL_REPLY_INTAKE_UNAUTHORIZED")
