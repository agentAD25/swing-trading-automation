"""Authorization-record checks for the atomic-writer sitting. No 5433 writes."""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from migrations_dev.attended_app import atomic_campaign_store
from migrations_dev.attended_campaign import CampaignStore
from migrations_dev.attended_launcher import launch_allowlisted_suite
from migrations_dev.attended_plan import (
    ALLOWED_TEST_ENTRIES,
    ATOMIC_CAMPAIGN_ID,
    ATOMIC_WRITER_AUTHORIZED_BLOB,
    ATOMIC_WRITER_AUTHORIZED_COMMIT,
    ATOMIC_WRITER_AUTHORIZED_TREE,
    ATOMIC_WRITER_DENIED_SQL,
    ATOMIC_WRITER_PERMITTED_SQL,
    ATOMIC_WRITER_TEST_MODULE,
    ATOMIC_WRITER_TEST_NODES,
    MAX_TEST_HOURS,
    atomic_acceptance_content_problem,
    atomic_test_nodes_problem,
    atomic_writer_authorization_problem,
    atomic_writer_binding_problem,
    identity_problem,
    sql_attempt_problem,
)
from migrations_dev.attended_plan import (
    test_role_problem as role_problem,
)
from migrations_dev.plan import APPLICATION_ROLE, REQUIRED_SYSTEM_IDENTIFIER
from tests.unit.attended_dev_bootstrap_windows import run_atomic_writer
from tests.unit.test_attended_campaign_hardening import (
    FakeAppConnection,
    FakeServices,
    _arm,
    _Runner,
)

ROOT = Path(__file__).resolve().parents[2]
PS1 = ROOT / "tests" / "unit" / "attended_bootstrap_operator.ps1"
COMMIT = "a" * 40
TREE = "b" * 40


def _head() -> tuple[str, str]:
    commit = subprocess.check_output(
        ["git", "-C", str(ROOT), "rev-parse", "HEAD"],
        text=True,
    ).strip()
    tree = subprocess.check_output(
        ["git", "-C", str(ROOT), "rev-parse", "HEAD^{tree}"],
        text=True,
    ).strip()
    return commit, tree


def test_exact_authorized_implementation_is_accepted() -> None:
    commit, tree = _head()
    assert ATOMIC_WRITER_AUTHORIZED_COMMIT == "5595a5e5cf2d8b53054f0bcde5e8ed71346e0d95"
    assert ATOMIC_WRITER_AUTHORIZED_TREE == "e55c701b9a1befc0be51cfa8fe2b06cbc51b970b"
    assert ATOMIC_WRITER_AUTHORIZED_BLOB == "b84e99908dd4cc3261fe6b5a4cbe49830a5b4c48"
    assert atomic_writer_binding_problem() is None
    historical_blob = subprocess.check_output(
        [
            "git",
            "-C",
            str(ROOT),
            "rev-parse",
            f"{ATOMIC_WRITER_AUTHORIZED_COMMIT}:src/swingtrade/execution_ledger_paper.py",
        ],
        text=True,
    ).strip()
    assert historical_blob == ATOMIC_WRITER_AUTHORIZED_BLOB
    current_blob = subprocess.check_output(
        ["git", "-C", str(ROOT), "rev-parse", "HEAD:src/swingtrade/execution_ledger_paper.py"],
        text=True,
    ).strip()
    problem = atomic_writer_authorization_problem(
        ROOT,
        observed_commit=commit,
        observed_tree=tree,
    )
    if current_blob == ATOMIC_WRITER_AUTHORIZED_BLOB:
        assert problem is None
    else:
        assert problem == "TEST_HASH_MISMATCH"


def test_incorrect_source_sha_and_tree_are_refused() -> None:
    commit, tree = _head()
    assert (
        atomic_writer_authorization_problem(
            ROOT,
            observed_commit="c" * 40,
            observed_tree=tree,
        )
        == "SOURCE_MISMATCH"
    )
    assert (
        run_atomic_writer(expected_commit="c" * 40, expected_tree=tree)
        == "SOURCE_MISMATCH"
    )
    assert (
        run_atomic_writer(expected_commit=commit, expected_tree="d" * 40)
        == "SOURCE_MISMATCH"
    )
    assert (
        atomic_writer_authorization_problem(
            ROOT,
            observed_commit=commit,
            observed_tree="d" * 40,
        )
        == "SOURCE_MISMATCH"
    )


def test_changed_writer_blob_and_allowlist_are_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    commit, tree = _head()
    monkeypatch.setattr(
        "migrations_dev.attended_plan.ATOMIC_WRITER_AUTHORIZED_BLOB",
        "0" * 40,
    )
    assert (
        atomic_writer_authorization_problem(
            ROOT,
            observed_commit=commit,
            observed_tree=tree,
        )
        == "TEST_HASH_MISMATCH"
    )
    monkeypatch.setattr(
        "migrations_dev.attended_plan.ATOMIC_WRITER_AUTHORIZED_BLOB",
        ATOMIC_WRITER_AUTHORIZED_BLOB,
    )
    monkeypatch.setattr(
        "migrations_dev.attended_plan.ATOMIC_WRITER_TEST_NODES",
        ATOMIC_WRITER_TEST_NODES + ("test_unapproved_extra_node",),
    )
    assert atomic_test_nodes_problem(ROOT) == "UNAUTHORIZED_TEST_MODULE"


