"""Final-writer PostgreSQL grant isolation. No database connection."""

from __future__ import annotations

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
