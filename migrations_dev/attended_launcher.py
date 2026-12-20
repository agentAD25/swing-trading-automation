"""Bounded test launcher. It cannot migrate, grant, or extend the campaign."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from migrations_dev.attended_campaign import CampaignStore
from migrations_dev.attended_env import dirty_source
from migrations_dev.attended_plan import (
    ALLOWED_TEST_ENTRIES,
    ATOMIC_WRITER_TEST_MODULE,
    ATOMIC_WRITER_TEST_NODES,
    ATTENDED_TEST_CAMPAIGN_AUTHORIZED,
    DEDICATED_SERVICE,
    PROTECTED_SERVICE,
    allowlist_problem,
    atomic_test_nodes_problem,
    sql_attempt_problem,
    standing_deny_problem,
    test_role_problem,
)
from migrations_dev.attended_runtime import (
    WindowsServiceBoundary,
    attended_before_service_problem,
    close_role_connection,
    restore_dedicated_service,
    verify_role_identity,
)
from migrations_dev.env import source_identity
from migrations_dev.plan import APPLICATION_ROLE, DevSchemaRejected

REAL_DATABASE_ENTRIES = frozenset(
    {
        "lane4_app_role_certification",
        "lane2_lane4_combined_persistence",
        "lane4_atomic_campaign_writer",
    }
)
STRIP_ENV_MARKERS = ("PASSWORD", "PGPASS", "SECRET", "TOKEN", "CREDENTIAL")
STRIP_ENV_NAMES = frozenset(
    {
        "SWINGTRADE_APP_PASSWORD",
        "SWINGTRADE_DEV_POSTGRES_PASSWORD",
        "SWINGTRADE_DEV_POSTGRES_URL",
        "PGPASSWORD",
        "PGUSER",
        "PGDATABASE",
    }
)


def activate_test_campaign(
    store: CampaignStore,
    *,
    bootstrap_status: str,
    source_commit: str,
    source_tree: str,
    invocation_authorized: bool = False,
    fixture_label: str | None = None,
    fixture_authorized: bool = False,
) -> str | None:
    standing = standing_deny_problem()
    if standing is not None:
        return standing
    if ATTENDED_TEST_CAMPAIGN_AUTHORIZED is not False:
        return "PUBLICATION_EXECUTION_REJECTED"
    if bootstrap_status != "COMMITTED_VERIFIED":
        return "BOOTSTRAP_NOT_VERIFIED"
    if fixture_label is None:
        if not invocation_authorized:
            return "AUTHORIZATION_MISSING"
    elif fixture_label != "DISPOSABLE_TEST_FIXTURE" or not fixture_authorized:
        return "AUTHORIZATION_MISSING"
    return store.initialize(source_commit=source_commit, source_tree=source_tree)


def child_environment(invocation_id: str, *, real_acceptance: bool) -> dict[str, str]:
    child: dict[str, str] = {}
    for key, value in os.environ.items():
        upper = key.upper()
        if key in STRIP_ENV_NAMES:
            continue
        if any(marker in upper for marker in STRIP_ENV_MARKERS):
            continue
        child[key] = value
    child["SWINGTRADE_TEST_INVOCATION_ID"] = invocation_id
    if real_acceptance:
        child["SWINGTRADE_APP_PASSWORD_STDIN"] = "1"
        child["SWINGTRADE_REAL_ACCEPTANCE_REQUIRED"] = "1"
    root = Path(__file__).resolve().parents[1]
    src = root / "src"
    prefix = os.pathsep.join((str(root), str(src)))
    existing = child.get("PYTHONPATH", "")
    child["PYTHONPATH"] = prefix if existing == "" else prefix + os.pathsep + existing
    return child


def _record_service(store: CampaignStore, record: dict[str, object]) -> None:
    path = store.directory / "service-history.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n")


def _prepare_database(
    *,
    store: CampaignStore,
    invocation_id: str,
    app_password: str,
    services: WindowsServiceBoundary,
    connect: object,
) -> str | None:
    dedicated_status, dedicated_start = services.query(DEDICATED_SERVICE)
    protected_status, protected_start = services.query(PROTECTED_SERVICE)
    before = attended_before_service_problem(
        dedicated_status,
        dedicated_start,
        protected_status,
        protected_start,
    )
    if before is not None:
        return before
    started = False
    if dedicated_status != "Running":
        try:
            services.start_dedicated()
            started = True
        except Exception:
            return "SERVICE_START_FAILED"
        dedicated_status, dedicated_start = services.query(DEDICATED_SERVICE)
        if dedicated_status != "Running":
            return "SERVICE_START_FAILED"
    _record_service(
        store,
        {
            "invocation_id": invocation_id,
            "dedicated_status": dedicated_status,
            "started": started,
        },
    )
    factory = connect
    connection = None
    try:
        if not callable(factory):
            return "DATABASE_OFFLINE"
        connection = factory(APPLICATION_ROLE, app_password)
        verify_role_identity(connection, APPLICATION_ROLE)
    except DevSchemaRejected as exc:
        return exc.code
    except Exception:
        return "DATABASE_OFFLINE"
    finally:
        close_role_connection(connection)
    return None


def launch_allowlisted_suite(
    store: CampaignStore,
    *,
    invocation_id: str,
    entry: str,
    role: str,
    source_commit: str,
    source_tree: str,
    extra_args: tuple[str, ...] = (),
    runner: object | None = None,
    app_password: str = "",
    services: WindowsServiceBoundary | None = None,
    connect: object | None = None,
) -> str:
    standing = standing_deny_problem()
    if standing is not None:
        return standing
    allow = allowlist_problem(entry)
    if allow is not None:
        return allow
    role_problem = test_role_problem(role)
    if role_problem is not None:
        return role_problem
    command = " ".join((entry, *extra_args))
    sql_problem = sql_attempt_problem(command)
    if sql_problem is not None:
        return sql_problem
    if extra_args:
        return "UNAUTHORIZED_TEST_MODULE"
    if entry == "lane4_atomic_campaign_writer":
        nodes = atomic_test_nodes_problem(Path(__file__).resolve().parents[1])
        if nodes is not None:
            return nodes
        if ALLOWED_TEST_ENTRIES[entry] != ATOMIC_WRITER_TEST_MODULE:
            return "UNAUTHORIZED_TEST_MODULE"
    identity = source_identity()
    if identity is None or identity != (source_commit, source_tree):
        return "SOURCE_MISMATCH"
    if dirty_source(Path(__file__).resolve().parents[1]):
        return "SOURCE_DIRTY"
    needs_database = entry in REAL_DATABASE_ENTRIES and (
        runner is None or services is not None
    )
    if needs_database and app_password == "":
        return "CREDENTIAL_MISSING"
    reserved = store.reserve(
        invocation_id=invocation_id,
        entry=entry,
        role=role,
        source_commit=source_commit,
        source_tree=source_tree,
        command_text=command,
    )
    if reserved is not None:
        return reserved
    remaining = store.remaining_seconds()
    if remaining is None or remaining <= 0:
        store.finish(invocation_id, "EXPIRED")
        return "TEST_CAMPAIGN_EXPIRED"
    module = ALLOWED_TEST_ENTRIES[entry]
    outcome = "FAILED"
    restoration: str | None = None
    boundary = WindowsServiceBoundary() if services is None else services
    try:
        if needs_database:
            from migrations_dev.attended_runtime import open_role_connection

            factory = open_role_connection if connect is None else connect
            prepared = _prepare_database(
                store=store,
                invocation_id=invocation_id,
                app_password=app_password,
                services=boundary,
                connect=factory,
            )
            if prepared is not None:
                outcome = prepared
                store.finish(invocation_id, outcome)
                restoration = restore_dedicated_service(boundary)
                return restoration or outcome
        if runner is None:
            pytest_args = [
                sys.executable,
                "-m",
                "pytest",
                "--override-ini=addopts=",
                "-q",
            ]
            if needs_database:
                # Parent still captures stdout/stderr. Pytest capture must be
                # off so the child can read the password from stdin.
                pytest_args.append("--capture=no")
            if entry == "lane4_atomic_campaign_writer":
                pytest_args.extend(
                    f"{module}::{node}" for node in ATOMIC_WRITER_TEST_NODES
                )
            else:
                pytest_args.append(module)
            completed = subprocess.run(
                pytest_args,
                check=False,
                timeout=remaining,
                env=child_environment(invocation_id, real_acceptance=needs_database),
                input=(app_password + "\n") if needs_database else None,
                text=True,
                capture_output=True,
                cwd=str(Path(__file__).resolve().parents[1]),
            )
            combined = (completed.stdout or "") + (completed.stderr or "")
            if combined:
                print(combined, end="" if combined.endswith("\n") else "\n")
            if app_password and app_password in combined:
                outcome = "FAILED"
            elif "NOT_RUN" in combined:
                outcome = "NOT_RUN"
            elif completed.returncode == 0:
                outcome = "PASSED"
            else:
                outcome = "FAILED"
        else:
            run = getattr(runner, "run", None)
            if not callable(run):
                outcome = "FAILED"
            else:
                outcome = str(run(module, remaining))
    except subprocess.TimeoutExpired:
        outcome = "INTERRUPTED"
        store.finish(invocation_id, outcome)
        if needs_database:
            restoration = restore_dedicated_service(boundary)
        return restoration or "TEST_INVOCATION_TIMEOUT"
    except Exception:
        outcome = "INTERRUPTED"
        store.finish(invocation_id, outcome)
        if needs_database:
            restoration = restore_dedicated_service(boundary)
        return restoration or "TEST_INVOCATION_INTERRUPTED"
    finally:
        if needs_database and restoration is None:
            restoration = restore_dedicated_service(boundary)
            _record_service(
                store,
                {
                    "invocation_id": invocation_id,
                    "restored": restoration is None,
                    "outcome": restoration or "STOPPED_MANUAL",
                },
            )
    if restoration is not None:
        store.finish(invocation_id, restoration)
        return restoration
    store.finish(invocation_id, outcome)
    return outcome


def routine_campaign_capabilities() -> dict[str, bool]:
    return {
        "grant_privileges": False,
        "migrate_schema": False,
        "create_campaign": False,
        "extend_campaign": False,
        "activate_broker": False,
        "use_application_role": True,
        "configure_services": False,
        "role": APPLICATION_ROLE == "swingtrade_app",
    }


def refuse_campaign_state_write(path: Path, campaign_dir: Path) -> str | None:
    try:
        resolved = path.resolve()
        root = campaign_dir.resolve()
    except OSError:
        return "CAMPAIGN_STATE_REJECTED"
    if resolved == root or root in resolved.parents:
        return "CAMPAIGN_STATE_MUTATION_REJECTED"
    return None


def prepare_test_service(services: WindowsServiceBoundary | None = None) -> str:
    boundary = WindowsServiceBoundary() if services is None else services
    dedicated_status, dedicated_start = boundary.query(DEDICATED_SERVICE)
    protected_status, protected_start = boundary.query(PROTECTED_SERVICE)
    problem = attended_before_service_problem(
        dedicated_status,
        dedicated_start,
        protected_status,
        protected_start,
    )
    if problem is not None:
        return problem
    return "TEST_SERVICE_READY"
