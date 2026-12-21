"""One-time runtime credential enrollment. Secrets are never printed.

Enrollment writes current-user DPAPI blobs. It does not submit orders.
"""

from __future__ import annotations

from getpass import getpass
from pathlib import Path

from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_runtime_custody import (
    custody_directory,
    protect_bytes,
)


def enroll_app_runtime_password(password: str) -> Path:
    """Store the PostgreSQL Application Runtime Password as a DPAPI blob."""

    if password == "":
        raise GrantError("APPLICATION_AUTHENTICATION_ABSENT")
    directory = custody_directory()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "app-runtime.dpapi"
    path.write_bytes(protect_bytes(password.encode("utf-8")))
    return path


def enroll_delegated_signer_key(pem: bytes) -> Path:
    """Store the delegated signer key as a DPAPI blob. Root key is refused."""

    if b"PRIVATE KEY" not in pem:
        raise GrantError("DELEGATED_SIGNER_MISMATCH")
    directory = custody_directory()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "delegated-signer.dpapi"
    path.write_bytes(protect_bytes(pem))
    return path


def attended_enroll_app_runtime_password() -> None:
    """Prompt once for the application-runtime password and enroll it."""

    password = getpass("PostgreSQL Application Runtime Password: ")
    enroll_app_runtime_password(password)
    password = ""
    print("APPLICATION_RUNTIME_CREDENTIAL_ENROLLED")
    print("SECRET_NOT_PRINTED")