def test_wrong_campaign_database_identifier_and_role_are_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("migrations_dev.attended_plan.ATOMIC_CAMPAIGN_ID", "LANE4ATTND01")
    assert atomic_writer_binding_problem() == "CAMPAIGN_MISMATCH"
    monkeypatch.setattr("migrations_dev.attended_plan.ATOMIC_CAMPAIGN_ID", ATOMIC_CAMPAIGN_ID)
    assert (
        identity_problem(
            host="127.0.0.1",
            port=5433,
            database="swingtrade_receipt_test",
            role="swingtrade_migrator",
            system_identifier=REQUIRED_SYSTEM_IDENTIFIER,
        )
        == "TEST_DATABASE_REJECTED"
    )
    assert (
        identity_problem(
            host="127.0.0.1",
            port=5433,
            database="swingtrade_receipt_dev",
            role="swingtrade_migrator",
            system_identifier=1,
        )
        == "SYSTEM_IDENTIFIER_REJECTED"
    )
    assert role_problem("swingtrade_migrator") == "TEST_ROLE_REJECTED"
    assert role_problem(APPLICATION_ROLE) is None


def test_missing_authorization_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "migrations_dev.attended_plan.ATOMIC_WRITER_DECISION_RECORDED",
        False,
    )
    assert atomic_writer_binding_problem() == "AUTHORIZATION_MISSING"
    commit, tree = _head()
    assert (
        atomic_writer_authorization_problem(
            ROOT,
            observed_commit=commit,
            observed_tree=tree,
        )
        == "AUTHORIZATION_MISSING"
    )


