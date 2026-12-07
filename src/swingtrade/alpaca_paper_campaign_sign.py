"""Operator-side campaign signer. The private key never enters this repository.

The passphrase is read from the terminal. Errors do not include it. This
module does not read brokerage credentials and does not contact Alpaca.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from getpass import getpass, getuser
from pathlib import Path
from typing import Any, cast

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey

from swingtrade.alpaca_paper_campaign import (
    ACCOUNT_GET_CEILING,
    BROKER_GET_CEILING,
    CAMPAIGN_NAME,
    DURABLE_FIELDS,
    MAX_CAMPAIGN_DAYS,
    MAX_SESSION_HOURS,
    PAPER_HOST,
    READ_PATHS,
    canonical_campaign,
    publication_high,
    publication_seal,
    require_published,
    verify_campaign,
)
from swingtrade.alpaca_paper_grant import GrantError, split_bundle, verify_pkcs1_sha256

_OPERATOR_FIELDS = (
    "account_id",
    "activated_at",
    "expires_at",
    "grant_id",
    "revocation_generation",
    "revoked_grant_ids",
    "windows_sid",
)


class SignError(RuntimeError):
    """Reason code only."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def write_signed_campaign(
    private_pem: bytes,
    passphrase: str,
    operator_fields: dict[str, object],
    destination: Path,
) -> None:
    """Write a campaign bundle and a revocation bundle after a local check."""
    if passphrase == "":
        raise SignError("PASSPHRASE_REJECTED")
    key = _load_key(private_pem, passphrase)
    payload = canonical_campaign(_campaign_fields(operator_fields))
    revocation_payload = canonical_revocation(
        _generation(operator_fields),
        _revoked_ids(operator_fields),
    )
    signature = _sign(key, payload)
    revocation_signature = _sign(key, revocation_payload)
    numbers = key.public_key().public_numbers()
    _checked(
        payload,
        signature,
        revocation_payload,
        revocation_signature,
        numbers.n,
        numbers.e,
    )
    destination.mkdir(parents=True, exist_ok=True)
    _write_new(destination / "campaign.bundle", _bundle(payload, signature))
    _write_new(
        destination / "campaign-revocation.bundle",
        _bundle(revocation_payload, revocation_signature),
    )


def install_verified_bundles(
    source: Path,
    destination: Path,
    *,
    modulus: int,
    exponent: int,
) -> str:
    """Publish two verified bundles, or leave an existing identical publication unchanged.

    A partial write does not publish a seal. An older signed pair is refused
    after a higher generation has been recorded. Existing bytes are moved aside
    and are not deleted. The production public modulus is a caller-supplied
    check value here; production authorization does not accept a caller key.
    """
    campaign, revocation, generation = _verified_pair(source, modulus, exponent)
    _reject_redirect(destination)
    destination.mkdir(parents=True, exist_ok=True)
    _protect_tree_if_windows(destination)
    if _would_roll_back(destination, generation):
        raise SignError("REVOCATION_ROLLBACK")
    if _same_publication(destination, campaign, revocation, generation):
        _advance_high(destination, generation)
        return "INSTALL_UNCHANGED"
    if _committed_conflict(destination, campaign, revocation, generation):
        raise SignError("INSTALL_CONFLICT")
    _preserve_live(destination)
    _publish_pair(destination, campaign, revocation, generation)
    require_published(destination)
    return "INSTALL_COMPLETE"


def _verified_pair(
    source: Path,
    modulus: int,
    exponent: int,
) -> tuple[bytes, bytes, int]:
    _reject_redirect(source)
    campaign = _read(source / "campaign.bundle")
    revocation = _read(source / "campaign-revocation.bundle")
    payload, signature = split_bundle(campaign)
    revocation_payload, revocation_signature = split_bundle(revocation)
    if not verify_pkcs1_sha256(payload, signature, modulus, exponent):
        raise GrantError("GRANT_SIGNATURE_INVALID")
    if not verify_pkcs1_sha256(revocation_payload, revocation_signature, modulus, exponent):
        raise GrantError("REVOCATION_SIGNATURE_INVALID")
    _checked(payload, signature, revocation_payload, revocation_signature, modulus, exponent)
    generation = json.loads(payload.decode("utf-8")).get("revocation_generation")
    if type(generation) is not int or isinstance(generation, bool) or generation < 1:
        raise SignError("REVOCATION_REJECTED")
    return campaign, revocation, generation


