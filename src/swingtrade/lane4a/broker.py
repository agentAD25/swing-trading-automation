"""Broker-derived lifecycle persistence. Intended protection is not acceptance."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.engine import Connection

from swingtrade.execution_ledger_paper import record_paper_outcome
from swingtrade.lane4a.digest import canonical_token
from swingtrade.lane4a.errors import (
    TradeCompletionDurabilityConflict,
    TradeCompletionDurabilityRejected,
)
from swingtrade.lane4a.handoff import _lock_handoff, _require_identity_binding
from swingtrade.lane4a.lifecycle import transition_broker
from swingtrade.lane4a.store import _audit
from swingtrade.lane4a.types import BrokerExecutionState, ProtectionStatus

_OBSERVABLE = frozenset(
    {
        BrokerExecutionState.SUBMISSION_NOTED,
        BrokerExecutionState.UNKNOWN,
        BrokerExecutionState.ACKNOWLEDGED,
        BrokerExecutionState.PARTIAL_FILL,
        BrokerExecutionState.FILLED,
        BrokerExecutionState.PROTECTION_INTENDED,
        BrokerExecutionState.PROTECTION_ACCEPTED,
        BrokerExecutionState.REJECTED,
        BrokerExecutionState.CANCELLED,
        BrokerExecutionState.EXPIRED,
    }
)


def record_broker_observation(
    connection: Connection,
    handoff_id: str,
    *,
    event_id: str,
    broker_status: str,
    broker_order_id: str,
    fill_quantity: str,
    observed_at: str,
    outcome: str,
    lease_owner: str,
    claim_generation: int,
    now: datetime,
) -> None:
    row = _require_reconcile_lease(
        connection,
        handoff_id,
        lease_owner=lease_owner,
        claim_generation=claim_generation,
        now=now,
        allowed=_OBSERVABLE,
    )
    if outcome in {"ACKNOWLEDGED", "UNKNOWN", "FILL", "REJECTED"}:
        record_paper_outcome(
            connection,
            str(row["intent_id"]),
            outcome,
            event_id=event_id,
            fill_quantity=None
            if outcome != "FILL" or fill_quantity in {"", "0"}
            else Decimal(fill_quantity),
            broker_order_id=broker_order_id,
            broker_status=broker_status,
            observed_at=observed_at,
        )
    elif outcome not in {"EXPIRED", "CANCELLED"}:
        raise TradeCompletionDurabilityRejected("BROKER_OUTCOME_REJECTED")
    target = {
        "ACKNOWLEDGED": BrokerExecutionState.ACKNOWLEDGED,
        "UNKNOWN": BrokerExecutionState.UNKNOWN,
        "FILL": BrokerExecutionState.FILLED
        if fill_quantity not in {"", "0", "0.0"}
        and broker_status == "filled"
        else BrokerExecutionState.PARTIAL_FILL,
        "REJECTED": BrokerExecutionState.REJECTED,
        "EXPIRED": BrokerExecutionState.EXPIRED,
        "CANCELLED": BrokerExecutionState.CANCELLED,
    }.get(outcome)
    if target is None:
        raise TradeCompletionDurabilityRejected("BROKER_OUTCOME_REJECTED")
    current = BrokerExecutionState(str(row["broker_state"]))
    if current is BrokerExecutionState.CLAIMED:
        raise TradeCompletionDurabilityRejected("SUBMISSION_MARKER_REQUIRED")
    if current is not target:
        transition_broker(current, target, reason="broker observation")
    connection.execute(
        text(
            "UPDATE lane4a_execution_handoffs SET broker_state = :broker, "
            "last_broker_outcome = :outcome WHERE handoff_id = :id"
        ),
        {"broker": target.value, "outcome": outcome, "id": handoff_id},
    )
    connection.execute(
        text(
            "UPDATE lane4a_broker_orders SET broker_status = :status, "
            "broker_order_id = :broker_id, fill_quantity = :fill "
            "WHERE handoff_id = :handoff AND role = 'ENTRY'"
        ),
        {
            "status": broker_status,
            "broker_id": broker_order_id,
            "fill": fill_quantity or "0",
            "handoff": handoff_id,
        },
    )
    _audit(connection, "execution_handoff", handoff_id, outcome, {"status": broker_status})


def record_protection_acceptance(
    connection: Connection,
    handoff_id: str,
    *,
    role: str,
    broker_order_id: str,
    broker_status: str,
    lease_owner: str,
    claim_generation: int,
    now: datetime,
) -> None:
    """Mark protection accepted only from a broker-derived status."""

    if broker_status not in {"new", "accepted", "pending_new"}:
        raise TradeCompletionDurabilityRejected("PROTECTION_NOT_ACCEPTED")
    _require_reconcile_lease(
        connection,
        handoff_id,
        lease_owner=lease_owner,
        claim_generation=claim_generation,
        now=now,
        allowed={
            BrokerExecutionState.FILLED,
            BrokerExecutionState.PROTECTION_INTENDED,
            BrokerExecutionState.PROTECTION_ACCEPTED,
            BrokerExecutionState.PARTIAL_FILL,
        },
    )
    row = connection.execute(
        text(
            "SELECT broker_record_id, protection_status FROM lane4a_broker_orders "
            "WHERE handoff_id = :handoff AND role = :role"
        ),
        {"handoff": handoff_id, "role": role},
    ).mappings().first()
    if row is None:
        raise TradeCompletionDurabilityRejected("PROTECTION_INTENT_ABSENT")
    connection.execute(
        text(
            "UPDATE lane4a_broker_orders SET protection_status = :status, "
            "broker_order_id = :broker_id, broker_status = :broker_status "
            "WHERE broker_record_id = :id"
        ),
        {
            "status": ProtectionStatus.BROKER_ACCEPTED.value,
            "broker_id": broker_order_id,
            "broker_status": broker_status,
            "id": row["broker_record_id"],
        },
    )
    handoff = _lock_handoff(connection, handoff_id)
    current = BrokerExecutionState(str(handoff["broker_state"]))
    if current is BrokerExecutionState.FILLED:
        current = transition_broker(
            current, BrokerExecutionState.PROTECTION_INTENDED, reason="protection intended"
        )
    if current is BrokerExecutionState.PROTECTION_INTENDED:
        transition_broker(
            current, BrokerExecutionState.PROTECTION_ACCEPTED, reason="broker accepted protection"
        )
        connection.execute(
            text(
                "UPDATE lane4a_execution_handoffs SET broker_state = :broker "
                "WHERE handoff_id = :id"
            ),
            {"broker": BrokerExecutionState.PROTECTION_ACCEPTED.value, "id": handoff_id},
        )
    elif current is BrokerExecutionState.PROTECTION_ACCEPTED:
        connection.execute(
            text(
                "UPDATE lane4a_execution_handoffs SET broker_state = :broker "
                "WHERE handoff_id = :id"
            ),
            {"broker": BrokerExecutionState.PROTECTION_ACCEPTED.value, "id": handoff_id},
        )
    _audit(connection, "execution_handoff", handoff_id, "PROTECTION_ACCEPTED", {"role": role})


def protection_is_active(connection: Connection, handoff_id: str) -> bool:
    rows = connection.execute(
        text(
            "SELECT role, protection_status FROM lane4a_broker_orders "
            "WHERE handoff_id = :handoff AND role <> 'ENTRY'"
        ),
        {"handoff": handoff_id},
    ).mappings().all()
    if not rows:
        return False
    return all(row["protection_status"] == ProtectionStatus.BROKER_ACCEPTED.value for row in rows)


def record_time_exit_due(
    connection: Connection,
    handoff_id: str,
    *,
    recorded_at: datetime,
    lease_owner: str,
    claim_generation: int,
) -> None:
    row = _require_reconcile_lease(
        connection,
        handoff_id,
        lease_owner=lease_owner,
        claim_generation=claim_generation,
        now=recorded_at,
        allowed={
            BrokerExecutionState.FILLED,
            BrokerExecutionState.PROTECTION_INTENDED,
            BrokerExecutionState.PROTECTION_ACCEPTED,
            BrokerExecutionState.PARTIAL_FILL,
        },
    )
    current = BrokerExecutionState(str(row["broker_state"]))
    if current is BrokerExecutionState.TIME_EXIT:
        return
    target = BrokerExecutionState.TIME_EXIT
    if current is BrokerExecutionState.PARTIAL_FILL:
        connection.execute(
            text(
                "UPDATE lane4a_execution_handoffs SET broker_state = :broker "
                "WHERE handoff_id = :id"
            ),
            {"broker": BrokerExecutionState.FILLED.value, "id": handoff_id},
        )
        current = BrokerExecutionState.FILLED
    if current is BrokerExecutionState.PROTECTION_ACCEPTED:
        transition_broker(current, target, reason="time exit due")
    elif current is BrokerExecutionState.PROTECTION_INTENDED:
        transition_broker(
            BrokerExecutionState.FILLED, BrokerExecutionState.TIME_EXIT, reason="time exit"
        )
    else:
        transition_broker(current, target, reason="time exit due")
    connection.execute(
        text(
            "UPDATE lane4a_execution_handoffs SET broker_state = :broker "
            "WHERE handoff_id = :id"
        ),
        {"broker": target.value, "id": handoff_id},
    )
    _audit(
        connection,
        "execution_handoff",
        handoff_id,
        "TIME_EXIT",
        {"recorded_at": recorded_at.isoformat()},
    )


def reconcile_handoff(
    connection: Connection,
    handoff_id: str,
    *,
    outcome: str,
    recorded_at: datetime,
    lease_owner: str,
    claim_generation: int,
) -> str:
    _require_reconcile_lease(
        connection,
        handoff_id,
        lease_owner=lease_owner,
        claim_generation=claim_generation,
        now=recorded_at,
        allowed={
            BrokerExecutionState.UNKNOWN,
            BrokerExecutionState.ACKNOWLEDGED,
            BrokerExecutionState.PARTIAL_FILL,
            BrokerExecutionState.FILLED,
            BrokerExecutionState.PROTECTION_INTENDED,
            BrokerExecutionState.PROTECTION_ACCEPTED,
            BrokerExecutionState.CANCELLED,
            BrokerExecutionState.REJECTED,
            BrokerExecutionState.EXPIRED,
            BrokerExecutionState.TIME_EXIT,
            BrokerExecutionState.CONDITIONAL_EXIT,
            BrokerExecutionState.FLATTENED,
            BrokerExecutionState.RECONCILED,
        },
    )
    reconciliation_id = canonical_token("recon", handoff_id)
    existing = connection.execute(
        text(
            "SELECT reconciliation_id, outcome FROM lane4a_reconciliations "
            "WHERE handoff_id = :handoff"
        ),
        {"handoff": handoff_id},
    ).mappings().first()
    if existing is not None:
        return str(existing["reconciliation_id"])
    connection.execute(
        text(
            "INSERT INTO lane4a_reconciliations ("
            "reconciliation_id, handoff_id, outcome, recorded_at) "
            "VALUES (:id, :handoff, :outcome, :recorded_at)"
        ),
        {
            "id": reconciliation_id,
            "handoff": handoff_id,
            "outcome": outcome,
            "recorded_at": recorded_at,
        },
    )
    connection.execute(
        text(
            "UPDATE lane4a_execution_handoffs SET broker_state = :broker WHERE handoff_id = :id"
        ),
        {"broker": BrokerExecutionState.RECONCILED.value, "id": handoff_id},
    )
    _audit(connection, "execution_handoff", handoff_id, "RECONCILED", {"outcome": outcome})
    return reconciliation_id


def _require_reconcile_lease(
    connection: Connection,
    handoff_id: str,
    *,
    lease_owner: str,
    claim_generation: int,
    now: datetime,
    allowed: set[BrokerExecutionState] | frozenset[BrokerExecutionState],
) -> dict[str, object]:
    if now.tzinfo is None or now.tzinfo.utcoffset(now) is None:
        raise TradeCompletionDurabilityRejected("TIMEZONE_REQUIRED")
    row = _lock_handoff(connection, handoff_id)
    _require_identity_binding(connection, row)
    if row["lease_owner"] != lease_owner:
        raise TradeCompletionDurabilityConflict("HANDOFF_LEASE_HELD")
    if int(str(row["claim_generation"])) != claim_generation:
        raise TradeCompletionDurabilityConflict("STALE_CLAIM_GENERATION")
    current = BrokerExecutionState(str(row["broker_state"]))
    if current not in allowed:
        raise TradeCompletionDurabilityRejected("ILLEGAL_TRANSITION")
    return row
