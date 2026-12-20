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
    REQUIRED_ROLE,
    STAGE_E_CERTIFIED,
    TRUST_ANCHOR_MODULUS,
    DevSchemaRejected,
    migration_content_problem,
    observed_application_grant_problem,
    parse_target,
    required_runtime_identifier,
    required_runtime_port,
    service_isolation_problem,
)

ATTENDED_POLICY = "OPERATOR_LANE4_ATTENDED_BOOTSTRAP_AND_BOUNDED_TEST_POLICY_ACCEPTED"
ATTENDED_POLICY_ACCEPTED = True
ATTENDED_BOOTSTRAP_DECISION = "OPERATOR_LANE4_ATTENDED_DEV_SCHEMA_BOOTSTRAP_AUTHORIZED"
ATTENDED_PRIVILEGE_DECISION = "OPERATOR_LANE4_TEMPORARY_MIGRATOR_PRIVILEGE_AUTHORIZED"
ATTENDED_TEST_DECISION = "OPERATOR_LANE4_BOUNDED_DEV_TEST_CAMPAIGN_AUTHORIZED"
ATTENDED_SOURCE_UPDATE_DECISION = "OPERATOR_LANE4_BOUNDED_TEST_SOURCE_UPDATE_AUTHORIZED"
INVOCATION_AUTHORIZATION = "ATTENDED_COMMAND_INVOCATION"
OPERATOR_ACCOUNT = "AlphaDrip"
OPERATOR_SID = "S-1-5-21-3743536133-2908991368-2530198406-1001"
EXECUTE_COMMAND = (
    "powershell -NoProfile -File "
    r"D:\SwingTrade\lane4-attended-bootstrap\tests\unit\attended_bootstrap_operator.ps1 execute"
)
ATTENDED_BOOTSTRAP_AUTHORIZED = False
ATTENDED_PRIVILEGE_AUTHORIZED = False
ATTENDED_TEST_CAMPAIGN_AUTHORIZED = False
ATTENDED_ATOMIC_WRITER_AUTHORIZED = False
ATOMIC_WRITER_DECISION = "OPERATOR_LANE4_ATOMIC_CAMPAIGN_WRITER_TEST_ONLY_AUTHORIZED"
ATOMIC_WRITER_DECISION_RECORDED = False
CAMPAIGN_ID = "LANE4ATTND01"
ATOMIC_CAMPAIGN_ID = "LANE4ATWR01"
BOOTSTRAP_CAMPAIGN_ID = "LANE4ATTBOOT"
REDUCED_ASSURANCE = "SHARED_WINDOWS_IDENTITY_NO_CRYPTOGRAPHIC_HUMAN_PROOF"
ADMINISTRATIVE_ACTOR = "swingtrade_cluster_admin"
MAX_TEST_RUNS = 50
ATOMIC_MAX_TEST_RUNS = 1
MAX_TEST_HOURS = 72
MAX_INVOCATION_SECONDS = 1800
DEDICATED_SERVICE = "postgresql-swingtrade-16"
PROTECTED_SERVICE = "postgresql-x64-16"
ATTENDED_STATE_DIR = r"D:\SwingTrade\stage-f-session\dev-schema-bootstrap\attended"
BOOTSTRAP_STATE_PATH = ATTENDED_STATE_DIR + r"\bootstrap-state.txt"
BOOTSTRAP_EVIDENCE_PATH = ATTENDED_STATE_DIR + r"\bootstrap-evidence.jsonl"
TEST_CAMPAIGN_DIR = ATTENDED_STATE_DIR + r"\test-campaign"
ATOMIC_CAMPAIGN_DIR = ATTENDED_STATE_DIR + r"\atomic-writer-campaign"
ALLOWED_TEST_ENTRIES = {
    "lane4_app_role_certification": "tests/unit/test_attended_app_role_certification.py",
    "lane2_lane4_combined_persistence": "tests/unit/test_attended_combined_persistence.py",
    "paper_writer_regression": "tests/unit/test_execution_ledger_paper.py",
    "lane4_atomic_campaign_writer": "tests/integration/test_paper_writer_campaign_postgres.py",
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
    if ATTENDED_ATOMIC_WRITER_AUTHORIZED is not False:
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
    if port != required_runtime_port():
        return "wrong_port"
    if database == "swingtrade_receipt_test":
        return "TEST_DATABASE_REJECTED"
    if database != REQUIRED_DATABASE:
        return "DATABASE_REJECTED"
    if role != REQUIRED_ROLE:
        return "EXECUTOR_REJECTED"
    if system_identifier != required_runtime_identifier():
        return "SYSTEM_IDENTIFIER_REJECTED"
    return None


def attendance_problem(
    *,
    attended: bool,
    tty: bool,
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
    return None


def invocation_authorization_problem(*, invocation_authorized: bool) -> str | None:
    standing = standing_deny_problem()
    if standing is not None:
        return standing
    if not invocation_authorized:
        return "AUTHORIZATION_MISSING"
    return None


def windows_identity_problem(*, account: str, sid: str) -> str | None:
    if account != OPERATOR_ACCOUNT or sid != OPERATOR_SID:
        return "WINDOWS_IDENTITY_REJECTED"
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
    expected_campaign_id: str = CAMPAIGN_ID,
) -> str | None:
    if state.get("campaign_id") != expected_campaign_id:
        return "CAMPAIGN_MISMATCH"
    if invocation_id in history_ids:
        return "INVOCATION_REPLAY_REJECTED"
    allocated = state.get("allocated_runs")
    if type(allocated) is not int or allocated < 0:
        return "CAMPAIGN_STATE_REJECTED"
    max_runs = state.get("max_runs")
    if type(max_runs) is not int or max_runs < 1:
        max_runs = MAX_TEST_RUNS
    if allocated >= max_runs:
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


ACCEPTED_ATOMIC_ACCEPTANCE_SHA256 = {
    "src/swingtrade/execution_ledger_paper.py": (
        "ff34328e96fdc02f199f4b67bbd4f09fa2fc9aad2181e26cde33c47b36f01d6b"
    ),
    "tests/integration/test_paper_writer_campaign_postgres.py": (
        "dc112b22e63915b8a847f5e23a15a307ab3fc4d4a74ec18fb2701828428bebb9"
    ),
}


def atomic_acceptance_content_problem(root: Path) -> str | None:
    """Reject any byte change to the pinned writer or acceptance suite."""
    for relative, expected in ACCEPTED_ATOMIC_ACCEPTANCE_SHA256.items():
        file_path = root / relative
        if not file_path.is_file():
            return "TEST_HASH_MISMATCH"
        digest = hashlib.sha256(file_path.read_bytes()).hexdigest()
        if digest != expected:
            return "TEST_HASH_MISMATCH"
    return None


def atomic_writer_decision_recorded() -> bool:
    return ATOMIC_WRITER_DECISION_RECORDED is True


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
