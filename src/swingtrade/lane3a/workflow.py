"""Offline Lane 3A workflow. Default gate keeps every production path closed."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from decimal import Decimal

from swingtrade.alpaca_paper_lifecycle import consume_executable_statsedge
from swingtrade.lane3a.auth import attest_reply_source
from swingtrade.lane3a.broker_sim import MockOrderIntent, MockPaperBroker
from swingtrade.lane3a.classification import (
    ClassifiedTradeIdea,
    TradeIdeaObservation,
    classify_trade_idea,
    merge_operator_value,
)
from swingtrade.lane3a.composer import ApprovalEmail, compose_approval_request
from swingtrade.lane3a.config import load_mail_identities
from swingtrade.lane3a.decimals import canonical_decimal, parse_decimal
from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.gate import simplified_reply_enabled, workflow_enabled
from swingtrade.lane3a.projection import project_executable_instruction, render_forward_packet
from swingtrade.lane3a.reply import (
    OperatorReply,
    parse_operator_reply,
    parse_simplified_operator_reply,
    verify_reply_binding,
)
from swingtrade.lane3a.schema import CompletedInstruction, ProfitTarget, complete_instruction
from swingtrade.lane3a.store import ApprovalRecord, InMemoryApprovalStore
from swingtrade.lane3a.tokens import (
    approval_token,
    confirmation_token,
    economics_digest,
    new_nonce,
    new_request_id,
    token_matches,
)
from swingtrade.lane3a.transport import EmailTransport, MockEmailTransport, MockReplyInbox
from swingtrade.lane3a.types import (
    ApprovalState,
    FieldProvenance,
    IdeaClassification,
    ProvenancedValue,
    SendOutcome,
)


@dataclass
class WorkflowContext:
    store: InMemoryApprovalStore
    transport: EmailTransport
    key: bytes
    campaign_id: str
    authorized_senders: frozenset[str]
    now: int
    expires_at: int
    broker: MockPaperBroker
    synthetic_authorization: bool = False
    require_lane4_durability: bool = True
    require_attended_confirmation: bool = True


@dataclass(frozen=True)
class PreparedApproval:
    idea: ClassifiedTradeIdea
    record: ApprovalRecord
    email: ApprovalEmail
    nonce: str
    token: str


def detect_and_prepare(
    observation: TradeIdeaObservation, context: WorkflowContext
) -> PreparedApproval:
    _require_workflow()
    idea = classify_trade_idea(observation)
    if idea.classification != IdeaClassification.TRADE_IDEA_NEEDS_COMPLETION.value:
        raise TradeCompletionRejected(idea.classification)
    existing = context.store.get_by_idea(idea.source_instruction_id)
    if existing is not None:
        if existing.source_content_digest != idea.source_content_digest:
            raise TradeCompletionRejected("IDEA_DIGEST_CONFLICT")
        if existing.state not in {
            ApprovalState.CANCELLED,
            ApprovalState.EXPIRED,
            ApprovalState.REVOKED,
        }:
            recipient, reply_to = load_mail_identities()
            email = compose_approval_request(
                idea,
                request_id=existing.request_id,
                nonce=existing.nonce,
                token=existing.token,
                expires_at=str(existing.expires_at),
                campaign_id=existing.campaign_id,
                completion_revision=existing.completion_revision,
                recipient=recipient,
                reply_to=reply_to,
            )
            return PreparedApproval(idea, existing, email, existing.nonce, existing.token)
    request_id = new_request_id()
    nonce = new_nonce()
    token = approval_token(
        context.key,
        request_id=request_id,
        source_instruction_id=idea.source_instruction_id,
        source_content_digest=idea.source_content_digest,
        completion_revision=1,
        nonce=nonce,
        expires_at=context.expires_at,
        campaign_id=context.campaign_id,
    )
    recipient, reply_to = load_mail_identities()
    email = compose_approval_request(
        idea,
        request_id=request_id,
        nonce=nonce,
        token=token,
        expires_at=str(context.expires_at),
        campaign_id=context.campaign_id,
        completion_revision=1,
        recipient=recipient,
        reply_to=reply_to,
    )
    record = ApprovalRecord(
        idea_id=idea.source_instruction_id,
        request_id=request_id,
        completion_revision=1,
        source_content_digest=idea.source_content_digest,
        state=ApprovalState.COMPLETION_REQUIRED,
        send_outcome="",
        outgoing_message_id=email.outgoing_message_id,
        reply_id="",
        decision="",
        expires_at=context.expires_at,
        nonce=nonce,
        token=token,
        campaign_id=context.campaign_id,
        handoff_published=False,
        revoked=False,
        audit=("IDEA_DETECTED", "COMPLETION_REQUIRED"),
    )
    stored = context.store.put_new(record)
    prepared = replace(
        stored,
        state=ApprovalState.APPROVAL_REQUEST_PREPARED,
        audit=(*stored.audit, "APPROVAL_REQUEST_PREPARED"),
    )
    prepared = context.store.compare_and_set(
        stored.request_id, ApprovalState.COMPLETION_REQUIRED, prepared
    )
    return PreparedApproval(idea, prepared, email, nonce, token)


def send_approval(prepared: PreparedApproval, context: WorkflowContext) -> ApprovalRecord:
    _require_workflow()
    current = context.store.get(prepared.record.request_id)
    if current is None:
        raise TradeCompletionRejected("REQUEST_ABSENT")
    if current.send_outcome == SendOutcome.SENT.value:
        return current
    if current.state is ApprovalState.SEND_UNKNOWN:
        raise TradeCompletionRejected("SEND_UNKNOWN_REQUIRES_RECONCILIATION")
    if current.state is ApprovalState.APPROVAL_SEND_PENDING:
        raise TradeCompletionRejected("SEND_UNKNOWN_REQUIRES_RECONCILIATION")
    result = context.transport.send(prepared.email)
    return context.store.mark_send(
        prepared.record.request_id, result.outcome, prepared.email.outgoing_message_id
    )


def reconcile_unknown_send(
    request_id: str, context: WorkflowContext, transport: MockEmailTransport
) -> ApprovalRecord:
    current = context.store.get(request_id)
    if current is None:
        raise TradeCompletionRejected("REQUEST_ABSENT")
    if current.state is not ApprovalState.SEND_UNKNOWN:
        return current
    result = transport.reconcile(current.outgoing_message_id)
    if result.outcome is SendOutcome.UNKNOWN:
        raise TradeCompletionRejected("SEND_UNKNOWN_REQUIRES_RECONCILIATION")
    sent = replace(
        current,
        state=ApprovalState.APPROVAL_SENT,
        send_outcome=SendOutcome.SENT.value,
        audit=(*current.audit, "SEND_RECONCILED"),
    )
    sent = context.store.compare_and_set(request_id, ApprovalState.SEND_UNKNOWN, sent)
    awaiting = replace(
        sent,
        state=ApprovalState.AWAITING_OPERATOR_REPLY,
        audit=(*sent.audit, "AWAITING_OPERATOR_REPLY"),
    )
    return context.store.compare_and_set(request_id, ApprovalState.APPROVAL_SENT, awaiting)


def ingest_reply(
    prepared: PreparedApproval,
    context: WorkflowContext,
    *,
    raw_body: str,
    from_header: str,
    authenticated_sender: str,
    receiver_auth_ok: bool,
    message_id: str,
    source_digest: str,
    mime_raw: bytes | None = None,
    intake_attestation: str = "",
) -> tuple[ApprovalRecord, CompletedInstruction | None]:
    _require_workflow()
    current = context.store.get(prepared.record.request_id)
    if current is None:
        raise TradeCompletionRejected("REQUEST_ABSENT")
    if current.revoked or current.state is ApprovalState.REVOKED:
        raise TradeCompletionRejected("APPROVAL_REVOKED")
    if context.now >= current.expires_at or current.state is ApprovalState.EXPIRED:
        raise TradeCompletionRejected("APPROVAL_EXPIRED")
    if source_digest != current.source_content_digest:
        raise TradeCompletionRejected("CHANGED_SOURCE_DIGEST")
    attested = attest_reply_source(
        from_header=from_header,
        authenticated_sender=authenticated_sender,
        receiver_auth_ok=receiver_auth_ok,
        authorized_senders=context.authorized_senders,
        mime_raw=mime_raw,
        intake_attestation=intake_attestation,
    )
    from_header = attested.from_header
    authenticated_sender = attested.authenticated_sender
    receiver_auth_ok = attested.receiver_auth_ok
    replay = context.store.remember_reply(message_id, current.request_id)
    if replay == "REPLAY":
        stored = context.store.get(current.request_id)
        if stored is None:
            raise TradeCompletionRejected("REQUEST_ABSENT")
        return stored, None
    received = replace(
        current,
        state=ApprovalState.REPLY_RECEIVED,
        reply_id=message_id,
        audit=(*current.audit, "REPLY_RECEIVED"),
    )
    if current.state is ApprovalState.AWAITING_OPERATOR_REPLY:
        current = context.store.compare_and_set(
            current.request_id, ApprovalState.AWAITING_OPERATOR_REPLY, received
        )
    elif current.state is ApprovalState.REPLY_REJECTED:
        awaiting = replace(
            current,
            state=ApprovalState.AWAITING_OPERATOR_REPLY,
            audit=(*current.audit, "AWAITING_OPERATOR_REPLY"),
        )
        current = context.store.compare_and_set(
            current.request_id, ApprovalState.REPLY_REJECTED, awaiting
        )
        received = replace(
            current,
            state=ApprovalState.REPLY_RECEIVED,
            reply_id=message_id,
            audit=(*current.audit, "REPLY_RECEIVED"),
        )
        current = context.store.compare_and_set(
            current.request_id, ApprovalState.AWAITING_OPERATOR_REPLY, received
        )
    else:
        raise TradeCompletionRejected("ILLEGAL_TRANSITION")
    try:
        reply = _parse_bound_reply(
            prepared,
            context,
            current,
            raw_body=raw_body,
            from_header=from_header,
            authenticated_sender=authenticated_sender,
            receiver_auth_ok=receiver_auth_ok,
            message_id=message_id,
        )
        verify_reply_binding(
            reply,
            request_id=current.request_id,
            source_instruction_id=prepared.idea.source_instruction_id,
            source_content_digest=current.source_content_digest,
            completion_revision=current.completion_revision,
            nonce=current.nonce,
            expected_token=current.token,
            campaign_id=context.campaign_id,
            expires_at=current.expires_at,
            now=context.now,
            expected_symbol=prepared.idea.instrument.value,
            expected_side=prepared.idea.side.value,
        )
    except TradeCompletionRejected:
        rejected = replace(
            current,
            state=ApprovalState.REPLY_REJECTED,
            audit=(*current.audit, "REPLY_REJECTED"),
        )
        context.store.compare_and_set(current.request_id, ApprovalState.REPLY_RECEIVED, rejected)
        raise
    if reply.decision == "REJECT":
        cancelled = replace(
            current,
            state=ApprovalState.CANCELLED,
            decision="REJECT",
            audit=(*current.audit, "OPERATOR_REJECTED"),
        )
        stored = context.store.compare_and_set(
            current.request_id, ApprovalState.REPLY_RECEIVED, cancelled
        )
        return stored, None
    instruction = _complete_from_reply(prepared.idea, reply, current, context)
    approved_digest = _reply_economics_digest(reply)
    approved = replace(
        current,
        state=ApprovalState.APPROVED,
        decision="APPROVE",
        economics_digest=approved_digest,
        attended_confirmed=False,
        instruction_key=_instruction_binding_key(instruction),
        audit=(*current.audit, "APPROVED"),
    )
    approved = context.store.compare_and_set(
        current.request_id, ApprovalState.REPLY_RECEIVED, approved
    )
    context.store.remember_idempotency(
        instruction.idempotency_key, instruction.source_content_digest
    )
    return approved, instruction


def confirm_attended(
    request_id: str,
    context: WorkflowContext,
    *,
    approved_economics_digest: str,
    supplied_confirmation_token: str,
) -> ApprovalRecord:
    """Record attended confirmation. Email nonce alone cannot authorize economics."""

    _require_workflow()
    current = context.store.get(request_id)
    if current is None:
        raise TradeCompletionRejected("REQUEST_ABSENT")
    if current.revoked:
        raise TradeCompletionRejected("APPROVAL_REVOKED")
    _require_unexpired(current, context)
    if current.decision != "APPROVE" or current.state is not ApprovalState.APPROVED:
        raise TradeCompletionRejected("OPERATOR_APPROVAL_REQUIRED")
    if current.economics_digest != approved_economics_digest:
        raise TradeCompletionRejected("ECONOMICS_REVISION_REQUIRED")
    expected = confirmation_token(
        context.key,
        request_id=current.request_id,
        source_instruction_id=current.idea_id,
        source_content_digest=current.source_content_digest,
        completion_revision=current.completion_revision,
        nonce=current.nonce,
        expires_at=current.expires_at,
        campaign_id=current.campaign_id,
        approved_economics_digest=current.economics_digest,
    )
    if not token_matches(expected, supplied_confirmation_token):
        raise TradeCompletionRejected("ATTENDED_CONFIRMATION_INVALID")
    if current.attended_confirmed:
        return current
    confirmed = replace(
        current,
        attended_confirmed=True,
        audit=(*current.audit, "ATTENDED_CONFIRMED"),
    )
    return context.store.compare_and_set(request_id, ApprovalState.APPROVED, confirmed)


def publish_handoff(
    instruction: CompletedInstruction, context: WorkflowContext, request_id: str
) -> str:
    _require_workflow()
    current = context.store.get(request_id)
    if current is None:
        raise TradeCompletionRejected("REQUEST_ABSENT")
    if current.revoked:
        raise TradeCompletionRejected("APPROVAL_REVOKED")
    _require_unexpired(current, context, instruction)
    if current.decision != "APPROVE":
        raise TradeCompletionRejected("OPERATOR_APPROVAL_REQUIRED")
    _require_economic_authorization(current, context)
    _require_instruction_binding(instruction, current, request_id)
    if current.state is ApprovalState.HANDOFF_CONSUMED:
        raise TradeCompletionRejected("HANDOFF_ALREADY_CONSUMED")
    if current.state is ApprovalState.HANDOFF_READY:
        return render_forward_packet(
            instruction, synthetic_authorization=context.synthetic_authorization
        )
    if current.state is not ApprovalState.APPROVED:
        raise TradeCompletionRejected("OPERATOR_APPROVAL_REQUIRED")
    ready = replace(
        current,
        state=ApprovalState.HANDOFF_READY,
        handoff_published=True,
        audit=(*current.audit, "HANDOFF_READY"),
    )
    context.store.compare_and_set(request_id, ApprovalState.APPROVED, ready)
    return render_forward_packet(
        instruction, synthetic_authorization=context.synthetic_authorization
    )


def consume_once(
    instruction: CompletedInstruction,
    context: WorkflowContext,
    request_id: str,
    *,
    campaign_id: str,
    account_id: str,
    session_id: str,
) -> object:
    _require_workflow()
    current = context.store.get(request_id)
    if current is None:
        raise TradeCompletionRejected("REQUEST_ABSENT")
    if current.revoked:
        raise TradeCompletionRejected("APPROVAL_REVOKED")
    _require_unexpired(current, context, instruction)
    if current.decision != "APPROVE":
        raise TradeCompletionRejected("OPERATOR_APPROVAL_REQUIRED")
    _require_economic_authorization(current, context)
    _require_instruction_binding(instruction, current, request_id)
    if current.state is ApprovalState.HANDOFF_CONSUMED:
        raise TradeCompletionRejected("HANDOFF_ALREADY_CONSUMED")
    if current.state is ApprovalState.APPROVED:
        publish_handoff(instruction, context, request_id)
        current = context.store.get(request_id)
        if current is None:
            raise TradeCompletionRejected("REQUEST_ABSENT")
    if current.state is not ApprovalState.HANDOFF_READY:
        raise TradeCompletionRejected("OPERATOR_APPROVAL_REQUIRED")
    consumed = replace(
        current,
        state=ApprovalState.HANDOFF_CONSUMED,
        audit=(*current.audit, "HANDOFF_CONSUMED"),
    )
    context.store.compare_and_set(request_id, ApprovalState.HANDOFF_READY, consumed)
    projected = project_executable_instruction(instruction)
    order = consume_executable_statsedge(
        projected,
        campaign_id=campaign_id,
        account_id=account_id,
        session_id=session_id,
    )
    intent = MockOrderIntent(
        client_order_id=client_order_id(instruction),
        symbol=instruction.instrument,
        side=instruction.side,
        quantity=instruction.quantity,
        limit_price=instruction.entry_limit_price,
        host=instruction.host,
    )
    context.broker.submit(intent)
    return order


def revoke(request_id: str, context: WorkflowContext) -> ApprovalRecord:
    current = context.store.get(request_id)
    if current is None:
        raise TradeCompletionRejected("REQUEST_ABSENT")
    revoked = replace(
        current,
        state=ApprovalState.REVOKED,
        revoked=True,
        audit=(*current.audit, "REVOKED"),
    )
    return context.store.compare_and_set(request_id, current.state, revoked)


def _complete_from_reply(
    idea: ClassifiedTradeIdea,
    reply: object,
    current: ApprovalRecord,
    context: WorkflowContext,
) -> CompletedInstruction:
    from swingtrade.lane3a.reply import OperatorReply

    if not isinstance(reply, OperatorReply):
        raise TradeCompletionRejected("MALFORMED_REPLY")
    quantity = merge_operator_value(idea.quantity, reply.quantity, field="quantity")
    entry = merge_operator_value(idea.entry, reply.entry_limit, field="entry_limit_price")
    stop = merge_operator_value(idea.stop, reply.stop_loss, field="stop_loss_price")
    order_type = merge_operator_value(idea.order_type, reply.order_type, field="entry_order_type")
    tif = merge_operator_value(idea.time_in_force, reply.time_in_force, field="time_in_force")
    side = (
        idea.side
        if idea.side.present()
        else ProvenancedValue(reply.side, FieldProvenance.OPERATOR_SUPPLIED)
    )
    instrument = (
        idea.instrument
        if idea.instrument.present()
        else ProvenancedValue(reply.symbol, FieldProvenance.OPERATOR_SUPPLIED)
    )
    allocated = reply.target_quantities
    targets = tuple(
        ProfitTarget(
            price=parse_decimal(price, field="target"),
            quantity=(
                parse_decimal(allocated[index], field="target_quantity")
                if index < len(allocated)
                else parse_decimal(reply.quantity, field="quantity")
                / Decimal(len(reply.targets))
            ),
            percent=None,
            provenance=(
                FieldProvenance.STATSEDGE_SOURCE
                if idea.targets.present() and index == 0
                else FieldProvenance.OPERATOR_SUPPLIED
            ),
        )
        for index, price in enumerate(reply.targets)
    )
    if idea.targets.present():
        source_target = parse_decimal(idea.targets.value, field="target")
        reply_target = parse_decimal(reply.targets[0], field="target")
        if source_target != reply_target:
            raise TradeCompletionRejected("SOURCE_VALUE_OVERWRITE_DENIED")
    valid_until = datetime.fromisoformat(reply.valid_until)
    return complete_instruction(
        source_instruction_id=idea.source_instruction_id,
        source_content_digest=idea.source_content_digest,
        source_fingerprint=idea.source_fingerprint,
        source_received_at=idea.source_received_at,
        source_signal_at=idea.source_signal_at,
        approval_request_id=current.request_id,
        completion_revision=current.completion_revision,
        instrument=instrument,
        side=side,
        quantity=quantity,
        entry_order_type=order_type,
        entry_limit_price=entry,
        time_in_force=tif,
        entry_valid_until=valid_until,
        max_notional=Decimal("500"),
        stop_loss_price=stop,
        stop_trigger_type=reply.stop_trigger_type,
        targets=targets,
        time_rules=reply.time_rules,
        economic_authorization_ref="SYNTHETIC_OFFLINE_AUTHORIZATION",
        approval_identity=current.request_id,
        approval_expiration=valid_until,
        campaign_id=context.campaign_id,
    )


def client_order_id(instruction: CompletedInstruction) -> str:
    from hashlib import sha256

    return "l3a_" + sha256(instruction.idempotency_key.encode("utf-8")).hexdigest()[:40]


def ingest_correlated_reply(
    prepared: PreparedApproval,
    context: WorkflowContext,
    inbox: MockReplyInbox,
    *,
    authenticated_sender: str,
    receiver_auth_ok: bool,
    source_digest: str,
    intake_attestation: str = "",
) -> tuple[ApprovalRecord, CompletedInstruction | None]:
    """Ingest replies whose In-Reply-To matches the stable outgoing identity."""

    matches = inbox.fetch(prepared.email.outgoing_message_id)
    if not matches:
        raise TradeCompletionRejected("REPLY_UNCORRELATED")
    if len(matches) > 1:
        raise TradeCompletionRejected("PARALLEL_REPLY_CONFLICT")
    reply = matches[0]
    return ingest_reply(
        prepared,
        context,
        raw_body=reply.body,
        from_header=reply.from_header,
        authenticated_sender=authenticated_sender,
        receiver_auth_ok=receiver_auth_ok,
        message_id=reply.message_id,
        source_digest=source_digest,
        mime_raw=reply.mime_raw,
        intake_attestation=intake_attestation,
    )


def _reply_economics_digest(reply: OperatorReply) -> str:
    return economics_digest(
        symbol=reply.symbol,
        side=reply.side,
        entry_limit=reply.entry_limit,
        stop_loss=reply.stop_loss,
        targets=reply.targets,
        quantity=reply.quantity,
        valid_until=reply.valid_until,
        order_type=reply.order_type,
        time_in_force=reply.time_in_force,
        decision=reply.decision,
    )


def expected_confirmation_token(
    prepared: PreparedApproval, context: WorkflowContext, approved_economics_digest: str
) -> str:
    current = context.store.get(prepared.record.request_id)
    if current is None:
        raise TradeCompletionRejected("REQUEST_ABSENT")
    return confirmation_token(
        context.key,
        request_id=current.request_id,
        source_instruction_id=prepared.idea.source_instruction_id,
        source_content_digest=current.source_content_digest,
        completion_revision=current.completion_revision,
        nonce=current.nonce,
        expires_at=current.expires_at,
        campaign_id=current.campaign_id,
        approved_economics_digest=approved_economics_digest,
    )


def _require_instruction_binding(
    instruction: CompletedInstruction, current: ApprovalRecord, request_id: str
) -> None:
    if instruction.approval_request_id != request_id:
        raise TradeCompletionRejected("REQUEST_ID_MISMATCH")
    if instruction.source_instruction_id != current.idea_id:
        raise TradeCompletionRejected("SOURCE_IDENTITY_MISMATCH")
    if instruction.source_content_digest != current.source_content_digest:
        raise TradeCompletionRejected("CHANGED_SOURCE_DIGEST")
    if instruction.completion_revision != current.completion_revision:
        raise TradeCompletionRejected("REVISION_CONFLICT")
    if (
        current.instruction_key == ""
        or _instruction_binding_key(instruction) != current.instruction_key
    ):
        raise TradeCompletionRejected("ECONOMICS_REVISION_REQUIRED")


def _instruction_binding_key(instruction: CompletedInstruction) -> str:
    """Hash every completed-instruction field. Copied identity strings are not trusted."""

    payload = {
        "schema_version": instruction.schema_version,
        "source_instruction_id": instruction.source_instruction_id,
        "source_content_digest": instruction.source_content_digest,
        "source_fingerprint": instruction.source_fingerprint,
        "source_received_at": instruction.source_received_at.isoformat(),
        "source_signal_at": (
            None
            if instruction.source_signal_at is None
            else instruction.source_signal_at.isoformat()
        ),
        "approval_request_id": instruction.approval_request_id,
        "completion_revision": instruction.completion_revision,
        "instrument": instruction.instrument,
        "side": instruction.side,
        "quantity": canonical_decimal(instruction.quantity),
        "entry_order_type": instruction.entry_order_type,
        "entry_limit_price": canonical_decimal(instruction.entry_limit_price),
        "time_in_force": instruction.time_in_force,
        "entry_valid_until": instruction.entry_valid_until.isoformat(),
        "max_notional": canonical_decimal(instruction.max_notional),
        "stop_loss_price": canonical_decimal(instruction.stop_loss_price),
        "stop_trigger_type": instruction.stop_trigger_type,
        "take_profit_targets": [
            {
                "price": canonical_decimal(target.price),
                "quantity": (
                    None if target.quantity is None else canonical_decimal(target.quantity)
                ),
                "percent": None if target.percent is None else canonical_decimal(target.percent),
                "provenance": target.provenance.value,
            }
            for target in instruction.take_profit_targets
        ],
        "maximum_position_risk": (
            None
            if instruction.maximum_position_risk is None
            else canonical_decimal(instruction.maximum_position_risk)
        ),
        "maximum_holding_period": instruction.maximum_holding_period,
        "time_rules": [
            {
                "kind": rule.kind.value,
                "instant": None if rule.instant is None else rule.instant.isoformat(),
                "session_date": rule.session_date,
                "condition": rule.condition,
                "provenance": rule.provenance.value,
            }
            for rule in instruction.time_rules
        ],
        "environment": instruction.environment,
        "host": instruction.host,
        "economic_authorization_ref": instruction.economic_authorization_ref,
        "approval_identity": instruction.approval_identity,
        "approval_expiration": instruction.approval_expiration.isoformat(),
        "campaign_id": instruction.campaign_id,
        "instruction_status": instruction.instruction_status,
        "idempotency_key": instruction.idempotency_key,
        "field_provenance": [list(item) for item in instruction.field_provenance],
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _require_unexpired(
    current: ApprovalRecord,
    context: WorkflowContext,
    instruction: CompletedInstruction | None = None,
) -> None:
    if context.now >= current.expires_at or current.state is ApprovalState.EXPIRED:
        raise TradeCompletionRejected("APPROVAL_EXPIRED")
    if instruction is not None and instruction.approval_expiration.timestamp() <= context.now:
        raise TradeCompletionRejected("APPROVAL_EXPIRED")


def _require_economic_authorization(current: ApprovalRecord, context: WorkflowContext) -> None:
    if not current.attended_confirmed:
        raise TradeCompletionRejected("ATTENDED_CONFIRMATION_REQUIRED")
    if context.require_lane4_durability and not getattr(context.store, "postgresql_durable", False):
        raise TradeCompletionRejected("LANE4_DURABILITY_REQUIRED")


def _parse_bound_reply(
    prepared: PreparedApproval,
    context: WorkflowContext,
    current: ApprovalRecord,
    *,
    raw_body: str,
    from_header: str,
    authenticated_sender: str,
    receiver_auth_ok: bool,
    message_id: str,
) -> OperatorReply:
    if simplified_reply_enabled() and context.campaign_id != "LANE3A_COMMISSIONING":
        valid_until = prepared.idea.valid_until.value
        if valid_until in {"", "NONE", "UNRESOLVED"}:
            valid_until = datetime.fromtimestamp(current.expires_at, tz=UTC).isoformat()
        target = prepared.idea.targets.value
        if "," in target:
            target = target.split(",", 1)[0]
        return parse_simplified_operator_reply(
            raw_body,
            from_header=from_header,
            authenticated_sender=authenticated_sender,
            receiver_auth_ok=receiver_auth_ok,
            authorized_senders=context.authorized_senders,
            message_id=message_id,
            request_id=current.request_id,
            source_instruction_id=prepared.idea.source_instruction_id,
            source_content_digest=current.source_content_digest,
            completion_revision=current.completion_revision,
            symbol=prepared.idea.instrument.value,
            side=prepared.idea.side.value,
            valid_until=valid_until,
            nonce=current.nonce,
            approval_token=current.token,
            campaign_id=context.campaign_id,
            stored_entry_limit=prepared.idea.entry.value,
            stored_stop_loss=prepared.idea.stop.value,
            stored_target_1=target,
            stored_quantity=prepared.idea.quantity.value,
        )
    return parse_operator_reply(
        raw_body,
        from_header=from_header,
        authenticated_sender=authenticated_sender,
        receiver_auth_ok=receiver_auth_ok,
        authorized_senders=context.authorized_senders,
        message_id=message_id,
        source_received_at=prepared.idea.source_received_at,
    )


def _require_workflow() -> None:
    if not workflow_enabled():
        raise TradeCompletionRejected("TRADE_COMPLETION_EMAIL_WORKFLOW_DISABLED")
