"""Attended CLI successive-instruction identity. Test A stays quarantined."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from swingtrade.alpaca_paper_acceptance_cli import classify_operational_sitting
from tests.unit.test_alpaca_paper_final_combined_acceptance import _cli_env
from tests.unit.test_alpaca_paper_lifecycle import Connections, MemoryLedger, _UnitSynthetic

_NOW = datetime(2026, 12, 21, 15, 0, tzinfo=UTC)


def test_production_cli_quarantines_historical_test_a(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _cli_env(monkeypatch, track="A")
    code, lines = classify_operational_sitting(now=_NOW)
    text = "\n".join(lines)
    assert code == 1
    assert "TWO_TRACK_DENIED HISTORICAL_TEST_A_QUARANTINED" in text
    assert "SUBMIT_CALLS=0" in text
    assert "INSTRUCTION_IDENTITY_MISMATCH" not in text


def test_track_a_successive_instruction_is_not_identity_mismatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _cli_env(monkeypatch, track="A")
    monkeypatch.setenv("LANE2_INSTRUCTION_ID", "direct_aapl_replacement_01")
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_acceptance_cli.application_role_certified",
        lambda: True,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.application_role_certified",
        lambda: True,
    )
    ledger = MemoryLedger()
    links = Connections(ledger)
    code, lines = classify_operational_sitting(
        now=_NOW,
        ledger=ledger,
        open_writer=links.open,
        open_reader=links.open,
        commit=links.commit,
        close=links.close,
        synthetic=_UnitSynthetic(),
    )
    text = "\n".join(lines)
    assert "INSTRUCTION_IDENTITY_MISMATCH" not in text
    assert "HISTORICAL_TEST_A_QUARANTINED" not in text
    assert "INSTRUCTION_ID=direct_aapl_replacement_01" in text
    assert code in {0, 2}
