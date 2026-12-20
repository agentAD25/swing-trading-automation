"""Offline Approach B preparation tests. No database connection."""

from __future__ import annotations

import json
from pathlib import Path

from dev_schema_one_time_offline import (
    APPROACH_B_DOMAIN,
    APPROACH_B_EXECUTION,
    APPROACH_B_POLICY,
    AUTH_ATTEMPT_LIMIT,
    DEDICATED_SERVICE,
    PROTECTED_SERVICE,
    advance_campaign,
    ambiguous_commit_problem,
    application_schema_create_problem,
    application_test_database_denial_problem,
    authorization_document_problem,
    campaign_replay_problem,
    credential_collection_problem,
    environment_override_problem,
    execute_one_time_bootstrap,
    migration_hash_problem,
    observed_application_grant_problem,
    payload_schema_problem,
    post_migration_problem,
    service_isolation_problem,
    source_identity_manifest,
    standing_gate_problem,
    target_problem,
    temporary_migrator_privilege_problem,
)

from migrations_dev.plan import (
    ACCEPTED_MIGRATION_SHA256,
    GRANT_SQL,
    HEAD,
    RUNTIME_FILES,
)

ROOT = Path(__file__).resolve().parents[2]


def _payload() -> dict[str, object]:
    runtime = source_identity_manifest(ROOT)
    return {
        "administrative_actor": "swingtrade_cluster_admin",
        "campaign_id": "LANE4ONEBOOT",
        "database": "swingtrade_receipt_dev",
        "decision": APPROACH_B_EXECUTION,
        "domain": APPROACH_B_DOMAIN,
        "executor": "swingtrade_migrator",
        "expires_at": "2026-12-21T23:59:59Z",
        "git_commit": "a" * 40,
        "git_tree": "b" * 40,
        "grants": list(GRANT_SQL),
        "host": "127.0.0.1",
        "issued_at": "2026-12-19T18:00:00Z",
        "maximum_attempts": 1,
        "migration_sha256": dict(ACCEPTED_MIGRATION_SHA256),
        "not_before": "2026-12-19T00:00:00Z",
        "policy": APPROACH_B_POLICY,
        "port": 5433,
        "public_key_fingerprint": "0" * 64,
        "replay_policy": "NO_AUTOMATIC_RETRY",
        "revision_ceiling": HEAD,
        "revisions": [
            "0001_offline_foundation",
            "0002_canonical_order_intents",
            "0003_durable_dry_run_observation",
            "0004_instruction_receipts",
        ],
        "runtime_sha256": {name: runtime[name] for name in RUNTIME_FILES},
        "system_identifier": 7707684291752896980,
        "windows_identity": "operator",
    }


def _grants(
    *,
    outbox_update: bool = True,
    extra_update: bool = False,
) -> dict[str, dict[str, bool]]:
    grants: dict[str, dict[str, bool]] = {}
    for table in (
        "domain_events",
        "idempotency_records",
        "order_intents",
        "outbox_items",
        "instruction_receipts",
        "alembic_version",
    ):
        grants[table] = {
            "SELECT": True,
            "INSERT": table != "alembic_version",
            "UPDATE": (table == "outbox_items" and outbox_update)
            or (extra_update and table == "order_intents"),
            "DELETE": False,
            "TRUNCATE": False,
        }
    return grants


def test_standing_gates_and_execution_remain_closed() -> None:
    assert standing_gate_problem() is None
    assert execute_one_time_bootstrap() == "EXECUTION_NOT_AUTHORIZED"
    assert authorization_document_problem(None) == "AUTHORIZATION_MISSING"
    assert authorization_document_problem("") == "AUTHORIZATION_MISSING"


def test_payload_schema_accepts_the_reviewed_binding() -> None:
    assert payload_schema_problem(_payload()) is None
    document = json.dumps({"payload": _payload(), "signature": "Zm9yZ2Vk"})
    assert authorization_document_problem(document) == "TRUST_ANCHOR_ABSENT"


def test_forged_wrong_source_hash_target_and_executor_are_rejected() -> None:
    payload = _payload()
    payload["domain"] = "SWINGTRADE_PG_DEV_SCHEMA_BOOTSTRAP_V1"
    assert payload_schema_problem(payload) == "DOMAIN_REJECTED"
    payload = _payload()
    payload["git_commit"] = "short"
    assert payload_schema_problem(payload) == "SOURCE_MISMATCH"
    payload = _payload()
    hashes = dict(ACCEPTED_MIGRATION_SHA256)
    hashes["migrations/versions/0004_instruction_receipts.py"] = "0" * 64
    payload["migration_sha256"] = hashes
    assert payload_schema_problem(payload) == "MIGRATION_CONTENT_MISMATCH"
    assert migration_hash_problem(ROOT, hashes) == "MIGRATION_CONTENT_MISMATCH"
    assert migration_hash_problem(ROOT) is None
    assert (
        target_problem(
            "postgresql+psycopg://swingtrade_migrator@127.0.0.1:5432/swingtrade_receipt_dev"
        )
        == "PORT_5432_REJECTED"
    )
    assert (
        target_problem(
            "postgresql+psycopg://swingtrade_app@127.0.0.1:5433/swingtrade_receipt_dev"
        )
        == "APP_EXECUTOR_REJECTED"
    )
    payload = _payload()
    payload["system_identifier"] = 1
    assert payload_schema_problem(payload) == "SYSTEM_IDENTIFIER_REJECTED"
    payload = _payload()
    payload["executor"] = "postgres"
    assert payload_schema_problem(payload) == "ROLE_REJECTED"


