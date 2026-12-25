"""Separate approval-reply intake. The StatsEdge selector is never reused."""

from __future__ import annotations

from dataclasses import dataclass, field
from email import policy
from email.parser import BytesParser
from email.utils import parseaddr

from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.gate import workflow_enabled
from swingtrade.lane3a.gmail_activation import commissioning_active
from swingtrade.lane3a.gmail_api import GmailApiPort, ProviderMessage
from swingtrade.lane3a.gmail_grant import (
    ALLOWED_REPLY_SELECTORS,
    INTAKE_GET_BUDGET,
    INTAKE_LIST_BUDGET,
    READONLY_SCOPE,
    CapabilityGrant,
    SourceIdentity,
    require_grant,
)
from swingtrade.lane3a.reply import parse_operator_reply
from swingtrade.lane3a.transport import InboundReply


@dataclass
class ReplyCheckpoint:
    seen_provider_ids: set[str] = field(default_factory=set)
    consumed_reply_ids: set[str] = field(default_factory=set)
    gets_used: int = 0
    lists_used: int = 0


@dataclass
class GmailReplyIntake:
    """Acquire Operator replies for one outstanding request."""

    port: GmailApiPort
    grant: CapabilityGrant | None
    source: SourceIdentity
    campaign_id: str
    authorized_senders: frozenset[str]
    now: int
    checkpoint: ReplyCheckpoint = field(default_factory=ReplyCheckpoint)
    crash_before_checkpoint: bool = False
    activation: object = None
    network_calls: int = 0
    _busy: bool = False

    def fetch(self, outgoing_message_id: str, request_id: str) -> tuple[InboundReply, ...]:
        if not workflow_enabled() and not commissioning_active(self.activation):
            raise TradeCompletionRejected("TRADE_COMPLETION_EMAIL_WORKFLOW_DISABLED")
        if self._busy:
            raise TradeCompletionRejected("CONCURRENT_REPLY_PROCESSING")
        self._busy = True
        try:
            return self._fetch(outgoing_message_id, request_id)
        finally:
            self._busy = False

    def _fetch(self, outgoing_message_id: str, request_id: str) -> tuple[InboundReply, ...]:
        grant = require_grant(
            self.grant,
            capability="GMAIL_REPLY_INTAKE",
            required_scope=READONLY_SCOPE,
            source=self.source,
            now=self.now,
            campaign_id=self.campaign_id,
            selector=None if self.grant is None else self.grant.selector,
        )
        if self.grant is None or self.grant.selector not in ALLOWED_REPLY_SELECTORS:
            raise TradeCompletionRejected("SELECTOR_REJECTED")
        if self.checkpoint.lists_used >= min(grant.budget_limit, INTAKE_LIST_BUDGET):
            raise TradeCompletionRejected("BUDGET_EXHAUSTED")
        self.checkpoint.lists_used += 1
        provider_ids = self.port.list_messages(grant.selector)
        accepted: list[InboundReply] = []
        for provider_id in provider_ids:
            if provider_id in self.checkpoint.seen_provider_ids:
                continue
            if self.checkpoint.gets_used >= INTAKE_GET_BUDGET:
                raise TradeCompletionRejected("BUDGET_EXHAUSTED")
            self.checkpoint.gets_used += 1
            message = self.port.get_message(provider_id)
            reply = self._classify(message, outgoing_message_id, request_id)
            if self.crash_before_checkpoint:
                raise TradeCompletionRejected("CRASH_BEFORE_REPLY_CHECKPOINT")
            self.checkpoint.seen_provider_ids.add(provider_id)
            if reply is not None:
                accepted.append(reply)
        if len(accepted) > 1:
            raise TradeCompletionRejected("PARALLEL_REPLY_CONFLICT")
        return tuple(accepted)

    def _classify(
        self,
        message: ProviderMessage,
        outgoing_message_id: str,
        request_id: str,
    ) -> InboundReply | None:
        if "SENT" in message.label_ids and "INBOX" not in message.label_ids:
            return None
        parsed = BytesParser(policy=policy.default).parsebytes(message.raw_rfc822)
        message_id = str(parsed.get("Message-ID", "")).strip()
        in_reply_to = str(parsed.get("In-Reply-To", "")).strip()
        references = str(parsed.get("References", "")).strip()
        from_header = str(parsed.get("From", ""))
        to_header = str(parsed.get("To", ""))
        expected = f"<{outgoing_message_id}@lane3a.invalid>"
        if message_id == expected or str(parsed.get("X-Lane3A-Request-ID", "")) == request_id:
            if in_reply_to == "":
                return None
        if in_reply_to != expected and expected not in references:
            return None
        sender = parseaddr(from_header)[1].strip().lower()
        if sender not in {item.lower() for item in self.authorized_senders}:
            raise TradeCompletionRejected("SENDER_SPOOFED")
        if parseaddr(to_header)[1].strip() == "":
            raise TradeCompletionRejected("WRONG_MAILBOX")
        body = parsed.get_content()
        if not isinstance(body, str):
            raise TradeCompletionRejected("MALFORMED_REPLY")
        if any(line.startswith(">") for line in body.splitlines()):
            raise TradeCompletionRejected("QUOTED_APPROVAL_IGNORED")
        parse_operator_reply(
            body,
            from_header=from_header,
            authenticated_sender=sender,
            receiver_auth_ok=True,
            authorized_senders=self.authorized_senders,
            message_id=message_id or message.provider_id,
        )
        if message.provider_id in self.checkpoint.consumed_reply_ids:
            raise TradeCompletionRejected("DUPLICATE_REPLY")
        self.checkpoint.consumed_reply_ids.add(message.provider_id)
        return InboundReply(
            message_id=message_id or message.provider_id,
            in_reply_to=outgoing_message_id,
            from_header=from_header,
            body=body,
            mime_raw=message.raw_rfc822,
        )
