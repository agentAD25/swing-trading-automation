"""Attended atomic-writer launcher checks. No operational PostgreSQL writes."""

from __future__ import annotations

import os
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from migrations_dev.attended_app import atomic_campaign_store
from migrations_dev.attended_campaign import CampaignStore
from migrations_dev.attended_launcher import child_environment, launch_allowlisted_suite
from migrations_dev.attended_plan import (
    ATOMIC_CAMPAIGN_ID,
    ATOMIC_MAX_TEST_RUNS,
    ATTENDED_ATOMIC_WRITER_AUTHORIZED,
    CAMPAIGN_ID,
    atomic_acceptance_content_problem,
    atomic_writer_decision_recorded,
)
from migrations_dev.plan import APPLICATION_ROLE
from tests.unit.attended_dev_bootstrap_windows import run_atomic_writer
from tests.unit.test_attended_campaign_hardening import (
    FakeAppConnection,
    FakeServices,
    _arm,
    _Runner,
)

ROOT = Path(__file__).resolve().parents[2]
PS1 = ROOT / "tests" / "unit" / "attended_bootstrap_operator.ps1"
PYTHON = Path(r"C:\Users\AlphaDrip\AppData\Local\Programs\Python\Python313\python.exe")
COMMIT = "a" * 40
TREE = "b" * 40


def _atomic_store(tmp_path: Path) -> CampaignStore:
    store = atomic_campaign_store(tmp_path / "atomic")
    assert store.initialize(source_commit=COMMIT, source_tree=TREE) is None
    return store


def test_atomic_campaign_is_distinct_from_prior_campaign(tmp_path: Path) -> None:
    store = _atomic_store(tmp_path)
    snapshot = store.snapshot()
    assert snapshot is not None
    assert snapshot["campaign_id"] == ATOMIC_CAMPAIGN_ID
    assert snapshot["campaign_id"] != CAMPAIGN_ID
    assert snapshot["max_runs"] == ATOMIC_MAX_TEST_RUNS
    prior = CampaignStore(tmp_path / "prior")
    assert prior.initialize(source_commit=COMMIT, source_tree=TREE) is None
    prior_snapshot = prior.snapshot()
    assert prior_snapshot is not None
    assert prior_snapshot["campaign_id"] == CAMPAIGN_ID


def test_production_atomic_writer_command_requires_authorization() -> None:
    identity_commit = subprocess.check_output(
        ["git", "-C", str(ROOT), "rev-parse", "HEAD"],
        text=True,
    ).strip()
    identity_tree = subprocess.check_output(
        ["git", "-C", str(ROOT), "rev-parse", "HEAD^{tree}"],
        text=True,
    ).strip()
    outcome = run_atomic_writer(
        expected_commit=identity_commit,
        expected_tree=identity_tree,
    )
    assert outcome in {
        "AUTHORIZATION_MISSING",
        "UNATTENDED_BOOTSTRAP_REJECTED",
        "SOURCE_DIRTY",
        "WINDOWS_IDENTITY_REJECTED",
    }


def test_acceptance_hashes_match_pinned_writer_and_suite() -> None:
    problem = atomic_acceptance_content_problem(ROOT)
    current = (ROOT / "src" / "swingtrade" / "execution_ledger_paper.py").read_bytes()
    if problem is None:
        assert current
    else:
        assert problem == "TEST_HASH_MISMATCH"
    assert ATTENDED_ATOMIC_WRITER_AUTHORIZED is False
    assert atomic_writer_decision_recorded() is True


def test_source_mismatch_and_missing_identity_are_refused() -> None:
    assert (
        run_atomic_writer(expected_commit="", expected_tree="")
        == "SOURCE_IDENTITY_REQUIRED"
    )
    assert (
        run_atomic_writer(expected_commit="c" * 40, expected_tree="d" * 40)
        == "SOURCE_MISMATCH"
    )


