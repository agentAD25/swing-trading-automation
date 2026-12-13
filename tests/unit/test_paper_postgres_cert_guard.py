"""Offline guards for the attended PAPER certification harness."""

from __future__ import annotations

import ast
import subprocess
from pathlib import Path

import pytest

from tests.integration.test_paper_writer_postgres import (
    PROTECTED_DATA,
    SYSTEM_IDENTIFIER,
    CertStop,
    git_blob,
    local_system_identifier,
    source_identity_problem,
    target_problem,
)

ROOT = Path(__file__).resolve().parents[2]
HARNESS = ROOT / "tests" / "integration" / "test_paper_writer_postgres.py"


def test_target_guard_accepts_only_the_receipt_test_role() -> None:
    assert target_problem("127.0.0.1", 5433, "swingtrade_receipt_test", "swingtrade_app") is None
    assert target_problem("127.0.0.1", 5432, "swingtrade_receipt_test", "swingtrade_app") == (
        "TARGET_REFUSED"
    )
    assert (
        target_problem("127.0.0.1", 5433, "swingtrade_receipt_dev", "swingtrade_app")
        == "TARGET_REFUSED"
    )
    assert (
        target_problem("127.0.0.1", 5433, "swingtrade_receipt_test", "swingtrade_migrator")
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
        "TRUNCATE",
        "DROP",
        "swingtrade_migrator",
        "alembic.command",
        "5432/",
    ):
        assert forbidden not in source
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
