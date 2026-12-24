"""Lane 2A outbox claim, consumption, and UNKNOWN preservation."""

from __future__ import annotations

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


def claim_handoff(
    connection: Connection,
    handoff_id: str,
    *,
    lease_owner: str,
    now: datetime,
    lease_seconds: int = 30,
) -> HandoffClaim:
    _require_transaction(connection)
    row = _lock_handoff(connection, handoff_id)
    if row["consumed"]:
        raise TradeCompletionDurabilityRejected("HANDOFF_ALREADY_CONSUMED")
    expires = row["lease_expires_at"]
    owner = row["lease_owner"]
    if (
        owner not in {None, lease_owner}
        and isinstance(expires, datetime)
        and expires > now
    ):
        raise TradeCompletionDurabilityConflict("HANDOFF_LEASE_HELD")
    generation = int(str(row["claim_generation"])) + 1
    lease_until = now + timedelta(seconds=lease_seconds)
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
                "broker": BrokerExecutionState.CLAIMED.value,
                "id": handoff_id,
            },
        )
    except SQLAlchemyError:
        raise TradeCompletionDurabilityUnavailable() from None
    _audit(connection, "execution_handoff", handoff_id, "CLAIMED", {"owner": lease_owner})
    return HandoffClaim(
        handoff_id=handoff_id,
        intent_id=str(row["intent_id"]),
        client_order_id=str(row["client_order_id"]),
        lease_owner=lease_owner,
        claim_generation=generation,
        broker_state=BrokerExecutionState.CLAIMED.value,
        consumed=False,
        admission_digest=str(row["admission_digest"]),
    )


def note_submission(
    connection: Connection, handoff_id: str, *, lease_owner: str
) -> HandoffClaim:
    row = _require_lease(connection, handoff_id, lease_owner)
    _set_broker(connection, handoff_id, BrokerExecutionState.SUBMISSION_NOTED)
    _audit(connection, "execution_handoff", handoff_id, "SUBMISSION_NOTED", {})
    return _claim_from_row(row, BrokerExecutionState.SUBMISSION_NOTED.value)


def record_unknown_broker_outcome(
    connection: Connection, handoff_id: str, *, lease_owner: str
) -> HandoffClaim:
    """Preserve UNKNOWN. Do not authorize a second submission."""

    row = _require_lease(connection, handoff_id, lease_owner)
    current = BrokerExecutionState(str(row["broker_state"]))
    if current is BrokerExecutionState.UNKNOWN:
        return _claim_from_row(row, current.value)
    transition_broker(current, BrokerExecutionState.UNKNOWN, reason="unknown acknowledgement")
    _set_broker(connection, handoff_id, BrokerExecutionState.UNKNOWN)
    _audit(connection, "execution_handoff", handoff_id, "UNKNOWN", {})
    return _claim_from_row(row, BrokerExecutionState.UNKNOWN.value)


def consume_handoff(
    connection: Connection,
    handoff_id: str,
    *,
    lease_owner: str,
    approval_request_id: str,
) -> HandoffClaim:
    row = _require_lease(connection, handoff_id, lease_owner)
    if row["consumed"]:
        return _claim_from_row(row, str(row["broker_state"]))
    if str(row["broker_state"]) == BrokerExecutionState.UNKNOWN.value:
        raise TradeCompletionDurabilityRejected("UNKNOWN_REQUIRES_RECONCILIATION")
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
    current = load_request(connection, approval_request_id)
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
            {"approval": approval.value, "request_id": approval_request_id},
        )
    _audit(connection, "execution_handoff", handoff_id, "HANDOFF_CONSUMED", {})
    claimed = _lock_handoff(connection, handoff_id)
    return _claim_from_row(claimed, str(claimed["broker_state"]))


def recover_handoff(connection: Connection, handoff_id: str) -> dict[str, object]:
    row = _lock_handoff(connection, handoff_id)
    lifecycle = recover_paper_lifecycle(
        connection, str(row["intent_id"]), str(row["admission_digest"])
    )
    return {
        "handoff_id": handoff_id,
        "intent_id": row["intent_id"],
        "consumed": row["consumed"],
        "broker_state": row["broker_state"],
        "lease_owner": row["lease_owner"],
        "paper_outcome": lifecycle.outcome,
        "restart_class": lifecycle.restart_class,
        "authorizes_submission": False,
        "may_resubmit": False,
    }


def _require_lease(connection: Connection, handoff_id: str, lease_owner: str) -> dict[str, object]:
    row = _lock_handoff(connection, handoff_id)
    if row["lease_owner"] != lease_owner:
        raise TradeCompletionDurabilityConflict("HANDOFF_LEASE_HELD")
    return row


def _lock_handoff(connection: Connection, handoff_id: str) -> dict[str, object]:
    _require_transaction(connection)
    try:
        row = connection.execute(
            text(
                "SELECT * FROM lane4a_execution_handoffs WHERE handoff_id = :id FOR UPDATE"
            ),
            {"id": handoff_id},
        ).mappings().first()
    except SQLAlchemyError:
        raise TradeCompletionDurabilityUnavailable() from None
    if row is None:
        raise TradeCompletionDurabilityRejected("HANDOFF_ABSENT")
    return dict(row)


def _set_broker(connection: Connection, handoff_id: str, state: BrokerExecutionState) -> None:
    connection.execute(
        text(
            "UPDATE lane4a_execution_handoffs SET broker_state = :broker WHERE handoff_id = :id"
        ),
        {"broker": state.value, "id": handoff_id},
    )


def _claim_from_row(row: dict[str, object], broker_state: str) -> HandoffClaim:
    return HandoffClaim(
        handoff_id=str(row["handoff_id"]),
        intent_id=str(row["intent_id"]),
        client_order_id=str(row["client_order_id"]),
        lease_owner=str(row["lease_owner"] or ""),
        claim_generation=int(str(row["claim_generation"])),
        broker_state=broker_state,
        consumed=bool(row["consumed"]),
        admission_digest=str(row["admission_digest"]),
    )


def _require_transaction(connection: Connection) -> None:
    in_transaction = getattr(connection, "in_transaction", None)
    if not callable(in_transaction) or not in_transaction():
        raise TradeCompletionDurabilityRejected("TRANSACTION_REQUIRED")
