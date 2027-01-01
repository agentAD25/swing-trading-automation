"""Independent operator-reply parser. The StatsEdge source parser is unchanged."""

from __future__ import annotations

import re
from dataclasses import dataclass
from email.utils import parseaddr

from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.tokens import token_matches
from swingtrade.lane3a.types import MAX_REPLY_BYTES

_QUOTE = re.compile(r"^>")
_FORWARD = re.compile(r"(?i)(-+\s*forwarded message\s*-+|begin forwarded message)")
_ORIGINAL = re.compile(r"(?i)^-+\s*original message\s*-+")
_ON_WROTE = re.compile(r"(?i)^on .+ wrote:\s*$")
_REQUIRED = (
    "REQUEST_ID",
    "SOURCE_INSTRUCTION_ID",
    "SOURCE_CONTENT_DIGEST",
    "COMPLETION_REVISION",
    "SYMBOL",
    "SIDE",
    "ENTRY_LIMIT",
    "STOP_LOSS",
    "TARGET_1",
    "QUANTITY",
    "VALID_UNTIL",
    "DECISION",
    "NONCE",
    "APPROVAL_TOKEN",
    "CAMPAIGN_ID",
)
_ALLOWED_KEYS = frozenset(
    (
        *_REQUIRED,
        "TARGET_2",
        "TARGET_3",
        "ORDER_TYPE",
        "TIME_IN_FORCE",
        "TIME_RULE",
        "CONDITION",
    )
)
_ECONOMIC_REPLY_KEYS = frozenset(
    {
        "ENTRY_LIMIT",
        "STOP_LOSS",
        "TARGET_1",
        "TARGET_2",
        "TARGET_3",
        "QUANTITY",
        "DECISION",
        "ORDER_TYPE",
        "TIME_IN_FORCE",
    }
)
_PLACEHOLDER_MARKERS = (
    "<copy from email>",
    "<copy from the email>",
    "<copy from sent message>",
    "[required]",
    "[copy",
)


@dataclass(frozen=True)
class OperatorReply:
    request_id: str
    source_instruction_id: str
    source_content_digest: str
    completion_revision: int
    symbol: str
    side: str
    entry_limit: str
    stop_loss: str
    targets: tuple[str, ...]
    quantity: str
    valid_until: str
    decision: str
    nonce: str
    approval_token: str
    campaign_id: str
    order_type: str
    time_in_force: str
    sender: str
    message_id: str


def parse_operator_reply(
    raw_body: str,
    *,
    from_header: str,
    authenticated_sender: str,
    receiver_auth_ok: bool,
    authorized_senders: frozenset[str],
    message_id: str,
    attachments: tuple[str, ...] = (),
) -> OperatorReply:
    """Parse one unquoted reply. Display names and quoted history are ignored."""

    if type(raw_body) is not str:
        raise TradeCompletionRejected("MALFORMED_REPLY")
    encoded = raw_body.encode("utf-8")
    if len(encoded) > MAX_REPLY_BYTES:
        raise TradeCompletionRejected("OVERSIZED_REPLY")
    if attachments:
        raise TradeCompletionRejected("UNTRUSTED_ATTACHMENT")
    if not receiver_auth_ok:
        raise TradeCompletionRejected("SENDER_UNAUTHENTICATED")
    sender = authenticated_sender.strip().lower()
    display_ignored = parseaddr(from_header)[1].strip().lower()
    del display_ignored
    if sender not in {item.lower() for item in authorized_senders}:
        raise TradeCompletionRejected("SENDER_SPOOFED")
    if _FORWARD.search(raw_body):
        raise TradeCompletionRejected("FORWARDED_APPROVAL")
    fields = _unquoted_fields(trusted_unquoted_body(raw_body))
    _reject_placeholders(fields)
    missing = [key for key in _REQUIRED if key not in fields or fields[key] == ""]
    if missing:
        raise TradeCompletionRejected("MISSING_REQUIRED_FIELDS")
    if "TIME_RULE" in fields or "CONDITION" in fields:
        raise TradeCompletionRejected("UNAPPROVED_CONDITIONAL_EXIT")
    if fields["DECISION"] not in {"APPROVE", "REJECT"}:
        raise TradeCompletionRejected("DECISION_REJECTED")
    try:
        revision = int(fields["COMPLETION_REVISION"])
    except ValueError as error:
        raise TradeCompletionRejected("REVISION_REJECTED") from error
    targets = [fields["TARGET_1"]]
    if "TARGET_2" in fields:
        targets.append(fields["TARGET_2"])
    if "TARGET_3" in fields:
        targets.append(fields["TARGET_3"])
    return OperatorReply(
        request_id=fields["REQUEST_ID"],
        source_instruction_id=fields["SOURCE_INSTRUCTION_ID"],
        source_content_digest=fields["SOURCE_CONTENT_DIGEST"],
        completion_revision=revision,
        symbol=fields["SYMBOL"],
        side=fields["SIDE"],
        entry_limit=fields["ENTRY_LIMIT"],
        stop_loss=fields["STOP_LOSS"],
        targets=tuple(targets),
        quantity=fields["QUANTITY"],
        valid_until=fields["VALID_UNTIL"],
        decision=fields["DECISION"],
        nonce=fields["NONCE"],
        approval_token=fields["APPROVAL_TOKEN"],
        campaign_id=fields["CAMPAIGN_ID"],
        order_type=fields.get("ORDER_TYPE", "LIMIT"),
        time_in_force=fields.get("TIME_IN_FORCE", "DAY"),
        sender=sender,
        message_id=message_id,
    )


