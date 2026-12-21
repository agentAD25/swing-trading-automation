"""Lost-key trust-root recovery. Replacement requires explicit authorization.

Replacement generation requires explicit authorization. The agent does not
run production generation. Historical signed evidence remains bound to the
superseded root.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping

from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import (
    BestAvailableEncryption,
    Encoding,
    PrivateFormat,
    PublicFormat,
)

from swingtrade.alpaca_paper_grant import GrantError

SUPERSEDED_FINGERPRINT = "82f1929fc0a1d785aadb95b56b0b65698141e82dbd537b10b4d413f909e81a88"
REPLACEMENT_FINGERPRINT = "fe27e3b27e4d4aca07a80b76336784813d7cdbb017ecc5defcd6123826e303c3"
REPLACEMENT_DECIMAL_FINGERPRINT = (
    "e831ab54ce6084e4619e599c5d6a0a2ca64eb27ff8716c8763221faaf8451a02"
)
REPLACEMENT_DECISION = "OPERATOR_LANE2_PAPER_TRUST_ROOT_REPLACEMENT_AUTHORIZED"
LOST_KEY_DECISION = "OPERATOR_LANE2_PAPER_LOST_KEY_RECOVERY_AUTHORIZED"


def public_fingerprint(modulus: int, exponent: int) -> str:
    """Return the SHA-256 fingerprint of one RSA public identity."""

    if modulus <= 0 or exponent <= 0:
        raise GrantError("PUBLIC_KEY_MISMATCH")
    modulus_bytes = modulus.to_bytes((modulus.bit_length() + 7) // 8, "big")
    exponent_bytes = exponent.to_bytes(4, "big")
    return hashlib.sha256(modulus_bytes + exponent_bytes).hexdigest()


def require_replacement_authorization(decision: Mapping[str, object]) -> None:
    """Refuse trust-root replacement without the named Operator decisions."""

    if decision.get("lost_key") != LOST_KEY_DECISION:
        raise GrantError("LOST_KEY_RECOVERY_UNAUTHORIZED")
    if decision.get("replacement") != REPLACEMENT_DECISION:
        raise GrantError("TRUST_ROOT_REPLACEMENT_UNAUTHORIZED")
    if decision.get("live") != "DENIED":
        raise GrantError("LIVE_DENIED")
    if decision.get("economic_expansion") is not False:
        raise GrantError("ECONOMIC_AUTHORITY_EXPANSION_DENIED")


def classify_trust_root(
    *,
    presented_fingerprint: str,
    pinned_fingerprint: str,
    superseded_fingerprint: str = SUPERSEDED_FINGERPRINT,
    replacement_authorized: bool = False,
) -> str:
    """Classify one presented trust root against pin, replacement, and rollback."""

    if presented_fingerprint == "":
        return "PUBLIC_KEY_MISMATCH"
    if presented_fingerprint == pinned_fingerprint:
        return "TRUST_ROOT_CURRENT"
    if presented_fingerprint == superseded_fingerprint:
        return "SUPERSEDED_AUTHORITY_REVOKED"
    if replacement_authorized:
        return "TRUST_ROOT_REPLACEMENT_CANDIDATE"
    return "TRUST_ROOT_REPLACEMENT_UNAUTHORIZED"


def require_generation_advance(previous: int, proposed: int) -> None:
    """Refuse rollback to an earlier revocation generation."""

    if type(previous) is not int or type(proposed) is not int:
        raise GrantError("REVOCATION_GENERATION_REJECTED")
    if proposed <= previous:
        raise GrantError("TRUST_ROOT_ROLLBACK_DENIED")


def preserve_historical_binding(
    *,
    historical_fingerprint: str,
    current_fingerprint: str,
) -> str:
    """Historical signatures remain bound to the root that produced them."""

    if historical_fingerprint == "":
        raise GrantError("HISTORICAL_EVIDENCE_UNBOUND")
    if historical_fingerprint == current_fingerprint:
        return "HISTORICAL_EVIDENCE_CURRENT_ROOT"
    return "HISTORICAL_EVIDENCE_PRESERVED_SUPERSEDED_ROOT"


def replacement_record(
    *,
    decision: Mapping[str, object],
    new_modulus: int,
    new_exponent: int,
    previous_generation: int,
    proposed_generation: int,
) -> dict[str, object]:
    """Build one nonsecret replacement record after authorization checks."""

    require_replacement_authorization(decision)
    require_generation_advance(previous_generation, proposed_generation)
    fingerprint = public_fingerprint(new_modulus, new_exponent)
    if fingerprint == SUPERSEDED_FINGERPRINT:
        raise GrantError("TRUST_ROOT_UNCHANGED")
    return {
        "decision": REPLACEMENT_DECISION,
        "superseded_fingerprint": SUPERSEDED_FINGERPRINT,
        "replacement_fingerprint": fingerprint,
        "generation": proposed_generation,
        "historical_evidence": "PRESERVED",
        "campaign_accounting": "PRESERVED",
        "release_consumption": "PRESERVED",
        "durable_order_history": "PRESERVED",
        "economic_expansion": False,
        "live": "DENIED",
    }


def generate_replacement_root(
    decision: Mapping[str, object],
    password: str,
) -> dict[str, object]:
    """Generate one operator-controlled replacement root after authorization.

    The agent must not call this for production. The operator-launched
    enrollment packet is the only production caller.
    """

    require_replacement_authorization(decision)
    if password == "":
        raise GrantError("CREDENTIAL_EMPTY")
    key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    private_pem = key.private_bytes(
        Encoding.PEM,
        PrivateFormat.PKCS8,
        BestAvailableEncryption(password.encode("utf-8")),
    )
    public_pem = key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
    numbers = key.public_key().public_numbers()
    fingerprint = public_fingerprint(numbers.n, numbers.e)
    if fingerprint == SUPERSEDED_FINGERPRINT:
        raise GrantError("TRUST_ROOT_UNCHANGED")
    return {
        "private_pem": private_pem,
        "public_pem": public_pem,
        "modulus": numbers.n,
        "exponent": numbers.e,
        "fingerprint": fingerprint,
        "format": "ENCRYPTED_PKCS8",
    }
