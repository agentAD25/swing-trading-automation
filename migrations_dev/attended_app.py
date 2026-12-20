"""Least-privilege application-role helpers. Importing does not connect."""

from __future__ import annotations

import getpass
import hashlib
import os
import sys
from pathlib import Path

from migrations_dev.attended_campaign import CampaignStore
from migrations_dev.attended_plan import (
    ATOMIC_CAMPAIGN_DIR,
    ATOMIC_CAMPAIGN_ID,
    ATOMIC_MAX_TEST_RUNS,
    CAMPAIGN_ID,
    TEST_CAMPAIGN_DIR,
    parse_campaign,
)
from migrations_dev.attended_runtime import open_role_connection, verify_role_identity
from migrations_dev.env import pin_public_search_path
from migrations_dev.plan import (
    APPLICATION_ROLE,
    DATABASE_EXECUTION_EFFECTIVE,
    disposable_fixture_active,
)

APP_PASSWORD_ENV = "SWINGTRADE_APP_PASSWORD"
APP_PASSWORD_STDIN_FLAG = "SWINGTRADE_APP_PASSWORD_STDIN"
INVOCATION_ENV = "SWINGTRADE_TEST_INVOCATION_ID"
REAL_ACCEPTANCE_ENV = "SWINGTRADE_REAL_ACCEPTANCE_REQUIRED"
_CACHED_APP_PASSWORD = ""


def campaign_active(directory: Path | None = None) -> bool:
    root = Path(TEST_CAMPAIGN_DIR) if directory is None else directory
    state_path = root / "test-campaign.json"
    if not state_path.is_file():
        return False
    try:
        state = parse_campaign(state_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError):
        return False
    if state is None:
        return False
    store = CampaignStore(root)
    snapshot = store.snapshot()
    if snapshot is None:
        return False
    return snapshot.get("campaign_id") == CAMPAIGN_ID and snapshot.get("status") == "ACTIVE"


def application_password() -> str:
    global _CACHED_APP_PASSWORD
    if _CACHED_APP_PASSWORD:
        return _CACHED_APP_PASSWORD
    if os.environ.get(APP_PASSWORD_STDIN_FLAG) == "1":
        line = sys.stdin.readline()
        _CACHED_APP_PASSWORD = line.rstrip("\r\n")
        return _CACHED_APP_PASSWORD
    if os.isatty(0):
        _CACHED_APP_PASSWORD = getpass.getpass("Application-role password: ")
        return _CACHED_APP_PASSWORD
    return ""


def clear_application_password() -> None:
    global _CACHED_APP_PASSWORD
    _CACHED_APP_PASSWORD = ""


def invocation_suffix() -> str:
    raw = os.environ.get(INVOCATION_ENV, "offline01")
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:10]


def open_application_connection(password: str) -> object:
    if password == "":
        raise RuntimeError("CREDENTIAL_MISSING")
    connection = open_role_connection(APPLICATION_ROLE, password)
    try:
        verify_role_identity(connection, APPLICATION_ROLE)
        pin_public_search_path(connection)
        commit = getattr(connection, "commit", None)
        if callable(commit):
            commit()
    except Exception:
        from migrations_dev.attended_runtime import close_role_connection

        close_role_connection(connection)
        raise
    return connection


def atomic_campaign_directory(directory: Path | None = None) -> Path:
    if directory is not None:
        return directory
    if disposable_fixture_active():
        override = os.environ.get("SWINGTRADE_ATOMIC_CAMPAIGN_DIR", "")
        if override:
            return Path(override)
    return Path(ATOMIC_CAMPAIGN_DIR)


def atomic_campaign_store(directory: Path | None = None) -> CampaignStore:
    return CampaignStore(
        atomic_campaign_directory(directory),
        campaign_id=ATOMIC_CAMPAIGN_ID,
        max_runs=ATOMIC_MAX_TEST_RUNS,
    )


def atomic_campaign_active(directory: Path | None = None) -> bool:
    store = atomic_campaign_store(directory)
    snapshot = store.snapshot()
    if snapshot is None:
        return False
    return (
        snapshot.get("campaign_id") == ATOMIC_CAMPAIGN_ID
        and snapshot.get("status") == "ACTIVE"
    )


def atomic_writer_gate(directory: Path | None = None) -> str:
    if DATABASE_EXECUTION_EFFECTIVE:
        return "EXECUTION_FLAG_REJECTED"
    if not atomic_campaign_active(directory):
        return "REAL_POSTGRESQL_NOT_AUTHORIZED"
    return "CAMPAIGN_ACTIVE"


def real_certification_gate() -> str:
    if DATABASE_EXECUTION_EFFECTIVE:
        return "EXECUTION_FLAG_REJECTED"
    if not campaign_active():
        return "REAL_POSTGRESQL_NOT_AUTHORIZED"
    return "CAMPAIGN_ACTIVE"


def real_acceptance_required() -> bool:
    return os.environ.get(REAL_ACCEPTANCE_ENV) == "1"
