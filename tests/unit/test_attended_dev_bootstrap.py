"""Offline attended-bootstrap and bounded-campaign tests. No real PostgreSQL."""

from __future__ import annotations

import hashlib
import json
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from migrations_dev.attended_campaign import CampaignStore
from migrations_dev.attended_env import invoke_attended_bootstrap, write_bootstrap_state
from migrations_dev.attended_launcher import (
    activate_test_campaign,
    launch_allowlisted_suite,
    refuse_campaign_state_write,
    routine_campaign_capabilities,
)
from migrations_dev.attended_plan import (
    ALLOWED_TEST_ENTRIES,
    ATTENDED_BOOTSTRAP_AUTHORIZED,
    ATTENDED_POLICY_ACCEPTED,
    ATTENDED_PRIVILEGE_AUTHORIZED,
    ATTENDED_TEST_CAMPAIGN_AUTHORIZED,
    CAMPAIGN_ID,
    MAX_TEST_RUNS,
    REDUCED_ASSURANCE,
    application_grant_problem,
    identity_problem,
    sql_attempt_problem,
    standing_deny_problem,
    target_problem,
)
from migrations_dev.env import invoke_development_environment
from migrations_dev.plan import (
    APPROACH_B_TRUST_ANCHOR_MODULUS,
    CAMPAIGN_STATE_PATH,
    DATABASE_EXECUTION_EFFECTIVE,
    GRANT_SQL,
    HEAD,
    REQUIRED_SYSTEM_IDENTIFIER,
    STAGE_E_CERTIFIED,
    TRUST_ANCHOR_MODULUS,
    committed_schema_grant_state,
    execution_attestation_problem,
    migration_content_problem,
    observed_application_grant_problem,
)

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 19, 18, 0, tzinfo=UTC)
ACCEPTED_URL = "postgresql+psycopg://swingtrade_migrator@127.0.0.1:5433/swingtrade_receipt_dev"
FIXTURE = "DISPOSABLE_TEST_FIXTURE"
COMMIT = "a" * 40
TREE = "b" * 40
SIGNING_SHA256 = "f2558134dad5db614a7c1e9100c6d0b64358831ffeaffdd9bb5adc4b93135486"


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

    def execute(self, statement: object) -> _Result:
        sql = str(statement)
        self.statements.append(sql)
        for key, result in self.answers.items():
            if key in sql:
                return result
        return _Result(rows=[])

    def begin(self) -> _Transaction:
        return self.transaction

    def close(self) -> None:
        self.closed = True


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


def _arm(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "migrations_dev.attended_env.source_identity",
        lambda: (COMMIT, TREE),
    )
    monkeypatch.setattr("migrations_dev.attended_env.dirty_source", lambda _root: False)
    monkeypatch.setattr(
        "migrations_dev.attended_launcher.source_identity",
        lambda: (COMMIT, TREE),
    )
    monkeypatch.setattr("migrations_dev.attended_launcher.dirty_source", lambda _root: False)


def _invoke(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    **overrides: object,
) -> str:
    _arm(monkeypatch)
    state = tmp_path / "bootstrap-state.txt"
    evidence = tmp_path / "bootstrap-evidence.jsonl"
    if not state.exists():
        write_bootstrap_state(state, "NOT_STARTED")
        evidence.write_text("", encoding="utf-8", newline="\n")
    arguments: dict[str, object] = {
        "root": ROOT,
        "expected_commit": COMMIT,
        "expected_tree": TREE,
        "target_url": ACCEPTED_URL,
        "attended": True,
        "tty": True,
        "connect_allowed": True,
        "schema_create_allowed": True,
        "dedicated_status": "Running",
        "dedicated_start": "Manual",
        "protected_status": "Running",
        "protected_start": "Automatic",
        "invocation_authorized": True,
        "bootstrap_authorized": True,
        "privilege_authorized": True,
        "fixture_label": FIXTURE,
        "connection": FakeConnection(_empty_answers()),
        "fresh_connection": FakeConnection(_migrated_answers()),
        "state_path": state,
        "evidence_path": evidence,
        "observed_commit": COMMIT,
        "observed_tree": TREE,
        "dirty": False,
    }
    arguments.update(overrides)
    return invoke_attended_bootstrap(**arguments)  # type: ignore[arg-type]


