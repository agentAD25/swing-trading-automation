"""Bounded test launcher. It cannot migrate, grant, or extend the campaign."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from migrations_dev.attended_campaign import CampaignStore
from migrations_dev.attended_env import dirty_source
from migrations_dev.attended_plan import (
    ALLOWED_TEST_ENTRIES,
    ATTENDED_TEST_CAMPAIGN_AUTHORIZED,
    ATTENDED_TEST_DECISION,
    allowlist_problem,
    sql_attempt_problem,
    standing_deny_problem,
    test_role_problem,
)
from migrations_dev.env import source_identity
from migrations_dev.plan import APPLICATION_ROLE


def activate_test_campaign(
    store: CampaignStore,
    *,
    typed_decision: str,
    bootstrap_status: str,
    source_commit: str,
    source_tree: str,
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
        if typed_decision != ATTENDED_TEST_DECISION:
            return "AUTHORIZATION_MISSING"
    elif fixture_label != "DISPOSABLE_TEST_FIXTURE" or not fixture_authorized:
        return "AUTHORIZATION_MISSING"
    return store.initialize(source_commit=source_commit, source_tree=source_tree)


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
    identity = source_identity()
    if identity is None or identity != (source_commit, source_tree):
        return "SOURCE_MISMATCH"
    if dirty_source(Path(__file__).resolve().parents[1]):
        return "SOURCE_DIRTY"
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
    try:
        if runner is None:
            child_env = None
            if app_password:
                import os

                child_env = os.environ.copy()
                child_env["SWINGTRADE_APP_PASSWORD"] = app_password
            completed = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "pytest",
                    "--override-ini=addopts=",
                    "-q",
                    module,
                ],
                check=False,
                timeout=remaining,
                env=child_env,
            )
            outcome = "PASSED" if completed.returncode == 0 else "FAILED"
        else:
            run = getattr(runner, "run", None)
            if not callable(run):
                outcome = "FAILED"
            else:
                outcome = str(run(module, remaining))
    except subprocess.TimeoutExpired:
        outcome = "INTERRUPTED"
        store.finish(invocation_id, outcome)
        return "TEST_INVOCATION_TIMEOUT"
    except Exception:
        outcome = "INTERRUPTED"
        store.finish(invocation_id, outcome)
        return "TEST_INVOCATION_INTERRUPTED"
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
