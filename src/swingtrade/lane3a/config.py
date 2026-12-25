"""Ignored local mailbox identities. Real addresses never belong in Git."""

from __future__ import annotations

import json
import os
from pathlib import Path

from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.types import PLACEHOLDER_RECIPIENT, PLACEHOLDER_REPLY_TO

_LOCAL_FILE = Path(".lane3a.local.json")


def load_mail_identities() -> tuple[str, str]:
    """Return recipient and reply-to. Defaults stay synthetic placeholders."""

    recipient, reply_to, _sender = load_mail_roles()
    return recipient, reply_to


def load_mail_roles() -> tuple[str, str, str]:
    """Return recipient, reply-to, and sender. Sender is never inferred."""

    recipient = os.environ.get("LANE3A_APPROVAL_RECIPIENT", "").strip()
    reply_to = os.environ.get("LANE3A_REPLY_ADDRESS", "").strip()
    sender = os.environ.get("LANE3A_SENDER_ACCOUNT", "").strip()
    if _LOCAL_FILE.is_file():
        payload = json.loads(_LOCAL_FILE.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise TradeCompletionRejected("LOCAL_MAIL_CONFIG_INVALID")
        recipient = str(payload.get("approval_recipient", recipient)).strip() or recipient
        reply_to = str(payload.get("reply_address", reply_to)).strip() or reply_to
        sender = str(payload.get("sender_account", sender)).strip() or sender
    recipient = recipient or PLACEHOLDER_RECIPIENT
    reply_to = reply_to or PLACEHOLDER_REPLY_TO
    if recipient == "" or reply_to == "":
        raise TradeCompletionRejected("RECIPIENT_UNCONFIGURED")
    return recipient, reply_to, sender
