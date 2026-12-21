"""Final-writer PostgreSQL grant isolation. No database connection."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from tests.integration.alpaca_paper_attempt_postgres import live_requested, target_refusal
from tests.integration.test_alpaca_paper_final_writer_postgres import (
    FINAL_WRITER_GRANT_ENV,
    final_writer_live_requested,
)


def test_m11_grant_does_not_authorize_final_writer_sitting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SWINGTRADE_M11_POSTGRES_GRANT", "1")
    monkeypatch.setenv(
        "SWINGTRADE_TEST_POSTGRES_URL",
        "postgresql+psycopg://swingtrade_migrator:x@127.0.0.1:5433/swingtrade_receipt_test",
    )
    monkeypatch.delenv(FINAL_WRITER_GRANT_ENV, raising=False)
    assert live_requested() is True
    assert final_writer_live_requested() is False


def test_final_writer_grant_and_url_are_both_required(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("SWINGTRADE_M11_POSTGRES_GRANT", raising=False)
    monkeypatch.delenv(FINAL_WRITER_GRANT_ENV, raising=False)
    monkeypatch.delenv("SWINGTRADE_TEST_POSTGRES_URL", raising=False)
    assert final_writer_live_requested() is False
    monkeypatch.setenv(FINAL_WRITER_GRANT_ENV, "1")
    assert final_writer_live_requested() is False
    monkeypatch.setenv(
        "SWINGTRADE_TEST_POSTGRES_URL",
        "postgresql+psycopg://swingtrade_migrator:x@127.0.0.1:5433/swingtrade_receipt_test",
    )
    assert final_writer_live_requested() is True


def test_final_writer_sitting_script_refuses_m11_grant_alone() -> None:
    root = Path(__file__).resolve().parents[2]
    script = root / "scripts" / "lane2_final_writer_postgres_acceptance.ps1"
    env = os.environ.copy()
    env.pop("SWINGTRADE_LANE2_FINAL_WRITER_POSTGRES_GRANT", None)
    env["SWINGTRADE_M11_POSTGRES_GRANT"] = "1"
    env["SWINGTRADE_TEST_POSTGRES_URL"] = (
        "postgresql+psycopg://swingtrade_migrator:x@127.0.0.1:5433/swingtrade_receipt_test"
    )
    result = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script),
            "-ExpectedCommit",
            "0" * 40,
            "-ExpectedTree",
            "0" * 40,
            "-AuthorizationName",
            "OPERATOR_LANE2_FINAL_PAPER_WRITER_CONSUMER_TEST_ONLY_AUTHORIZED",
        ],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode == 2
    assert "LANE2_FINAL_WRITER_POSTGRES_NOT_RUN" in result.stdout


def test_final_writer_grant_without_atomic_writer_stays_not_run() -> None:
    from swingtrade.alpaca_paper_lifecycle import writer_supports_campaign_ceiling

    root = Path(__file__).resolve().parents[2]
    script = root / "scripts" / "lane2_final_writer_postgres_acceptance.ps1"
    commit = subprocess.check_output(
        ["git", "-C", str(root), "rev-parse", "HEAD"], text=True
    ).strip()
    tree = subprocess.check_output(
        ["git", "-C", str(root), "rev-parse", "HEAD^{tree}"], text=True
    ).strip()
    env = os.environ.copy()
    env.pop("SWINGTRADE_LANE2_FINAL_WRITER_POSTGRES_GRANT", None)
    env.pop("SWINGTRADE_TEST_POSTGRES_URL", None)
    result = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script),
            "-ExpectedCommit",
            commit,
            "-ExpectedTree",
            tree,
            "-AuthorizationName",
            "OPERATOR_LANE2_FINAL_PAPER_WRITER_CONSUMER_TEST_ONLY_AUTHORIZED",
        ],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert writer_supports_campaign_ceiling() is True
    assert result.returncode == 2
    assert "LANE2_FINAL_WRITER_POSTGRES_NOT_RUN" in result.stdout
    source = script.read_text(encoding="utf-8")
    assert "ATOMIC_WRITER_REQUIRED" in source
    prompt = (
        "PostgreSQL swingtrade_migrator password "
        "(127.0.0.1:5433 / swingtrade_receipt_test)"
    )
    assert prompt in source


def test_final_writer_target_refuses_protected_and_production_shapes() -> None:
    refused = (
        "",
        "postgresql+psycopg://swingtrade_migrator:x@127.0.0.1:5432/swingtrade_receipt_test",
        "postgresql+psycopg://swingtrade_app:x@127.0.0.1:5433/swingtrade_receipt_dev",
        "postgresql+psycopg://postgres:x@127.0.0.1:5433/postgres",
        "postgresql+psycopg://swingtrade_migrator:x@127.0.0.1:5433/swingtrade_receipt_dev",
    )
    for url in refused:
        assert target_refusal(url) is not None
