"""Evidence-bound Lane 3A commissioning closeout.

This module reconciles genuine recovery acceptance without rewriting historical
checkpoints, resetting counters, or manufacturing ordinary intake success.
Commissioning material remains ineligible for economic authorization.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from swingtrade.lane3a.errors import TradeCompletionRejected

COMMISSIONING_REQUEST_ID = "apr_0b21b78d6fa8d0b3f205fcc19573d985"
CONSUMED_PROVIDER_ID = "1a2d3d1cf07d7331"
LAUNCH_COMMIT = "05a40c4e769464d89ac2b4b21f2641ec38328045"
LAUNCH_TREE = "509ee0ac6a40bec47c058cd01ebf5019baa84afb"
PRIOR_CLASSIFICATIONS = {
    "1a2d27bd258b9464": "PLACEHOLDER_VALUES",
    "1a2d3330ac5ea135": "PLACEHOLDER_VALUES",
    "1a2d334614b36dbc": "MISSING_REQUIRED_FIELDS",
    "1a2d3d1cf07d7331": "MISSING_REQUIRED_FIELDS",
}
_SECRET_KEYS = frozenset(
    {
        "nonce",
        "approval_token",
        "token",
        "refresh_token",
        "access_token",
        "body",
        "raw",
        "mime",
    }
)


@dataclass(frozen=True)
class CommissioningCloseout:
    request_id: str
    provider_id: str
    real_gmail_transport_pass: bool
    real_gmail_recovery_reject_pass: bool
    normal_intake_source_certified: bool
    normal_intake_operational_acceptance_pending: bool
    production_automation_pending: bool
    launcher_checkpoint_stage: str
    launcher_checkpoint_overall: str
    original_lists_used: int
    original_gets_used: int
    recovery_gets_used: int
    consumed_reply_ids: tuple[str, ...]
    prior_classifications: dict[str, str]
    economic_approval_recorded: bool
    executable_trade: bool
    approve_eligible: bool
    replay_protected: bool
    classifications: tuple[str, ...]


def reconcile_commissioning_closeout(
    *,
    recovery_evidence: dict[str, object],
    launcher_checkpoint: dict[str, object],
    reply_checkpoint: dict[str, object],
    send_ledger: dict[str, object],
    reply_budget: dict[str, object],
    field_boundary_budget: dict[str, object],
    send_evidence: dict[str, object],
) -> CommissioningCloseout:
    """Bind genuine recovery evidence. Do not rewrite historical records."""

    _reject_secrets(recovery_evidence)
    _reject_secrets(send_evidence)
    if recovery_evidence.get("request_id") != COMMISSIONING_REQUEST_ID:
        raise TradeCompletionRejected("REQUEST_ID_MISMATCH")
    if recovery_evidence.get("provider_id") != CONSUMED_PROVIDER_ID:
        raise TradeCompletionRejected("SOURCE_IDENTITY_MISMATCH")
    if recovery_evidence.get("classification") != "SUCCESSFUL_ACCEPTANCE_ONLY_RECORDING":
        raise TradeCompletionRejected("RECOVERY_ACCEPTANCE_ABSENT")
    if recovery_evidence.get("economic_approval_recorded") is not False:
        raise TradeCompletionRejected("ECONOMIC_APPROVAL_DENIED")
    if recovery_evidence.get("executable_trade") is not False:
        raise TradeCompletionRejected("EXECUTABLE_TRADE_DENIED")
    if recovery_evidence.get("send_retried") is not False:
        raise TradeCompletionRejected("SEND_RETRY_DENIED")
    if _as_int(recovery_evidence.get("list_calls"), -1) != 0:
        raise TradeCompletionRejected("LIST_BUDGET_MUTATED")
    if _as_int(recovery_evidence.get("get_calls"), -1) != 1:
        raise TradeCompletionRejected("GET_BUDGET_MUTATED")
    diagnostics = recovery_evidence.get("field_diagnostics")
    if type(diagnostics) is not dict:
        raise TradeCompletionRejected("MALFORMED_REPLY")
    if _as_int(diagnostics.get("recognized_field_count"), 0) != 15:
        raise TradeCompletionRejected("MISSING_REQUIRED_FIELDS")
    if diagnostics.get("missing_field_names") not in ([], ()):
        raise TradeCompletionRejected("MISSING_REQUIRED_FIELDS")
    if diagnostics.get("revision_match") is not True:
        raise TradeCompletionRejected("REVISION_CONFLICT")
    if diagnostics.get("expiration_valid") is not True:
        raise TradeCompletionRejected("APPROVAL_EXPIRED")
    prior = recovery_evidence.get("prior_classifications_preserved")
    if prior != PRIOR_CLASSIFICATIONS:
        raise TradeCompletionRejected("HISTORICAL_CLASSIFICATION_REWRITTEN")
    if launcher_checkpoint.get("commit") != LAUNCH_COMMIT:
        raise TradeCompletionRejected("LAUNCH_IDENTITY_MISMATCH")
    if launcher_checkpoint.get("tree") != LAUNCH_TREE:
        raise TradeCompletionRejected("LAUNCH_IDENTITY_MISMATCH")
    consumed = reply_checkpoint.get("consumed_reply_ids")
    if type(consumed) is not list or CONSUMED_PROVIDER_ID not in consumed:
        raise TradeCompletionRejected("ACCEPTANCE_NOT_RECORDED")
    ignored = reply_checkpoint.get("ignored_classifications")
    if type(ignored) is not dict:
        raise TradeCompletionRejected("HISTORICAL_CLASSIFICATION_REWRITTEN")
    for provider_id, classification in PRIOR_CLASSIFICATIONS.items():
        if provider_id == CONSUMED_PROVIDER_ID:
            if ignored.get(provider_id) != "SUCCESSFUL_ACCEPTANCE_ONLY_RECORDING":
                raise TradeCompletionRejected("ACCEPTANCE_NOT_RECORDED")
            continue
        if ignored.get(provider_id) != classification:
            raise TradeCompletionRejected("HISTORICAL_CLASSIFICATION_REWRITTEN")
    if _as_int(reply_checkpoint.get("lists_used"), -1) != 2:
        raise TradeCompletionRejected("LIST_BUDGET_MUTATED")
    if _as_int(reply_checkpoint.get("gets_used"), -1) != 5:
        raise TradeCompletionRejected("GET_BUDGET_MUTATED")
    if (
        _as_int(reply_budget.get("lists_used"), -1) != 2
        or _as_int(reply_budget.get("gets_used"), -1) != 5
    ):
        raise TradeCompletionRejected("ORIGINAL_COUNTERS_MUTATED")
    if _as_int(field_boundary_budget.get("gets_used"), -1) != 1:
        raise TradeCompletionRejected("RECOVERY_GET_BUDGET_MUTATED")
    send_ok = False
    for item in send_ledger.values():
        if type(item) is dict and item.get("request_id") == COMMISSIONING_REQUEST_ID:
            if item.get("outcome") != "SENT" or item.get("reason") != "PROVIDER_ACKNOWLEDGED":
                raise TradeCompletionRejected("SEND_LEDGER_MISMATCH")
            send_ok = True
    if not send_ok:
        raise TradeCompletionRejected("SEND_LEDGER_MISMATCH")
    if send_evidence.get("send_outcome") != "SENT":
        raise TradeCompletionRejected("SEND_LEDGER_MISMATCH")
    if send_evidence.get("provider_ack_present") is not True:
        raise TradeCompletionRejected("SEND_LEDGER_MISMATCH")
    delivered = str(reply_checkpoint.get("delivered_rfc_message_id", "")).strip()
    if delivered == "":
        raise TradeCompletionRejected("WRONG_RFC_CORRELATION")
    classifications = (
        "REAL_GMAIL_TRANSPORT_PASS",
        "REAL_GMAIL_RECOVERY_REJECT_PASS",
        "NORMAL_INTAKE_SOURCE_CERTIFIED",
        "NORMAL_INTAKE_OPERATIONAL_ACCEPTANCE_PENDING",
        "PRODUCTION_AUTOMATION_PENDING",
    )
    return CommissioningCloseout(
        request_id=COMMISSIONING_REQUEST_ID,
        provider_id=CONSUMED_PROVIDER_ID,
        real_gmail_transport_pass=True,
        real_gmail_recovery_reject_pass=True,
        normal_intake_source_certified=True,
        normal_intake_operational_acceptance_pending=True,
        production_automation_pending=True,
        launcher_checkpoint_stage=str(launcher_checkpoint.get("last_completed_stage", "")),
        launcher_checkpoint_overall=str(launcher_checkpoint.get("overall", "")),
        original_lists_used=2,
        original_gets_used=5,
        recovery_gets_used=1,
        consumed_reply_ids=tuple(str(item) for item in consumed),
        prior_classifications=dict(PRIOR_CLASSIFICATIONS),
        economic_approval_recorded=False,
        executable_trade=False,
        approve_eligible=False,
        replay_protected=True,
        classifications=classifications,
    )


def refuse_commissioning_approve(decision: str) -> None:
    """Commissioning recovery remains REJECT-only after token exposure."""

    if decision != "REJECT":
        raise TradeCompletionRejected("COMMISSIONING_APPROVE_DENIED")


def refuse_consumed_replay(consumed_reply_ids: tuple[str, ...], provider_id: str) -> None:
    if provider_id in consumed_reply_ids:
        raise TradeCompletionRejected("DUPLICATE_REPLY")


def load_json_object(path: Path) -> dict[str, object]:
    loaded = json.loads(path.read_text(encoding="utf-8"))
    if type(loaded) is not dict:
        raise TradeCompletionRejected("MALFORMED_REPLY")
    return loaded


def sanitized_closeout_payload(closeout: CommissioningCloseout) -> dict[str, object]:
    return {
        "request_id": closeout.request_id,
        "provider_id": closeout.provider_id,
        "classifications": list(closeout.classifications),
        "launcher_checkpoint_stage": closeout.launcher_checkpoint_stage,
        "launcher_checkpoint_overall": closeout.launcher_checkpoint_overall,
        "original_lists_used": closeout.original_lists_used,
        "original_gets_used": closeout.original_gets_used,
        "recovery_gets_used": closeout.recovery_gets_used,
        "consumed_reply_ids": list(closeout.consumed_reply_ids),
        "prior_classifications": dict(closeout.prior_classifications),
        "economic_approval_recorded": False,
        "executable_trade": False,
        "approve_eligible": False,
        "replay_protected": True,
        "ordinary_intake_manufactured": False,
        "historical_checkpoint_rewritten": False,
        "counters_reset": False,
    }


def _as_int(value: object, default: int) -> int:
    if type(value) is int:
        return value
    if type(value) is str and value.isdigit():
        return int(value)
    return default


def _reject_secrets(payload: dict[str, object]) -> None:
    lowered = {str(key).lower() for key in payload}
    if lowered & _SECRET_KEYS:
        raise TradeCompletionRejected("SECRET_MATERIAL_PRESENT")
