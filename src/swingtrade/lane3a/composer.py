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
    missing = list(idea.missing_fields)
    for extra in ("holding_period", "conditional_exit"):
        if extra not in missing:
            missing.append(extra)
    missing_text = ",".join(missing) if missing else "NONE"
    lines = [
        "PAPER_ONLY=True",
        "LIVE=DENIED",
        f"REQUEST_ID={request_id}",
        f"SOURCE_INSTRUCTION_ID={idea.source_instruction_id}",
        f"SOURCE_CONTENT_DIGEST={idea.source_content_digest}",
        f"SOURCE_FINGERPRINT={idea.source_fingerprint}",
        f"COMPLETION_REVISION={completion_revision}",
        f"CAMPAIGN_ID={campaign_id}",
        "ACCOUNT_BINDING=UNBOUND",
        f"SYMBOL={symbol}",
        f"SIDE={idea.side.value or '[required]'}",
        f"SOURCE_TIMESTAMP={idea.source_received_at.isoformat()}",
        f"SOURCE_ENTRY={idea.entry.value or 'MISSING'}",
        f"SOURCE_STOP={idea.stop.value or 'MISSING'}",
        f"SOURCE_TARGET={idea.targets.value or 'MISSING'}",
        f"SOURCE_QUANTITY={idea.quantity.value or 'MISSING'}",
        f"MISSING_FIELDS={missing_text}",
        "OPTIONAL_EXIT_FIELDS=STOP_TRIGGER,TARGET_2,TARGET_3,HOLDING_PERIOD,HOLDING_UNIT,CLOSE_BY_DATE,CLOSE_BY_TIME,TIMEZONE,TIME_RULE,CONDITION,CONDITIONAL_CLOSE_DATE,ENTRY_EXPIRES",
        "SUPPORTED_STOP_TRIGGERS=LAST,STOP,STOP_LIMIT",
        "SESSION_CLOSE_STOP=UNRESOLVED_UNTIL_DOWNSTREAM_SUPPORT",
        "SUPPORTED_CONDITIONS=LAST_PRICE_AT_OR_BELOW_STOP,LAST_PRICE_AT_OR_ABOVE_TARGET,TARGET_NOT_REACHED,POSITION_STILL_OPEN",
        "UNSUPPORTED_RULES=remain unresolved and block executable handoff",
        "ENTRY_LIMIT=[required]",
        "STOP_LOSS=[required]",
        "STOP_TRIGGER=LAST",
        "TARGET_1=[required]",
        "QUANTITY=[required]",
        "ORDER_TYPE=[required]",
        "TIME_IN_FORCE=[required]",
        "VALID_UNTIL=[required]",
        "HOLDING_PERIOD=[optional]",
        "HOLDING_UNIT=CALENDAR_DAY|TRADING_SESSION",
        "DECISION=APPROVE|REJECT",
        f"NONCE={nonce}",
        f"APPROVAL_TOKEN={token}",
        f"EXPIRES_AT={expires_at}",
        "REJECT=DECISION=REJECT with the same REQUEST_ID and APPROVAL_TOKEN",
        "Reply must echo SOURCE_CONTENT_DIGEST, REQUEST_ID, and COMPLETION_REVISION.",
        "Supply only missing or revisable fields.",
        "Do not overwrite authenticated source economics.",
        "A shared nonce in email is not independent proof of Operator identity.",
        "Economic authorization requires attended confirmation of the approved fields.",
        "Quoted historical approval text is not a new approval.",
        "Gmail reply history after the authored KEY=VALUE block is ignored.",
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


_ECONOMIC_MISSING = (
    ("entry_limit_price", "ENTRY_LIMIT"),
    ("stop_loss_price", "STOP_LOSS"),
    ("take_profit_targets", "TARGET_1"),
    ("quantity", "QUANTITY"),
    ("order_type", "ORDER_TYPE"),
    ("time_in_force", "TIME_IN_FORCE"),
    ("valid_until", "VALID_UNTIL"),
)


def compose_simplified_reply_template(idea: ClassifiedTradeIdea) -> str:
    """Future Operator body. Technical identifiers stay in durable request state."""

    if idea.classification != "TRADE_IDEA_NEEDS_COMPLETION":
        raise TradeCompletionRejected("APPROVAL_REQUEST_NOT_APPLICABLE")
    lines = [
        "Reply with only the missing economic fields and an explicit decision.",
        "A rejection may be only DECISION=REJECT.",
        "Quoted historical approval text is not a new approval.",
    ]
    missing = set(idea.missing_fields)
    requested = [label for field, label in _ECONOMIC_MISSING if field in missing]
    if not requested:
        requested = ["DECISION"]
    for label in requested:
        if label != "DECISION":
            lines.append(f"{label}=[required]")
    lines.append("DECISION=APPROVE|REJECT")
    return "\n".join(lines) + "\n"
