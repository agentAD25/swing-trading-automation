"""Local campaign signer. The production private key is not used."""

from __future__ import annotations

import inspect
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from swingtrade.alpaca_paper_campaign import (
    authorize_campaign,
    require_attended_session,
    require_published,
    verify_campaign,
)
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
    split_bundle,
)

_PASSPHRASE = "synthetic-passphrase"
_START = datetime(2026, 12, 6, 15, 0, tzinfo=UTC)
_EXPIRES = _START + timedelta(days=14)
_CLOCK = {"now": _START + timedelta(days=1)}


class _FixtureDateTime(datetime):
    """Test-scoped signer clock. Production authorization does not read this."""

    @classmethod
    def now(cls, tz: object = None) -> datetime:
        current = _CLOCK["now"]
        if tz is None:
            return current.replace(tzinfo=None)
        return current.astimezone(tz)  # type: ignore[arg-type]


@pytest.fixture(autouse=True)
def _deterministic_signer_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    _CLOCK["now"] = _START + timedelta(days=1)
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_campaign_sign.datetime", _FixtureDateTime
    )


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
    assert caught.value.reason == "ENCRYPTED_KEY_UNLOCK_FAILED"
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

    import swingtrade.alpaca_paper_campaign_sign as campaign_sign

    original_commit = campaign_sign._commit_second
    monkeypatch.setattr("swingtrade.alpaca_paper_campaign_sign._commit_second", fail)
    with pytest.raises(SignError) as interrupted:
        install_verified_bundles(source, destination, modulus=modulus, exponent=65537)
    assert interrupted.value.reason == "INSTALL_INCOMPLETE"
    assert not (destination / "authorization.seal").exists()
    with pytest.raises(GrantError):
        require_published(destination)
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_campaign_sign._commit_second", original_commit
    )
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


def test_signer_accepts_the_last_valid_second_and_rejects_expiry(
    tmp_path: Path,
) -> None:
    private = _private()
    _CLOCK["now"] = _EXPIRES - timedelta(seconds=1)
    destination = tmp_path / "valid"
    write_signed_campaign(private, _PASSPHRASE, _fields(), destination)
    payload, signature = split_bundle((destination / "campaign.bundle").read_bytes())
    revocation_payload, revocation_signature = split_bundle(
        (destination / "campaign-revocation.bundle").read_bytes()
    )
    verify_campaign(
        payload,
        signature,
        _public_modulus(private),
        65537,
        observed_sid="S-1-5-21-100-200-300-400",
        now=_CLOCK["now"],
        revocation_payload=revocation_payload,
        revocation_signature=revocation_signature,
    )
    with pytest.raises(GrantError) as production_expired:
        verify_campaign(
            payload,
            signature,
            _public_modulus(private),
            65537,
            observed_sid="S-1-5-21-100-200-300-400",
            now=_EXPIRES,
            revocation_payload=revocation_payload,
            revocation_signature=revocation_signature,
        )
    assert production_expired.value.reason == "GRANT_EXPIRED"
    _CLOCK["now"] = _EXPIRES
    with pytest.raises(SignError) as expired:
        write_signed_campaign(private, _PASSPHRASE, _fields(), tmp_path / "expired")
    assert expired.value.reason == "CAMPAIGN_WINDOW_REJECTED"
    _CLOCK["now"] = _EXPIRES + timedelta(days=30)
    with pytest.raises(SignError) as later:
        write_signed_campaign(private, _PASSPHRASE, _fields(), tmp_path / "later")
    assert later.value.reason == "CAMPAIGN_WINDOW_REJECTED"


def test_future_dated_fixture_can_be_signed_but_is_not_yet_active(
    tmp_path: Path,
) -> None:
    private = _private()
    fields = _fields()
    fields["activated_at"] = (_START + timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    fields["expires_at"] = (_START + timedelta(days=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
    destination = tmp_path / "future"
    write_signed_campaign(private, _PASSPHRASE, fields, destination)
    payload, signature = split_bundle((destination / "campaign.bundle").read_bytes())
    revocation_payload, revocation_signature = split_bundle(
        (destination / "campaign-revocation.bundle").read_bytes()
    )
    with pytest.raises(GrantError) as inactive:
        verify_campaign(
            payload,
            signature,
            _public_modulus(private),
            65537,
            observed_sid="S-1-5-21-100-200-300-400",
            now=_CLOCK["now"],
            revocation_payload=revocation_payload,
            revocation_signature=revocation_signature,
        )
    assert inactive.value.reason == "GRANT_NOT_ACTIVE"


def test_revoked_fixture_cannot_authorize_after_publication(tmp_path: Path) -> None:
    private = _private()
    modulus = _public_modulus(private)
    fields = _fields()
    fields["revoked_grant_ids"] = ["campaign0001"]
    source = tmp_path / "revoked"
    destination = tmp_path / "installed"
    write_signed_campaign(private, _PASSPHRASE, fields, source)
    install_verified_bundles(source, destination, modulus=modulus, exponent=65537)
    payload, signature = split_bundle((destination / "campaign.bundle").read_bytes())
    revocation_payload, revocation_signature = split_bundle(
        (destination / "campaign-revocation.bundle").read_bytes()
    )
    with pytest.raises(GrantError) as revoked:
        verify_campaign(
            payload,
            signature,
            modulus,
            65537,
            observed_sid="S-1-5-21-100-200-300-400",
            now=_CLOCK["now"],
            revocation_payload=revocation_payload,
            revocation_signature=revocation_signature,
        )
    assert revoked.value.reason == "GRANT_REVOKED"


def test_attended_session_expiry_is_independent_of_the_signer_clock() -> None:
    start = _CLOCK["now"]
    require_attended_session(start, start + timedelta(hours=2))
    with pytest.raises(GrantError) as expired:
        require_attended_session(start, start + timedelta(hours=2, seconds=1))
    assert expired.value.reason == "SESSION_EXPIRED"


def test_production_authorization_does_not_read_the_fixture_clock(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    source = inspect.getsource(authorize_campaign)
    assert "datetime.now(UTC)" in source
    assert "_FixtureDateTime" not in source
    sign_source = Path(__file__).resolve().parents[2] / "src" / "swingtrade"
    campaign_sign = (sign_source / "alpaca_paper_campaign_sign.py").read_text(
        encoding="utf-8"
    )
    campaign = (sign_source / "alpaca_paper_campaign.py").read_text(encoding="utf-8")
    assert "datetime.now(UTC)" in campaign_sign
    assert "now=datetime.now(UTC)" in campaign
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_campaign.program_data_directory",
        lambda: tmp_path / "absent-program-data",
    )
    with pytest.raises(GrantError) as caught:
        authorize_campaign()
    assert caught.value.reason in {
        "SESSION_EXPIRED",
        "CAMPAIGN_NOT_INSTALLED",
        "CAMPAIGN_ANCHOR_ABSENT",
        "RUNTIME_PLATFORM_DENIED",
        "AUTHORIZATION_NOT_COMMITTED",
        "CAMPAIGN_INACTIVE",
        "GRANT_NOT_INSTALLED",
    }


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
