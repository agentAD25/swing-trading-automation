"""Unattended StatsEdge production-path checks. Synthetic broker only."""

from __future__ import annotations

import json
import os
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import ObservationSet
from swingtrade.alpaca_paper_production_runtime import (
    classify_scheduled_cycle_outcome,
    classify_unattended_statsedge_sitting,
    discover_unattended_statsedge_instruction,
    dispatch_production,
    run_scheduled_cycle,
)
from swingtrade.alpaca_paper_release_consume import MemoryReleaseStore
from swingtrade.group4_email.signal_eligibility import FORWARD_HANDOFF_BANNER
from tests.unit.test_alpaca_paper_lifecycle import Connections, MemoryLedger
from tests.unit.test_alpaca_paper_public_cli_e2e import _bind_positive_path, _Grant
from tests.unit.test_alpaca_paper_unattended_runtime import _policy

_NOW = datetime(2026, 12, 28, 15, 0, tzinfo=UTC)
_STARTED = _NOW - timedelta(minutes=10)
_RELEASE = "a" * 64
_INSTRUCTION = "statsedge_instruction_01"


@pytest.fixture(autouse=True)
def _restore_unattended_runtime_env() -> object:
    previous = os.environ.get("LANE2_UNATTENDED_RUNTIME")
    yield
    if previous is None:
        os.environ.pop("LANE2_UNATTENDED_RUNTIME", None)
    else:
        os.environ["LANE2_UNATTENDED_RUNTIME"] = previous


def _packet(**overrides: str) -> str:
    fields = {
        "authenticated": "True",
        "unauthenticated": "False",
        "incomplete": "False",
        "historical": "False",
        "current": "True",
        "amended": "False",
        "instrument": "AAPL",
        "side": "BUY",
        "entry": "10",
        "quantity": "1",
        "order_type": "LIMIT",
        "time_in_force": "DAY",
        "candidate_id": _INSTRUCTION,
        "content_digest": "b" * 64,
        "replay": "NEW",
        "economic_admission": "True",
        "broker_submission": "True",
        "executable": "True",
        "order_intent": "NONE",
        "source_fingerprint": "c" * 64,
    }
    fields.update(overrides)
    lines = [FORWARD_HANDOFF_BANNER]
    lines.extend(f"{key}={value}" for key, value in fields.items())
    lines.append(FORWARD_HANDOFF_BANNER)
    return "\n".join(lines)


def _write_grant(directory: Path, **overrides: object) -> Path:
    now = int(time.time())
    document: dict[str, object] = {
        "campaign_id": "OPERATOR_LANE2_ALPACA_PAPER_VALIDATION_CAMPAIGN_AUTHORIZED",
        "content_digest": "b" * 64,
        "decision": "OPERATOR_LANE3_STATSEDGE_PAPER_INSTRUCTION_AUTHORIZED",
        "direction": "BUY",
        "economic_policy": "OPERATOR_LANE3_STATSEDGE_PAPER_ECONOMIC_ADMISSION_AUTHORIZED",
        "entry": "10",
        "expires_at": now + 3600,
        "instrument": "AAPL",
        "instruction_id": _INSTRUCTION,
        "max_notional": "500",
        "order_type": "LIMIT",
        "quantity": "1",
        "received_at": now - 10,
        "revoked": False,
        "signal_at": now - 20,
        "source_fingerprint": "c" * 64,
        "time_in_force": "DAY",
    }
    document.update(overrides)
    path = directory / "instruction-grant.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def _observed(**overrides: object) -> ObservationSet:
    values: dict[str, object] = {
        "account_id": "acct",
        "clock_open": True,
        "asset_tradable": True,
        "position": Decimal("0"),
        "open_orders": 0,
        "day_count": 0,
        "campaign_count": 0,
        "observed_at": _NOW,
    }
    values.update(overrides)
    return ObservationSet(**values)  # type: ignore[arg-type]


