"""Secret-safe attended failure classification. Importing this module does not connect."""

from __future__ import annotations

from dataclasses import dataclass

from migrations_dev.plan import DevSchemaRejected

SQLSTATE_CLASSIFICATION = {
    "28P01": "AUTHENTICATION_FAILED",
    "28000": "ROLE_MISSING",
    "3D000": "DATABASE_REJECTED",
    "3F000": "SCHEMA_NOT_SELECTED",
    "42501": "PRIVILEGE_REJECTED",
    "08000": "DATABASE_OFFLINE",
    "08001": "DATABASE_OFFLINE",
    "08003": "DATABASE_OFFLINE",
    "08006": "DATABASE_OFFLINE",
    "57P03": "DATABASE_OFFLINE",
}
TYPE_CLASSIFICATION = {
    "InvalidRequestError": "TRANSACTION_BEGIN_FAILED",
    "InvalidPassword": "AUTHENTICATION_FAILED",
    "InvalidAuthorizationSpecification": "ROLE_MISSING",
    "InvalidCatalogName": "DATABASE_REJECTED",
    "InvalidSchemaName": "SCHEMA_NOT_SELECTED",
    "UndefinedObject": "ROLE_MISSING",
    "InsufficientPrivilege": "PRIVILEGE_REJECTED",
    "ConnectionRefusedError": "DATABASE_OFFLINE",
    "TimeoutError": "DATABASE_OFFLINE",
    "ConnectionError": "DATABASE_OFFLINE",
}
PRE_MUTATION_OUTCOMES = frozenset(
    {
        "AUTHENTICATION_FAILED",
        "CREDENTIAL_MISSING",
        "CREDENTIAL_REJECTED",
        "ROLE_MISSING",
        "DATABASE_OFFLINE",
        "DATABASE_CONNECTION_FAILED",
        "DATABASE_REJECTED",
        "identity_check_failed",
        "SYSTEM_IDENTIFIER_REJECTED",
        "SYSTEM_IDENTIFIER_UNAVAILABLE",
        "INVENTORY_QUERY_FAILED",
        "PRIVILEGE_INSPECTION_FAILED",
        "INSPECTION_FAILED",
        "TRANSACTION_BEGIN_FAILED",
        "SERVICE_START_FAILED",
        "WINDOWS_IDENTITY_REJECTED",
        "SOURCE_DIRTY",
        "SOURCE_MISMATCH",
        "SOURCE_NOT_IMMUTABLE",
        "MIGRATION_CONTENT_MISMATCH",
        "UNATTENDED_BOOTSTRAP_REJECTED",
        "AUTHORIZATION_MISSING",
    }
)
NEXT_ACTIONS = {
    "AUTHENTICATION_FAILED": (
        "Re-enter the administrative or migrator credential and rerun execute."
    ),
    "ROLE_MISSING": "Stop. Confirm the required development role exists.",
    "DATABASE_OFFLINE": "Stop. Confirm postgresql-swingtrade-16 can accept local connections.",
    "DATABASE_CONNECTION_FAILED": "Stop. Inspect the dedicated service and local target.",
    "DATABASE_REJECTED": "Stop. The connected database is not swingtrade_receipt_dev.",
    "identity_check_failed": "Stop. The connected role, host, port, or database did not match.",
    "SYSTEM_IDENTIFIER_REJECTED": "Stop. The cluster system identifier did not match.",
    "SYSTEM_IDENTIFIER_UNAVAILABLE": (
        "Stop. pg_control_system() identity proof was unavailable."
    ),
    "INVENTORY_QUERY_FAILED": "Stop. Schema inventory did not complete.",
    "PRIVILEGE_INSPECTION_FAILED": "Stop. Temporary privilege inspection did not complete.",
    "TEMPORARY_PRIVILEGES_REMAIN": (
        "Stop. Temporary migrator CONNECT or CREATE is still present."
    ),
    "SCHEMA_ALREADY_PRESENT": "Stop. Do not remigrate an already installed schema.",
    "UNEXPECTED_OBJECTS": "Stop. Partial or unexpected schema objects are present.",
    "SCHEMA_NOT_SELECTED": (
        "Stop. The migrator session has no usable schema. Inspect public USAGE and search_path."
    ),
    "REVISION_MISMATCH": "Stop. The committed revision is not the approved ceiling.",
    "SERVICE_START_FAILED": "Stop. Restore postgresql-swingtrade-16 to Stopped/Manual.",
    "SERVICE_RESTORATION_FAILED": "Stop. Restore postgresql-swingtrade-16 to Stopped/Manual.",
    "PRIVILEGE_SETUP_FAILED": "Stop. Temporary migrator privileges were not established.",
    "PRIVILEGE_CLEANUP_FAILED": "Stop. Temporary migrator privileges were not revoked.",
    "MIGRATION_FAILED": "Stop. Inspect schema state before any further recovery.",
    "TRANSACTION_BEGIN_FAILED": (
        "Stop. The migration transaction did not begin. Inspect schema state."
    ),
    "ALEMBIC_UPGRADE_FAILED": "Stop. Alembic upgrade failed before commit.",
    "APPLICATION_GRANT_FAILED": "Stop. Application grants failed before commit.",
    "POST_COMMIT_VERIFICATION_FAILED": (
        "Stop. Post-commit verification failed. Inspect schema state."
    ),
    "FAILED_RECONCILIATION_REQUIRED": (
        "Stop. Inspect schema and privileges before any further recovery."
    ),
    "DATABASE_UNCHANGED": "Recovery may proceed because the development schema is unchanged.",
    "CAMPAIGN_RECOVERED": "Continue the same execute sitting.",
    "TRANSACTION_CLOSED": "Initialize or continue the bounded test campaign.",
    "ATTENDED_EXECUTION_COMPLETE": "Run the allowlisted certification suites.",
    "INSPECTION_FAILED": "Stop. Reconciliation did not complete.",
}


