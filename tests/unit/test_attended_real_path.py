"""High-fidelity offline tests for the attended Operator execution path."""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

from migrations_dev.attended_env import write_bootstrap_state
from migrations_dev.attended_plan import (
    ADMINISTRATIVE_ACTOR,
    DEDICATED_SERVICE,
    INVOCATION_AUTHORIZATION,
    PROTECTED_SERVICE,
)
from migrations_dev.attended_runtime import (
    GRANT_CONNECT_SQL,
    GRANT_CREATE_SQL,
    GRANT_USAGE_SQL,
    REVOKE_CONNECT_SQL,
    REVOKE_CREATE_SQL,
    REVOKE_USAGE_SQL,
    WindowsServiceBoundary,
    credential_problem,
    execute_production_bootstrap,
    exit_code_for,
    outcome_class,
)
from migrations_dev.plan import HEAD, REQUIRED_ROLE, REQUIRED_SYSTEM_IDENTIFIER

ROOT = Path(__file__).resolve().parents[2]
COMMIT = "a" * 40
TREE = "b" * 40
UNIT = ROOT / "tests" / "unit"
if str(UNIT) not in sys.path:
    sys.path.insert(0, str(UNIT))


class _Result:
    def __init__(
        self,
        row: tuple[object, ...] | None = None,
        rows: list[tuple[object, ...]] | None = None,
    ) -> None:
        self._row = row
        self._rows = rows or []

    def one(self) -> tuple[object, ...]:
        if self._row is None:
            raise AssertionError("one() was not staged")
        return self._row

    def fetchall(self) -> list[tuple[object, ...]]:
        return self._rows


class _Transaction:
    def __init__(self, *, fail_commit: bool = False) -> None:
        self.committed = False
        self.rolled_back = False
        self.fail_commit = fail_commit

    def commit(self) -> None:
        if self.fail_commit:
            raise RuntimeError("ambiguous commit")
        self.committed = True

    def rollback(self) -> None:
        self.rolled_back = True


class FakeConnection:
    def __init__(self, answers: dict[str, _Result], *, fail_commit: bool = False) -> None:
        self.answers = answers
        self.statements: list[str] = []
        self.transaction = _Transaction(fail_commit=fail_commit)
        self.closed = False
        self._in_transaction = False
        self._owned = False

    def execute(self, statement: object) -> _Result:
        sql = str(statement)
        self.statements.append(sql)
        self._in_transaction = True
        matched = ""
        chosen: _Result | None = None
        for key, result in self.answers.items():
            if key in sql and len(key) > len(matched):
                matched = key
                chosen = result
        if chosen is not None:
            return chosen
        return _Result(rows=[])

    def in_transaction(self) -> bool:
        return self._in_transaction

    def begin(self) -> _Transaction:
        if self._in_transaction and not self._owned:
            from sqlalchemy.exc import InvalidRequestError

            raise InvalidRequestError(
                "This connection has already initialized a SQLAlchemy Transaction"
            )
        self._in_transaction = True
        self._owned = True
        return self.transaction

    def commit(self) -> None:
        self._in_transaction = False
        self._owned = False

    def rollback(self) -> None:
        self._in_transaction = False
        self._owned = False

    def close(self) -> None:
        self.closed = True
        self._in_transaction = False
        self._owned = False


def _grant_rows() -> list[tuple[object, ...]]:
    rows: list[tuple[object, ...]] = []
    matrix = {
        "domain_events": ("SELECT", "INSERT"),
        "idempotency_records": ("SELECT", "INSERT"),
        "order_intents": ("SELECT", "INSERT"),
        "outbox_items": ("SELECT", "INSERT", "UPDATE"),
        "instruction_receipts": ("SELECT", "INSERT"),
        "alembic_version": ("SELECT",),
    }
    for table, privileges in matrix.items():
        for privilege in privileges:
            rows.append((table, privilege))
    return rows


