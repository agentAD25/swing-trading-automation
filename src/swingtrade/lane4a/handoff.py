"""Lane 2A outbox claim, consumption, and UNKNOWN preservation."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError

from swingtrade.execution_ledger_paper import recover_paper_lifecycle
from swingtrade.lane4a.errors import (
    TradeCompletionDurabilityConflict,
    TradeCompletionDurabilityRejected,
    TradeCompletionDurabilityUnavailable,
)
from swingtrade.lane4a.lifecycle import transition_approval, transition_broker
from swingtrade.lane4a.store import _audit, load_request
from swingtrade.lane4a.types import ApprovalState, BrokerExecutionState

MAX_LEASE_SECONDS = 300
_EXECUTION_CLAIM_STATES = frozenset(
    {BrokerExecutionState.ADMITTED, BrokerExecutionState.CLAIMED}
)
_RECONCILE_ONLY_STATES = frozenset(
    {
        BrokerExecutionState.SUBMISSION_NOTED,
        BrokerExecutionState.UNKNOWN,
        BrokerExecutionState.ACKNOWLEDGED,
        BrokerExecutionState.PARTIAL_FILL,
        BrokerExecutionState.FILLED,
        BrokerExecutionState.PROTECTION_INTENDED,
        BrokerExecutionState.PROTECTION_ACCEPTED,
        BrokerExecutionState.CANCELLED,
        BrokerExecutionState.REJECTED,
        BrokerExecutionState.REPLACED,
        BrokerExecutionState.EXPIRED,
        BrokerExecutionState.TIME_EXIT,
        BrokerExecutionState.CONDITIONAL_EXIT,
        BrokerExecutionState.RECONCILED,
        BrokerExecutionState.FLATTENED,
        BrokerExecutionState.TERMINAL,
    }
)


@dataclass(frozen=True)
class HandoffClaim:
    handoff_id: str
    intent_id: str
    client_order_id: str
    lease_owner: str
    claim_generation: int
    broker_state: str
    consumed: bool
    admission_digest: str
    approval_request_id: str
    authorizes_submission: bool


def claim_handoff(
    connection: Connection,
    handoff_id: str,
    *,
    lease_owner: str,
    now: datetime,
    lease_seconds: int = 30,
) -> HandoffClaim:
    _require_transaction(connection)
    _require_lease_seconds(lease_seconds)
    if lease_owner.strip() == "":
        raise TradeCompletionDurabilityRejected("LEASE_OWNER_REJECTED")
    row = _lock_handoff(connection, handoff_id)
    binding = _require_live_binding(connection, row, now)
    if row["consumed"]:
        raise TradeCompletionDurabilityRejected("HANDOFF_ALREADY_CONSUMED")
    current = BrokerExecutionState(str(row["broker_state"]))
    if current in _RECONCILE_ONLY_STATES:
        raise TradeCompletionDurabilityRejected("RECONCILIATION_ONLY")
    if current not in _EXECUTION_CLAIM_STATES:
        raise TradeCompletionDurabilityRejected("CLAIM_STATE_REJECTED")
    expires = row["lease_expires_at"]
    owner = row["lease_owner"]
    generation = int(str(row["claim_generation"]))
    if current is BrokerExecutionState.CLAIMED:
        if owner == lease_owner and isinstance(expires, datetime) and expires > now:
            return _claim_from_row(row, current.value, binding)
        if isinstance(expires, datetime) and expires > now and owner not in {None, lease_owner}:
            raise TradeCompletionDurabilityConflict("HANDOFF_LEASE_HELD")
        if owner == lease_owner and isinstance(expires, datetime) and expires <= now:
            pass
    elif current is BrokerExecutionState.ADMITTED:
        if owner not in {None, lease_owner} and isinstance(expires, datetime) and expires > now:
            raise TradeCompletionDurabilityConflict("HANDOFF_LEASE_HELD")
    generation += 1
    lease_until = now + timedelta(seconds=lease_seconds)
    next_state = current
    if current is BrokerExecutionState.ADMITTED:
        next_state = transition_broker(
            current, BrokerExecutionState.CLAIMED, reason="execution claim"
        )
    try:
        connection.execute(
            text(
                "UPDATE lane4a_execution_handoffs SET lease_owner = :owner, "
                "lease_expires_at = :expires, claim_generation = :generation, "
                "broker_state = :broker WHERE handoff_id = :id"
            ),
            {
                "owner": lease_owner,
                "expires": lease_until,
                "generation": generation,
                "broker": next_state.value,
                "id": handoff_id,
            },
        )
    except SQLAlchemyError:
        raise TradeCompletionDurabilityUnavailable() from None
    _audit(
        connection,
        "execution_handoff",
        handoff_id,
        "CLAIMED",
        {"owner": lease_owner, "generation": generation},
    )
    claimed = _lock_handoff(connection, handoff_id)
    return _claim_from_row(claimed, next_state.value, binding)


def claim_reconciliation(
    connection: Connection,
    handoff_id: str,
    *,
    lease_owner: str,
    now: datetime,
    lease_seconds: int = 30,
) -> HandoffClaim:
    """Take exclusive accounting ownership after pre-dispatch. Does not resubmit."""

    _require_transaction(connection)
    _require_lease_seconds(lease_seconds)
    if lease_owner.strip() == "":
        raise TradeCompletionDurabilityRejected("LEASE_OWNER_REJECTED")
    row = _lock_handoff(connection, handoff_id)
    binding = _require_live_binding(connection, row, now)
    _require_stored_account_binding(connection, row)
    current = BrokerExecutionState(str(row["broker_state"]))
    if current not in _RECONCILE_ONLY_STATES:
        raise TradeCompletionDurabilityRejected("RECONCILIATION_CLAIM_REJECTED")
    expires = row["lease_expires_at"]
    owner = row["lease_owner"]
    generation = int(str(row["claim_generation"]))
    if owner == lease_owner and isinstance(expires, datetime) and expires > now:
        return _claim_from_row(row, current.value, binding)
    if isinstance(expires, datetime) and expires > now and owner not in {None, lease_owner}:
        raise TradeCompletionDurabilityConflict("HANDOFF_LEASE_HELD")
    generation += 1
    lease_until = now + timedelta(seconds=lease_seconds)
    try:
        connection.execute(
            text(
                "UPDATE lane4a_execution_handoffs SET lease_owner = :owner, "
                "lease_expires_at = :expires, claim_generation = :generation "
                "WHERE handoff_id = :id"
            ),
            {
                "owner": lease_owner,
                "expires": lease_until,
                "generation": generation,
                "id": handoff_id,
            },
        )
    except SQLAlchemyError:
        raise TradeCompletionDurabilityUnavailable() from None
    _audit(
        connection,
        "execution_handoff",
        handoff_id,
        "RECONCILIATION_CLAIMED",
        {"generation": generation, "may_resubmit": False},
    )
    claimed = _lock_handoff(connection, handoff_id)
    return _claim_from_row(claimed, current.value, binding)


def note_submission(
    connection: Connection,
    handoff_id: str,
    *,
    lease_owner: str,
    claim_generation: int,
    now: datetime,
) -> HandoffClaim:
    row, binding = _require_execution_lease(
        connection,
        handoff_id,
        lease_owner=lease_owner,
        claim_generation=claim_generation,
        now=now,
        allowed={BrokerExecutionState.CLAIMED},
    )
    transition_broker(
        BrokerExecutionState.CLAIMED,
        BrokerExecutionState.SUBMISSION_NOTED,
        reason="submission marker",
    )
    _set_broker(connection, handoff_id, BrokerExecutionState.SUBMISSION_NOTED)
    connection.execute(
        text(
            "UPDATE lane4a_approval_requests SET broker_state = :broker "
            "WHERE approval_request_id = :request_id"
        ),
        {"broker": BrokerExecutionState.SUBMISSION_NOTED.value, "request_id": binding},
    )
    _audit(connection, "execution_handoff", handoff_id, "SUBMISSION_NOTED", {})
    noted = _lock_handoff(connection, handoff_id)
    return _claim_from_row(noted, BrokerExecutionState.SUBMISSION_NOTED.value, binding)


def record_unknown_broker_outcome(
    connection: Connection,
    handoff_id: str,
    *,
    lease_owner: str,
    claim_generation: int,
    now: datetime,
) -> HandoffClaim:
    """Preserve UNKNOWN. Do not authorize a second submission."""

    row, binding = _require_execution_lease(
        connection,
        handoff_id,
        lease_owner=lease_owner,
        claim_generation=claim_generation,
        now=now,
        allowed={
            BrokerExecutionState.CLAIMED,
            BrokerExecutionState.SUBMISSION_NOTED,
            BrokerExecutionState.UNKNOWN,
        },
        allow_expired=True,
    )
    current = BrokerExecutionState(str(row["broker_state"]))
    if current is BrokerExecutionState.UNKNOWN:
        return _claim_from_row(row, current.value, binding)
    if current is BrokerExecutionState.CLAIMED:
        transition_broker(
            current, BrokerExecutionState.SUBMISSION_NOTED, reason="uncertain after claim"
        )
        current = BrokerExecutionState.SUBMISSION_NOTED
    transition_broker(current, BrokerExecutionState.UNKNOWN, reason="unknown acknowledgement")
    _set_broker(connection, handoff_id, BrokerExecutionState.UNKNOWN)
    _audit(connection, "execution_handoff", handoff_id, "UNKNOWN", {})
    noted = _lock_handoff(connection, handoff_id)
    return _claim_from_row(noted, BrokerExecutionState.UNKNOWN.value, binding)


def consume_handoff(
    connection: Connection,
    handoff_id: str,
    *,
    lease_owner: str,
    claim_generation: int,
    now: datetime,
    approval_request_id: str | None = None,
) -> HandoffClaim:
    row, binding = _require_execution_lease(
        connection,
        handoff_id,
        lease_owner=lease_owner,
        claim_generation=claim_generation,
        now=now,
        allowed={
            BrokerExecutionState.SUBMISSION_NOTED,
            BrokerExecutionState.UNKNOWN,
            BrokerExecutionState.ACKNOWLEDGED,
            BrokerExecutionState.PARTIAL_FILL,
            BrokerExecutionState.FILLED,
        },
        allow_expired=True,
    )
    if approval_request_id is not None and approval_request_id != binding:
        raise TradeCompletionDurabilityRejected("HANDOFF_REQUEST_MISMATCH")
    if str(row["broker_state"]) == BrokerExecutionState.UNKNOWN.value:
        raise TradeCompletionDurabilityRejected("UNKNOWN_REQUIRES_RECONCILIATION")
    if row["consumed"]:
        return _claim_from_row(row, str(row["broker_state"]), binding)
    try:
        connection.execute(
            text(
                "UPDATE lane4a_execution_handoffs SET consumed = TRUE "
                "WHERE handoff_id = :id AND consumed = FALSE"
            ),
            {"id": handoff_id},
        )
    except SQLAlchemyError:
        raise TradeCompletionDurabilityUnavailable() from None
    current = load_request(connection, binding)
    if current is None:
        raise TradeCompletionDurabilityRejected("REQUEST_ABSENT")
    if current.approval_state is ApprovalState.HANDOFF_ADMITTED:
        approval = transition_approval(
            current.approval_state, ApprovalState.HANDOFF_CONSUMED, reason="consumed"
        )
        connection.execute(
            text(
                "UPDATE lane4a_approval_requests SET approval_state = :approval "
                "WHERE approval_request_id = :request_id"
            ),
            {"approval": approval.value, "request_id": binding},
        )
    _audit(connection, "execution_handoff", handoff_id, "HANDOFF_CONSUMED", {})
    claimed = _lock_handoff(connection, handoff_id)
    return _claim_from_row(claimed, str(claimed["broker_state"]), binding)


def recover_handoff(connection: Connection, handoff_id: str) -> dict[str, object]:
    row = _lock_handoff(connection, handoff_id)
    binding = _require_identity_binding(connection, row)
    lifecycle = recover_paper_lifecycle(
        connection, str(row["intent_id"]), str(row["admission_digest"])
    )
    return {
        "handoff_id": handoff_id,
        "intent_id": row["intent_id"],
        "client_order_id": row["client_order_id"],
        "approval_request_id": binding,
        "consumed": row["consumed"],
        "broker_state": row["broker_state"],
        "lease_owner": row["lease_owner"],
        "claim_generation": int(str(row["claim_generation"])),
        "paper_outcome": lifecycle.outcome,
        "restart_class": lifecycle.restart_class,
        "authorizes_submission": False,
        "may_resubmit": False,
        "account_namespace": row.get("account_namespace"),
        "account_binding": row.get("account_binding"),
        "campaign_binding": row.get("campaign_binding"),
        "receipt_digest": row.get("receipt_digest"),
        "economics_digest": row.get("economics_digest"),
        "max_notional": row.get("max_notional"),
        "authorization_ref": row.get("authorization_ref"),
        "broker_idempotency_identity": row.get("broker_idempotency_identity"),
        "last_broker_outcome": row.get("last_broker_outcome"),
        "reconciliation_only": str(row["broker_state"])
        in {state.value for state in _RECONCILE_ONLY_STATES},
    }


def _require_execution_lease(
    connection: Connection,
    handoff_id: str,
    *,
    lease_owner: str,
    claim_generation: int,
    now: datetime,
    allowed: set[BrokerExecutionState],
    allow_expired: bool = False,
) -> tuple[dict[str, object], str]:
    row = _lock_handoff(connection, handoff_id)
    binding = _require_live_binding(connection, row, now)
    if row["lease_owner"] != lease_owner:
        raise TradeCompletionDurabilityConflict("HANDOFF_LEASE_HELD")
    if int(str(row["claim_generation"])) != claim_generation:
        raise TradeCompletionDurabilityConflict("STALE_CLAIM_GENERATION")
    expires = row["lease_expires_at"]
    if not allow_expired:
        if not isinstance(expires, datetime) or expires <= now:
            raise TradeCompletionDurabilityRejected("LEASE_EXPIRED")
    current = BrokerExecutionState(str(row["broker_state"]))
    if current not in allowed:
        raise TradeCompletionDurabilityRejected("ILLEGAL_TRANSITION")
    return row, binding


def _require_stored_account_binding(
    connection: Connection, row: dict[str, object]
) -> None:
    if not row.get("account_binding") or not row.get("account_namespace"):
        raise TradeCompletionDurabilityRejected("ACCOUNT_BINDING_ABSENT")
    if not row.get("campaign_binding"):
        raise TradeCompletionDurabilityRejected("CAMPAIGN_BINDING_MISMATCH")
    intent = connection.execute(
        text("SELECT canonical_intent FROM order_intents WHERE intent_id = :id"),
        {"id": row["intent_id"]},
    ).mappings().first()
    if intent is None:
        raise TradeCompletionDurabilityRejected("INTENT_BINDING_MISMATCH")
    payload = intent["canonical_intent"]
    if isinstance(payload, str):
        payload = json.loads(payload)
    if payload.get("account_binding") != str(row["account_binding"]):
        raise TradeCompletionDurabilityRejected("ACCOUNT_BINDING_MISMATCH")
    if payload.get("account_namespace") != str(row["account_namespace"]):
        raise TradeCompletionDurabilityRejected("ACCOUNT_BINDING_MISMATCH")
    if payload.get("campaign_binding") != str(row["campaign_binding"]):
        raise TradeCompletionDurabilityRejected("CAMPAIGN_BINDING_MISMATCH")
    if payload.get("campaign_id") != str(row["campaign_id"]):
        raise TradeCompletionDurabilityRejected("CAMPAIGN_BINDING_MISMATCH")


def _require_identity_binding(connection: Connection, row: dict[str, object]) -> str:
    binding = _binding_for_handoff(connection, row)
    current = load_request(connection, binding)
    if current is None:
        raise TradeCompletionDurabilityRejected("REQUEST_ABSENT")
    if current.approval_receipt_id != str(row["approval_receipt_id"]):
        raise TradeCompletionDurabilityRejected("RECEIPT_BINDING_MISMATCH")
    if current.current_economics_digest != str(row["economics_digest"]):
        raise TradeCompletionDurabilityRejected("ECONOMICS_DIGEST_MISMATCH")
    if current.campaign_id != str(row["campaign_id"]):
        raise TradeCompletionDurabilityRejected("CAMPAIGN_BINDING_MISMATCH")
    if current.source_instruction_id.strip() == "":
        raise TradeCompletionDurabilityRejected("SOURCE_IDENTITY_ABSENT")
    return binding


def _require_live_binding(
    connection: Connection, row: dict[str, object], now: datetime
) -> str:
    binding = _require_identity_binding(connection, row)
    current = load_request(connection, binding)
    if current is None:
        raise TradeCompletionDurabilityRejected("REQUEST_ABSENT")
    if current.revoked or current.approval_state is ApprovalState.APPROVAL_REVOKED:
        raise TradeCompletionDurabilityRejected("APPROVAL_REVOKED")
    if current.approval_state is ApprovalState.APPROVAL_EXPIRED or now >= current.expires_at:
        raise TradeCompletionDurabilityRejected("APPROVAL_EXPIRED")
    return binding


def _binding_for_handoff(connection: Connection, row: dict[str, object]) -> str:
    receipt = connection.execute(
        text(
            "SELECT approval_request_id, economics_digest, completion_revision "
            "FROM lane4a_approval_receipts WHERE approval_receipt_id = :receipt"
        ),
        {"receipt": row["approval_receipt_id"]},
    ).mappings().first()
    if receipt is None:
        raise TradeCompletionDurabilityRejected("APPROVAL_RECEIPT_ABSENT")
    if str(receipt["economics_digest"]) != str(row["economics_digest"]):
        raise TradeCompletionDurabilityRejected("ECONOMICS_DIGEST_MISMATCH")
    intent = connection.execute(
        text("SELECT intent_id FROM order_intents WHERE intent_id = :intent_id"),
        {"intent_id": row["intent_id"]},
    ).mappings().first()
    if intent is None:
        raise TradeCompletionDurabilityRejected("INTENT_BINDING_MISMATCH")
    return str(receipt["approval_request_id"])


def _require_lease_seconds(lease_seconds: int) -> None:
    if type(lease_seconds) is not int or lease_seconds < 1 or lease_seconds > MAX_LEASE_SECONDS:
        raise TradeCompletionDurabilityRejected("LEASE_DURATION_REJECTED")


def _lock_handoff(connection: Connection, handoff_id: str) -> dict[str, object]:
    _require_transaction(connection)
    try:
        row = connection.execute(
            text("SELECT * FROM lane4a_execution_handoffs WHERE handoff_id = :id FOR UPDATE"),
            {"id": handoff_id},
        ).mappings().first()
    except SQLAlchemyError:
        raise TradeCompletionDurabilityUnavailable() from None
    if row is None:
        raise TradeCompletionDurabilityRejected("HANDOFF_ABSENT")
    return dict(row)


def _set_broker(connection: Connection, handoff_id: str, state: BrokerExecutionState) -> None:
    connection.execute(
        text("UPDATE lane4a_execution_handoffs SET broker_state = :broker WHERE handoff_id = :id"),
        {"broker": state.value, "id": handoff_id},
    )


def _claim_from_row(
    row: dict[str, object], broker_state: str, approval_request_id: str
) -> HandoffClaim:
    return HandoffClaim(
        handoff_id=str(row["handoff_id"]),
        intent_id=str(row["intent_id"]),
        client_order_id=str(row["client_order_id"]),
        lease_owner=str(row["lease_owner"] or ""),
        claim_generation=int(str(row["claim_generation"])),
        broker_state=broker_state,
        consumed=bool(row["consumed"]),
        admission_digest=str(row["admission_digest"]),
        approval_request_id=approval_request_id,
        authorizes_submission=False,
    )


def _require_transaction(connection: Connection) -> None:
    in_transaction = getattr(connection, "in_transaction", None)
    if not callable(in_transaction) or not in_transaction():
        raise TradeCompletionDurabilityRejected("TRANSACTION_REQUIRED")
