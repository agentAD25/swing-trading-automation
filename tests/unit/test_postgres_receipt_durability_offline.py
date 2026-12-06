"""Prove the durability harness does not connect during an ordinary run."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parents[2]
HARNESS = ROOT / "tests" / "integration" / "test_postgres_receipt_durability.py"
GUARD = ROOT / "migrations" / "env.py"
IMPORT_CHILD = """
import socket

def refuse(*_args, **_kwargs):
    raise AssertionError("socket")

socket.create_connection = refuse
import tests.integration.test_postgres_receipt_durability as harness
assert harness.REAL_POSTGRESQL_EXECUTION == "NOT_RUN"
assert harness.DURABILITY_CLASSIFICATION == "NOT_RUN"
assert harness.durability_authorized() is False
print("offline-import-ok")
"""


def _child_env() -> dict[str, str]:
    copied = os.environ.copy()
    for name in (
        "SWINGTRADE_POSTGRES_GRANT",
        "SWINGTRADE_POSTGRES_0004_GRANT",
        "SWINGTRADE_TEST_POSTGRES_URL",
    ):
        copied.pop(name, None)
    copied["PYTHONPATH"] = "src"
    copied["PYTHONUTF8"] = "1"
    return copied


def test_import_and_ordinary_pytest_do_not_connect() -> None:
    completed = subprocess.run(
        [sys.executable, "-c", IMPORT_CHILD],
        cwd=ROOT,
        env=_child_env(),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == "offline-import-ok"
    run = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "tests/integration/test_postgres_receipt_durability.py",
            "-rs",
        ],
        cwd=ROOT,
        env=_child_env(),
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert run.returncode == 0, run.stdout + run.stderr
    assert "POSTGRES_RECEIPT_STORE_DURABILITY_NOT_RUN" in run.stdout
    assert " passed" not in run.stdout
    assert "socket" not in run.stderr


def test_target_gate_rejects_port_5432_and_a_grant_without_revision_authority() -> None:
    import tests.integration.test_postgres_receipt_durability as harness

    def blocked(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("socket")

    original = socket.create_connection
    socket.create_connection = blocked  # type: ignore[assignment]
    try:
        _assert_target_gate(harness)
    finally:
        socket.create_connection = original


def _assert_target_gate(harness: object) -> None:
    approved = (
        "postgresql+psycopg://swingtrade_migrator:synthetic@127.0.0.1:5433/"
        "swingtrade_receipt_test"
    )
    base = {
        "SWINGTRADE_POSTGRES_GRANT": harness.STANDING_GRANT,
        "SWINGTRADE_POSTGRES_0004_GRANT": harness.REVISION_GRANT,
        "SWINGTRADE_TEST_POSTGRES_URL": approved,
    }
    assert harness.durability_authorized(base) is True
    assert harness.durability_authorized({}) is False
    missing_revision = dict(base)
    missing_revision.pop("SWINGTRADE_POSTGRES_0004_GRANT")
    assert harness.durability_authorized(missing_revision) is False
    protected = dict(base)
    protected["SWINGTRADE_TEST_POSTGRES_URL"] = (
        "postgresql+psycopg://swingtrade_migrator:synthetic@127.0.0.1:5432/"
        "swingtrade_receipt_test"
    )
    assert harness.durability_authorized(protected) is False
    localhost = dict(base)
    localhost["SWINGTRADE_TEST_POSTGRES_URL"] = (
        "postgresql+psycopg://swingtrade_migrator:synthetic@localhost:5433/"
        "swingtrade_receipt_test"
    )
    assert harness.durability_authorized(localhost) is False
    source = HARNESS.read_text(encoding="utf-8")
    guard = GUARD.read_text(encoding="utf-8")
    assert harness.IDENTITY_SQL in guard
    assert harness.SYSTEM_IDENTIFIER_SQL in guard
    for banned in ("TRUNCATE", "DELETE FROM", "DROP TABLE", "run_migrations", "pg_monitor"):
        assert banned not in source