def _empty_answers() -> dict[str, _Result]:
    return {
        "current_user": _Result(
            ("swingtrade_migrator", "swingtrade_receipt_dev", "127.0.0.1/32", 5433)
        ),
        "has_function_privilege": _Result((True,)),
        "system_identifier": _Result((REQUIRED_SYSTEM_IDENTIFIER,)),
        "has_database_privilege('swingtrade_migrator'": _Result((True, True, True)),
        "has_schema_privilege('swingtrade_app', 'public', 'CREATE')": _Result((False,)),
        "has_schema_privilege('swingtrade_app', 'public', 'USAGE')": _Result((False,)),
        "swingtrade_receipt_test": _Result((False,)),
        "to_regclass": _Result((None,)),
        "pg_class": _Result(rows=[]),
        "role_table_grants": _Result(rows=[]),
    }


def _migrated_answers() -> dict[str, _Result]:
    tables: list[tuple[object, ...]] = [
        ("domain_events",),
        ("idempotency_records",),
        ("order_intents",),
        ("outbox_items",),
        ("instruction_receipts",),
        ("alembic_version",),
    ]
    return {
        "current_user": _Result(
            ("swingtrade_migrator", "swingtrade_receipt_dev", "127.0.0.1/32", 5433)
        ),
        "has_function_privilege": _Result((True,)),
        "system_identifier": _Result((REQUIRED_SYSTEM_IDENTIFIER,)),
        "has_database_privilege('swingtrade_migrator'": _Result((True, True, True)),
        "has_schema_privilege('swingtrade_app', 'public', 'CREATE')": _Result((False,)),
        "has_schema_privilege('swingtrade_app', 'public', 'USAGE')": _Result((True,)),
        "swingtrade_receipt_test": _Result((False,)),
        "to_regclass": _Result(("alembic_version",)),
        "version_num": _Result((HEAD,)),
        "pg_class": _Result(rows=tables),
        "role_table_grants": _Result(rows=_grant_rows()),
    }


class _AdminConnection(FakeConnection):
    def commit(self) -> None:
        self._in_transaction = False
        self._owned = False


def _admin_answers(
    *,
    migrator_connect: bool = False,
    migrator_create: bool = False,
    tables: list[tuple[object, ...]] | None = None,
    revision_present: bool = False,
) -> dict[str, _Result]:
    return {
        "current_user": _Result(
            (ADMINISTRATIVE_ACTOR, "swingtrade_receipt_dev", "127.0.0.1/32", 5433)
        ),
        "has_function_privilege": _Result((True,)),
        "system_identifier": _Result((REQUIRED_SYSTEM_IDENTIFIER,)),
        "has_database_privilege('swingtrade_migrator'": _Result(
            (migrator_connect, migrator_connect or migrator_create, migrator_create)
        ),
        "to_regclass": _Result(("alembic_version",) if revision_present else (None,)),
        "version_num": _Result((HEAD,) if revision_present else (None,)),
        "pg_class": _Result(rows=[] if tables is None else tables),
        "role_table_grants": _Result(rows=_grant_rows() if revision_present else []),
        "has_schema_privilege('swingtrade_app', 'public', 'CREATE')": _Result((False,)),
        "has_schema_privilege('swingtrade_app', 'public', 'USAGE')": _Result(
            (True,) if revision_present else (False,)
        ),
    }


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
        self.protected_mutations = 0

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


class FakeFactory:
    def __init__(
        self,
        *,
        migrator_answers: dict[str, _Result] | None = None,
        fail_commit: bool = False,
        wrong_identifier: bool = False,
        admin_answers: dict[str, _Result] | None = None,
    ) -> None:
        self.roles: list[str] = []
        self.passwords_used = 0
        self.statements: list[str] = []
        self.fail_commit = fail_commit
        self.wrong_identifier = wrong_identifier
        self.migrator_answers = migrator_answers
        self.admin_answers = admin_answers
        self._migrator_opens = 0

    def __call__(self, role: str, password: str) -> FakeConnection:
        if password == "":
            raise AssertionError("empty password")
        self.roles.append(role)
        self.passwords_used += 1
        if role == ADMINISTRATIVE_ACTOR:
            connection = _AdminConnection(self.admin_answers or _admin_answers())
            original = connection.execute

            def execute(statement: object) -> object:
                self.statements.append(str(statement))
                return original(statement)

            connection.execute = execute  # type: ignore[method-assign, assignment]
            return connection
        self._migrator_opens += 1
        if self._migrator_opens <= 2:
            answers = dict(_empty_answers())
            if self.wrong_identifier:
                answers["system_identifier"] = _Result((1,))
            return FakeConnection(answers, fail_commit=self.fail_commit)
        answers = dict(self.migrator_answers or _migrated_answers())
        return FakeConnection(answers)


