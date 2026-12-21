"""One-time operator enrollment. Secrets are never printed. Orders are never sent.

Launching this reviewed source-bound packet is operator attendance for the
described enrollment scope. Missing consolidated authorization fails closed.
"""

from __future__ import annotations

import json
from getpass import getpass
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    PublicFormat,
)

from swingtrade.alpaca_paper_campaign_continuation import continuation_window
from swingtrade.alpaca_paper_credential_inventory import operator_prompt
from swingtrade.alpaca_paper_custody import PAPER_KEY_ID_TARGET, PAPER_SECRET_TARGET
from swingtrade.alpaca_paper_delegated_signer import issue_delegation
from swingtrade.alpaca_paper_grant import GrantError, program_data_directory
from swingtrade.alpaca_paper_key_load import load_rsa_signing_key, require_public_match
from swingtrade.alpaca_paper_runtime_custody import current_windows_sid
from swingtrade.alpaca_paper_runtime_enrollment import (
    enroll_app_runtime_password,
    enroll_delegated_signer_key,
)
from swingtrade.alpaca_paper_trust_root import (
    generate_replacement_root,
    replacement_record,
    require_replacement_authorization,
)

DECISION_NAME = "OPERATOR_LANE2_LOST_KEY_STANDING_PAPER_SERVICE_AUTHORIZED"


def decision_path() -> Path:
    """Return the operator-issued consolidated decision path."""

    root = program_data_directory() / "swing-trading" / "lane2-paper-standing"
    return root / "consolidated-decision.json"


def load_consolidated_decision(path: Path | None = None) -> dict[str, object]:
    """Load one complete consolidated decision or fail closed."""

    target = decision_path() if path is None else path
    if not target.is_file():
        raise GrantError("CONSOLIDATED_AUTHORIZATION_ABSENT")
    try:
        parsed = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise GrantError("CONSOLIDATED_AUTHORIZATION_MALFORMED") from None
    if type(parsed) is not dict:
        raise GrantError("CONSOLIDATED_AUTHORIZATION_MALFORMED")
    if parsed.get("decision") != DECISION_NAME:
        raise GrantError("CONSOLIDATED_AUTHORIZATION_DENIED")
    if parsed.get("live") != "DENIED":
        raise GrantError("LIVE_DENIED")
    require_replacement_authorization(parsed)
    return parsed


def broker_targets_present() -> bool:
    """Return True when both ADR-0008 PAPER targets exist. Values are not read."""

    if PAPER_KEY_ID_TARGET == "" or PAPER_SECRET_TARGET == "":
        return False
    return _target_present(PAPER_KEY_ID_TARGET) and _target_present(PAPER_SECRET_TARGET)


