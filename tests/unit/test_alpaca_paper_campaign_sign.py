"""Local campaign signer. The production private key is not used."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from swingtrade.alpaca_paper_campaign_sign import (
    SignError,
    install_verified_bundles,
    write_signed_campaign,
)
from swingtrade.alpaca_paper_grant import (
    PRODUCTION_PUBLIC_EXPONENT,
    PRODUCTION_PUBLIC_MODULUS,
    GrantError,
)

_PASSPHRASE = "synthetic-passphrase"
_START = datetime(2026, 12, 6, 15, 0, tzinfo=UTC)


def test_encrypted_key_signs_and_a_wrong_modulus_is_rejected(tmp_path: Path) -> None:
    private = _private()
    destination = tmp_path / "signed"
    write_signed_campaign(private, _PASSPHRASE, _fields(), destination)
    assert (destination / "campaign.bundle").is_file()
    assert (destination / "campaign-revocation.bundle").is_file()
    installed = tmp_path / "installed"
    modulus = _public_modulus(private)
    install_verified_bundles(
        destination,
        installed,
        modulus=modulus,
        exponent=65537,
    )
    assert (installed / "campaign.bundle").read_bytes() == (
        destination / "campaign.bundle"
    ).read_bytes()
    with pytest.raises(GrantError) as caught:
        install_verified_bundles(
            destination,
            tmp_path / "rejected",
            modulus=PRODUCTION_PUBLIC_MODULUS or 0,
            exponent=PRODUCTION_PUBLIC_EXPONENT,
        )
    assert caught.value.reason == "GRANT_SIGNATURE_INVALID"


def test_wrong_passphrase_and_existing_bundle_are_rejected(tmp_path: Path) -> None:
    private = _private()
    with pytest.raises(SignError) as caught:
        write_signed_campaign(private, "wrong-passphrase", _fields(), tmp_path / "out")
    assert caught.value.reason == "PASSPHRASE_REJECTED"
    destination = tmp_path / "once"
    write_signed_campaign(private, _PASSPHRASE, _fields(), destination)
    with pytest.raises(SignError) as existing:
        write_signed_campaign(private, _PASSPHRASE, _fields(), destination)
    assert existing.value.reason == "BUNDLE_EXISTS"


def test_campaign_window_over_fourteen_days_is_rejected(tmp_path: Path) -> None:
    fields = _fields()
    fields["expires_at"] = (_START + timedelta(days=15)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with pytest.raises(SignError) as caught:
        write_signed_campaign(_private(), _PASSPHRASE, fields, tmp_path / "wide")
    assert caught.value.reason == "CAMPAIGN_WINDOW_REJECTED"


def _fields() -> dict[str, object]:
    return {
        "account_id": "synthetic-account",
        "activated_at": _START.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "expires_at": (_START + timedelta(days=14)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "grant_id": "campaign0001",
        "windows_sid": "S-1-5-21-100-200-300-400",
    }


def _private() -> bytes:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.BestAvailableEncryption(_PASSPHRASE.encode("utf-8")),
    )


def _public_modulus(private_pem: bytes) -> int:
    key = serialization.load_pem_private_key(private_pem, _PASSPHRASE.encode("utf-8"))
    return key.public_key().public_numbers().n  # type: ignore[attr-defined, no-any-return]