def _arm(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("migrations_dev.attended_runtime.source_identity", lambda: (COMMIT, TREE))
    monkeypatch.setattr("migrations_dev.attended_runtime.dirty_source", lambda _root: False)
    monkeypatch.setattr("migrations_dev.attended_env.source_identity", lambda: (COMMIT, TREE))
    monkeypatch.setattr("migrations_dev.attended_env.dirty_source", lambda _root: False)
    monkeypatch.setattr("migrations_dev.attended_env.cursor_environment", lambda: False)


def _run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    services: FakeServices | None = None,
    factory: FakeFactory | None = None,
    admin_password: str = "admin-secret",
    migrator_password: str = "migrator-secret",
    invocation_authorized: bool = True,
) -> tuple[str, FakeServices, FakeFactory]:
    _arm(monkeypatch)
    state = tmp_path / "bootstrap-state.txt"
    evidence = tmp_path / "bootstrap-evidence.jsonl"
    if not state.exists():
        write_bootstrap_state(state, "NOT_STARTED")
        evidence.write_text("", encoding="utf-8", newline="\n")
    bound = services or FakeServices()
    connections = factory or FakeFactory()
    outcome = execute_production_bootstrap(
        root=ROOT,
        expected_commit=COMMIT,
        expected_tree=TREE,
        attended=True,
        tty=True,
        invocation_authorized=invocation_authorized,
        admin_password=admin_password,
        migrator_password=migrator_password,
        services=bound,  # type: ignore[arg-type]
        connect=connections,
        state_path=state,
        evidence_path=evidence,
        upgrade=lambda _connection: None,
    )
    return outcome, bound, connections


