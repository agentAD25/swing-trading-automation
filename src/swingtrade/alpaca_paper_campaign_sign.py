"""Operator-side campaign signer. The private key never enters this repository.

The passphrase is read from the terminal. Errors do not include it. This
module does not read brokerage credentials and does not contact Alpaca.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from getpass import getpass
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
    verify_campaign,
)
from swingtrade.alpaca_paper_grant import GrantError, split_bundle, verify_pkcs1_sha256

_OPERATOR_FIELDS = (
    "account_id",
    "activated_at",
    "expires_at",
    "grant_id",
    "revocation_generation",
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
    revocation_payload = canonical_revocation(_generation(operator_fields))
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
) -> None:
    """Copy two bundles only after the public modulus accepts both signatures."""
    campaign = _read(source / "campaign.bundle")
    revocation = _read(source / "campaign-revocation.bundle")
    payload, signature = split_bundle(campaign)
    revocation_payload, revocation_signature = split_bundle(revocation)
    if not verify_pkcs1_sha256(payload, signature, modulus, exponent):
        raise GrantError("GRANT_SIGNATURE_INVALID")
    if not verify_pkcs1_sha256(
        revocation_payload,
        revocation_signature,
        modulus,
        exponent,
    ):
        raise GrantError("REVOCATION_SIGNATURE_INVALID")
    destination.mkdir(parents=True, exist_ok=True)
    _write_new(destination / "campaign.bundle", campaign)
    _write_new(destination / "campaign-revocation.bundle", revocation)


def _generation(operator_fields: dict[str, object]) -> int:
    generation = operator_fields.get("revocation_generation", 1)
    if type(generation) is not int or isinstance(generation, bool):
        raise SignError("REVOCATION_REJECTED")
    return generation


def canonical_revocation(generation: int) -> bytes:
    """Canonical revocation bytes. An empty revocation list keeps the campaign live."""
    if type(generation) is not int or isinstance(generation, bool) or generation < 1:
        raise SignError("REVOCATION_REJECTED")
    return json.dumps(
        {"generation": generation, "revoked_grant_ids": []},
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")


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
    args = parser.parse_args()
    if args.command == "sign":
        prompt_and_sign(args.private_key, args.fields, args.output)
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
