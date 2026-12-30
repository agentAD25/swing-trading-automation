"""Persist approved protected instructions without operational execution."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.engine import Connection

from swingtrade.lane4a.admission import OperationalGrant, _eligibility_code, evaluate_eligibility
from swingtrade.lane4a.digest import canonical_token, require_digest
from swingtrade.lane4a.errors import TradeCompletionDurabilityRejected
from swingtrade.lane4a.store import _audit, _require_open, load_economics
from swingtrade.lane4a.types import AUTHORIZES_SUBMISSION, TRUST_BOUNDARY, ApprovalState


@dataclass(frozen=True)
class ProtectedPlanResult:
    plan_id: str
    approval_receipt_id: str
    eligibility: str
    operationally_executable: bool
    authorizes_submission: bool
    trust_boundary: str
    inserted: bool


def persist_protected_plan(
    connection: Connection,
    approval_request_id: str,
    *,
    grant: OperationalGrant | None,
    recorded_at: datetime,
) -> ProtectedPlanResult:
    """Store intended protection. Does not admit or authorize submission."""

    if grant is None:
        raise TradeCompletionDurabilityRejected("OPERATIONAL_GRANT_ABSENT")
    current = _require_open(connection, approval_request_id, recorded_at)
    if current.campaign_id != grant.campaign_id:
        raise TradeCompletionDurabilityRejected("CAMPAIGN_BINDING_MISMATCH")
    if grant.account_namespace.strip() == "":
        raise TradeCompletionDurabilityRejected("ACCOUNT_BINDING_ABSENT")
    require_digest(grant.account_binding, code="ACCOUNT_BINDING_MISMATCH")
    require_digest(grant.campaign_binding, code="CAMPAIGN_BINDING_MISMATCH")
    if current.approval_receipt_id is None or current.current_economics_digest is None:
        raise TradeCompletionDurabilityRejected("APPROVAL_RECEIPT_ABSENT")
    economics = load_economics(connection, approval_request_id, current.completion_revision)
    if economics is None or economics["superseded"]:
        raise TradeCompletionDurabilityRejected("ECONOMICS_ABSENT")
    if current.approval_state is ApprovalState.APPROVAL_ACCEPTED:
        code = evaluate_eligibility(
            connection, approval_request_id, grant=grant, recorded_at=recorded_at
        )
    else:
        code = _eligibility_code(economics["canonical_economics"], grant, current)
    if code != "PROTECTION_UNSUPPORTED":
        raise TradeCompletionDurabilityRejected("PROTECTION_PLAN_NOT_REQUIRED")
    payload = economics["canonical_economics"]
    plan_id = canonical_token("plan", current.approval_receipt_id)
    existing = connection.execute(
        text("SELECT plan_id FROM lane4a_protected_plans WHERE plan_id = :id"),
        {"id": plan_id},
    ).mappings().first()
    inserted = existing is None
    if inserted:
        connection.execute(
            text(
                "INSERT INTO lane4a_protected_plans ("
                "plan_id, approval_receipt_id, approval_request_id, economics_digest, "
                "campaign_id, account_namespace, account_binding, intended_protection, "
                "operationally_executable, authorizes_submission, recorded_at) VALUES ("
                ":plan, :receipt, :request, :digest, :campaign, :account_namespace, "
                ":account_binding, CAST(:protection AS JSONB), FALSE, FALSE, :recorded_at)"
            ),
            {
                "plan": plan_id,
                "receipt": current.approval_receipt_id,
                "request": approval_request_id,
                "digest": current.current_economics_digest,
                "campaign": grant.campaign_id,
                "account_namespace": grant.account_namespace,
                "account_binding": grant.account_binding,
                "protection": json.dumps(
                    {
                        "stop_loss_price": payload.get("stop_loss_price"),
                        "take_profit_targets": payload.get("take_profit_targets"),
                        "time_rules": payload.get("time_rules"),
                    },
                    sort_keys=True,
                ),
                "recorded_at": recorded_at,
            },
        )
        _audit(connection, "approval_request", approval_request_id, "PROTECTED_PLAN_STORED", {})
    return ProtectedPlanResult(
        plan_id=plan_id,
        approval_receipt_id=current.approval_receipt_id,
        eligibility="PROTECTION_UNSUPPORTED",
        operationally_executable=False,
        authorizes_submission=AUTHORIZES_SUBMISSION,
        trust_boundary=TRUST_BOUNDARY,
        inserted=inserted,
    )