def verify_reply_binding(
    reply: OperatorReply,
    *,
    request_id: str,
    source_instruction_id: str,
    source_content_digest: str,
    completion_revision: int,
    nonce: str,
    expected_token: str,
    campaign_id: str,
    expires_at: int,
    now: int,
    expected_symbol: str,
    expected_side: str,
) -> None:
    """Bind the reply to the outstanding request. Mismatches fail closed."""

    if now >= expires_at:
        raise TradeCompletionRejected("APPROVAL_EXPIRED")
    if reply.request_id != request_id:
        raise TradeCompletionRejected("REQUEST_ID_MISMATCH")
    if reply.source_instruction_id != source_instruction_id:
        raise TradeCompletionRejected("SOURCE_IDENTITY_MISMATCH")
    if reply.source_content_digest != source_content_digest:
        raise TradeCompletionRejected("CHANGED_SOURCE_DIGEST")
    if reply.completion_revision != completion_revision:
        raise TradeCompletionRejected("REVISION_CONFLICT")
    if reply.nonce != nonce:
        raise TradeCompletionRejected("NONCE_MISMATCH")
    if not token_matches(expected_token, reply.approval_token):
        raise TradeCompletionRejected("APPROVAL_TOKEN_INVALID")
    if reply.campaign_id != campaign_id:
        raise TradeCompletionRejected("STALE_CAMPAIGN")
    if expected_symbol and reply.symbol != expected_symbol:
        raise TradeCompletionRejected("SYMBOL_MUTATED")
    if expected_side and reply.side != expected_side:
        raise TradeCompletionRejected("SIDE_MUTATED")