def run_one_time_enrollment(
    *,
    decision: dict[str, object] | None = None,
    rsa_signing_key_password: str | None = None,
    postgres_app_password: str | None = None,
    destination: Path | None = None,
    custody: Path | None = None,
) -> dict[str, object]:
    """Run one enrollment sitting. Each credential is accepted at most once."""

    effective = load_consolidated_decision() if decision is None else decision
    require_replacement_authorization(effective)
    root = destination if destination is not None else _operator_root_directory()
    custody_root = custody
    if _enrollment_spent(root, custody_root):
        raise GrantError("ENROLLMENT_ALREADY_COMPLETE")
    password = rsa_signing_key_password
    app_password = postgres_app_password
    if password is None:
        password = getpass(operator_prompt("RSA Signing Key Password"))
    if app_password is None:
        app_password = getpass(operator_prompt("PostgreSQL App Password"))
    if password == "":
        raise GrantError("CREDENTIAL_EMPTY")
    if app_password == "":
        raise GrantError("CREDENTIAL_EMPTY")
    generated = generate_replacement_root(effective, password)
    private_pem = generated["private_pem"]
    if type(private_pem) is not bytes:
        raise GrantError("SIGNING_KEY_MALFORMED")
    loaded = load_rsa_signing_key(private_pem, password)
    modulus = generated["modulus"]
    exponent = generated["exponent"]
    if type(modulus) is not int or type(exponent) is not int:
        raise GrantError("PUBLIC_KEY_MISMATCH")
    require_public_match(loaded, modulus, exponent)
    delegated = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    delegated_pem = delegated.private_bytes(
        Encoding.PEM,
        PrivateFormat.PKCS8,
        NoEncryption(),
    )
    delegated_public = delegated.public_key().public_bytes(
        Encoding.PEM,
        PublicFormat.SubjectPublicKeyInfo,
    )
    delegation = issue_delegation(
        loaded,
        delegated_public_pem=delegated_public,
        campaign_id="paper-campaign-1",
        expires_at=str(effective.get("expires_at", "2027-01-04T21:33:36Z")),
        generation=2,
    )
    enroll_app_runtime_password(app_password, custody)
    enroll_delegated_signer_key(delegated_pem, custody)
    password = ""
    app_password = ""
    root.mkdir(parents=True, exist_ok=True)
    (root / "private-key.pem").write_bytes(private_pem)
    public_pem = generated["public_pem"]
    if type(public_pem) is bytes:
        (root / "public-key.pem").write_bytes(public_pem)
    (root / "public-fingerprint.txt").write_text(
        str(generated["fingerprint"]) + "\n",
        encoding="utf-8",
    )
    (root / "delegation.json").write_text(
        json.dumps(delegation, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    record = replacement_record(
        decision=effective,
        new_modulus=modulus,
        new_exponent=exponent,
        previous_generation=1,
        proposed_generation=2,
    )
    continuation = continuation_window()
    (root / "enrollment.complete").write_text("ENROLLMENT_COMPLETE\n", encoding="utf-8")
    if custody is not None:
        custody.mkdir(parents=True, exist_ok=True)
        (custody / "enrollment.complete").write_text("ENROLLMENT_COMPLETE\n", encoding="utf-8")
    return {
        "status": "ENROLLMENT_COMPLETE",
        "fingerprint": generated["fingerprint"],
        "superseded_fingerprint": record["superseded_fingerprint"],
        "campaign_id": continuation["campaign_id"],
        "windows_sid": current_windows_sid(),
        "broker_targets_present": broker_targets_present(),
        "submit_calls": 0,
        "live": "DENIED",
        "secret_printed": False,
    }


def main() -> None:
    """Operator entry. Missing authorization stops before any credential prompt."""

    try:
        result = run_one_time_enrollment()
    except GrantError as error:
        print("ENROLLMENT_STOP=" + error.reason)
        print("SUBMIT_CALLS=0")
        print("LIVE=DENIED")
        raise SystemExit(1) from None
    print("ENROLLMENT_STATUS=" + str(result["status"]))
    print("REPLACEMENT_FINGERPRINT=" + str(result["fingerprint"]))
    print("SUPERSEDED_FINGERPRINT=" + str(result["superseded_fingerprint"]))
    print("CAMPAIGN_ID=" + str(result["campaign_id"]))
    print("SUBMIT_CALLS=0")
    print("LIVE=DENIED")
    print("SECRET_NOT_PRINTED")


def _operator_root_directory() -> Path:
    return Path.home() / "AppData" / "Local" / "swing-trading" / "lane2" / "replacement-root"


def _enrollment_spent(root: Path, custody: Path | None) -> bool:
    if (root / "enrollment.complete").is_file():
        return True
    if custody is not None and (custody / "enrollment.complete").is_file():
        return True
    if custody is None:
        from swingtrade.alpaca_paper_runtime_custody import custody_directory

        if (custody_directory() / "enrollment.complete").is_file():
            return True
    return False


def _target_present(target: str) -> bool:
    """Return True when a named credential target exists. The secret is not read."""

    try:
        import ctypes
        from ctypes import wintypes
    except ImportError:
        return False

    class CredentialRecord(ctypes.Structure):
        _fields_ = (
            ("Flags", wintypes.DWORD),
            ("Type", wintypes.DWORD),
            ("TargetName", wintypes.LPWSTR),
            ("Comment", wintypes.LPWSTR),
            ("LastWritten", wintypes.FILETIME),
            ("CredentialBlobSize", wintypes.DWORD),
            ("CredentialBlob", ctypes.c_void_p),
            ("Persist", wintypes.DWORD),
            ("AttributeCount", wintypes.DWORD),
            ("Attributes", ctypes.c_void_p),
            ("TargetAlias", wintypes.LPWSTR),
            ("UserName", wintypes.LPWSTR),
        )

    library = ctypes.WinDLL("advapi32")
    library.CredEnumerateW.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(ctypes.POINTER(ctypes.POINTER(CredentialRecord))),
    )
    library.CredEnumerateW.restype = wintypes.BOOL
    library.CredFree.argtypes = (ctypes.c_void_p,)
    count = wintypes.DWORD(0)
    pointer = ctypes.POINTER(ctypes.POINTER(CredentialRecord))()
    found = library.CredEnumerateW(target, 0, ctypes.byref(count), ctypes.byref(pointer))
    if not found or not pointer:
        return False
    try:
        for index in range(int(count.value)):
            record = pointer[index].contents
            name = record.TargetName
            if name == target:
                return True
        return False
    finally:
        library.CredFree(pointer)


if __name__ == "__main__":
    main()
