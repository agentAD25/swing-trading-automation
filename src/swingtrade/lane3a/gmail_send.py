"""Gated Gmail send adapter. Ambiguous outcomes are not retried."""

from __future__ import annotations

from dataclasses import dataclass, field

from swingtrade.lane3a.composer import ApprovalEmail
from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.gate import workflow_enabled
from swingtrade.lane3a.gmail_activation import commissioning_active
from swingtrade.lane3a.gmail_api import GmailApiPort
from swingtrade.lane3a.gmail_grant import (
    SEND_BUDGET,
    SEND_SCOPE,
    CapabilityGrant,
    SourceIdentity,
    require_grant,
)
from swingtrade.lane3a.gmail_ledger import FileSendLedger
from swingtrade.lane3a.gmail_mime import build_request_mime, require_mailbox
from swingtrade.lane3a.transport import SendResult
from swingtrade.lane3a.types import SendOutcome


@dataclass(frozen=True)
class SendAttempt:
    outgoing_message_id: str
    request_id: str
    outcome: str
    provider_ack_id: str | None
    reason: str


@dataclass
class GmailSendAdapter:
    """Real send call chain up to the injected Gmail API port."""

    port: GmailApiPort
    grant: CapabilityGrant | None
    source: SourceIdentity
    sender: str
    campaign_id: str
    now: int
    allow_synthetic: bool = False
    attempts: dict[str, SendAttempt] = field(default_factory=dict)
    ledger: FileSendLedger | None = None
    activation: object = None
    network_calls: int = 0

    def __post_init__(self) -> None:
        if self.ledger is not None and not self.attempts:
            loaded = self.ledger.load()
            restored: dict[str, SendAttempt] = {}
            for key, value in loaded.items():
                if type(value) is not dict:
                    raise TradeCompletionRejected("SEND_LEDGER_INVALID")
                ack = value.get("provider_ack_id")
                restored[key] = SendAttempt(
                    str(value["outgoing_message_id"]),
                    str(value["request_id"]),
                    str(value["outcome"]),
                    None if ack in {None, ""} else str(ack),
                    str(value["reason"]),
                )
            self.attempts = restored

    def send(self, message: ApprovalEmail) -> SendResult:
        if not workflow_enabled() and not commissioning_active(self.activation):
            raise TradeCompletionRejected("TRADE_COMPLETION_EMAIL_WORKFLOW_DISABLED")
        grant = require_grant(
            self.grant,
            capability="GMAIL_SEND",
            required_scope=SEND_SCOPE,
            source=self.source,
            now=self.now,
            campaign_id=self.campaign_id,
        )
        if grant.budget_limit > SEND_BUDGET:
            raise TradeCompletionRejected("BUDGET_EXHAUSTED")
        sender = require_mailbox(self.sender, allow_synthetic=self.allow_synthetic)
        require_mailbox(message.recipient, allow_synthetic=self.allow_synthetic)
        existing = self.attempts.get(message.outgoing_message_id)
        if existing is not None:
            if existing.outcome == SendOutcome.UNKNOWN.value:
                raise TradeCompletionRejected("SEND_UNKNOWN_REQUIRES_RECONCILIATION")
            if existing.outcome == SendOutcome.SENT.value:
                return SendResult(
                    SendOutcome.SENT,
                    message.outgoing_message_id,
                    existing.provider_ack_id,
                    "IDEMPOTENT_REPLAY",
                )
            raise TradeCompletionRejected("DUPLICATE_SEND_DENIED")
        if len(self.attempts) >= grant.budget_limit:
            raise TradeCompletionRejected("BUDGET_EXHAUSTED")
        raw = build_request_mime(message, sender=sender, allow_synthetic=self.allow_synthetic)
        self.attempts[message.outgoing_message_id] = SendAttempt(
            message.outgoing_message_id,
            message.request_id,
            SendOutcome.UNKNOWN.value,
            None,
            "SEND_PENDING",
        )
        self._persist()
        try:
            ack = self.port.send_raw(raw)
        except TradeCompletionRejected as error:
            if error.code in {"PROVIDER_TIMEOUT", "CRASH_AFTER_SEND_ACK"}:
                self.attempts[message.outgoing_message_id] = SendAttempt(
                    message.outgoing_message_id,
                    message.request_id,
                    SendOutcome.UNKNOWN.value,
                    None,
                    error.code,
                )
                self._persist()
                return SendResult(
                    SendOutcome.UNKNOWN,
                    message.outgoing_message_id,
                    None,
                    error.code,
                )
            self.attempts[message.outgoing_message_id] = SendAttempt(
                message.outgoing_message_id,
                message.request_id,
                SendOutcome.FAILED.value,
                None,
                error.code,
            )
            self._persist()
            raise
        if ack.provider_id.strip() == "" or "SENT" not in ack.label_ids:
            self.attempts[message.outgoing_message_id] = SendAttempt(
                message.outgoing_message_id,
                message.request_id,
                SendOutcome.UNKNOWN.value,
                ack.provider_id or None,
                "PROVIDER_ACK_INVALID",
            )
            self._persist()
            return SendResult(
                SendOutcome.UNKNOWN,
                message.outgoing_message_id,
                ack.provider_id or None,
                "PROVIDER_ACK_INVALID",
            )
        self.attempts[message.outgoing_message_id] = SendAttempt(
            message.outgoing_message_id,
            message.request_id,
            SendOutcome.SENT.value,
            ack.provider_id,
            "PROVIDER_ACKNOWLEDGED",
        )
        self._persist()
        return SendResult(
            SendOutcome.SENT,
            message.outgoing_message_id,
            ack.provider_id,
            "PROVIDER_ACKNOWLEDGED",
        )

    def reconcile(self, outgoing_message_id: str) -> SendResult:
        current = self.attempts.get(outgoing_message_id)
        if current is None:
            raise TradeCompletionRejected("SEND_ATTEMPT_ABSENT")
        if current.outcome == SendOutcome.SENT.value:
            return SendResult(
                SendOutcome.SENT,
                outgoing_message_id,
                current.provider_ack_id,
                "RECONCILED_SENT",
            )
        raise TradeCompletionRejected("SEND_UNKNOWN_REQUIRES_RECONCILIATION")

    def sanitized_receipt(self, outgoing_message_id: str) -> dict[str, str]:
        current = self.attempts.get(outgoing_message_id)
        if current is None:
            raise TradeCompletionRejected("SEND_ATTEMPT_ABSENT")
        return {
            "outgoing_message_id": current.outgoing_message_id,
            "request_id": current.request_id,
            "outcome": current.outcome,
            "reason": current.reason,
        }

    def _persist(self) -> None:
        if self.ledger is not None:
            self.ledger.save(
                {
                    key: {
                        "outgoing_message_id": item.outgoing_message_id,
                        "request_id": item.request_id,
                        "outcome": item.outcome,
                        "provider_ack_id": item.provider_ack_id,
                        "reason": item.reason,
                    }
                    for key, item in self.attempts.items()
                }
            )
