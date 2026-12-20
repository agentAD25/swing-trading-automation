"""Offline diagnostic and recovery classification tests. No real PostgreSQL."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from migrations_dev.attended_diagnostics import (
    classify_exception,
    evidence_is_secret_safe,
    last_diagnostic,
)
from migrations_dev.attended_env import write_bootstrap_state
from migrations_dev.attended_plan import ADMINISTRATIVE_ACTOR
from migrations_dev.attended_runtime import (
    execute_production_bootstrap,
    inspect_failed_campaign,
    outcome_class,
    recover_unchanged_campaign,
)
from migrations_dev.plan import REQUIRED_SYSTEM_IDENTIFIER

ROOT = Path(__file__).resolve().parents[2]
COMMIT = "a" * 40
TREE = "b" * 40
UNIT = ROOT / "tests" / "unit"
if str(UNIT) not in sys.path:
    sys.path.insert(0, str(UNIT))

from test_attended_real_path import (  # noqa: E402
    FakeFactory,
    FakeServices,
    _admin_answers,
    _arm,
)


class SqlStateError(Exception):
    def __init__(self, sqlstate: str) -> None:
        super().__init__("classified")
        self.sqlstate = sqlstate


class RaisingFactory:
    def __init__(self, error: BaseException, *, role: str | None = None) -> None:
        self.error = error
        self.role = role
        self.roles: list[str] = []
        self.inner = FakeFactory()

    def __call__(self, role: str, password: str) -> object:
        self.roles.append(role)
        if self.role is None or role == self.role:
            raise self.error
        return self.inner(role, password)


def _inspect(
    monkeypatch: pytest.MonkeyPatch,
    *,
    factory: object,
    services: FakeServices | None = None,
    admin_password: str = "admin-secret",
) -> str:
    monkeypatch.setattr(
        "migrations_dev.attended_runtime.observed_windows_identity_problem",
        lambda: None,
    )
    return inspect_failed_campaign(
        admin_password=admin_password,
        services=services or FakeServices(),  # type: ignore[arg-type]
        connect=factory,  # type: ignore[arg-type]
    )


def test_incorrect_administrative_password_is_authentication_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    outcome = _inspect(monkeypatch, factory=RaisingFactory(SqlStateError("28P01")))
    assert outcome == "AUTHENTICATION_FAILED"
    assert outcome_class(outcome) == "credential_failure"
    diagnostic = last_diagnostic()
    assert diagnostic is not None
    assert diagnostic.stage == "admin_authentication"
    assert diagnostic.postgresql_authentication == "false"
    assert diagnostic.campaign_state_changed == "false"


def test_missing_role_is_classified(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    outcome = _inspect(monkeypatch, factory=RaisingFactory(SqlStateError("28000")))
    assert outcome == "ROLE_MISSING"
    diagnostic = last_diagnostic()
    assert diagnostic is not None
    assert diagnostic.classification == "ROLE_MISSING"


def test_database_offline_is_classified(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    outcome = _inspect(monkeypatch, factory=RaisingFactory(ConnectionRefusedError()))
    assert outcome == "DATABASE_OFFLINE"


def test_identity_mismatch_is_classified(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    answers = _admin_answers()
    answers["system_identifier"] = type(answers["system_identifier"])((1,))
    outcome = _inspect(
        monkeypatch,
        factory=FakeFactory(admin_answers=answers),
    )
    assert outcome == "SYSTEM_IDENTIFIER_REJECTED"
    diagnostic = last_diagnostic()
    assert diagnostic is not None
    assert diagnostic.postgresql_authentication == "true"
    assert diagnostic.identity_verified == "false"


def test_missing_pg_control_system_privilege_is_classified(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    answers = _admin_answers()
    answers["has_function_privilege"] = type(answers["has_function_privilege"])((False,))
    outcome = _inspect(monkeypatch, factory=FakeFactory(admin_answers=answers))
    assert outcome == "SYSTEM_IDENTIFIER_UNAVAILABLE"


def test_schema_inventory_query_error_is_classified(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class InventoryBoom(FakeFactory):
        def __call__(self, role: str, password: str) -> object:
            connection = super().__call__(role, password)
            original = connection.execute

            def execute(statement: object) -> object:
                if "to_regclass" in str(statement):
                    raise RuntimeError("inventory")
                return original(statement)

            connection.execute = execute  # type: ignore[method-assign]
            return connection

    outcome = _inspect(monkeypatch, factory=InventoryBoom())
    assert outcome == "INVENTORY_QUERY_FAILED"
    diagnostic = last_diagnostic()
    assert diagnostic is not None
    assert diagnostic.identity_verified == "true"
    assert diagnostic.inventory_completed == "false"


def test_temporary_privilege_residue_stops_recovery(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _arm(monkeypatch)
    monkeypatch.setattr(
        "migrations_dev.attended_runtime.observed_windows_identity_problem",
        lambda: None,
    )
    state = tmp_path / "bootstrap-state.txt"
    evidence = tmp_path / "bootstrap-evidence.jsonl"
    write_bootstrap_state(state, "FAILED_RECONCILIATION_REQUIRED")
    evidence.write_text("", encoding="utf-8", newline="\n")
    outcome = recover_unchanged_campaign(
        expected_commit=COMMIT,
        expected_tree=TREE,
        admin_password="admin-secret",
        services=FakeServices(),  # type: ignore[arg-type]
        connect=FakeFactory(admin_answers=_admin_answers(migrator_connect=True)),
        state_path=state,
        evidence_path=evidence,
    )
    assert outcome == "TEMPORARY_PRIVILEGES_REMAIN"
    assert "FAILED_RECONCILIATION_REQUIRED" in state.read_text(encoding="utf-8")


def test_service_start_refusal_is_classified(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    outcome = _inspect(
        monkeypatch,
        factory=FakeFactory(),
        services=FakeServices(start_ok=False),
    )
    assert outcome == "SERVICE_START_FAILED"


def test_service_restoration_failure_overrides_inspection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    outcome = _inspect(
        monkeypatch,
        factory=FakeFactory(),
        services=FakeServices(restore_ok=False),
    )
    assert outcome == "SERVICE_RESTORATION_FAILED"
    diagnostic = last_diagnostic()
    assert diagnostic is not None
    assert diagnostic.service_restoration == "false"


def test_unchanged_database_recovery_preserves_evidence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _arm(monkeypatch)
    monkeypatch.setattr(
        "migrations_dev.attended_runtime.observed_windows_identity_problem",
        lambda: None,
    )
    state = tmp_path / "bootstrap-state.txt"
    evidence = tmp_path / "bootstrap-evidence.jsonl"
    write_bootstrap_state(state, "FAILED_RECONCILIATION_REQUIRED")
    evidence.write_text(
        '{"outcome":"ATTENDANCE_CONFIRMATION_REJECTED"}\n',
        encoding="utf-8",
        newline="\n",
    )
    outcome = recover_unchanged_campaign(
        expected_commit=COMMIT,
        expected_tree=TREE,
        admin_password="admin-secret",
        services=FakeServices(),  # type: ignore[arg-type]
        connect=FakeFactory(),
        state_path=state,
        evidence_path=evidence,
    )
    assert outcome == "CAMPAIGN_RECOVERED"
    text = evidence.read_text(encoding="utf-8")
    assert "ATTENDANCE_CONFIRMATION_REJECTED" in text
    assert "DATABASE_UNCHANGED" in text
    assert "CAMPAIGN_RECOVERED" in text
    assert "status=NOT_STARTED" in state.read_text(encoding="utf-8")


def test_partial_schema_stops_recovery(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _arm(monkeypatch)
    monkeypatch.setattr(
        "migrations_dev.attended_runtime.observed_windows_identity_problem",
        lambda: None,
    )
    state = tmp_path / "bootstrap-state.txt"
    evidence = tmp_path / "bootstrap-evidence.jsonl"
    write_bootstrap_state(state, "FAILED_RECONCILIATION_REQUIRED")
    evidence.write_text("", encoding="utf-8", newline="\n")
    outcome = recover_unchanged_campaign(
        expected_commit=COMMIT,
        expected_tree=TREE,
        admin_password="admin-secret",
        services=FakeServices(),  # type: ignore[arg-type]
        connect=FakeFactory(
            admin_answers=_admin_answers(
                revision_present=True,
                tables=[("alembic_version",), ("domain_events",)],
            )
        ),
        state_path=state,
        evidence_path=evidence,
    )
    assert outcome in {"UNEXPECTED_OBJECTS", "REVISION_MISMATCH"}
    assert "FAILED_RECONCILIATION_REQUIRED" in state.read_text(encoding="utf-8")


def test_replay_rejection_does_not_open_connections(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _arm(monkeypatch)
    state = tmp_path / "bootstrap-state.txt"
    evidence = tmp_path / "bootstrap-evidence.jsonl"
    write_bootstrap_state(state, "COMMITTED_VERIFIED")
    evidence.write_text("", encoding="utf-8", newline="\n")
    factory = FakeFactory()
    outcome = execute_production_bootstrap(
        root=ROOT,
        expected_commit=COMMIT,
        expected_tree=TREE,
        attended=True,
        tty=True,
        invocation_authorized=True,
        admin_password="admin-secret",
        migrator_password="migrator-secret",
        services=FakeServices(),  # type: ignore[arg-type]
        connect=factory,
        state_path=state,
        evidence_path=evidence,
        upgrade=lambda _connection: None,
    )
    assert outcome == "CAMPAIGN_REPLAY_REJECTED"
    assert factory.roles == []


def test_bootstrap_migrator_authentication_failure_is_not_commit_uncertainty(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _arm(monkeypatch)
    state = tmp_path / "bootstrap-state.txt"
    evidence = tmp_path / "bootstrap-evidence.jsonl"
    write_bootstrap_state(state, "NOT_STARTED")
    evidence.write_text("", encoding="utf-8", newline="\n")
    outcome = execute_production_bootstrap(
        root=ROOT,
        expected_commit=COMMIT,
        expected_tree=TREE,
        attended=True,
        tty=True,
        invocation_authorized=True,
        admin_password="admin-secret",
        migrator_password="migrator-secret",
        services=FakeServices(),  # type: ignore[arg-type]
        connect=RaisingFactory(SqlStateError("28P01"), role="swingtrade_migrator"),
        state_path=state,
        evidence_path=evidence,
        upgrade=lambda _connection: None,
    )
    assert outcome == "AUTHENTICATION_FAILED"
    assert outcome_class(outcome) != "commit_uncertainty"
    text = evidence.read_text(encoding="utf-8")
    assert "AUTHENTICATION_FAILED" in text
    assert "admin-secret" not in text
    assert "migrator-secret" not in text


def test_authentication_and_diagnostic_secret_redaction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    leaked = RuntimeError("password=admin-secret postgresql+psycopg://hidden")
    outcome = _inspect(monkeypatch, factory=RaisingFactory(leaked))
    diagnostic = last_diagnostic()
    assert diagnostic is not None
    printed = "\n".join(diagnostic.lines())
    assert "admin-secret" not in printed
    assert "postgresql+psycopg://" not in printed
    assert "password=admin-secret" not in printed
    assert evidence_is_secret_safe(printed)
    assert outcome != "FAILED_RECONCILIATION_REQUIRED"
    assert classify_exception(leaked, stage="admin_authentication") == (
        "DATABASE_CONNECTION_FAILED"
    )
    assert REQUIRED_SYSTEM_IDENTIFIER == 7707684291752896980
    assert ADMINISTRATIVE_ACTOR == "swingtrade_cluster_admin"


def test_sqlalchemy_2_autobegin_blocks_begin_until_read_transaction_ends() -> None:
    from sqlalchemy import create_engine, text
    from sqlalchemy.exc import InvalidRequestError

    from migrations_dev.attended_env import release_read_transaction
    from migrations_dev.env import begin_owned

    engine = create_engine("sqlite://")
    connection = engine.connect()
    try:
        connection.execute(text("SELECT 1"))
        assert connection.in_transaction() is True
        try:
            connection.begin()
            raise AssertionError("begin() succeeded after autobegin")
        except InvalidRequestError:
            pass
        release_read_transaction(connection)
        assert connection.in_transaction() is False
        owned = begin_owned(connection)
        connection.execute(text("SELECT 1"))
        owned._transaction.rollback()
    finally:
        connection.close()
        engine.dispose()


def test_uncommitted_write_rolls_back_on_close_and_commit_is_visible() -> None:
    from sqlalchemy import create_engine, text

    engine = create_engine("sqlite://")
    with engine.begin() as setup:
        setup.execute(text("CREATE TABLE t (id integer)"))
    writer = engine.connect()
    writer.execute(text("INSERT INTO t VALUES (1)"))
    writer.close()
    with engine.connect() as check:
        assert check.execute(text("SELECT count(*) FROM t")).scalar() == 0
    writer = engine.connect()
    writer.execute(text("INSERT INTO t VALUES (2)"))
    writer.commit()
    writer.close()
    with engine.connect() as check:
        assert check.execute(text("SELECT count(*) FROM t")).scalar() == 1
    engine.dispose()


def test_invalid_schema_name_is_not_classified_as_unexpected_objects() -> None:
    error = SqlStateError("3F000")
    named = type("InvalidSchemaName", (Exception,), {})("classified")
    named.sqlstate = "3F000"  # type: ignore[attr-defined]
    assert classify_exception(error, stage="alembic_upgrade") == "SCHEMA_NOT_SELECTED"
    assert classify_exception(named, stage="alembic_upgrade") == "SCHEMA_NOT_SELECTED"
    assert outcome_class("SCHEMA_NOT_SELECTED") == "schema_failure"
