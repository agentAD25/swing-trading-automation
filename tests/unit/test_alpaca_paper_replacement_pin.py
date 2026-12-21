"""Replacement trust-root pin checks. No production key is loaded."""

from __future__ import annotations

import hashlib

import pytest

from swingtrade.alpaca_paper_campaign import verify_campaign, verify_historical_campaign
from swingtrade.alpaca_paper_grant import (
    PRODUCTION_PUBLIC_EXPONENT,
    PRODUCTION_PUBLIC_MODULUS,
    SUPERSEDED_PUBLIC_MODULUS,
    GrantError,
)
from swingtrade.alpaca_paper_trust_root import (
    REPLACEMENT_DECIMAL_FINGERPRINT,
    REPLACEMENT_FINGERPRINT,
    SUPERSEDED_FINGERPRINT,
    classify_trust_root,
    public_fingerprint,
)
from tests.unit.test_alpaca_paper_campaign import _WHEN, _signed
from tests.unit.test_alpaca_paper_support import EXPONENT, MODULUS, SID


def _bundle(payload: bytes, signature: bytes) -> bytes:
    return b"SWTG1\n" + signature.hex().encode("ascii") + b"\n" + payload


def test_replacement_pin_matches_attested_enrollment_identity() -> None:
    assert PRODUCTION_PUBLIC_MODULUS is not None
    assert PRODUCTION_PUBLIC_MODULUS.bit_length() == 3072
    assert PRODUCTION_PUBLIC_EXPONENT == 65537
    assert (
        public_fingerprint(PRODUCTION_PUBLIC_MODULUS, PRODUCTION_PUBLIC_EXPONENT)
        == REPLACEMENT_FINGERPRINT
    )
    digest = hashlib.sha256(str(PRODUCTION_PUBLIC_MODULUS).encode("ascii")).hexdigest()
    assert digest == REPLACEMENT_DECIMAL_FINGERPRINT
    assert PRODUCTION_PUBLIC_MODULUS != SUPERSEDED_PUBLIC_MODULUS


def test_superseded_root_remains_historically_identified() -> None:
    digest = hashlib.sha256(str(SUPERSEDED_PUBLIC_MODULUS).encode("ascii")).hexdigest()
    assert digest == SUPERSEDED_FINGERPRINT
    assert SUPERSEDED_PUBLIC_MODULUS.bit_length() == 3072


def test_superseded_authority_is_rejected_for_new_releases() -> None:
    assert (
        classify_trust_root(
            presented_fingerprint=SUPERSEDED_FINGERPRINT,
            pinned_fingerprint=REPLACEMENT_FINGERPRINT,
        )
        == "SUPERSEDED_AUTHORITY_REVOKED"
    )
    assert (
        classify_trust_root(
            presented_fingerprint=REPLACEMENT_FINGERPRINT,
            pinned_fingerprint=REPLACEMENT_FINGERPRINT,
        )
        == "TRUST_ROOT_CURRENT"
    )


def test_historical_verifier_does_not_use_the_replacement_pin() -> None:
    payload, signature, revocation_payload, revocation_signature = _signed()
    with pytest.raises(GrantError) as historical:
        verify_historical_campaign(
            _bundle(payload, signature),
            _bundle(revocation_payload, revocation_signature),
            observed_sid=SID,
            now=_WHEN,
        )
    assert historical.value.reason == "GRANT_SIGNATURE_INVALID"
    with pytest.raises(GrantError) as current:
        verify_campaign(
            payload,
            signature,
            PRODUCTION_PUBLIC_MODULUS or 0,
            PRODUCTION_PUBLIC_EXPONENT,
            observed_sid=SID,
            now=_WHEN,
            revocation_payload=revocation_payload,
            revocation_signature=revocation_signature,
        )
    assert current.value.reason == "GRANT_SIGNATURE_INVALID"
    assert MODULUS != PRODUCTION_PUBLIC_MODULUS
    assert EXPONENT == PRODUCTION_PUBLIC_EXPONENT