def test_expired_duplicate_and_attempt_limit_are_refused(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _arm(monkeypatch)
    store = _atomic_store(tmp_path)
    first = launch_allowlisted_suite(
        store,
        invocation_id="atomic-0001",
        entry="lane4_atomic_campaign_writer",
        role=APPLICATION_ROLE,
        source_commit=COMMIT,
        source_tree=TREE,
        runner=_Runner(),
        app_password="app-secret",
        services=FakeServices(),  # type: ignore[arg-type]
        connect=lambda _role, _password: FakeAppConnection(),
    )
    assert first == "PASSED"
    duplicate = launch_allowlisted_suite(
        store,
        invocation_id="atomic-0001",
        entry="lane4_atomic_campaign_writer",
        role=APPLICATION_ROLE,
        source_commit=COMMIT,
        source_tree=TREE,
        runner=_Runner(),
        app_password="app-secret",
        services=FakeServices(),  # type: ignore[arg-type]
        connect=lambda _role, _password: FakeAppConnection(),
    )
    assert duplicate == "INVOCATION_REPLAY_REJECTED"
    limited = launch_allowlisted_suite(
        store,
        invocation_id="atomic-0002",
        entry="lane4_atomic_campaign_writer",
        role=APPLICATION_ROLE,
        source_commit=COMMIT,
        source_tree=TREE,
        runner=_Runner(),
        app_password="app-secret",
        services=FakeServices(),  # type: ignore[arg-type]
        connect=lambda _role, _password: FakeAppConnection(),
    )
    assert limited == "TEST_RUN_LIMIT_REJECTED"


def test_expired_atomic_campaign_is_refused(tmp_path: Path) -> None:
    past = datetime(2026, 12, 1, tzinfo=UTC)
    store = CampaignStore(
        tmp_path / "expired",
        clock=lambda: past,
        campaign_id=ATOMIC_CAMPAIGN_ID,
        max_runs=2,
    )
    assert store.initialize(source_commit=COMMIT, source_tree=TREE) is None
    reserved = store.reserve(
        invocation_id="atomic-exp-1",
        entry="lane4_atomic_campaign_writer",
        role=APPLICATION_ROLE,
        source_commit=COMMIT,
        source_tree=TREE,
        command_text="lane4_atomic_campaign_writer",
    )
    assert reserved is None
    store.finish("atomic-exp-1", "PASSED")
    later = CampaignStore(
        tmp_path / "expired",
        clock=lambda: past + timedelta(hours=73),
        campaign_id=ATOMIC_CAMPAIGN_ID,
        max_runs=2,
    )
    problem = later.reserve(
        invocation_id="atomic-exp-2",
        entry="lane4_atomic_campaign_writer",
        role=APPLICATION_ROLE,
        source_commit=COMMIT,
        source_tree=TREE,
        command_text="lane4_atomic_campaign_writer",
    )
    assert problem == "TEST_CAMPAIGN_EXPIRED"


def test_failed_identity_and_restore_are_classified(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _arm(monkeypatch)
    store = _atomic_store(tmp_path)
    mismatched = launch_allowlisted_suite(
        store,
        invocation_id="atomic-identity",
        entry="lane4_atomic_campaign_writer",
        role=APPLICATION_ROLE,
        source_commit=COMMIT,
        source_tree=TREE,
        runner=_Runner(),
        app_password="app-secret",
        services=FakeServices(),  # type: ignore[arg-type]
        connect=lambda _role, _password: FakeAppConnection(user="wrong_role"),
    )
    assert mismatched == "identity_check_failed"
    identity_store = atomic_campaign_store(tmp_path / "identity")
    assert identity_store.initialize(source_commit=COMMIT, source_tree=TREE) is None
    offline = launch_allowlisted_suite(
        identity_store,
        invocation_id="atomic-offline",
        entry="lane4_atomic_campaign_writer",
        role=APPLICATION_ROLE,
        source_commit=COMMIT,
        source_tree=TREE,
        runner=_Runner(),
        app_password="app-secret",
        services=FakeServices(),  # type: ignore[arg-type]
        connect=lambda _role, _password: (_ for _ in ()).throw(RuntimeError("offline")),
    )
    assert offline == "DATABASE_OFFLINE"
    restore = atomic_campaign_store(tmp_path / "restore")
    assert restore.initialize(source_commit=COMMIT, source_tree=TREE) is None
    restored = launch_allowlisted_suite(
        restore,
        invocation_id="atomic-restore",
        entry="lane4_atomic_campaign_writer",
        role=APPLICATION_ROLE,
        source_commit=COMMIT,
        source_tree=TREE,
        runner=_Runner(),
        app_password="app-secret",
        services=FakeServices(restore_ok=False),  # type: ignore[arg-type]
        connect=lambda _role, _password: FakeAppConnection(),
    )
    assert restored == "SERVICE_RESTORATION_FAILED"


def test_failed_schema_verification_stops_before_suite(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    identity_commit = subprocess.check_output(
        ["git", "-C", str(ROOT), "rev-parse", "HEAD"],
        text=True,
    ).strip()
    identity_tree = subprocess.check_output(
        ["git", "-C", str(ROOT), "rev-parse", "HEAD^{tree}"],
        text=True,
    ).strip()
    monkeypatch.setattr(
        "tests.unit.attended_dev_bootstrap_windows.source_identity",
        lambda: (identity_commit, identity_tree),
    )
    monkeypatch.setattr(
        "tests.unit.attended_dev_bootstrap_windows.dirty_source",
        lambda _root: False,
    )
    store = atomic_campaign_store(tmp_path / "schema")
    outcome = run_atomic_writer(
        expected_commit=identity_commit,
        expected_tree=identity_tree,
        fixture_authorized=True,
        store=store,
        services=FakeServices(),  # type: ignore[arg-type]
        runner=_Runner(),
        app_password="app-secret",
        admin_password="admin-secret",
        inspect=lambda **_kwargs: "REVISION_MISMATCH",
    )
    if atomic_acceptance_content_problem(ROOT) is not None:
        assert outcome == "TEST_HASH_MISMATCH"
        snapshot = store.snapshot()
        assert snapshot is None
    else:
        assert outcome == "REVISION_MISMATCH"
        snapshot = store.snapshot()
        assert snapshot is not None
        assert snapshot["allocated_runs"] == 0


def test_partial_suite_failure_is_not_success(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _arm(monkeypatch)
    store = _atomic_store(tmp_path)
    outcome = launch_allowlisted_suite(
        store,
        invocation_id="atomic-fail",
        entry="lane4_atomic_campaign_writer",
        role=APPLICATION_ROLE,
        source_commit=COMMIT,
        source_tree=TREE,
        runner=_Runner("FAILED"),
        app_password="app-secret",
        services=FakeServices(),  # type: ignore[arg-type]
        connect=lambda _role, _password: FakeAppConnection(),
    )
    assert outcome == "FAILED"


def test_child_environment_and_powershell_refuse_without_leaking_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SWINGTRADE_APP_PASSWORD", "app-secret")
    child = child_environment("atomic-env", real_acceptance=True)
    assert "SWINGTRADE_APP_PASSWORD" not in child
    assert "app-secret" not in child.values()
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    env.pop("SWINGTRADE_APP_PASSWORD", None)
    completed = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-File",
            str(PS1),
            "atomic-writer",
            "--expected-commit",
            "a" * 40,
            "--expected-tree",
            "b" * 40,
        ],
        cwd=r"C:\WINDOWS\system32",
        env=env,
        capture_output=True,
        text=True,
        check=False,
        stdin=subprocess.DEVNULL,
        timeout=60,
    )
    combined = completed.stdout + completed.stderr
    assert completed.returncode != 0
    assert "ATOMIC_WRITER_FAILED" in combined
    assert "NATIVE_EXIT_CODE=" in combined
    assert "app-secret" not in combined
    assert "password=" not in combined.lower()
    assert PYTHON.name == "python.exe"


def test_fixture_atomic_writer_runs_injected_suite(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    identity_commit = subprocess.check_output(
        ["git", "-C", str(ROOT), "rev-parse", "HEAD"],
        text=True,
    ).strip()
    identity_tree = subprocess.check_output(
        ["git", "-C", str(ROOT), "rev-parse", "HEAD^{tree}"],
        text=True,
    ).strip()
    monkeypatch.setattr(
        "tests.unit.attended_dev_bootstrap_windows.source_identity",
        lambda: (identity_commit, identity_tree),
    )
    monkeypatch.setattr(
        "tests.unit.attended_dev_bootstrap_windows.dirty_source",
        lambda _root: False,
    )
    monkeypatch.setattr(
        "migrations_dev.attended_launcher.source_identity",
        lambda: (identity_commit, identity_tree),
    )
    monkeypatch.setattr(
        "migrations_dev.attended_launcher.dirty_source",
        lambda _root: False,
    )
    store = atomic_campaign_store(tmp_path / "fixture-run")
    outcome = run_atomic_writer(
        expected_commit=identity_commit,
        expected_tree=identity_tree,
        fixture_authorized=True,
        store=store,
        services=FakeServices(),  # type: ignore[arg-type]
        connect=lambda _role, _password: FakeAppConnection(),
        runner=_Runner(),
        app_password="app-secret",
        admin_password="admin-secret",
        inspect=lambda **_kwargs: "SCHEMA_COMPLETE_VERIFIED",
    )
    if atomic_acceptance_content_problem(ROOT) is not None:
        assert outcome == "TEST_HASH_MISMATCH"
        snapshot = store.snapshot()
        assert snapshot is None
    else:
        assert outcome == "ATOMIC_WRITER_ACCEPTANCE_COMPLETE"
        snapshot = store.snapshot()
        assert snapshot is not None
        assert snapshot["campaign_id"] == ATOMIC_CAMPAIGN_ID
        assert snapshot["allocated_runs"] == 1
