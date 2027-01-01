"""Deterministic approval-request MIME. No credentials and no network."""

from __future__ import annotations

from email.message import EmailMessage
from email.utils import parseaddr

from swingtrade.lane3a.composer import ApprovalEmail
from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.types import LIVE_HOST


def parse_mailbox(value: str) -> str:
    address = parseaddr(value)[1].strip().lower()
    if address == "" or "@" not in address:
        raise TradeCompletionRejected("MAILBOX_IDENTITY_REJECTED")
    if address == LIVE_HOST or address.endswith("@" + LIVE_HOST) or LIVE_HOST in address:
        raise TradeCompletionRejected("LIVE_DESTINATION_DENIED")
    return address


def require_mailbox(value: str, *, allow_synthetic: bool) -> str:
    address = parse_mailbox(value)
    if address.endswith("@example.invalid") and not allow_synthetic:
        raise TradeCompletionRejected("PLACEHOLDER_MAILBOX_DENIED")
    return address


def build_request_mime(
    message: ApprovalEmail,
    *,
    sender: str,
    allow_synthetic: bool = False,
) -> bytes:
    """Create one RFC 5322 request. The logical identity is the Message-ID."""

    from_addr = require_mailbox(sender, allow_synthetic=allow_synthetic)
    to_addr = require_mailbox(message.recipient, allow_synthetic=allow_synthetic)
    reply_to = require_mailbox(message.reply_to, allow_synthetic=allow_synthetic)
    if message.request_id not in message.subject or message.request_id not in message.body:
        raise TradeCompletionRejected("REQUEST_CORRELATION_MISSING")
    mime = EmailMessage()
    mime["From"] = from_addr
    mime["To"] = to_addr
    mime["Reply-To"] = reply_to
    mime["Subject"] = message.subject
    mime["Message-ID"] = f"<{message.outgoing_message_id}@lane3a.invalid>"
    mime["X-Lane3A-Request-ID"] = message.request_id
    mime["X-Lane3A-Body-Digest"] = message.body_digest
    mime.set_content(message.body)
    return mime.as_bytes()


def extract_text_body(parsed: EmailMessage) -> str:
    """Return the trusted text/plain body from a Gmail reply.

    Multipart alternatives are accepted. HTML-only replies fail closed.
    Quoted-printable and base64 are decoded by the email policy.
    """

    if parsed.is_multipart():
        plain: str | None = None
        for part in parsed.walk():
            if part.is_multipart():
                continue
            disposition = str(part.get("Content-Disposition", "")).lower()
            if "attachment" in disposition:
                continue
            if part.get_content_type() != "text/plain":
                continue
            try:
                content = part.get_content()
            except (KeyError, LookupError, UnicodeError) as error:
                raise TradeCompletionRejected("MIME_PARSING_REJECTION") from error
            if isinstance(content, str) and content.strip() != "":
                plain = content
                break
        if plain is None:
            raise TradeCompletionRejected("MIME_PARSING_REJECTION")
        return plain
    if parsed.get_content_type() != "text/plain":
        raise TradeCompletionRejected("MIME_PARSING_REJECTION")
    try:
        body = parsed.get_content()
    except (KeyError, LookupError, UnicodeError) as error:
        raise TradeCompletionRejected("MIME_PARSING_REJECTION") from error
    if not isinstance(body, str):
        raise TradeCompletionRejected("MIME_PARSING_REJECTION")
    return body


def normalize_rfc_id(value: str) -> str:
    text = value.strip()
    if text.startswith("<") and text.endswith(">") and len(text) > 2:
        return text
    if text == "":
        return ""
    return f"<{text}>"


def rfc_reference_ids(*headers: str) -> frozenset[str]:
    found: set[str] = set()
    for header in headers:
        for token in header.replace(",", " ").split():
            normalized = normalize_rfc_id(token)
            if normalized:
                found.add(normalized)
    return frozenset(found)
