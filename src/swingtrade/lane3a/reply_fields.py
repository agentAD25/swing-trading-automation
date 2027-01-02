"""Governed KEY=VALUE extraction for Lane 3A Operator replies.

Authored content is scanned with an explicit allowlist and strict value
grammars. Quoted history is never an approval source. Ambiguous boundaries
fail closed.
"""

from __future__ import annotations

import re
from datetime import datetime

from swingtrade.lane3a.conditional import OPTIONAL_REPLY_KEYS
from swingtrade.lane3a.decimals import parse_decimal
from swingtrade.lane3a.errors import TradeCompletionRejected

REQUIRED_REPLY_KEYS = (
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
ALLOWED_REPLY_KEYS = frozenset((*REQUIRED_REPLY_KEYS, *OPTIONAL_REPLY_KEYS))
_KEYS_LONGEST = tuple(sorted(ALLOWED_REPLY_KEYS, key=len, reverse=True))
_UNKNOWN_KEY = re.compile(r"[A-Z][A-Z0-9_]*")
_HEX64 = re.compile(r"^[0-9a-fA-F]{64}$")
_REVISION = re.compile(r"^[0-9]+$")
_SYMBOL = re.compile(r"^[A-Z][A-Z0-9.\-]{0,31}$")
_TOKEN = re.compile(r"^[A-Za-z0-9._~+/=:-]+$")
_DATE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
_TIME = re.compile(r"^[0-9]{2}:[0-9]{2}(?::[0-9]{2})?$")
_HOLDING = re.compile(r"^[0-9]+$")
_PLACEHOLDER_MARKERS = (
    "<copy from email>",
    "<copy from the email>",
    "<copy from sent message>",
    "[required]",
    "[copy",
)
_PRICE_KEYS = frozenset(
    {
        "ENTRY_LIMIT",
        "STOP_LOSS",
        "TARGET_1",
        "TARGET_2",
        "TARGET_3",
        "QUANTITY",
        "TARGET_1_QTY",
        "TARGET_2_QTY",
        "TARGET_3_QTY",
    }
)
_INSTANT_KEYS = frozenset({"VALID_UNTIL", "ENTRY_EXPIRES", "APPROVAL_EXPIRES"})
_DATE_KEYS = frozenset({"CLOSE_BY_DATE", "CONDITIONAL_CLOSE_DATE"})
_ENUMS = {
    "SIDE": frozenset({"BUY", "SELL"}),
    "DECISION": frozenset({"APPROVE", "REJECT"}),
    "ORDER_TYPE": frozenset({"LIMIT", "MARKET"}),
    "TIME_IN_FORCE": frozenset({"DAY", "GTC"}),
    "STOP_TRIGGER": frozenset({"LAST", "STOP", "STOP_LIMIT", "CLOSE", "SESSION_CLOSE"}),
    "HOLDING_UNIT": frozenset({"CALENDAR_DAY", "TRADING_SESSION"}),
    "TIMEZONE": frozenset({"America/New_York"}),
}


def normalize_reply_text(raw_body: str) -> str:
    """Normalize line endings and supported Unicode spaces. Values stay exact."""

    text = raw_body.replace("\r\n", "\n").replace("\r", "\n")
    for marker in ("\u00a0", "\u2007", "\u202f", "\ufeff"):
        text = text.replace(marker, " ")
    return text.replace("\t", " ")


def extract_template_field(body: str, key: str) -> str:
    """Read one named field from an outbound request template.

    Request templates contain labels that are not Operator-reply keys.
    Boundaries still require an exact KEY= token. Values stop at the next
    KEY= token or line ending.
    """

    if key == "" or not key.replace("_", "").isalnum():
        raise TradeCompletionRejected("MALFORMED_REPLY")
    text = normalize_reply_text(body)
    index = 0
    length = len(text)
    found = ""
    matches = 0
    while index < length:
        while index < length and text[index] in {" ", "\n"}:
            index += 1
        if index >= length:
            break
        matched = _match_template_key(text, index)
        if matched is None:
            newline = text.find("\n", index)
            index = length if newline < 0 else newline + 1
            continue
        index += len(matched)
        while index < length and text[index] == " ":
            index += 1
        if index >= length or text[index] != "=":
            raise TradeCompletionRejected("AMBIGUOUS_FIELD_BOUNDARY")
        index += 1
        while index < length and text[index] == " ":
            index += 1
        value_start = index
        while index < length and text[index] not in {" ", "\n"}:
            index += 1
        value = text[value_start:index]
        if matched == key:
            matches += 1
            found = value
        if index < length and text[index] == " ":
            lookahead = index
            while lookahead < length and text[lookahead] == " ":
                lookahead += 1
            if lookahead < length and text[lookahead] != "\n":
                next_key = _match_template_key(text, lookahead)
                if next_key is None:
                    newline = text.find("\n", lookahead)
                    index = length if newline < 0 else newline
    if matches > 1:
        raise TradeCompletionRejected("CONTRADICTORY_INSTRUCTIONS")
    return found


def extract_reply_fields(
    authored_text: str,
    *,
    allow_prose: bool,
    quoted: bool = False,
) -> dict[str, str]:
    """Extract allowlisted fields from authored or quoted text.

    Multiple fields may share one physical line when each boundary is an
    allowlisted KEY= token. Arbitrary prose is never treated as a field.
    """

    text = normalize_reply_text(authored_text)
    fields: dict[str, str] = {}
    decisions = 0
    index = 0
    length = len(text)
    while index < length:
        while index < length and text[index] in {" ", "\n"}:
            index += 1
        if index >= length:
            break
        key = _match_allowed_key(text, index)
        if key is None:
            index = _consume_non_field(text, index, allow_prose=allow_prose, quoted=quoted)
            continue
        index += len(key)
        while index < length and text[index] == " ":
            index += 1
        if index >= length or text[index] != "=":
            raise TradeCompletionRejected("AMBIGUOUS_FIELD_BOUNDARY")
        index += 1
        while index < length and text[index] == " ":
            index += 1
        value_start = index
        line_end = text.find("\n", index)
        if line_end < 0:
            line_end = length
        line_remainder = text[index:line_end].strip()
        if _placeholder(line_remainder) or line_remainder == "APPROVE|REJECT":
            value = line_remainder
            index = line_end
        else:
            while index < length and text[index] not in {" ", "\n"}:
                index += 1
            value = text[value_start:index]
        if key in fields:
            raise TradeCompletionRejected("CONTRADICTORY_INSTRUCTIONS")
        if key == "DECISION":
            decisions += 1
            if value == "APPROVE|REJECT":
                raise TradeCompletionRejected("PLACEHOLDER_VALUES")
        _validate_value(key, value)
        fields[key] = value
        if index < length and text[index] == " ":
            lookahead = index
            while lookahead < length and text[lookahead] == " ":
                lookahead += 1
            if lookahead < length and text[lookahead] != "\n":
                next_key = _match_allowed_key(text, lookahead)
                unknown = _match_unknown_key(text, lookahead)
                if next_key is None and unknown is None and not allow_prose:
                    raise TradeCompletionRejected("AMBIGUOUS_FIELD_BOUNDARY")
                if next_key is None and unknown is not None and not quoted:
                    raise TradeCompletionRejected("MALFORMED_REPLY")
                if next_key is None and unknown is None and allow_prose:
                    # Same-line leftover prose after a completed field is ambiguous.
                    raise TradeCompletionRejected("AMBIGUOUS_FIELD_BOUNDARY")
    if decisions > 1:
        raise TradeCompletionRejected("CONTRADICTORY_INSTRUCTIONS")
    return fields


def _match_allowed_key(text: str, index: int) -> str | None:
    for key in _KEYS_LONGEST:
        end = index + len(key)
        if not text.startswith(key, index):
            continue
        cursor = end
        while cursor < len(text) and text[cursor] == " ":
            cursor += 1
        if cursor < len(text) and text[cursor] == "=":
            return key
    return None


def _match_template_key(text: str, index: int) -> str | None:
    match = _UNKNOWN_KEY.match(text, index)
    if match is None:
        return None
    cursor = match.end()
    while cursor < len(text) and text[cursor] == " ":
        cursor += 1
    if cursor < len(text) and text[cursor] == "=":
        return match.group(0)
    return None


def _match_unknown_key(text: str, index: int) -> str | None:
    match = _UNKNOWN_KEY.match(text, index)
    if match is None:
        return None
    cursor = match.end()
    while cursor < len(text) and text[cursor] == " ":
        cursor += 1
    if cursor < len(text) and text[cursor] == "=":
        key = match.group(0)
        if key not in ALLOWED_REPLY_KEYS:
            return key
    return None


def _consume_non_field(text: str, index: int, *, allow_prose: bool, quoted: bool) -> int:
    unknown = _match_unknown_key(text, index)
    if unknown is not None:
        if quoted:
            cursor = index + len(unknown)
            while cursor < len(text) and text[cursor] == " ":
                cursor += 1
            if cursor < len(text) and text[cursor] == "=":
                cursor += 1
            while cursor < len(text) and text[cursor] not in {" ", "\n"}:
                cursor += 1
            return cursor
        raise TradeCompletionRejected("MALFORMED_REPLY")
    if not allow_prose:
        raise TradeCompletionRejected("MALFORMED_REPLY")
    while index < len(text) and text[index] != "\n":
        if _match_allowed_key(text, index) is not None:
            raise TradeCompletionRejected("AMBIGUOUS_FIELD_BOUNDARY")
        if _match_unknown_key(text, index) is not None and not quoted:
            raise TradeCompletionRejected("MALFORMED_REPLY")
        index += 1
    return index


def _placeholder(value: str) -> bool:
    lowered = value.strip().lower()
    if any(marker in lowered for marker in _PLACEHOLDER_MARKERS):
        return True
    return lowered.startswith("<") and lowered.endswith(">") and "copy" in lowered


def _validate_value(key: str, value: str) -> None:
    if value == "":
        return
    if _placeholder(value) or value == "APPROVE|REJECT":
        raise TradeCompletionRejected("PLACEHOLDER_VALUES")
    if any(char.isspace() for char in value):
        raise TradeCompletionRejected("AMBIGUOUS_FIELD_BOUNDARY")
    if key in _ENUMS and value not in _ENUMS[key]:
        if key == "DECISION":
            raise TradeCompletionRejected("DECISION_REJECTED")
        raise TradeCompletionRejected("MALFORMED_REPLY")
    if key == "COMPLETION_REVISION" and _REVISION.fullmatch(value) is None:
        raise TradeCompletionRejected("REVISION_REJECTED")
    if key == "SYMBOL" and _SYMBOL.fullmatch(value) is None:
        raise TradeCompletionRejected("MALFORMED_REPLY")
    if key == "SOURCE_CONTENT_DIGEST" and _HEX64.fullmatch(value) is None:
        raise TradeCompletionRejected("CHANGED_SOURCE_DIGEST")
    if key in {"NONCE", "APPROVAL_TOKEN", "REQUEST_ID", "SOURCE_INSTRUCTION_ID", "CAMPAIGN_ID"}:
        if _TOKEN.fullmatch(value) is None:
            raise TradeCompletionRejected("MALFORMED_REPLY")
    if key in _PRICE_KEYS:
        parse_decimal(value, field=key)
    if key in _INSTANT_KEYS:
        _require_aware_instant(value)
    if key in _DATE_KEYS and _DATE.fullmatch(value) is None:
        raise TradeCompletionRejected("INVALID_MARKET_DATE")
    if key == "CLOSE_BY_TIME" and _TIME.fullmatch(value) is None:
        raise TradeCompletionRejected("AMBIGUOUS_TIME_VALUE")
    if key == "HOLDING_PERIOD" and _HOLDING.fullmatch(value) is None:
        raise TradeCompletionRejected("HOLDING_PERIOD_REJECTED")
    if key in {"TIME_RULE", "CONDITION", "ENTRY_CONDITION"} and "=" in value:
        raise TradeCompletionRejected("AMBIGUOUS_FIELD_BOUNDARY")


def _require_aware_instant(value: str) -> None:
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as error:
        raise TradeCompletionRejected("AMBIGUOUS_TIME_VALUE") from error
    if parsed.tzinfo is None:
        raise TradeCompletionRejected("NAIVE_TIMESTAMP_REJECTED")
