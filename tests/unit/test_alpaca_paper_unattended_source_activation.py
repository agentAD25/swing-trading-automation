"""Source-bound unattended activation and terminal scheduled-cycle outcomes.

Synthetic substitutions stay offline. No broker POST. LIVE is denied.
"""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_production_runtime import (
    ACTIVATION_DECISION,
    CYCLE_ACTIVATE_ONLY,
    CYCLE_BLOCKED,
    CYCLE_SUBMITTED,
    CYCLE_UNCERTAIN,
    PRODUCTION_ACTIVATION,
    UnattendedCycleLock,
    classify_scheduled_cycle_outcome,
    dispatch_production,
    emit_unattended_cycle_report,
    installed_source_identity,
    main,
    production_activation_effective,
)
from swingtrade.alpaca_paper_standing_authorization import STANDING_DECISION

_HISTORICAL_COMMIT = "57ab12f8985c597495299def119fbb929d4784f3"
_HISTORICAL_TREE = "33306e96e3bb1a18639eebea0274842bc16d4457"
_SUCCESSOR_COMMIT = "9c7505ca877de282bfcc167ec4db683db0aaa64d"
_SUCCESSOR_TREE = "9e08abb64aee415d418b564c29bebb70f465887e"


def _policy() -> dict[str, object]:
    return {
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
        "expires_at": "2027-01-04T16:42:11Z",
        "revoked": False,
        "emergency_disable": False,
        "live": "DENIED",
    }


def _identity(commit: str, tree: str, status: str = "VERIFIED") -> dict[str, str]:
    return {"commit": commit, "tree": tree, "status": status}


def _write_activation(
    tmp_path: Path,
    *,
    commit: str = _SUCCESSOR_COMMIT,
    tree: str = _SUCCESSOR_TREE,
    **overrides: object,
) -> Path:
    directory = tmp_path / "swing-trading" / "lane2-paper-standing"
    directory.mkdir(parents=True, exist_ok=True)
    record: dict[str, object] = {
        "decision": ACTIVATION_DECISION,
        "campaign_id": "paper-campaign-1",
        "live": "DENIED",
        "activated": True,
        "source_commit": commit,
        "source_tree": tree,
        "runtime": "lane2-paper-standing",
    }
    record.update(overrides)
    path = directory / "unattended-activation.json"
    path.write_text(json.dumps(record), encoding="utf-8")
    return path


def _isolate(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    identity: dict[str, str] | None = None,
) -> None:
    monkeypatch.setenv("LANE2_UNATTENDED_RUNTIME", "1")
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_grant.program_data_directory",
        lambda: tmp_path,
    )
    if identity is not None:
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_m13_acceptance.checkout_identity",
            lambda: identity,
        )


def test_production_activation_constant_is_not_a_grant() -> None:
    assert PRODUCTION_ACTIVATION is False