def _same_publication(
    destination: Path, campaign: bytes, revocation: bytes, generation: int
) -> bool:
    files = (
        destination / "campaign.bundle",
        destination / "campaign-revocation.bundle",
        destination / "authorization.seal",
    )
    if any(path.is_symlink() or not path.is_file() for path in files):
        return False
    return (
        files[0].read_bytes() == campaign
        and files[1].read_bytes() == revocation
        and files[2].read_bytes() == publication_seal(generation, campaign, revocation)
    )


def _would_roll_back(destination: Path, generation: int) -> bool:
    sealed = _sealed_generation(destination)
    if sealed is not None and sealed > generation:
        return True
    path = destination / "revocation.high"
    if path.is_symlink() or not path.is_file():
        return False
    try:
        recorded = int(path.read_text(encoding="ascii").strip())
    except ValueError:
        return False
    return recorded > generation


def _sealed_generation(destination: Path) -> int | None:
    current_campaign = destination / "campaign.bundle"
    current_revocation = destination / "campaign-revocation.bundle"
    seal = destination / "authorization.seal"
    paths = (current_campaign, current_revocation, seal)
    if any(path.is_symlink() or not path.is_file() for path in paths):
        return None
    campaign_bytes = current_campaign.read_bytes()
    revocation_bytes = current_revocation.read_bytes()
    try:
        payload, _signature = split_bundle(campaign_bytes)
        current = json.loads(payload.decode("utf-8")).get("revocation_generation")
    except (GrantError, UnicodeError, json.JSONDecodeError):
        return None
    if type(current) is not int or isinstance(current, bool):
        return None
    expected = publication_seal(current, campaign_bytes, revocation_bytes)
    if seal.read_bytes() != expected:
        return None
    return current


def _committed_conflict(
    destination: Path,
    campaign: bytes,
    revocation: bytes,
    generation: int,
) -> bool:
    if _same_publication(destination, campaign, revocation, generation):
        return False
    current_campaign = destination / "campaign.bundle"
    current_revocation = destination / "campaign-revocation.bundle"
    seal = destination / "authorization.seal"
    if any(
        path.is_symlink() or not path.is_file()
        for path in (current_campaign, current_revocation, seal)
    ):
        return False
    campaign_bytes = current_campaign.read_bytes()
    revocation_bytes = current_revocation.read_bytes()
    try:
        payload, _signature = split_bundle(campaign_bytes)
        current_generation = json.loads(payload.decode("utf-8")).get("revocation_generation")
    except (GrantError, UnicodeError, json.JSONDecodeError):
        return False
    if type(current_generation) is not int or isinstance(current_generation, bool):
        return False
    if seal.read_bytes() != publication_seal(current_generation, campaign_bytes, revocation_bytes):
        return False
    return current_generation == generation


def _preserve_live(destination: Path) -> None:
    names = ("campaign.bundle", "campaign-revocation.bundle", "authorization.seal")
    present = [destination / name for name in names if (destination / name).exists()]
    if present == []:
        return
    for path in present:
        _reject_redirect(path)
    preserved = _preserve_dir(destination)
    for path in present:
        os.replace(path, preserved / path.name)


def _preserve_dir(destination: Path) -> Path:
    root = destination / "preserved"
    root.mkdir(exist_ok=True)
    for offset in range(1000):
        folder = root / f"{offset:04d}"
        if not folder.exists():
            folder.mkdir()
            return folder
    raise SignError("PRESERVE_EXHAUSTED")