@dataclass(frozen=True)
class Diagnostic:
    stage: str
    classification: str
    postgresql_authentication: str
    identity_verified: str
    inventory_completed: str
    temporary_privileges_remain: str
    service_restoration: str
    campaign_state_changed: str
    safe_to_resume: str
    next_action: str
    sqlstate: str = ""
    exception_type: str = ""

    def as_evidence(self) -> dict[str, str]:
        payload = {
            "campaign_state_changed": self.campaign_state_changed,
            "classification": self.classification,
            "failure_stage": self.stage,
            "identity_verified": self.identity_verified,
            "inventory_completed": self.inventory_completed,
            "next_action": self.next_action,
            "postgresql_authentication": self.postgresql_authentication,
            "safe_to_resume": self.safe_to_resume,
            "service_restoration": self.service_restoration,
            "temporary_privileges_remain": self.temporary_privileges_remain,
        }
        if self.sqlstate:
            payload["sqlstate"] = self.sqlstate
        if self.exception_type:
            payload["exception_type"] = self.exception_type
        return payload

    def lines(self) -> tuple[str, ...]:
        rows = [
            f"failure_stage={self.stage}",
            f"classification={self.classification}",
            f"postgresql_authentication={self.postgresql_authentication}",
            f"identity_verified={self.identity_verified}",
            f"inventory_completed={self.inventory_completed}",
            f"temporary_privileges_remain={self.temporary_privileges_remain}",
            f"service_restoration={self.service_restoration}",
            f"campaign_state_changed={self.campaign_state_changed}",
            f"safe_to_resume={self.safe_to_resume}",
            f"next_action={self.next_action}",
        ]
        if self.sqlstate:
            rows.append(f"sqlstate={self.sqlstate}")
        if self.exception_type:
            rows.append(f"exception_type={self.exception_type}")
        return tuple(rows)


_LAST: Diagnostic | None = None


def last_diagnostic() -> Diagnostic | None:
    return _LAST


def clear_diagnostic() -> None:
    global _LAST
    _LAST = None


def remember(diagnostic: Diagnostic) -> Diagnostic:
    global _LAST
    _LAST = diagnostic
    return diagnostic


def next_action_for(classification: str) -> str:
    return NEXT_ACTIONS.get(classification, "Stop. Follow the printed classification.")