def _store(tmp_path: Path, clock: datetime = NOW) -> CampaignStore:
    store = CampaignStore(tmp_path / "campaign", clock=lambda: clock)
    assert store.initialize(source_commit=COMMIT, source_tree=TREE) is None
    return store


def test_standing_deny_and_signed_paths_remain_closed() -> None:
    assert standing_deny_problem() is None
    assert TRUST_ANCHOR_MODULUS is None
    assert STAGE_E_CERTIFIED is False
    assert DATABASE_EXECUTION_EFFECTIVE is False
    assert CAMPAIGN_STATE_PATH == ""
    assert APPROACH_B_TRUST_ANCHOR_MODULUS is None
    assert ATTENDED_POLICY_ACCEPTED is True
    assert ATTENDED_BOOTSTRAP_AUTHORIZED is False
    assert ATTENDED_PRIVILEGE_AUTHORIZED is False
    assert ATTENDED_TEST_CAMPAIGN_AUTHORIZED is False
    assert execution_attestation_problem("BOUND") == "TRUST_ANCHOR_ABSENT"
    assert invoke_development_environment() == "MANIFEST_MISSING"
    assert APPROACH_B_TRUST_ANCHOR_MODULUS is None
    digest = hashlib.sha256(
        (ROOT / "tests/unit/provision_pg_signing_key.py").read_bytes()
    ).hexdigest()
    assert digest == SIGNING_SHA256
    assert REDUCED_ASSURANCE == "SHARED_WINDOWS_IDENTITY_NO_CRYPTOGRAPHIC_HUMAN_PROOF"


def test_wrong_database_port_identifier_and_executor() -> None:
    assert target_problem(
        "postgresql+psycopg://swingtrade_migrator@127.0.0.1:5433/postgres"
    ) == "DATABASE_REJECTED"
    assert target_problem(
        "postgresql+psycopg://swingtrade_migrator@127.0.0.1:5432/swingtrade_receipt_dev"
    ) == "PORT_5432_REJECTED"
    assert target_problem(
        "postgresql+psycopg://swingtrade_migrator@127.0.0.1:5434/swingtrade_receipt_dev"
    ) == "wrong_port"
    assert target_problem(
        "postgresql+psycopg://swingtrade_app@127.0.0.1:5433/swingtrade_receipt_dev"
    ) == "APP_EXECUTOR_REJECTED"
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


