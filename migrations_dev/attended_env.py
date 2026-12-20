"""Attended development bootstrap. Importing this module does not connect."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from migrations_dev.attended_diagnostics import (
    classify_exception,
    diagnostic_for,
    exception_snapshot,
)
from migrations_dev.attended_plan import (
    BOOTSTRAP_CAMPAIGN_ID,
    BOOTSTRAP_EVIDENCE_PATH,
    BOOTSTRAP_STATE_PATH,
    REDUCED_ASSURANCE,
    attendance_problem,
    campaign_status_problem,
    fixture_authorization_problem,
    grant_contract_problem,
    identity_problem,
    invocation_authorization_problem,
    service_problem,
    source_problem,
    standing_deny_problem,
    target_problem,
)
from migrations_dev.env import (
    apply_grants,
    begin_owned,
    close_connection,
    commit_owned,
    current_windows_identity,
    pin_public_search_path,
    read_application_create,
    read_application_grants,
    read_application_usage,
    read_inventory,
    read_temporary_privileges,
    read_test_database_connect,
    rollback_owned,
    source_identity,
    verify_fresh_schema,
    verify_identity,
)
from migrations_dev.plan import (
    GRANT_SQL,
    HEAD,
    DevSchemaRejected,
    application_schema_create_problem,
    application_schema_usage_problem,
    application_test_database_denial_problem,
    inventory_problems,
    post_migration_problem,
    required_runtime_identifier,
    required_runtime_port,
    temporary_migrator_privilege_problem,
)

CURSOR_ENV = (
    "CURSOR_AGENT",
    "CURSOR_SESSION",
    "CURSOR_TRACE_ID",
    "CURSOR_WORKSPACE",
    "COMPOSER_SESSION_ID",
)
SECRET_ENV = ("PGPASSWORD", "SWINGTRADE_DEV_POSTGRES_PASSWORD")


def cursor_environment() -> bool:
    return any(os.environ.get(name) for name in CURSOR_ENV)


def secret_environment_problem() -> str | None:
    if any(os.environ.get(name) for name in SECRET_ENV):
        return "SECRET_ENVIRONMENT_REJECTED"
    return None


def dirty_source(root: Path) -> bool:
    try:
        dirty = subprocess.check_output(
            ["git", "-C", str(root), "status", "--porcelain"],
            text=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return True
    return dirty.strip() != ""


def read_bootstrap_state(path: Path) -> str | None:
    if not path.is_file():
        return None
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None


def write_bootstrap_state(path: Path, status: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"campaign_id={BOOTSTRAP_CAMPAIGN_ID}\nstatus={status}\n",
        encoding="utf-8",
        newline="\n",
    )


def close_attended_connection(connection: object | None) -> None:
    if connection is None:
        return
    close_connection(connection)
    engine = getattr(connection, "_attended_engine", None)
    dispose = getattr(engine, "dispose", None)
    if callable(dispose):
        dispose()


def release_read_transaction(connection: object) -> None:
    """End a SQLAlchemy 2.x autobegin read transaction without committing writes."""
    in_transaction = getattr(connection, "in_transaction", None)
    active = bool(in_transaction()) if callable(in_transaction) else False
    if not active:
        return
    rollback = getattr(connection, "rollback", None)
    if callable(rollback):
        rollback()


def _record_stage_failure(stage: str, exc: BaseException) -> None:
    exception_type, sqlstate = exception_snapshot(exc)
    classification = classify_exception(exc, stage=stage)
    if stage == "transaction_begin":
        classification = "TRANSACTION_BEGIN_FAILED"
    elif stage == "alembic_upgrade" and classification in {
        "INSPECTION_FAILED",
        "MIGRATION_FAILED",
    }:
        classification = "ALEMBIC_UPGRADE_FAILED"
    elif stage == "application_grants" and classification == "INSPECTION_FAILED":
        classification = "APPLICATION_GRANT_FAILED"
    elif stage == "post_commit_verification" and classification == "INSPECTION_FAILED":
        classification = "POST_COMMIT_VERIFICATION_FAILED"
    elif stage == "commit":
        classification = "FAILED_RECONCILIATION_REQUIRED"
    identity_verified = "unknown"
    inventory_completed = "unknown"
    if stage in {
        "privilege_inspection",
        "schema_inventory",
        "alembic_upgrade",
        "application_grants",
        "commit",
        "post_commit_verification",
    }:
        identity_verified = "true"
    if stage in {
        "alembic_upgrade",
        "application_grants",
        "commit",
        "post_commit_verification",
    }:
        inventory_completed = "true"
    diagnostic_for(
        stage=stage,
        classification=classification,
        identity_verified=identity_verified,
        inventory_completed=inventory_completed,
        sqlstate=sqlstate,
        exception_type=exception_type,
    )


def write_evidence(path: Path, record: dict[str, object]) -> str | None:
    text = json.dumps(record, sort_keys=True, separators=(",", ":"))
    lowered = text.lower()
    if "://" in text or "password" in lowered:
        return "REDACTED_DIAGNOSTIC"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(text + "\n")
    return None


def initialize_attended_deployment(
    *,
    state_path: Path | None = None,
    evidence_path: Path | None = None,
) -> str | None:
    campaign = Path(BOOTSTRAP_STATE_PATH) if state_path is None else state_path
    evidence = Path(BOOTSTRAP_EVIDENCE_PATH) if evidence_path is None else evidence_path
    if campaign.exists() or evidence.exists():
        return "CAMPAIGN_STATE_REJECTED"
    try:
        campaign.parent.mkdir(parents=True, exist_ok=True)
        write_bootstrap_state(campaign, "NOT_STARTED")
        evidence.write_text("", encoding="utf-8", newline="\n")
    except OSError:
        return "CAMPAIGN_STATE_REJECTED"
    return None


def invoke_attended_bootstrap(
    *,
    root: Path,
    expected_commit: str,
    expected_tree: str,
    target_url: str,
    attended: bool,
    tty: bool,
    connect_allowed: bool,
    schema_create_allowed: bool,
    dedicated_status: str,
    dedicated_start: str,
    protected_status: str,
    protected_start: str,
    invocation_authorized: bool = False,
    bootstrap_authorized: bool = False,
    privilege_authorized: bool = False,
    fixture_label: str | None = None,
    connection: object | None = None,
    fresh_connection: object | None = None,
    state_path: Path | None = None,
    evidence_path: Path | None = None,
    observed_commit: str | None = None,
    observed_tree: str | None = None,
    dirty: bool | None = None,
    campaign_claimed: bool = False,
    upgrade: object | None = None,
    defer_success_publication: bool = False,
) -> str:
    standing = standing_deny_problem()
    if standing is not None:
        return standing
    secret = secret_environment_problem()
    if secret is not None and fixture_label is None:
        return secret
    identity = source_identity()
    if identity is None:
        return "SOURCE_NOT_IMMUTABLE"
    commit = identity[0] if observed_commit is None or fixture_label is None else observed_commit
    tree = identity[1] if observed_tree is None or fixture_label is None else observed_tree
    dirty_flag = dirty_source(root) if dirty is None or fixture_label is None else dirty
    source = source_problem(
        observed_commit=commit,
        observed_tree=tree,
        expected_commit=expected_commit,
        expected_tree=expected_tree,
        dirty=dirty_flag,
        root=root,
    )
    if source is not None:
        return source
    target = target_problem(target_url)
    if target is not None:
        return target
    attendance = attendance_problem(
        attended=attended,
        tty=tty,
        cursor_environment=cursor_environment() if fixture_label is None else False,
        fixture_label=fixture_label,
    )
    if attendance is not None:
        return attendance
    if fixture_label is None:
        refusal = invocation_authorization_problem(
            invocation_authorized=invocation_authorized,
        )
    else:
        refusal = fixture_authorization_problem(
            bootstrap_authorized=bootstrap_authorized,
            privilege_authorized=privilege_authorized,
        )
    if refusal is not None:
        return refusal
    privilege = temporary_migrator_privilege_problem(
        connect_allowed=connect_allowed,
        schema_create_allowed=schema_create_allowed,
    )
    if privilege is not None:
        return privilege
    service = service_problem(
        dedicated_status=dedicated_status,
        dedicated_start=dedicated_start,
        protected_status=protected_status,
        protected_start=protected_start,
        phase="during",
    )
    if service is not None:
        return service
    campaign = Path(BOOTSTRAP_STATE_PATH) if state_path is None else state_path
    current_state = read_bootstrap_state(campaign)
    if campaign_claimed:
        if current_state is None or "status=STARTED" not in current_state:
            return "CAMPAIGN_STATE_REJECTED"
    else:
        status = campaign_status_problem(current_state)
        if status is not None:
            return status
        write_bootstrap_state(campaign, "STARTED")
    try:
        outcome = _migrate(connection, fresh_connection, fixture_label, upgrade)
    except DevSchemaRejected as exc:
        write_bootstrap_state(campaign, "FAILED_RECONCILIATION_REQUIRED")
        return exc.code
    except Exception as exc:
        write_bootstrap_state(campaign, "FAILED_RECONCILIATION_REQUIRED")
        classified = classify_exception(exc, stage="migration")
        if classified == "INSPECTION_FAILED":
            return "MIGRATION_FAILED"
        return classified
    if outcome != "TRANSACTION_CLOSED":
        write_bootstrap_state(campaign, "FAILED_RECONCILIATION_REQUIRED")
        return outcome
    if defer_success_publication:
        return outcome
    write_bootstrap_state(campaign, "COMMITTED_VERIFIED")
    evidence = Path(BOOTSTRAP_EVIDENCE_PATH) if evidence_path is None else evidence_path
    written = write_evidence(
        evidence,
        {
            "campaign_id": BOOTSTRAP_CAMPAIGN_ID,
            "database_connected": fixture_label is None,
            "git_commit": expected_commit,
            "git_tree": expected_tree,
            "outcome": outcome,
            "reduced_assurance": REDUCED_ASSURANCE,
            "windows_identity": current_windows_identity(),
        },
    )
    if written is not None:
        return written
    restored = service_problem(
        dedicated_status="Stopped",
        dedicated_start="Manual",
        protected_status=protected_status,
        protected_start=protected_start,
        phase="after",
    )
    if restored is not None:
        return restored
    return outcome


def _migrate(
    connection: object | None,
    fresh_connection: object | None,
    fixture_label: str | None,
    upgrade: object | None = None,
) -> str:
    if connection is None or fresh_connection is None:
        if fixture_label is None:
            return "DATABASE_CONNECTION_NOT_AUTHORIZED"
        return "CONNECTION_REQUIRED"
    unrelated_before: frozenset[str] = frozenset()
    owned = None
    try:
        release_read_transaction(connection)
        try:
            owned = begin_owned(connection)
        except Exception as exc:
            _record_stage_failure("transaction_begin", exc)
            raise DevSchemaRejected("TRANSACTION_BEGIN_FAILED") from exc
        try:
            pin_public_search_path(connection)
        except DevSchemaRejected:
            raise
        except Exception as exc:
            _record_stage_failure("identity_verification", exc)
            classified = classify_exception(exc, stage="identity_verification")
            raise DevSchemaRejected(classified) from exc
        try:
            verify_identity(connection)
        except DevSchemaRejected:
            raise
        except Exception as exc:
            _record_stage_failure("identity_verification", exc)
            raise DevSchemaRejected(classify_exception(exc, stage="identity_verification")) from exc
        try:
            connect_allowed, usage_allowed, create_allowed = read_temporary_privileges(
                connection
            )
        except DevSchemaRejected:
            raise
        except Exception as exc:
            _record_stage_failure("privilege_inspection", exc)
            raise DevSchemaRejected("PRIVILEGE_INSPECTION_FAILED") from exc
        privilege = temporary_migrator_privilege_problem(
            connect_allowed=connect_allowed,
            schema_create_allowed=create_allowed,
            schema_usage_allowed=usage_allowed,
        )
        if privilege is not None:
            raise DevSchemaRejected(privilege)
        try:
            inventory = read_inventory(connection)
        except DevSchemaRejected:
            raise
        except Exception as exc:
            _record_stage_failure("schema_inventory", exc)
            raise DevSchemaRejected("INVENTORY_QUERY_FAILED") from exc
        problems = inventory_problems(inventory)
        if problems:
            raise DevSchemaRejected(problems[0])
        unrelated_before = inventory.tables
        if grant_contract_problem(GRANT_SQL) is not None:
            raise DevSchemaRejected("PRIVILEGE_REJECTED")
        try:
            if callable(upgrade):
                upgrade(connection)
            elif fixture_label is None:
                from migrations_dev.env import _run_alembic_upgrade

                _run_alembic_upgrade(connection)
        except DevSchemaRejected:
            raise
        except Exception as exc:
            _record_stage_failure("alembic_upgrade", exc)
            classified = classify_exception(exc, stage="alembic_upgrade")
            if classified in {"INSPECTION_FAILED", "MIGRATION_FAILED"}:
                classified = "ALEMBIC_UPGRADE_FAILED"
            raise DevSchemaRejected(classified) from exc
        try:
            apply_grants(connection)
        except DevSchemaRejected:
            raise
        except Exception as exc:
            _record_stage_failure("application_grants", exc)
            raise DevSchemaRejected("APPLICATION_GRANT_FAILED") from exc
        try:
            commit_owned(owned)
        except DevSchemaRejected:
            raise
        except Exception as exc:
            _record_stage_failure("commit", exc)
            raise DevSchemaRejected("FAILED_RECONCILIATION_REQUIRED") from exc
    except Exception:
        if owned is not None:
            rollback_owned(owned)
        raise
    finally:
        close_attended_connection(connection)
    try:
        release_read_transaction(fresh_connection)
        verify_identity(fresh_connection)
        inventory = read_inventory(fresh_connection)
        grants = read_application_grants(fresh_connection)
        create_problem = application_schema_create_problem(
            read_application_create(fresh_connection)
        )
        if create_problem is not None:
            return create_problem
        usage_problem = application_schema_usage_problem(
            read_application_usage(fresh_connection)
        )
        if usage_problem is not None:
            diagnostic_for(
                stage="post_commit_verification",
                classification=usage_problem,
                postgresql_authentication="true",
                identity_verified="true",
                inventory_completed="true",
            )
            return usage_problem
        denial = application_test_database_denial_problem(
            read_test_database_connect(fresh_connection)
        )
        if denial is not None:
            return denial
        expected = {
            "alembic_version",
            "domain_events",
            "idempotency_records",
            "order_intents",
            "outbox_items",
            "instruction_receipts",
        }
        unrelated_after = inventory.tables - expected
        problem = post_migration_problem(
            revision=inventory.revision,
            tables=inventory.tables,
            grants=grants,
            unrelated_before=unrelated_before,
            unrelated_after=unrelated_after,
        )
        if problem is not None:
            diagnostic_for(
                stage="post_commit_verification",
                classification=problem,
                postgresql_authentication="true",
                identity_verified="true",
                inventory_completed="true",
            )
            return problem
        if fixture_label is None:
            verify_fresh_schema(
                fresh_connection,
                unrelated_before=unrelated_before,
                unrelated_after=unrelated_after,
            )
    except DevSchemaRejected:
        raise
    except Exception as exc:
        _record_stage_failure("post_commit_verification", exc)
        raise DevSchemaRejected("POST_COMMIT_VERIFICATION_FAILED") from exc
    finally:
        close_attended_connection(fresh_connection)
    if inventory.revision != HEAD:
        return "REVISION_MISMATCH"
    identity = identity_problem(
        host="127.0.0.1",
        port=required_runtime_port(),
        database="swingtrade_receipt_dev",
        role="swingtrade_migrator",
        system_identifier=required_runtime_identifier(),
    )
    if identity is not None:
        return identity
    return "TRANSACTION_CLOSED"