def test_expired_limit_duplicate_and_uncertain_replay_are_refused(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _arm(monkeypatch)
    store = atomic_campaign_store(tmp_path / "once")
    assert store.initialize(source_commit=COMMIT, source_tree=TREE) is None
    first = launch_allowlisted_suite(
        store,
        invocation_id="atomic-auth-1",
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
        invocation_id="atomic-auth-1",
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
        invocation_id="atomic-auth-2",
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
    failed = atomic_campaign_store(tmp_path / "failed")
    assert failed.initialize(source_commit=COMMIT, source_tree=TREE) is None
    failed_first = launch_allowlisted_suite(
        failed,
        invocation_id="atomic-fail-1",
        entry="lane4_atomic_campaign_writer",
        role=APPLICATION_ROLE,
        source_commit=COMMIT,
        source_tree=TREE,
        runner=_Runner("FAILED"),
        app_password="app-secret",
        services=FakeServices(),  # type: ignore[arg-type]
        connect=lambda _role, _password: FakeAppConnection(),
    )
    assert failed_first == "FAILED"
    failed_replay = launch_allowlisted_suite(
        failed,
        invocation_id="atomic-fail-2",
        entry="lane4_atomic_campaign_writer",
        role=APPLICATION_ROLE,
        source_commit=COMMIT,
        source_tree=TREE,
        runner=_Runner(),
        app_password="app-secret",
        services=FakeServices(),  # type: ignore[arg-type]
        connect=lambda _role, _password: FakeAppConnection(),
    )
    assert failed_replay == "TEST_RUN_LIMIT_REJECTED"
    uncertain = atomic_campaign_store(tmp_path / "uncertain")
    assert uncertain.initialize(source_commit=COMMIT, source_tree=TREE) is None
    reserved = uncertain.reserve(
        invocation_id="atomic-unc-1",
        entry="lane4_atomic_campaign_writer",
        role=APPLICATION_ROLE,
        source_commit=COMMIT,
        source_tree=TREE,
        command_text="lane4_atomic_campaign_writer",
    )
    assert reserved is None
    uncertain.finish("atomic-unc-1", "INTERRUPTED")
    identity_commit, identity_tree = _head()
    monkeypatch.setattr(
        "tests.unit.attended_dev_bootstrap_windows.source_identity",
        lambda: (identity_commit, identity_tree),
    )
    monkeypatch.setattr(
        "tests.unit.attended_dev_bootstrap_windows.dirty_source",
        lambda _root: False,
    )
    replay = run_atomic_writer(
        expected_commit=identity_commit,
        expected_tree=identity_tree,
        fixture_authorized=True,
        store=uncertain,
        services=FakeServices(),  # type: ignore[arg-type]
        runner=_Runner(),
        app_password="app-secret",
        admin_password="admin-secret",
        inspect=lambda **_kwargs: "SCHEMA_COMPLETE_VERIFIED",
    )
    if atomic_acceptance_content_problem(ROOT) is not None:
        assert replay == "TEST_HASH_MISMATCH"
    else:
        assert replay == "UNCERTAIN_ATTEMPT_REPLAY_REJECTED"
    past = datetime(2026, 12, 1, tzinfo=UTC)
    expired = CampaignStore(
        tmp_path / "expired",
        clock=lambda: past,
        campaign_id=ATOMIC_CAMPAIGN_ID,
        max_runs=2,
    )
    assert expired.initialize(source_commit=COMMIT, source_tree=TREE) is None
    assert (
        expired.reserve(
            invocation_id="atomic-exp-1",
            entry="lane4_atomic_campaign_writer",
            role=APPLICATION_ROLE,
            source_commit=COMMIT,
            source_tree=TREE,
            command_text="lane4_atomic_campaign_writer",
        )
        is None
    )
    expired.finish("atomic-exp-1", "FAILED")
    later = CampaignStore(
        tmp_path / "expired",
        clock=lambda: past + timedelta(hours=MAX_TEST_HOURS + 1),
        campaign_id=ATOMIC_CAMPAIGN_ID,
        max_runs=2,
    )
    assert (
        later.reserve(
            invocation_id="atomic-exp-2",
            entry="lane4_atomic_campaign_writer",
            role=APPLICATION_ROLE,
            source_commit=COMMIT,
            source_tree=TREE,
            command_text="lane4_atomic_campaign_writer",
        )
        == "TEST_CAMPAIGN_EXPIRED"
    )


def test_destructive_sql_extra_nodes_and_scope_are_refused(tmp_path: Path) -> None:
    assert sql_attempt_problem("DELETE FROM order_intents") == "ARBITRARY_SQL_REJECTED"
    assert sql_attempt_problem("TRUNCATE order_intents") == "ARBITRARY_SQL_REJECTED"
    assert (
        sql_attempt_problem("CREATE TABLE campaign_probe (id integer)")
        == "ARBITRARY_SQL_REJECTED"
    )
    assert (
        sql_attempt_problem("ALTER TABLE order_intents ADD COLUMN probe integer")
        == "ARBITRARY_SQL_REJECTED"
    )
    assert "DELETE" in ATOMIC_WRITER_DENIED_SQL
    assert "TRUNCATE" in ATOMIC_WRITER_DENIED_SQL
    assert "DDL" in ATOMIC_WRITER_DENIED_SQL
    assert ATOMIC_WRITER_PERMITTED_SQL == (
        "SELECT_INSERT_LEDGER",
        "UPDATE_OUTBOX_ITEMS_ONLY",
        "SELECT_ALEMBIC_VERSION",
    )
    assert ALLOWED_TEST_ENTRIES["lane4_atomic_campaign_writer"] == ATOMIC_WRITER_TEST_MODULE
    assert atomic_test_nodes_problem(ROOT) is None
    assert len(ATOMIC_WRITER_TEST_NODES) == 17
    extra = launch_allowlisted_suite(
        CampaignStore(tmp_path / "extra"),
        invocation_id="atomic-extra",
        entry="lane4_atomic_campaign_writer",
        role=APPLICATION_ROLE,
        source_commit=COMMIT,
        source_tree=TREE,
        extra_args=("tests/unit/test_execution_ledger_paper.py",),
        runner=_Runner(),
    )
    assert extra == "UNAUTHORIZED_TEST_MODULE"


def test_preflight_does_not_consume_attempt_and_failure_is_nonzero(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    identity_commit, identity_tree = _head()
    monkeypatch.setattr(
        "tests.unit.attended_dev_bootstrap_windows.source_identity",
        lambda: (identity_commit, identity_tree),
    )
    monkeypatch.setattr(
        "tests.unit.attended_dev_bootstrap_windows.dirty_source",
        lambda _root: False,
    )
    store = atomic_campaign_store(tmp_path / "preflight")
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
    inspected = {"called": False}

    def _inspect(**_kwargs: object) -> str:
        inspected["called"] = True
        return "SCHEMA_COMPLETE_VERIFIED"

    monkeypatch.setattr(
        "tests.unit.attended_dev_bootstrap_windows.atomic_acceptance_content_problem",
        lambda _root: "TEST_HASH_MISMATCH",
    )
    hashed = run_atomic_writer(
        expected_commit=identity_commit,
        expected_tree=identity_tree,
        fixture_authorized=True,
        store=atomic_campaign_store(tmp_path / "hash-before-db"),
        services=FakeServices(),  # type: ignore[arg-type]
        runner=_Runner(),
        app_password="app-secret",
        admin_password="admin-secret",
        inspect=_inspect,
    )
    assert hashed == "TEST_HASH_MISMATCH"
    assert inspected["called"] is False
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
        capture_output=True,
        text=True,
        check=False,
        stdin=subprocess.DEVNULL,
        timeout=60,
    )
    combined = completed.stdout + completed.stderr
    assert completed.returncode != 0
    assert "ATOMIC_WRITER_FAILED" in combined
    assert "ATOMIC_WRITER_ACCEPTANCE_COMPLETE" not in combined
    assert "NATIVE_EXIT_CODE=" in combined
    assert "app-secret" not in combined
    assert "password=" not in combined.lower()
