"""Attended development-bootstrap checks. This module does not connect."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path

from migrations_dev.plan import (
    ACCEPTED_MIGRATION_SHA256,
    APPLICATION_ROLE,
    APPROACH_B_TRUST_ANCHOR_MODULUS,
    CAMPAIGN_STATE_PATH,
    DATABASE_EXECUTION_EFFECTIVE,
    GRANT_SQL,
    HEAD,
    REQUIRED_DATABASE,
    REQUIRED_HOST,
    REQUIRED_PORT,
    REQUIRED_ROLE,
    REQUIRED_SYSTEM_IDENTIFIER,
    STAGE_E_CERTIFIED,
    TRUST_ANCHOR_MODULUS,
    DevSchemaRejected,
    migration_content_problem,
    observed_application_grant_problem,
    parse_target,
    service_isolation_problem,
)

ATTENDED_POLICY = "OPERATOR_LANE4_ATTENDED_BOOTSTRAP_AND_BOUNDED_TEST_POLICY_ACCEPTED"
ATTENDED_POLICY_ACCEPTED = True
ATTENDED_BOOTSTRAP_DECISION = "OPERATOR_LANE4_ATTENDED_DEV_SCHEMA_BOOTSTRAP_AUTHORIZED"
ATTENDED_PRIVILEGE_DECISION = "OPERATOR_LANE4_TEMPORARY_MIGRATOR_PRIVILEGE_AUTHORIZED"
ATTENDED_TEST_DECISION = "OPERATOR_LANE4_BOUNDED_DEV_TEST_CAMPAIGN_AUTHORIZED"
ATTENDED_SOURCE_UPDATE_DECISION = "OPERATOR_LANE4_BOUNDED_TEST_SOURCE_UPDATE_AUTHORIZED"
ATTENDED_BOOTSTRAP_AUTHORIZED = False
ATTENDED_PRIVILEGE_AUTHORIZED = False
ATTENDED_TEST_CAMPAIGN_AUTHORIZED = False
CAMPAIGN_ID = "LANE4ATTND01"
BOOTSTRAP_CAMPAIGN_ID = "LANE4ATTBOOT"
REDUCED_ASSURANCE = "SHARED_WINDOWS_IDENTITY_NO_CRYPTOGRAPHIC_HUMAN_PROOF"
ADMINISTRATIVE_ACTOR = "swingtrade_cluster_admin"
MAX_TEST_RUNS = 50
MAX_TEST_HOURS = 72
MAX_INVOCATION_SECONDS = 1800
DEDICATED_SERVICE = "postgresql-swingtrade-16"
PROTECTED_SERVICE = "postgresql-x64-16"
ATTENDED_STATE_DIR = r"D:\SwingTrade\stage-f-session\dev-schema-bootstrap\attended"
BOOTSTRAP_STATE_PATH = ATTENDED_STATE_DIR + r"\bootstrap-state.txt"
BOOTSTRAP_EVIDENCE_PATH = ATTENDED_STATE_DIR + r"\bootstrap-evidence.jsonl"
TEST_CAMPAIGN_DIR = ATTENDED_STATE_DIR + r"\test-campaign"
ALLOWED_TEST_ENTRIES = {
    "lane4_app_role_certification": "tests/unit/test_attended_app_role_certification.py",
    "lane2_lane4_combined_persistence": "tests/unit/test_attended_combined_persistence.py",
    "paper_writer_regression": "tests/unit/test_execution_ledger_paper.py",
}
ALLOWED_OPERATION_CLASSES = frozenset(
    {
        "READ_ONLY_OBSERVATION",
        "ROLLBACK_SYNTHETIC",
        "BOUNDED_COMMITTED_SYNTHETIC",
    }
)
FORBIDDEN_TEST_TOKENS = (
    "DROP ",
    "TRUNCATE",
    "DELETE FROM",
    "GRANT ",
    "REVOKE ",
    "ALTER ROLE",
    "CREATE ROLE",
    "PASSWORD",
    "SWINGTRADE_MIGRATOR",
    "SWINGTRADE_CLUSTER_ADMIN",
)


def standing_deny_problem() -> str | None:
    if TRUST_ANCHOR_MODULUS is not None:
        return "TRUST_ANCHOR_UNEXPECTED"
    if STAGE_E_CERTIFIED is not False:
        return "STAGE_E_PROMOTION_REJECTED"
    if DATABASE_EXECUTION_EFFECTIVE is not False:
        return "EXECUTION_FLAG_REJECTED"
    if CAMPAIGN_STATE_PATH != "":
        return "CAMPAIGN_STATE_UNEXPECTED"
    if APPROACH_B_TRUST_ANCHOR_MODULUS is not None:
        return "APPROACH_B_PIN_UNEXPECTED"
    if ATTENDED_POLICY_ACCEPTED is not True:
        return "ATTENDED_POLICY_ABSENT"
    if ATTENDED_BOOTSTRAP_AUTHORIZED is not False:
        return "PUBLICATION_EXECUTION_REJECTED"
    if ATTENDED_PRIVILEGE_AUTHORIZED is not False:
        return "PUBLICATION_EXECUTION_REJECTED"
    if ATTENDED_TEST_CAMPAIGN_AUTHORIZED is not False:
        return "PUBLICATION_EXECUTION_REJECTED"
    return None


def source_problem(
    *,
    observed_commit: str,
    observed_tree: str,
    expected_commit: str,
    expected_tree: str,
    dirty: bool,
    root: Path,
) -> str | None:
    if dirty:
        return "SOURCE_DIRTY"
    if (
        len(observed_commit) != 40
        or len(observed_tree) != 40
        or observed_commit != expected_commit
        or observed_tree != expected_tree
    ):
        return "SOURCE_MISMATCH"
    return migration_content_problem(root)


def target_problem(raw: str) -> str | None:
    try:
        parse_target(raw)
    except DevSchemaRejected as exc:
        return exc.code
    return None


def identity_problem(
    *,
    host: str,
    port: int,
    database: str,
    role: str,
    system_identifier: int,
) -> str | None:
    if host != REQUIRED_HOST:
        return "HOST_REJECTED"
    if port == 5432:
        return "PORT_5432_REJECTED"
    if port != REQUIRED_PORT:
        return "wrong_port"
    if database == "swingtrade_receipt_test":
        return "TEST_DATABASE_REJECTED"
    if database != REQUIRED_DATABASE:
        return "DATABASE_REJECTED"
    if role != REQUIRED_ROLE:
        return "EXECUTOR_REJECTED"
    if system_identifier != REQUIRED_SYSTEM_IDENTIFIER:
        return "SYSTEM_IDENTIFIER_REJECTED"
    return None


def attendance_problem(
    *,
    attended: bool,
    tty: bool,
    confirmation: str,
    expected_commit: str,
    expected_tree: str,
    cursor_environment: bool,
    fixture_label: str | None,
) -> str | None:
    if fixture_label is not None and fixture_label != "DISPOSABLE_TEST_FIXTURE":
        return "FIXTURE_LABEL_REJECTED"
    if fixture_label is None and cursor_environment:
        return "UNATTENDED_BOOTSTRAP_REJECTED"
    if fixture_label is None and not tty:
        return "UNATTENDED_BOOTSTRAP_REJECTED"
    if not attended:
        return "UNATTENDED_BOOTSTRAP_REJECTED"
    expected = attendance_confirmation(expected_commit, expected_tree)
    if confirmation != expected:
        return "ATTENDANCE_CONFIRMATION_REJECTED"
    return None


def attendance_confirmation(commit: str, tree: str) -> str:
    return (
        f"ATTEND {REQUIRED_HOST}:{REQUIRED_PORT}/{REQUIRED_DATABASE} "
        f"{REQUIRED_SYSTEM_IDENTIFIER} {commit} {tree} MIGRATE_0004_GRANT_APP"
    )


def typed_decision_problem(
    *,
    typed_bootstrap: str,
    typed_privilege: str,
) -> str | None:
    standing = standing_deny_problem()
    if standing is not None:
        return standing
    if typed_bootstrap != ATTENDED_BOOTSTRAP_DECISION:
        return "AUTHORIZATION_MISSING"
    if typed_privilege != ATTENDED_PRIVILEGE_DECISION:
        return "TEMPORARY_PRIVILEGE_ABSENT"
    return None


def fixture_authorization_problem(
    *,
    bootstrap_authorized: bool,
    privilege_authorized: bool,
) -> str | None:
    standing = standing_deny_problem()
    if standing is not None:
        return standing
    if not bootstrap_authorized:
        return "AUTHORIZATION_MISSING"
    if not privilege_authorized:
        return "TEMPORARY_PRIVILEGE_ABSENT"
    return None


def campaign_status_problem(text: str | None) -> str | None:
    if text is None:
        return "CAMPAIGN_STATE_ABSENT"
    fields = _fields(text)
    if fields is None:
        return "CAMPAIGN_STATE_REJECTED"
    if fields.get("campaign_id") != BOOTSTRAP_CAMPAIGN_ID:
        return "CAMPAIGN_MISMATCH"
    status = fields.get("status")
    if status == "NOT_STARTED":
        return None
    if status in {"STARTED", "COMMITTED_VERIFIED", "FAILED_RECONCILIATION_REQUIRED"}:
        return "CAMPAIGN_REPLAY_REJECTED"
    return "CAMPAIGN_STATE_REJECTED"


def grant_contract_problem(statements: tuple[str, ...]) -> str | None:
    if statements != GRANT_SQL:
        return "PRIVILEGE_REJECTED"
    joined = " ".join(statements).upper()
    if any(token in joined for token in ("DELETE", "TRUNCATE", "CREATE", "DROP", "ALTER", "ALL")):
        return "PRIVILEGE_REJECTED"
    return None


def application_grant_problem(grants: Mapping[str, Mapping[str, bool]]) -> str | None:
    return observed_application_grant_problem(grants)


def test_role_problem(role: str) -> str | None:
    if role != APPLICATION_ROLE:
        return "TEST_ROLE_REJECTED"
    return None


def allowlist_problem(entry: str) -> str | None:
    if entry not in ALLOWED_TEST_ENTRIES:
        return "UNAUTHORIZED_TEST_MODULE"
    return None


def sql_attempt_problem(text: str) -> str | None:
    folded = text.upper()
    if any(token in folded for token in FORBIDDEN_TEST_TOKENS):
        return "ARBITRARY_SQL_REJECTED"
    return None


def service_problem(
    *,
    dedicated_status: str,
    dedicated_start: str,
    protected_status: str,
    protected_start: str,
    phase: str,
) -> str | None:
    return service_isolation_problem(
        dedicated_name=DEDICATED_SERVICE,
        dedicated_status=dedicated_status,
        dedicated_start=dedicated_start,
        protected_name=PROTECTED_SERVICE,
        protected_status=protected_status,
        protected_start=protected_start,
        phase=phase,
    )


def campaign_checksum(payload: Mapping[str, object]) -> str:
    body = {key: payload[key] for key in sorted(payload) if key != "checksum"}
    encoded = json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def parse_campaign(text: str) -> dict[str, object] | None:
    try:
        loaded = json.loads(text)
    except json.JSONDecodeError:
        return None
    if type(loaded) is not dict:
        return None
    checksum = loaded.get("checksum")
    if type(checksum) is not str or checksum != campaign_checksum(loaded):
        return None
    return loaded


def campaign_limit_problem(
    state: Mapping[str, object],
    *,
    now: datetime,
    invocation_id: str,
    history_ids: frozenset[str],
) -> str | None:
    if state.get("campaign_id") != CAMPAIGN_ID:
        return "CAMPAIGN_MISMATCH"
    if invocation_id in history_ids:
        return "INVOCATION_REPLAY_REJECTED"
    allocated = state.get("allocated_runs")
    if type(allocated) is not int or allocated < 0:
        return "CAMPAIGN_STATE_REJECTED"
    if allocated >= MAX_TEST_RUNS:
        return "TEST_RUN_LIMIT_REJECTED"
    last_seen = _parse_stamp(state.get("last_seen_at"))
    if last_seen is not None and now < last_seen:
        return "CLOCK_ROLLBACK_REJECTED"
    if state.get("status") == "NOT_STARTED":
        return None
    activated = _parse_stamp(state.get("activated_at"))
    expires = _parse_stamp(state.get("expires_at"))
    if activated is None or expires is None:
        return "CAMPAIGN_STATE_REJECTED"
    if now >= expires:
        return "TEST_CAMPAIGN_EXPIRED"
    if now - activated > timedelta(hours=MAX_TEST_HOURS):
        return "TEST_CAMPAIGN_EXPIRED"
    return None


def activation_window(now: datetime) -> tuple[str, str]:
    expires = now + timedelta(hours=MAX_TEST_HOURS)
    return _stamp(now), _stamp(expires)


def revision_ceiling_problem(revision: str) -> str | None:
    if revision != HEAD:
        return "REVISION_REJECTED"
    return None


def accepted_hashes() -> dict[str, str]:
    return dict(ACCEPTED_MIGRATION_SHA256)


def _fields(text: str) -> dict[str, str] | None:
    fields: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if line == "":
            continue
        if "=" not in line:
            return None
        key, value = line.split("=", 1)
        if key in fields:
            return None
        fields[key] = value
    if set(fields) != {"campaign_id", "status"}:
        return None
    return fields


def _parse_stamp(value: object) -> datetime | None:
    if type(value) is not str or value == "":
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(UTC)


def _stamp(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
