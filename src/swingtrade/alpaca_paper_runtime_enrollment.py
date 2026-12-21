"""One-time runtime credential enrollment. Secrets are never printed.

Enrollment writes current-user DPAPI blobs. It does not submit orders.
Each credential is requested at most once per sitting.
"""

from __future__ import annotations

from getpass import getpass
from pathlib import Path

from swingtrade.alpaca_paper_credential_inventory import operator_prompt
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_runtime_custody import (
    current_windows_sid,
    custody_directory,
    protect_bytes,
    protect_key_bytes,
    record_enrolled_identity,
)


def enroll_app_runtime_password(password: str, directory: Path | None = None) -> Path:
    """Store the PostgreSQL App Password as a DPAPI blob."""

    if password == "":
        raise GrantError("CREDENTIAL_EMPTY")
    target = custody_directory() if directory is None else directory
    target.mkdir(parents=True, exist_ok=True)
    path = target / "app-runtime.dpapi"
    path.write_bytes(protect_bytes(password.encode("utf-8")))
    if directory is None:
        record_enrolled_identity(current_windows_sid())
    else:
        (target / "enrolled-sid.txt").write_text(current_windows_sid() + "\n", encoding="utf-8")
    return path


def enroll_delegated_signer_key(pem: bytes, directory: Path | None = None) -> Path:
    """Store the delegated signer key as a DPAPI blob. Root key is refused."""

    if b"PRIVATE KEY" not in pem:
        raise GrantError("DELEGATED_SIGNER_MISMATCH")
    target = custody_directory() if directory is None else directory
    target.mkdir(parents=True, exist_ok=True)
    path = target / "delegated-signer.dpapi"
    path.write_bytes(protect_key_bytes(pem))
    if directory is None:
        record_enrolled_identity(current_windows_sid())
    else:
        (target / "enrolled-sid.txt").write_text(current_windows_sid() + "\n", encoding="utf-8")
    return path


def attended_enroll_app_runtime_password() -> None:
    """Prompt once for the PostgreSQL App Password and enroll it."""

    password = getpass(operator_prompt("PostgreSQL App Password"))
    enroll_app_runtime_password(password)
    password = ""
    print("POSTGRESQL_APP_PASSWORD_ENROLLED")
    print("SECRET_NOT_PRINTED")
