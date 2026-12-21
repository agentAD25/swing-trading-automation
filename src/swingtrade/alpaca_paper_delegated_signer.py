"""Bounded delegated PAPER signer. The root key stays operator-controlled.

The runtime may sign operational releases only while a root-signed
delegation remains effective. Unrestricted root authority is denied.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from datetime import UTC, datetime

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey, RSAPublicKey

from swingtrade.alpaca_paper_grant import GrantError

DELEGATION_KIND = "paper_delegated_signer"
ALLOWED_OPERATION = "SIGN_OPERATIONAL_RELEASE"


def canonical_delegation(fields: Mapping[str, object]) -> bytes:
    """Return canonical delegation bytes."""

    return json.dumps(dict(fields), sort_keys=True, separators=(",", ":")).encode("utf-8")


def delegation_fingerprint(public_pem: bytes) -> str:
    """Return the SHA-256 fingerprint of one delegated public key."""

    return hashlib.sha256(public_pem).hexdigest()


def issue_delegation(
    root_key: RSAPrivateKey,
    *,
    delegated_public_pem: bytes,
    campaign_id: str,
    expires_at: str,
    generation: int,
) -> dict[str, object]:
    """Sign one bounded delegation with the operator root key."""

    if campaign_id == "" or generation < 1:
        raise GrantError("DELEGATION_INCOMPLETE")
    fields: dict[str, object] = {
        "kind": DELEGATION_KIND,
        "campaign_id": campaign_id,
        "operation": ALLOWED_OPERATION,
        "delegated_fingerprint": delegation_fingerprint(delegated_public_pem),
        "expires_at": expires_at,
        "generation": generation,
        "revoked": False,
        "root_authority": "DENIED",
    }
    signature = root_key.sign(
        canonical_delegation(fields),
        padding.PKCS1v15(),
        hashes.SHA256(),
    )
    fields["signature"] = signature.hex()
    return fields


def verify_delegation(
    document: Mapping[str, object],
    root_public: RSAPublicKey,
    *,
    now: datetime | None = None,
    expected_generation: int | None = None,
) -> None:
    """Refuse an absent, expired, revoked, or unbounded delegation."""

    required = (
        "kind",
        "campaign_id",
        "operation",
        "delegated_fingerprint",
        "expires_at",
        "generation",
        "revoked",
        "root_authority",
        "signature",
    )
    for name in required:
        if name not in document:
            raise GrantError("DELEGATION_INCOMPLETE")
    if document.get("kind") != DELEGATION_KIND:
        raise GrantError("DELEGATION_DENIED")
    if document.get("operation") != ALLOWED_OPERATION:
        raise GrantError("DELEGATION_SCOPE_DENIED")
    if document.get("root_authority") != "DENIED":
        raise GrantError("ROOT_AUTHORITY_DENIED")
    if document.get("revoked") is not False:
        raise GrantError("DELEGATED_SIGNER_REVOKED")
    if expected_generation is not None and document.get("generation") != expected_generation:
        raise GrantError("DELEGATED_SIGNER_REVOKED")
    expires = _moment(str(document.get("expires_at")))
    current = datetime.now(UTC) if now is None else now
    if expires is None or current >= expires:
        raise GrantError("DELEGATION_EXPIRED")
    unsigned = {key: document[key] for key in document if key != "signature"}
    try:
        signature = bytes.fromhex(str(document.get("signature")))
        root_public.verify(
            signature,
            canonical_delegation(unsigned),
            padding.PKCS1v15(),
            hashes.SHA256(),
        )
    except (InvalidSignature, ValueError, TypeError):
        raise GrantError("DELEGATION_SIGNATURE_REJECTED") from None


def sign_operational_release(
    delegated_key: RSAPrivateKey,
    payload: bytes,
    delegation: Mapping[str, object],
    root_public: RSAPublicKey,
) -> bytes:
    """Sign one operational release with the delegated key only."""

    verify_delegation(delegation, root_public)
    public_pem = delegated_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    if delegation_fingerprint(public_pem) != document_fingerprint(delegation):
        raise GrantError("DELEGATED_SIGNER_MISMATCH")
    return delegated_key.sign(payload, padding.PKCS1v15(), hashes.SHA256())


def document_fingerprint(delegation: Mapping[str, object]) -> str:
    """Return the delegated fingerprint bound by one verified document."""

    value = delegation.get("delegated_fingerprint")
    if type(value) is not str or value == "":
        raise GrantError("DELEGATION_INCOMPLETE")
    return value


def refuse_root_runtime_authority() -> None:
    """The unattended runtime never receives unrestricted root signing authority."""

    raise GrantError("ROOT_AUTHORITY_DENIED")


def _moment(value: str) -> datetime | None:
    try:
        parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC)
