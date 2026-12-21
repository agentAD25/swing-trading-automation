"""Credential canaries. Secrets must not appear in diagnostics or artifacts."""

from __future__ import annotations

from pathlib import Path

from tests.integration.alpaca_paper_attempt_postgres import (
    classify_connect_failure,
    redact_secret_text,
    sanitized_junit_failures,
)
from tests.integration.test_alpaca_paper_runtime_app_role import runtime_connect_error

_CANARY = "CANARY_APP_ROLE_PASSWORD_9f3a"


def test_redact_secret_text_removes_password_and_url() -> None:
    raw = (
        f"could not connect postgresql+psycopg://swingtrade_app:{_CANARY}"
        "@127.0.0.1:5433/swingtrade_receipt_dev password="
        + _CANARY
    )
    cleaned = redact_secret_text(raw, extra_secrets=(_CANARY,))
    assert _CANARY not in cleaned
    assert "postgresql+psycopg://" not in cleaned
    assert "[redacted]" in cleaned


def test_runtime_connect_error_hides_canary() -> None:
    error = RuntimeError(
        f"connection failed for postgresql+psycopg://swingtrade_app:{_CANARY}@127.0.0.1/db"
    )
    message = runtime_connect_error(error)
    assert _CANARY not in message
    assert "://" not in message


def test_classify_connect_failure_hides_canary() -> None:
    error = RuntimeError(f"password authentication failed for user {_CANARY}")
    assert _CANARY not in classify_connect_failure(error)


def test_junit_failures_redact_canary(tmp_path: Path) -> None:
    xml = tmp_path / "canary.xml"
    xml.write_text(
        """<?xml version="1.0"?>
<testsuite>
  <testcase name="test_runtime_app_identity_role_and_revision">
    <failure message="postgresql+psycopg://swingtrade_app:CANARY_APP_ROLE_PASSWORD_9f3a@127.0.0.1/db">
      password CANARY_APP_ROLE_PASSWORD_9f3a
    </failure>
  </testcase>
</testsuite>
""",
        encoding="utf-8",
    )
    report = sanitized_junit_failures(str(xml))
    assert _CANARY not in report
    assert "[redacted]" in report
