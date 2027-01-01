"""Governed completed-instruction publication for the Lane 2A consumer.

Lane 3A does not manufacture broker client-order identities or receipts.
Admission and broker identity remain Lane 4A and Lane 2A owned. Approval is
not broker authorization.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from swingtrade.lane2a.contract import (
    LANE3A_SCHEMA_VERSION,
    ApprovedTradeHandoff,
    ProfitTarget,
    TimeRule,
    validate_structure,
)
from swingtrade.lane2a.errors import Lane2ARejected
from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.schema import CompletedInstruction
from swingtrade.lane3a.types import LIVE_HOST, PAPER_HOST
from swingtrade.lane4a.admission import AdmissionResult


@dataclass(frozen=True)
class CompletedInstructionHandoff:
    """Lane 3A publication. Missing admission identities stay absent."""

    instruction: CompletedInstruction
    campaign_id: str
    account_id: str
    approval_receipt_digest: str
    durable_admission_id: str
    outbox_delivery_id: str
    broker_idempotency_identity: str
    broker_authorization: bool
    live_denied: bool
    lane2a_structure_valid: bool
    lane2a_refusal: str
    consumer_contract: str = "lane2a.consumer.1"


def publish_completed_instruction_handoff(
    instruction: CompletedInstruction,
    *,
    account_id: str,
    approval_receipt_digest: str,
    admission: AdmissionResult | None,
    now: datetime,
) -> CompletedInstructionHandoff:
    """Publish one completed instruction. Do not invent broker identities."""

    del now
    if instruction.host == LIVE_HOST or instruction.host != PAPER_HOST:
        raise TradeCompletionRejected("LIVE_HOST_DENIED")
    if instruction.instruction_status != "APPROVED_NOT_EXECUTABLE":
        raise TradeCompletionRejected("INSTRUCTION_STATUS_REJECTED")
    admission_id = "" if admission is None else admission.handoff_id
    outbox_id = "" if admission is None else admission.intent_id
    broker_id = "" if admission is None else admission.client_order_id
    handoff = _as_lane2a_handoff(
        instruction,
        account_id=account_id,
        approval_receipt_digest=approval_receipt_digest,
        durable_admission_id=admission_id,
        outbox_delivery_id=outbox_id,
        broker_idempotency_identity=broker_id,
    )
    refusal = ""
    valid = False
    try:
        validate_structure(handoff)
        valid = True
    except Lane2ARejected as error:
        refusal = str(error)
    return CompletedInstructionHandoff(
        instruction=instruction,
        campaign_id=instruction.campaign_id,
        account_id=account_id,
        approval_receipt_digest=approval_receipt_digest,
        durable_admission_id=admission_id,
        outbox_delivery_id=outbox_id,
        broker_idempotency_identity=broker_id,
        broker_authorization=False,
        live_denied=True,
        lane2a_structure_valid=valid,
        lane2a_refusal=refusal,
    )


def _as_lane2a_handoff(
    instruction: CompletedInstruction,
    *,
    account_id: str,
    approval_receipt_digest: str,
    durable_admission_id: str,
    outbox_delivery_id: str,
    broker_idempotency_identity: str,
) -> ApprovedTradeHandoff:
    targets = tuple(
        ProfitTarget(
            rank=index + 1,
            price=target.price,
            quantity=target.quantity,
            percent=target.percent,
        )
        for index, target in enumerate(instruction.take_profit_targets)
    )
    return ApprovedTradeHandoff(
        schema_version=LANE3A_SCHEMA_VERSION,
        source_instruction_id=instruction.source_instruction_id,
        source_content_digest=instruction.source_content_digest,
        source_fingerprint=instruction.source_fingerprint,
        completion_revision=instruction.completion_revision,
        approval_request_id=instruction.approval_request_id,
        approval_identity=instruction.approval_identity,
        approval_receipt_digest=approval_receipt_digest,
        approval_expiration=instruction.approval_expiration,
        campaign_id=instruction.campaign_id,
        account_id=account_id,
        durable_admission_id=durable_admission_id,
        outbox_delivery_id=outbox_delivery_id,
        instrument=instruction.instrument,
        side=instruction.side,
        quantity=instruction.quantity,
        entry_order_type=instruction.entry_order_type,
        entry_limit_price=instruction.entry_limit_price,
        time_in_force=instruction.time_in_force,
        entry_valid_until=instruction.entry_valid_until,
        max_notional=instruction.max_notional,
        stop_loss_price=instruction.stop_loss_price,
        stop_trigger_type=instruction.stop_trigger_type,
        take_profit_targets=targets,
        time_rules=tuple(
            TimeRule(
                kind=rule.kind.value,
                instant=rule.instant,
                session_date=rule.session_date,
                condition=rule.condition,
            )
            for rule in instruction.time_rules
        ),
        host=instruction.host,
        economic_authorization_ref=instruction.economic_authorization_ref,
        broker_idempotency_identity=broker_idempotency_identity,
        entry_eligible=False,
        exit_eligible=False,
        attended_confirmation=True,
        durable_approval=True,
        authenticated=True,
        gmail_callback=False,
        instruction_status=instruction.instruction_status,
        approval_decision="APPROVE",
    )


def refuse_reject_handoff() -> None:
    raise TradeCompletionRejected("OPERATOR_REJECTED")
