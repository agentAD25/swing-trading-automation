"""Classify encrypted signing-key load failures without exposing secrets.

The cryptographic library reports several unlock and parse failures as
ValueError. That result is ENCRYPTED_KEY_UNLOCK_FAILED. It is not proof
that the operator typed an incorrect RSA Signing Key Password.
"""

from __future__ import annotations

from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key

from swingtrade.alpaca_paper_grant import GrantError


def classify_pem_format(pem: bytes) -> str:
    """Return the PEM container class. Key bytes are not logged."""

    if pem == b"":
        return "SIGNING_KEY_ABSENT"
    text = pem.decode("ascii", errors="replace")
    if "-----BEGIN ENCRYPTED PRIVATE KEY-----" in text:
        return "ENCRYPTED_PKCS8"
    if "-----BEGIN PRIVATE KEY-----" in text:
        return "UNENCRYPTED_PKCS8"
    if "-----BEGIN RSA PRIVATE KEY-----" in text and "Proc-Type: 4,ENCRYPTED" in text:
        return "ENCRYPTED_TRADITIONAL_RSA"
    if "-----BEGIN RSA PRIVATE KEY-----" in text:
        return "UNENCRYPTED_TRADITIONAL_RSA"
    return "SIGNING_KEY_MALFORMED"


def load_rsa_signing_key(pem: bytes, password: str | None) -> RSAPrivateKey:
    """Load one RSA signing key or raise a precise nonsecret reason."""

    reason = classify_key_load(pem, password)
    if reason != "SIGNING_KEY_UNLOCKED":
        raise GrantError(reason)
    loaded = load_pem_private_key(pem, None if password is None else password.encode("utf-8"))
    if not isinstance(loaded, RSAPrivateKey):
        raise GrantError("UNSUPPORTED_KEY_TYPE")
    return loaded


def classify_key_load(pem: bytes, password: str | None) -> str:
    """Return one key-load classification. Secret values are not included."""

    kind = classify_pem_format(pem)
    if kind == "SIGNING_KEY_ABSENT":
        return "SIGNING_KEY_ABSENT"
    if kind == "SIGNING_KEY_MALFORMED":
        return "SIGNING_KEY_MALFORMED"
    encrypted = kind in {"ENCRYPTED_PKCS8", "ENCRYPTED_TRADITIONAL_RSA"}
    if encrypted and password is None:
        return "CREDENTIAL_MISSING"
    if encrypted and password == "":
        return "CREDENTIAL_EMPTY"
    try:
        key = load_pem_private_key(
            pem,
            None if password in {None, ""} else password.encode("utf-8"),
        )
    except TypeError:
        if encrypted:
            return "ENCRYPTED_KEY_UNLOCK_FAILED"
        return "UNSUPPORTED_ENCRYPTION"
    except ValueError:
        if encrypted:
            return "ENCRYPTED_KEY_UNLOCK_FAILED"
        return "SIGNING_KEY_MALFORMED"
    except Exception:
        return "CREDENTIAL_CUSTODY_FAILURE"
    if not isinstance(key, RSAPrivateKey):
        return "UNSUPPORTED_KEY_TYPE"
    if key.key_size < 2048 or key.public_key().public_numbers().e != 65537:
        return "UNSUPPORTED_KEY_TYPE"
    return "SIGNING_KEY_UNLOCKED"


def require_public_match(key: RSAPrivateKey, modulus: int, exponent: int) -> None:
    """Refuse a loaded key whose public identity does not match the pin."""

    numbers = key.public_key().public_numbers()
    if numbers.n != modulus or numbers.e != exponent:
        raise GrantError("PUBLIC_KEY_MISMATCH")
