"""Offline guards for the attended PAPER certification harness."""

from __future__ import annotations

import ast
import subprocess
from pathlib import Path

import pytest
from sqlalchemy.exc import SQLAlchemyError

import tests.integration.test_paper_writer_postgres_r2 as harness
from tests.integration.test_paper_writer_postgres_r2 import (
    PROTECTED_DATA,
    SCHEMA,
    SYSTEM_IDENTIFIER,
    TABLES,
    CertStop,
    _connected_system_identifier,
    _prepare_attended,
    _revision,
    collision_problem,
    connected_identity_problem,
    credential_problem,
    git_blob,
    local_identity_problem,
    local_system_identifier,
    privilege_problem,
    revision_problem,
    session_problem,
    source_identity_problem,
    target_problem,
)

ROOT = Path(__file__).resolve().parents[2]
HARNESS = ROOT / "tests" / "integration" / "test_paper_writer_postgres_r2.py"


def test_target_guard_accepts_only_the_receipt_test_role() -> None:
    role = "swingtrade_test_runner"
    assert target_problem("127.0.0.1", 5433, "swingtrade_receipt_test", role) is None
    assert target_problem("127.0.0.1", 5432, "swingtrade_receipt_test", role) == (
        "TARGET_REFUSED"
    )
    assert (
        target_problem("127.0.0.1", 5433, "swingtrade_receipt_dev", "swingtrade_test_runner")
        == "TARGET_REFUSED"
    )
    assert (
        target_problem("127.0.0.1", 5433, "swingtrade_receipt_test", "swingtrade_migrator")
        == "TARGET_REFUSED"
    )
    assert (
        target_problem("127.0.0.1", 5433, "swingtrade_receipt_test", "swingtrade_app")
        == "TARGET_REFUSED"
    )
    assert (
        target_problem(
            "127.0.0.1", 5433, "swingtrade_receipt_test", "swingtrade_cluster_admin"
        )
        == "TARGET_REFUSED"
    )


def test_authorized_writer_blobs_match_the_integrated_source() -> None:
    assert source_identity_problem(ROOT) is None
    paper = ROOT / "src" / "swingtrade" / "execution_ledger_paper.py"
    assert git_blob(paper) == "bb8d4136f9b5616c81af75a359d6ead6f8cca8d2"