def _bind_statsedge(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    ledger: MemoryLedger,
    store: MemoryReleaseStore,
    links: Connections,
    observed: ObservationSet | None = None,
    packet: str | None = None,
    grant: bool = True,
) -> list[dict[str, str]]:
    monkeypatch.setenv("LANE2_UNATTENDED_RUNTIME", "0")
    path = tmp_path / "authentic-forward-handoff.txt"
    path.write_text(packet or _packet(), encoding="utf-8")
    if grant:
        _write_grant(tmp_path)
    monkeypatch.setenv("LANE2_STATSEDGE_HANDOFF_PATH", str(path))
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_statsedge_consumer.economic_admission_accepted",
        lambda: True,
    )
    calls = _bind_positive_path(
        monkeypatch,
        ledger=ledger,
        store=store,
        links=links,
        observed=observed or _observed(),
    )
    identity = {"commit": "a" * 40, "tree": "b" * 40, "status": "VERIFIED"}
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_m13_acceptance.checkout_identity", lambda: identity
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_campaign._session_start", lambda _root: _STARTED
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_operational_release.load_published_release",
        lambda: (
            {
                "instruction_id": _INSTRUCTION,
                "track": "STATSEDGE",
                "commit": "a" * 40,
                "tree": "b" * 40,
                "side": "BUY",
            },
            _RELEASE,
        ),
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_acceptance_cli.production_admission_counts",
        lambda _order, _observed_at: (0, 0),
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_acceptance_cli.IntegratedPaperLedger", lambda: ledger
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_acceptance_cli.production_open_connection",
        links.open,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_acceptance_cli.production_commit",
        lambda connection: (links.commit(connection), store.commit(connection)),
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_acceptance_cli.production_close", links.close
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.authorize_campaign", lambda: _Grant()
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_campaign.authorize_campaign", lambda: _Grant()
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.operational_order_gate",
        lambda: None,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.operational_order_gate",
        lambda: None,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.IntegratedPaperLedger", lambda: ledger
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.load_standing_authorization",
        lambda now=None: _policy(),
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.evaluate_premarket_readiness",
        lambda **_kwargs: {"status": "READY"},
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.load_runtime_delegated_signer",
        lambda: b"delegated",
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.production_activation_effective",
        lambda: True,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_campaign.renew_unattended_session",
        lambda: "SESSION_ALREADY_CURRENT",
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.inspect_durable_consume_classes",
        lambda: [],
    )
    return calls


def _instruction() -> dict[str, str]:
    return {
        "symbol": "AAPL",
        "side": "BUY",
        "source": "STATSEDGE",
        "quantity": "1",
        "limit_price": "10",
        "host": "paper-api.alpaca.markets",
        "instruction_id": _INSTRUCTION,
        "activate_only": "False",
    }


def test_valid_statsedge_instruction_reaches_dispatch_once(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)
    calls = _bind_statsedge(
        monkeypatch, tmp_path, ledger=ledger, store=store, links=links
    )
    discovered = discover_unattended_statsedge_instruction()
    assert discovered is not None
    assert discovered["instruction_id"] == _INSTRUCTION
    result = dispatch_production(discovered, now=_NOW)
    assert result["status"] == "SUBMITTED"
    assert result["submit_calls"] == 1
    assert result["live"] == "DENIED"
    assert len(calls) == 1
    assert calls[0]["side"] == "buy"
    replay = dispatch_production(discovered, now=_NOW)
    assert replay["submit_calls"] == 0
    assert len(calls) == 1


def test_position_cap_blocks_additional_statsedge_buy(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)
    calls = _bind_statsedge(
        monkeypatch,
        tmp_path,
        ledger=ledger,
        store=store,
        links=links,
        observed=_observed(position=Decimal("1")),
    )
    result = dispatch_production(_instruction(), now=_NOW)
    assert result["status"] == "BLOCKED"
    assert result["reason"] == "POSITION_LIMIT"
    assert result["submit_calls"] == 0
    assert calls == []


def test_open_unresolved_order_blocks_duplicate_statsedge_buy(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)
    calls = _bind_statsedge(
        monkeypatch,
        tmp_path,
        ledger=ledger,
        store=store,
        links=links,
        observed=_observed(open_orders=1),
    )
    result = dispatch_production(_instruction(), now=_NOW)
    assert result["status"] == "BLOCKED"
    assert result["reason"] == "OPEN_ORDER_LIMIT"
    assert result["submit_calls"] == 0
    assert calls == []


def test_missing_instruction_grant_fails_closed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)
    _bind_statsedge(
        monkeypatch, tmp_path, ledger=ledger, store=store, links=links, grant=False
    )
    with pytest.raises(GrantError) as caught:
        discover_unattended_statsedge_instruction()
    assert caught.value.reason == "INSTRUCTION_GRANT_DENIED"


