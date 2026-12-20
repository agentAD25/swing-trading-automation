"""Offline guards for the application-role PAPER harness. No database."""

from __future__ import annotations

import ast
from pathlib import Path

from tests.integration.test_paper_writer_postgres_app import (
    AUTH_ATTEMPT_LIMIT,
    CAMPAIGN,
    DATABASE,
    GRANT,
    HOST,
    OUTBOX_TABLE,
    PORT,
    ROLE,
    TABLES,
    VERSION_TABLE,
    CertStop,
    authentication_retry_problem,
    collect_attended_secret,
    credential_problem,
    privilege_problem,
    target_problem,
)

ROOT = Path(__file__).resolve().parents[2]
HARNESS = ROOT / "tests" / "integration" / "test_paper_writer_postgres_app.py"


def test_app_harness_accepts_only_receipt_dev_and_swingtrade_app() -> None:
    assert target_problem(HOST, PORT, DATABASE, ROLE) is None
    assert target_problem(HOST, 5432, DATABASE, ROLE) == "TARGET_REFUSED"
    assert target_problem(HOST, PORT, "swingtrade_receipt_test", ROLE) == "TARGET_REFUSED"
    assert target_problem(HOST, PORT, DATABASE, "swingtrade_test_runner") == "TARGET_REFUSED"
    assert target_problem(HOST, PORT, DATABASE, "swingtrade_migrator") == "TARGET_REFUSED"
    assert target_problem("localhost", PORT, DATABASE, ROLE) == "TARGET_REFUSED"


def test_empty_application_password_is_absent() -> None:
    assert credential_problem("") == "CREDENTIALS_ABSENT"
    assert credential_problem("present") is None


def test_app_harness_does_not_name_the_test_runner_grant() -> None:
    text = HARNESS.read_text(encoding="utf-8")
    assert GRANT == "SWINGTRADE_PAPER_APP_GRANT"
    assert CAMPAIGN == "LANE4_PAPER_APP_RUNTIME_20261221"
    assert 'DATABASE = "swingtrade_receipt_dev"' in text
    assert 'DATABASE = "swingtrade_receipt_test"' not in text
    assert "SWINGTRADE_PAPER_CERT_GRANT" not in text
    assert "swingtrade_receipt_dev" in text
    assert "paper_app_intent_09" in text
    assert "COUNTER_CROSS_CONTAMINATION" in text
    assert "AUTH_ATTEMPT_LIMIT = 3" in text
    tree = ast.parse(text)
    called = {
        node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    assert "urlopen" not in called


def _accepted_grants() -> dict[str, dict[str, bool]]:
    grants = {
        table: {
            "SELECT": True,
            "INSERT": True,
            "UPDATE": table == OUTBOX_TABLE,
            "DELETE": False,
            "TRUNCATE": False,
        }
        for table in TABLES
    }
    grants[VERSION_TABLE] = {
        "SELECT": True,
        "INSERT": False,
        "UPDATE": False,
        "DELETE": False,
        "TRUNCATE": False,
    }
    return grants


def test_reviewed_grant_matrix_requires_outbox_update_only() -> None:
    assert privilege_problem(_accepted_grants()) is None
    missing = _accepted_grants()
    missing[OUTBOX_TABLE]["UPDATE"] = False
    assert privilege_problem(missing) == "PRIVILEGE_ABSENT"
    for table in TABLES:
        if table == OUTBOX_TABLE:
            continue
        excess = _accepted_grants()
        excess[table]["UPDATE"] = True
        assert privilege_problem(excess) == "PRIVILEGE_EXCESS"
    for table in TABLES:
        denied = _accepted_grants()
        denied[table]["DELETE"] = True
        assert privilege_problem(denied) == "PRIVILEGE_EXCESS"
        truncated = _accepted_grants()
        truncated[table]["TRUNCATE"] = True
        assert privilege_problem(truncated) == "PRIVILEGE_EXCESS"


def test_rejected_password_retries_without_consuming_write_authority() -> None:
    assert AUTH_ATTEMPT_LIMIT == 3
    assert authentication_retry_problem("28P01", 1) == "AUTHENTICATION_RETRY"
    assert authentication_retry_problem("28P01", 2) == "AUTHENTICATION_RETRY"
    assert authentication_retry_problem("28P01", 3) == "AUTHENTICATION_FAILED"
    assert authentication_retry_problem("3D000", 1) is None
    prompts = {"count": 0}

    def reader(_prompt: str) -> str:
        prompts["count"] += 1
        return "wrong" if prompts["count"] < 3 else "accepted"

    def login(secret: str) -> None:
        if secret != "accepted":
            raise CertStop("AUTHENTICATION_FAILED")

    assert collect_attended_secret(reader, login) == "accepted"
    assert prompts["count"] == 3
