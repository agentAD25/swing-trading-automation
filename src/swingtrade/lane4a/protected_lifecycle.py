"""Durable protected-lifecycle reconstruction from committed records.

This module does not submit orders, authorize submission, or restore a
private in-memory cache. Intended protection is not broker-accepted
protection. Broker-accepted protection is not active protection until
activation is confirmed from committed evidence.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Connection

from swingtrade.execution_ledger import LedgerConflict, LedgerRejected, LedgerUnavailable
from swingtrade.execution_ledger_paper_economics import (
    CONTRACT_VERSION as EXECUTION_ECONOMICS_CONTRACT,
)
from swingtrade.execution_ledger_paper_economics import (
    recover_terminal_economics,
)
from swingtrade.lane4a.accounting import read_position
from swingtrade.lane4a.digest import canonical_token
from swingtrade.lane4a.errors import (
    TradeCompletionDurabilityRejected,
    TradeCompletionDurabilityUnavailable,
)
from swingtrade.lane4a.handoff import (
    _RECONCILE_ONLY_STATES,
    _lock_handoff,
    _require_identity_binding,
)
from swingtrade.lane4a.store import _audit, load_request
from swingtrade.lane4a.types import AUTHORIZES_SUBMISSION, BrokerExecutionState, ProtectionStatus
from swingtrade.persistence import canonical_decimal

_EVENT_KINDS = frozenset(
    {
        "PARENT_BOUND",
        "CHILD_BOUND",
        "BROKER_ACCEPTED",
        "ACTIVATED",
        "MISSING",
        "REJECTED",
        "GAP",
        "SIBLING_CANCELLED",
        "CANCEL_UNCERTAIN",
        "POSITION_FLAT",
        "UNKNOWN",
        "FROZEN",
    }
)


@dataclass(frozen=True)
class ProtectedLifecycleView:
    handoff_id: str
    approval_receipt_id: str
    economics_digest: str
    receipt_digest: str | None
    protection_model: str
    order_class: str
    parent_client_order_id: str
    parent_broker_order_id: str | None
    protection_state: str
    intended_protection: bool
    broker_accepted_protection: bool
    active_protection: bool
    position_flat_confirmed: bool
    cancellation_uncertain: bool
    stop_loss_price: str | None
    take_profit_targets: tuple[dict[str, Any], ...]
    authorization_ref: str | None
    max_notional: str | None
    broker_idempotency_identity: str | None
    account_binding: str
    campaign_id: str
    children: tuple[dict[str, Any], ...]
    reservations: tuple[dict[str, Any], ...]
    native_oco: tuple[dict[str, Any], ...]
    events: tuple[dict[str, Any], ...]
    fill_economics: dict[str, Any]
    execution_frozen: bool
    authorizes_submission: bool
    operationally_executable: bool


def reconstruct_protected_lifecycle(
    connection: Connection, handoff_id: str
) -> ProtectedLifecycleView:
    """Rebuild the protected lifecycle from committed PostgreSQL records."""

    handoff = _lock_handoff(connection, handoff_id)
    _require_identity_binding(connection, handoff)
    lifecycle = connection.execute(
        text("SELECT * FROM lane4a_protected_lifecycles WHERE handoff_id = :id"),
        {"id": handoff_id},
    ).mappings().first()
    if lifecycle is None:
        raise TradeCompletionDurabilityRejected("PROTECTED_LIFECYCLE_ABSENT")
    closing = connection.execute(
        text("SELECT * FROM lane4a_closing_economics WHERE handoff_id = :id"),
        {"id": handoff_id},
    ).mappings().first()
    children = connection.execute(
        text(
            "SELECT role, broker_order_id, broker_status, protection_status, fill_quantity "
            "FROM lane4a_broker_orders WHERE handoff_id = :id AND role <> 'ENTRY' "
            "ORDER BY role"
        ),
        {"id": handoff_id},
    ).mappings().all()
    reservations = connection.execute(
        text(
            "SELECT reservation_id, exit_kind, quantity, state, coverage_group, "
            "client_order_id, broker_order_id FROM lane4a_exit_reservations "
            "WHERE handoff_id = :id ORDER BY reservation_id"
        ),
        {"id": handoff_id},
    ).mappings().all()
    native = connection.execute(
        text("SELECT * FROM lane4a_native_oco_evidence WHERE handoff_id = :id"),
        {"id": handoff_id},
    ).mappings().all()
    events = connection.execute(
        text(
            "SELECT event_id, kind, payload, recorded_at FROM lane4a_protection_events "
            "WHERE handoff_id = :id ORDER BY recorded_at, event_id"
        ),
        {"id": handoff_id},
    ).mappings().all()
    economics = read_fill_economics(connection, handoff_id)
    accepted = bool(children) and all(
        row["protection_status"] == ProtectionStatus.BROKER_ACCEPTED.value for row in children
    )
    targets: tuple[dict[str, Any], ...] = ()
    stop = None
    auth_ref = None
    if closing is not None:
        stop = None if closing["stop_loss_price"] is None else str(closing["stop_loss_price"])
        raw_targets = closing["take_profit_targets"]
        if isinstance(raw_targets, str):
            raw_targets = json.loads(raw_targets)
        targets = tuple(dict(item) for item in (raw_targets or []))
        auth_ref = str(closing["authorization_ref"])
    return ProtectedLifecycleView(
        handoff_id=handoff_id,
        approval_receipt_id=str(lifecycle["approval_receipt_id"]),
        economics_digest=str(lifecycle["economics_digest"]),
        receipt_digest=(
            None if handoff.get("receipt_digest") is None else str(handoff["receipt_digest"])
        ),
        protection_model=str(lifecycle["protection_model"]),
        order_class=str(lifecycle["order_class"]),
        parent_client_order_id=str(lifecycle["parent_client_order_id"]),
        parent_broker_order_id=(
            None
            if lifecycle["parent_broker_order_id"] is None
            else str(lifecycle["parent_broker_order_id"])
        ),
        protection_state=str(lifecycle["protection_state"]),
        intended_protection=True,
        broker_accepted_protection=accepted,
        active_protection=bool(lifecycle["activation_confirmed"]) and accepted,
        position_flat_confirmed=bool(lifecycle["position_flat_confirmed"]),
        cancellation_uncertain=bool(lifecycle["cancellation_uncertain"]),
        stop_loss_price=stop,
        take_profit_targets=targets,
        authorization_ref=auth_ref or (
            None if handoff.get("authorization_ref") is None else str(handoff["authorization_ref"])
        ),
        max_notional=None if handoff.get("max_notional") is None else str(handoff["max_notional"]),
        broker_idempotency_identity=(
            None
            if handoff.get("broker_idempotency_identity") is None
            else str(handoff["broker_idempotency_identity"])
        ),
        account_binding=str(handoff["account_binding"]),
        campaign_id=str(handoff["campaign_id"]),
        children=tuple(dict(row) for row in children),
        reservations=tuple(dict(row) for row in reservations),
        native_oco=tuple(dict(row) for row in native),
        events=tuple(dict(row) for row in events),
        fill_economics=economics,
        execution_frozen=bool(handoff.get("execution_frozen")),
        authorizes_submission=AUTHORIZES_SUBMISSION,
        operationally_executable=False,
    )


def bind_parent_broker_order(
    connection: Connection,
    handoff_id: str,
    *,
    broker_order_id: str,
    recorded_at: datetime,
) -> None:
    _require_lifecycle(connection, handoff_id)
    if broker_order_id.strip() == "":
        raise TradeCompletionDurabilityRejected("BROKER_IDENTITY_CONFLICT")
    connection.execute(
        text(
            "UPDATE lane4a_protected_lifecycles SET parent_broker_order_id = :broker "
            "WHERE handoff_id = :id"
        ),
        {"broker": broker_order_id, "id": handoff_id},
    )
    _record_event(
        connection,
        handoff_id,
        "PARENT_BOUND",
        {"broker_order_id": broker_order_id},
        recorded_at,
    )


def record_protection_event(
    connection: Connection,
    handoff_id: str,
    *,
    kind: str,
    payload: dict[str, Any],
    recorded_at: datetime,
) -> str:
    if kind not in _EVENT_KINDS:
        raise TradeCompletionDurabilityRejected("PROTECTION_EVENT_REJECTED")
    _require_lifecycle(connection, handoff_id)
    event_id = _record_event(connection, handoff_id, kind, payload, recorded_at)
    updates: dict[str, object] = {}
    if kind == "BROKER_ACCEPTED":
        updates["protection_state"] = "BROKER_ACCEPTED"
    elif kind == "ACTIVATED":
        updates["protection_state"] = "ACTIVE"
        updates["activation_confirmed"] = True
    elif kind in {"MISSING", "REJECTED"}:
        updates["protection_state"] = kind
    elif kind == "GAP":
        updates["protection_state"] = "GAP"
    elif kind == "CANCEL_UNCERTAIN":
        updates["cancellation_uncertain"] = True
        updates["protection_state"] = "CANCEL_UNCERTAIN"
    elif kind == "POSITION_FLAT":
        position = read_position(connection, handoff_id)
        if position.open_position != Decimal("0"):
            raise TradeCompletionDurabilityRejected("POSITION_NOT_FLAT")
        if (
            position.cumulative_entry_fills > 0
            and position.cumulative_exit_fills < position.cumulative_entry_fills
        ):
            raise TradeCompletionDurabilityRejected("POSITION_NOT_FLAT")
        updates["position_flat_confirmed"] = True
        updates["protection_state"] = "FLAT"
    elif kind == "UNKNOWN":
        updates["protection_state"] = "UNKNOWN"
    elif kind == "FROZEN":
        updates["protection_state"] = "FROZEN"
    if updates:
        assignments = ", ".join(f"{column} = :{column}" for column in updates)
        params = dict(updates)
        params["id"] = handoff_id
        connection.execute(
            text(f"UPDATE lane4a_protected_lifecycles SET {assignments} WHERE handoff_id = :id"),
            params,
        )
    return event_id


def read_fill_economics(connection: Connection, handoff_id: str) -> dict[str, Any]:
    rows = connection.execute(
        text(
            "SELECT role, incremental_qty, fill_price, fill_value, applied "
            "FROM lane4a_fill_events WHERE handoff_id = :id"
        ),
        {"id": handoff_id},
    ).mappings().all()
    entry_qty = Decimal("0")
    entry_value = Decimal("0")
    exit_qty = Decimal("0")
    exit_value = Decimal("0")
    missing_price = False
    applied_any = False
    for row in rows:
        if not row["applied"]:
            continue
        applied_any = True
        qty = Decimal(str(row["incremental_qty"]))
        if row["fill_price"] in {None, ""}:
            missing_price = True
            continue
        price = Decimal(str(row["fill_price"]))
        value = qty * price if row["fill_value"] in {None, ""} else Decimal(str(row["fill_value"]))
        if row["role"] == "ENTRY":
            entry_qty += qty
            entry_value += value
        elif row["role"] == "EXIT":
            exit_qty += qty
            exit_value += value
    entry_avg = None if entry_qty == 0 or missing_price else entry_value / entry_qty
    exit_avg = None if exit_qty == 0 or missing_price else exit_value / exit_qty
    pnl = None
    complete = applied_any and not missing_price and entry_avg is not None
    if complete and entry_avg is not None and exit_avg is not None and exit_qty > 0:
        pnl = (exit_avg - entry_avg) * exit_qty
    stored = {
        "entry_average_price": None if entry_avg is None else canonical_decimal(entry_avg),
        "exit_average_price": None if exit_avg is None else canonical_decimal(exit_avg),
        "realized_paper_pnl": None if pnl is None else canonical_decimal(pnl),
        "prices_complete": bool(complete and (exit_qty == 0 or exit_avg is not None)),
        "execution_economics_contract": EXECUTION_ECONOMICS_CONTRACT,
        "incremental_entry_quantity": canonical_decimal(entry_qty),
        "incremental_exit_quantity": canonical_decimal(exit_qty),
        "incremental_entry_value": None if entry_avg is None else canonical_decimal(entry_value),
        "incremental_exit_value": None if exit_avg is None else canonical_decimal(exit_value),
    }
    connection.execute(
        text(
            "INSERT INTO lane4a_fill_economics ("
            "handoff_id, entry_average_price, exit_average_price, realized_paper_pnl, "
            "prices_complete) VALUES (:id, :entry, :exit, :pnl, :complete) "
            "ON CONFLICT (handoff_id) DO UPDATE SET "
            "entry_average_price = EXCLUDED.entry_average_price, "
            "exit_average_price = EXCLUDED.exit_average_price, "
            "realized_paper_pnl = EXCLUDED.realized_paper_pnl, "
            "prices_complete = EXCLUDED.prices_complete"
        ),
        {
            "id": handoff_id,
            "entry": stored["entry_average_price"],
            "exit": stored["exit_average_price"],
            "pnl": stored["realized_paper_pnl"],
            "complete": stored["prices_complete"],
        },
    )
    return stored


def _require_lifecycle(connection: Connection, handoff_id: str) -> None:
    row = connection.execute(
        text("SELECT handoff_id FROM lane4a_protected_lifecycles WHERE handoff_id = :id"),
        {"id": handoff_id},
    ).mappings().first()
    if row is None:
        raise TradeCompletionDurabilityRejected("PROTECTED_LIFECYCLE_ABSENT")


def _record_event(
    connection: Connection,
    handoff_id: str,
    kind: str,
    payload: dict[str, Any],
    recorded_at: datetime,
) -> str:
    event_id = canonical_token("pevt", f"{handoff_id}|{kind}|{recorded_at.isoformat()}")
    existing = connection.execute(
        text("SELECT event_id FROM lane4a_protection_events WHERE event_id = :id"),
        {"id": event_id},
    ).mappings().first()
    if existing is None:
        connection.execute(
            text(
                "INSERT INTO lane4a_protection_events ("
                "event_id, handoff_id, kind, payload, recorded_at) VALUES ("
                ":id, :handoff, :kind, CAST(:payload AS JSONB), :recorded_at)"
            ),
            {
                "id": event_id,
                "handoff": handoff_id,
                "kind": kind,
                "payload": json.dumps(payload, sort_keys=True),
                "recorded_at": recorded_at,
            },
        )
        _audit(connection, "execution_handoff", handoff_id, kind, payload)
    return event_id


_ACTIVE_RESERVATION = frozenset({"RESERVED", "UNKNOWN", "REPLACE_PENDING"})
_EVIDENCE_KINDS = frozenset({"PRESENT", "MISSING"})


@dataclass(frozen=True)
class BrokerOrderAccountingView:
    broker_order_id: str
    client_order_id: str
    role: str
    reservation_id: str | None
    accepted_cumulative_qty: str
    claim_generation: int


@dataclass(frozen=True)
class FreshProcessLifecycleView:
    instruction_id: str
    approval_request_id: str
    approval_receipt_id: str
    receipt_digest: str | None
    completion_revision: int
    economics_digest: str
    handoff_id: str
    intent_id: str
    admission_digest: str
    account_binding: str
    campaign_id: str
    campaign_binding: str | None
    parent_client_order_id: str
    parent_broker_order_id: str | None
    broker_orders: tuple[BrokerOrderAccountingView, ...]
    children: tuple[dict[str, Any], ...]
    requested_entry_qty: str
    cumulative_entry_fills: str
    unfilled_entry_qty: str
    cumulative_exit_fills: str
    open_position: str
    outstanding_exit_reservations: str
    remaining_available_exit_qty: str
    reservations: tuple[dict[str, Any], ...]
    native_oco: tuple[dict[str, Any], ...]
    cancellation_uncertain: bool
    replacement_uncertain: bool
    protection_state: str
    broker_accepted_protection: bool
    active_protection: bool
    execution_frozen: bool
    discrepancy_reasons: tuple[str, ...]
    broker_state: str
    last_broker_outcome: str | None
    consumed: bool
    stored_lease_owner: str | None
    stored_claim_generation: int
    lease_expired: bool
    lease_restored: bool
    require_fresh_reconciliation_claim: bool
    reconciliation_only: bool
    broker_position_qty: str | None
    broker_position_evidence: str
    position_flat_confirmed: bool
    fill_economics: dict[str, Any]
    writer_terminal_economics: dict[str, Any] | None
    max_notional: str | None
    authorization_ref: str | None
    broker_idempotency_identity: str | None
    authorizes_submission: bool
    may_resubmit: bool
    operationally_executable: bool


def reconstruct_fresh_process_lifecycle(
    connection: Connection,
    handoff_id: str,
    *,
    now: datetime | None = None,
) -> FreshProcessLifecycleView:
    """Rebuild durable lifecycle facts from PostgreSQL. Does not restore a lease."""

    protected = reconstruct_protected_lifecycle(connection, handoff_id)
    handoff = _lock_handoff(connection, handoff_id)
    request_id = _require_identity_binding(connection, handoff)
    approval = load_request(connection, request_id)
    if approval is None:
        raise TradeCompletionDurabilityRejected("REQUEST_ABSENT")
    position = read_position(connection, handoff_id)
    orders = connection.execute(
        text(
            "SELECT broker_order_id, client_order_id, role, reservation_id, "
            "accepted_cumulative_qty, claim_generation "
            "FROM lane4a_broker_order_accounting WHERE handoff_id = :id "
            "ORDER BY role, broker_order_id"
        ),
        {"id": handoff_id},
    ).mappings().all()
    children = connection.execute(
        text(
            "SELECT role, broker_order_id, broker_status, protection_status, fill_quantity "
            "FROM lane4a_broker_orders WHERE handoff_id = :id ORDER BY role, broker_record_id"
        ),
        {"id": handoff_id},
    ).mappings().all()
    reservations = connection.execute(
        text(
            "SELECT reservation_id, exit_kind, quantity, state, coverage_group, "
            "client_order_id, broker_order_id, original_quantity, filled_quantity, "
            "replacement_reservation_id FROM lane4a_exit_reservations "
            "WHERE handoff_id = :id ORDER BY reservation_id"
        ),
        {"id": handoff_id},
    ).mappings().all()
    discrepancies = connection.execute(
        text(
            "SELECT kind FROM lane4a_accounting_discrepancies "
            "WHERE handoff_id = :id ORDER BY recorded_at, discrepancy_id"
        ),
        {"id": handoff_id},
    ).mappings().all()
    latest_position = connection.execute(
        text(
            "SELECT evidence_kind, broker_position_qty FROM "
            "lane4a_broker_position_observations WHERE handoff_id = :id "
            "ORDER BY observed_at DESC, observation_id DESC LIMIT 1"
        ),
        {"id": handoff_id},
    ).mappings().first()
    expires = handoff.get("lease_expires_at")
    lease_expired = True
    if now is not None and isinstance(expires, datetime):
        lease_expired = expires <= now
    elif handoff.get("lease_owner") in {None, ""}:
        lease_expired = True
    broker_state = str(handoff["broker_state"])
    reconciliation_only = BrokerExecutionState(broker_state) in _RECONCILE_ONLY_STATES
    replacement_uncertain = any(
        str(row["state"]) == "REPLACE_PENDING" or row.get("replacement_reservation_id")
        for row in reservations
    )
    writer = _writer_terminal_economics(connection, handoff)
    return FreshProcessLifecycleView(
        instruction_id=approval.source_instruction_id,
        approval_request_id=approval.approval_request_id,
        approval_receipt_id=protected.approval_receipt_id,
        receipt_digest=protected.receipt_digest,
        completion_revision=approval.completion_revision,
        economics_digest=protected.economics_digest,
        handoff_id=handoff_id,
        intent_id=str(handoff["intent_id"]),
        admission_digest=str(handoff["admission_digest"]),
        account_binding=protected.account_binding,
        campaign_id=protected.campaign_id,
        campaign_binding=(
            None if handoff.get("campaign_binding") is None else str(handoff["campaign_binding"])
        ),
        parent_client_order_id=protected.parent_client_order_id,
        parent_broker_order_id=protected.parent_broker_order_id,
        broker_orders=tuple(
            BrokerOrderAccountingView(
                broker_order_id=str(row["broker_order_id"]),
                client_order_id=str(row["client_order_id"]),
                role=str(row["role"]),
                reservation_id=(
                    None if row.get("reservation_id") in {None, ""} else str(row["reservation_id"])
                ),
                accepted_cumulative_qty=str(row["accepted_cumulative_qty"]),
                claim_generation=int(str(row["claim_generation"])),
            )
            for row in orders
        ),
        children=tuple(dict(row) for row in children),
        requested_entry_qty=canonical_decimal(position.requested_entry_qty),
        cumulative_entry_fills=canonical_decimal(position.cumulative_entry_fills),
        unfilled_entry_qty=canonical_decimal(position.unfilled_entry_qty),
        cumulative_exit_fills=canonical_decimal(position.cumulative_exit_fills),
        open_position=canonical_decimal(position.open_position),
        outstanding_exit_reservations=canonical_decimal(position.outstanding_exit_reservations),
        remaining_available_exit_qty=canonical_decimal(position.remaining_available_exit_qty),
        reservations=tuple(dict(row) for row in reservations),
        native_oco=protected.native_oco,
        cancellation_uncertain=protected.cancellation_uncertain,
        replacement_uncertain=replacement_uncertain,
        protection_state=protected.protection_state,
        broker_accepted_protection=protected.broker_accepted_protection,
        active_protection=protected.active_protection,
        execution_frozen=bool(handoff.get("execution_frozen")),
        discrepancy_reasons=tuple(str(row["kind"]) for row in discrepancies),
        broker_state=broker_state,
        last_broker_outcome=(
            None
            if handoff.get("last_broker_outcome") is None
            else str(handoff["last_broker_outcome"])
        ),
        consumed=bool(handoff.get("consumed")),
        stored_lease_owner=(
            None if handoff.get("lease_owner") in {None, ""} else str(handoff["lease_owner"])
        ),
        stored_claim_generation=int(str(handoff["claim_generation"])),
        lease_expired=lease_expired,
        lease_restored=False,
        require_fresh_reconciliation_claim=reconciliation_only or lease_expired,
        reconciliation_only=reconciliation_only,
        broker_position_qty=(
            None
            if latest_position is None or latest_position.get("broker_position_qty") is None
            else str(latest_position["broker_position_qty"])
        ),
        broker_position_evidence=(
            "ABSENT" if latest_position is None else str(latest_position["evidence_kind"])
        ),
        position_flat_confirmed=protected.position_flat_confirmed,
        fill_economics=protected.fill_economics,
        writer_terminal_economics=writer,
        max_notional=protected.max_notional,
        authorization_ref=protected.authorization_ref,
        broker_idempotency_identity=protected.broker_idempotency_identity,
        authorizes_submission=AUTHORIZES_SUBMISSION,
        may_resubmit=False,
        operationally_executable=False,
    )


def read_broker_order_accounting(
    connection: Connection, handoff_id: str
) -> tuple[BrokerOrderAccountingView, ...]:
    return reconstruct_fresh_process_lifecycle(connection, handoff_id).broker_orders


def record_broker_position_observation(
    connection: Connection,
    handoff_id: str,
    *,
    observation_id: str,
    account_binding: str,
    evidence_kind: str,
    broker_position_qty: str | None,
    observed_at: datetime,
) -> FreshProcessLifecycleView:
    """Persist terminal broker-position evidence and freeze on disagreement."""

    if evidence_kind not in _EVIDENCE_KINDS:
        raise TradeCompletionDurabilityRejected("BROKER_POSITION_EVIDENCE_REJECTED")
    if evidence_kind == "PRESENT" and (broker_position_qty is None or broker_position_qty == ""):
        raise TradeCompletionDurabilityRejected("BROKER_POSITION_EVIDENCE_REJECTED")
    if evidence_kind == "MISSING" and broker_position_qty not in {None, ""}:
        raise TradeCompletionDurabilityRejected("BROKER_POSITION_EVIDENCE_REJECTED")
    handoff = _lock_handoff(connection, handoff_id)
    _require_identity_binding(connection, handoff)
    if str(handoff.get("account_binding")) != account_binding:
        raise TradeCompletionDurabilityRejected("ACCOUNT_BINDING_MISMATCH")
    _require_lifecycle(connection, handoff_id)
    existing = connection.execute(
        text(
            "SELECT observation_id FROM lane4a_broker_position_observations "
            "WHERE observation_id = :id"
        ),
        {"id": observation_id},
    ).mappings().first()
    if existing is None:
        connection.execute(
            text(
                "INSERT INTO lane4a_broker_position_observations ("
                "observation_id, handoff_id, account_binding, evidence_kind, "
                "broker_position_qty, observed_at) VALUES ("
                ":id, :handoff, :account, :kind, :qty, :observed_at)"
            ),
            {
                "id": observation_id,
                "handoff": handoff_id,
                "account": account_binding,
                "kind": evidence_kind,
                "qty": broker_position_qty,
                "observed_at": observed_at,
            },
        )
    position = read_position(connection, handoff_id)
    if evidence_kind == "MISSING":
        _freeze_lifecycle(connection, handoff_id, "BROKER_POSITION_ABSENT", observed_at)
    else:
        broker_qty = Decimal(str(broker_position_qty))
        if (
            broker_qty == 0
            and position.cumulative_entry_fills > 0
            and position.cumulative_exit_fills < position.cumulative_entry_fills
        ):
            _freeze_lifecycle(connection, handoff_id, "MISSING_EXIT_EVIDENCE", observed_at)
        if broker_qty != position.open_position:
            _freeze_lifecycle(
                connection, handoff_id, "BROKER_LEDGER_DISAGREEMENT", observed_at
            )
    return reconstruct_fresh_process_lifecycle(connection, handoff_id, now=observed_at)


def confirm_terminal_agreement(
    connection: Connection, handoff_id: str, *, recorded_at: datetime
) -> FreshProcessLifecycleView:
    view = reconstruct_fresh_process_lifecycle(connection, handoff_id, now=recorded_at)
    if view.broker_position_evidence != "PRESENT" or view.broker_position_qty is None:
        raise TradeCompletionDurabilityRejected("BROKER_POSITION_ABSENT")
    if Decimal(view.broker_position_qty) != 0 or Decimal(view.open_position) != 0:
        raise TradeCompletionDurabilityRejected("POSITION_NOT_FLAT")
    if Decimal(view.cumulative_entry_fills) > 0 and Decimal(view.cumulative_exit_fills) < Decimal(
        view.cumulative_entry_fills
    ):
        raise TradeCompletionDurabilityRejected("MISSING_EXIT_EVIDENCE")
    unresolved = [
        row
        for row in view.reservations
        if str(row["state"]) in _ACTIVE_RESERVATION
    ]
    if unresolved:
        raise TradeCompletionDurabilityRejected("SIBLING_UNRESOLVED")
    record_protection_event(
        connection,
        handoff_id,
        kind="POSITION_FLAT",
        payload={"broker_position_qty": view.broker_position_qty},
        recorded_at=recorded_at,
    )
    return reconstruct_fresh_process_lifecycle(connection, handoff_id, now=recorded_at)


def _writer_terminal_economics(
    connection: Connection, handoff: dict[str, object]
) -> dict[str, Any] | None:
    try:
        recovered = recover_terminal_economics(
            connection, str(handoff["intent_id"]), str(handoff["admission_digest"])
        )
    except (LedgerConflict, LedgerRejected):
        return None
    except LedgerUnavailable:
        raise TradeCompletionDurabilityUnavailable() from None
    return {
        "contract": EXECUTION_ECONOMICS_CONTRACT,
        "intent_id": recovered.intent_id,
        "role": recovered.role,
        "cumulative_fill_quantity": recovered.cumulative_fill_quantity,
        "filled_avg_price": recovered.filled_avg_price,
        "broker_status": recovered.broker_status,
        "observation_count": recovered.observation_count,
        "conflict": recovered.conflict,
        "realized_pnl": recovered.realized_pnl,
        "incremental_notional": recovered.incremental_notional,
        "authorizes_submission": recovered.authorizes_submission,
    }


def _freeze_lifecycle(
    connection: Connection, handoff_id: str, kind: str, recorded_at: datetime
) -> None:
    from swingtrade.lane4a.accounting import _freeze_discrepancy

    _freeze_discrepancy(connection, handoff_id, kind, {"handoff_id": handoff_id}, recorded_at)
    record_protection_event(
        connection,
        handoff_id,
        kind="FROZEN",
        payload={"reason": kind},
        recorded_at=recorded_at,
    )
