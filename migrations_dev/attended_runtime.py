"""Production attended-bootstrap wiring. Importing this module does not connect."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path

from migrations_dev.attended_diagnostics import (
    classify_exception,
    diagnostic_for,
    last_diagnostic,
)
from migrations_dev.attended_env import (
    close_attended_connection,
    dirty_source,
    invoke_attended_bootstrap,
    read_bootstrap_state,
    release_read_transaction,
    write_bootstrap_state,
    write_evidence,
)
from migrations_dev.attended_plan import (
    ADMINISTRATIVE_ACTOR,
    BOOTSTRAP_CAMPAIGN_ID,
    BOOTSTRAP_EVIDENCE_PATH,
    BOOTSTRAP_STATE_PATH,
    DEDICATED_SERVICE,
    INVOCATION_AUTHORIZATION,
    PROTECTED_SERVICE,
    REDUCED_ASSURANCE,
    campaign_status_problem,
    invocation_authorization_problem,
    standing_deny_problem,
    windows_identity_problem,
)
from migrations_dev.env import (
    _run_alembic_upgrade,
    current_windows_identity,
    pin_public_search_path,
    read_inventory,
    read_temporary_privileges,
    source_identity,
)
from migrations_dev.plan import (
    APPLICATION_ROLE,
    REQUIRED_DATABASE,
    REQUIRED_HOST,
    REQUIRED_ROLE,
    DevSchemaRejected,
    inventory_problems,
    migration_content_problem,
    required_runtime_identifier,
    required_runtime_port,
)

SUCCESS_OUTCOMES = frozenset(
    {
        "PREFLIGHT_DISPLAYED",
        "STATE_INITIALIZED",
        "TRANSACTION_CLOSED",
        "TEST_CAMPAIGN_ACTIVATED",
        "PASSED",
        "SOURCE_UPDATED",
        "STATUS_DISPLAYED",
        "TEST_SERVICE_READY",
        "RECONCILIATION_DISPLAYED",
        "CAMPAIGN_RECOVERED",
        "ATTENDED_EXECUTION_COMPLETE",
        "SIT_COMPLETE",
        "CERTIFICATION_COMPLETE",
        "ATOMIC_WRITER_ACCEPTANCE_COMPLETE",
        "SCHEMA_REPAIRED",
    }
)
GRANT_CONNECT_SQL = "GRANT CONNECT ON DATABASE swingtrade_receipt_dev TO swingtrade_migrator"
GRANT_USAGE_SQL = "GRANT USAGE ON SCHEMA public TO swingtrade_migrator"
GRANT_CREATE_SQL = "GRANT CREATE ON SCHEMA public TO swingtrade_migrator"
GRANT_APP_USAGE_SQL = "GRANT USAGE ON SCHEMA public TO swingtrade_app"
REVOKE_CREATE_SQL = "REVOKE CREATE ON SCHEMA public FROM swingtrade_migrator"
REVOKE_USAGE_SQL = "REVOKE USAGE ON SCHEMA public FROM swingtrade_migrator"
REVOKE_CONNECT_SQL = "REVOKE CONNECT ON DATABASE swingtrade_receipt_dev FROM swingtrade_migrator"
ADMIN_IDENTITY_SQL = (
    "SELECT current_user, current_database(), inet_server_addr()::text, inet_server_port()"
)
PRIVILEGE_SQL = (
    "SELECT has_function_privilege(current_user, "
    "'pg_catalog.pg_control_system()', 'EXECUTE')"
)
IDENTIFIER_SQL = "SELECT system_identifier FROM pg_control_system()"
APP_IDENTITY_SQL = ADMIN_IDENTITY_SQL

ConnectionFactory = Callable[[str, str], object]
ServiceQuery = Callable[[str], tuple[str, str]]
ServiceMutator = Callable[[str], None]


def outcome_class(outcome: str) -> str:
    mapping = {
        "SOURCE_DIRTY": "source_failure",
        "SOURCE_MISMATCH": "source_failure",
        "SOURCE_NOT_IMMUTABLE": "source_failure",
        "MIGRATION_CONTENT_MISMATCH": "source_failure",
        "TEST_HASH_MISMATCH": "source_failure",
        "AUTHORIZATION_MISSING": "refusal",
        "UNCERTAIN_ATTEMPT_REPLAY_REJECTED": "test_campaign_refusal",
        "CREDENTIAL_MISSING": "credential_failure",
        "CREDENTIAL_UNUSED": "credential_failure",
        "CREDENTIAL_REJECTED": "credential_failure",
        "AUTHENTICATION_FAILED": "credential_failure",
        "ROLE_MISSING": "credential_failure",
        "SECRET_ENVIRONMENT_REJECTED": "credential_failure",
        "DATABASE_REJECTED": "target_failure",
        "wrong_port": "target_failure",
        "PORT_5432_REJECTED": "target_failure",
        "SYSTEM_IDENTIFIER_REJECTED": "target_failure",
        "SYSTEM_IDENTIFIER_UNAVAILABLE": "target_failure",
        "HOST_REJECTED": "target_failure",
        "identity_check_failed": "target_failure",
        "DATABASE_OFFLINE": "target_failure",
        "DATABASE_CONNECTION_FAILED": "target_failure",
        "INVENTORY_QUERY_FAILED": "schema_failure",
        "PRIVILEGE_INSPECTION_FAILED": "privilege_failure",
        "INSPECTION_FAILED": "refusal",
        "MIGRATION_FAILED": "schema_failure",
        "TEMPORARY_PRIVILEGE_ABSENT": "privilege_failure",
        "PRIVILEGE_SETUP_FAILED": "privilege_failure",
        "PRIVILEGE_CLEANUP_FAILED": "privilege_failure",
        "PRIVILEGE_REJECTED": "privilege_failure",
        "PRIVILEGE_EXCESS": "privilege_failure",
        "PRIVILEGE_ABSENT": "privilege_failure",
        "VERSION_SELECT_ABSENT": "privilege_failure",
        "APP_USAGE_ABSENT": "privilege_failure",
        "SCHEMA_COMPLETE_VERIFIED": "refusal",
        "REVISION_MISMATCH": "schema_failure",
        "UNEXPECTED_OBJECTS": "schema_failure",
        "SCHEMA_NOT_SELECTED": "schema_failure",
        "SCHEMA_ALREADY_PRESENT": "schema_failure",
        "TRANSACTION_BEGIN_FAILED": "schema_failure",
        "ALEMBIC_UPGRADE_FAILED": "schema_failure",
        "APPLICATION_GRANT_FAILED": "privilege_failure",
        "POST_COMMIT_VERIFICATION_FAILED": "schema_failure",
        "FAILED_RECONCILIATION_REQUIRED": "commit_uncertainty",
        "SERVICE_START_FAILED": "service_restoration_failure",
        "SERVICE_RESTORATION_FAILED": "service_restoration_failure",
        "PROTECTED_SERVICE_MODIFIED": "service_restoration_failure",
        "DEDICATED_SERVICE_STATE_REJECTED": "service_restoration_failure",
        "TEST_CAMPAIGN_EXPIRED": "test_campaign_refusal",
        "TEST_RUN_LIMIT_REJECTED": "test_campaign_refusal",
        "UNAUTHORIZED_TEST_MODULE": "test_campaign_refusal",
        "BOOTSTRAP_NOT_VERIFIED": "test_campaign_refusal",
        "NOT_RUN": "test_campaign_refusal",
        "FAILED": "test_assertion_failure",
        "TEST_INVOCATION_TIMEOUT": "test_assertion_failure",
        "TEST_INVOCATION_INTERRUPTED": "test_assertion_failure",
    }
    if outcome in SUCCESS_OUTCOMES:
        return "success"
    return mapping.get(outcome, "refusal")


def exit_code_for(outcome: str) -> int:
    if outcome in SUCCESS_OUTCOMES:
        return 0
    if outcome == "FAILED_RECONCILIATION_REQUIRED":
        return 3
    if outcome in {"SERVICE_RESTORATION_FAILED", "SERVICE_START_FAILED"}:
        return 4
    if outcome == "NOT_RUN":
        return 5
    return 2


def credential_problem(admin_password: str, migrator_password: str) -> str | None:
    if admin_password == "" or migrator_password == "":
        return "CREDENTIAL_MISSING"
    if admin_password == migrator_password:
        return "CREDENTIAL_REJECTED"
    return None


def sanitize_exception(exc: BaseException, *, stage: str = "bootstrap") -> str:
    return classify_exception(exc, stage=stage)


class WindowsServiceBoundary:
    """Isolated Windows service command boundary. Protected service is never mutated."""

    def query(self, name: str) -> tuple[str, str]:
        if name not in {DEDICATED_SERVICE, PROTECTED_SERVICE}:
            return "Unknown", "Unknown"
        completed = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                (
                    f"$s = Get-Service -Name '{name}'; "
                    f"$c = Get-CimInstance Win32_Service -Filter \"Name='{name}'\"; "
                    "$s.Status.ToString() + ' ' + $c.StartMode"
                ),
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        parts = completed.stdout.strip().split()
        if len(parts) != 2:
            return "Unknown", "Unknown"
        start = "Automatic" if parts[1] == "Auto" else parts[1]
        if start == "Demand":
            start = "Manual"
        return parts[0], start

    def start_dedicated(self) -> None:
        subprocess.run(
            ["powershell", "-NoProfile", "-Command", f"Start-Service -Name '{DEDICATED_SERVICE}'"],
            check=False,
            capture_output=True,
            text=True,
        )

    def stop_dedicated(self) -> None:
        subprocess.run(
            ["powershell", "-NoProfile", "-Command", f"Stop-Service -Name '{DEDICATED_SERVICE}'"],
            check=False,
            capture_output=True,
            text=True,
        )
        subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                f"Set-Service -Name '{DEDICATED_SERVICE}' -StartupType Manual",
            ],
            check=False,
            capture_output=True,
            text=True,
        )


def open_role_connection(role: str, password: str) -> object:
    """Open one exact-target connection. The password is not logged."""
    if role not in {ADMINISTRATIVE_ACTOR, REQUIRED_ROLE, APPLICATION_ROLE}:
        raise DevSchemaRejected("EXECUTOR_REJECTED")
    if password == "":
        raise DevSchemaRejected("CREDENTIAL_MISSING")
    from sqlalchemy import create_engine
    from sqlalchemy.engine import URL
    from sqlalchemy.pool import NullPool

    url = URL.create(
        "postgresql+psycopg",
        username=role,
        password=password,
        host=REQUIRED_HOST,
        port=required_runtime_port(),
        database=REQUIRED_DATABASE,
    )
    engine = create_engine(url, poolclass=NullPool, echo=False, hide_parameters=True)
    try:
        connection = engine.connect()
    except Exception:
        engine.dispose()
        raise
    connection._attended_engine = engine  # type: ignore[attr-defined]
    return connection


def open_classified_connection(
    factory: ConnectionFactory,
    role: str,
    password: str,
    *,
    stage: str,
) -> object:
    try:
        return factory(role, password)
    except DevSchemaRejected:
        raise
    except Exception as exc:
        raise DevSchemaRejected(classify_exception(exc, stage=stage)) from exc


def close_role_connection(connection: object | None) -> None:
    close_attended_connection(connection)


def _one(connection: object, sql: str) -> tuple[object, ...]:
    from sqlalchemy import text

    execute = getattr(connection, "execute", None)
    if not callable(execute):
        raise DevSchemaRejected("identity_check_failed")
    row = execute(text(sql)).one()
    if isinstance(row, tuple):
        return row
    return tuple(row)


def verify_role_identity(connection: object, role: str) -> None:
    user, database, address, server_port = _one(connection, ADMIN_IDENTITY_SQL)
    address_text = "" if address is None else str(address)
    if (
        user != role
        or database != REQUIRED_DATABASE
        or address_text not in {REQUIRED_HOST, f"{REQUIRED_HOST}/32"}
        or type(server_port) is not int
        or server_port != required_runtime_port()
    ):
        raise DevSchemaRejected("identity_check_failed")
    try:
        allowed = _one(connection, PRIVILEGE_SQL)
    except Exception as exc:
        raise DevSchemaRejected("SYSTEM_IDENTIFIER_UNAVAILABLE") from exc
    if len(allowed) != 1 or allowed[0] is not True:
        raise DevSchemaRejected("SYSTEM_IDENTIFIER_UNAVAILABLE")
    try:
        identifier = _one(connection, IDENTIFIER_SQL)
    except Exception as exc:
        raise DevSchemaRejected("SYSTEM_IDENTIFIER_UNAVAILABLE") from exc
    if len(identifier) != 1 or identifier[0] != required_runtime_identifier():
        raise DevSchemaRejected("SYSTEM_IDENTIFIER_REJECTED")


def _execute_sql(connection: object, statement: str) -> None:
    from sqlalchemy import text

    execute = getattr(connection, "execute", None)
    if not callable(execute):
        raise DevSchemaRejected("connection_failed")
    execute(text(statement))
    commit = getattr(connection, "commit", None)
    if callable(commit):
        commit()


def grant_temporary_migrator_privileges(connection: object) -> None:
    verify_role_identity(connection, ADMINISTRATIVE_ACTOR)
    release_read_transaction(connection)
    _execute_sql(connection, GRANT_CONNECT_SQL)
    _execute_sql(connection, GRANT_USAGE_SQL)
    _execute_sql(connection, GRANT_CREATE_SQL)
    _execute_sql(connection, GRANT_APP_USAGE_SQL)


def revoke_temporary_migrator_privileges(connection: object) -> None:
    verify_role_identity(connection, ADMINISTRATIVE_ACTOR)
    release_read_transaction(connection)
    _execute_sql(connection, REVOKE_CREATE_SQL)
    _execute_sql(connection, REVOKE_USAGE_SQL)
    _execute_sql(connection, REVOKE_CONNECT_SQL)


def attended_before_service_problem(
    dedicated_status: str,
    dedicated_start: str,
    protected_status: str,
    protected_start: str,
) -> str | None:
    if protected_status != "Running" or protected_start != "Automatic":
        return "PROTECTED_SERVICE_MODIFIED"
    if dedicated_start != "Manual":
        return "DEDICATED_SERVICE_STATE_REJECTED"
    if dedicated_status not in {"Stopped", "Running"}:
        return "DEDICATED_SERVICE_STATE_REJECTED"
    return None


def current_windows_sid() -> str:
    completed = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            "[System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    return completed.stdout.strip()


def observed_windows_identity_problem() -> str | None:
    return windows_identity_problem(
        account=current_windows_identity(),
        sid=current_windows_sid(),
    )


def restore_dedicated_service(boundary: WindowsServiceBoundary) -> str | None:
    try:
        boundary.stop_dedicated()
        dedicated_status, dedicated_start = boundary.query(DEDICATED_SERVICE)
        protected_status, protected_start = boundary.query(PROTECTED_SERVICE)
        if dedicated_status != "Stopped" or dedicated_start != "Manual":
            return "SERVICE_RESTORATION_FAILED"
        if protected_status != "Running" or protected_start != "Automatic":
            return "PROTECTED_SERVICE_MODIFIED"
    except Exception:
        return "SERVICE_RESTORATION_FAILED"
    return None


def inspect_failed_campaign(
    *,
    admin_password: str,
    services: WindowsServiceBoundary | None = None,
    connect: ConnectionFactory | None = None,
) -> str:
    if admin_password == "":
        diagnostic_for(stage="credential", classification="CREDENTIAL_MISSING")
        return "CREDENTIAL_MISSING"
    identity = observed_windows_identity_problem()
    if identity is not None:
        diagnostic_for(stage="windows_identity", classification=identity)
        return identity
    boundary = WindowsServiceBoundary() if services is None else services
    factory = open_role_connection if connect is None else connect
    dedicated_status, dedicated_start = boundary.query(DEDICATED_SERVICE)
    protected_status, protected_start = boundary.query(PROTECTED_SERVICE)
    before = attended_before_service_problem(
        dedicated_status,
        dedicated_start,
        protected_status,
        protected_start,
    )
    if before is not None:
        diagnostic_for(stage="service_precheck", classification=before)
        return before
    connection: object | None = None
    outcome = "INSPECTION_FAILED"
    stage = "service_start"
    authenticated = "false"
    identity_verified = "false"
    inventory_completed = "false"
    privileges_remain = "unknown"
    started_here = dedicated_status != "Running"
    try:
        if started_here:
            try:
                boundary.start_dedicated()
            except Exception as exc:
                outcome = classify_exception(exc, stage="service_start")
                raise DevSchemaRejected(outcome) from exc
        dedicated_status, dedicated_start = boundary.query(DEDICATED_SERVICE)
        if dedicated_status != "Running":
            outcome = "SERVICE_START_FAILED"
        else:
            stage = "admin_authentication"
            connection = open_classified_connection(
                factory,
                ADMINISTRATIVE_ACTOR,
                admin_password,
                stage=stage,
            )
            authenticated = "true"
            stage = "identity_verification"
            verify_role_identity(connection, ADMINISTRATIVE_ACTOR)
            identity_verified = "true"
            stage = "schema_inventory"
            try:
                inventory = read_inventory(connection)
                problems = inventory_problems(inventory)
            except DevSchemaRejected:
                raise
            except Exception as exc:
                raise DevSchemaRejected(
                    classify_exception(exc, stage="schema_inventory")
                ) from exc
            inventory_completed = "true"
            stage = "privilege_inspection"
            try:
                connect_allowed, usage_allowed, create_allowed = read_temporary_privileges(
                    connection
                )
            except DevSchemaRejected:
                raise
            except Exception as exc:
                raise DevSchemaRejected(
                    classify_exception(exc, stage="privilege_inspection")
                ) from exc
            privileges_remain = (
                "true" if connect_allowed or usage_allowed or create_allowed else "false"
            )
            if connect_allowed or usage_allowed or create_allowed:
                outcome = "TEMPORARY_PRIVILEGES_REMAIN"
            elif problems == ["SCHEMA_ALREADY_PRESENT"]:
                from migrations_dev.env import read_application_grants
                from migrations_dev.plan import committed_schema_grant_state

                grants = read_application_grants(connection)
                outcome = committed_schema_grant_state(grants)
                if outcome == "SCHEMA_COMPLETE_VERIFIED":
                    from migrations_dev.env import read_application_usage

                    if not read_application_usage(connection):
                        outcome = "APP_USAGE_ABSENT"
            elif problems:
                outcome = problems[0]
            else:
                outcome = "DATABASE_UNCHANGED"
    except DevSchemaRejected as exc:
        outcome = exc.code
    except Exception as exc:
        outcome = classify_exception(exc, stage=stage)
    finally:
        close_role_connection(connection)
        restoration = restore_dedicated_service(boundary)
        restoration_text = "true" if restoration is None else "false"
        if restoration is not None:
            outcome = restoration
        diagnostic_for(
            stage=stage if outcome != "DATABASE_UNCHANGED" else "inspection_complete",
            classification=outcome,
            postgresql_authentication=authenticated,
            identity_verified=identity_verified,
            inventory_completed=inventory_completed,
            temporary_privileges_remain=privileges_remain,
            service_restoration=restoration_text,
            campaign_state_changed="false",
            safe_to_resume=(
                "true"
                if outcome
                in {
                    "DATABASE_UNCHANGED",
                    "VERSION_SELECT_ABSENT",
                    "APP_USAGE_ABSENT",
                    "SCHEMA_COMPLETE_VERIFIED",
                }
                else None
            ),
        )
    return outcome


def repair_committed_schema(
    *,
    expected_commit: str,
    expected_tree: str,
    admin_password: str,
    migrator_password: str,
    inspection: str,
    services: WindowsServiceBoundary | None = None,
    connect: ConnectionFactory | None = None,
    state_path: Path | None = None,
    evidence_path: Path | None = None,
) -> str:
    """Finish a committed 0004 schema. This does not remigrate."""
    if inspection not in {
        "VERSION_SELECT_ABSENT",
        "APP_USAGE_ABSENT",
        "SCHEMA_COMPLETE_VERIFIED",
    }:
        return inspection
    campaign = Path(BOOTSTRAP_STATE_PATH) if state_path is None else state_path
    current = read_bootstrap_state(campaign) or ""
    if "status=FAILED_RECONCILIATION_REQUIRED" not in current:
        return "CAMPAIGN_STATE_REJECTED"
    boundary = WindowsServiceBoundary() if services is None else services
    factory = open_role_connection if connect is None else connect
    dedicated_status, dedicated_start = boundary.query(DEDICATED_SERVICE)
    started_here = dedicated_status != "Running"
    outcome = "FAILED_RECONCILIATION_REQUIRED"
    cleanup_failed = False
    privileges_may_exist = False
    try:
        if started_here:
            boundary.start_dedicated()
        dedicated_status, dedicated_start = boundary.query(DEDICATED_SERVICE)
        if dedicated_status != "Running":
            outcome = "SERVICE_START_FAILED"
        else:
            admin_connection = open_classified_connection(
                factory,
                ADMINISTRATIVE_ACTOR,
                admin_password,
                stage="admin_authentication",
            )
            try:
                privileges_may_exist = True
                grant_temporary_migrator_privileges(admin_connection)
            finally:
                close_role_connection(admin_connection)
            migrator = open_classified_connection(
                factory,
                REQUIRED_ROLE,
                migrator_password,
                stage="migrator_authentication",
            )
            try:
                verify_role_identity(migrator, REQUIRED_ROLE)
                pin_public_search_path(migrator)
                release_read_transaction(migrator)
                if inspection in {"VERSION_SELECT_ABSENT", "APP_USAGE_ABSENT"}:
                    from sqlalchemy import text

                    execute = getattr(migrator, "execute", None)
                    if not callable(execute):
                        raise DevSchemaRejected("connection_failed")
                    execute(text("GRANT SELECT ON alembic_version TO swingtrade_app"))
                    commit = getattr(migrator, "commit", None)
                    if callable(commit):
                        commit()
            finally:
                close_role_connection(migrator)
            if inspection in {"VERSION_SELECT_ABSENT", "APP_USAGE_ABSENT"}:
                admin_connection = open_classified_connection(
                    factory,
                    ADMINISTRATIVE_ACTOR,
                    admin_password,
                    stage="admin_authentication",
                )
                try:
                    from sqlalchemy import text

                    execute = getattr(admin_connection, "execute", None)
                    if not callable(execute):
                        raise DevSchemaRejected("connection_failed")
                    release_read_transaction(admin_connection)
                    execute(text(GRANT_APP_USAGE_SQL))
                    commit = getattr(admin_connection, "commit", None)
                    if callable(commit):
                        commit()
                finally:
                    close_role_connection(admin_connection)
            migrator = open_classified_connection(
                factory,
                REQUIRED_ROLE,
                migrator_password,
                stage="migrator_authentication",
            )
            try:
                verify_role_identity(migrator, REQUIRED_ROLE)
                pin_public_search_path(migrator)
                release_read_transaction(migrator)
                release_read_transaction(migrator)
                from migrations_dev.env import (
                    read_application_create,
                    read_application_grants,
                    read_application_usage,
                    read_test_database_connect,
                )
                from migrations_dev.plan import (
                    application_schema_create_problem,
                    application_schema_usage_problem,
                    application_test_database_denial_problem,
                    committed_schema_grant_state,
                    post_migration_problem,
                )

                inventory = read_inventory(migrator)
                grants = read_application_grants(migrator)
                create_problem = application_schema_create_problem(
                    read_application_create(migrator)
                )
                usage_problem = application_schema_usage_problem(
                    read_application_usage(migrator)
                )
                denial = application_test_database_denial_problem(
                    read_test_database_connect(migrator)
                )
                expected = {
                    "alembic_version",
                    "domain_events",
                    "idempotency_records",
                    "order_intents",
                    "outbox_items",
                    "instruction_receipts",
                }
                problem = post_migration_problem(
                    revision=inventory.revision,
                    tables=inventory.tables,
                    grants=grants,
                    unrelated_before=frozenset(),
                    unrelated_after=inventory.tables - expected,
                )
                if create_problem is not None:
                    outcome = create_problem
                elif usage_problem is not None:
                    outcome = usage_problem
                elif denial is not None:
                    outcome = denial
                elif problem is not None:
                    outcome = problem
                elif committed_schema_grant_state(grants) != "SCHEMA_COMPLETE_VERIFIED":
                    outcome = "PRIVILEGE_ABSENT"
                else:
                    outcome = "SCHEMA_REPAIRED"
            finally:
                close_role_connection(migrator)
    except DevSchemaRejected as exc:
        outcome = exc.code
    except Exception as exc:
        outcome = classify_exception(exc, stage="schema_repair")
    finally:
        if privileges_may_exist:
            admin_connection = None
            try:
                admin_connection = open_classified_connection(
                    factory,
                    ADMINISTRATIVE_ACTOR,
                    admin_password,
                    stage="admin_authentication",
                )
                revoke_temporary_migrator_privileges(admin_connection)
            except Exception:
                cleanup_failed = True
            finally:
                close_role_connection(admin_connection)
        restoration = restore_dedicated_service(boundary)
        if cleanup_failed:
            outcome = "PRIVILEGE_CLEANUP_FAILED"
        if restoration is not None:
            outcome = restoration
        evidence = Path(BOOTSTRAP_EVIDENCE_PATH) if evidence_path is None else evidence_path
        if outcome == "SCHEMA_REPAIRED":
            write_bootstrap_state(campaign, "COMMITTED_VERIFIED")
        else:
            write_bootstrap_state(campaign, "FAILED_RECONCILIATION_REQUIRED")
        write_evidence(
            evidence,
            {
                "authorization": INVOCATION_AUTHORIZATION,
                "campaign_id": BOOTSTRAP_CAMPAIGN_ID,
                "git_commit": expected_commit,
                "git_tree": expected_tree,
                "inspection": inspection,
                "outcome": outcome,
                "reduced_assurance": REDUCED_ASSURANCE,
                "windows_identity": current_windows_identity(),
            },
        )
    return outcome


def recover_unchanged_campaign(
    *,
    expected_commit: str,
    expected_tree: str,
    admin_password: str,
    services: WindowsServiceBoundary | None = None,
    connect: ConnectionFactory | None = None,
    state_path: Path | None = None,
    evidence_path: Path | None = None,
) -> str:
    campaign = Path(BOOTSTRAP_STATE_PATH) if state_path is None else state_path
    current = read_bootstrap_state(campaign) or ""
    if "status=FAILED_RECONCILIATION_REQUIRED" not in current:
        return "CAMPAIGN_STATE_REJECTED"
    inspection = inspect_failed_campaign(
        admin_password=admin_password,
        services=services,
        connect=connect,
    )
    evidence = Path(BOOTSTRAP_EVIDENCE_PATH) if evidence_path is None else evidence_path
    diagnostic = last_diagnostic()
    record: dict[str, object] = {
        "campaign_id": BOOTSTRAP_CAMPAIGN_ID,
        "git_commit": expected_commit,
        "git_tree": expected_tree,
        "inspection": inspection,
        "outcome": "RECONCILIATION_DISPLAYED",
        "reduced_assurance": REDUCED_ASSURANCE,
        "windows_identity": current_windows_identity(),
    }
    if diagnostic is not None:
        record.update(diagnostic.as_evidence())
    write_evidence(evidence, record)
    if inspection != "DATABASE_UNCHANGED":
        return inspection
    write_bootstrap_state(campaign, "NOT_STARTED")
    recovered = diagnostic_for(
        stage="recovery_transition",
        classification="CAMPAIGN_RECOVERED",
        postgresql_authentication="true",
        identity_verified="true",
        inventory_completed="true",
        temporary_privileges_remain="false",
        service_restoration="true",
        campaign_state_changed="true",
        safe_to_resume="true",
    )
    recovered_record: dict[str, object] = {
        "authorization": INVOCATION_AUTHORIZATION,
        "campaign_id": BOOTSTRAP_CAMPAIGN_ID,
        "git_commit": expected_commit,
        "git_tree": expected_tree,
        "outcome": "CAMPAIGN_RECOVERED",
        "prior_status": "FAILED_RECONCILIATION_REQUIRED",
        "reduced_assurance": REDUCED_ASSURANCE,
        "windows_identity": current_windows_identity(),
    }
    recovered_record.update(recovered.as_evidence())
    write_evidence(evidence, recovered_record)
    return "CAMPAIGN_RECOVERED"


def execute_production_bootstrap(
    *,
    root: Path,
    expected_commit: str,
    expected_tree: str,
    attended: bool,
    tty: bool,
    invocation_authorized: bool,
    admin_password: str,
    migrator_password: str,
    services: WindowsServiceBoundary | None = None,
    connect: ConnectionFactory | None = None,
    state_path: Path | None = None,
    evidence_path: Path | None = None,
    upgrade: object | None = None,
    fixture_label: str | None = None,
) -> str:
    standing = standing_deny_problem()
    if standing is not None:
        return standing
    credentials = credential_problem(admin_password, migrator_password)
    if credentials is not None:
        return credentials
    identity = source_identity()
    if identity is None:
        return "SOURCE_NOT_IMMUTABLE"
    if identity != (expected_commit, expected_tree):
        return "SOURCE_MISMATCH"
    if fixture_label is None and dirty_source(root):
        return "SOURCE_DIRTY"
    hashes = migration_content_problem(root)
    if hashes is not None:
        return hashes
    if fixture_label is None:
        windows = observed_windows_identity_problem()
        if windows is not None:
            return windows
        if not attended or not tty:
            return "UNATTENDED_BOOTSTRAP_REJECTED"
    elif fixture_label != "DISPOSABLE_TEST_FIXTURE":
        return "FIXTURE_LABEL_REJECTED"
    refusal = invocation_authorization_problem(invocation_authorized=invocation_authorized)
    if refusal is not None:
        return refusal
    boundary = WindowsServiceBoundary() if services is None else services
    factory = open_role_connection if connect is None else connect
    dedicated_status, dedicated_start = boundary.query(DEDICATED_SERVICE)
    protected_status, protected_start = boundary.query(PROTECTED_SERVICE)
    before = attended_before_service_problem(
        dedicated_status,
        dedicated_start,
        protected_status,
        protected_start,
    )
    if before is not None:
        return before
    campaign = Path(BOOTSTRAP_STATE_PATH) if state_path is None else state_path
    status = campaign_status_problem(read_bootstrap_state(campaign))
    if status is not None:
        return status
    write_bootstrap_state(campaign, "STARTED")
    opened: list[object] = []
    privileges_may_exist = False
    outcome = "FAILED_RECONCILIATION_REQUIRED"
    restoration: str | None = None
    cleanup_failed = False

    def _open(role: str, password: str) -> object:
        stage = (
            "admin_authentication"
            if role == ADMINISTRATIVE_ACTOR
            else "migrator_authentication"
        )
        connection = open_classified_connection(factory, role, password, stage=stage)
        opened.append(connection)
        return connection

    def _close_opened() -> None:
        while opened:
            close_role_connection(opened.pop())

    try:
        if dedicated_status != "Running":
            try:
                boundary.start_dedicated()
            except Exception:
                outcome = "SERVICE_START_FAILED"
        dedicated_status, dedicated_start = boundary.query(DEDICATED_SERVICE)
        if dedicated_status != "Running":
            outcome = "SERVICE_START_FAILED"
        else:
            try:
                admin_connection = _open(ADMINISTRATIVE_ACTOR, admin_password)
                privileges_may_exist = True
                grant_temporary_migrator_privileges(admin_connection)
            except DevSchemaRejected as exc:
                outcome = exc.code
            except Exception as exc:
                classified = classify_exception(exc, stage="privilege_setup")
                outcome = (
                    classified
                    if classified != "INSPECTION_FAILED"
                    else "PRIVILEGE_SETUP_FAILED"
                )
            _close_opened()
            if outcome == "FAILED_RECONCILIATION_REQUIRED":
                probe = _open(REQUIRED_ROLE, migrator_password)
                verify_role_identity(probe, REQUIRED_ROLE)
                pin_public_search_path(probe)
                release_read_transaction(probe)
                connect_allowed, usage_allowed, create_allowed = read_temporary_privileges(
                    probe
                )
                _close_opened()
                if not connect_allowed or not usage_allowed or not create_allowed:
                    outcome = "TEMPORARY_PRIVILEGE_ABSENT"
            if outcome == "FAILED_RECONCILIATION_REQUIRED":
                connection = _open(REQUIRED_ROLE, migrator_password)
                fresh = _open(REQUIRED_ROLE, migrator_password)
                verify_role_identity(connection, REQUIRED_ROLE)
                verify_role_identity(fresh, REQUIRED_ROLE)
                pin_public_search_path(connection)
                pin_public_search_path(fresh)
                release_read_transaction(connection)
                release_read_transaction(fresh)
                outcome = invoke_attended_bootstrap(
                    root=root,
                    expected_commit=expected_commit,
                    expected_tree=expected_tree,
                    target_url=(
                        f"postgresql+psycopg://{REQUIRED_ROLE}@{REQUIRED_HOST}:"
                        f"{required_runtime_port()}/{REQUIRED_DATABASE}"
                    ),
                    attended=attended,
                    tty=tty,
                    connect_allowed=True,
                    schema_create_allowed=True,
                    dedicated_status="Running",
                    dedicated_start="Manual",
                    protected_status=protected_status,
                    protected_start=protected_start,
                    invocation_authorized=invocation_authorized,
                    fixture_label=fixture_label,
                    bootstrap_authorized=fixture_label == "DISPOSABLE_TEST_FIXTURE",
                    privilege_authorized=fixture_label == "DISPOSABLE_TEST_FIXTURE",
                    dirty=False if fixture_label is not None else None,
                    connection=connection,
                    fresh_connection=fresh,
                    state_path=campaign,
                    evidence_path=evidence_path,
                    campaign_claimed=True,
                    upgrade=(
                        _run_alembic_upgrade
                        if upgrade is None and fixture_label is not None
                        else upgrade
                    ),
                    defer_success_publication=True,
                )
                opened.clear()
    except Exception as exc:
        outcome = sanitize_exception(exc, stage="bootstrap")
        if outcome == "INSPECTION_FAILED":
            outcome = "FAILED_RECONCILIATION_REQUIRED"
    finally:
        _close_opened()
        if privileges_may_exist:
            admin_connection = None
            try:
                admin_connection = open_classified_connection(
                    factory,
                    ADMINISTRATIVE_ACTOR,
                    admin_password,
                    stage="admin_authentication",
                )
                revoke_temporary_migrator_privileges(admin_connection)
            except Exception:
                cleanup_failed = True
            finally:
                close_role_connection(admin_connection)
        restoration = restore_dedicated_service(boundary)
        final = outcome
        if cleanup_failed and final == "TRANSACTION_CLOSED":
            final = "PRIVILEGE_CLEANUP_FAILED"
        elif cleanup_failed and final in {
            "FAILED_RECONCILIATION_REQUIRED",
            "MIGRATION_FAILED",
        }:
            final = "PRIVILEGE_CLEANUP_FAILED"
        if restoration is not None:
            final = restoration
        if final == "TRANSACTION_CLOSED":
            write_bootstrap_state(campaign, "COMMITTED_VERIFIED")
        else:
            write_bootstrap_state(campaign, "FAILED_RECONCILIATION_REQUIRED")
        evidence = Path(BOOTSTRAP_EVIDENCE_PATH) if evidence_path is None else evidence_path
        authenticated = "true" if privileges_may_exist else "false"
        if final in {"AUTHENTICATION_FAILED", "ROLE_MISSING", "DATABASE_CONNECTION_FAILED"}:
            authenticated = "false"
        prior = last_diagnostic()
        stage = "bootstrap"
        sqlstate = ""
        exception_type = ""
        identity_verified = "true" if final == "TRANSACTION_CLOSED" else "unknown"
        inventory_completed = "true" if final == "TRANSACTION_CLOSED" else "unknown"
        if prior is not None and prior.classification == final:
            stage = prior.stage
            sqlstate = prior.sqlstate
            exception_type = prior.exception_type
            if prior.identity_verified != "unknown":
                identity_verified = prior.identity_verified
            if prior.inventory_completed != "unknown":
                inventory_completed = prior.inventory_completed
        diagnostic = diagnostic_for(
            stage=stage,
            classification=final,
            postgresql_authentication=authenticated,
            identity_verified=identity_verified,
            inventory_completed=inventory_completed,
            temporary_privileges_remain="false" if not cleanup_failed else "unknown",
            service_restoration="true" if restoration is None else "false",
            campaign_state_changed="true",
            safe_to_resume="false",
            sqlstate=sqlstate,
            exception_type=exception_type,
        )
        record: dict[str, object] = {
            "authorization": INVOCATION_AUTHORIZATION,
            "campaign_id": BOOTSTRAP_CAMPAIGN_ID,
            "git_commit": expected_commit,
            "git_tree": expected_tree,
            "outcome": final,
            "outcome_class": outcome_class(final),
            "reduced_assurance": REDUCED_ASSURANCE,
            "windows_identity": current_windows_identity(),
        }
        record.update(diagnostic.as_evidence())
        write_evidence(evidence, record)
        outcome = final
    return outcome
