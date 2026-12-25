"""Attended commissioning checks. This module never sends mail by itself."""

from __future__ import annotations

import json
from pathlib import Path

from swingtrade.lane3a.config import load_mail_roles
from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.gate import TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED
from swingtrade.lane3a.gmail_authority import mailbox_hash
from swingtrade.lane3a.gmail_grant import LANE3A_CUSTODY_TARGET, SourceIdentity

_GRANT_FILE = Path(".lane3a-grant.json")
_LOCAL_FILE = Path(".lane3a.local.json")


def commissioning_preflight(source: SourceIdentity) -> dict[str, object]:
    """Return sanitized readiness. Missing grants keep the campaign closed."""

    recipient, reply_to, sender = load_mail_roles()
    report: dict[str, object] = {
        "source_commit": source.commit,
        "source_tree": source.tree,
        "feature_gate": TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED,
        "recipient_configured": recipient != "" and not recipient.endswith("@example.invalid"),
        "reply_configured": reply_to != "" and not reply_to.endswith("@example.invalid"),
        "same_mailbox": recipient.strip().lower() == reply_to.strip().lower(),
        "sender_confirmed": sender != "",
        "custody_target": LANE3A_CUSTODY_TARGET,
        "grant_file_present": _GRANT_FILE.is_file(),
        "local_config_present": _LOCAL_FILE.is_file(),
        "send_authorized": False,
        "reply_authorized": False,
        "broker_submissions": 0,
        "native_custody_implemented": True,
        "oauth_send_path_implemented": True,
        "commissioning_active": False,
    }
    if sender != "":
        report["sender_hash"] = mailbox_hash(sender)
    if _GRANT_FILE.is_file():
        payload = json.loads(_GRANT_FILE.read_text(encoding="utf-8"))
        if type(payload) is not dict:
            raise TradeCompletionRejected("GRANT_DOCUMENT_REJECTED")
        report["grant_keys"] = sorted(payload)
    return report