def test_expired_instruction_grant_fails_closed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "authentic-forward-handoff.txt"
    path.write_text(_packet(), encoding="utf-8")
    _write_grant(tmp_path, expires_at=int(time.time()) - 1)
    monkeypatch.setenv("LANE2_STATSEDGE_HANDOFF_PATH", str(path))
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_statsedge_consumer.economic_admission_accepted",
        lambda: True,
    )
    with pytest.raises(GrantError) as caught:
        discover_unattended_statsedge_instruction()
    assert caught.value.reason == "INSTRUCTION_GRANT_DENIED"


def test_research_only_and_incomplete_instructions_fail_closed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "authentic-forward-handoff.txt"
    path.write_text(
        _packet(executable="False", broker_submission="False"), encoding="utf-8"
    )
    _write_grant(tmp_path)
    monkeypatch.setenv("LANE2_STATSEDGE_HANDOFF_PATH", str(path))
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_statsedge_consumer.economic_admission_accepted",
        lambda: True,
    )
    with pytest.raises(GrantError):
        discover_unattended_statsedge_instruction()
    path.write_text(_packet(quantity="NONE", incomplete="True"), encoding="utf-8")
    with pytest.raises(GrantError):
        discover_unattended_statsedge_instruction()


def test_unattended_sell_and_live_remain_denied() -> None:
    with pytest.raises(GrantError) as sell:
        classify_unattended_statsedge_sitting(
            {**_instruction(), "side": "SELL"},
            now=_NOW,
            session_status="SESSION_ALREADY_CURRENT",
        )
    assert sell.value.reason == "UNATTENDED_SELL_DENIED"
    live = dispatch_production(
        {**_instruction(), "host": "api.alpaca.markets"},
        policy=_policy(),
        now=_NOW,
    )
    assert live["reason"] == "LIVE_DENIED"
    assert live["submit_calls"] == 0


def test_scheduled_cycle_discovers_and_dispatches_statsedge(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)
    calls = _bind_statsedge(
        monkeypatch, tmp_path, ledger=ledger, store=store, links=links
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_grant.program_data_directory",
        lambda: tmp_path,
    )
    (tmp_path / "swing-trading" / "lane2-paper-standing").mkdir(parents=True)
    monkeypatch.setenv("LANE2_UNATTENDED_RUNTIME", "0")

    real_dispatch = dispatch_production

    def _dispatch(instruction: dict[str, str]) -> dict[str, object]:
        if instruction.get("activate_only") == "True":
            return {
                "status": "ACTIVATED",
                "reason": "UNATTENDED_RUNTIME_ACTIVATED",
                "submit_calls": 0,
                "live": "DENIED",
            }
        return real_dispatch(instruction, now=_NOW)

    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.dispatch_production",
        _dispatch,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.reconcile_published_acknowledged_fill",
        lambda: None,
    )
    code = run_scheduled_cycle()
    assert code == 0
    assert len(calls) == 1


def test_recovery_failure_is_blocked_not_activate_only() -> None:
    outcome, terminal = classify_scheduled_cycle_outcome(
        activation={
            "status": "ACTIVATED",
            "reason": "UNATTENDED_RUNTIME_ACTIVATED",
            "submit_calls": 0,
            "live": "DENIED",
        },
        discovery_error="HISTORICAL_IDENTITY_MALFORMED",
    )
    assert outcome == "BLOCKED"
    assert terminal["status"] == "BLOCKED"
    assert terminal["reason"] == "HISTORICAL_IDENTITY_MALFORMED"
    assert terminal["submit_calls"] == 0


def test_no_signal_cycle_is_activate_only(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_grant.program_data_directory",
        lambda: tmp_path,
    )
    (tmp_path / "swing-trading" / "lane2-paper-standing").mkdir(parents=True)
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
    from swingtrade.alpaca_paper_production_runtime import main

    assert main() == 0
    text = capsys.readouterr().out
    assert text.count("UNATTENDED_CYCLE_OUTCOME=") == 1
    assert "UNATTENDED_CYCLE_OUTCOME=ACTIVATE_ONLY_NO_SUBMISSION" in text
    assert "LIVE=DENIED" in text
