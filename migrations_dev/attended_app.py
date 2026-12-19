"""Least-privilege application-role helpers. Importing does not connect."""

from __future__ import annotations

import getpass
import os
from pathlib import Path

from migrations_dev.attended_campaign import CampaignStore
from migrations_dev.attended_plan import CAMPAIGN_ID, TEST_CAMPAIGN_DIR, parse_campaign
from migrations_dev.attended_runtime import open_role_connection, verify_role_identity
from migrations_dev.plan import APPLICATION_ROLE, DATABASE_EXECUTION_EFFECTIVE

APP_PASSWORD_ENV = "SWINGTRADE_APP_PASSWORD"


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
    env_value = os.environ.get(APP_PASSWORD_ENV, "")
    if env_value:
        return env_value
    if os.isatty(0):
        return getpass.getpass("Application-role password: ")
    return ""


def open_application_connection(password: str) -> object:
    if password == "":
        raise RuntimeError("CREDENTIAL_MISSING")
    connection = open_role_connection(APPLICATION_ROLE, password)
    verify_role_identity(connection, APPLICATION_ROLE)
    return connection


def real_certification_gate() -> str:
    if DATABASE_EXECUTION_EFFECTIVE:
        return "EXECUTION_FLAG_REJECTED"
    if not campaign_active():
        return "REAL_POSTGRESQL_NOT_AUTHORIZED"
    return "CAMPAIGN_ACTIVE"