def diagnostic_for(
    *,
    stage: str,
    classification: str,
    postgresql_authentication: str = "unknown",
    identity_verified: str = "unknown",
    inventory_completed: str = "unknown",
    temporary_privileges_remain: str = "unknown",
    service_restoration: str = "unknown",
    campaign_state_changed: str = "unknown",
    safe_to_resume: str | None = None,
    sqlstate: str = "",
    exception_type: str = "",
) -> Diagnostic:
    resume = safe_to_resume
    if resume is None:
        resume = "true" if classification in PRE_MUTATION_OUTCOMES else "false"
        if classification in {"DATABASE_UNCHANGED", "CAMPAIGN_RECOVERED", "TRANSACTION_CLOSED"}:
            resume = "true"
        if classification == "ATTENDED_EXECUTION_COMPLETE":
            resume = "true"
    return remember(
        Diagnostic(
            stage=stage,
            classification=classification,
            postgresql_authentication=postgresql_authentication,
            identity_verified=identity_verified,
            inventory_completed=inventory_completed,
            temporary_privileges_remain=temporary_privileges_remain,
            service_restoration=service_restoration,
            campaign_state_changed=campaign_state_changed,
            safe_to_resume=resume,
            next_action=next_action_for(classification),
            sqlstate=sqlstate,
            exception_type=exception_type,
        )
    )


def _chain(exc: BaseException) -> list[BaseException]:
    found: list[BaseException] = []
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        found.append(current)
        seen.add(id(current))
        orig = getattr(current, "orig", None)
        if isinstance(orig, BaseException) and id(orig) not in seen:
            current = orig
            continue
        current = current.__cause__ or current.__context__
    return found


def _sqlstate(exc: BaseException) -> str | None:
    for item in _chain(exc):
        value = getattr(item, "sqlstate", None)
        if type(value) is str and value != "":
            return value
        diag = getattr(item, "diag", None)
        diag_state = getattr(diag, "sqlstate", None)
        if type(diag_state) is str and diag_state != "":
            return diag_state
    return None


def exception_snapshot(exc: BaseException) -> tuple[str, str]:
    sqlstate = _sqlstate(exc) or ""
    names = [type(item).__name__ for item in _chain(exc)]
    exception_type = names[-1] if names else type(exc).__name__
    if exception_type == "DevSchemaRejected":
        exception_type = type(exc).__name__
    return exception_type, sqlstate


def classify_exception(exc: BaseException, *, stage: str) -> str:
    if isinstance(exc, DevSchemaRejected):
        return exc.code
    sqlstate = _sqlstate(exc)
    if sqlstate in SQLSTATE_CLASSIFICATION:
        return SQLSTATE_CLASSIFICATION[sqlstate]
    for item in _chain(exc):
        mapped = TYPE_CLASSIFICATION.get(type(item).__name__)
        if mapped is not None:
            if mapped == "PRIVILEGE_REJECTED" and stage in {
                "identity_verification",
                "pg_control_system",
            }:
                return "SYSTEM_IDENTIFIER_UNAVAILABLE"
            return mapped
    if stage == "admin_authentication" or stage == "migrator_authentication":
        return "DATABASE_CONNECTION_FAILED"
    if stage == "identity_verification":
        return "identity_check_failed"
    if stage == "schema_inventory":
        return "INVENTORY_QUERY_FAILED"
    if stage == "privilege_inspection":
        return "PRIVILEGE_INSPECTION_FAILED"
    if stage == "transaction_begin":
        return "TRANSACTION_BEGIN_FAILED"
    if stage == "alembic_upgrade":
        return "ALEMBIC_UPGRADE_FAILED"
    if stage == "application_grants":
        return "APPLICATION_GRANT_FAILED"
    if stage == "post_commit_verification":
        return "POST_COMMIT_VERIFICATION_FAILED"
    if stage == "migration":
        return "MIGRATION_FAILED"
    if stage == "commit":
        return "FAILED_RECONCILIATION_REQUIRED"
    if stage == "service_start":
        return "SERVICE_START_FAILED"
    if stage == "service_restoration":
        return "SERVICE_RESTORATION_FAILED"
    return "INSPECTION_FAILED"


def evidence_is_secret_safe(text: str) -> bool:
    lowered = text.lower()
    forbidden = (
        "postgresql+psycopg://",
        "password=",
        "pwd=",
        "admin-secret",
        "migrator-secret",
    )
    return not any(token in lowered for token in forbidden)
