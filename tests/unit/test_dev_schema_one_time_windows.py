"""Offline Windows-package tests. Disposable signatures are not production authority."""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from dev_schema_one_time_offline import (
    APPROACH_B_EXECUTION,
    APPROACH_B_POLICY,
    DEDICATED_SERVICE,
    PROTECTED_SERVICE,
    application_schema_create_problem,
    service_isolation_problem,
    source_identity_manifest,
    temporary_migrator_privilege_problem,
)
from dev_schema_one_time_windows import (
    DISPOSABLE_TEST_FIXTURE,
    PRODUCTION_TRUST_ANCHOR_MODULUS,
    approach_b_signature_problem,
    campaign_file_problem,
    claim_one_shot,
    incomplete_chain_problem,
    operator_entry,
    post_execution_verification_problem,
    production_trust_anchor_problem,
    reconcile_without_retry,
    restore_after_attempt,
    source_binding_problem,
    target_url_problem,
    write_machine_result,
)

from migrations_dev.plan import (
    ACCEPTED_MIGRATION_SHA256,
    GRANT_SQL,
    HEAD,
    RUNTIME_FILES,
    canonical_payload,
    trust_anchor_fingerprint,
)

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 19, 18, 0, tzinfo=UTC)


def _git_identity() -> tuple[str, str]:
    import subprocess

    commit = subprocess.check_output(
        ["git", "-C", str(ROOT), "rev-parse", "HEAD"],
        text=True,
    ).strip()
    tree = subprocess.check_output(
        ["git", "-C", str(ROOT), "rev-parse", "HEAD^{tree}"],
        text=True,
    ).strip()
    return commit, tree


COMMIT, TREE = _git_identity()


def _payload(modulus: int) -> dict[str, object]:
    runtime = source_identity_manifest(ROOT)
    return {
        "administrative_actor": "swingtrade_cluster_admin",
        "campaign_id": "LANE4ONEBOOT",
        "database": "swingtrade_receipt_dev",
        "decision": APPROACH_B_EXECUTION,
        "domain": "SWINGTRADE_PG_DEV_SCHEMA_ONE_TIME_BOOTSTRAP_V1",
        "executor": "swingtrade_migrator",
        "expires_at": "2026-12-21T23:59:59Z",
        "git_commit": COMMIT,
        "git_tree": TREE,
        "grants": list(GRANT_SQL),
        "host": "127.0.0.1",
        "issued_at": "2026-12-19T18:00:00Z",
        "maximum_attempts": 1,
        "migration_sha256": dict(ACCEPTED_MIGRATION_SHA256),
        "not_before": "2026-12-19T00:00:00Z",
        "policy": APPROACH_B_POLICY,
        "port": 5433,
        "public_key_fingerprint": trust_anchor_fingerprint(modulus, 65537),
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


def _disposable_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=3072)


def _sign(private_key: rsa.RSAPrivateKey, payload: dict[str, object]) -> str:
    signature = private_key.sign(
        canonical_payload(payload),
        padding.PKCS1v15(),
        hashes.SHA256(),
    )
    return base64.b64encode(signature).decode("ascii")


def _document(private_key: rsa.RSAPrivateKey, payload: dict[str, object]) -> str:
    return json.dumps({"payload": payload, "signature": _sign(private_key, payload)})


def _modulus(private_key: rsa.RSAPrivateKey) -> int:
    public = private_key.public_key().public_numbers()
    return int(public.n)