def _publish_pair(destination: Path, campaign: bytes, revocation: bytes, generation: int) -> None:
    for name in (
        "campaign.bundle.incoming",
        "campaign-revocation.bundle.incoming",
        "authorization.seal.incoming",
    ):
        leftover = destination / name
        if leftover.is_symlink():
            raise SignError("PATH_SUBSTITUTE")
        if leftover.exists():
            leftover.unlink()
    campaign_incoming = destination / "campaign.bundle.incoming"
    revocation_incoming = destination / "campaign-revocation.bundle.incoming"
    _exclusive_write(campaign_incoming, campaign)
    try:
        _exclusive_write(revocation_incoming, revocation)
    except OSError:
        campaign_incoming.unlink(missing_ok=True)
        raise SignError("INSTALL_INCOMPLETE") from None
    os.replace(campaign_incoming, destination / "campaign.bundle")
    try:
        _commit_second(revocation_incoming, destination / "campaign-revocation.bundle")
    except OSError:
        raise SignError("INSTALL_INCOMPLETE") from None
    seal_incoming = destination / "authorization.seal.incoming"
    _exclusive_write(seal_incoming, publication_seal(generation, campaign, revocation))
    _protect_existing(seal_incoming)
    os.replace(seal_incoming, destination / "authorization.seal")
    _advance_high(destination, generation)
    _protect_tree_if_windows(destination)


def _commit_second(source: Path, destination: Path) -> None:
    os.replace(source, destination)


def _advance_high(destination: Path, generation: int) -> None:
    path = destination / "revocation.high"
    _reject_redirect(path)
    if path.is_file():
        try:
            recorded = int(path.read_text(encoding="ascii").strip())
        except ValueError:
            raise SignError("AUTHORIZATION_NOT_COMMITTED") from None
        if recorded > generation:
            raise SignError("REVOCATION_ROLLBACK")
        if recorded == generation:
            return
    _write_bytes(path, publication_high(generation))


def _exclusive_write(path: Path, payload: bytes) -> None:
    if path.is_symlink():
        raise SignError("PATH_SUBSTITUTE")
    try:
        handle = os.open(
            os.fspath(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0)
        )
    except OSError:
        raise SignError("INSTALL_INCOMPLETE") from None
    try:
        os.write(handle, payload)
    finally:
        os.close(handle)


def _write_bytes(path: Path, payload: bytes) -> None:
    _reject_redirect(path)
    temporary = path.with_name(path.name + ".incoming")
    _exclusive_write(temporary, payload)
    _protect_existing(temporary)
    os.replace(temporary, path)
    _protect_existing(path)


def _reject_redirect(path: Path) -> None:
    junction = getattr(path, "is_junction", None)
    if path.is_symlink() or (callable(junction) and junction()):
        raise SignError("PATH_SUBSTITUTE")


