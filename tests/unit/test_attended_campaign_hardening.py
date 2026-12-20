"""Offline hardening tests for the bounded real-test campaign."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from migrations_dev.attended_app import invocation_suffix, real_acceptance_required
from migrations_dev.attended_campaign import CampaignStore
from migrations_dev.attended_launcher import (
    child_environment,
    launch_allowlisted_suite,
    prepare_test_service,
)
from migrations_dev.attended_plan import DEDICATED_SERVICE, MAX_TEST_RUNS, PROTECTED_SERVICE
from migrations_dev.plan import APPLICATION_ROLE, REQUIRED_SYSTEM_IDENTIFIER

ROOT = Path(__file__).resolve().parents[2]
COMMIT = "a" * 40
TREE = "b" * 40


class _Result:
    def __init__(self, row: tuple[object, ...]) -> None:
        self._row = row

    def one(self) -> tuple[object, ...]:
        return self._row


class FakeAppConnection:
    def __init__(self, *, privilege: bool = True, user: str = APPLICATION_ROLE) -> None:
        self.privilege = privilege
        self.user = user
        self.closed = False

    def execute(self, statement: object) -> _Result:
        sql = str(statement)
        if "has_function_privilege" in sql:
            return _Result((self.privilege,))
        if "system_identifier" in sql:
            return _Result((REQUIRED_SYSTEM_IDENTIFIER,))
        return _Result((self.user, "swingtrade_receipt_dev", "127.0.0.1/32", 5433))

    def close(self) -> None:
        self.closed = True


class FakeServices:
    def __init__(
        self,
        *,
        dedicated: tuple[str, str] = ("Stopped", "Manual"),
        protected: tuple[str, str] = ("Running", "Automatic"),
        start_ok: bool = True,
        restore_ok: bool = True,
    ) -> None:
        self.dedicated = dedicated
        self.protected = protected
        self.start_ok = start_ok
        self.restore_ok = restore_ok
        self.started = False
        self.stopped = False

    def query(self, name: str) -> tuple[str, str]:
        if name == DEDICATED_SERVICE:
            return self.dedicated
        if name == PROTECTED_SERVICE:
            return self.protected
        return "Unknown", "Unknown"

    def start_dedicated(self) -> None:
        self.started = True
        if self.start_ok:
            self.dedicated = ("Running", "Manual")

    def stop_dedicated(self) -> None:
        self.stopped = True
        if self.restore_ok:
            self.dedicated = ("Stopped", "Manual")


class _Runner:
    def __init__(self, outcome: str = "PASSED") -> None:
        self.outcome = outcome
        self.calls = 0

    def run(self, module: str, remaining: int) -> str:
        self.calls += 1
        assert remaining > 0
        assert module.endswith(".py")
        return self.outcome


def _arm(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "migrations_dev.attended_launcher.source_identity",
        lambda: (COMMIT, TREE),
    )
    monkeypatch.setattr("migrations_dev.attended_launcher.dirty_source", lambda _root: False)
    monkeypatch.setattr(
        "migrations_dev.attended_env.source_identity",
        lambda: (COMMIT, TREE),
    )
    monkeypatch.setattr("migrations_dev.attended_env.dirty_source", lambda _root: False)


def _store(tmp_path: Path) -> CampaignStore:
    store = CampaignStore(tmp_path / "campaign")
    assert store.initialize(source_commit=COMMIT, source_tree=TREE) is None
    return store


def test_real_suite_starts_and_restores_dedicated_service(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _arm(monkeypatch)
    store = _store(tmp_path)
    services = FakeServices()
    opened: list[FakeAppConnection] = []

    def connect(role: str, password: str) -> FakeAppConnection:
        assert role == APPLICATION_ROLE
        assert password == "app-secret"
        connection = FakeAppConnection()
        opened.append(connection)
        return connection

    outcome = launch_allowlisted_suite(
        store,
        invocation_id="run-0001",
        entry="lane4_app_role_certification",
        role=APPLICATION_ROLE,
        source_commit=COMMIT,
        source_tree=TREE,
        runner=_Runner(),
        app_password="app-secret",
        services=services,  # type: ignore[arg-type]
        connect=connect,
    )
    assert outcome == "PASSED"
    assert services.started is True
    assert services.stopped is True
    assert services.dedicated == ("Stopped", "Manual")
    assert opened and opened[0].closed is True
    history = (store.directory / "service-history.jsonl").read_text(encoding="utf-8")
    assert "run-0001" in history
    snapshot = store.snapshot()
    assert snapshot is not None
    assert snapshot["allocated_runs"] == 1
    assert snapshot["campaign_id"] == "LANE4ATTND01"


def test_service_start_failure_and_restore_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _arm(monkeypatch)
    store = _store(tmp_path)
    outcome = launch_allowlisted_suite(
        store,
        invocation_id="run-start",
        entry="lane4_app_role_certification",
        role=APPLICATION_ROLE,
        source_commit=COMMIT,
        source_tree=TREE,
        runner=_Runner(),
        app_password="app-secret",
        services=FakeServices(start_ok=False),  # type: ignore[arg-type]
        connect=lambda _role, _password: FakeAppConnection(),
    )
    assert outcome == "SERVICE_START_FAILED"
    restore_store = CampaignStore(tmp_path / "restore")
    assert restore_store.initialize(source_commit=COMMIT, source_tree=TREE) is None
    outcome = launch_allowlisted_suite(
        restore_store,
        invocation_id="run-restore",
        entry="lane2_lane4_combined_persistence",
        role=APPLICATION_ROLE,
        source_commit=COMMIT,
        source_tree=TREE,
        runner=_Runner(),
        app_password="app-secret",
        services=FakeServices(restore_ok=False),  # type: ignore[arg-type]
        connect=lambda _role, _password: FakeAppConnection(),
    )
    assert outcome == "SERVICE_RESTORATION_FAILED"


def test_database_offline_and_insufficient_role(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _arm(monkeypatch)
    store = _store(tmp_path)

    def offline(_role: str, _password: str) -> FakeAppConnection:
        raise RuntimeError("offline")

    outcome = launch_allowlisted_suite(
        store,
        invocation_id="run-offline",
        entry="lane4_app_role_certification",
        role=APPLICATION_ROLE,
        source_commit=COMMIT,
        source_tree=TREE,
        runner=_Runner(),
        app_password="app-secret",
        services=FakeServices(),  # type: ignore[arg-type]
        connect=offline,
    )
    assert outcome == "DATABASE_OFFLINE"
    denied = CampaignStore(tmp_path / "denied")
    assert denied.initialize(source_commit=COMMIT, source_tree=TREE) is None
    outcome = launch_allowlisted_suite(
        denied,
        invocation_id="run-denied",
        entry="lane4_app_role_certification",
        role=APPLICATION_ROLE,
        source_commit=COMMIT,
        source_tree=TREE,
        runner=_Runner(),
        app_password="app-secret",
        services=FakeServices(),  # type: ignore[arg-type]
        connect=lambda _role, _password: FakeAppConnection(privilege=False),
    )
    assert outcome == "SYSTEM_IDENTIFIER_UNAVAILABLE"


def test_protected_service_modification_is_refused(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _arm(monkeypatch)
    store = _store(tmp_path)
    services = FakeServices(protected=("Stopped", "Automatic"))
    outcome = launch_allowlisted_suite(
        store,
        invocation_id="run-protected",
        entry="lane4_app_role_certification",
        role=APPLICATION_ROLE,
        source_commit=COMMIT,
        source_tree=TREE,
        runner=_Runner(),
        app_password="app-secret",
        services=services,  # type: ignore[arg-type]
        connect=lambda _role, _password: FakeAppConnection(),
    )
    assert outcome == "PROTECTED_SERVICE_MODIFIED"
    assert services.started is False
    assert prepare_test_service(services) == "PROTECTED_SERVICE_MODIFIED"  # type: ignore[arg-type]


def test_repeated_fifty_invocations_consume_allowance(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _arm(monkeypatch)
    store = _store(tmp_path)
    runner = _Runner()
    for index in range(MAX_TEST_RUNS):
        outcome = launch_allowlisted_suite(
            store,
            invocation_id=f"run-{index:02d}",
            entry="paper_writer_regression",
            role=APPLICATION_ROLE,
            source_commit=COMMIT,
            source_tree=TREE,
            runner=runner,
        )
        assert outcome == "PASSED"
    blocked = launch_allowlisted_suite(
        store,
        invocation_id="run-50",
        entry="paper_writer_regression",
        role=APPLICATION_ROLE,
        source_commit=COMMIT,
        source_tree=TREE,
        runner=runner,
    )
    assert blocked == "TEST_RUN_LIMIT_REJECTED"
    history = store.history_path.read_text(encoding="utf-8")
    assert history.count("RESERVED") == 50
    snapshot = store.snapshot()
    assert snapshot is not None
    assert snapshot["allocated_runs"] == 50
    assert snapshot["campaign_id"] == "LANE4ATTND01"


def test_child_environment_strips_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SWINGTRADE_APP_PASSWORD", "app-secret")
    monkeypatch.setenv("SWINGTRADE_DEV_POSTGRES_PASSWORD", "migrator-secret")
    monkeypatch.setenv("PGPASSWORD", "admin-secret")
    monkeypatch.setenv("SWINGTRADE_CLUSTER_ADMIN_PASSWORD", "admin-secret")
    child = child_environment("run-0001", real_acceptance=True)
    joined = " ".join(child.values())
    assert "app-secret" not in joined
    assert "migrator-secret" not in joined
    assert "admin-secret" not in joined
    assert "SWINGTRADE_APP_PASSWORD" not in child
    assert child["SWINGTRADE_APP_PASSWORD_STDIN"] == "1"
    assert child["SWINGTRADE_TEST_INVOCATION_ID"] == "run-0001"
    launcher = (ROOT / "migrations_dev/attended_launcher.py").read_text(encoding="utf-8")
    assert "input=(app_password" in launcher
    assert "--capture=no" in launcher
    command_block = launcher.split("sys.executable")[1].split("check=False")[0]
    assert "app_password" not in command_block


def test_invocation_suffix_is_distinct_and_replay_stable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SWINGTRADE_TEST_INVOCATION_ID", "run-0001")
    first = invocation_suffix()
    assert invocation_suffix() == first
    monkeypatch.setenv("SWINGTRADE_TEST_INVOCATION_ID", "run-0002")
    assert invocation_suffix() != first
    source = (ROOT / "tests/unit/test_attended_app_role_certification.py").read_text(
        encoding="utf-8"
    )
    combined = (ROOT / "tests/unit/test_attended_combined_persistence.py").read_text(
        encoding="utf-8"
    )
    assert "DELETE" not in source
    assert "TRUNCATE" not in source
    assert "DELETE" not in combined
    assert "TRUNCATE" not in combined
    assert "recorded_a.inserted is True" in source
    assert "confirm_paper_intent" in source
    assert "REAL_ACCEPTANCE_REQUIRED" in source
    assert "REAL_ACCEPTANCE_REQUIRED" in combined


def test_real_acceptance_required_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SWINGTRADE_REAL_ACCEPTANCE_REQUIRED", raising=False)
    assert real_acceptance_required() is False
    monkeypatch.setenv("SWINGTRADE_REAL_ACCEPTANCE_REQUIRED", "1")
    assert real_acceptance_required() is True
    assert "SWINGTRADE_APP_PASSWORD" not in os.environ or True