def test_missing_temporary_privilege_and_excess_grants_are_rejected() -> None:
    assert (
        temporary_migrator_privilege_problem(
            connect_allowed=False,
            schema_create_allowed=True,
        )
        == "TEMPORARY_PRIVILEGE_ABSENT"
    )
    assert observed_application_grant_problem(_grants()) is None
    assert observed_application_grant_problem(_grants(outbox_update=False)) == "PRIVILEGE_ABSENT"
    assert observed_application_grant_problem(_grants(extra_update=True)) == "PRIVILEGE_EXCESS"
    excess = _grants()
    excess["domain_events"]["DELETE"] = True
    assert observed_application_grant_problem(excess) == "PRIVILEGE_EXCESS"
    assert application_schema_create_problem(True) == "PRIVILEGE_EXCESS"
    assert application_test_database_denial_problem(True) == "TEST_DATABASE_CONNECT_REJECTED"
    assert application_test_database_denial_problem(False) is None


def test_replay_partial_failure_ambiguous_commit_and_unrelated_rows() -> None:
    started = "campaign_id=LANE4ONEBOOT\nstatus=STARTED\n"
    assert campaign_replay_problem(started, "LANE4ONEBOOT") == "CAMPAIGN_REPLAY_REJECTED"
    assert advance_campaign("NOT_STARTED", "start") == "STARTED"
    assert advance_campaign("STARTED", "ambiguous") == "FAILED_RECONCILIATION_REQUIRED"
    assert ambiguous_commit_problem(False, True) == "FAILED_RECONCILIATION_REQUIRED"
    tables = frozenset(
        {
            "domain_events",
            "idempotency_records",
            "order_intents",
            "outbox_items",
            "instruction_receipts",
            "alembic_version",
        }
    )
    assert (
        post_migration_problem(
            revision="0003_durable_dry_run_observation",
            tables=tables,
            grants=_grants(),
            unrelated_before=frozenset({"keep"}),
            unrelated_after=frozenset({"keep"}),
        )
        == "REVISION_MISMATCH"
    )
    assert (
        post_migration_problem(
            revision=HEAD,
            tables=frozenset({"order_intents"}),
            grants=_grants(),
            unrelated_before=frozenset({"keep"}),
            unrelated_after=frozenset({"keep"}),
        )
        == "UNEXPECTED_OBJECTS"
    )
    assert (
        post_migration_problem(
            revision=HEAD,
            tables=tables,
            grants=_grants(),
            unrelated_before=frozenset({"keep"}),
            unrelated_after=frozenset(),
        )
        == "UNRELATED_ROW_MODIFIED"
    )
    assert (
        post_migration_problem(
            revision=HEAD,
            tables=tables,
            grants=_grants(),
            unrelated_before=frozenset({"keep"}),
            unrelated_after=frozenset({"keep"}),
        )
        is None
    )


def test_environment_service_credential_and_stage_e_controls() -> None:
    assert environment_override_problem({"SWINGTRADE_STAGE_E_CERTIFIED": "true"}) == (
        "POLICY_OVERRIDE_REJECTED"
    )
    assert environment_override_problem({}) is None
    assert (
        service_isolation_problem(
            dedicated_name=DEDICATED_SERVICE,
            dedicated_status="Stopped",
            dedicated_start="Manual",
            protected_name=PROTECTED_SERVICE,
            protected_status="Running",
            protected_start="Automatic",
            phase="before",
        )
        is None
    )
    assert (
        service_isolation_problem(
            dedicated_name="postgresql-x64-16",
            dedicated_status="Stopped",
            dedicated_start="Manual",
            protected_name=PROTECTED_SERVICE,
            protected_status="Running",
            protected_start="Automatic",
            phase="before",
        )
        == "SERVICE_IDENTITY_REJECTED"
    )
    assert (
        service_isolation_problem(
            dedicated_name=DEDICATED_SERVICE,
            dedicated_status="Stopped",
            dedicated_start="Manual",
            protected_name=PROTECTED_SERVICE,
            protected_status="Stopped",
            protected_start="Automatic",
            phase="after",
        )
        == "PROTECTED_SERVICE_MODIFIED"
    )
    assert credential_collection_problem(source="environment", attempts_used=1) == (
        "CREDENTIAL_SOURCE_REJECTED"
    )
    assert (
        credential_collection_problem(source="attended_getpass", attempts_used=AUTH_ATTEMPT_LIMIT)
        is None
    )
    assert (
        credential_collection_problem(
            source="attended_getpass",
            attempts_used=AUTH_ATTEMPT_LIMIT + 1,
        )
        == "AUTHENTICATION_ATTEMPT_LIMIT"
    )
    plan = (ROOT / "migrations_dev" / "plan.py").read_text(encoding="utf-8")
    assert "STAGE_E_CERTIFIED = False" in plan
    assert "DATABASE_EXECUTION_EFFECTIVE = False" in plan
