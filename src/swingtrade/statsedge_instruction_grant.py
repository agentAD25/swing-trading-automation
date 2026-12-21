"""Instruction-specific Lane 3 PAPER grant. Empty grants never admit an order."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping

INSTRUCTION_DECISION = "OPERATOR_LANE3_STATSEDGE_PAPER_INSTRUCTION_AUTHORIZED"
INERT_INSTRUCTION_DECISION = "LANE3_STATSEDGE_PAPER_INSTRUCTION_NOT_YET_EFFECTIVE"
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_INSTRUCTION_KEYS = frozenset(
    {
        "campaign_id",
        "content_digest",
        "decision",
        "direction",
        "economic_policy",
        "entry",
        "expires_at",
        "instrument",
        "instruction_id",
        "max_notional",
        "order_type",
        "quantity",
        "received_at",
        "revoked",
        "signal_at",
        "source_fingerprint",
        "time_in_force",
    }
)


def evaluate_instruction_grant(
    document: object,
    *,
    now: object,
    instruction_id: object,
    content_digest: object,
    source_fingerprint: object,
    instrument: object,
    direction: object,
    entry: object,
) -> bool:
    """True only when the Operator grant matches one authentic instruction."""

    if document is None or type(document) is not dict:
        return False
    if set(document) != _INSTRUCTION_KEYS:
        return False
    if document.get("decision") != INSTRUCTION_DECISION:
        return False
    if document.get("revoked") is not False:
        return False
    if type(now) is not int:
        return False
    expires = document.get("expires_at")
    signal_at = document.get("signal_at")
    received_at = document.get("received_at")
    if type(expires) is not int or type(signal_at) is not int or type(received_at) is not int:
        return False
    if now >= expires or signal_at > received_at or received_at > now:
        return False
    if document.get("instruction_id") != instruction_id:
        return False
    if type(instruction_id) is not str or instruction_id == "" or instruction_id == "NONE":
        return False
    digest = document.get("content_digest")
    if digest != content_digest or type(digest) is not str or _SHA256.fullmatch(digest) is None:
        return False
    fingerprint = document.get("source_fingerprint")
    if (
        fingerprint != source_fingerprint
        or type(fingerprint) is not str
        or _SHA256.fullmatch(fingerprint) is None
    ):
        return False
    if document.get("instrument") != instrument or instrument in {"", "NONE"}:
        return False
    if document.get("direction") != direction or direction in {"", "NONE"}:
        return False
    if document.get("entry") != entry or entry in {"", "NONE"}:
        return False
    if document.get("quantity") != "1":
        return False
    if document.get("order_type") != "LIMIT":
        return False
    if document.get("time_in_force") != "DAY":
        return False
    if document.get("max_notional") != "500":
        return False
    policy = document.get("economic_policy")
    if policy != "OPERATOR_LANE3_STATSEDGE_PAPER_ECONOMIC_ADMISSION_AUTHORIZED":
        return False
    campaign = document.get("campaign_id")
    return type(campaign) is str and campaign != ""


def load_instruction_grant(raw: str) -> dict[str, object] | None:
    """Parse one public instruction grant. Malformed text is not a grant."""

    if type(raw) is not str or raw == "":
        return None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if type(parsed) is not dict:
        return None
    return parsed


def instruction_grant_template() -> Mapping[str, object]:
    """Return the inert template. No authentic instruction identity is filled."""

    return {
        "campaign_id": "",
        "content_digest": "",
        "decision": INERT_INSTRUCTION_DECISION,
        "direction": "",
        "economic_policy": "OPERATOR_LANE3_STATSEDGE_PAPER_ECONOMIC_ADMISSION_AUTHORIZED",
        "entry": "",
        "expires_at": 0,
        "instrument": "",
        "instruction_id": "",
        "max_notional": "500",
        "order_type": "LIMIT",
        "quantity": "1",
        "received_at": 0,
        "revoked": False,
        "signal_at": 0,
        "source_fingerprint": "",
        "time_in_force": "DAY",
    }
