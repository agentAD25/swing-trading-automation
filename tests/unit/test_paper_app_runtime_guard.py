"""Offline guards for the application-role PAPER harness. No database."""

from __future__ import annotations

import ast
from pathlib import Path

from tests.integration.test_paper_writer_postgres_app import (
    CAMPAIGN,
    DATABASE,
    GRANT,
    HOST,
    PORT,
    ROLE,
    credential_problem,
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
    tree = ast.parse(text)
    called = {
        node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    assert "urlopen" not in called