def test_harness_cannot_migrate_or_import_a_broker(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SWINGTRADE_PAPER_CERT_GRANT", raising=False)
    monkeypatch.delenv("SWINGTRADE_APP_PASSWORD", raising=False)
    tree = ast.parse(HARNESS.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".", 1)[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            imported.add(node.module.split(".", 1)[0])
    assert imported.isdisjoint({"alembic", "alpaca", "broker", "requests", "httpx", "socket"})
    source = HARNESS.read_text(encoding="utf-8")
    for forbidden in (
        "TRUNCATE TABLE",
        "DROP ",
        "alembic.command",
        "5432/",
        "paper_cert_",
        "LANE4_PAPER_POSTGRES_CERT_20261213_R1",
        "username=os",
    ):
        assert forbidden not in source
    assert "swingtrade_test_runner" in source
    assert "swingtrade_app" in source
    negative = ast.parse(HARNESS.read_text(encoding="utf-8"))
    functions = {node.name: node for node in negative.body if isinstance(node, ast.FunctionDef)}
    body = ast.get_source_segment(source, functions["_negative"])
    assert body is not None
    assert "rollback" in body
    assert "commit" not in body


def test_protected_cluster_is_refused_before_a_control_read() -> None:
    with pytest.raises(CertStop) as caught:
        local_system_identifier(Path("unused"), PROTECTED_DATA)
    assert caught.value.code == "PROTECTED_CLUSTER_REFUSED"


def test_local_identifier_returns_only_the_system_identifier(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data = tmp_path / "data"
    data.mkdir()

    def fake_run(
        args: list[str],
        check: bool,
        capture_output: bool,
        text: bool,
    ) -> subprocess.CompletedProcess[str]:
        del args, check, capture_output, text
        return subprocess.CompletedProcess(
            [],
            0,
            stdout=(
                "Database system identifier:           7707684291752896980\n"
                "Mock authentication nonce:            hidden\n"
            ),
            stderr="",
        )

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert local_system_identifier(tmp_path / "pg_controldata.exe", data) == SYSTEM_IDENTIFIER


def test_identity_revision_and_credential_classifiers() -> None:
    assert local_identity_problem(SYSTEM_IDENTIFIER) is None
    assert local_identity_problem("1") == "LOCAL_IDENTIFIER_MISMATCH"
    assert (
        connected_identity_problem(SYSTEM_IDENTIFIER, None, unavailable=True)
        == "SERVER_IDENTITY_UNAVAILABLE"
    )
    assert (
        connected_identity_problem(SYSTEM_IDENTIFIER, "999", unavailable=False)
        == "CONNECTED_IDENTIFIER_MISMATCH"
    )
    assert connected_identity_problem("1", "1", unavailable=False) == "LOCAL_IDENTIFIER_MISMATCH"
    assert (
        connected_identity_problem(SYSTEM_IDENTIFIER, SYSTEM_IDENTIFIER, unavailable=False) is None
    )
    assert (
        session_problem(
            "swingtrade_test_runner",
            "swingtrade_test_runner",
            "swingtrade_receipt_test",
            "127.0.0.1/32",
            5433,
        )
        is None
    )
    assert (
        session_problem(
            "swingtrade_migrator",
            "swingtrade_test_runner",
            "swingtrade_receipt_test",
            "127.0.0.1/32",
            5433,
        )
        == "SESSION_IDENTITY_MISMATCH"
    )
    assert (
        session_problem(
            "swingtrade_test_runner",
            "swingtrade_test_runner",
            "swingtrade_receipt_dev",
            "127.0.0.1/32",
            5433,
        )
        == "SESSION_IDENTITY_MISMATCH"
    )
    assert (
        session_problem(
            "swingtrade_test_runner",
            "swingtrade_test_runner",
            "swingtrade_receipt_test",
            "10.0.0.8/32",
            5433,
        )
        == "SESSION_IDENTITY_MISMATCH"
    )
    assert (
        session_problem(
            "swingtrade_test_runner",
            "swingtrade_test_runner",
            "swingtrade_receipt_test",
            "127.0.0.1/32",
            5432,
        )
        == "SESSION_IDENTITY_MISMATCH"
    )
    assert revision_problem(table_present=False, unreadable=False, version=None) == (
        "SCHEMA_VERSION_TABLE_ABSENT"
    )
    assert revision_problem(table_present=True, unreadable=True, version=None) == (
        "SCHEMA_VERSION_UNREADABLE"
    )
    assert revision_problem(table_present=True, unreadable=False, version="0003") == (
        "SCHEMA_VERSION_UNEXPECTED"
    )
    assert revision_problem(table_present=True, unreadable=False, version=SCHEMA) is None
    assert credential_problem("") == "CREDENTIALS_ABSENT"
    assert credential_problem("present") is None
    assert collision_problem(0) is None
    assert collision_problem(1) == "IDENTITY_COLLISION"
    grants = {table: {"SELECT": True, "INSERT": True} for table in TABLES}
    grants["alembic_version"] = {"SELECT": True}
    assert privilege_problem(grants) is None
    grants["idempotency_records"]["INSERT"] = False
    assert privilege_problem(grants) == "PRIVILEGE_ABSENT"
    excess = {table: {"SELECT": True, "INSERT": True} for table in TABLES}
    excess["alembic_version"] = {"SELECT": True}
    excess["order_intents"]["UPDATE"] = True
    assert privilege_problem(excess) == "PRIVILEGE_EXCESS"


def test_wrong_local_identifier_does_not_open_a_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(harness, "local_system_identifier", lambda _exe, _data: "1")

    def refused(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("socket")

    monkeypatch.setattr(harness, "create_engine", refused)
    with pytest.raises(CertStop) as caught:
        _prepare_attended()
    assert caught.value.code == "LOCAL_IDENTIFIER_MISMATCH"


def test_connected_identity_and_revision_failures_do_not_use_a_socket() -> None:
    class Denied(SQLAlchemyError):
        def __init__(self, sqlstate: str) -> None:
            super().__init__("denied")
            self.sqlstate = sqlstate

    class Nested:
        def __init__(self) -> None:
            self.rolled = False

        def rollback(self) -> None:
            self.rolled = True

        def commit(self) -> None:
            return None

    class Result:
        def __init__(self, value: object) -> None:
            self.value = value

        def scalar_one(self) -> object:
            return self.value

    class Unavailable:
        def begin_nested(self) -> Nested:
            return Nested()

        def execute(self, _statement: object, _params: object = None) -> Result:
            raise Denied("42501")

    with pytest.raises(CertStop) as caught:
        _connected_system_identifier(Unavailable())  # type: ignore[arg-type]
    assert caught.value.code == "SERVER_IDENTITY_UNAVAILABLE"

    class Missing:
        def execute(self, _statement: object, _params: object = None) -> Result:
            return Result(False)

    with pytest.raises(CertStop) as missing:
        _revision(Missing())  # type: ignore[arg-type]
    assert missing.value.code == "SCHEMA_VERSION_TABLE_ABSENT"

    class Unreadable:
        def __init__(self) -> None:
            self.calls = 0

        def begin_nested(self) -> Nested:
            return Nested()

        def execute(self, _statement: object, _params: object = None) -> Result:
            self.calls += 1
            if self.calls == 1:
                return Result(True)
            raise Denied("42501")

    with pytest.raises(CertStop) as unreadable:
        _revision(Unreadable())  # type: ignore[arg-type]
    assert unreadable.value.code == "SCHEMA_VERSION_UNREADABLE"
    assert "SCHEMA_ABSENT" not in HARNESS.read_text(encoding="utf-8")


def test_source_blob_mismatch_is_refused(tmp_path: Path) -> None:
    for name in (
        "src/swingtrade/domain.py",
        "src/swingtrade/persistence.py",
        "src/swingtrade/execution_ledger_paper.py",
    ):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"changed\n")
    assert source_identity_problem(tmp_path) == "SOURCE_IDENTITY_MISMATCH"


def test_missing_grant_keeps_the_live_test_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SWINGTRADE_PAPER_CERT_GRANT", raising=False)
    assert harness._authorized() is False


def test_connection_budget_stops_at_four() -> None:
    harness._OPEN = 0
    try:
        for _index in range(4):
            harness._reserve_connection()
        with pytest.raises(CertStop) as caught:
            harness._reserve_connection()
        assert caught.value.code == "CONNECTION_BUDGET"
    finally:
        harness._OPEN = 0


def test_public_create_is_excess() -> None:
    assert harness.schema_privilege_problem(False) is None
    assert harness.schema_privilege_problem(True) == "PRIVILEGE_EXCESS"
