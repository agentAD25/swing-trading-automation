"""Deterministic PAPER-only approval-request composer. No credentials."""

from __future__ import annotations

from dataclasses import dataclass

from swingtrade.lane3a.classification import ClassifiedTradeIdea
from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.tokens import body_digest, outgoing_message_id
from swingtrade.lane3a.types import PLACEHOLDER_RECIPIENT, PLACEHOLDER_REPLY_TO


@dataclass(frozen=True)
class ApprovalEmail:
    subject: str
    body: str
    recipient: str
    reply_to: str
    request_id: str
    outgoing_message_id: str
    body_digest: str


def compose_approval_request(
    idea: ClassifiedTradeIdea,
    *,
    request_id: str,
    nonce: str,
    token: str,
    expires_at: str,
    campaign_id: str,
    completion_revision: int,
    recipient: str = PLACEHOLDER_RECIPIENT,
    reply_to: str = PLACEHOLDER_REPLY_TO,
) -> ApprovalEmail:
    """Render one approval request. Real mailbox identities are not invented."""

    if idea.classification != "TRADE_IDEA_NEEDS_COMPLETION":
        raise TradeCompletionRejected("APPROVAL_REQUEST_NOT_APPLICABLE")
    if recipient.strip() == "" or reply_to.strip() == "":
        raise TradeCompletionRejected("RECIPIENT_UNCONFIGURED")
    symbol = idea.instrument.value or "UNRESOLVED"
    missing = ",".join(idea.missing_fields) if idea.missing_fields else "NONE"
    lines = [
        "PAPER_ONLY=True",
        "LIVE=DENIED",
        f"REQUEST_ID={request_id}",
        f"SOURCE_INSTRUCTION_ID={idea.source_instruction_id}",
        f"SOURCE_CONTENT_DIGEST={idea.source_content_digest}",
        f"COMPLETION_REVISION={completion_revision}",
        f"CAMPAIGN_ID={campaign_id}",
        f"SYMBOL={symbol}",
        f"SIDE={idea.side.value or '[required]'}",
        f"SOURCE_TIMESTAMP={idea.source_received_at.isoformat()}",
        f"SOURCE_ENTRY={idea.entry.value or 'MISSING'}",
        f"SOURCE_STOP={idea.stop.value or 'MISSING'}",
        f"SOURCE_TARGET={idea.targets.value or 'MISSING'}",
        f"MISSING_FIELDS={missing}",
        "ENTRY_LIMIT=[required]",
        "STOP_LOSS=[required]",
        "TARGET_1=[required]",
        "QUANTITY=[required]",
        "ORDER_TYPE=[required]",
        "TIME_IN_FORCE=[required]",
        "VALID_UNTIL=[required]",
        "DECISION=APPROVE|REJECT",
        f"NONCE={nonce}",
        f"APPROVAL_TOKEN={token}",
        f"EXPIRES_AT={expires_at}",
        "REJECT=DECISION=REJECT with the same REQUEST_ID and APPROVAL_TOKEN",
        "Reply must echo SOURCE_CONTENT_DIGEST, REQUEST_ID, and COMPLETION_REVISION.",
        "A shared nonce in email is not independent proof of Operator identity.",
        "Economic authorization requires attended confirmation of the approved fields.",
        "Quoted historical approval text is not a new approval.",
    ]
    body = "\n".join(lines) + "\n"
    digest = body_digest(body)
    subject = f"TRADE APPROVAL REQUIRED — {symbol} — {request_id}"
    return ApprovalEmail(
        subject=subject,
        body=body,
        recipient=recipient,
        reply_to=reply_to,
        request_id=request_id,
        outgoing_message_id=outgoing_message_id(request_id, completion_revision, digest),
        body_digest=digest,
    )
