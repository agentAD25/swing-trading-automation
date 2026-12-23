"""Unattended production dispatch. Attended Track A CLI is not the runtime path."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_production_runtime import (
    classify_unattended_sitting,
    classify_unattended_statsedge_sitting,
    discover_unattended_statsedge_instruction,
    dispatch_production,
    issue_unattended_operational_release,
    main,
)

_SRC = Path(__file__).resolve().parents[2] / "src" / "swingtrade"
_NOW = datetime(2026, 12, 21, 18, 0, tzinfo=UTC)


def _isolate_cycle_lock(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("LANE2_UNATTENDED_RUNTIME", "1")
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_grant.program_data_directory",
        lambda: tmp_path,
    )
    (tmp_path / "swing-trading" / "lane2-paper-standing").mkdir(parents=True)


def test_production_runtime_does_not_reenter_attended_cli() -> None:
    source = (_SRC / "alpaca_paper_production_runtime.py").read_text(encoding="utf-8")
    assert "classify_unattended_sitting(" in source
    assert "classify_operational_sitting()" not in source
    assert 'os.environ["LANE2_UNATTENDED_RUNTIME"] = "1"' in source
    assert "issue_unattended_operational_release(" in source


def test_unattended_sitting_refuses_historical_test_a() -> None:
    with pytest.raises(GrantError) as caught:
        classify_unattended_sitting(
            {
                "instruction_id": "direct_aapl_test_a",
                "symbol": "AAPL",
                "side": "BUY",
                "source": "DIRECT_AAPL",
                "quantity": "1",
                "limit_price": "338",
            },
            now=_NOW,
            session_status="SESSION_ALREADY_CURRENT",
        )
    assert caught.value.reason == "HISTORICAL_TEST_A_QUARANTINED"


def test_unattended_release_issuance_refuses_historical_test_a() -> None:
    with pytest.raises(GrantError) as caught:
        issue_unattended_operational_release(
            {
                "instruction_id": "direct_aapl_test_a",
                "symbol": "AAPL",
                "side": "BUY",
                "quantity": "1",
                "limit_price": "338",
            }
        )
    assert caught.value.reason == "HISTORICAL_TEST_A_QUARANTINED"


def test_activate_only_does_not_require_order_entry_window_in_source() -> None:
    source = (_SRC / "alpaca_paper_production_runtime.py").read_text(encoding="utf-8")
    assert "if not activate_only:" in source
    assert "require_order_entry_window(effective, now=current)" in source


def test_scheduled_entry_is_activate_only() -> None:
    source = (_SRC / "alpaca_paper_production_runtime.py").read_text(encoding="utf-8")
    assert 'activate_only": "True"' in source
    assert "discover_unattended_statsedge_instruction()" in source
    assert "classify_unattended_statsedge_sitting(" in source
    assert "direct_aapl_test_a" in source
    assert 'instruction_id": "direct_aapl_replacement_01"' not in source
    result = dispatch_production(
        {
            "symbol": "AAPL",
            "side": "BUY",
            "source": "DIRECT_AAPL",
            "quantity": "1",
            "limit_price": "338",
            "host": "paper-api.alpaca.markets",
            "instruction_id": "direct_aapl_test_a",
        }
    )
    assert result["submit_calls"] == 0
    assert result["live"] == "DENIED"


def test_unattended_dispatch_loads_durable_consume_classes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = (_SRC / "alpaca_paper_production_runtime.py").read_text(encoding="utf-8")
    assert "inspect_durable_consume_classes()" in source
    monkeypatch.setenv("LANE2_UNATTENDED_RUNTIME", "1")
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.inspect_durable_consume_classes",
        lambda: ["A", "A", "A", "A", "H"],
    )
    result = dispatch_production(
        {
            "symbol": "AAPL",
            "side": "BUY",
            "source": "DIRECT_AAPL",
            "quantity": "1",
            "limit_price": "338",
            "host": "paper-api.alpaca.markets",
            "instruction_id": "unattended_activate_only",
            "activate_only": "True",
        }
    )
    assert result["submit_calls"] == 0
    assert result["live"] == "DENIED"
    assert result["reason"] != "HISTORICAL_TEST_A_QUARANTINED"


def test_no_signal_discovery_is_absent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("LANE3_STATSEDGE_HANDOFF_ROOT", str(tmp_path))
    monkeypatch.delenv("LANE2_STATSEDGE_HANDOFF_PATH", raising=False)
    assert discover_unattended_statsedge_instruction() is None


def test_unattended_statsedge_sitting_refuses_historical_test_a() -> None:
    with pytest.raises(GrantError) as caught:
        classify_unattended_statsedge_sitting(
            {
                "instruction_id": "direct_aapl_test_a",
                "symbol": "AAPL",
                "side": "BUY",
                "source": "STATSEDGE",
                "quantity": "1",
                "limit_price": "10",
            },
            now=_NOW,
            session_status="SESSION_ALREADY_CURRENT",
        )
    assert caught.value.reason == "HISTORICAL_TEST_A_QUARANTINED"


def test_main_no_signal_cycle_stays_activated(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _isolate_cycle_lock(monkeypatch, tmp_path)
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.dispatch_production",
        lambda _instruction: {
            "status": "ACTIVATED",
            "reason": "UNATTENDED_RUNTIME_ACTIVATED",
            "submit_calls": 0,
            "live": "DENIED",
        },
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.discover_unattended_statsedge_instruction",
        lambda: None,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.reconcile_published_acknowledged_fill",
        lambda: None,
    )
    assert main() == 0
    text = capsys.readouterr().out
    assert text.count("UNATTENDED_CYCLE_OUTCOME=") == 1
    assert text.count("UNATTENDED_STATUS=") == 1
    assert "UNATTENDED_CYCLE_OUTCOME=ACTIVATE_ONLY_NO_SUBMISSION" in text
    assert "UNATTENDED_STATUS=ACTIVATED" in text
    assert "UNATTENDED_SUBMIT_CALLS=0" in text
    assert "LIVE=DENIED" in text


def test_main_synthetic_instruction_uses_production_dispatch(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    seen: list[dict[str, str]] = []

    def _dispatch(instruction: dict[str, str]) -> dict[str, object]:
        seen.append(instruction)
        if instruction.get("activate_only") == "True":
            return {
                "status": "ACTIVATED",
                "reason": "UNATTENDED_RUNTIME_ACTIVATED",
                "submit_calls": 0,
                "live": "DENIED",
            }
        return {
            "status": "BLOCKED",
            "reason": "ORDER_ENTRY_WINDOW_CLOSED",
            "submit_calls": 0,
            "live": "DENIED",
        }

    _isolate_cycle_lock(monkeypatch, tmp_path)
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.dispatch_production",
        _dispatch,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.discover_unattended_statsedge_instruction",
        lambda: {
            "symbol": "AAPL",
            "side": "BUY",
            "source": "STATSEDGE",
            "quantity": "1",
            "limit_price": "10",
            "host": "paper-api.alpaca.markets",
            "instruction_id": "statsedge_instruction_01",
            "activate_only": "False",
        },
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.reconcile_published_acknowledged_fill",
        lambda: None,
    )
    assert main() == 1
    text = capsys.readouterr().out
    assert seen[1]["source"] == "STATSEDGE"
    assert seen[1]["instruction_id"] == "statsedge_instruction_01"
    assert text.count("UNATTENDED_CYCLE_OUTCOME=") == 1
    assert text.count("UNATTENDED_STATUS=") == 1
    assert "UNATTENDED_CYCLE_OUTCOME=BLOCKED" in text
    assert "UNATTENDED_STATUS=BLOCKED" in text
    assert "UNATTENDED_STATUS=ACTIVATED" not in text
    assert "UNATTENDED_SUBMIT_CALLS=0" in text
    assert "LIVE=DENIED" in text
    assert "api.alpaca.markets" not in text.replace("paper-api.alpaca.markets", "")


def test_live_host_is_denied_on_unattended_dispatch() -> None:
    result = dispatch_production(
        {
            "symbol": "AAPL",
            "side": "BUY",
            "source": "STATSEDGE",
            "quantity": "1",
            "limit_price": "10",
            "host": "api.alpaca.markets",
            "instruction_id": "statsedge_instruction_01",
        }
    )
    assert result["status"] == "BLOCKED"
    assert result["reason"] == "LIVE_DENIED"
    assert result["submit_calls"] == 0
    assert result["live"] == "DENIED"