def test_source_dirty_mismatch_and_modified_revision(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _invoke(tmp_path, monkeypatch, dirty=True) == "SOURCE_DIRTY"
    other = tmp_path / "mismatch"
    other.mkdir()
    assert _invoke(other, monkeypatch, expected_commit="c" * 40) == "SOURCE_MISMATCH"
    copied = tmp_path / "tree"
    versions = copied / "migrations" / "versions"
    versions.mkdir(parents=True)
    for relative in (
        "migrations/versions/0001_offline_foundation.py",
        "migrations/versions/0002_canonical_order_intents.py",
        "migrations/versions/0003_durable_dry_run_observation.py",
        "migrations/versions/0004_instruction_receipts.py",
    ):
        target = copied / relative
        target.write_bytes((ROOT / relative).read_bytes())
    mutated = copied / "migrations/versions/0004_instruction_receipts.py"
    mutated.write_bytes(mutated.read_bytes() + b"\n")
    assert migration_content_problem(copied) == "MIGRATION_CONTENT_MISMATCH"
    dirty_root = tmp_path / "dirty-root"
    dirty_root.mkdir()
    assert (
        _invoke(
            dirty_root,
            monkeypatch,
            root=copied,
        )
        == "MIGRATION_CONTENT_MISMATCH"
    )


def test_unattended_replay_privileges_and_success_fixture(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _invoke(tmp_path, monkeypatch, attended=False) == "UNATTENDED_BOOTSTRAP_REJECTED"
    missing = tmp_path / "priv"
    missing.mkdir()
    assert (
        _invoke(missing, monkeypatch, schema_create_allowed=False) == "TEMPORARY_PRIVILEGE_ABSENT"
    )
    success = tmp_path / "ok"
    success.mkdir()
    assert _invoke(success, monkeypatch) == "TRANSACTION_CLOSED"
    assert _invoke(success, monkeypatch) == "CAMPAIGN_REPLAY_REJECTED"


def test_ambiguous_commit_and_protected_service(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = tmp_path / "bootstrap-state.txt"
    write_bootstrap_state(state, "NOT_STARTED")
    (tmp_path / "bootstrap-evidence.jsonl").write_text("", encoding="utf-8")
    outcome = _invoke(
        tmp_path,
        monkeypatch,
        connection=FakeConnection(_empty_answers(), fail_commit=True),
        state_path=state,
        evidence_path=tmp_path / "bootstrap-evidence.jsonl",
    )
    assert outcome == "FAILED_RECONCILIATION_REQUIRED"
    assert "FAILED_RECONCILIATION_REQUIRED" in state.read_text(encoding="utf-8")
    protected = tmp_path / "protected"
    protected.mkdir()
    assert (
        _invoke(protected, monkeypatch, protected_status="Stopped")
        == "PROTECTED_SERVICE_MODIFIED"
    )


def test_excess_grants_and_unauthorized_migration() -> None:
    grants = {
        "domain_events": {"SELECT": True, "INSERT": True, "DELETE": True},
        "idempotency_records": {"SELECT": True, "INSERT": True},
        "order_intents": {"SELECT": True, "INSERT": True},
        "outbox_items": {"SELECT": True, "INSERT": True, "UPDATE": True},
        "instruction_receipts": {"SELECT": True, "INSERT": True},
        "alembic_version": {"SELECT": True},
    }
    assert application_grant_problem(grants) == "PRIVILEGE_EXCESS"
    assert GRANT_SQL[3] == "GRANT SELECT, INSERT, UPDATE ON outbox_items TO swingtrade_app"
    assert GRANT_SQL[-1] == "GRANT SELECT ON alembic_version TO swingtrade_app"
    assert HEAD == "0004_instruction_receipts"
    missing_version = {
        "domain_events": {"SELECT": True, "INSERT": True},
        "idempotency_records": {"SELECT": True, "INSERT": True},
        "order_intents": {"SELECT": True, "INSERT": True},
        "outbox_items": {"SELECT": True, "INSERT": True, "UPDATE": True},
        "instruction_receipts": {"SELECT": True, "INSERT": True},
    }
    assert observed_application_grant_problem(missing_version) == "PRIVILEGE_ABSENT"
    assert committed_schema_grant_state(missing_version) == "VERSION_SELECT_ABSENT"
    complete = dict(missing_version)
    complete["alembic_version"] = {"SELECT": True}
    assert committed_schema_grant_state(complete) == "SCHEMA_COMPLETE_VERIFIED"


def test_campaign_allowlist_sql_role_and_capabilities(tmp_path: Path) -> None:
    store = _store(tmp_path)
    assert (
        store.reserve(
            invocation_id="run-unauth",
            entry="arbitrary_sql",
            role="swingtrade_app",
            source_commit=COMMIT,
            source_tree=TREE,
            command_text="arbitrary_sql",
        )
        == "UNAUTHORIZED_TEST_MODULE"
    )
    assert sql_attempt_problem("SELECT 1; DROP TABLE domain_events") == "ARBITRARY_SQL_REJECTED"
    assert (
        store.reserve(
            invocation_id="run-role",
            entry="paper_writer_regression",
            role="swingtrade_migrator",
            source_commit=COMMIT,
            source_tree=TREE,
            command_text="paper_writer_regression",
        )
        == "TEST_ROLE_REJECTED"
    )
    caps = routine_campaign_capabilities()
    assert caps["grant_privileges"] is False
    assert caps["migrate_schema"] is False
    assert caps["extend_campaign"] is False
    assert store.extend() == "CAMPAIGN_EXTENSION_REJECTED"
    assert store.reset_counter() == "COUNTER_RESET_REJECTED"
    assert (
        refuse_campaign_state_write(store.state_path, store.directory)
        == "CAMPAIGN_STATE_MUTATION_REJECTED"
    )


def test_replay_fiftieth_and_fifty_first(tmp_path: Path) -> None:
    store = _store(tmp_path)
    for index in range(MAX_TEST_RUNS):
        problem = store.reserve(
            invocation_id=f"run-{index:02d}",
            entry="paper_writer_regression",
            role="swingtrade_app",
            source_commit=COMMIT,
            source_tree=TREE,
            command_text="paper_writer_regression",
        )
        assert problem is None
    snapshot = store.snapshot()
    assert snapshot is not None
    assert snapshot["allocated_runs"] == 50
    assert (
        store.reserve(
            invocation_id="run-00",
            entry="paper_writer_regression",
            role="swingtrade_app",
            source_commit=COMMIT,
            source_tree=TREE,
            command_text="paper_writer_regression",
        )
        == "INVOCATION_REPLAY_REJECTED"
    )
    assert (
        store.reserve(
            invocation_id="run-50",
            entry="paper_writer_regression",
            role="swingtrade_app",
            source_commit=COMMIT,
            source_tree=TREE,
            command_text="paper_writer_regression",
        )
        == "TEST_RUN_LIMIT_REJECTED"
    )


def test_expiration_clock_rollback_and_source_mismatch(tmp_path: Path) -> None:
    current = {"now": NOW}

    def clock() -> datetime:
        return current["now"]

    store = CampaignStore(tmp_path / "campaign", clock=clock)
    assert store.initialize(source_commit=COMMIT, source_tree=TREE) is None
    assert (
        store.reserve(
            invocation_id="run-1",
            entry="paper_writer_regression",
            role="swingtrade_app",
            source_commit=COMMIT,
            source_tree=TREE,
            command_text="paper_writer_regression",
        )
        is None
    )
    current["now"] = NOW + timedelta(hours=72, seconds=1)
    assert (
        store.reserve(
            invocation_id="run-2",
            entry="paper_writer_regression",
            role="swingtrade_app",
            source_commit=COMMIT,
            source_tree=TREE,
            command_text="paper_writer_regression",
        )
        == "TEST_CAMPAIGN_EXPIRED"
    )
    current["now"] = NOW - timedelta(minutes=1)
    rollback = CampaignStore(tmp_path / "campaign", clock=clock)
    assert (
        rollback.reserve(
            invocation_id="run-3",
            entry="paper_writer_regression",
            role="swingtrade_app",
            source_commit=COMMIT,
            source_tree=TREE,
            command_text="paper_writer_regression",
        )
        == "CLOCK_ROLLBACK_REJECTED"
    )
    current["now"] = NOW + timedelta(minutes=1)
    assert (
        store.reserve(
            invocation_id="run-4",
            entry="paper_writer_regression",
            role="swingtrade_app",
            source_commit="d" * 40,
            source_tree=TREE,
            command_text="paper_writer_regression",
        )
        == "SOURCE_MISMATCH"
    )


def test_tamper_partial_reservation_crash_and_source_update(tmp_path: Path) -> None:
    store = _store(tmp_path)
    assert (
        store.reserve(
            invocation_id="run-crash",
            entry="paper_writer_regression",
            role="swingtrade_app",
            source_commit=COMMIT,
            source_tree=TREE,
            command_text="paper_writer_regression",
        )
        is None
    )
    snapshot = store.snapshot()
    assert snapshot is not None
    assert snapshot["allocated_runs"] == 1
    restarted = CampaignStore(tmp_path / "campaign", clock=lambda: NOW)
    restarted_snapshot = restarted.snapshot()
    assert restarted_snapshot is not None
    assert restarted_snapshot["allocated_runs"] == 1
    store.state_path.write_text("{}\n", encoding="utf-8")
    assert (
        store.reserve(
            invocation_id="run-tamper",
            entry="paper_writer_regression",
            role="swingtrade_app",
            source_commit=COMMIT,
            source_tree=TREE,
            command_text="paper_writer_regression",
        )
        == "CAMPAIGN_STATE_REJECTED"
    )
    partial = tmp_path / "partial"
    other = CampaignStore(partial, clock=lambda: NOW)
    assert other.initialize(source_commit=COMMIT, source_tree=TREE) is None
    other.history_path.write_text(
        json.dumps({"invocation_id": "partial", "status": "RESERVED"}) + "\n",
        encoding="utf-8",
    )
    assert (
        other.reserve(
            invocation_id="run-partial",
            entry="paper_writer_regression",
            role="swingtrade_app",
            source_commit=COMMIT,
            source_tree=TREE,
            command_text="paper_writer_regression",
        )
        == "CAMPAIGN_STATE_REJECTED"
    )
    fresh = _store(tmp_path / "update")
    assert (
        fresh.update_source(source_commit="e" * 40, source_tree="f" * 40, authorized=False)
        == "SOURCE_UPDATE_UNAUTHORIZED"
    )
    assert (
        fresh.update_source(source_commit="e" * 40, source_tree="f" * 40, authorized=True) is None
    )
    updated = fresh.snapshot()
    assert updated is not None
    assert updated["allocated_runs"] == 0
    assert updated["source_commit"] == "e" * 40


def test_concurrent_final_slot(tmp_path: Path) -> None:
    store = _store(tmp_path)
    for index in range(MAX_TEST_RUNS - 1):
        assert (
            store.reserve(
                invocation_id=f"pre-{index:02d}",
                entry="paper_writer_regression",
                role="swingtrade_app",
                source_commit=COMMIT,
                source_tree=TREE,
                command_text="paper_writer_regression",
            )
            is None
        )
    results: list[str | None] = []

    def worker(name: str) -> None:
        local = CampaignStore(tmp_path / "campaign", clock=lambda: NOW)
        results.append(
            local.reserve(
                invocation_id=name,
                entry="paper_writer_regression",
                role="swingtrade_app",
                source_commit=COMMIT,
                source_tree=TREE,
                command_text="paper_writer_regression",
            )
        )

    first = threading.Thread(target=worker, args=("final-a",))
    second = threading.Thread(target=worker, args=("final-b",))
    first.start()
    second.start()
    first.join()
    second.join()
    assert results.count(None) == 1
    final_snapshot = store.snapshot()
    assert final_snapshot is not None
    assert final_snapshot["allocated_runs"] == 50


def test_launcher_activation_and_unrelated_row_guard(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _arm(monkeypatch)
    store = CampaignStore(tmp_path / "campaign", clock=lambda: NOW)
    assert (
        activate_test_campaign(
            store,
            bootstrap_status="NOT_STARTED",
            source_commit=COMMIT,
            source_tree=TREE,
            fixture_label=FIXTURE,
            fixture_authorized=True,
        )
        == "BOOTSTRAP_NOT_VERIFIED"
    )
    assert (
        activate_test_campaign(
            store,
            bootstrap_status="COMMITTED_VERIFIED",
            source_commit=COMMIT,
            source_tree=TREE,
            fixture_label=FIXTURE,
            fixture_authorized=True,
        )
        is None
    )

    class _Runner:
        def run(self, module: str, remaining: int) -> str:
            assert module == ALLOWED_TEST_ENTRIES["paper_writer_regression"]
            assert remaining > 0
            return "PASSED"

    assert (
        launch_allowlisted_suite(
            store,
            invocation_id="launch-1",
            entry="paper_writer_regression",
            role="swingtrade_app",
            source_commit=COMMIT,
            source_tree=TREE,
            runner=_Runner(),
        )
        == "PASSED"
    )
    from migrations_dev.plan import post_migration_problem

    grants = {
        "domain_events": {"SELECT": True, "INSERT": True},
        "idempotency_records": {"SELECT": True, "INSERT": True},
        "order_intents": {"SELECT": True, "INSERT": True},
        "outbox_items": {"SELECT": True, "INSERT": True, "UPDATE": True},
        "instruction_receipts": {"SELECT": True, "INSERT": True},
        "alembic_version": {"SELECT": True},
    }
    tables = frozenset(
        {
            "domain_events",
            "idempotency_records",
            "order_intents",
            "outbox_items",
            "instruction_receipts",
            "alembic_version",
        }
    )
    assert (
        post_migration_problem(
            revision=HEAD,
            tables=tables,
            grants=grants,
            unrelated_before=frozenset(),
            unrelated_after=frozenset({"other_table"}),
        )
        == "UNRELATED_ROW_MODIFIED"
    )
    assert CAMPAIGN_ID == "LANE4ATTND01"
