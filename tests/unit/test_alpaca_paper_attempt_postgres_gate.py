"""Offline checks for the M11 PostgreSQL gate. Nothing here opens a database."""

from __future__ import annotations

import ast
import os
import subprocess
from pathlib import Path

import pytest

from swingtrade.alpaca_paper_attempt import (
    PRE_DISPATCH_AUTHORIZATION_REQUIRED,
    finish_unsent_attempt,
    submit_paper_order,
)
from swingtrade.alpaca_paper_grant import GrantError
from tests.integration.alpaca_paper_attempt_postgres import (
    APP_BLOCKERS,
    APP_DATABASE,
    APP_ROLE,
    AUTHORIZATION_NAME,
    DATABASE,
    PAPER_ORDER_BLOCKERS,
    REAL_POSTGRESQL_EXECUTION,
    ROLE,
    _command,
    app_database_authorized,
    application_acceptance_requirements,
    junit_counts,
    live_requested,
    paper_order_authorized,
    target_refusal,
)
from tests.unit.test_alpaca_paper_attempt import _closed, _expected, _stage
from tests.unit.test_execution_ledger_correlation import Connection, Published

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "src" / "swingtrade" / "alpaca_paper_attempt.py"
SCRIPT = ROOT / "scripts" / "m11_postgres_consumer_acceptance.ps1"
BLOBS = {
    "src/swingtrade/execution_ledger_correlation.py": (
        "2787a6604e1ec2e65525b1f5269d06d7d328220c"
    ),
    "tests/unit/test_execution_ledger_correlation.py": (
        "b6f22557ef8fca3eb90428616408168ec440f5e9"
    ),
    "tests/integration/test_postgres_correlation_durability.py": (
        "90986328bbcfa3f7f9259d9c9c9364e5ecd1339c"
    ),
    "docs/lane4/broker_correlation_contract.md": "9c16ac7f724c5dc4f3ad3e5c8cce0aeafe64d4df",
}
_SECRET = "m11-secret-token"
_APPROVED = (
    "postgresql+psycopg://swingtrade_migrator:"
    + _SECRET
    + "@127.0.0.1:5433/swingtrade_receipt_test"
)


def _output(blob: bytes) -> str:
    if blob.startswith(b"\xff\xfe") or b"\x00" in blob[:24]:
        return blob.decode("utf-16", errors="replace")
    return blob.decode("utf-8", errors="replace")


def _runner(env_updates: dict[str, str], args: list[str]) -> subprocess.CompletedProcess[bytes]:
    env = os.environ.copy()
    env.pop("SWINGTRADE_M11_POSTGRES_GRANT", None)
    env.pop("SWINGTRADE_TEST_POSTGRES_URL", None)
    env.pop("PGPASSWORD", None)
    env.update(env_updates)
    return subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(SCRIPT),
            *args,
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        check=False,
    )


