"""Lane 3A production call chain for incomplete authenticated instructions.

Complete Lane 3 instructions bypass this path. External Gmail transport and
native credential custody stay substituted in offline acceptance. This module
does not poll Gmail, submit broker orders, or enable LIVE.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from email import message_from_bytes

from sqlalchemy.engine import Engine

from swingtrade.group4_email.normalize import inspect_visible_source
from swingtrade.group4_email.signal_candidate import SignalCandidate, classify_signal
from swingtrade.group4_email.source_authentication import assess_source_authentication
from swingtrade.lane3a.classification import (
    ClassifiedTradeIdea,
    classify_trade_idea,
    observation_from_authenticated_source,
)
from swingtrade.lane3a.durability import (
    load_open_request_id,
    persist_completion_request,
    persist_reply_decision,
    persist_send_attempt,
    persist_send_intent_before_dispatch,
    reconstruct_request,
)
from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.gate import TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED, workflow_enabled
from swingtrade.lane3a.gmail_mime import build_request_mime
from swingtrade.lane3a.lane2a_handoff import (
    CompletedInstructionHandoff,
    publish_completed_instruction_handoff,
    refuse_reject_handoff,
)
from swingtrade.lane3a.schema import CompletedInstruction
from swingtrade.lane3a.types import IdeaClassification, SendOutcome
from swingtrade.lane3a.workflow import (
    PreparedApproval,
    WorkflowContext,
    confirm_attended,
    detect_and_prepare,
    expected_confirmation_token,
    ingest_reply,
    send_approval,
)
from swingtrade.lane4a.store import ApprovalSnapshot


@dataclass(frozen=True)
class IntakeResult:
    candidate: SignalCandidate
    idea: ClassifiedTradeIdea
    primary_lane3_bypass: bool
    prepared: PreparedApproval | None
    mime: bytes | None
    durable: ApprovalSnapshot | None


@dataclass(frozen=True)
class ReplyResult:
    decision: str
    instruction: CompletedInstruction | None
    durable: ApprovalSnapshot | None
    handoff: CompletedInstructionHandoff | None
    executable: bool
    broker_authorization: bool


def classify_authenticated_message(
    raw: bytes,
    *,
    source_instruction_id: str,
    source_fingerprint: str,
    source_received_at: datetime,
) -> tuple[SignalCandidate, ClassifiedTradeIdea]:
    """Run the actual Lane 3 parser and Lane 3A classifier."""

    visible = inspect_visible_source(raw)
    authentication = assess_source_authentication(raw)
    subject = _subject(raw)
    candidate = classify_signal(
        subject=subject,
        visible=visible,
        authentication=authentication,
        provider_message_id=source_instruction_id,
    )
    sanitized = "" if visible.visible_text is None else visible.visible_text
    observation = observation_from_authenticated_source(
        candidate,
        sanitized_text=sanitized,
        source_instruction_id=source_instruction_id,
        source_content_digest=visible.content_digest,
        source_fingerprint=source_fingerprint,
        source_received_at=source_received_at,
    )
    return candidate, classify_trade_idea(observation)


def intake_authenticated_instruction(
    raw: bytes,
    context: WorkflowContext,
    *,
    source_instruction_id: str,
    source_fingerprint: str,
    source_received_at: datetime,
    sender: str,
    engine: Engine | None = None,
) -> IntakeResult:
    """Classify one authenticated instruction and prepare at most one request."""

    candidate, idea = classify_authenticated_message(
        raw,
        source_instruction_id=source_instruction_id,
        source_fingerprint=source_fingerprint,
        source_received_at=source_received_at,
    )
    if idea.classification == IdeaClassification.COMPLETE_INSTRUCTION_CANDIDATE.value:
        return IntakeResult(candidate, idea, True, None, None, None)
    if idea.classification != IdeaClassification.TRADE_IDEA_NEEDS_COMPLETION.value:
        return IntakeResult(candidate, idea, False, None, None, None)
    if not workflow_enabled():
        raise TradeCompletionRejected("TRADE_COMPLETION_EMAIL_WORKFLOW_DISABLED")
    visible = inspect_visible_source(raw)
    sanitized = "" if visible.visible_text is None else visible.visible_text
    observation = observation_from_authenticated_source(
        candidate,
        sanitized_text=sanitized,
        source_instruction_id=source_instruction_id,
        source_content_digest=visible.content_digest,
        source_fingerprint=source_fingerprint,
        source_received_at=source_received_at,
    )
    if engine is not None:
        with engine.connect() as connection:
            existing_id = load_open_request_id(
                connection, idea.source_instruction_id, 1
            )
        if existing_id is not None:
            existing = context.store.get(existing_id)
            if existing is None:
                raise TradeCompletionRejected("DURABLE_REQUEST_RESTART_REQUIRED")
    prepared = detect_and_prepare(observation, context)
    mime = build_request_mime(prepared.email, sender=sender, allow_synthetic=True)
    durable = None
    if engine is not None:
        durable = persist_completion_request(
            engine,
            source_instruction_id=idea.source_instruction_id,
            source_content_digest=idea.source_content_digest,
            source_fingerprint=idea.source_fingerprint,
            approval_request_id=prepared.record.request_id,
            campaign_id=context.campaign_id,
            completion_revision=prepared.record.completion_revision,
            expires_at=datetime.fromtimestamp(context.expires_at, tz=UTC),
            recorded_at=datetime.fromtimestamp(context.now, tz=UTC),
        )
    return IntakeResult(candidate, idea, False, prepared, mime, durable)


def send_bounded_request(
    prepared: PreparedApproval,
    context: WorkflowContext,
    *,
    engine: Engine | None = None,
) -> tuple[str, ApprovalSnapshot | None]:
    """Attempt one simulated send. UNKNOWN stays frozen and is not retried."""

    if engine is not None:
        persist_send_intent_before_dispatch(
            engine,
            approval_request_id=prepared.record.request_id,
            outgoing_message_id=prepared.email.outgoing_message_id,
            recorded_at=datetime.fromtimestamp(context.now, tz=UTC),
        )
    record = send_approval(prepared, context)
    durable = None
    if engine is not None:
        outcome = SendOutcome(record.send_outcome or SendOutcome.UNKNOWN.value)
        durable = persist_send_attempt(
            engine,
            approval_request_id=prepared.record.request_id,
            outgoing_message_id=prepared.email.outgoing_message_id,
            outcome=outcome,
            recorded_at=datetime.fromtimestamp(context.now, tz=UTC),
        )
        if outcome is SendOutcome.UNKNOWN:
            raise TradeCompletionRejected("SEND_UNKNOWN_REQUIRES_RECONCILIATION")
    return record.send_outcome, durable


def accept_authenticated_reply(
    prepared: PreparedApproval,
    context: WorkflowContext,
    *,
    raw_body: str,
    from_header: str,
    authenticated_sender: str,
    receiver_auth_ok: bool,
    message_id: str,
    account_id: str,
    engine: Engine | None = None,
) -> ReplyResult:
    """Validate one structured reply and publish approval or rejection evidence."""

    record, instruction = ingest_reply(
        prepared,
        context,
        raw_body=raw_body,
        from_header=from_header,
        authenticated_sender=authenticated_sender,
        receiver_auth_ok=receiver_auth_ok,
        message_id=message_id,
        source_digest=prepared.idea.source_content_digest,
    )
    durable = None
    handoff = None
    if record.decision == "REJECT" or instruction is None:
        if engine is not None:
            durable = persist_reply_decision(
                engine,
                approval_request_id=prepared.record.request_id,
                reply_id=message_id,
                source_content_digest=prepared.idea.source_content_digest,
                decision="REJECT",
                instruction=None,
                recorded_at=datetime.fromtimestamp(context.now, tz=UTC),
            )
        return ReplyResult("REJECT", None, durable, None, False, False)
    digest = record.economics_digest
    confirm_attended(
        prepared.record.request_id,
        context,
        approved_economics_digest=digest,
        supplied_confirmation_token=expected_confirmation_token(prepared, context, digest),
    )
    if engine is not None:
        durable = persist_reply_decision(
            engine,
            approval_request_id=prepared.record.request_id,
            reply_id=message_id,
            source_content_digest=prepared.idea.source_content_digest,
            decision="APPROVE",
            instruction=instruction,
            recorded_at=datetime.fromtimestamp(context.now, tz=UTC),
        )
        receipt = durable.approval_receipt_id or digest
        receipt_digest = receipt if len(receipt) == 64 else digest
    else:
        receipt_digest = digest
    handoff = publish_completed_instruction_handoff(
        instruction,
        account_id=account_id,
        approval_receipt_digest=receipt_digest,
        admission=None,
        now=datetime.fromtimestamp(context.now, tz=UTC),
    )
    return ReplyResult("APPROVE", instruction, durable, handoff, False, False)


def reject_produces_no_handoff() -> None:
    refuse_reject_handoff()


def reconstruct_durable_request(engine: Engine, approval_request_id: str) -> ApprovalSnapshot:
    return reconstruct_request(engine, approval_request_id)


def production_feature_gate_closed() -> bool:
    return TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED is False and workflow_enabled() is False


def _subject(raw: bytes) -> str:
    parsed = message_from_bytes(raw)
    subject = parsed.get("Subject", "")
    return subject if isinstance(subject, str) else str(subject)
