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
from swingtrade.lane4a.identity import (
    IDENTITY_CONTRACT,
    authoritative_broker_client_order_id,
    original_instruction_identity,
    reconstruct_stored_identity,
    writer_client_order_id,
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
    writer_client_order_id: str = ""
    identity_class: str = ""
    original_instruction_id: str = ""
    original_instruction_identity: str = ""
    broker_identity_contract: str = ""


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
    broker_id = _new_broker_identity(current, grant, admission.intent_id, admission.client_order_id)
    if existing is None:
        connection.execute(
            text(
                "INSERT INTO lane4a_execution_handoffs ("
                "handoff_id, approval_receipt_id, intent_id, client_order_id, campaign_id, "
                "economics_digest, admission_digest, broker_state, account_namespace, "
                "account_binding, campaign_binding, requested_entry_qty, receipt_digest, "
                "max_notional, authorization_ref, broker_idempotency_identity) VALUES ("
                ":handoff, :receipt, :intent, :client, :campaign, :econ, :digest, :broker, "
                ":account_namespace, :account_binding, :campaign_binding, :qty, :receipt_digest, "
                ":notional, :auth_ref, :idem)"
            ),
            {
                "handoff": handoff_id,
                "receipt": current.approval_receipt_id,
                "intent": admission.intent_id,
                "client": broker_id,
                "campaign": grant.campaign_id,
                "econ": current.current_economics_digest,
                "digest": admission.digest,
                "broker": BrokerExecutionState.ADMITTED.value,
                "account_namespace": grant.account_namespace,
                "account_binding": grant.account_binding,
                "campaign_binding": grant.campaign_binding,
                "qty": str(payload["quantity"]),
                "receipt_digest": current.current_economics_digest,
                "notional": str(
                    parse_decimal(payload.get("quantity"), field="quantity")
                    * parse_decimal(payload.get("entry_limit_price"), field="entry_limit_price")
                ),
                "auth_ref": str(current.approval_receipt_id),
                "idem": broker_id,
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
    return _reconstructed_admission(
        connection,
        current,
        handoff_id,
        inserted=admission.inserted and existing is None,
        protected=False,
    )


def admit_protected_handoff(
    connection: Connection,
    approval_request_id: str,
    *,
    grant: OperationalGrant | None,
    recorded_at: datetime,
    event_id: str,
    max_notional: str | None = None,
    authorization_ref: str | None = None,
) -> AdmissionResult:
    """Admit a protected instruction for isolated developmental accounting.

    This is not operational submission authority. ``authorizes_submission``
    remains false and the operational ``admit_handoff`` path still returns
    ``PROTECTION_UNSUPPORTED``.
    """

    _require_caller_bindings(grant)
    assert grant is not None
    current = _require_open(connection, approval_request_id, recorded_at)
    if current.campaign_id != grant.campaign_id:
        raise TradeCompletionDurabilityRejected("CAMPAIGN_BINDING_MISMATCH")
    if current.approval_state is ApprovalState.HANDOFF_ADMITTED:
        return _existing_handoff(connection, current, grant)
    if current.approval_receipt_id is None or current.current_economics_digest is None:
        raise TradeCompletionDurabilityRejected("APPROVAL_RECEIPT_ABSENT")
    economics = load_economics(connection, approval_request_id, current.completion_revision)
    if economics is None or economics["superseded"]:
        raise TradeCompletionDurabilityRejected("ECONOMICS_ABSENT")
    payload = economics["canonical_economics"]
    if not _payload_requires_protection(payload):
        raise TradeCompletionDurabilityRejected("PROTECTION_PLAN_NOT_REQUIRED")
    if not _payload_supported(payload):
        raise TradeCompletionDurabilityRejected("CAMPAIGN_ENVELOPE_UNSUPPORTED")
    if str(payload.get("economics_digest")) != current.current_economics_digest:
        raise TradeCompletionDurabilityRejected("ECONOMICS_DIGEST_MISMATCH")
    if current.approval_state is ApprovalState.APPROVAL_ACCEPTED:
        approval = transition_approval(
            current.approval_state,
            ApprovalState.ELIGIBILITY_EVALUATED,
            reason="DEVELOPMENTAL_PROTECTED_ADMITTED",
        )
        _update_states(
            connection, approval_request_id, approval, current.email_state, current.broker_state
        )
        current = _require_loaded(connection, approval_request_id)
    elif current.approval_state is not ApprovalState.ELIGIBILITY_EVALUATED:
        raise TradeCompletionDurabilityRejected("ADMISSION_NOT_ELIGIBLE")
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
    receipt_id = current.approval_receipt_id
    if receipt_id is None:
        raise TradeCompletionDurabilityRejected("APPROVAL_RECEIPT_ABSENT")
    handoff_id = canonical_token("hnd", receipt_id)
    existing_row = connection.execute(
        text("SELECT handoff_id FROM lane4a_execution_handoffs WHERE handoff_id = :id"),
        {"id": handoff_id},
    ).mappings().first()
    notional = max_notional or str(
        parse_decimal(payload.get("quantity"), field="quantity")
        * parse_decimal(payload.get("entry_limit_price"), field="entry_limit_price")
    )
    auth_ref = authorization_ref or receipt_id
    broker_id = _new_broker_identity(current, grant, admission.intent_id, admission.client_order_id)
    if existing_row is None:
        connection.execute(
            text(
                "INSERT INTO lane4a_execution_handoffs ("
                "handoff_id, approval_receipt_id, intent_id, client_order_id, campaign_id, "
                "economics_digest, admission_digest, broker_state, account_namespace, "
                "account_binding, campaign_binding, requested_entry_qty, receipt_digest, "
                "max_notional, authorization_ref, broker_idempotency_identity) VALUES ("
                ":handoff, :receipt, :intent, :client, :campaign, :econ, :digest, :broker, "
                ":account_namespace, :account_binding, :campaign_binding, :qty, :receipt_digest, "
                ":notional, :auth_ref, :idem)"
            ),
            {
                "handoff": handoff_id,
                "receipt": current.approval_receipt_id,
                "intent": admission.intent_id,
                "client": broker_id,
                "campaign": grant.campaign_id,
                "econ": current.current_economics_digest,
                "digest": admission.digest,
                "broker": BrokerExecutionState.ADMITTED.value,
                "account_namespace": grant.account_namespace,
                "account_binding": grant.account_binding,
                "campaign_binding": grant.campaign_binding,
                "qty": str(payload["quantity"]),
                "receipt_digest": current.current_economics_digest,
                "notional": notional,
                "auth_ref": auth_ref,
                "idem": broker_id,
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
        connection.execute(
            text(
                "INSERT INTO lane4a_protected_lifecycles ("
                "handoff_id, approval_receipt_id, economics_digest, protection_model, "
                "order_class, parent_client_order_id, protection_state, "
                "operationally_executable, authorizes_submission) VALUES ("
                ":handoff, :receipt, :econ, :model, :order_class, :client, 'INTENDED', "
                "FALSE, FALSE)"
            ),
            {
                "handoff": handoff_id,
                "receipt": current.approval_receipt_id,
                "econ": current.current_economics_digest,
                "model": "BRACKET_OCO",
                "order_class": "bracket",
                "client": broker_id,
            },
        )
        connection.execute(
            text(
                "INSERT INTO lane4a_closing_economics ("
                "handoff_id, stop_loss_price, take_profit_targets, protection_model, "
                "order_class, authorization_ref, economics_digest) VALUES ("
                ":handoff, :stop, CAST(:targets AS JSONB), :model, :order_class, "
                ":auth_ref, :econ)"
            ),
            {
                "handoff": handoff_id,
                "stop": None
                if payload.get("stop_loss_price") in {None, ""}
                else str(payload.get("stop_loss_price")),
                "targets": json.dumps(payload.get("take_profit_targets") or []),
                "model": "BRACKET_OCO",
                "order_class": "bracket",
                "auth_ref": auth_ref,
                "econ": current.current_economics_digest,
            },
        )
        approval = transition_approval(
            current.approval_state, ApprovalState.HANDOFF_ADMITTED, reason="protected_admitted"
        )
        broker = transition_broker(
            BrokerExecutionState.NONE, BrokerExecutionState.ADMITTED, reason="admitted"
        )
        _update_states(connection, approval_request_id, approval, current.email_state, broker)
        _audit(connection, "execution_handoff", handoff_id, "PROTECTED_HANDOFF_ADMITTED", {})
    return _reconstructed_admission(
        connection,
        current,
        handoff_id,
        inserted=admission.inserted and existing_row is None,
        protected=True,
    )


def load_existing_admission(
    connection: Connection, approval_request_id: str
) -> AdmissionResult:
    """Return an existing admission. Never creates one."""

    current = _require_loaded(connection, approval_request_id)
    if current.approval_state is not ApprovalState.HANDOFF_ADMITTED:
        raise TradeCompletionDurabilityRejected("DURABLE_ADMISSION_REQUIRED")
    if current.approval_receipt_id is None:
        raise TradeCompletionDurabilityRejected("APPROVAL_RECEIPT_ABSENT")
    handoff_id = canonical_token("hnd", current.approval_receipt_id)
    row = connection.execute(
        text(
            "SELECT intent_id, client_order_id FROM lane4a_execution_handoffs "
            "WHERE handoff_id = :id"
        ),
        {"id": handoff_id},
    ).mappings().first()
    if row is None:
        raise TradeCompletionDurabilityRejected("DURABLE_ADMISSION_REQUIRED")
    lifecycle = connection.execute(
        text("SELECT protection_state FROM lane4a_protected_lifecycles WHERE handoff_id = :id"),
        {"id": handoff_id},
    ).mappings().first()
    return _reconstructed_admission(
        connection,
        current,
        handoff_id,
        inserted=False,
        protected=lifecycle is not None,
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
        client_order_id=writer_client_order_id(intent_id),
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
    if payload.get("environment") != grant.environment:
        raise TradeCompletionDurabilityRejected("HOST_DENIED")
    if str(row["account_binding"] or "") != grant.account_binding:
        raise TradeCompletionDurabilityRejected("ACCOUNT_BINDING_MISMATCH")
    if str(row["account_namespace"] or "") != grant.account_namespace:
        raise TradeCompletionDurabilityRejected("ACCOUNT_BINDING_MISMATCH")
    if str(row["campaign_binding"] or "") != grant.campaign_binding:
        raise TradeCompletionDurabilityRejected("CAMPAIGN_BINDING_MISMATCH")
    lifecycle = connection.execute(
        text("SELECT protection_state FROM lane4a_protected_lifecycles WHERE handoff_id = :id"),
        {"id": handoff_id},
    ).mappings().first()
    return _reconstructed_admission(
        connection,
        current,
        handoff_id,
        inserted=False,
        protected=lifecycle is not None,
    )


def _new_broker_identity(
    current: ApprovalSnapshot,
    grant: OperationalGrant,
    intent_id: str,
    writer_token: str,
) -> str:
    if current.approval_receipt_id is None or current.current_economics_digest is None:
        raise TradeCompletionDurabilityRejected("APPROVAL_RECEIPT_ABSENT")
    expected_writer = writer_client_order_id(intent_id)
    if writer_token != expected_writer:
        raise TradeCompletionDurabilityRejected("IDENTITY_REJECTED")
    return authoritative_broker_client_order_id(
        source_instruction_id=current.source_instruction_id,
        source_content_digest=current.source_content_digest,
        campaign_id=grant.campaign_id,
        account_id=grant.account_namespace,
        intent_id=intent_id,
        environment=grant.environment,
    )


def _reconstructed_admission(
    connection: Connection,
    current: ApprovalSnapshot,
    handoff_id: str,
    *,
    inserted: bool,
    protected: bool,
) -> AdmissionResult:
    if current.approval_receipt_id is None or current.current_economics_digest is None:
        raise TradeCompletionDurabilityRejected("APPROVAL_RECEIPT_ABSENT")
    row = connection.execute(
        text(
            "SELECT intent_id, client_order_id, campaign_id, economics_digest, "
            "account_namespace, account_binding, campaign_binding, "
            "broker_idempotency_identity FROM lane4a_execution_handoffs "
            "WHERE handoff_id = :id"
        ),
        {"id": handoff_id},
    ).mappings().first()
    if row is None:
        raise TradeCompletionDurabilityRejected("DURABLE_ADMISSION_REQUIRED")
    intent = connection.execute(
        text("SELECT canonical_intent FROM order_intents WHERE intent_id = :id"),
        {"id": row["intent_id"]},
    ).mappings().first()
    if intent is None:
        raise TradeCompletionDurabilityRejected("INTENT_BINDING_MISMATCH")
    payload = intent["canonical_intent"]
    if isinstance(payload, str):
        payload = json.loads(payload)
    stored_writer = str(payload.get("client_order_id") or "")
    stored_broker = str(row["client_order_id"])
    stored_idem = str(row["broker_idempotency_identity"] or stored_broker)
    if stored_idem != stored_broker:
        raise TradeCompletionDurabilityRejected("BROKER_IDENTITY_CONFLICT")
    broker_id, writer_id, identity_class = reconstruct_stored_identity(
        stored_client_order_id=stored_broker,
        stored_writer_client_order_id=stored_writer,
        source_instruction_id=current.source_instruction_id,
        source_content_digest=current.source_content_digest,
        completion_revision=current.completion_revision,
        approval_receipt_id=current.approval_receipt_id,
        economics_digest=str(row["economics_digest"]),
        account_namespace=str(row["account_namespace"] or payload.get("account_namespace") or ""),
        account_binding=str(row["account_binding"] or payload.get("account_binding") or ""),
        campaign_id=str(row["campaign_id"]),
        campaign_binding=str(row["campaign_binding"] or payload.get("campaign_binding") or ""),
        environment=str(payload.get("environment") or ""),
        intent_id=str(row["intent_id"]),
    )
    instruction_identity = original_instruction_identity(
        source_instruction_id=current.source_instruction_id,
        source_content_digest=current.source_content_digest,
        campaign_id=str(row["campaign_id"]),
        account_id=str(row["account_namespace"] or payload.get("account_namespace") or ""),
        environment=str(payload.get("environment") or ""),
    )
    if str(row["economics_digest"]) != current.current_economics_digest:
        raise TradeCompletionDurabilityRejected("ECONOMICS_DIGEST_MISMATCH")
    return AdmissionResult(
        handoff_id=handoff_id,
        intent_id=str(row["intent_id"]),
        client_order_id=broker_id,
        inserted=inserted,
        authorizes_submission=AUTHORIZES_SUBMISSION,
        protection_status=(
            ProtectionStatus.INTENDED.value
            if protected
            else ProtectionStatus.UNSUPPORTED.value
        ),
        eligibility=(
            "DEVELOPMENTAL_PROTECTED_ADMITTED" if protected else "ELIGIBLE"
        ),
        trust_boundary=TRUST_BOUNDARY,
        writer_client_order_id=writer_id,
        identity_class=identity_class,
        original_instruction_id=current.source_instruction_id,
        original_instruction_identity=instruction_identity,
        broker_identity_contract=IDENTITY_CONTRACT,
    )