def test_production_path_uses_credentials_starts_service_and_migrates(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    outcome, services, factory = _run(tmp_path, monkeypatch)
    assert outcome == "TRANSACTION_CLOSED"
    assert services.started is True
    assert services.stopped is True
    assert services.protected_mutations == 0
    assert factory.roles[0] == ADMINISTRATIVE_ACTOR
    assert REQUIRED_ROLE in factory.roles
    assert factory.passwords_used >= 3
    joined = " ".join(factory.statements)
    assert GRANT_CONNECT_SQL in joined
    assert GRANT_USAGE_SQL in joined
    assert GRANT_CREATE_SQL in joined
    assert REVOKE_CREATE_SQL in joined
    assert REVOKE_USAGE_SQL in joined
    assert REVOKE_CONNECT_SQL in joined
    evidence = (tmp_path / "bootstrap-evidence.jsonl").read_text(encoding="utf-8")
    assert "admin-secret" not in evidence
    assert "migrator-secret" not in evidence
    assert "postgresql+psycopg://" not in evidence
    assert INVOCATION_AUTHORIZATION in evidence


def test_missing_credentials_and_unused_detection() -> None:
    assert credential_problem("", "migrator-secret") == "CREDENTIAL_MISSING"
    assert credential_problem("same", "same") == "CREDENTIAL_REJECTED"


def test_missing_credentials_refuse_before_service_start(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    outcome, services, factory = _run(tmp_path, monkeypatch, admin_password="")
    assert outcome == "CREDENTIAL_MISSING"
    assert services.started is False
    assert factory.roles == []


def test_missing_invocation_authorization_refuses_before_service_start(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    outcome, services, factory = _run(tmp_path, monkeypatch, invocation_authorized=False)
    assert outcome == "AUTHORIZATION_MISSING"
    assert services.started is False
    assert factory.roles == []


def test_recovery_requires_unchanged_database_and_preserves_failure_evidence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from migrations_dev.attended_runtime import recover_unchanged_campaign

    _arm(monkeypatch)
    state = tmp_path / "bootstrap-state.txt"
    evidence = tmp_path / "bootstrap-evidence.jsonl"
    write_bootstrap_state(state, "FAILED_RECONCILIATION_REQUIRED")
    evidence.write_text(
        '{"outcome":"ATTENDANCE_CONFIRMATION_REJECTED"}\n',
        encoding="utf-8",
        newline="\n",
    )
    recovered = recover_unchanged_campaign(
        expected_commit=COMMIT,
        expected_tree=TREE,
        admin_password="admin-secret",
        services=FakeServices(),  # type: ignore[arg-type]
        connect=FakeFactory(),
        state_path=state,
        evidence_path=evidence,
    )
    assert recovered == "CAMPAIGN_RECOVERED"
    assert "status=NOT_STARTED" in state.read_text(encoding="utf-8")
    text = evidence.read_text(encoding="utf-8")
    assert "ATTENDANCE_CONFIRMATION_REJECTED" in text
    assert "CAMPAIGN_RECOVERED" in text
    blocked = tmp_path / "blocked"
    blocked.mkdir()
    blocked_state = blocked / "bootstrap-state.txt"
    blocked_evidence = blocked / "bootstrap-evidence.jsonl"
    write_bootstrap_state(blocked_state, "FAILED_RECONCILIATION_REQUIRED")
    blocked_evidence.write_text("", encoding="utf-8", newline="\n")
    refused = recover_unchanged_campaign(
        expected_commit=COMMIT,
        expected_tree=TREE,
        admin_password="admin-secret",
        services=FakeServices(),  # type: ignore[arg-type]
        connect=FakeFactory(
            admin_answers=_admin_answers(
                revision_present=True,
                tables=[
                    ("alembic_version",),
                    ("domain_events",),
                    ("idempotency_records",),
                    ("order_intents",),
                    ("outbox_items",),
                    ("instruction_receipts",),
                ],
            )
        ),
        state_path=blocked_state,
        evidence_path=blocked_evidence,
    )
    assert refused == "SCHEMA_COMPLETE_VERIFIED"
    assert "status=FAILED_RECONCILIATION_REQUIRED" in blocked_state.read_text(encoding="utf-8")
    privileged = tmp_path / "privileged"
    privileged.mkdir()
    privileged_state = privileged / "bootstrap-state.txt"
    privileged_evidence = privileged / "bootstrap-evidence.jsonl"
    write_bootstrap_state(privileged_state, "FAILED_RECONCILIATION_REQUIRED")
    privileged_evidence.write_text("", encoding="utf-8", newline="\n")
    remaining = recover_unchanged_campaign(
        expected_commit=COMMIT,
        expected_tree=TREE,
        admin_password="admin-secret",
        services=FakeServices(),  # type: ignore[arg-type]
        connect=FakeFactory(admin_answers=_admin_answers(migrator_connect=True)),
        state_path=privileged_state,
        evidence_path=privileged_evidence,
    )
    assert remaining == "TEMPORARY_PRIVILEGES_REMAIN"
    assert "status=FAILED_RECONCILIATION_REQUIRED" in privileged_state.read_text(encoding="utf-8")


def test_wrong_system_identifier_and_service_failures(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    outcome, _services, _factory = _run(
        tmp_path,
        monkeypatch,
        factory=FakeFactory(wrong_identifier=True),
    )
    assert outcome == "SYSTEM_IDENTIFIER_REJECTED"
    start_dir = tmp_path / "start"
    start_dir.mkdir()
    outcome, services, _factory = _run(
        start_dir,
        monkeypatch,
        services=FakeServices(start_ok=False),
    )
    assert outcome == "SERVICE_START_FAILED"
    assert services.started is True
    restore_dir = tmp_path / "restore"
    restore_dir.mkdir()
    outcome, services, _factory = _run(
        restore_dir,
        monkeypatch,
        services=FakeServices(restore_ok=False),
    )
    assert outcome == "SERVICE_RESTORATION_FAILED"
    assert services.stopped is True


def test_ambiguous_commit_replay_and_protected_service(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    outcome, services, _factory = _run(
        tmp_path,
        monkeypatch,
        factory=FakeFactory(fail_commit=True),
    )
    assert outcome == "FAILED_RECONCILIATION_REQUIRED"
    assert services.stopped is True
    replay = tmp_path / "replay"
    replay.mkdir()
    first, _services, _factory = _run(replay, monkeypatch)
    assert first == "TRANSACTION_CLOSED"
    second, services, factory = _run(replay, monkeypatch)
    assert second == "CAMPAIGN_REPLAY_REJECTED"
    assert factory.roles == []
    protected = tmp_path / "protected"
    protected.mkdir()
    outcome, services, factory = _run(
        protected,
        monkeypatch,
        services=FakeServices(protected=("Stopped", "Automatic")),
    )
    assert outcome == "PROTECTED_SERVICE_MODIFIED"
    assert services.started is False
    assert factory.roles == []


def test_privilege_setup_and_fresh_verification_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class BrokenGrant(FakeFactory):
        def __call__(self, role: str, password: str) -> FakeConnection:
            connection = super().__call__(role, password)
            if role == ADMINISTRATIVE_ACTOR and self.roles.count(ADMINISTRATIVE_ACTOR) == 1:
                def execute(statement: object) -> object:
                    raise RuntimeError("grant failed")

                connection.execute = execute  # type: ignore[method-assign, assignment]
            return connection

    outcome, services, _factory = _run(tmp_path, monkeypatch, factory=BrokenGrant())
    assert outcome == "PRIVILEGE_SETUP_FAILED"
    assert services.stopped is True
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    bad = dict(_migrated_answers())
    bad["version_num"] = _Result(("0003_durable_dry_run_observation",))
    outcome, _services, _factory = _run(
        fresh,
        monkeypatch,
        factory=FakeFactory(migrator_answers=bad),
    )
    assert outcome == "REVISION_MISMATCH"


def test_exit_codes_do_not_report_failure_as_success() -> None:
    assert exit_code_for("TRANSACTION_CLOSED") == 0
    assert exit_code_for("PREFLIGHT_DISPLAYED") == 0
    assert exit_code_for("PASSED") == 0
    assert exit_code_for("AUTHORIZATION_MISSING") != 0
    assert exit_code_for("FAILED_RECONCILIATION_REQUIRED") != 0
    assert exit_code_for("SERVICE_RESTORATION_FAILED") != 0
    assert exit_code_for("FAILED") != 0
    assert outcome_class("CREDENTIAL_MISSING") == "credential_failure"
    assert outcome_class("SYSTEM_IDENTIFIER_REJECTED") == "target_failure"
    assert outcome_class("PRIVILEGE_CLEANUP_FAILED") == "privilege_failure"
    assert outcome_class("REVISION_MISMATCH") == "schema_failure"
    assert outcome_class("FAILED_RECONCILIATION_REQUIRED") == "commit_uncertainty"
    assert outcome_class("SERVICE_RESTORATION_FAILED") == "service_restoration_failure"
    assert outcome_class("TEST_CAMPAIGN_EXPIRED") == "test_campaign_refusal"
    assert outcome_class("FAILED") == "test_assertion_failure"


def test_cli_bootstrap_failure_is_nonzero(monkeypatch: pytest.MonkeyPatch) -> None:
    windows = importlib.import_module("attended_dev_bootstrap_windows")
    monkeypatch.setattr(
        windows,
        "run_bootstrap",
        lambda: "DATABASE_CONNECTION_NOT_AUTHORIZED",
    )
    assert windows.main(["bootstrap"]) != 0
    monkeypatch.setattr(windows, "preflight", lambda: "UNATTENDED_BOOTSTRAP_REJECTED")
    assert windows.main(["preflight"]) != 0
    monkeypatch.setattr(windows, "run_bootstrap", lambda: "TRANSACTION_CLOSED")
    assert windows.main(["bootstrap"]) == 0


def test_production_call_graph_is_wired() -> None:
    runner = (ROOT / "tests/unit/attended_dev_bootstrap_windows.py").read_text(encoding="utf-8")
    runtime = (ROOT / "migrations_dev/attended_runtime.py").read_text(encoding="utf-8")
    env = (ROOT / "migrations_dev/attended_env.py").read_text(encoding="utf-8")
    launcher = (ROOT / "migrations_dev/attended_launcher.py").read_text(encoding="utf-8")
    assert "execute_production_bootstrap" in runner
    assert "getpass.getpass" in runner
    assert "admin_password" in runner
    assert "migrator_password" in runner
    assert "open_role_connection" in runtime
    assert "create_engine" in runtime
    assert "grant_temporary_migrator_privileges" in runtime
    assert "revoke_temporary_migrator_privileges" in runtime
    assert "start_dedicated" in runtime
    assert "stop_dedicated" in runtime
    assert "PROTECTED_SERVICE" in runtime
    assert "Start-Service -Name '{DEDICATED_SERVICE}'" in runtime
    assert "postgresql-x64-16" not in runtime.split("start_dedicated")[1][:400]
    assert "_run_alembic_upgrade" in env
    assert "campaign_claimed" in env
    assert "create_engine" in runtime
    assert "SWINGTRADE_APP_PASSWORD_STDIN" in launcher
    assert "STRIP_ENV_NAMES" in launcher
    assert "start_dedicated" in launcher
    assert "restore_dedicated_service" in launcher
    assert "defer_success_publication" in env
    assert "return outcome" not in runtime.split("SERVICE_START_FAILED")[1][:200]
    source = (ROOT / "src/swingtrade/execution_ledger_paper.py").read_text(encoding="utf-8")
    assert "authorizes_submission" in source
    assert "urlopen" not in source
    boundary = WindowsServiceBoundary()
    assert hasattr(boundary, "start_dedicated")
    assert hasattr(boundary, "stop_dedicated")
    bootstrap = runtime.split("def execute_production_bootstrap")[1]
    started = bootstrap.split('write_bootstrap_state(campaign, "STARTED")')[1]
    entered = started.split("finally:")[0]
    assert "return outcome" not in entered


def test_privilege_setup_failure_still_revokes_and_cannot_succeed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class PartialGrant(FakeFactory):
        def __call__(self, role: str, password: str) -> FakeConnection:
            connection = super().__call__(role, password)
            if role == ADMINISTRATIVE_ACTOR and self.roles.count(ADMINISTRATIVE_ACTOR) == 1:
                original = connection.execute

                def execute(statement: object) -> object:
                    sql = str(statement)
                    if GRANT_CREATE_SQL in sql:
                        raise RuntimeError("partial grant")
                    return original(statement)

                connection.execute = execute  # type: ignore[method-assign, assignment]
            return connection

    outcome, services, factory = _run(tmp_path, monkeypatch, factory=PartialGrant())
    assert outcome == "PRIVILEGE_SETUP_FAILED"
    assert services.stopped is True
    joined = " ".join(factory.statements)
    assert GRANT_CONNECT_SQL in joined
    assert REVOKE_CONNECT_SQL in joined
    state = (tmp_path / "bootstrap-state.txt").read_text(encoding="utf-8")
    assert "FAILED_RECONCILIATION_REQUIRED" in state
    evidence = (tmp_path / "bootstrap-evidence.jsonl").read_text(encoding="utf-8")
    assert "TRANSACTION_CLOSED" not in evidence
    replay, _services, replay_factory = _run(tmp_path, monkeypatch)
    assert replay == "CAMPAIGN_REPLAY_REJECTED"
    assert replay_factory.roles == []


def test_failed_revoke_and_cleanup_after_success_are_not_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class BrokenRevoke(FakeFactory):
        def __call__(self, role: str, password: str) -> FakeConnection:
            connection = super().__call__(role, password)
            if role == ADMINISTRATIVE_ACTOR and self.roles.count(ADMINISTRATIVE_ACTOR) > 1:
                def execute(statement: object) -> object:
                    raise RuntimeError("revoke failed")

                connection.execute = execute  # type: ignore[method-assign, assignment]
            return connection

    outcome, services, _factory = _run(tmp_path, monkeypatch, factory=BrokenRevoke())
    assert outcome == "PRIVILEGE_CLEANUP_FAILED"
    assert outcome != "TRANSACTION_CLOSED"
    assert services.stopped is True
    state = (tmp_path / "bootstrap-state.txt").read_text(encoding="utf-8")
    assert "COMMITTED_VERIFIED" not in state
    assert "FAILED_RECONCILIATION_REQUIRED" in state
    evidence = (tmp_path / "bootstrap-evidence.jsonl").read_text(encoding="utf-8")
    assert '"outcome":"TRANSACTION_CLOSED"' not in evidence.replace(" ", "")


def test_restoration_failure_overrides_success(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    outcome, _services, factory = _run(
        tmp_path,
        monkeypatch,
        services=FakeServices(restore_ok=False),
    )
    assert outcome == "SERVICE_RESTORATION_FAILED"
    joined = " ".join(factory.statements)
    assert REVOKE_CONNECT_SQL in joined
    state = (tmp_path / "bootstrap-state.txt").read_text(encoding="utf-8")
    assert "COMMITTED_VERIFIED" not in state


def test_service_start_failure_reconciles_without_success(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    outcome, services, factory = _run(
        tmp_path,
        monkeypatch,
        services=FakeServices(start_ok=False),
    )
    assert outcome == "SERVICE_START_FAILED"
    assert services.stopped is True
    assert factory.roles == []
    state = (tmp_path / "bootstrap-state.txt").read_text(encoding="utf-8")
    assert "FAILED_RECONCILIATION_REQUIRED" in state


def test_failed_migration_and_fresh_verification_revoke(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class BoomFactory(FakeFactory):
        def __call__(self, role: str, password: str) -> FakeConnection:
            connection = super().__call__(role, password)
            if role != ADMINISTRATIVE_ACTOR and self._migrator_opens == 2:
                def begin() -> object:
                    raise RuntimeError("migration failed")

                connection.begin = begin  # type: ignore[method-assign]
            return connection

    outcome, services, factory = _run(tmp_path, monkeypatch, factory=BoomFactory())
    assert outcome == "TRANSACTION_BEGIN_FAILED"
    assert services.stopped is True
    assert REVOKE_CONNECT_SQL in " ".join(factory.statements)
    upgrade_dir = tmp_path / "upgrade-fail"
    upgrade_dir.mkdir()
    write_bootstrap_state(upgrade_dir / "bootstrap-state.txt", "NOT_STARTED")
    (upgrade_dir / "bootstrap-evidence.jsonl").write_text("", encoding="utf-8", newline="\n")

    def boom_upgrade(_connection: object) -> None:
        raise RuntimeError("alembic failed")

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
        connect=FakeFactory(),
        state_path=upgrade_dir / "bootstrap-state.txt",
        evidence_path=upgrade_dir / "bootstrap-evidence.jsonl",
        upgrade=boom_upgrade,
    )
    assert outcome == "ALEMBIC_UPGRADE_FAILED"
    fresh = tmp_path / "fresh-fail"
    fresh.mkdir()
    bad = dict(_migrated_answers())
    bad["has_function_privilege"] = _Result((False,))
    outcome, _services, factory = _run(
        fresh,
        monkeypatch,
        factory=FakeFactory(migrator_answers=bad),
    )
    assert outcome == "SYSTEM_IDENTIFIER_UNAVAILABLE"
    assert REVOKE_CONNECT_SQL in " ".join(factory.statements)


def test_connection_open_failure_closes_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    disposed = {"value": False}

    class _Engine:
        def connect(self) -> object:
            raise RuntimeError("connect failed")

        def dispose(self) -> None:
            disposed["value"] = True

    monkeypatch.setattr(
        "sqlalchemy.create_engine",
        lambda *args, **kwargs: _Engine(),
    )
    from migrations_dev.attended_runtime import open_role_connection

    with pytest.raises(RuntimeError):
        open_role_connection("swingtrade_app", "app-secret")
    assert disposed["value"] is True


def test_insufficient_role_privilege_fails_closed() -> None:
    from migrations_dev.attended_runtime import verify_role_identity
    from migrations_dev.plan import DevSchemaRejected

    answers = {
        "current_user": _Result(
            ("swingtrade_app", "swingtrade_receipt_dev", "127.0.0.1/32", 5433)
        ),
        "has_function_privilege": _Result((False,)),
        "system_identifier": _Result((REQUIRED_SYSTEM_IDENTIFIER,)),
    }
    with pytest.raises(DevSchemaRejected) as raised:
        verify_role_identity(FakeConnection(answers), "swingtrade_app")
    assert raised.value.code == "SYSTEM_IDENTIFIER_UNAVAILABLE"


def test_unauthorized_account_fails_closed() -> None:
    from migrations_dev.attended_runtime import verify_role_identity
    from migrations_dev.plan import DevSchemaRejected

    answers = {
        "current_user": _Result(("postgres", "swingtrade_receipt_dev", "127.0.0.1/32", 5433)),
        "has_function_privilege": _Result((True,)),
        "system_identifier": _Result((REQUIRED_SYSTEM_IDENTIFIER,)),
    }
    with pytest.raises(DevSchemaRejected) as raised:
        verify_role_identity(FakeConnection(answers), "swingtrade_app")
    assert raised.value.code == "identity_check_failed"