def _icacls(path: Path, *arguments: str, required: bool = True) -> None:
    completed = subprocess.run(
        ["icacls", os.fspath(path), *arguments],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if required and completed.returncode != 0:
        raise SignError("ACL_REJECTED")


def _revoked_ids(operator_fields: dict[str, object]) -> list[str]:
    value = operator_fields.get("revoked_grant_ids", [])
    if type(value) is not list or any(type(item) is not str or item == "" for item in value):
        raise SignError("REVOCATION_REJECTED")
    return value


def _generation(operator_fields: dict[str, object]) -> int:
    generation = operator_fields.get("revocation_generation", 1)
    if type(generation) is not int or isinstance(generation, bool):
        raise SignError("REVOCATION_REJECTED")
    return generation


def canonical_revocation(generation: int, revoked: list[str] | None = None) -> bytes:
    """Canonical revocation bytes. Listing a grant id revokes that campaign."""
    if type(generation) is not int or isinstance(generation, bool) or generation < 1:
        raise SignError("REVOCATION_REJECTED")
    identities = [] if revoked is None else revoked
    if any(type(item) is not str or item == "" for item in identities):
        raise SignError("REVOCATION_REJECTED")
    return json.dumps(
        {"generation": generation, "revoked_grant_ids": identities},
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")


def stop_local_campaign(destination: Path) -> str:
    """Remove the publication seal. Bundles and the generation record stay.

    This refuses later authorization. It does not cancel an in-flight provider
    request or an existing broker order, and it does not submit a cancellation.
    """
    _reject_redirect(destination)
    seal = destination / "authorization.seal"
    if not seal.exists() and not seal.is_symlink():
        return "STOP_ALREADY"
    _reject_redirect(seal)
    preserved = _preserve_dir(destination)
    os.replace(seal, preserved / "authorization.seal")
    return "STOP_LOCAL"


def restrict_authorization_directory(destination: Path) -> str:
    """Restrict one authorization directory and its publication files.

    A passing result on a disposable directory is not evidence about the
    production ProgramData directory. SYSTEM and Administrators are not removed.
    """
    return protect_authorization_tree(destination)


def protect_authorization_tree(destination: Path) -> str:
    """Restrict the directory, publication files, recovery files, and ledger files."""
    if sys.platform != "win32":
        raise SignError("RUNTIME_PLATFORM_DENIED")
    _reject_redirect(destination)
    _reject_reparse(destination)
    if not destination.is_dir():
        raise SignError("INSTALL_ABSENT")
    _restrict_one(destination, container=True)
    for path in _protected_paths(destination):
        _reject_redirect(path)
        _reject_reparse(path)
        _restrict_one(path, container=path.is_dir())
    _assert_restricted(destination)
    for path in _protected_paths(destination):
        _assert_restricted(path)
    return "ACL_RESTRICTED"


def protect_ledger_directory(directory: Path) -> str:
    """Restrict one ledger directory and the files already inside it."""
    if sys.platform != "win32":
        raise SignError("RUNTIME_PLATFORM_DENIED")
    _reject_redirect(directory)
    _reject_reparse(directory)
    if not directory.is_dir():
        raise SignError("INSTALL_ABSENT")
    _restrict_one(directory, container=True)
    paths = [directory]
    for name in ("ledger.json", "ledger.high"):
        path = directory / name
        if path.exists() or path.is_symlink():
            paths.append(path)
    paths.extend(directory.glob("*.tmp"))
    paths.extend(directory.glob("*.incoming"))
    for path in paths[1:]:
        _reject_redirect(path)
        _reject_reparse(path)
        _restrict_one(path, container=False)
    for path in paths:
        _assert_restricted(path)
    return "ACL_RESTRICTED"


def _protect_tree_if_windows(destination: Path) -> None:
    if sys.platform != "win32":
        return
    protect_authorization_tree(destination)


def _protect_existing(path: Path) -> None:
    if sys.platform != "win32" or path.is_symlink() or not path.exists():
        return
    _reject_reparse(path)
    _restrict_one(path, container=path.is_dir())
    _assert_restricted(path)


def _protected_paths(root: Path) -> list[Path]:
    names = (
        "campaign.bundle",
        "campaign-revocation.bundle",
        "authorization.seal",
        "revocation.high",
        "attended-session.txt",
    )
    found = [root / name for name in names if (root / name).exists() or (root / name).is_symlink()]
    found.extend(root.glob("*.incoming"))
    found.extend(_preserved_paths(root))
    for child in root.iterdir():
        if child.name == "preserved" or not child.is_dir() or child.is_symlink():
            continue
        if _is_reparse(child):
            found.append(child)
            continue
        for name in ("ledger.json", "ledger.high"):
            ledger = child / name
            if ledger.exists() or ledger.is_symlink():
                found.extend((child, ledger))
    return found


def _preserved_paths(root: Path) -> list[Path]:
    preserved = root / "preserved"
    if not preserved.exists() and not preserved.is_symlink():
        return []
    found = [preserved]
    if preserved.is_symlink() or _is_reparse(preserved) or not preserved.is_dir():
        return found
    for folder in preserved.iterdir():
        found.append(folder)
        if folder.is_symlink() or _is_reparse(folder) or not folder.is_dir():
            continue
        found.extend(folder.iterdir())
    return found


def _restrict_one(path: Path, *, container: bool) -> None:
    user = getuser()
    _icacls(path, "/inheritance:r")
    grant = f"{user}:(OI)(CI)F" if container else f"{user}:F"
    _icacls(path, "/grant:r", grant)
    _icacls(path, "/remove:g", "Everyone", required=False)
    _icacls(path, "/remove:g", "BUILTIN\\Users", required=False)
    _icacls(path, "/remove:g", "NT AUTHORITY\\Authenticated Users", required=False)


def _assert_restricted(path: Path) -> None:
    listing = subprocess.check_output(
        ["icacls", os.fspath(path)],
        text=True,
        encoding="utf-8",
    )
    aces = [line.strip() for line in listing.splitlines() if ":(" in line]
    if aces == []:
        raise SignError("ACL_REJECTED")
    text = "\n".join(aces)
    if "Everyone:" in text or "BUILTIN\\Users:" in text or "Authenticated Users:" in text:
        raise SignError("ACL_REJECTED")
    if "(I)" in text or getuser() not in text:
        raise SignError("ACL_REJECTED")


def _reject_reparse(path: Path) -> None:
    if _is_reparse(path):
        raise SignError("PATH_SUBSTITUTE")


def _is_reparse(path: Path) -> bool:
    junction = getattr(path, "is_junction", None)
    if path.is_symlink() or (callable(junction) and junction()):
        return True
    if sys.platform != "win32" or not path.exists():
        return False
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32")
    kernel.GetFileAttributesW.argtypes = (wintypes.LPCWSTR,)
    kernel.GetFileAttributesW.restype = wintypes.DWORD
    attributes = int(kernel.GetFileAttributesW(os.fspath(path)))
    return attributes == 0xFFFFFFFF or bool(attributes & 0x400)


def prompt_and_sign(private_key: Path, fields: Path, destination: Path) -> None:
    """Sign with a passphrase typed at the terminal. The passphrase is not stored."""
    passphrase = getpass("Campaign signing passphrase: ")
    write_signed_campaign(
        private_key.read_bytes(),
        passphrase,
        _object(fields.read_bytes()),
        destination,
    )


def _campaign_fields(operator_fields: dict[str, object]) -> dict[str, object]:
    unexpected = set(operator_fields).difference(_OPERATOR_FIELDS)
    if unexpected:
        raise SignError("OPERATOR_FIELDS_REJECTED")
    account_id = operator_fields.get("account_id")
    windows_sid = operator_fields.get("windows_sid")
    grant_id = operator_fields.get("grant_id")
    activated_at = operator_fields.get("activated_at")
    expires_at = operator_fields.get("expires_at")
    generation = operator_fields.get("revocation_generation", 1)
    if (
        type(account_id) is not str
        or account_id == ""
        or type(windows_sid) is not str
        or windows_sid == ""
        or type(grant_id) is not str
        or grant_id == ""
        or type(activated_at) is not str
        or type(expires_at) is not str
        or type(generation) is not int
        or isinstance(generation, bool)
    ):
        raise SignError("OPERATOR_FIELDS_REJECTED")
    return {
        "account_get_ceiling": ACCOUNT_GET_CEILING,
        "account_id": account_id,
        "activated_at": activated_at,
        "attendance": "attended",
        "broker_get_ceiling": BROKER_GET_CEILING,
        "campaign_id": CAMPAIGN_NAME,
        "durable_fields": list(DURABLE_FIELDS),
        "expires_at": expires_at,
        "grant_id": grant_id,
        "host": PAPER_HOST,
        "max_new_campaign": 8,
        "max_new_per_day": 3,
        "max_notional": "500",
        "max_qty": "1",
        "max_replace_per_day": 4,
        "max_withdraw_per_day": 8,
        "read_paths": list(READ_PATHS),
        "revocation_generation": generation,
        "session_hours": MAX_SESSION_HOURS,
        "windows_sid": windows_sid,
    }


def _checked(
    payload: bytes,
    signature: bytes,
    revocation_payload: bytes,
    revocation_signature: bytes,
    modulus: int,
    exponent: int,
) -> None:
    fields = json.loads(payload.decode("utf-8"))
    started = datetime.strptime(str(fields["activated_at"]), "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=UTC
    )
    expires = datetime.strptime(str(fields["expires_at"]), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    if expires <= started or expires - started > timedelta(days=MAX_CAMPAIGN_DAYS):
        raise SignError("CAMPAIGN_WINDOW_REJECTED")
    now = datetime.now(UTC)
    if now < started:
        now = started
    if now >= expires:
        raise SignError("CAMPAIGN_WINDOW_REJECTED")
    try:
        verify_campaign(
            payload,
            signature,
            modulus,
            exponent,
            observed_sid=str(fields["windows_sid"]),
            now=now,
            revocation_payload=revocation_payload,
            revocation_signature=revocation_signature,
        )
    except GrantError as error:
        if error.reason != "GRANT_REVOKED":
            raise SignError(error.reason) from None


def _load_key(private_pem: bytes, passphrase: str) -> RSAPrivateKey:
    try:
        key = serialization.load_pem_private_key(private_pem, passphrase.encode("utf-8"))
    except (TypeError, ValueError):
        raise SignError("PASSPHRASE_REJECTED") from None
    if not isinstance(key, RSAPrivateKey):
        raise SignError("SIGNING_KEY_REJECTED")
    if key.key_size < 2048 or key.public_key().public_numbers().e != 65537:
        raise SignError("SIGNING_KEY_REJECTED")
    return key


def _sign(key: RSAPrivateKey, payload: bytes) -> bytes:
    return key.sign(payload, padding.PKCS1v15(), hashes.SHA256())


def _bundle(payload: bytes, signature: bytes) -> bytes:
    return b"SWTG1\n" + signature.hex().encode("ascii") + b"\n" + payload


def _write_new(path: Path, payload: bytes) -> None:
    if path.exists() or path.is_symlink():
        raise SignError("BUNDLE_EXISTS")
    path.write_bytes(payload)


def _read(path: Path) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise SignError("BUNDLE_ABSENT")
    return path.read_bytes()


def main() -> None:
    """Sign or install. The destination is never implied."""
    import argparse

    from swingtrade.alpaca_paper_grant import (
        PRODUCTION_PUBLIC_EXPONENT,
        PRODUCTION_PUBLIC_MODULUS,
    )

    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    sign = commands.add_parser("sign")
    sign.add_argument("--private-key", type=Path, required=True)
    sign.add_argument("--fields", type=Path, required=True)
    sign.add_argument("--output", type=Path, required=True)
    install = commands.add_parser("install")
    install.add_argument("--source", type=Path, required=True)
    install.add_argument("--destination", type=Path, required=True)
    stop = commands.add_parser("stop")
    stop.add_argument("--destination", type=Path, required=True)
    restrict = commands.add_parser("restrict-acl")
    restrict.add_argument("--destination", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "sign":
        prompt_and_sign(args.private_key, args.fields, args.output)
        return
    if args.command == "stop":
        stop_local_campaign(args.destination)
        return
    if args.command == "restrict-acl":
        restrict_authorization_directory(args.destination)
        return
    if PRODUCTION_PUBLIC_MODULUS is None:
        raise SignError("CAMPAIGN_ANCHOR_ABSENT")
    install_verified_bundles(
        args.source,
        args.destination,
        modulus=PRODUCTION_PUBLIC_MODULUS,
        exponent=PRODUCTION_PUBLIC_EXPONENT,
    )


def _object(payload: bytes) -> dict[str, object]:
    try:
        parsed = cast(Any, json.loads(payload.decode("utf-8")))
    except (UnicodeError, json.JSONDecodeError):
        raise SignError("OPERATOR_FIELDS_REJECTED") from None
    if type(parsed) is not dict:
        raise SignError("OPERATOR_FIELDS_REJECTED")
    return cast(dict[str, object], parsed)


if __name__ == "__main__":
    main()
