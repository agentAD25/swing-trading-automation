"""Commissioning closeout reconciliation. No Gmail and no secrets."""

from __future__ import annotations

import pytest

from swingtrade.lane3a.commissioning_closeout import (
    CONSUMED_PROVIDER_ID,
    PRIOR_CLASSIFICATIONS,
    load_json_object,
    reconcile_commissioning_closeout,
    refuse_commissioning_approve,
    refuse_consumed_replay,
    sanitized_closeout_payload,
)
from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.gate import (
    SIMPLIFIED_OPERATOR_REPLY_CONTRACT_ENABLED,
    TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED,
)


def _recovery() -> dict[str, object]:
    return {
        "classification": "SUCCESSFUL_ACCEPTANCE_ONLY_RECORDING",
        "driver_status": "SUCCESSFUL_ACCEPTANCE_ONLY_RECORDING",
        "duplicate_execution": False,
        "economic_approval_recorded": False,
        "executable_trade": False,
        "field_diagnostics": {
            "recognized_field_count": 15,
            "missing_field_names": [],
            "revision_match": True,
            "expiration_valid": True,
        },
        "get_calls": 1,
        "list_calls": 0,
        "prior_classifications_preserved": dict(PRIOR_CLASSIFICATIONS),
        "provider_id": CONSUMED_PROVIDER_ID,
        "request_id": "apr_0b21b78d6fa8d0b3f205fcc19573d985",
        "send_retried": False,
    }


def _launcher() -> dict[str, object]:
    return {
        "commit": "05a40c4e769464d89ac2b4b21f2641ec38328045",
        "tree": "509ee0ac6a40bec47c058cd01ebf5019baa84afb",
        "last_completed_stage": "SEND",
        "overall": "PARTIAL",
        "send": "PASS",
    }


def _reply_checkpoint() -> dict[str, object]:
    return {
        "consumed_reply_ids": [CONSUMED_PROVIDER_ID],
        "delivered_rfc_message_id": "<delivered@mail.gmail.invalid>",
        "gets_used": 5,
        "lists_used": 2,
        "ignored_classifications": {
            **PRIOR_CLASSIFICATIONS,
            CONSUMED_PROVIDER_ID: "SUCCESSFUL_ACCEPTANCE_ONLY_RECORDING",
        },
        "seen_provider_ids": list(PRIOR_CLASSIFICATIONS),
    }


def _closeout(**overrides: object):
    payload = {
        "recovery_evidence": _recovery(),
        "launcher_checkpoint": _launcher(),
        "reply_checkpoint": _reply_checkpoint(),
        "send_ledger": {
            "out_commission": {
                "outcome": "SENT",
                "reason": "PROVIDER_ACKNOWLEDGED",
                "request_id": "apr_0b21b78d6fa8d0b3f205fcc19573d985",
            }
        },
        "reply_budget": {"gets_used": 5, "lists_used": 2},
        "field_boundary_budget": {"gets_used": 1},
        "send_evidence": {"send_outcome": "SENT", "provider_ack_present": True},
    }
    payload.update(overrides)
    return reconcile_commissioning_closeout(**payload)  # type: ignore[arg-type]


def test_genuine_recovery_closeout_preserves_history_and_denies_economics() -> None:
    closeout = _closeout()
    payload = sanitized_closeout_payload(closeout)
    assert closeout.real_gmail_transport_pass is True
    assert closeout.real_gmail_recovery_reject_pass is True
    assert closeout.normal_intake_operational_acceptance_pending is True
    assert closeout.production_automation_pending is True
    assert closeout.launcher_checkpoint_stage == "SEND"
    assert closeout.launcher_checkpoint_overall == "PARTIAL"
    assert payload["ordinary_intake_manufactured"] is False
    assert payload["historical_checkpoint_rewritten"] is False
    assert payload["counters_reset"] is False
    assert payload["approve_eligible"] is False
    assert "nonce" not in payload
    assert "approval_token" not in payload
    refuse_commissioning_approve("REJECT")
    with pytest.raises(TradeCompletionRejected) as approve:
        refuse_commissioning_approve("APPROVE")
    assert approve.value.code == "COMMISSIONING_APPROVE_DENIED"
    with pytest.raises(TradeCompletionRejected) as replay:
        refuse_consumed_replay(closeout.consumed_reply_ids, CONSUMED_PROVIDER_ID)
    assert replay.value.code == "DUPLICATE_REPLY"
    assert TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED is False
    assert SIMPLIFIED_OPERATOR_REPLY_CONTRACT_ENABLED is False


def test_closeout_refuses_rewritten_counters_or_secret_material() -> None:
    mutated = _reply_checkpoint()
    mutated["gets_used"] = 0
    with pytest.raises(TradeCompletionRejected) as caught:
        _closeout(reply_checkpoint=mutated)
    assert caught.value.code == "GET_BUDGET_MUTATED"
    secret = _recovery()
    secret["nonce"] = "redacted"
    with pytest.raises(TradeCompletionRejected) as leaked:
        _closeout(recovery_evidence=secret)
    assert leaked.value.code == "SECRET_MATERIAL_PRESENT"


def test_live_sanitized_evidence_reconciles_when_present() -> None:
    from pathlib import Path

    packet = Path(r"D:\SwingTrade\lane3a-commissioning-packet-05a40c4-field-boundary")
    launch = Path(r"D:\SwingTrade\lane3a-commissioning-05a40c4")
    recovery = packet / "field-boundary-recovery-evidence.json"
    if not recovery.is_file():
        pytest.skip("sanitized recovery evidence is not present")
    closeout = reconcile_commissioning_closeout(
        recovery_evidence=load_json_object(recovery),
        launcher_checkpoint=load_json_object(packet / "ATTENDED_LAUNCH_CHECKPOINT.json"),
        reply_checkpoint=load_json_object(launch / ".lane3a-reply-checkpoint.json"),
        send_ledger=load_json_object(launch / ".lane3a-send-attempts.json"),
        reply_budget=load_json_object(launch / ".lane3a-reply-budget.json"),
        field_boundary_budget=load_json_object(launch / ".lane3a-field-boundary-get-budget.json"),
        send_evidence=load_json_object(packet / "send-evidence.json"),
    )
    assert closeout.provider_id == CONSUMED_PROVIDER_ID
    assert closeout.launcher_checkpoint_stage == "SEND"
