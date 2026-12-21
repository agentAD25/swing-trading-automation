"""Unattended PAPER runtime checks. Synthetic only. No broker POST."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from swingtrade.alpaca_paper_credential_inventory import canonical_names
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_premarket_readiness import evaluate_premarket_readiness
from swingtrade.alpaca_paper_runtime_custody import protect_bytes, unprotect_bytes
from swingtrade.alpaca_paper_standing_authorization import (
    STANDING_DECISION,
    instruction_authorized,
    load_standing_authorization,
)
from swingtrade.alpaca_paper_unattended_runtime import process_instruction


def _synthetic_submit() -> object:
    submit = type("S", (), {})()
    submit.synthetic_boundary = True
    submit.exchange = lambda _request: None
    return submit


def _policy(**overrides: object) -> dict[str, object]:
    values: dict[str, object] = {
        "decision": STANDING_DECISION,
        "environment": "PAPER_VALIDATION",
        "host": "paper-api.alpaca.markets",
        "account_id": "acct",
        "instruments": ["AAPL"],
        "instruction_sources": ["DIRECT_AAPL", "STATSEDGE"],
        "directions": ["BUY"],
        "max_qty": "1",
        "max_notional": "500",
        "max_open": 1,
        "max_position": 1,
        "max_new_per_day": 3,
        "max_new_campaign": 8,
        "order_type": "LIMIT",
        "time_in_force": "DAY",
        "session_hours": 2,
        "instruction_freshness_seconds": 300,
        "expires_at": (datetime.now(UTC) + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "revoked": False,
        "emergency_disable": False,
        "live": "DENIED",
    }
    values.update(overrides)
    return values


def test_canonical_credential_names_are_stable() -> None:
    names = canonical_names()
    assert "Alpaca PAPER Signing Key Passphrase" in names
    assert "PostgreSQL Application Runtime Password" in names
    assert "Lane 3 Handoff Authentication Key" in names


def test_dpapi_roundtrip_does_not_echo_secret() -> None:
    protected = protect_bytes(b"synthetic-runtime-secret")
    assert b"synthetic-runtime-secret" not in protected
    assert unprotect_bytes(protected) == b"synthetic-runtime-secret"


def test_standing_authorization_refuses_wildcard_and_live(tmp_path: Path) -> None:
    path = tmp_path / "authorization.json"
    path.write_text(__import__("json").dumps(_policy(instruments=["*"])), encoding="utf-8")
    with pytest.raises(GrantError) as caught:
        load_standing_authorization(path)
    assert caught.value.reason == "UNRESTRICTED_INSTRUMENTS_DENIED"
    path.write_text(__import__("json").dumps(_policy(live="AUTHORIZED")), encoding="utf-8")
    with pytest.raises(GrantError) as live:
        load_standing_authorization(path)
    assert live.value.reason == "LIVE_DENIED"


def test_unauthorized_instruction_produces_zero_submissions() -> None:
    result = process_instruction(
        {
            "symbol": "MSFT",
            "side": "BUY",
            "source": "STATSEDGE",
            "quantity": "1",
            "limit_price": "10",
        },
        policy=_policy(),
        submit=_synthetic_submit(),
    )
    assert result["submit_calls"] == 0
    assert result["reason"] == "CAMPAIGN_EXTENSION_REQUIRED"


def test_uncertain_execution_is_not_retried() -> None:
    calls = {"n": 0}

    def _exchange(_request: dict[str, str]) -> None:
        calls["n"] += 1

    submit = type("S", (), {})()
    submit.synthetic_boundary = True
    submit.exchange = _exchange
    result = process_instruction(
        {
            "symbol": "AAPL",
            "side": "BUY",
            "source": "DIRECT_AAPL",
            "quantity": "1",
            "limit_price": "10",
            "uncertain": "True",
        },
        policy=_policy(),
        submit=submit,
    )
    assert result["submit_calls"] == 0
    assert result["reason"] == "UNCERTAIN_EXECUTION_NO_RETRY"
    assert calls["n"] == 0


def test_authorized_synthetic_instruction_can_submit_once() -> None:
    calls = {"n": 0}

    def _exchange(_request: dict[str, str]) -> None:
        calls["n"] += 1

    submit = type("S", (), {})()
    submit.synthetic_boundary = True
    submit.exchange = _exchange
    result = process_instruction(
        {
            "symbol": "AAPL",
            "side": "BUY",
            "source": "DIRECT_AAPL",
            "quantity": "1",
            "limit_price": "10",
        },
        policy=_policy(),
        submit=submit,
    )
    assert result["submit_calls"] == 1
    assert calls["n"] == 1


def test_instruction_authorized_rejects_notional() -> None:
    with pytest.raises(GrantError) as caught:
        instruction_authorized(
            _policy(),
            symbol="AAPL",
            side="BUY",
            source="DIRECT_AAPL",
            quantity="1",
            limit_price="501",
        )
    assert caught.value.reason == "NOTIONAL_LIMIT"


def test_premarket_readiness_never_submits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_premarket_readiness.checkout_identity",
        lambda: {"status": "VERIFIED", "commit": "c", "tree": "t"},
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_premarket_readiness.require_accepted_writer",
        lambda: None,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_premarket_readiness.classify_final_writer_evidence",
        lambda: "EVIDENCE_BOUND",
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_premarket_readiness.classify_release_consume_evidence",
        lambda: "EVIDENCE_BOUND",
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_premarket_readiness.classify_runtime_evidence",
        lambda: "EVIDENCE_BOUND",
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_premarket_readiness.inspect_installed_publication",
        lambda: ("PUBLICATION_VERIFIED", "SESSION_CURRENT"),
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_premarket_readiness.load_standing_authorization",
        lambda: _policy(),
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_premarket_readiness.custody_available",
        lambda _target: True,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_premarket_readiness.installed_writer_blob",
        lambda: "b84e99908dd4cc3261fe6b5a4cbe49830a5b4c48",
    )
    report = evaluate_premarket_readiness()
    assert report["submit_calls"] == 0
    assert report["live"] == "DENIED"
    assert report["status"] == "READY"
