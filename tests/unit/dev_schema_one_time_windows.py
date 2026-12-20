"""Windows Operator entry for the one-time bootstrap. This module never connects."""

from __future__ import annotations

import base64
import json
import os
import subprocess
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path

from dev_schema_one_time_offline import (  # type: ignore[import-untyped]
    APPROACH_B_EXECUTION,
    APPROACH_B_POLICY,
    DEDICATED_SERVICE,
    PROTECTED_SERVICE,
    advance_campaign,
    ambiguous_commit_problem,
    application_schema_create_problem,
    application_test_database_denial_problem,
    campaign_replay_problem,
    credential_collection_problem,
    environment_override_problem,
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

from migrations_dev.env import invoke_one_time_bootstrap, source_identity
from migrations_dev.plan import (
    ACCEPTED_MIGRATION_SHA256,
    APPROACH_B_TRUST_ANCHOR_MODULUS,
    HEAD,
    TRUST_ANCHOR_EXPONENT,
    canonical_payload,
    trust_anchor_fingerprint,
    trust_anchor_problem,
    verify_pkcs1_sha256,
)

# Production pin stays absent until a later Operator-provisioned source commit.
PRODUCTION_TRUST_ANCHOR_MODULUS: int | None = APPROACH_B_TRUST_ANCHOR_MODULUS


def _optional_code(value: object) -> str | None:
    if value is None:
        return None
    if type(value) is str:
        return value
    return "AUTHORIZATION_MALFORMED"


def _required_code(value: object) -> str:
    code = _optional_code(value)
    if code is None:
        return "AUTHORIZATION_MALFORMED"
    return code
DISPOSABLE_TEST_FIXTURE = "DISPOSABLE_TEST_FIXTURE"
PACKAGE_VERSION = "LANE4_ONE_TIME_WINDOWS_PACKAGE_V1"
RESULT_KEYS = (
    "package_version",
    "outcome",
    "phase",
    "git_commit",
    "git_tree",
    "campaign_status",
    "database_connected",
    "migration_executed",
    "privileges_changed",
    "service_restored",
)


def production_trust_anchor_problem() -> str | None:
    return trust_anchor_problem(PRODUCTION_TRUST_ANCHOR_MODULUS, TRUST_ANCHOR_EXPONENT)


def _load_document(text: str | None) -> tuple[dict[str, object] | None, str | None]:
    if text is None or text.strip() == "":
        return None, "AUTHORIZATION_MISSING"
    try:
        loaded = json.loads(text)
    except json.JSONDecodeError:
        return None, "AUTHORIZATION_MALFORMED"
    if type(loaded) is not dict or set(loaded) != {"payload", "signature"}:
        return None, "AUTHORIZATION_MALFORMED"
    payload = loaded.get("payload")
    signature = loaded.get("signature")
    if type(payload) is not dict or type(signature) is not str or signature == "":
        return None, "AUTHORIZATION_MALFORMED"
    schema = _optional_code(payload_schema_problem(payload))
    if schema is not None:
        return None, schema
    return loaded, None


def approach_b_signature_problem(
    text: str | None,
    *,
    modulus: int | None,
    exponent: int,
    identity: tuple[str, str] | None,
    windows_identity: str,
    now: datetime,
    fixture_label: str | None = None,
) -> str | None:
    """Verify an Approach B document. A disposable fixture is not production authority."""
    loaded, problem = _load_document(text)
    if problem is not None or loaded is None:
        return problem
    if fixture_label is not None and fixture_label != DISPOSABLE_TEST_FIXTURE:
        return "FIXTURE_LABEL_REJECTED"
    if fixture_label is None and modulus != PRODUCTION_TRUST_ANCHOR_MODULUS:
        return "TRUST_ANCHOR_REJECTED"
    anchor = trust_anchor_problem(modulus, exponent)
    if anchor is not None or modulus is None:
        return "TRUST_ANCHOR_ABSENT"
    payload = loaded["payload"]
    signature_text = loaded["signature"]
    if type(payload) is not dict or type(signature_text) is not str:
        return "AUTHORIZATION_MALFORMED"
    try:
        signature = base64.b64decode(signature_text, validate=True)
    except (ValueError, TypeError):
        return "SIGNATURE_REJECTED"
    if not verify_pkcs1_sha256(canonical_payload(payload), signature, modulus, exponent):
        return "SIGNATURE_REJECTED"
    fingerprint = payload.get("public_key_fingerprint")
    if fingerprint != trust_anchor_fingerprint(modulus, exponent):
        return "FINGERPRINT_MISMATCH"
    if identity is None:
        return "SOURCE_MISMATCH"
    if payload.get("git_commit") != identity[0] or payload.get("git_tree") != identity[1]:
        return "SOURCE_MISMATCH"
    if type(windows_identity) is not str or windows_identity == "":
        return "WINDOWS_IDENTITY_UNAVAILABLE"
    if payload.get("windows_identity") != windows_identity:
        return "WINDOWS_IDENTITY_REJECTED"
    if payload.get("policy") != APPROACH_B_POLICY:
        return "POLICY_REJECTED"
    if payload.get("decision") != APPROACH_B_EXECUTION:
        return "DECISION_REJECTED"
    issued = _parse_stamp(payload.get("issued_at"))
    not_before = _parse_stamp(payload.get("not_before"))
    expires = _parse_stamp(payload.get("expires_at"))
    if issued is None or not_before is None or expires is None:
        return "TIMESTAMP_REJECTED"
    if now < not_before or now > expires or issued > expires:
        return "TIMESTAMP_REJECTED"
    return None


def _parse_stamp(value: object) -> datetime | None:
    if type(value) is not str or not value.endswith("Z"):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(UTC)


def source_binding_problem(
    root: Path,
    *,
    observed_commit: str,
    observed_tree: str,
    expected_commit: str,
    expected_tree: str,
    claimed_migration_hashes: Mapping[str, str] | None = None,
) -> str | None:
    if observed_commit != expected_commit or observed_tree != expected_tree:
        return "SOURCE_MISMATCH"
    if len(observed_commit) != 40 or len(observed_tree) != 40:
        return "SOURCE_MISMATCH"
    return _optional_code(migration_hash_problem(root, claimed_migration_hashes))


def campaign_file_problem(path: Path | None, campaign_id: str) -> str | None:
    if path is None:
        return "CAMPAIGN_STATE_ABSENT"
    if not path.exists():
        return _optional_code(campaign_replay_problem(None, campaign_id))
    return _optional_code(campaign_replay_problem(path.read_text(encoding="utf-8"), campaign_id))


def claim_one_shot(path: Path, campaign_id: str) -> str:
    problem = campaign_file_problem(path, campaign_id)
    if problem is not None:
        return problem
    status = advance_campaign("NOT_STARTED", "start")
    path.write_text(
        f"campaign_id={campaign_id}\nstatus={status}\n",
        encoding="utf-8",
        newline="\n",
    )
    return _required_code(status)


def reconcile_without_retry(
    *,
    started: bool,
    commit_acknowledged: bool,
    transaction_failed: bool,
) -> str | None:
    if transaction_failed:
        return "FAILED_RECONCILIATION_REQUIRED"
    return _optional_code(ambiguous_commit_problem(commit_acknowledged, started))


def machine_result(
    *,
    outcome: str,
    phase: str,
    git_commit: str,
    git_tree: str,
    campaign_status: str,
) -> dict[str, object]:
    return {
        "package_version": PACKAGE_VERSION,
        "outcome": outcome,
        "phase": phase,
        "git_commit": git_commit,
        "git_tree": git_tree,
        "campaign_status": campaign_status,
        "database_connected": False,
        "migration_executed": False,
        "privileges_changed": False,
        "service_restored": True,
    }


def operator_entry(
    *,
    root: Path,
    authorization_text: str | None,
    observed_commit: str,
    observed_tree: str,
    expected_commit: str,
    expected_tree: str,
    windows_identity: str,
    campaign_path: Path | None,
    campaign_id: str,
    environ: Mapping[str, str],
    dedicated_status: str,
    dedicated_start: str,
    protected_status: str,
    protected_start: str,
    credential_source: str,
    credential_attempts: int,
    now: datetime,
    connect_allowed: bool | None = None,
    schema_create_allowed: bool | None = None,
    application_create_allowed: bool = False,
    test_database_connect_allowed: bool = False,
    dedicated_after_status: str | None = None,
    dedicated_after_start: str | None = None,
    protected_after_status: str | None = None,
    protected_after_start: str | None = None,
) -> dict[str, object]:
    """Single attended entry. This campaign never opens PostgreSQL."""
    phase = "PHASE_A"
    outcome = _optional_code(standing_gate_problem())
    if outcome is None:
        outcome = _optional_code(environment_override_problem(environ))
    actual = source_identity()
    if outcome is None and actual is None:
        outcome = "SOURCE_NOT_IMMUTABLE"
    if outcome is None and actual is not None:
        if (observed_commit, observed_tree) != actual or (expected_commit, expected_tree) != actual:
            outcome = "SOURCE_MISMATCH"
    if outcome is None:
        outcome = source_binding_problem(
            root,
            observed_commit=observed_commit,
            observed_tree=observed_tree,
            expected_commit=expected_commit,
            expected_tree=expected_tree,
            claimed_migration_hashes=ACCEPTED_MIGRATION_SHA256,
        )
    if outcome is None:
        outcome = approach_b_signature_problem(
            authorization_text,
            modulus=PRODUCTION_TRUST_ANCHOR_MODULUS,
            exponent=TRUST_ANCHOR_EXPONENT,
            identity=(expected_commit, expected_tree),
            windows_identity=windows_identity,
            now=now,
        )
    if outcome is None:
        outcome = campaign_file_problem(campaign_path, campaign_id)
    if outcome is None:
        outcome = _optional_code(service_isolation_problem(
            dedicated_name=DEDICATED_SERVICE,
            dedicated_status=dedicated_status,
            dedicated_start=dedicated_start,
            protected_name=PROTECTED_SERVICE,
            protected_status=protected_status,
            protected_start=protected_start,
            phase="before",
        ))
    if outcome is None:
        outcome = _optional_code(
            credential_collection_problem(
                source=credential_source,
                attempts_used=credential_attempts,
            )
        )
    if outcome is None:
        phase = "PHASE_B"
        if connect_allowed is not None or schema_create_allowed is not None:
            outcome = _optional_code(
                temporary_migrator_privilege_problem(
                    connect_allowed=connect_allowed is True,
                    schema_create_allowed=schema_create_allowed is True,
                )
            )
        if outcome is None and application_create_allowed:
            outcome = _optional_code(
                application_schema_create_problem(application_create_allowed)
            )
        if outcome is None and test_database_connect_allowed:
            outcome = _optional_code(
                application_test_database_denial_problem(test_database_connect_allowed)
            )
    if outcome is None:
        outcome = invoke_one_time_bootstrap()
    restored = restore_after_attempt(
        dedicated_status=dedicated_status
        if dedicated_after_status is None
        else dedicated_after_status,
        dedicated_start=dedicated_start if dedicated_after_start is None else dedicated_after_start,
        protected_status=protected_status
        if protected_after_status is None
        else protected_after_status,
        protected_start=protected_start if protected_after_start is None else protected_after_start,
    )
    if restored is not None and outcome in {
        "TRANSACTION_CLOSED",
        "FAILED_RECONCILIATION_REQUIRED",
        "TEMPORARY_PRIVILEGE_ABSENT",
        "REVISION_MISMATCH",
    }:
        outcome = restored
    closed = outcome == "TRANSACTION_CLOSED"
    result = machine_result(
        outcome=outcome,
        phase=phase,
        git_commit=observed_commit,
        git_tree=observed_tree,
        campaign_status="COMMITTED_VERIFIED" if closed else "NOT_STARTED",
    )
    result["database_connected"] = closed
    result["migration_executed"] = closed
    result["privileges_changed"] = closed
    result["service_restored"] = restored is None
    return result


def restore_after_attempt(
    *,
    dedicated_status: str,
    dedicated_start: str,
    protected_status: str,
    protected_start: str,
) -> str | None:
    """This campaign does not start services. Restore checks stay fail-closed."""
    return _optional_code(
        service_isolation_problem(
            dedicated_name=DEDICATED_SERVICE,
            dedicated_status=dedicated_status,
            dedicated_start=dedicated_start,
            protected_name=PROTECTED_SERVICE,
            protected_status=protected_status,
            protected_start=protected_start,
            phase="after",
        )
    )


def write_machine_result(path: Path, result: Mapping[str, object]) -> None:
    if set(result) != set(RESULT_KEYS):
        raise ValueError("RESULT_MALFORMED")
    path.write_text(json.dumps(dict(result), indent=2, sort_keys=True) + "\n", encoding="utf-8")


def post_execution_verification_problem(
    *,
    revision: str | None,
    tables: frozenset[str],
    grants: Mapping[str, Mapping[str, bool]],
    unrelated_before: frozenset[str],
    unrelated_after: frozenset[str],
    observed_grants_complete: bool,
) -> str | None:
    if not observed_grants_complete:
        return _optional_code(observed_application_grant_problem(grants)) or "PRIVILEGE_ABSENT"
    return _optional_code(post_migration_problem(
        revision=revision,
        tables=tables,
        grants=grants,
        unrelated_before=unrelated_before,
        unrelated_after=unrelated_after,
    ))


def incomplete_chain_problem(revisions: tuple[str, ...]) -> str | None:
    expected = (
        "0001_offline_foundation",
        "0002_canonical_order_intents",
        "0003_durable_dry_run_observation",
        HEAD,
    )
    if revisions != expected:
        return "CHAIN_INCOMPLETE"
    return None


def target_url_problem(raw: str) -> str | None:
    return _optional_code(target_problem(raw))


def identity_manifest(root: Path) -> dict[str, str]:
    manifest = source_identity_manifest(root)
    return {str(key): str(value) for key, value in manifest.items()}


def observe_windows_service(name: str) -> tuple[str, str] | None:
    """Read service status. This helper never starts or stops a service."""
    try:
        query = subprocess.check_output(
            ["sc.exe", "query", name],
            text=True,
            stderr=subprocess.STDOUT,
        )
        config = subprocess.check_output(
            ["sc.exe", "qc", name],
            text=True,
            stderr=subprocess.STDOUT,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    if "RUNNING" in query:
        status = "Running"
    elif "STOPPED" in query:
        status = "Stopped"
    else:
        return None
    if "AUTO_START" in config:
        start = "Automatic"
    elif "DEMAND_START" in config:
        start = "Manual"
    else:
        return None
    return status, start


def main() -> int:
    """Attended CLI. It observes services and stays fail-closed without a pin."""
    from migrations_dev.env import current_windows_identity
    from migrations_dev.plan import APPROACH_B_CAMPAIGN_STATE_PATH

    identity = source_identity()
    commit = "" if identity is None else identity[0]
    tree = "" if identity is None else identity[1]
    dedicated = observe_windows_service(DEDICATED_SERVICE) or ("", "")
    protected = observe_windows_service(PROTECTED_SERVICE) or ("", "")
    authorization_text: str | None = None
    manifest = os.environ.get("SWINGTRADE_DEV_SCHEMA_ONE_TIME_AUTHORIZATION")
    if manifest:
        try:
            authorization_text = Path(manifest).read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            authorization_text = ""
    campaign = Path(APPROACH_B_CAMPAIGN_STATE_PATH) if APPROACH_B_CAMPAIGN_STATE_PATH else None
    result = operator_entry(
        root=Path(__file__).resolve().parents[2],
        authorization_text=authorization_text,
        observed_commit=commit,
        observed_tree=tree,
        expected_commit=commit,
        expected_tree=tree,
        windows_identity=current_windows_identity(),
        campaign_path=campaign,
        campaign_id="LANE4ONEBOOT",
        environ=os.environ,
        dedicated_status=dedicated[0],
        dedicated_start=dedicated[1],
        protected_status=protected[0],
        protected_start=protected[1],
        credential_source="attended_getpass",
        credential_attempts=0,
        now=datetime.now(UTC),
    )
    dedicated_after = observe_windows_service(DEDICATED_SERVICE) or ("", "")
    protected_after = observe_windows_service(PROTECTED_SERVICE) or ("", "")
    restored = restore_after_attempt(
        dedicated_status=dedicated_after[0],
        dedicated_start=dedicated_after[1],
        protected_status=protected_after[0],
        protected_start=protected_after[1],
    )
    if restored is not None:
        result["outcome"] = restored
        result["service_restored"] = False
    print(json.dumps(result, sort_keys=True))
    return 0 if result["outcome"] == "TRANSACTION_CLOSED" else 2


if __name__ == "__main__":
    raise SystemExit(main())