@pytest.fixture(autouse=True)
def _isolate_approach_b_evidence(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(
        "migrations_dev.plan.APPROACH_B_EVIDENCE_PATH",
        str(tmp_path / "approach-b-evidence.jsonl"),
    )


def _entry(**overrides: object) -> dict[str, object]:
    values: dict[str, object] = {
        "root": ROOT,
        "authorization_text": None,
        "observed_commit": COMMIT,
        "observed_tree": TREE,
        "expected_commit": COMMIT,
        "expected_tree": TREE,
        "windows_identity": "operator",
        "campaign_path": None,
        "campaign_id": "LANE4ONEBOOT",
        "environ": {},
        "dedicated_status": "Stopped",
        "dedicated_start": "Manual",
        "protected_status": "Running",
        "protected_start": "Automatic",
        "credential_source": "attended_getpass",
        "credential_attempts": 0,
        "now": NOW,
    }
    values.update(overrides)
    return operator_entry(**values)  # type: ignore[arg-type]


def test_production_entry_stays_closed_without_policy_or_trust_anchor() -> None:
    assert PRODUCTION_TRUST_ANCHOR_MODULUS is None
    assert production_trust_anchor_problem() == "TRUST_ANCHOR_ABSENT"
    missing = _entry()
    assert missing["outcome"] == "AUTHORIZATION_MISSING"
    assert missing["database_connected"] is False
    assert missing["migration_executed"] is False


def test_disposable_fixture_signature_is_not_production_authority() -> None:
    private_key = _disposable_key()
    modulus = _modulus(private_key)
    document = _document(private_key, _payload(modulus))
    assert (
        approach_b_signature_problem(
            document,
            modulus=modulus,
            exponent=65537,
            identity=(COMMIT, TREE),
            windows_identity="operator",
            now=NOW,
            fixture_label=DISPOSABLE_TEST_FIXTURE,
        )
        is None
    )
    production = _entry(authorization_text=document)
    assert production["outcome"] == "TRUST_ANCHOR_ABSENT"
    assert (
        approach_b_signature_problem(
            document,
            modulus=modulus,
            exponent=65537,
            identity=(COMMIT, TREE),
            windows_identity="operator",
            now=NOW,
        )
        == "TRUST_ANCHOR_REJECTED"
    )


def test_forged_signature_wrong_key_and_missing_policy_are_rejected() -> None:
    private_key = _disposable_key()
    other_key = _disposable_key()
    modulus = _modulus(private_key)
    payload = _payload(modulus)
    forged = json.dumps({"payload": payload, "signature": base64.b64encode(b"x" * 384).decode()})
    assert (
        approach_b_signature_problem(
            forged,
            modulus=modulus,
            exponent=65537,
            identity=(COMMIT, TREE),
            windows_identity="operator",
            now=NOW,
            fixture_label=DISPOSABLE_TEST_FIXTURE,
        )
        == "SIGNATURE_REJECTED"
    )
    document = _document(private_key, payload)
    assert (
        approach_b_signature_problem(
            document,
            modulus=_modulus(other_key),
            exponent=65537,
            identity=(COMMIT, TREE),
            windows_identity="operator",
            now=NOW,
            fixture_label=DISPOSABLE_TEST_FIXTURE,
        )
        == "SIGNATURE_REJECTED"
    )
    payload["policy"] = "MISSING_POLICY"
    rejected = _document(private_key, payload)
    assert (
        approach_b_signature_problem(
            rejected,
            modulus=modulus,
            exponent=65537,
            identity=(COMMIT, TREE),
            windows_identity="operator",
            now=NOW,
            fixture_label=DISPOSABLE_TEST_FIXTURE,
        )
        == "POLICY_REJECTED"
    )
    assert _entry(authorization_text=rejected)["outcome"] == "POLICY_REJECTED"


def test_wrong_source_hash_target_executor_and_admin_are_rejected() -> None:
    assert (
        source_binding_problem(
            ROOT,
            observed_commit=COMMIT,
            observed_tree=TREE,
            expected_commit="c" * 40,
            expected_tree=TREE,
        )
        == "SOURCE_MISMATCH"
    )
    hashes = dict(ACCEPTED_MIGRATION_SHA256)
    hashes["migrations/versions/0001_offline_foundation.py"] = "0" * 64
    assert (
        source_binding_problem(
            ROOT,
            observed_commit=COMMIT,
            observed_tree=TREE,
            expected_commit=COMMIT,
            expected_tree=TREE,
            claimed_migration_hashes=hashes,
        )
        == "MIGRATION_CONTENT_MISMATCH"
    )
    wrong_db = "postgresql+psycopg://swingtrade_migrator@127.0.0.1:5433/postgres"
    assert target_url_problem(wrong_db) == "DATABASE_REJECTED"
    private_key = _disposable_key()
    modulus = _modulus(private_key)
    payload = _payload(modulus)
    payload["system_identifier"] = 1
    assert (
        approach_b_signature_problem(
            _document(private_key, payload),
            modulus=modulus,
            exponent=65537,
            identity=(COMMIT, TREE),
            windows_identity="operator",
            now=NOW,
            fixture_label=DISPOSABLE_TEST_FIXTURE,
        )
        == "SYSTEM_IDENTIFIER_REJECTED"
    )
    payload = _payload(modulus)
    payload["executor"] = "swingtrade_app"
    assert (
        approach_b_signature_problem(
            _document(private_key, payload),
            modulus=modulus,
            exponent=65537,
            identity=(COMMIT, TREE),
            windows_identity="operator",
            now=NOW,
            fixture_label=DISPOSABLE_TEST_FIXTURE,
        )
        == "ROLE_REJECTED"
    )
    payload = _payload(modulus)
    payload["administrative_actor"] = "postgres"
    assert (
        approach_b_signature_problem(
            _document(private_key, payload),
            modulus=modulus,
            exponent=65537,
            identity=(COMMIT, TREE),
            windows_identity="operator",
            now=NOW,
            fixture_label=DISPOSABLE_TEST_FIXTURE,
        )
        == "ROLE_REJECTED"
    )


def test_replay_started_campaign_duplicate_and_ambiguous_outcomes(tmp_path: Path) -> None:
    path = tmp_path / "campaign.txt"
    path.write_text("campaign_id=LANE4ONEBOOT\nstatus=NOT_STARTED\n", encoding="utf-8")
    assert claim_one_shot(path, "LANE4ONEBOOT") == "STARTED"
    assert campaign_file_problem(path, "LANE4ONEBOOT") == "CAMPAIGN_REPLAY_REJECTED"
    assert claim_one_shot(path, "LANE4ONEBOOT") == "CAMPAIGN_REPLAY_REJECTED"
    started = tmp_path / "started.txt"
    started.write_text("campaign_id=LANE4ONEBOOT\nstatus=STARTED\n", encoding="utf-8")
    assert campaign_file_problem(started, "LANE4ONEBOOT") == "CAMPAIGN_REPLAY_REJECTED"
    assert (
        reconcile_without_retry(
            started=True,
            commit_acknowledged=False,
            transaction_failed=False,
        )
        == "FAILED_RECONCILIATION_REQUIRED"
    )
    assert (
        reconcile_without_retry(
            started=True,
            commit_acknowledged=True,
            transaction_failed=True,
        )
        == "FAILED_RECONCILIATION_REQUIRED"
    )


def test_observed_missing_migrator_privileges_fail_closed() -> None:
    result = _entry(connect_allowed=False, schema_create_allowed=False)
    assert result["outcome"] in {
        "AUTHORIZATION_MISSING",
        "TRUST_ANCHOR_ABSENT",
        "TEMPORARY_PRIVILEGE_ABSENT",
    }
    observed = _entry(
        authorization_text="{}",
        connect_allowed=False,
        schema_create_allowed=True,
    )
    assert observed["database_connected"] is False
    assert observed["outcome"] != "TRANSACTION_CLOSED"


def test_privilege_chain_service_environment_and_unrelated_rows(tmp_path: Path) -> None:
    assert (
        temporary_migrator_privilege_problem(
            connect_allowed=False,
            schema_create_allowed=True,
        )
        == "TEMPORARY_PRIVILEGE_ABSENT"
    )
    assert application_schema_create_problem(True) == "PRIVILEGE_EXCESS"
    grants = {
        table: {
            "SELECT": True,
            "INSERT": table != "alembic_version",
            "UPDATE": table == "outbox_items",
            "DELETE": False,
            "TRUNCATE": False,
        }
        for table in (
            "domain_events",
            "idempotency_records",
            "order_intents",
            "outbox_items",
            "instruction_receipts",
            "alembic_version",
        )
    }
    excess = {table: dict(values) for table, values in grants.items()}
    excess["order_intents"]["UPDATE"] = True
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
        post_execution_verification_problem(
            revision=HEAD,
            tables=tables,
            grants=excess,
            unrelated_before=frozenset({"keep"}),
            unrelated_after=frozenset({"keep"}),
            observed_grants_complete=True,
        )
        == "PRIVILEGE_EXCESS"
    )
    assert (
        post_execution_verification_problem(
            revision=HEAD,
            tables=tables,
            grants=grants,
            unrelated_before=frozenset({"keep"}),
            unrelated_after=frozenset(),
            observed_grants_complete=True,
        )
        == "UNRELATED_ROW_MODIFIED"
    )
    assert incomplete_chain_problem(("0001_offline_foundation",)) == "CHAIN_INCOMPLETE"
    env_result = _entry(environ={"SWINGTRADE_DEV_SCHEMA_ONE_TIME_AUTHORIZED": "1"})
    assert env_result["outcome"] == "POLICY_OVERRIDE_REJECTED"
    stage = _entry(environ={"SWINGTRADE_STAGE_E_CERTIFIED": "true"})
    assert stage["outcome"] == "POLICY_OVERRIDE_REJECTED"
    protected = _entry(protected_status="Stopped")
    assert protected["outcome"] == "AUTHORIZATION_MISSING"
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
    result_path = tmp_path / "result.json"
    write_machine_result(result_path, protected)
    loaded = json.loads(result_path.read_text(encoding="utf-8"))
    assert loaded["privileges_changed"] is False
    assert loaded["database_connected"] is False
    assert (
        restore_after_attempt(
            dedicated_status="Running",
            dedicated_start="Manual",
            protected_status="Running",
            protected_start="Automatic",
        )
        == "DEDICATED_SERVICE_STATE_REJECTED"
    )
    failed = _entry()
    assert failed["outcome"] == "AUTHORIZATION_MISSING"
    assert failed["database_connected"] is False
    unrestored = _entry(
        dedicated_after_status="Running",
        dedicated_after_start="Manual",
        protected_after_status="Running",
        protected_after_start="Automatic",
    )
    assert unrestored["outcome"] == "AUTHORIZATION_MISSING"
    assert unrestored["service_restored"] is False
