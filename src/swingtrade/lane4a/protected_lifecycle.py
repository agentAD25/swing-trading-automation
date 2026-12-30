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

from swingtrade.lane4a.accounting import read_position
from swingtrade.lane4a.digest import canonical_token
from swingtrade.lane4a.errors import TradeCompletionDurabilityRejected
from swingtrade.lane4a.handoff import _lock_handoff, _require_identity_binding
from swingtrade.lane4a.store import _audit
from swingtrade.lane4a.types import AUTHORIZES_SUBMISSION, ProtectionStatus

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
        "entry_average_price": None if entry_avg is None else format(entry_avg, "f"),
        "exit_average_price": None if exit_avg is None else format(exit_avg, "f"),
        "realized_paper_pnl": None if pnl is None else format(pnl, "f"),
        "prices_complete": bool(complete and (exit_qty == 0 or exit_avg is not None)),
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
