"""Caller-owned PostgreSQL store for Lane 4A approval durability.

The caller opens the connection and owns commit. This module does not
submit orders, send mail, or treat an uncommitted write as durable.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError

from swingtrade.lane4a.digest import canonical_token, require_digest
from swingtrade.lane4a.errors import (
    TradeCompletionDurabilityConflict,
    TradeCompletionDurabilityRejected,
    TradeCompletionDurabilityUnavailable,
)
from swingtrade.lane4a.lifecycle import transition_approval, transition_email
from swingtrade.lane4a.schema import EconomicRevision, canonical_decimal
from swingtrade.lane4a.types import ApprovalState, BrokerExecutionState, EmailDeliveryState


@dataclass(frozen=True)
class ApprovalSnapshot:
    approval_request_id: str
    source_instruction_id: str
    source_content_digest: str
    campaign_id: str
    completion_revision: int
    approval_state: ApprovalState
    email_state: EmailDeliveryState
    broker_state: BrokerExecutionState
    expires_at: datetime
    revoked: bool
    attended_confirmed: bool
    current_economics_digest: str | None
    approval_receipt_id: str | None


def record_idea(
    connection: Connection,
    *,
    source_instruction_id: str,
    source_content_digest: str,
    source_fingerprint: str,
    recorded_at: datetime,
) -> None:
    require_digest(source_content_digest)
    require_digest(source_fingerprint)
    _require_transaction(connection)
    existing = _one(
        connection,
        "SELECT source_content_digest, source_fingerprint FROM lane4a_trade_ideas "
        "WHERE source_instruction_id = :id",
        {"id": source_instruction_id},
    )
    if existing is not None:
        if (
            existing["source_content_digest"] != source_content_digest
            or existing["source_fingerprint"] != source_fingerprint
        ):
            raise TradeCompletionDurabilityConflict("IDEA_DIGEST_CONFLICT")
        return
    _execute(
        connection,
        "INSERT INTO lane4a_trade_ideas ("
        "source_instruction_id, source_content_digest, source_fingerprint, "
        "classification, recorded_at) VALUES ("
        ":id, :digest, :fingerprint, :classification, :recorded_at)",
        {
            "id": source_instruction_id,
            "digest": source_content_digest,
            "fingerprint": source_fingerprint,
            "classification": "TRADE_IDEA_NEEDS_COMPLETION",
            "recorded_at": recorded_at,
        },
    )
    _audit(connection, "trade_idea", source_instruction_id, "IDEA_RECORDED", {})


def prepare_request(
    connection: Connection,
    *,
    approval_request_id: str,
    source_instruction_id: str,
    source_content_digest: str,
    campaign_id: str,
    completion_revision: int,
    expires_at: datetime,
) -> ApprovalSnapshot:
    _require_transaction(connection)
    existing = load_request(connection, approval_request_id)
    if existing is not None:
        if (
            existing.source_instruction_id != source_instruction_id
            or existing.source_content_digest != source_content_digest
            or existing.completion_revision != completion_revision
        ):
            raise TradeCompletionDurabilityConflict("REQUEST_IDENTITY_CONFLICT")
        return existing
    idea = _one(
        connection,
        "SELECT source_content_digest FROM lane4a_trade_ideas "
        "WHERE source_instruction_id = :id",
        {"id": source_instruction_id},
    )
    if idea is None or idea["source_content_digest"] != source_content_digest:
        raise TradeCompletionDurabilityRejected("SOURCE_IDENTITY_ABSENT")
    _execute(
        connection,
        "INSERT INTO lane4a_approval_requests ("
        "approval_request_id, source_instruction_id, source_content_digest, "
        "campaign_id, completion_revision, approval_state, email_state, "
        "broker_state, expires_at) VALUES ("
        ":request_id, :idea, :digest, :campaign, :revision, :approval, "
        ":email, :broker, :expires_at)",
        {
            "request_id": approval_request_id,
            "idea": source_instruction_id,
            "digest": source_content_digest,
            "campaign": campaign_id,
            "revision": completion_revision,
            "approval": ApprovalState.COMPLETION_PENDING.value,
            "email": EmailDeliveryState.NONE.value,
            "broker": BrokerExecutionState.NONE.value,
            "expires_at": expires_at,
        },
    )
    _audit(connection, "approval_request", approval_request_id, "COMPLETION_PENDING", {})
    loaded = load_request(connection, approval_request_id)
    if loaded is None:
        raise TradeCompletionDurabilityUnavailable()
    return loaded


def record_send_intent(
    connection: Connection,
    approval_request_id: str,
    *,
    outgoing_message_id: str,
    recorded_at: datetime,
) -> ApprovalSnapshot:
    current = _require_open(connection, approval_request_id, recorded_at)
    send_id = canonical_token("send", f"{approval_request_id}|{outgoing_message_id}")
    existing = _one(
        connection,
        "SELECT send_attempt_id, outcome FROM lane4a_send_attempts "
        "WHERE outgoing_message_id = :oid",
        {"oid": outgoing_message_id},
    )
    if existing is not None:
        return current
    email = current.email_state
    if email is EmailDeliveryState.NONE:
        email = transition_email(email, EmailDeliveryState.INTENT_RECORDED, reason="intent")
        email = transition_email(email, EmailDeliveryState.SEND_PENDING, reason="pending")
    elif email is EmailDeliveryState.FAILED:
        email = transition_email(email, EmailDeliveryState.SEND_PENDING, reason="retry")
    approval = current.approval_state
    if approval is ApprovalState.COMPLETION_PENDING:
        approval = transition_approval(
            approval, ApprovalState.APPROVAL_REQUESTED, reason="request prepared"
        )
    _execute(
        connection,
        "INSERT INTO lane4a_send_attempts ("
        "send_attempt_id, approval_request_id, outgoing_message_id, outcome, recorded_at) "
        "VALUES (:id, :request_id, :oid, :outcome, :recorded_at)",
        {
            "id": send_id,
            "request_id": approval_request_id,
            "oid": outgoing_message_id,
            "outcome": "PENDING",
            "recorded_at": recorded_at,
        },
    )
    _update_states(connection, approval_request_id, approval, email, current.broker_state)
    _audit(connection, "approval_request", approval_request_id, "SEND_PENDING", {})
    return _require_loaded(connection, approval_request_id)


def record_send_outcome(
    connection: Connection,
    approval_request_id: str,
    *,
    outgoing_message_id: str,
    outcome: str,
    recorded_at: datetime,
) -> ApprovalSnapshot:
    if outcome not in {"SENT", "FAILED", "UNKNOWN"}:
        raise TradeCompletionDurabilityRejected("SEND_OUTCOME_REJECTED")
    current = _require_open(connection, approval_request_id, recorded_at)
    row = _one(
        connection,
        "SELECT send_attempt_id, outcome FROM lane4a_send_attempts "
        "WHERE outgoing_message_id = :oid AND approval_request_id = :request_id",
        {"oid": outgoing_message_id, "request_id": approval_request_id},
    )
    if row is None:
        raise TradeCompletionDurabilityRejected("SEND_ATTEMPT_ABSENT")
    if row["outcome"] == outcome:
        return current
    if row["outcome"] not in {"PENDING", "UNKNOWN"}:
        raise TradeCompletionDurabilityConflict("SEND_OUTCOME_CONFLICT")
    email_target = EmailDeliveryState(outcome)
    email = transition_email(current.email_state, email_target, reason=outcome)
    approval = current.approval_state
    if outcome == "SENT" and approval is ApprovalState.APPROVAL_REQUESTED:
        approval = transition_approval(
            approval, ApprovalState.AWAITING_REPLY, reason="provider acknowledged send"
        )
        email = transition_email(email, EmailDeliveryState.ACKNOWLEDGED, reason="ack")
    _execute(
        connection,
        "UPDATE lane4a_send_attempts SET outcome = :outcome "
        "WHERE outgoing_message_id = :oid",
        {"outcome": outcome, "oid": outgoing_message_id},
    )
    _update_states(connection, approval_request_id, approval, email, current.broker_state)
    _audit(connection, "approval_request", approval_request_id, outcome, {})
    return _require_loaded(connection, approval_request_id)


def record_reply(
    connection: Connection,
    approval_request_id: str,
    *,
    reply_id: str,
    source_content_digest: str,
    recorded_at: datetime,
) -> ApprovalSnapshot:
    require_digest(source_content_digest)
    current = _require_open(connection, approval_request_id, recorded_at)
    existing = _one(
        connection,
        "SELECT approval_request_id, source_content_digest FROM lane4a_replies "
        "WHERE reply_id = :reply_id",
        {"reply_id": reply_id},
    )
    if existing is not None:
        if existing["approval_request_id"] != approval_request_id:
            raise TradeCompletionDurabilityConflict("REPLY_IDENTITY_CONFLICT")
        return current
    if current.source_content_digest != source_content_digest:
        raise TradeCompletionDurabilityRejected("CHANGED_SOURCE_DIGEST")
    if current.approval_state is ApprovalState.AWAITING_REPLY:
        approval = transition_approval(
            current.approval_state, ApprovalState.REPLY_RECEIVED, reason="reply received"
        )
        _update_states(
            connection, approval_request_id, approval, current.email_state, current.broker_state
        )
    elif current.approval_state not in {
        ApprovalState.REPLY_RECEIVED,
        ApprovalState.REPLY_AUTHENTICATED,
        ApprovalState.ECONOMICS_COMPLETED,
        ApprovalState.APPROVAL_ACCEPTED,
        ApprovalState.ELIGIBILITY_EVALUATED,
        ApprovalState.HANDOFF_ADMITTED,
        ApprovalState.HANDOFF_CONSUMED,
    }:
        raise TradeCompletionDurabilityRejected("REPLY_NOT_EXPECTED")
    _execute(
        connection,
        "INSERT INTO lane4a_replies ("
        "reply_id, approval_request_id, source_content_digest, authenticated, recorded_at) "
        "VALUES (:reply_id, :request_id, :digest, FALSE, :recorded_at)",
        {
            "reply_id": reply_id,
            "request_id": approval_request_id,
            "digest": source_content_digest,
            "recorded_at": recorded_at,
        },
    )
    _audit(
        connection,
        "approval_request",
        approval_request_id,
        "REPLY_RECEIVED",
        {"reply": reply_id},
    )
    return _require_loaded(connection, approval_request_id)


def authenticate_reply(
    connection: Connection, approval_request_id: str, *, reply_id: str, recorded_at: datetime
) -> ApprovalSnapshot:
    current = _require_open(connection, approval_request_id, recorded_at)
    reply = _one(
        connection,
        "SELECT authenticated FROM lane4a_replies WHERE reply_id = :reply_id "
        "AND approval_request_id = :request_id",
        {"reply_id": reply_id, "request_id": approval_request_id},
    )
    if reply is None:
        raise TradeCompletionDurabilityRejected("REPLY_ABSENT")
    if current.approval_state in {
        ApprovalState.REPLY_AUTHENTICATED,
        ApprovalState.ECONOMICS_COMPLETED,
        ApprovalState.APPROVAL_ACCEPTED,
        ApprovalState.ELIGIBILITY_EVALUATED,
        ApprovalState.HANDOFF_ADMITTED,
        ApprovalState.HANDOFF_CONSUMED,
        ApprovalState.ORDER_RECONCILED,
        ApprovalState.TERMINAL,
    }:
        return current
    approval = transition_approval(
        current.approval_state, ApprovalState.REPLY_AUTHENTICATED, reason="reply authenticated"
    )
    _execute(
        connection,
        "UPDATE lane4a_replies SET authenticated = TRUE WHERE reply_id = :reply_id",
        {"reply_id": reply_id},
    )
    _update_states(
        connection, approval_request_id, approval, current.email_state, current.broker_state
    )
    _audit(connection, "approval_request", approval_request_id, "REPLY_AUTHENTICATED", {})
    return _require_loaded(connection, approval_request_id)


def bind_economics(
    connection: Connection, revision: EconomicRevision, *, recorded_at: datetime
) -> ApprovalSnapshot:
    current = _require_open(connection, revision.approval_request_id, recorded_at)
    if current.campaign_id != revision.campaign_id:
        raise TradeCompletionDurabilityRejected("CAMPAIGN_BINDING_MISMATCH")
    if current.source_content_digest != revision.source_content_digest:
        raise TradeCompletionDurabilityRejected("CHANGED_SOURCE_DIGEST")
    existing = _one(
        connection,
        "SELECT economics_digest, superseded FROM lane4a_economics_revisions "
        "WHERE approval_request_id = :request_id AND completion_revision = :revision",
        {
            "request_id": revision.approval_request_id,
            "revision": revision.completion_revision,
        },
    )
    payload = _economics_payload(revision)
    if existing is not None:
        if existing["economics_digest"] != revision.economics_digest:
            raise TradeCompletionDurabilityConflict("ECONOMICS_REVISION_CONFLICT")
        return current
    if current.approval_receipt_id is not None:
        raise TradeCompletionDurabilityRejected("ECONOMICS_REVISION_REQUIRED")
    if current.approval_state is ApprovalState.REPLY_AUTHENTICATED:
        approval = transition_approval(
            current.approval_state,
            ApprovalState.ECONOMICS_COMPLETED,
            reason="economics bound",
        )
    elif current.approval_state is ApprovalState.ECONOMICS_COMPLETED:
        approval = current.approval_state
    else:
        raise TradeCompletionDurabilityRejected("ECONOMICS_NOT_EXPECTED")
    _execute(
        connection,
        "INSERT INTO lane4a_economics_revisions ("
        "approval_request_id, completion_revision, economics_digest, canonical_economics) "
        "VALUES (:request_id, :revision, :digest, CAST(:payload AS JSONB))",
        {
            "request_id": revision.approval_request_id,
            "revision": revision.completion_revision,
            "digest": revision.economics_digest,
            "payload": json.dumps(payload, sort_keys=True),
        },
    )
    _execute(
        connection,
        "UPDATE lane4a_approval_requests SET current_economics_digest = :digest, "
        "completion_revision = :revision, approval_state = :approval "
        "WHERE approval_request_id = :request_id",
        {
            "digest": revision.economics_digest,
            "revision": revision.completion_revision,
            "approval": approval.value,
            "request_id": revision.approval_request_id,
        },
    )
    _audit(
        connection,
        "approval_request",
        revision.approval_request_id,
        "ECONOMICS_COMPLETED",
        {"digest": revision.economics_digest},
    )
    return _require_loaded(connection, revision.approval_request_id)


def accept_approval(
    connection: Connection,
    approval_request_id: str,
    *,
    economics_digest: str,
    recorded_at: datetime,
) -> ApprovalSnapshot:
    current = _require_open(connection, approval_request_id, recorded_at)
    if current.current_economics_digest != economics_digest:
        raise TradeCompletionDurabilityRejected("ECONOMICS_DIGEST_MISMATCH")
    if current.approval_state is ApprovalState.APPROVAL_ACCEPTED:
        return current
    approval = transition_approval(
        current.approval_state, ApprovalState.APPROVAL_ACCEPTED, reason="operator approval"
    )
    receipt_id = canonical_token("rcpt", f"{approval_request_id}|{economics_digest}")
    _execute(
        connection,
        "INSERT INTO lane4a_approval_receipts ("
        "approval_receipt_id, approval_request_id, economics_digest, "
        "receipt_digest, completion_revision, accepted_at) VALUES ("
        ":receipt, :request_id, :digest, :receipt_digest, :revision, :accepted_at)",
        {
            "receipt": receipt_id,
            "request_id": approval_request_id,
            "digest": economics_digest,
            "receipt_digest": economics_digest,
            "revision": current.completion_revision,
            "accepted_at": recorded_at,
        },
    )
    _execute(
        connection,
        "UPDATE lane4a_approval_requests SET approval_state = :approval, "
        "approval_receipt_id = :receipt, attended_confirmed = TRUE "
        "WHERE approval_request_id = :request_id AND approval_state = :expected",
        {
            "approval": approval.value,
            "receipt": receipt_id,
            "request_id": approval_request_id,
            "expected": current.approval_state.value,
        },
    )
    loaded = _require_loaded(connection, approval_request_id)
    if loaded.approval_state is not ApprovalState.APPROVAL_ACCEPTED:
        raise TradeCompletionDurabilityConflict("CONCURRENT_STATE_CONFLICT")
    _audit(connection, "approval_request", approval_request_id, "APPROVAL_ACCEPTED", {})
    return loaded


def reject_approval(
    connection: Connection, approval_request_id: str, *, recorded_at: datetime
) -> ApprovalSnapshot:
    return _terminalize(
        connection,
        approval_request_id,
        ApprovalState.APPROVAL_REJECTED,
        recorded_at,
        "operator rejected",
    )


def expire_approval(
    connection: Connection, approval_request_id: str, *, recorded_at: datetime
) -> ApprovalSnapshot:
    current = load_request(connection, approval_request_id)
    if current is None:
        raise TradeCompletionDurabilityRejected("REQUEST_ABSENT")
    if current.approval_state is ApprovalState.APPROVAL_EXPIRED:
        return current
    approval = transition_approval(
        current.approval_state, ApprovalState.APPROVAL_EXPIRED, reason="expired"
    )
    _update_states(
        connection, approval_request_id, approval, current.email_state, current.broker_state
    )
    _audit(connection, "approval_request", approval_request_id, "APPROVAL_EXPIRED", {})
    return _require_loaded(connection, approval_request_id)


def revoke_approval(
    connection: Connection, approval_request_id: str, *, recorded_at: datetime
) -> ApprovalSnapshot:
    current = load_request(connection, approval_request_id)
    if current is None:
        raise TradeCompletionDurabilityRejected("REQUEST_ABSENT")
    if current.approval_state is ApprovalState.APPROVAL_REVOKED:
        return current
    approval = transition_approval(
        current.approval_state, ApprovalState.APPROVAL_REVOKED, reason="revoked"
    )
    _execute(
        connection,
        "UPDATE lane4a_approval_requests SET approval_state = :approval, revoked = TRUE "
        "WHERE approval_request_id = :request_id",
        {"approval": approval.value, "request_id": approval_request_id},
    )
    _audit(connection, "approval_request", approval_request_id, "APPROVAL_REVOKED", {})
    return _require_loaded(connection, approval_request_id)


def supersede_economics(
    connection: Connection,
    approval_request_id: str,
    *,
    new_revision: EconomicRevision,
    recorded_at: datetime,
) -> ApprovalSnapshot:
    current = load_request(connection, approval_request_id)
    if current is None:
        raise TradeCompletionDurabilityRejected("REQUEST_ABSENT")
    if current.approval_receipt_id is not None:
        revoke_approval(connection, approval_request_id, recorded_at=recorded_at)
    _execute(
        connection,
        "UPDATE lane4a_economics_revisions SET superseded = TRUE "
        "WHERE approval_request_id = :request_id",
        {"request_id": approval_request_id},
    )
    _audit(
        connection,
        "approval_request",
        approval_request_id,
        "ECONOMICS_SUPERSEDED",
        {"digest": new_revision.economics_digest},
    )
    return _require_loaded(connection, approval_request_id)


def load_request(connection: Connection, approval_request_id: str) -> ApprovalSnapshot | None:
    row = _one(
        connection,
        "SELECT * FROM lane4a_approval_requests WHERE approval_request_id = :request_id",
        {"request_id": approval_request_id},
    )
    if row is None:
        return None
    return ApprovalSnapshot(
        approval_request_id=str(row["approval_request_id"]),
        source_instruction_id=str(row["source_instruction_id"]),
        source_content_digest=str(row["source_content_digest"]),
        campaign_id=str(row["campaign_id"]),
        completion_revision=int(row["completion_revision"]),
        approval_state=ApprovalState(str(row["approval_state"])),
        email_state=EmailDeliveryState(str(row["email_state"])),
        broker_state=BrokerExecutionState(str(row["broker_state"])),
        expires_at=row["expires_at"],
        revoked=bool(row["revoked"]),
        attended_confirmed=bool(row["attended_confirmed"]),
        current_economics_digest=(
            None
            if row["current_economics_digest"] is None
            else str(row["current_economics_digest"])
        ),
        approval_receipt_id=(
            None if row["approval_receipt_id"] is None else str(row["approval_receipt_id"])
        ),
    )


def load_handoff_account(connection: Connection, handoff_id: str) -> dict[str, str]:
    row = _one(
        connection,
        "SELECT account_namespace, account_binding, campaign_id, campaign_binding "
        "FROM lane4a_execution_handoffs WHERE handoff_id = :id",
        {"id": handoff_id},
    )
    if row is None:
        raise TradeCompletionDurabilityRejected("HANDOFF_ABSENT")
    if not row.get("account_binding") or not row.get("account_namespace"):
        raise TradeCompletionDurabilityRejected("ACCOUNT_BINDING_ABSENT")
    if not row.get("campaign_binding"):
        raise TradeCompletionDurabilityRejected("CAMPAIGN_BINDING_MISMATCH")
    return {
        "account_namespace": str(row["account_namespace"]),
        "account_binding": str(row["account_binding"]),
        "campaign_id": str(row["campaign_id"]),
        "campaign_binding": str(row["campaign_binding"]),
    }


def load_economics(
    connection: Connection, approval_request_id: str, completion_revision: int
) -> dict[str, Any] | None:
    row = _one(
        connection,
        "SELECT canonical_economics, economics_digest, superseded "
        "FROM lane4a_economics_revisions WHERE approval_request_id = :request_id "
        "AND completion_revision = :revision",
        {"request_id": approval_request_id, "revision": completion_revision},
    )
    if row is None:
        return None
    payload = row["canonical_economics"]
    if isinstance(payload, str):
        payload = json.loads(payload)
    return {
        "canonical_economics": payload,
        "economics_digest": row["economics_digest"],
        "superseded": row["superseded"],
    }


def _economics_payload(revision: EconomicRevision) -> dict[str, Any]:
    return {
        "schema_version": revision.schema_version,
        "source_instruction_id": revision.source_instruction_id,
        "source_content_digest": revision.source_content_digest,
        "source_fingerprint": revision.source_fingerprint,
        "approval_request_id": revision.approval_request_id,
        "completion_revision": revision.completion_revision,
        "instrument": revision.instrument,
        "side": revision.side,
        "quantity": canonical_decimal(revision.quantity),
        "entry_order_type": revision.entry_order_type,
        "entry_limit_price": canonical_decimal(revision.entry_limit_price),
        "time_in_force": revision.time_in_force,
        "entry_valid_until": revision.entry_valid_until.isoformat(),
        "stop_loss_price": (
            None
            if revision.stop_loss_price is None
            else canonical_decimal(revision.stop_loss_price)
        ),
        "stop_trigger_type": revision.stop_trigger_type,
        "take_profit_targets": [
            {
                "price": canonical_decimal(target.price),
                "quantity": None
                if target.quantity is None
                else canonical_decimal(target.quantity),
                "percent": None if target.percent is None else canonical_decimal(target.percent),
                "provenance": target.provenance.value,
            }
            for target in revision.take_profit_targets
        ],
        "time_rules": [
            {
                "kind": rule.kind.value,
                "instant": None if rule.instant is None else rule.instant.isoformat(),
                "session_date": rule.session_date,
                "condition": rule.condition,
                "provenance": rule.provenance.value,
            }
            for rule in revision.time_rules
        ],
        "host": revision.host,
        "campaign_id": revision.campaign_id,
        "approval_identity": revision.approval_identity,
        "approval_expiration": revision.approval_expiration.isoformat(),
        "timezone": revision.timezone,
        "calendar": revision.calendar,
        "field_provenance": [list(item) for item in revision.field_provenance],
        "economics_digest": revision.economics_digest,
    }


def _terminalize(
    connection: Connection,
    approval_request_id: str,
    target: ApprovalState,
    recorded_at: datetime,
    reason: str,
) -> ApprovalSnapshot:
    current = _require_open(connection, approval_request_id, recorded_at)
    if current.approval_state is target:
        return current
    approval = transition_approval(current.approval_state, target, reason=reason)
    _update_states(
        connection, approval_request_id, approval, current.email_state, current.broker_state
    )
    _audit(connection, "approval_request", approval_request_id, target.value, {})
    return _require_loaded(connection, approval_request_id)


def _require_open(
    connection: Connection, approval_request_id: str, recorded_at: datetime
) -> ApprovalSnapshot:
    current = load_request(connection, approval_request_id)
    if current is None:
        raise TradeCompletionDurabilityRejected("REQUEST_ABSENT")
    if current.revoked or current.approval_state is ApprovalState.APPROVAL_REVOKED:
        raise TradeCompletionDurabilityRejected("APPROVAL_REVOKED")
    expired = current.approval_state is ApprovalState.APPROVAL_EXPIRED
    if expired or recorded_at >= current.expires_at:
        if current.approval_state is not ApprovalState.APPROVAL_EXPIRED:
            expire_approval(connection, approval_request_id, recorded_at=recorded_at)
        raise TradeCompletionDurabilityRejected("APPROVAL_EXPIRED")
    return current


def _require_loaded(connection: Connection, approval_request_id: str) -> ApprovalSnapshot:
    loaded = load_request(connection, approval_request_id)
    if loaded is None:
        raise TradeCompletionDurabilityUnavailable()
    return loaded


def _update_states(
    connection: Connection,
    approval_request_id: str,
    approval: ApprovalState,
    email: EmailDeliveryState,
    broker: BrokerExecutionState,
) -> None:
    _execute(
        connection,
        "UPDATE lane4a_approval_requests SET approval_state = :approval, "
        "email_state = :email, broker_state = :broker "
        "WHERE approval_request_id = :request_id",
        {
            "approval": approval.value,
            "email": email.value,
            "broker": broker.value,
            "request_id": approval_request_id,
        },
    )


def _audit(
    connection: Connection,
    aggregate_type: str,
    aggregate_id: str,
    kind: str,
    payload: Mapping[str, Any],
) -> None:
    version_row = _one(
        connection,
        "SELECT COALESCE(MAX(aggregate_version), 0) AS version FROM lane4a_audit_events "
        "WHERE aggregate_type = :aggregate_type AND aggregate_id = :aggregate_id",
        {"aggregate_type": aggregate_type, "aggregate_id": aggregate_id},
    )
    version = 1 if version_row is None else int(version_row["version"]) + 1
    event_id = canonical_token("evt", f"{aggregate_type}|{aggregate_id}|{version}|{kind}")
    _execute(
        connection,
        "INSERT INTO lane4a_audit_events ("
        "event_id, aggregate_type, aggregate_id, aggregate_version, kind, payload) "
        "VALUES (:event_id, :aggregate_type, :aggregate_id, :version, :kind, "
        "CAST(:payload AS JSONB))",
        {
            "event_id": event_id,
            "aggregate_type": aggregate_type,
            "aggregate_id": aggregate_id,
            "version": version,
            "kind": kind,
            "payload": json.dumps(dict(payload), sort_keys=True),
        },
    )


def _require_transaction(connection: Connection) -> None:
    in_transaction = getattr(connection, "in_transaction", None)
    if not callable(in_transaction) or not in_transaction():
        raise TradeCompletionDurabilityRejected("TRANSACTION_REQUIRED")


def _one(connection: Connection, sql: str, params: Mapping[str, Any]) -> dict[str, Any] | None:
    try:
        result = connection.execute(text(sql), dict(params))
        row = result.mappings().first()
    except SQLAlchemyError:
        raise TradeCompletionDurabilityUnavailable() from None
    if row is None:
        return None
    return dict(row)


def _execute(connection: Connection, sql: str, params: Mapping[str, Any]) -> None:
    try:
        connection.execute(text(sql), dict(params))
    except SQLAlchemyError as exc:
        message = str(getattr(exc, "orig", exc))
        if "unique" in message.lower() or "duplicate" in message.lower():
            raise TradeCompletionDurabilityConflict("UNIQUE_CONFLICT") from None
        raise TradeCompletionDurabilityUnavailable() from None