def parse_simplified_operator_reply(
    raw_body: str,
    *,
    from_header: str,
    authenticated_sender: str,
    receiver_auth_ok: bool,
    authorized_senders: frozenset[str],
    message_id: str,
    request_id: str,
    source_instruction_id: str,
    source_content_digest: str,
    completion_revision: int,
    symbol: str,
    side: str,
    valid_until: str,
    nonce: str,
    approval_token: str,
    campaign_id: str,
) -> OperatorReply:
    """Bind a future economic-only reply to stored request metadata.

    Transport correlation remains mandatory in the intake path. This parser
    never treats subject, display name, or thread membership as authorization.
    """

    if type(raw_body) is not str:
        raise TradeCompletionRejected("MALFORMED_REPLY")
    fields = _unquoted_fields(trusted_unquoted_body(raw_body))
    _reject_placeholders(fields)
    extra = [key for key in fields if key not in _ECONOMIC_REPLY_KEYS]
    if extra:
        return parse_operator_reply(
            raw_body,
            from_header=from_header,
            authenticated_sender=authenticated_sender,
            receiver_auth_ok=receiver_auth_ok,
            authorized_senders=authorized_senders,
            message_id=message_id,
        )
    reconstructed = "\n".join(
        [
            f"REQUEST_ID={request_id}",
            f"SOURCE_INSTRUCTION_ID={source_instruction_id}",
            f"SOURCE_CONTENT_DIGEST={source_content_digest}",
            f"COMPLETION_REVISION={completion_revision}",
            f"SYMBOL={symbol}",
            f"SIDE={side}",
            f"ENTRY_LIMIT={fields.get('ENTRY_LIMIT', '')}",
            f"STOP_LOSS={fields.get('STOP_LOSS', '')}",
            f"TARGET_1={fields.get('TARGET_1', '')}",
            f"QUANTITY={fields.get('QUANTITY', '')}",
            f"VALID_UNTIL={valid_until}",
            f"DECISION={fields.get('DECISION', '')}",
            f"NONCE={nonce}",
            f"APPROVAL_TOKEN={approval_token}",
            f"CAMPAIGN_ID={campaign_id}",
        ]
    )
    if "TARGET_2" in fields:
        reconstructed += f"\nTARGET_2={fields['TARGET_2']}"
    if "TARGET_3" in fields:
        reconstructed += f"\nTARGET_3={fields['TARGET_3']}"
    if "ORDER_TYPE" in fields:
        reconstructed += f"\nORDER_TYPE={fields['ORDER_TYPE']}"
    if "TIME_IN_FORCE" in fields:
        reconstructed += f"\nTIME_IN_FORCE={fields['TIME_IN_FORCE']}"
    return parse_operator_reply(
        reconstructed + "\n",
        from_header=from_header,
        authenticated_sender=authenticated_sender,
        receiver_auth_ok=receiver_auth_ok,
        authorized_senders=authorized_senders,
        message_id=message_id,
    )


def trusted_unquoted_body(raw_body: str) -> str:
    """Keep the Operator-authored prefix. Quoted history and signatures are ignored."""

    kept: list[str] = []
    for raw in raw_body.splitlines():
        line = raw.strip()
        if line in {"--", "-- "} or line.startswith("-- "):
            break
        if _QUOTE.match(line) or _ORIGINAL.match(line) or _ON_WROTE.match(line):
            break
        kept.append(raw)
    return "\n".join(kept) + ("\n" if kept else "")


def _reject_placeholders(fields: dict[str, str]) -> None:
    for value in fields.values():
        lowered = value.strip().lower()
        if any(marker in lowered for marker in _PLACEHOLDER_MARKERS):
            raise TradeCompletionRejected("PLACEHOLDER_VALUES")
        if lowered.startswith("<") and lowered.endswith(">") and "copy" in lowered:
            raise TradeCompletionRejected("PLACEHOLDER_VALUES")


def _unquoted_fields(raw_body: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    decisions = 0
    for raw in raw_body.splitlines():
        line = raw.strip()
        if line == "":
            continue
        if _QUOTE.match(line) or _ORIGINAL.match(line) or _ON_WROTE.match(line):
            raise TradeCompletionRejected("QUOTED_APPROVAL_IGNORED")
        if "=" not in line:
            raise TradeCompletionRejected("MALFORMED_REPLY")
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if key not in _ALLOWED_KEYS:
            raise TradeCompletionRejected("MALFORMED_REPLY")
        if key in fields:
            raise TradeCompletionRejected("CONTRADICTORY_INSTRUCTIONS")
        if key == "DECISION":
            decisions += 1
        fields[key] = value
    if decisions > 1:
        raise TradeCompletionRejected("CONTRADICTORY_INSTRUCTIONS")
    if "DECISION" not in fields:
        raise TradeCompletionRejected("QUOTED_APPROVAL_IGNORED")
    return fields