def test_url_without_the_named_grant_is_not_authorization(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SWINGTRADE_M11_POSTGRES_GRANT", raising=False)
    monkeypatch.setenv("SWINGTRADE_TEST_POSTGRES_URL", _APPROVED)
    assert live_requested() is False
    monkeypatch.setenv("SWINGTRADE_M11_POSTGRES_GRANT", "true")
    assert live_requested() is False
    monkeypatch.delenv("SWINGTRADE_TEST_POSTGRES_URL")
    monkeypatch.setenv("SWINGTRADE_M11_POSTGRES_GRANT", "1")
    assert live_requested() is False
    monkeypatch.setenv("SWINGTRADE_TEST_POSTGRES_URL", _APPROVED)
    assert live_requested() is True
    assert app_database_authorized() is False
    assert paper_order_authorized() is False


def test_target_shape_never_connects_or_returns_a_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    def explode(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("connected")

    monkeypatch.setattr(
        "tests.integration.alpaca_paper_attempt_postgres.create_engine",
        explode,
    )
    assert target_refusal(_APPROVED) is None
    refused = (
        _APPROVED.replace(":5433/", ":5432/"),
        _APPROVED.replace(DATABASE, APP_DATABASE),
        _APPROVED.replace(ROLE, APP_ROLE),
        _APPROVED.replace("127.0.0.1", "localhost"),
        "postgresql://swingtrade_migrator@127.0.0.1:5433/swingtrade_receipt_test",
        "",
    )
    for url in refused:
        reason = target_refusal(url)
        assert reason == "unapproved PostgreSQL target"
        assert _SECRET not in reason


def test_application_database_requirements_stay_unauthorized() -> None:
    requirements = application_acceptance_requirements()
    assert requirements["authorized"] is False
    assert requirements["migrator_evidence_transfers"] is False
    assert requirements["database"] == APP_DATABASE
    assert requirements["role"] == APP_ROLE
    assert requirements["database"] != DATABASE
    assert requirements["role"] != ROLE
    assert requirements["blockers"] == APP_BLOCKERS
    assert "shared_connection_boundary" in APP_BLOCKERS


def test_paper_order_blockers_are_not_cleared() -> None:
    assert paper_order_authorized() is False
    allowed = {"IMPLEMENTATION", "PERSISTENCE", "DURABILITY", "INTEGRATION", "AUTHORIZATION"}
    assert {item[1] for item in PAPER_ORDER_BLOCKERS} <= allowed
    assert all(item[2] != "cleared" for item in PAPER_ORDER_BLOCKERS)
    assert REAL_POSTGRESQL_EXECUTION == "NOT_RUN"


def test_junit_counts_do_not_read_a_console_summary(tmp_path: Path) -> None:
    path = tmp_path / "junit.xml"
    path.write_text(
        "<testsuites><testsuite tests='4' failures='1' errors='0' skipped='2'>"
        "</testsuite></testsuites>",
        encoding="utf-8",
    )
    assert junit_counts(str(path)) == {"errors": 0, "failures": 1, "skipped": 2, "tests": 4}
    assert _command(["alpaca_paper_attempt_postgres.py", "junit", str(path)]) == 0


def test_m4b2_certified_blobs_are_unchanged() -> None:
    for relative, digest in BLOBS.items():
        completed = subprocess.run(
            ["git", "hash-object", relative],
            cwd=ROOT,
            check=True,
            capture_output=True,
        )
        assert completed.stdout.decode().strip() == digest


def test_attempt_source_cannot_send_an_economic_order() -> None:
    source = SOURCE.read_text(encoding="utf-8")
    assert "inventory_known=True" not in source
    assert "urlopen" not in source
    assert "requests." not in source
    tree = ast.parse(source)
    functions = [node for node in tree.body if isinstance(node, ast.FunctionDef)]
    submit = next(node for node in functions if node.name == "submit_paper_order")
    assert submit.args.args == []
    assert submit.args.kwonlyargs == []
    integration_path = ROOT / "tests" / "integration" / "test_alpaca_paper_attempt_postgres.py"
    integration = integration_path.read_text(encoding="utf-8")
    assert "NOT_RUN" in integration
    assert "class Connection" not in integration


def test_in_memory_rehearsal_does_not_count_as_postgresql_acceptance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("SWINGTRADE_M11_POSTGRES_GRANT", raising=False)
    monkeypatch.delenv("SWINGTRADE_TEST_POSTGRES_URL", raising=False)
    assert REAL_POSTGRESQL_EXECUTION == "NOT_RUN"
    assert live_requested() is False
    published = Published()
    writer = Connection(published)
    assert _stage(writer).reason == "STAGED_UNSENT"
    decision = finish_unsent_attempt(writer, lambda: Connection(published), _expected())
    assert decision.reason == PRE_DISPATCH_AUTHORIZATION_REQUIRED
    _closed(decision)
    with pytest.raises(GrantError) as caught:
        submit_paper_order()
    assert caught.value.reason == "ORDER_DURABILITY_UNAVAILABLE"


def test_runner_refuses_an_unauthorized_invocation() -> None:
    completed = _runner({"SWINGTRADE_TEST_POSTGRES_URL": _APPROVED}, [])
    output = _output(completed.stdout) + _output(completed.stderr)
    assert completed.returncode == 2
    assert "M11_POSTGRES_NOT_RUN" in output
    assert _SECRET.encode() not in completed.stdout
    assert _SECRET.encode() not in completed.stderr


def test_runner_with_a_url_and_the_wrong_commit_does_not_connect_or_print_it() -> None:
    completed = _runner(
        {
            "SWINGTRADE_M11_POSTGRES_GRANT": "1",
            "SWINGTRADE_TEST_POSTGRES_URL": _APPROVED,
        },
        [
            "-AuthorizationName",
            AUTHORIZATION_NAME,
            "-ExpectedCommit",
            "0" * 40,
            "-ExpectedTree",
            "0" * 40,
        ],
    )
    output = _output(completed.stdout) + _output(completed.stderr)
    assert completed.returncode == 1
    assert "M11_POSTGRES_FAIL" in output
    assert "M11_POSTGRES_PASS" not in output
    assert _SECRET.encode() not in completed.stdout
    assert _SECRET.encode() not in completed.stderr
    assert b"postgresql+psycopg" not in completed.stdout
    assert b"postgresql+psycopg" not in completed.stderr


def test_runner_script_keeps_the_operator_controls() -> None:
    script = SCRIPT.read_text(encoding="utf-8")
    assert AUTHORIZATION_NAME in script
    assert "SWINGTRADE_M11_POSTGRES_GRANT" in script
    assert "127.0.0.1" in script
    assert "5433" in script
    assert "swingtrade_receipt_test" in script
    assert "swingtrade_migrator" in script
    assert "AsSecureString" in script
    assert "ZeroFreeBSTR" in script
    assert "junit" in script
    assert "M11_POSTGRES_NOT_RUN" in script
    assert ":5432" not in script
    assert "swingtrade_receipt_dev" not in script
    assert _SECRET not in script
