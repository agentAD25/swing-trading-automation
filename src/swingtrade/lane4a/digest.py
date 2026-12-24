"""Hashing compatible with Lane 3A economics_digest. No secret material."""

from __future__ import annotations

import hashlib
import hmac
import re

from swingtrade.lane4a.errors import TradeCompletionDurabilityRejected

_DIGEST = re.compile(r"^[0-9a-f]{64}$")


def require_digest(value: str, *, code: str = "PROVENANCE_REJECTED") -> str:
    if type(value) is not str or not _DIGEST.fullmatch(value):
        raise TradeCompletionDurabilityRejected(code)
    return value


def sha256_hex(material: str) -> str:
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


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
    return sha256_hex(material)


def token_matches(expected: str, supplied: str) -> bool:
    if type(expected) is not str or type(supplied) is not str:
        return False
    if len(expected) != 64 or len(supplied) != 64:
        return False
    return hmac.compare_digest(expected, supplied)


def canonical_token(prefix: str, material: str) -> str:
    digest = sha256_hex(material)
    token = f"{prefix}_{digest[:24]}"
    if len(token) > 64:
        raise TradeCompletionDurabilityRejected("IDENTITY_REJECTED")
    return token
