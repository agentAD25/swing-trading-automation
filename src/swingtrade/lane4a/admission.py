"""Atomic approval-to-execution admission using the canonical PAPER writer."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Connection

from swingtrade.execution_ledger import LedgerConflict, LedgerRejected, LedgerUnavailable
from swingtrade.execution_ledger_paper import PaperIntent, record_paper_intent
from swingtrade.lane4a.digest import canonical_token, require_digest
from swingtrade.lane4a.errors import (
    TradeCompletionDurabilityConflict,
    TradeCompletionDurabilityRejected,
    TradeCompletionDurabilityUnavailable,
)
from swingtrade.lane4a.lifecycle import transition_approval, transition_broker
from swingtrade.lane4a.schema import parse_decimal
from swingtrade.lane4a.store import (
    ApprovalSnapshot,
    _audit,
    _require_loaded,
    _require_open,
    _update_states,
    load_economics,
)
from swingtrade.lane4a.types import (
    ADMISSION_CEILING,
    AUTHORIZES_SUBMISSION,
    CAMPAIGN_CEILING,
    LIVE_HOST,
    PAPER_ENVIRONMENT,
    PAPER_HOST,
    TRUST_BOUNDARY,
    ApprovalState,
    BrokerExecutionState,
    ProtectionStatus,
)


@dataclass(frozen=True)
class OperationalGrant:
    """Caller-supplied campaign bindings. This is not an operational grant."""

    campaign_id: str
    campaign_binding: str
    account_namespace: str
    account_binding: str
    environment: str
    host: str
    session_id: str
    daily_risk_id: str


@dataclass(frozen=True)
class AdmissionResult:
    handoff_id: str
    intent_id: str
    client_order_id: str
    inserted: bool
    authorizes_submission: bool
    protection_status: str
    eligibility: str
    trust_boundary: str


def evaluate_eligibility(
    connection: Connection,
    approval_request_id: str,
    *,
    grant: OperationalGrant | None,
    recorded_at: datetime,
) -> str:
    current = _require_open(connection, approval_request_id, recorded_at)
    if current.approval_state is ApprovalState.ELIGIBILITY_EVALUATED:
        economics = load_economics(
            connection, approval_request_id, current.completion_revision
        )
        if economics is None:
            raise TradeCompletionDurabilityRejected("ECONOMICS_ABSENT")
        return _eligibility_code(economics["canonical_economics"], grant, current)
    if current.approval_state is not ApprovalState.APPROVAL_ACCEPTED:
        raise TradeCompletionDurabilityRejected("APPROVAL_NOT_ACCEPTED")
    economics = load_economics(connection, approval_request_id, current.completion_revision)
    if economics is None or economics["superseded"]:
        raise TradeCompletionDurabilityRejected("ECONOMICS_ABSENT")
    code = _eligibility_code(economics["canonical_economics"], grant, current)
    approval = transition_approval(
        current.approval_state, ApprovalState.ELIGIBILITY_EVALUATED, reason=code
    )
    broker = current.broker_state
    if code != "ELIGIBLE":
        approval = transition_approval(approval, ApprovalState.HANDOFF_BLOCKED, reason=code)
    _update_states(connection, approval_request_id, approval, current.email_state, broker)
    _audit(connection, "approval_request", approval_request_id, code, {})
    return code


def admit_handoff(
    connection: Connection,
    approval_request_id: str,
    *,
    grant: OperationalGrant | None,
    recorded_at: datetime,
    event_id: str,
) -> AdmissionResult:
    _require_caller_bindings(grant)
    assert grant is not None
    current = _require_open(connection, approval_request_id, recorded_at)
    if current.campaign_id != grant.campaign_id:
        raise TradeCompletionDurabilityRejected("CAMPAIGN_BINDING_MISMATCH")
    if current.approval_state is ApprovalState.HANDOFF_ADMITTED:
        return _existing_handoff(connection, current, grant)
    if current.approval_state is ApprovalState.APPROVAL_ACCEPTED:
        code = evaluate_eligibility(
            connection, approval_request_id, grant=grant, recorded_at=recorded_at
        )
        current = _require_loaded(connection, approval_request_id)
    elif current.approval_state is ApprovalState.ELIGIBILITY_EVALUATED:
        economics = load_economics(
            connection, approval_request_id, current.completion_revision
        )
        if economics is None:
            raise TradeCompletionDurabilityRejected("ECONOMICS_ABSENT")
        code = _eligibility_code(economics["canonical_economics"], grant, current)
    else:
        raise TradeCompletionDurabilityRejected("ADMISSION_NOT_ELIGIBLE")
    if code != "ELIGIBLE":
        raise TradeCompletionDurabilityRejected(code)
    if current.approval_receipt_id is None or current.current_economics_digest is None:
        raise TradeCompletionDurabilityRejected("APPROVAL_RECEIPT_ABSENT")
    economics = load_economics(connection, approval_request_id, current.completion_revision)
    if economics is None or economics["superseded"]:
        raise TradeCompletionDurabilityRejected("ECONOMICS_ABSENT")
    payload = economics["canonical_economics"]
    if str(payload.get("economics_digest")) != current.current_economics_digest:
        raise TradeCompletionDurabilityRejected("ECONOMICS_DIGEST_MISMATCH")
    intent = _paper_intent(current, payload, grant)
    try:
        admission = record_paper_intent(
            connection,
            intent,
            event_id=event_id,
            admission_ceiling=ADMISSION_CEILING,
            campaign_ceiling=CAMPAIGN_CEILING,
        )
    except LedgerRejected:
        raise TradeCompletionDurabilityRejected("ADMISSION_REJECTED") from None
    except LedgerConflict:
        raise TradeCompletionDurabilityConflict("ADMISSION_CONFLICT") from None
    except LedgerUnavailable:
        raise TradeCompletionDurabilityUnavailable() from None
    handoff_id = canonical_token("hnd", current.approval_receipt_id)
    existing = connection.execute(
        text("SELECT handoff_id FROM lane4a_execution_handoffs WHERE handoff_id = :id"),
        {"id": handoff_id},
    ).mappings().first()
    if existing is None:
        connection.execute(
            text(
                "INSERT INTO lane4a_execution_handoffs ("
                "handoff_id, approval_receipt_id, intent_id, client_order_id, campaign_id, "
                "economics_digest, admission_digest, broker_state, account_namespace, "
                "account_binding, campaign_binding, requested_entry_qty) VALUES ("
                ":handoff, :receipt, :intent, :client, :campaign, :econ, :digest, :broker, "
                ":account_namespace, :account_binding, :campaign_binding, :qty)"
            ),
            {
                "handoff": handoff_id,
                "receipt": current.approval_receipt_id,
                "intent": admission.intent_id,
                "client": admission.client_order_id,
                "campaign": grant.campaign_id,
                "econ": current.current_economics_digest,
                "digest": admission.digest,
                "broker": BrokerExecutionState.ADMITTED.value,
                "account_namespace": grant.account_namespace,
                "account_binding": grant.account_binding,
                "campaign_binding": grant.campaign_binding,
                "qty": str(payload["quantity"]),
            },
        )
        connection.execute(
            text(
                "INSERT INTO lane4a_position_accounting ("
                "handoff_id, requested_entry_qty, cumulative_entry_fills, "
                "cumulative_exit_fills, outstanding_exit_reservations, accounting_revision) "
                "VALUES (:handoff, :qty, '0', '0', '0', 1)"
            ),
            {"handoff": handoff_id, "qty": str(payload["quantity"])},
        )
        _record_intended_protection(connection, handoff_id, payload)
        approval = transition_approval(
            current.approval_state, ApprovalState.HANDOFF_ADMITTED, reason="admitted"
        )
        broker = transition_broker(
            BrokerExecutionState.NONE, BrokerExecutionState.ADMITTED, reason="admitted"
        )
        _update_states(connection, approval_request_id, approval, current.email_state, broker)
        _audit(connection, "execution_handoff", handoff_id, "HANDOFF_ADMITTED", {})
    return AdmissionResult(
        handoff_id=handoff_id,
        intent_id=admission.intent_id,
        client_order_id=admission.client_order_id,
        inserted=admission.inserted,
        authorizes_submission=AUTHORIZES_SUBMISSION,
        protection_status=ProtectionStatus.UNSUPPORTED.value,
        eligibility="ELIGIBLE",
        trust_boundary=TRUST_BOUNDARY,
    )


def _require_caller_bindings(grant: OperationalGrant | None) -> None:
    if grant is None:
        raise TradeCompletionDurabilityRejected("OPERATIONAL_GRANT_ABSENT")
    if grant.host == LIVE_HOST or grant.environment in {"live", "LIVE", "production"}:
        raise TradeCompletionDurabilityRejected("LIVE_DESTINATION_DENIED")
    if grant.host != PAPER_HOST or grant.environment != PAPER_ENVIRONMENT:
        raise TradeCompletionDurabilityRejected("HOST_DENIED")
    if grant.account_namespace.strip() == "":
        raise TradeCompletionDurabilityRejected("ACCOUNT_BINDING_ABSENT")
    require_digest(grant.account_binding, code="ACCOUNT_BINDING_MISMATCH")
    require_digest(grant.campaign_binding, code="CAMPAIGN_BINDING_MISMATCH")


def _eligibility_code(
    payload: dict[str, Any], grant: OperationalGrant | None, current: ApprovalSnapshot
) -> str:
    if grant is None:
        return "OPERATIONAL_GRANT_ABSENT"
    if grant.host == LIVE_HOST:
        return "LIVE_DESTINATION_DENIED"
    if grant.campaign_id != current.campaign_id or payload.get("campaign_id") != grant.campaign_id:
        return "CAMPAIGN_BINDING_MISMATCH"
    if payload.get("host") != PAPER_HOST:
        return "HOST_DENIED"
    if _payload_requires_protection(payload):
        return "PROTECTION_UNSUPPORTED"
    if not _payload_supported(payload):
        return "CAMPAIGN_ENVELOPE_UNSUPPORTED"
    return "ELIGIBLE"


def _payload_requires_protection(payload: dict[str, Any]) -> bool:
    stop = payload.get("stop_loss_price")
    targets = payload.get("take_profit_targets") or []
    rules = payload.get("time_rules") or []
    return stop not in {None, "", "NONE", "UNRESOLVED"} or bool(targets) or bool(rules)


def _payload_supported(payload: dict[str, Any]) -> bool:
    return (
        str(payload.get("instrument")) == "AAPL"
        and str(payload.get("side")) == "BUY"
        and parse_decimal(payload.get("quantity"), field="quantity") == Decimal("1")
        and str(payload.get("entry_order_type")) == "LIMIT"
        and str(payload.get("time_in_force")) == "DAY"
        and str(payload.get("host")) == PAPER_HOST
    )


def _paper_intent(
    current: ApprovalSnapshot, payload: dict[str, Any], grant: OperationalGrant
) -> PaperIntent:
    receipt = current.approval_receipt_id or current.approval_request_id
    intent_id = canonical_token("intent", receipt)
    return PaperIntent(
        intent_id=intent_id,
        decision_id=canonical_token("decision", current.approval_request_id),
        instrument_id="instrument_equity",
        symbol=str(payload["instrument"]),
        side=str(payload["side"]),
        quantity=Decimal(str(payload["quantity"])),
        limit_price=Decimal(str(payload["entry_limit_price"])),
        client_order_id=canonical_token("client", intent_id),
        campaign_id=grant.campaign_id,
        campaign_binding=grant.campaign_binding,
        account_namespace=grant.account_namespace,
        account_binding=grant.account_binding,
        session_id=grant.session_id,
        daily_risk_id=grant.daily_risk_id,
        correlation_id=canonical_token("corr", intent_id),
        environment=grant.environment,
        order_type="limit",
        time_in_force="day",
        source_fingerprint=str(payload["source_fingerprint"]),
    )


def _record_intended_protection(
    connection: Connection, handoff_id: str, payload: dict[str, Any]
) -> None:
    if _payload_requires_protection(payload):
        stop_id = canonical_token("stop", handoff_id)
        connection.execute(
            text(
                "INSERT INTO lane4a_broker_orders ("
                "broker_record_id, handoff_id, role, intended_spec, fill_quantity, "
                "protection_status) VALUES (:id, :handoff, 'STOP', CAST(:spec AS JSONB), "
                "'0', :status)"
            ),
            {
                "id": stop_id,
                "handoff": handoff_id,
                "spec": json.dumps({"stop_loss_price": payload.get("stop_loss_price")}),
                "status": ProtectionStatus.INTENDED.value,
            },
        )
        for index, target in enumerate(payload.get("take_profit_targets", []), start=1):
            target_id = canonical_token("tgt", f"{handoff_id}|{index}")
            connection.execute(
                text(
                    "INSERT INTO lane4a_broker_orders ("
                    "broker_record_id, handoff_id, role, intended_spec, fill_quantity, "
                    "protection_status) VALUES ("
                    ":id, :handoff, :role, CAST(:spec AS JSONB), '0', :status)"
                ),
                {
                    "id": target_id,
                    "handoff": handoff_id,
                    "role": f"TARGET_{index}",
                    "spec": json.dumps({"price": target["price"]}),
                    "status": ProtectionStatus.INTENDED.value,
                },
            )
    entry_id = canonical_token("entry", handoff_id)
    connection.execute(
        text(
            "INSERT INTO lane4a_broker_orders ("
            "broker_record_id, handoff_id, role, intended_spec, fill_quantity, protection_status) "
            "VALUES (:id, :handoff, 'ENTRY', CAST(:spec AS JSONB), '0', :status)"
        ),
        {
            "id": entry_id,
            "handoff": handoff_id,
            "spec": '{"order_type": "LIMIT"}',
            "status": ProtectionStatus.UNSUPPORTED.value,
        },
    )


def _existing_handoff(
    connection: Connection, current: ApprovalSnapshot, grant: OperationalGrant
) -> AdmissionResult:
    if current.approval_receipt_id is None:
        raise TradeCompletionDurabilityRejected("APPROVAL_RECEIPT_ABSENT")
    if current.revoked or current.approval_state is ApprovalState.APPROVAL_REVOKED:
        raise TradeCompletionDurabilityRejected("APPROVAL_REVOKED")
    handoff_id = canonical_token("hnd", current.approval_receipt_id)
    row = connection.execute(
        text(
            "SELECT intent_id, client_order_id, campaign_id, economics_digest, "
            "approval_receipt_id, account_namespace, account_binding, campaign_binding "
            "FROM lane4a_execution_handoffs WHERE handoff_id = :id"
        ),
        {"id": handoff_id},
    ).mappings().first()
    if row is None:
        raise TradeCompletionDurabilityUnavailable()
    stored_campaign = str(row["campaign_id"])
    if stored_campaign != grant.campaign_id or stored_campaign != current.campaign_id:
        raise TradeCompletionDurabilityRejected("CAMPAIGN_BINDING_MISMATCH")
    if str(row["approval_receipt_id"]) != current.approval_receipt_id:
        raise TradeCompletionDurabilityRejected("RECEIPT_BINDING_MISMATCH")
    if str(row["economics_digest"]) != str(current.current_economics_digest):
        raise TradeCompletionDurabilityRejected("ECONOMICS_DIGEST_MISMATCH")
    intent = connection.execute(
        text("SELECT canonical_intent FROM order_intents WHERE intent_id = :id"),
        {"id": row["intent_id"]},
    ).mappings().first()
    if intent is None:
        raise TradeCompletionDurabilityRejected("INTENT_BINDING_MISMATCH")
    payload = intent["canonical_intent"]
    if isinstance(payload, str):
        payload = json.loads(payload)
    if payload.get("campaign_id") != grant.campaign_id:
        raise TradeCompletionDurabilityRejected("CAMPAIGN_BINDING_MISMATCH")
    if payload.get("campaign_binding") != grant.campaign_binding:
        raise TradeCompletionDurabilityRejected("CAMPAIGN_BINDING_MISMATCH")
    if payload.get("account_binding") != grant.account_binding:
        raise TradeCompletionDurabilityRejected("ACCOUNT_BINDING_MISMATCH")
    if payload.get("account_namespace") != grant.account_namespace:
        raise TradeCompletionDurabilityRejected("ACCOUNT_BINDING_MISMATCH")
    if str(row["account_binding"] or "") != grant.account_binding:
        raise TradeCompletionDurabilityRejected("ACCOUNT_BINDING_MISMATCH")
    if str(row["account_namespace"] or "") != grant.account_namespace:
        raise TradeCompletionDurabilityRejected("ACCOUNT_BINDING_MISMATCH")
    if str(row["campaign_binding"] or "") != grant.campaign_binding:
        raise TradeCompletionDurabilityRejected("CAMPAIGN_BINDING_MISMATCH")
    return AdmissionResult(
        handoff_id=handoff_id,
        intent_id=str(row["intent_id"]),
        client_order_id=str(row["client_order_id"]),
        inserted=False,
        authorizes_submission=False,
        protection_status=ProtectionStatus.UNSUPPORTED.value,
        eligibility="ELIGIBLE",
        trust_boundary=TRUST_BOUNDARY,
    )
