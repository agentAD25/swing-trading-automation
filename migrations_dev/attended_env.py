"""Attended development bootstrap. Importing this module does not connect."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from migrations_dev.attended_diagnostics import classify_exception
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
    read_application_create,
    read_application_grants,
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
    REQUIRED_SYSTEM_IDENTIFIER,
    DevSchemaRejected,
    application_schema_create_problem,
    application_test_database_denial_problem,
    inventory_problems,
    post_migration_problem,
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
    owned = begin_owned(connection)
    unrelated_before: frozenset[str] = frozenset()
    try:
        verify_identity(connection)
        connect_allowed, create_allowed = read_temporary_privileges(connection)
        privilege = temporary_migrator_privilege_problem(
            connect_allowed=connect_allowed,
            schema_create_allowed=create_allowed,
        )
        if privilege is not None:
            raise DevSchemaRejected(privilege)
        inventory = read_inventory(connection)
        problems = inventory_problems(inventory)
        if problems:
            raise DevSchemaRejected(problems[0])
        unrelated_before = inventory.tables
        if grant_contract_problem(GRANT_SQL) is not None:
            raise DevSchemaRejected("PRIVILEGE_REJECTED")
        if callable(upgrade):
            upgrade(connection)
        elif fixture_label is None:
            from migrations_dev.env import _run_alembic_upgrade

            _run_alembic_upgrade(connection)
        apply_grants(connection)
        try:
            commit_owned(owned)
        except DevSchemaRejected:
            raise
        except Exception as exc:
            raise DevSchemaRejected("FAILED_RECONCILIATION_REQUIRED") from exc
    except Exception:
        rollback_owned(owned)
        raise
    finally:
        close_attended_connection(connection)
    try:
        verify_identity(fresh_connection)
        inventory = read_inventory(fresh_connection)
        grants = read_application_grants(fresh_connection)
        create_problem = application_schema_create_problem(
            read_application_create(fresh_connection)
        )
        if create_problem is not None:
            return create_problem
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
            return problem
        if fixture_label is None:
            verify_fresh_schema(
                fresh_connection,
                unrelated_before=unrelated_before,
                unrelated_after=unrelated_after,
            )
    finally:
        close_attended_connection(fresh_connection)
    if inventory.revision != HEAD:
        return "REVISION_MISMATCH"
    identity = identity_problem(
        host="127.0.0.1",
        port=5433,
        database="swingtrade_receipt_dev",
        role="swingtrade_migrator",
        system_identifier=REQUIRED_SYSTEM_IDENTIFIER,
    )
    if identity is not None:
        return identity
    return "TRANSACTION_CLOSED"
