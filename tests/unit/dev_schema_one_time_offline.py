"""Offline Approach B preparation. This module never connects or migrates."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from pathlib import Path

from migrations_dev.plan import (
    ACCEPTED_MIGRATION_SHA256,
    ADMINISTRATIVE_ACTOR,
    APPLICATION_ROLE,
    CAMPAIGN_STATE_PATH,
    CHAIN,
    DATABASE_EXECUTION_EFFECTIVE,
    GRANT_SQL,
    HEAD,
    REPLAY_POLICY,
    REQUIRED_DATABASE,
    REQUIRED_HOST,
    REQUIRED_PORT,
    REQUIRED_ROLE,
    REQUIRED_SYSTEM_IDENTIFIER,
    RUNTIME_FILES,
    STAGE_E_CERTIFIED,
    TRUST_ANCHOR_MODULUS,
    DevSchemaRejected,
    campaign_status_problem,
    grant_problems,
    migration_content_problem,
    next_campaign_status,
    parse_target,
    trust_anchor_problem,
)

APPROACH_B_DOMAIN = "SWINGTRADE_PG_DEV_SCHEMA_ONE_TIME_BOOTSTRAP_V1"
APPROACH_B_POLICY = "OPERATOR_LANE4_DEV_SCHEMA_ONE_TIME_BOOTSTRAP_POLICY_ACCEPTED"
APPROACH_B_EXECUTION = "OPERATOR_LANE4_DEV_SCHEMA_ONE_TIME_BOOTSTRAP_AUTHORIZED"
DEDICATED_SERVICE = "postgresql-swingtrade-16"
PROTECTED_SERVICE = "postgresql-x64-16"
AUTH_ATTEMPT_LIMIT = 3
TABLES = (
    "domain_events",
    "idempotency_records",
    "order_intents",
    "outbox_items",
    "instruction_receipts",
)
OUTBOX_TABLE = "outbox_items"
VERSION_TABLE = "alembic_version"
APPROACH_B_PAYLOAD_KEYS = frozenset(
    {
        "administrative_actor",
        "campaign_id",
        "database",
        "decision",
        "domain",
        "executor",
        "expires_at",
        "git_commit",
        "git_tree",
        "grants",
        "host",
        "issued_at",
        "maximum_attempts",
        "migration_sha256",
        "not_before",
        "policy",
        "port",
        "public_key_fingerprint",
        "replay_policy",
        "revision_ceiling",
        "revisions",
        "runtime_sha256",
        "system_identifier",
        "windows_identity",
    }
)
FORBIDDEN_PRIVILEGES = ("DELETE", "TRUNCATE", "CREATE", "DROP", "ALTER", "ALL")


def standing_gate_problem() -> str | None:
    """Approach A constants stay closed. This check does not open execution."""
    if TRUST_ANCHOR_MODULUS is not None:
        return "TRUST_ANCHOR_UNEXPECTED"
    if STAGE_E_CERTIFIED is not False:
        return "STAGE_E_PROMOTION_REJECTED"
    if DATABASE_EXECUTION_EFFECTIVE is not False:
        return "EXECUTION_FLAG_REJECTED"
    if CAMPAIGN_STATE_PATH != "":
        return "CAMPAIGN_STATE_UNEXPECTED"
    return None


def source_identity_manifest(root: Path) -> dict[str, str]:
    """Deterministic SHA-256 identity of runtime files and accepted revisions."""
    manifest: dict[str, str] = {}
    for relative in (*RUNTIME_FILES, *ACCEPTED_MIGRATION_SHA256):
        path = root / relative
        manifest[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
    return manifest


def migration_hash_problem(root: Path, claimed: Mapping[str, str] | None = None) -> str | None:
    content = migration_content_problem(root)
    if content is not None:
        return content
    if claimed is None:
        return None
    if dict(claimed) != dict(ACCEPTED_MIGRATION_SHA256):
        return "MIGRATION_CONTENT_MISMATCH"
    return None


def payload_schema_problem(payload: object) -> str | None:
    if type(payload) is not dict:
        return "AUTHORIZATION_MALFORMED"
    keys = set(payload)
    if keys != APPROACH_B_PAYLOAD_KEYS:
        extra = keys - APPROACH_B_PAYLOAD_KEYS
        return "UNKNOWN_FIELD" if extra else "AUTHORIZATION_MALFORMED"
    commit = payload.get("git_commit")
    tree = payload.get("git_tree")
    if type(commit) is not str or type(tree) is not str:
        return "SOURCE_MISMATCH"
    if len(commit) != 40 or len(tree) != 40:
        return "SOURCE_MISMATCH"
    if any(character not in "0123456789abcdef" for character in commit + tree):
        return "SOURCE_MISMATCH"
    if payload.get("domain") != APPROACH_B_DOMAIN:
        return "DOMAIN_REJECTED"
    if payload.get("policy") != APPROACH_B_POLICY:
        return "POLICY_REJECTED"
    if payload.get("decision") != APPROACH_B_EXECUTION:
        return "DECISION_REJECTED"
    if payload.get("host") != REQUIRED_HOST:
        return "HOST_REJECTED"
    if payload.get("port") != REQUIRED_PORT:
        return "PORT_REJECTED"
    if payload.get("database") != REQUIRED_DATABASE:
        return "DATABASE_REJECTED"
    if payload.get("system_identifier") != REQUIRED_SYSTEM_IDENTIFIER:
        return "SYSTEM_IDENTIFIER_REJECTED"
    if payload.get("executor") != REQUIRED_ROLE:
        return "ROLE_REJECTED"
    if payload.get("administrative_actor") != ADMINISTRATIVE_ACTOR:
        return "ROLE_REJECTED"
    if payload.get("revision_ceiling") != HEAD:
        return "REVISION_REJECTED"
    revisions = payload.get("revisions")
    expected = [revision for revision, _parent in CHAIN]
    if revisions != expected:
        return "REVISION_REJECTED"
    grants = payload.get("grants")
    if type(grants) is not list or tuple(grants) != GRANT_SQL:
        return "GRANT_REJECTED"
    if grant_problems(tuple(grants) if type(grants) is list else ()) != []:
        return "GRANT_REJECTED"
    if payload.get("maximum_attempts") != 1:
        return "ATTEMPT_REJECTED"
    if payload.get("replay_policy") != REPLAY_POLICY:
        return "REPLAY_POLICY_REJECTED"
    migration_hashes = payload.get("migration_sha256")
    if type(migration_hashes) is not dict:
        return "MIGRATION_CONTENT_MISMATCH"
    if migration_hashes != dict(ACCEPTED_MIGRATION_SHA256):
        return "MIGRATION_CONTENT_MISMATCH"
    runtime_hashes = payload.get("runtime_sha256")
    if type(runtime_hashes) is not dict or set(runtime_hashes) != set(RUNTIME_FILES):
        return "SOURCE_MISMATCH"
    return None


def authorization_document_problem(text: str | None) -> str | None:
    """Unsigned, missing, or unpinned documents cannot authorize Approach B."""
    if text is None or text.strip() == "":
        return "AUTHORIZATION_MISSING"
    try:
        loaded = json.loads(text)
    except json.JSONDecodeError:
        return "AUTHORIZATION_MALFORMED"
    if type(loaded) is not dict or set(loaded) != {"payload", "signature"}:
        return "AUTHORIZATION_MALFORMED"
    schema = payload_schema_problem(loaded.get("payload"))
    if schema is not None:
        return schema
    signature = loaded.get("signature")
    if type(signature) is not str or signature == "":
        return "SIGNATURE_REJECTED"
    anchor = trust_anchor_problem(TRUST_ANCHOR_MODULUS, 65537)
    if anchor is not None:
        return anchor
    return "EXECUTION_NOT_AUTHORIZED"


def observed_application_grant_problem(grants: Mapping[str, Mapping[str, bool]]) -> str | None:
    """Require the reviewed matrix. UPDATE is allowed only on outbox_items."""
    for table in TABLES:
        held = grants.get(table, {})
        if held.get("SELECT") is not True or held.get("INSERT") is not True:
            return "PRIVILEGE_ABSENT"
        if any(held.get(name) is True for name in FORBIDDEN_PRIVILEGES):
            return "PRIVILEGE_EXCESS"
        if table == OUTBOX_TABLE:
            if held.get("UPDATE") is not True:
                return "PRIVILEGE_ABSENT"
        elif held.get("UPDATE") is True:
            return "PRIVILEGE_EXCESS"
    version = grants.get(VERSION_TABLE, {})
    if version.get("SELECT") is not True:
        return "PRIVILEGE_ABSENT"
    if any(version.get(name) is True for name in ("INSERT", "UPDATE", *FORBIDDEN_PRIVILEGES)):
        return "PRIVILEGE_EXCESS"
    return None


def temporary_migrator_privilege_problem(
    *,
    connect_allowed: bool,
    schema_create_allowed: bool,
) -> str | None:
    if not connect_allowed or not schema_create_allowed:
        return "TEMPORARY_PRIVILEGE_ABSENT"
    return None


def application_schema_create_problem(create_allowed: bool) -> str | None:
    if create_allowed:
        return "PRIVILEGE_EXCESS"
    return None


def application_test_database_denial_problem(connect_allowed: bool) -> str | None:
    if connect_allowed:
        return "TEST_DATABASE_CONNECT_REJECTED"
    return None


def post_migration_problem(
    *,
    revision: str | None,
    tables: frozenset[str],
    grants: Mapping[str, Mapping[str, bool]],
    unrelated_before: frozenset[str],
    unrelated_after: frozenset[str],
) -> str | None:
    if revision != HEAD:
        return "REVISION_MISMATCH"
    if not set(TABLES).issubset(tables):
        return "UNEXPECTED_OBJECTS"
    grant_issue = observed_application_grant_problem(grants)
    if grant_issue is not None:
        return grant_issue
    if unrelated_before != unrelated_after:
        return "UNRELATED_ROW_MODIFIED"
    return None


def campaign_replay_problem(status_text: str | None, campaign_id: str) -> str | None:
    return campaign_status_problem(status_text, campaign_id)


def advance_campaign(status: str, event: str) -> str:
    return next_campaign_status(status, event)


def ambiguous_commit_problem(commit_acknowledged: bool, started: bool) -> str | None:
    if started and not commit_acknowledged:
        return "FAILED_RECONCILIATION_REQUIRED"
    return None


def service_isolation_problem(
    *,
    dedicated_name: str,
    dedicated_status: str,
    dedicated_start: str,
    protected_name: str,
    protected_status: str,
    protected_start: str,
    phase: str,
) -> str | None:
    if dedicated_name != DEDICATED_SERVICE or protected_name != PROTECTED_SERVICE:
        return "SERVICE_IDENTITY_REJECTED"
    if protected_status != "Running" or protected_start != "Automatic":
        return "PROTECTED_SERVICE_MODIFIED"
    if phase == "before" or phase == "after":
        if dedicated_status != "Stopped" or dedicated_start != "Manual":
            return "DEDICATED_SERVICE_STATE_REJECTED"
        return None
    if phase == "during":
        if dedicated_status != "Running":
            return "DEDICATED_SERVICE_STATE_REJECTED"
        return None
    return "SERVICE_PHASE_REJECTED"


def credential_collection_problem(
    *,
    source: str,
    attempts_used: int,
) -> str | None:
    if source != "attended_getpass":
        return "CREDENTIAL_SOURCE_REJECTED"
    if attempts_used < 0 or attempts_used > AUTH_ATTEMPT_LIMIT:
        return "AUTHENTICATION_ATTEMPT_LIMIT"
    return None


def environment_override_problem(environ: Mapping[str, str]) -> str | None:
    blocked = (
        "SWINGTRADE_DATABASE_EXECUTION_EFFECTIVE",
        "SWINGTRADE_STAGE_E_CERTIFIED",
        "SWINGTRADE_TRUST_ANCHOR_MODULUS",
        "SWINGTRADE_APPROACH_B_TRUST_ANCHOR_MODULUS",
        "SWINGTRADE_DEV_SCHEMA_ONE_TIME_AUTHORIZED",
    )
    if any(name in environ for name in blocked):
        return "POLICY_OVERRIDE_REJECTED"
    return None


def target_problem(raw: str) -> str | None:
    try:
        parse_target(raw)
    except DevSchemaRejected as exc:
        return exc.code
    return None


def execute_one_time_bootstrap() -> str:
    """Preparation artifact. Real execution stays unauthorized in this campaign."""
    gate = standing_gate_problem()
    if gate is not None:
        return gate
    return "EXECUTION_NOT_AUTHORIZED"


def reviewed_grant_sql() -> tuple[str, ...]:
    return GRANT_SQL


def application_role() -> str:
    return APPLICATION_ROLE
