"""Local campaign signer. The production private key is not used."""

from __future__ import annotations

import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from swingtrade.alpaca_paper_campaign import require_published
from swingtrade.alpaca_paper_campaign_sign import (
    SignError,
    install_verified_bundles,
    restrict_authorization_directory,
    stop_local_campaign,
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


def test_publication_survives_replay_and_rejects_rollback(tmp_path: Path) -> None:
    private = _private()
    modulus = _public_modulus(private)
    first_source = tmp_path / "first"
    second_source = tmp_path / "second"
    destination = tmp_path / "installed"
    ledger = destination / "acctget0001" / "ledger.json"
    ledger.parent.mkdir(parents=True)
    ledger.write_bytes(b"sentinel-ledger")
    write_signed_campaign(private, _PASSPHRASE, _fields(), first_source)
    assert install_verified_bundles(first_source, destination, modulus=modulus, exponent=65537) == (
        "INSTALL_COMPLETE"
    )
    require_published(destination)
    assert ledger.read_bytes() == b"sentinel-ledger"
    assert install_verified_bundles(first_source, destination, modulus=modulus, exponent=65537) == (
        "INSTALL_UNCHANGED"
    )
    fields = _fields(generation=2)
    fields["revoked_grant_ids"] = ["campaign0001"]
    write_signed_campaign(private, _PASSPHRASE, fields, second_source)
    assert install_verified_bundles(
        second_source, destination, modulus=modulus, exponent=65537
    ) == ("INSTALL_COMPLETE")
    assert ledger.read_bytes() == b"sentinel-ledger"
    assert (destination / "preserved").is_dir()
    with pytest.raises(SignError) as rolled:
        install_verified_bundles(first_source, destination, modulus=modulus, exponent=65537)
    assert rolled.value.reason == "REVOCATION_ROLLBACK"
    restored = (destination / "campaign.bundle").read_bytes()
    (destination / "campaign.bundle").write_bytes((first_source / "campaign.bundle").read_bytes())
    (destination / "campaign-revocation.bundle").write_bytes(
        (first_source / "campaign-revocation.bundle").read_bytes()
    )
    (destination / "authorization.seal").write_bytes(
        (destination / "preserved" / "0000" / "authorization.seal").read_bytes()
    )
    with pytest.raises(GrantError) as caught:
        require_published(destination)
    assert caught.value.reason == "REVOCATION_ROLLBACK"
    (destination / "campaign.bundle").write_bytes(restored)
    assert stop_local_campaign(destination) == "STOP_LOCAL"
    assert (destination / "campaign.bundle").is_file()
    assert not (destination / "authorization.seal").exists()
    with pytest.raises(GrantError) as stopped:
        require_published(destination)
    assert stopped.value.reason == "AUTHORIZATION_NOT_COMMITTED"


def test_interrupted_publish_can_be_retried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    private = _private()
    modulus = _public_modulus(private)
    source = tmp_path / "source"
    destination = tmp_path / "installed"
    write_signed_campaign(private, _PASSPHRASE, _fields(), source)

    def fail(source_path: Path, target: Path) -> None:
        raise OSError(source_path.name or target.name)

    monkeypatch.setattr("swingtrade.alpaca_paper_campaign_sign._commit_second", fail)
    with pytest.raises(SignError) as interrupted:
        install_verified_bundles(source, destination, modulus=modulus, exponent=65537)
    assert interrupted.value.reason == "INSTALL_INCOMPLETE"
    assert not (destination / "authorization.seal").exists()
    with pytest.raises(GrantError):
        require_published(destination)
    monkeypatch.undo()
    assert install_verified_bundles(source, destination, modulus=modulus, exponent=65537) == (
        "INSTALL_COMPLETE"
    )
    require_published(destination)


def test_same_generation_conflict_and_bad_revocation_are_refused(tmp_path: Path) -> None:
    private = _private()
    modulus = _public_modulus(private)
    source = tmp_path / "source"
    other = tmp_path / "other"
    destination = tmp_path / "installed"
    write_signed_campaign(private, _PASSPHRASE, _fields(), source)
    install_verified_bundles(source, destination, modulus=modulus, exponent=65537)
    fields = _fields()
    fields["grant_id"] = "campaign0002"
    write_signed_campaign(private, _PASSPHRASE, fields, other)
    with pytest.raises(SignError) as conflict:
        install_verified_bundles(other, destination, modulus=modulus, exponent=65537)
    assert conflict.value.reason == "INSTALL_CONFLICT"
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / "campaign.bundle").write_bytes((source / "campaign.bundle").read_bytes())
    revocation = bytearray((source / "campaign-revocation.bundle").read_bytes())
    revocation[-1] ^= 1
    (broken / "campaign-revocation.bundle").write_bytes(revocation)
    with pytest.raises(GrantError) as invalid:
        install_verified_bundles(broken, tmp_path / "elsewhere", modulus=modulus, exponent=65537)
    assert invalid.value.reason == "REVOCATION_SIGNATURE_INVALID"


def test_directory_junction_is_refused(tmp_path: Path) -> None:
    private = _private()
    source = tmp_path / "source"
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    write_signed_campaign(private, _PASSPHRASE, _fields(), source)
    if sys.platform == "win32":
        completed = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(real)],
            check=False,
            capture_output=True,
            text=True,
        )
        assert completed.returncode == 0
    else:
        link.symlink_to(real, target_is_directory=True)
    with pytest.raises(SignError) as caught:
        install_verified_bundles(
            source,
            link,
            modulus=_public_modulus(private),
            exponent=65537,
        )
    assert caught.value.reason == "PATH_SUBSTITUTE"
    assert list(real.iterdir()) == []


def test_disposable_directory_acl_is_restricted_on_windows(tmp_path: Path) -> None:
    target = tmp_path / "acl"
    target.mkdir()
    if sys.platform != "win32":
        with pytest.raises(SignError) as caught:
            restrict_authorization_directory(target)
        assert caught.value.reason == "RUNTIME_PLATFORM_DENIED"
        return
    assert restrict_authorization_directory(target) == "ACL_RESTRICTED"


def test_campaign_window_over_fourteen_days_is_rejected(tmp_path: Path) -> None:
    fields = _fields()
    fields["expires_at"] = (_START + timedelta(days=15)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with pytest.raises(SignError) as caught:
        write_signed_campaign(_private(), _PASSPHRASE, fields, tmp_path / "wide")
    assert caught.value.reason == "CAMPAIGN_WINDOW_REJECTED"


def _fields(generation: int = 1) -> dict[str, object]:
    return {
        "account_id": "synthetic-account",
        "activated_at": _START.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "expires_at": (_START + timedelta(days=14)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "grant_id": "campaign0001",
        "revocation_generation": generation,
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
