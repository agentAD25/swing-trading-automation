"""Provider-neutral outbound email transport. Development uses a mock only."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from swingtrade.lane3a.composer import ApprovalEmail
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
