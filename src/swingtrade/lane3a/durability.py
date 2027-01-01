"""Lane 3A consumer of Lane 4A durable completion APIs.

The caller owns the PostgreSQL connection and commit. This module does not
create a competing ledger, submit orders, or treat an uncommitted write as
durable.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.schema import CompletedInstruction
from swingtrade.lane3a.types import SendOutcome
from swingtrade.lane4a.admission import OperationalGrant, admit_handoff
from swingtrade.lane4a.errors import (
    TradeCompletionDurabilityConflict,
    TradeCompletionDurabilityRejected,
)
from swingtrade.lane4a.schema import EconomicRevision, ProfitTarget, TimeRule, freeze_revision
from swingtrade.lane4a.store import (
    ApprovalSnapshot,
    accept_approval,
    authenticate_reply,
    bind_economics,
    expire_approval,
    load_request,
    prepare_request,
    record_idea,
    record_reply,
    record_send_intent,
    record_send_outcome,
    reject_approval,
)
from swingtrade.lane4a.types import CONTRACT_VERSION, FieldProvenance, TimeRuleKind

LANE4A_CONSUMED_CONTRACT = CONTRACT_VERSION


def persist_completion_request(
    engine: Engine,
    *,
    source_instruction_id: str,
    source_content_digest: str,
    source_fingerprint: str,
    approval_request_id: str,
    campaign_id: str,
    completion_revision: int,
    expires_at: datetime,
    recorded_at: datetime,
) -> ApprovalSnapshot:
    """Record one durable idea and request. Duplicate identities reuse the row."""

    _require_aware(expires_at)
    _require_aware(recorded_at)
    try:
        with engine.begin() as connection:
            record_idea(
                connection,
                source_instruction_id=source_instruction_id,
                source_content_digest=source_content_digest,
                source_fingerprint=source_fingerprint,
                recorded_at=recorded_at,
            )
            return prepare_request(
                connection,
                approval_request_id=approval_request_id,
                source_instruction_id=source_instruction_id,
                source_content_digest=source_content_digest,
                campaign_id=campaign_id,
                completion_revision=completion_revision,
                expires_at=expires_at,
            )
    except TradeCompletionDurabilityConflict as error:
        raise TradeCompletionRejected(error.code) from error
    except TradeCompletionDurabilityRejected as error:
        raise TradeCompletionRejected(error.code) from error


def persist_send_intent_before_dispatch(
    engine: Engine,
    *,
    approval_request_id: str,
    outgoing_message_id: str,
    recorded_at: datetime,
) -> ApprovalSnapshot:
    """Record the outbound identity before simulated provider dispatch."""

    try:
        with engine.begin() as connection:
            current = load_request(connection, approval_request_id)
            if current is None:
                raise TradeCompletionRejected("REQUEST_ABSENT")
            if current.email_state.value == "UNKNOWN":
                raise TradeCompletionRejected("SEND_UNKNOWN_REQUIRES_RECONCILIATION")
            return record_send_intent(
                connection,
                approval_request_id,
                outgoing_message_id=outgoing_message_id,
                recorded_at=recorded_at,
            )
    except TradeCompletionDurabilityConflict as error:
        raise TradeCompletionRejected(error.code) from error
    except TradeCompletionDurabilityRejected as error:
        raise TradeCompletionRejected(error.code) from error


def persist_send_attempt(
    engine: Engine,
    *,
    approval_request_id: str,
    outgoing_message_id: str,
    outcome: SendOutcome,
    recorded_at: datetime,
) -> ApprovalSnapshot:
    """Persist send intent before outcome. UNKNOWN remains frozen."""

    try:
        with engine.begin() as connection:
            current = load_request(connection, approval_request_id)
            if current is None:
                raise TradeCompletionRejected("REQUEST_ABSENT")
            if current.email_state.value == "UNKNOWN":
                raise TradeCompletionRejected("SEND_UNKNOWN_REQUIRES_RECONCILIATION")
            record_send_intent(
                connection,
                approval_request_id,
                outgoing_message_id=outgoing_message_id,
                recorded_at=recorded_at,
            )
            return record_send_outcome(
                connection,
                approval_request_id,
                outgoing_message_id=outgoing_message_id,
                outcome=outcome.value,
                recorded_at=recorded_at,
            )
    except TradeCompletionDurabilityConflict as error:
        raise TradeCompletionRejected(error.code) from error
    except TradeCompletionDurabilityRejected as error:
        raise TradeCompletionRejected(error.code) from error


def persist_reply_decision(
    engine: Engine,
    *,
    approval_request_id: str,
    reply_id: str,
    source_content_digest: str,
    decision: str,
    instruction: CompletedInstruction | None,
    recorded_at: datetime,
) -> ApprovalSnapshot:
    """Persist authenticated reply evidence and APPROVE or REJECT."""

    try:
        with engine.begin() as connection:
            record_reply(
                connection,
                approval_request_id,
                reply_id=reply_id,
                source_content_digest=source_content_digest,
                recorded_at=recorded_at,
            )
            authenticate_reply(
                connection,
                approval_request_id,
                reply_id=reply_id,
                recorded_at=recorded_at,
            )
            if decision == "REJECT":
                return reject_approval(
                    connection, approval_request_id, recorded_at=recorded_at
                )
            if decision != "APPROVE" or instruction is None:
                raise TradeCompletionRejected("OPERATOR_APPROVAL_REQUIRED")
            bind_economics(
                connection,
                _revision_from_instruction(instruction),
                recorded_at=recorded_at,
            )
            return accept_approval(
                connection,
                approval_request_id,
                economics_digest=_revision_from_instruction(instruction).economics_digest,
                recorded_at=recorded_at,
            )
    except TradeCompletionDurabilityConflict as error:
        raise TradeCompletionRejected(error.code) from error
    except TradeCompletionDurabilityRejected as error:
        raise TradeCompletionRejected(error.code) from error


def persist_expiration(
    engine: Engine, approval_request_id: str, *, recorded_at: datetime
) -> ApprovalSnapshot:
    try:
        with engine.begin() as connection:
            return expire_approval(
                connection, approval_request_id, recorded_at=recorded_at
            )
    except TradeCompletionDurabilityRejected as error:
        raise TradeCompletionRejected(error.code) from error


def admit_completed_instruction(
    engine: Engine,
    approval_request_id: str,
    *,
    grant: OperationalGrant,
    recorded_at: datetime,
    event_id: str,
    max_notional: str | None = None,
    authorization_ref: str | None = None,
) -> object:
    """Admit through the installed Lane 4A contract. Do not invent identities."""

    _require_aware(recorded_at)
    from swingtrade.lane4a import consumer

    admit_protected = getattr(consumer, "admit_protected_developmental_handoff", None)
    try:
        with engine.begin() as connection:
            if callable(admit_protected):
                return admit_protected(
                    connection,
                    approval_request_id,
                    grant=grant,
                    recorded_at=recorded_at,
                    event_id=event_id,
                    max_notional=max_notional,
                    authorization_ref=authorization_ref,
                )
            return admit_handoff(
                connection,
                approval_request_id,
                grant=grant,
                recorded_at=recorded_at,
                event_id=event_id,
            )
    except TradeCompletionDurabilityConflict as error:
        raise TradeCompletionRejected(error.code) from error
    except TradeCompletionDurabilityRejected as error:
        raise TradeCompletionRejected(error.code) from error


def reconstruct_request(engine: Engine, approval_request_id: str) -> ApprovalSnapshot:
    """Fresh-connection reconstruction. Missing rows fail closed."""

    with engine.connect() as connection:
        loaded = load_request(connection, approval_request_id)
    if loaded is None:
        raise TradeCompletionRejected("REQUEST_ABSENT")
    return loaded


def load_open_request_id(
    connection: Connection, source_instruction_id: str, completion_revision: int
) -> str | None:
    row = connection.execute(
        text(
            "SELECT approval_request_id FROM lane4a_approval_requests "
            "WHERE source_instruction_id = :idea AND completion_revision = :revision"
        ),
        {"idea": source_instruction_id, "revision": completion_revision},
    ).mappings().first()
    if row is None:
        return None
    return str(row["approval_request_id"])


def _revision_from_instruction(instruction: CompletedInstruction) -> EconomicRevision:
    targets = tuple(
        ProfitTarget(
            price=target.price,
            quantity=target.quantity,
            percent=target.percent,
            provenance=FieldProvenance(target.provenance.value),
        )
        for target in instruction.take_profit_targets
    )
    return freeze_revision(
        source_instruction_id=instruction.source_instruction_id,
        source_content_digest=instruction.source_content_digest,
        source_fingerprint=instruction.source_fingerprint,
        approval_request_id=instruction.approval_request_id,
        completion_revision=instruction.completion_revision,
        instrument=instruction.instrument,
        side=instruction.side,
        quantity=instruction.quantity,
        entry_order_type=instruction.entry_order_type,
        entry_limit_price=instruction.entry_limit_price,
        time_in_force=instruction.time_in_force,
        entry_valid_until=instruction.entry_valid_until,
        stop_loss_price=instruction.stop_loss_price,
        stop_trigger_type=instruction.stop_trigger_type,
        targets=targets,
        time_rules=tuple(
            TimeRule(
                kind=TimeRuleKind(rule.kind.value),
                instant=rule.instant,
                session_date=rule.session_date,
                condition=rule.condition,
                provenance=FieldProvenance(rule.provenance.value),
            )
            for rule in instruction.time_rules
        ),
        campaign_id=instruction.campaign_id,
        approval_identity=instruction.approval_identity,
        approval_expiration=instruction.approval_expiration,
        timezone="America/New_York",
        calendar="XNYS",
        field_provenance=instruction.field_provenance,
        host=instruction.host,
        decision="APPROVE",
    )


def _require_aware(moment: datetime) -> None:
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise TradeCompletionRejected("NAIVE_TIMESTAMP_REJECTED")
    moment.astimezone(UTC)
