"""Offline guards for the application-role read-only inventory. No database."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from tests.integration import paper_app_readonly_inventory as inventory
from tests.integration.paper_app_readonly_inventory import (
    AUTH_ATTEMPT_LIMIT,
    CAMPAIGN,
    DATABASE,
    GRANT,
    HOST,
    PORT,
    ROLE,
    TEST_DATABASE,
    InventoryStop,
    authentication_retry_problem,
    authorized,
    collect_secret,
    privilege_matrix_problem,
    run_inventory,
    target_problem,
)

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "tests" / "integration" / "paper_app_readonly_inventory.py"


def test_inventory_refuses_without_the_named_grant(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv(GRANT, raising=False)
    monkeypatch.setattr(inventory, "RESULT_PATH", tmp_path / "inventory-result.txt")
    assert authorized() is False
    assert run_inventory() == 2
    recorded = (tmp_path / "inventory-result.txt").read_text(encoding="utf-8")
    assert "RESULT=INVENTORY_NOT_AUTHORIZED" in recorded
    assert "password" not in recorded.lower()


def test_inventory_accepts_only_receipt_dev_and_swingtrade_app() -> None:
    assert GRANT == "SWINGTRADE_PAPER_APP_INVENTORY_GRANT"
    assert CAMPAIGN == "LANE4_PAPER_APP_INVENTORY_20261221"
    assert target_problem(HOST, PORT, DATABASE, ROLE) is None
    assert target_problem(HOST, 5432, DATABASE, ROLE) == "TARGET_REFUSED"
    assert target_problem(HOST, PORT, TEST_DATABASE, ROLE) == "TARGET_REFUSED"
    assert target_problem(HOST, PORT, DATABASE, "swingtrade_migrator") == "TARGET_REFUSED"
    assert target_problem("localhost", PORT, DATABASE, ROLE) == "TARGET_REFUSED"


def test_inventory_grant_matrix_and_password_retry() -> None:
    accepted = {
        table: {
            "SELECT": True,
            "INSERT": True,
            "UPDATE": table == "outbox_items",
            "DELETE": False,
            "TRUNCATE": False,
        }
        for table in (
            "order_intents",
            "domain_events",
            "idempotency_records",
            "outbox_items",
            "instruction_receipts",
        )
    }
    assert privilege_matrix_problem(accepted) is None
    missing = {table: dict(held) for table, held in accepted.items()}
    missing["outbox_items"]["UPDATE"] = False
    assert privilege_matrix_problem(missing) == "PRIVILEGE_ABSENT"
    excess = {table: dict(held) for table, held in accepted.items()}
    excess["order_intents"]["UPDATE"] = True
    assert privilege_matrix_problem(excess) == "PRIVILEGE_EXCESS"
    assert AUTH_ATTEMPT_LIMIT == 3
    assert authentication_retry_problem("28P01", 2) == "AUTHENTICATION_RETRY"
    assert authentication_retry_problem("28P01", 3) == "AUTHENTICATION_FAILED"
    prompts = {"count": 0}

    def reader(_prompt: str) -> str:
        prompts["count"] += 1
        return "bad" if prompts["count"] == 1 else "good"

    def login(secret: str) -> None:
        if secret != "good":
            raise InventoryStop("AUTHENTICATION_FAILED")

    assert collect_secret(reader, login) == "good"
    assert prompts["count"] == 2


def test_inventory_source_is_select_only_and_names_no_write_grant() -> None:
    text = SOURCE.read_text(encoding="utf-8")
    assert "SWINGTRADE_PAPER_APP_GRANT" not in text
    assert "INSERT INTO" not in text
    assert "DELETE FROM" not in text
    assert "CREATE TABLE" not in text
    tree = ast.parse(text)
    called = {
        node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    assert "urlopen" not in called
    assert "record_paper_intent" not in called