def test_stale_historical_activation_cannot_authorize_successor_source(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _isolate(monkeypatch, tmp_path, _identity(_SUCCESSOR_COMMIT, _SUCCESSOR_TREE))
    _write_activation(tmp_path, commit=_HISTORICAL_COMMIT, tree=_HISTORICAL_TREE)
    monkeypatch.setenv("SOURCE_COMMIT", _HISTORICAL_COMMIT)
    monkeypatch.setenv("SOURCE_TREE", _HISTORICAL_TREE)
    monkeypatch.setenv("GIT_COMMIT", _HISTORICAL_COMMIT)
    assert production_activation_effective() is False


def test_matching_source_activation_is_effective(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _isolate(monkeypatch, tmp_path, _identity(_SUCCESSOR_COMMIT, _SUCCESSOR_TREE))
    _write_activation(tmp_path)
    assert production_activation_effective() is True


def test_missing_malformed_and_wrong_identity_activation_fail_closed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _isolate(monkeypatch, tmp_path, _identity(_SUCCESSOR_COMMIT, _SUCCESSOR_TREE))
    assert production_activation_effective() is False
    _write_activation(tmp_path, campaign_id="other-campaign")
    assert production_activation_effective() is False
    _write_activation(tmp_path, live="ALLOWED")
    assert production_activation_effective() is False
    _write_activation(tmp_path, activated=False)
    assert production_activation_effective() is False
    _write_activation(tmp_path, runtime="other-runtime")
    assert production_activation_effective() is False
    _write_activation(tmp_path, source_commit="short")
    assert production_activation_effective() is False
    path = _write_activation(tmp_path)
    path.write_text("{not-json", encoding="utf-8")
    assert production_activation_effective() is False


def test_unverified_or_env_identity_cannot_authorize(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _isolate(
        monkeypatch,
        tmp_path,
        _identity(_SUCCESSOR_COMMIT, _SUCCESSOR_TREE, status="CHECKOUT_UNVERIFIED"),
    )
    _write_activation(tmp_path)
    monkeypatch.setenv("SOURCE_COMMIT", _SUCCESSOR_COMMIT)
    monkeypatch.setenv("SOURCE_TREE", _SUCCESSOR_TREE)
    assert installed_source_identity() is None
    assert production_activation_effective() is False


def test_cycle_outcome_classifies_no_signal_blocked_submitted_and_uncertain() -> None:
    activation = {
        "status": "ACTIVATED",
        "reason": "UNATTENDED_RUNTIME_ACTIVATED",
        "submit_calls": 0,
        "live": "DENIED",
    }
    outcome, terminal = classify_scheduled_cycle_outcome(
        activation=activation, discovered=None
    )
    assert outcome == CYCLE_ACTIVATE_ONLY
    assert terminal["status"] == "ACTIVATED"
    blocked, blocked_result = classify_scheduled_cycle_outcome(
        activation=activation,
        discovered={"instruction_id": "statsedge_instruction_01"},
        consumed={
            "status": "BLOCKED",
            "reason": "INSTRUCTION_GRANT_DENIED",
            "submit_calls": 0,
            "live": "DENIED",
        },
    )
    assert blocked == CYCLE_BLOCKED
    assert blocked_result["status"] == "BLOCKED"
    submitted, submitted_result = classify_scheduled_cycle_outcome(
        activation=activation,
        discovered={"instruction_id": "statsedge_instruction_01"},
        consumed={
            "status": "SUBMITTED",
            "reason": "ACKNOWLEDGED",
            "submit_calls": 1,
            "live": "DENIED",
        },
    )
    assert submitted == CYCLE_SUBMITTED
    assert submitted_result["submit_calls"] == 1
    fake, fake_result = classify_scheduled_cycle_outcome(
        activation=activation,
        discovered={"instruction_id": "statsedge_instruction_01"},
        consumed={
            "status": "SUBMITTED",
            "reason": "ACKNOWLEDGED",
            "submit_calls": 0,
            "live": "DENIED",
        },
    )
    assert fake == CYCLE_UNCERTAIN
    assert fake_result["status"] == "BLOCKED"
    assert fake_result["submit_calls"] == 0
    unknown, unknown_result = classify_scheduled_cycle_outcome(
        activation=activation,
        discovered={"instruction_id": "statsedge_instruction_01"},
        consumed={
            "status": "BLOCKED",
            "reason": "BROKER_OUTCOME_UNKNOWN",
            "submit_calls": 0,
            "live": "DENIED",
        },
    )
    assert unknown == CYCLE_UNCERTAIN
    assert unknown_result["reason"] == "BROKER_OUTCOME_UNKNOWN"


def test_emit_report_rejects_status_exit_contradiction(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = emit_unattended_cycle_report(
        CYCLE_SUBMITTED,
        {
            "status": "SUBMITTED",
            "reason": "ACKNOWLEDGED",
            "submit_calls": 0,
            "live": "DENIED",
        },
    )
    text = capsys.readouterr().out
    assert code == 1
    assert "UNATTENDED_CYCLE_OUTCOME=CYCLE_STATUS_CONTRADICTION" in text
    assert "UNATTENDED_SUBMIT_CALLS=0" in text
    assert text.count("UNATTENDED_STATUS=") == 1


def test_concurrent_cycle_lock_fails_closed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _isolate(monkeypatch, tmp_path)
    first = UnattendedCycleLock()
    first.acquire()
    try:
        second = UnattendedCycleLock()
        with pytest.raises(GrantError) as caught:
            second.acquire()
        assert caught.value.reason == "CONCURRENT_UNATTENDED_CYCLE"
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(UnattendedCycleLock().acquire)
            with pytest.raises(GrantError) as raced:
                future.result()
            assert raced.value.reason == "CONCURRENT_UNATTENDED_CYCLE"
    finally:
        first.release()


def test_main_uncertain_submission_is_not_consumption(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _isolate(monkeypatch, tmp_path)

    def _dispatch(instruction: dict[str, str]) -> dict[str, object]:
        if instruction.get("activate_only") == "True":
            return {
                "status": "ACTIVATED",
                "reason": "UNATTENDED_RUNTIME_ACTIVATED",
                "submit_calls": 0,
                "live": "DENIED",
            }
        return {
            "status": "SUBMITTED",
            "reason": "ACKNOWLEDGED",
            "submit_calls": 0,
            "live": "DENIED",
        }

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
    assert "UNATTENDED_CYCLE_OUTCOME=UNCERTAIN_NO_RETRY" in text
    assert "UNATTENDED_STATUS=SUBMITTED" not in text
    assert "UNATTENDED_SUBMIT_CALLS=0" in text
    assert text.count("UNATTENDED_STATUS=") == 1


def test_scheduled_entrypoint_no_signal_uses_real_dispatch(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _isolate(monkeypatch, tmp_path, _identity(_SUCCESSOR_COMMIT, _SUCCESSOR_TREE))
    _write_activation(tmp_path)
    monkeypatch.setenv("LANE3_STATSEDGE_HANDOFF_ROOT", str(tmp_path / "handoff"))
    monkeypatch.delenv("LANE2_STATSEDGE_HANDOFF_PATH", raising=False)
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.load_standing_authorization",
        lambda now=None: _policy(),
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.require_runtime_window",
        lambda _policy, now=None: "RUNTIME_WINDOW_OPEN",
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.renew_standing_session",
        lambda _policy, now=None, session_started_at=None: {
            "status": "SESSION_ALREADY_CURRENT",
            "window": "OPEN",
        },
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.instruction_authorized",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.inspect_durable_consume_classes",
        lambda: [],
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.evaluate_premarket_readiness",
        lambda now=None, consume_classes=None: {"status": "READY"},
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.load_runtime_delegated_signer",
        lambda: b"-----BEGIN PRIVATE KEY-----\n",
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.operational_order_gate",
        lambda: None,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_campaign.renew_unattended_session",
        lambda: "SESSION_ALREADY_CURRENT",
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.reconcile_published_acknowledged_fill",
        lambda: None,
    )
    assert main() == 0
    text = capsys.readouterr().out
    assert "UNATTENDED_CYCLE_OUTCOME=ACTIVATE_ONLY_NO_SUBMISSION" in text
    assert text.count("UNATTENDED_STATUS=") == 1
    assert "UNATTENDED_STATUS=ACTIVATED" in text
    assert "UNATTENDED_SUBMIT_CALLS=0" in text
    assert "LIVE=DENIED" in text


def test_scheduled_entrypoint_grant_denial_is_blocked_not_activated(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _isolate(monkeypatch, tmp_path, _identity(_SUCCESSOR_COMMIT, _SUCCESSOR_TREE))
    _write_activation(tmp_path)
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.load_standing_authorization",
        lambda now=None: _policy(),
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.require_runtime_window",
        lambda _policy, now=None: "RUNTIME_WINDOW_OPEN",
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.renew_standing_session",
        lambda _policy, now=None, session_started_at=None: {
            "status": "SESSION_ALREADY_CURRENT",
            "window": "OPEN",
        },
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.instruction_authorized",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.inspect_durable_consume_classes",
        lambda: [],
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.evaluate_premarket_readiness",
        lambda now=None, consume_classes=None: {"status": "READY"},
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.load_runtime_delegated_signer",
        lambda: b"-----BEGIN PRIVATE KEY-----\n",
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.operational_order_gate",
        lambda: None,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_campaign.renew_unattended_session",
        lambda: "SESSION_ALREADY_CURRENT",
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.discover_unattended_statsedge_instruction",
        lambda: (_ for _ in ()).throw(GrantError("INSTRUCTION_GRANT_DENIED")),
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.reconcile_published_acknowledged_fill",
        lambda: None,
    )
    assert main() == 1
    text = capsys.readouterr().out
    assert "UNATTENDED_CYCLE_OUTCOME=BLOCKED" in text
    assert "UNATTENDED_STATUS=BLOCKED" in text
    assert "UNATTENDED_STATUS=ACTIVATED" not in text
    assert "UNATTENDED_REASON=INSTRUCTION_GRANT_DENIED" in text
    assert "UNATTENDED_SUBMIT_CALLS=0" in text


def test_historical_test_a_stays_quarantined_on_dispatch() -> None:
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
    assert result["reason"] != "UNATTENDED_RUNTIME_ACTIVATED"


def test_live_host_denied_on_public_dispatch() -> None:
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
