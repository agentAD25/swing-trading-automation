"""Gated runtime database construction. Offline only. No credentials."""

from __future__ import annotations

import pytest

from swingtrade.alpaca_paper_acceptance_cli import production_open_connection
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import refuse_operational_connection
from swingtrade.alpaca_paper_runtime_db import (
    refuse_caller_database_override,
    runtime_target,
)


def test_runtime_target_matches_application_role_contract() -> None:
    target = runtime_target()
    assert target["host"] == "127.0.0.1"
    assert target["port"] == 5433
    assert target["database"] == "swingtrade_receipt_dev"
    assert target["role"] == "swingtrade_app"
    assert target["revision"] == "0004_instruction_receipts"


def test_caller_database_url_override_is_denied(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://example")
    with pytest.raises(GrantError) as caught:
        refuse_caller_database_override()
    assert caught.value.reason == "DATABASE_URL_OVERRIDE_DENIED"


def test_production_connection_stays_closed() -> None:
    with pytest.raises(GrantError) as caught:
        production_open_connection()
    assert caught.value.reason == "ORDER_DURABILITY_UNAVAILABLE"
    with pytest.raises(GrantError) as refused:
        refuse_operational_connection()
    assert refused.value.reason == "ORDER_DURABILITY_UNAVAILABLE"
