"""Replay-resistant approval tokens. Request IDs are not authorization."""

from __future__ import annotations

import hashlib
import hmac
import secrets

from swingtrade.lane3a.errors import TradeCompletionRejected

_TOKEN_BYTES = 32


def new_nonce() -> str:
    return secrets.token_hex(_TOKEN_BYTES)


def new_request_id() -> str:
    return "apr_" + secrets.token_hex(16)


def approval_token(
    key: bytes,
    *,
    request_id: str,
    source_instruction_id: str,
    source_content_digest: str,
    completion_revision: int,
    nonce: str,
    expires_at: int,
    campaign_id: str,
) -> str:
    if type(key) is not bytes or len(key) < 32:
        raise TradeCompletionRejected("APPROVAL_KEY_ABSENT")
    material = "|".join(
        (
            request_id,
            source_instruction_id,
            source_content_digest,
            str(completion_revision),
            nonce,
            str(expires_at),
            campaign_id,
        )
    ).encode("utf-8")
    return hmac.new(key, material, "sha256").hexdigest()


def economics_digest(
    *,
    symbol: str,
    side: str,
    entry_limit: str,
    stop_loss: str,
    targets: tuple[str, ...],
    quantity: str,
    valid_until: str,
    order_type: str,
    time_in_force: str,
    decision: str,
) -> str:
    """Stable digest of the approved economic fields for one reply revision."""

    material = "|".join(
        (
            symbol,
            side,
            entry_limit,
            stop_loss,
            ",".join(targets),
            quantity,
            valid_until,
            order_type,
            time_in_force,
            decision,
        )
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def confirmation_token(
    key: bytes,
    *,
    request_id: str,
    source_instruction_id: str,
    source_content_digest: str,
    completion_revision: int,
    nonce: str,
    expires_at: int,
    campaign_id: str,
    approved_economics_digest: str,
) -> str:
    """Bind attended confirmation to request identity and approved economics."""

    if type(key) is not bytes or len(key) < 32:
        raise TradeCompletionRejected("APPROVAL_KEY_ABSENT")
    material = "|".join(
        (
            request_id,
            source_instruction_id,
            source_content_digest,
            str(completion_revision),
            nonce,
            str(expires_at),
            campaign_id,
            approved_economics_digest,
        )
    ).encode("utf-8")
    return hmac.new(key, material, "sha256").hexdigest()


def token_matches(expected: str, supplied: str) -> bool:
    if type(expected) is not str or type(supplied) is not str:
        return False
    if len(expected) != 64 or len(supplied) != 64:
        return False
    return hmac.compare_digest(expected, supplied)


def outgoing_message_id(request_id: str, revision: int, body_digest: str) -> str:
    material = f"{request_id}|{revision}|{body_digest}".encode()
    return "out_" + hashlib.sha256(material).hexdigest()


def body_digest(body: str) -> str:
    return hashlib.sha256(body.encode("utf-8")).hexdigest()
