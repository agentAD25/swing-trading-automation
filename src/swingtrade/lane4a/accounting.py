"""Durable fill-event, position, reservation, and exit-arbitration accounting."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation

from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError

from swingtrade.lane4a.digest import canonical_token, sha256_hex
from swingtrade.lane4a.errors import (
    TradeCompletionDurabilityConflict,
    TradeCompletionDurabilityRejected,
    TradeCompletionDurabilityUnavailable,
)
from swingtrade.lane4a.handoff import (
    _RECONCILE_ONLY_STATES,
    _lock_handoff,
    _require_identity_binding,
    _require_stored_account_binding,
)
from swingtrade.lane4a.store import _audit
from swingtrade.lane4a.types import BrokerExecutionState

_ACTIVE_RESERVATION = frozenset({"RESERVED", "UNKNOWN"})
_TERMINAL_RESERVATION = frozenset({"FILLED", "RELEASED", "CANCELLED"})
_EXIT_KINDS = frozenset(
    {"STOP", "TARGET", "TIMED", "CONDITIONAL", "OCO", "CANCEL_REPLACE"}
)


@dataclass(frozen=True)
class FillEvent:
    broker_fill_id: str
    broker_order_id: str
    client_order_id: str
    role: str
    cumulative_qty: Decimal
    observed_at: datetime
    account_binding: str


@dataclass(frozen=True)
class FillApplyResult:
    fill_event_id: str
    inserted: bool
    applied_delta: Decimal
    replay: bool


@dataclass(frozen=True)
class PositionSnapshot:
    handoff_id: str
    requested_entry_qty: Decimal
    cumulative_entry_fills: Decimal
    unfilled_entry_qty: Decimal
    cumulative_exit_fills: Decimal
    open_position: Decimal
    outstanding_exit_reservations: Decimal
    remaining_available_exit_qty: Decimal
    accounting_revision: int
    account_binding: str
    campaign_id: str


@dataclass(frozen=True)
class ExitReservation:
    reservation_id: str
    handoff_id: str
    exit_kind: str
    quantity: Decimal
    state: str
    coverage_group: str | None


@dataclass(frozen=True)
class ArbitrationResult:
    arbitration_id: str
    winner_reservation_id: str | None
    outcome: str
    replay: bool


def fill_event_identity(
    *, broker_order_id: str, broker_fill_id: str, role: str
) -> str:
    if broker_order_id.strip() == "" or broker_fill_id.strip() == "" or role.strip() == "":
        raise TradeCompletionDurabilityRejected("FILL_EVENT_IDENTITY_REQUIRED")
    return canonical_token("fill", f"{broker_order_id}|{broker_fill_id}|{role}")


def record_fill_event(
    connection: Connection,
    handoff_id: str,
    event: FillEvent,
    *,
    lease_owner: str,
    claim_generation: int,
    now: datetime,
) -> FillApplyResult:
    row = _require_accounted_handoff(
        connection,
        handoff_id,
        lease_owner=lease_owner,
        claim_generation=claim_generation,
        account_binding=event.account_binding,
        now=now,
        require_dispatched=True,
    )
    if event.client_order_id != str(row["client_order_id"]) and event.role == "ENTRY":
        raise TradeCompletionDurabilityRejected("BROKER_IDENTITY_CONFLICT")
    if event.role not in {"ENTRY", "EXIT"}:
        raise TradeCompletionDurabilityRejected("FILL_ROLE_REJECTED")
    qty = _qty(event.cumulative_qty)
    event_id = fill_event_identity(
        broker_order_id=event.broker_order_id,
        broker_fill_id=event.broker_fill_id,
        role=event.role,
    )
    digest = sha256_hex(
        "|".join(
            (
                event.broker_fill_id,
                event.broker_order_id,
                event.client_order_id,
                event.role,
                format(qty, "f"),
                event.account_binding,
            )
        )
    )
    existing = _one(
        connection,
        "SELECT payload_digest, cumulative_qty, applied FROM lane4a_fill_events "
        "WHERE fill_event_id = :id",
        {"id": event_id},
    )
    accounting = _lock_accounting(connection, handoff_id)
    if existing is not None:
        if str(existing["payload_digest"]) != digest:
            raise TradeCompletionDurabilityConflict("FILL_EVENT_CONFLICT")
        return FillApplyResult(event_id, False, Decimal("0"), True)
    requested = _qty(accounting["requested_entry_qty"])
    entry = _qty(accounting["cumulative_entry_fills"])
    exit_fills = _qty(accounting["cumulative_exit_fills"])
    applied = False
    delta = Decimal("0")
    if event.role == "ENTRY":
        if qty > requested:
            raise TradeCompletionDurabilityRejected("OVERFILL_DENIED")
        if qty > entry:
            delta = qty - entry
            entry = qty
            applied = True
    else:
        if qty < exit_fills:
            applied = False
        else:
            delta = qty - exit_fills
            open_position = entry - exit_fills
            if delta > open_position:
                raise TradeCompletionDurabilityRejected("OVERFILL_DENIED")
            if delta > 0:
                _consume_reservations(connection, handoff_id, delta)
                exit_fills = qty
                applied = True
    _insert_fill(connection, event_id, handoff_id, event, qty, delta, digest, applied)
    if applied:
        reserved = _outstanding_reservations(connection, handoff_id)
        _write_accounting(
            connection,
            handoff_id,
            requested,
            entry,
            exit_fills,
            reserved,
            int(str(accounting["accounting_revision"])) + 1,
        )
    _audit(
        connection,
        "execution_handoff",
        handoff_id,
        "FILL_EVENT",
        {"event": event_id, "applied": applied},
    )
    return FillApplyResult(event_id, True, delta, False)


def read_position(connection: Connection, handoff_id: str) -> PositionSnapshot:
    row = _lock_handoff(connection, handoff_id)
    _require_identity_binding(connection, row)
    _require_stored_account_binding(connection, row)
    accounting = _lock_accounting(connection, handoff_id)
    requested = _qty(accounting["requested_entry_qty"])
    entry = _qty(accounting["cumulative_entry_fills"])
    exit_fills = _qty(accounting["cumulative_exit_fills"])
    reserved = _outstanding_reservations(connection, handoff_id)
    unfilled = requested - entry
    open_position = entry - exit_fills
    available = open_position - reserved
    if unfilled < 0 or open_position < 0 or available < 0:
        raise TradeCompletionDurabilityRejected("QUANTITY_CONSERVATION_FAILED")
    return PositionSnapshot(
        handoff_id=handoff_id,
        requested_entry_qty=requested,
        cumulative_entry_fills=entry,
        unfilled_entry_qty=unfilled,
        cumulative_exit_fills=exit_fills,
        open_position=open_position,
        outstanding_exit_reservations=reserved,
        remaining_available_exit_qty=available,
        accounting_revision=int(str(accounting["accounting_revision"])),
        account_binding=str(row["account_binding"]),
        campaign_id=str(row["campaign_id"]),
    )


def reserve_exit(
    connection: Connection,
    handoff_id: str,
    *,
    reservation_id: str,
    exit_kind: str,
    quantity: Decimal,
    coverage_group: str | None,
    account_binding: str,
    lease_owner: str,
    claim_generation: int,
    recorded_at: datetime,
    now: datetime,
) -> ExitReservation:
    _require_accounted_handoff(
        connection,
        handoff_id,
        lease_owner=lease_owner,
        claim_generation=claim_generation,
        account_binding=account_binding,
        now=now,
        require_dispatched=True,
    )
    if exit_kind not in _EXIT_KINDS:
        raise TradeCompletionDurabilityRejected("EXIT_KIND_REJECTED")
    qty = _qty(quantity)
    if qty <= 0:
        raise TradeCompletionDurabilityRejected("QUANTITY_REJECTED")
    existing = _one(
        connection,
        "SELECT * FROM lane4a_exit_reservations WHERE reservation_id = :id",
        {"id": reservation_id},
    )
    if existing is not None:
        if (
            str(existing["handoff_id"]) != handoff_id
            or str(existing["exit_kind"]) != exit_kind
            or _qty(existing["quantity"]) != qty
        ):
            raise TradeCompletionDurabilityConflict("EXIT_RESERVATION_CONFLICT")
        return _reservation_from_row(existing)
    snapshot = read_position(connection, handoff_id)
    projected = _projected_outstanding(
        connection, handoff_id, qty, coverage_group
    )
    if projected > snapshot.open_position:
        raise TradeCompletionDurabilityRejected("OVERFILL_DENIED")
    _execute(
        connection,
        "INSERT INTO lane4a_exit_reservations ("
        "reservation_id, handoff_id, exit_kind, quantity, state, coverage_group, created_at) "
        "VALUES (:id, :handoff, :kind, :qty, 'RESERVED', :coverage, :created_at)",
        {
            "id": reservation_id,
            "handoff": handoff_id,
            "kind": exit_kind,
            "qty": format(qty, "f"),
            "coverage": coverage_group,
            "created_at": recorded_at,
        },
    )
    accounting = _lock_accounting(connection, handoff_id)
    reserved = _outstanding_reservations(connection, handoff_id)
    _write_accounting(
        connection,
        handoff_id,
        _qty(accounting["requested_entry_qty"]),
        _qty(accounting["cumulative_entry_fills"]),
        _qty(accounting["cumulative_exit_fills"]),
        reserved,
        int(str(accounting["accounting_revision"])) + 1,
    )
    _audit(connection, "execution_handoff", handoff_id, "EXIT_RESERVED", {"id": reservation_id})
    loaded = _one(
        connection,
        "SELECT * FROM lane4a_exit_reservations WHERE reservation_id = :id",
        {"id": reservation_id},
    )
    if loaded is None:
        raise TradeCompletionDurabilityUnavailable()
    return _reservation_from_row(loaded)


def mark_exit_unknown(
    connection: Connection,
    reservation_id: str,
    *,
    account_binding: str,
    lease_owner: str,
    claim_generation: int,
    now: datetime,
) -> ExitReservation:
    row = _lock_reservation(connection, reservation_id)
    _require_accounted_handoff(
        connection,
        str(row["handoff_id"]),
        lease_owner=lease_owner,
        claim_generation=claim_generation,
        account_binding=account_binding,
        now=now,
        require_dispatched=True,
    )
    if str(row["state"]) in _TERMINAL_RESERVATION:
        raise TradeCompletionDurabilityRejected("EXIT_INTENT_TERMINAL")
    _execute(
        connection,
        "UPDATE lane4a_exit_reservations SET state = 'UNKNOWN' WHERE reservation_id = :id",
        {"id": reservation_id},
    )
    loaded = _lock_reservation(connection, reservation_id)
    return _reservation_from_row(loaded)


def release_exit_reservation(
    connection: Connection,
    reservation_id: str,
    *,
    account_binding: str,
    lease_owner: str,
    claim_generation: int,
    reason: str,
    now: datetime,
) -> ExitReservation:
    if reason not in {"CANCELLED", "REJECTED", "REPLACED", "FILLED"}:
        raise TradeCompletionDurabilityRejected("EXIT_RELEASE_REASON_REJECTED")
    row = _lock_reservation(connection, reservation_id)
    handoff_id = str(row["handoff_id"])
    _require_accounted_handoff(
        connection,
        handoff_id,
        lease_owner=lease_owner,
        claim_generation=claim_generation,
        account_binding=account_binding,
        now=now,
        require_dispatched=True,
    )
    if str(row["state"]) == "UNKNOWN":
        raise TradeCompletionDurabilityRejected("UNKNOWN_RESERVATION_HELD")
    if str(row["state"]) in _TERMINAL_RESERVATION:
        return _reservation_from_row(row)
    target = "FILLED" if reason == "FILLED" else "RELEASED"
    if reason == "CANCELLED":
        target = "CANCELLED"
    _execute(
        connection,
        "UPDATE lane4a_exit_reservations SET state = :state WHERE reservation_id = :id",
        {"state": target, "id": reservation_id},
    )
    accounting = _lock_accounting(connection, handoff_id)
    reserved = _outstanding_reservations(connection, handoff_id)
    _write_accounting(
        connection,
        handoff_id,
        _qty(accounting["requested_entry_qty"]),
        _qty(accounting["cumulative_entry_fills"]),
        _qty(accounting["cumulative_exit_fills"]),
        reserved,
        int(str(accounting["accounting_revision"])) + 1,
    )
    loaded = _lock_reservation(connection, reservation_id)
    return _reservation_from_row(loaded)


def arbitrate_exit(
    connection: Connection,
    handoff_id: str,
    *,
    trigger_kind: str,
    reservation_id: str,
    exit_kind: str,
    quantity: Decimal,
    coverage_group: str | None,
    account_binding: str,
    lease_owner: str,
    claim_generation: int,
    recorded_at: datetime,
    now: datetime,
) -> ArbitrationResult:
    _require_accounted_handoff(
        connection,
        handoff_id,
        lease_owner=lease_owner,
        claim_generation=claim_generation,
        account_binding=account_binding,
        now=now,
        require_dispatched=True,
    )
    arbitration_id = canonical_token("arb", f"{handoff_id}|{trigger_kind}|{reservation_id}")
    existing = _one(
        connection,
        "SELECT * FROM lane4a_exit_arbitrations WHERE arbitration_id = :id",
        {"id": arbitration_id},
    )
    if existing is not None:
        return ArbitrationResult(
            arbitration_id,
            None
            if existing["winner_reservation_id"] is None
            else str(existing["winner_reservation_id"]),
            str(existing["outcome"]),
            True,
        )
    try:
        reserved = reserve_exit(
            connection,
            handoff_id,
            reservation_id=reservation_id,
            exit_kind=exit_kind,
            quantity=quantity,
            coverage_group=coverage_group,
            account_binding=account_binding,
            lease_owner=lease_owner,
            claim_generation=claim_generation,
            recorded_at=recorded_at,
            now=now,
        )
        outcome = "WON"
        winner = reserved.reservation_id
    except TradeCompletionDurabilityRejected as exc:
        if exc.code not in {"OVERFILL_DENIED", "QUANTITY_CONSERVATION_FAILED"}:
            raise
        outcome = "LOST"
        winner = None
    _execute(
        connection,
        "INSERT INTO lane4a_exit_arbitrations ("
        "arbitration_id, handoff_id, trigger_kind, winner_reservation_id, outcome, recorded_at) "
        "VALUES (:id, :handoff, :trigger, :winner, :outcome, :recorded_at)",
        {
            "id": arbitration_id,
            "handoff": handoff_id,
            "trigger": trigger_kind,
            "winner": winner,
            "outcome": outcome,
            "recorded_at": recorded_at,
        },
    )
    return ArbitrationResult(arbitration_id, winner, outcome, False)


def _require_accounted_handoff(
    connection: Connection,
    handoff_id: str,
    *,
    lease_owner: str,
    claim_generation: int,
    account_binding: str,
    now: datetime,
    require_dispatched: bool,
) -> dict[str, object]:
    row = _lock_handoff(connection, handoff_id)
    _require_identity_binding(connection, row)
    _require_stored_account_binding(connection, row)
    if str(row["account_binding"]) != account_binding:
        raise TradeCompletionDurabilityRejected("ACCOUNT_BINDING_MISMATCH")
    if row["lease_owner"] != lease_owner:
        raise TradeCompletionDurabilityConflict("HANDOFF_LEASE_HELD")
    if int(str(row["claim_generation"])) != claim_generation:
        raise TradeCompletionDurabilityConflict("STALE_CLAIM_GENERATION")
    expires = row["lease_expires_at"]
    if not isinstance(expires, datetime) or expires <= now:
        raise TradeCompletionDurabilityRejected("LEASE_EXPIRED")
    if require_dispatched:
        current = BrokerExecutionState(str(row["broker_state"]))
        if current not in _RECONCILE_ONLY_STATES:
            raise TradeCompletionDurabilityRejected("FILL_BEFORE_DISPATCH")
    return row


def _lock_accounting(connection: Connection, handoff_id: str) -> dict[str, object]:
    row = _one(
        connection,
        "SELECT * FROM lane4a_position_accounting WHERE handoff_id = :id FOR UPDATE",
        {"id": handoff_id},
    )
    if row is None:
        raise TradeCompletionDurabilityRejected("POSITION_ACCOUNTING_ABSENT")
    return row


def _lock_reservation(connection: Connection, reservation_id: str) -> dict[str, object]:
    row = _one(
        connection,
        "SELECT * FROM lane4a_exit_reservations WHERE reservation_id = :id FOR UPDATE",
        {"id": reservation_id},
    )
    if row is None:
        raise TradeCompletionDurabilityRejected("EXIT_RESERVATION_ABSENT")
    return row


def _outstanding_reservations(connection: Connection, handoff_id: str) -> Decimal:
    rows = connection.execute(
        text(
            "SELECT quantity, coverage_group, state FROM lane4a_exit_reservations "
            "WHERE handoff_id = :id"
        ),
        {"id": handoff_id},
    ).mappings().all()
    grouped: dict[str, Decimal] = {}
    total = Decimal("0")
    for row in rows:
        if str(row["state"]) not in _ACTIVE_RESERVATION:
            continue
        qty = _qty(row["quantity"])
        group = row["coverage_group"]
        if group:
            key = str(group)
            grouped[key] = max(grouped.get(key, Decimal("0")), qty)
        else:
            total += qty
    return total + sum(grouped.values(), Decimal("0"))


def _projected_outstanding(
    connection: Connection,
    handoff_id: str,
    quantity: Decimal,
    coverage_group: str | None,
) -> Decimal:
    current = _outstanding_reservations(connection, handoff_id)
    if coverage_group is None:
        return current + quantity
    rows = connection.execute(
        text(
            "SELECT quantity, state FROM lane4a_exit_reservations "
            "WHERE handoff_id = :id AND coverage_group = :coverage"
        ),
        {"id": handoff_id, "coverage": coverage_group},
    ).mappings().all()
    group_qty = Decimal("0")
    for row in rows:
        if str(row["state"]) in _ACTIVE_RESERVATION:
            group_qty = max(group_qty, _qty(row["quantity"]))
    if group_qty == 0:
        return current + quantity
    if quantity > group_qty:
        return current - group_qty + quantity
    return current


def _consume_reservations(
    connection: Connection, handoff_id: str, delta: Decimal
) -> None:
    remaining = delta
    rows = connection.execute(
        text(
            "SELECT reservation_id, quantity, state FROM lane4a_exit_reservations "
            "WHERE handoff_id = :id ORDER BY created_at, reservation_id FOR UPDATE"
        ),
        {"id": handoff_id},
    ).mappings().all()
    for row in rows:
        if remaining <= 0:
            break
        if str(row["state"]) not in _ACTIVE_RESERVATION:
            continue
        qty = _qty(row["quantity"])
        if qty <= remaining:
            connection.execute(
                text(
                    "UPDATE lane4a_exit_reservations SET state = 'FILLED' "
                    "WHERE reservation_id = :id"
                ),
                {"id": row["reservation_id"]},
            )
            coverage = connection.execute(
                text(
                    "SELECT coverage_group FROM lane4a_exit_reservations "
                    "WHERE reservation_id = :id"
                ),
                {"id": row["reservation_id"]},
            ).scalar()
            if coverage:
                connection.execute(
                    text(
                        "UPDATE lane4a_exit_reservations SET state = 'CANCELLED' "
                        "WHERE handoff_id = :handoff AND coverage_group = :coverage "
                        "AND reservation_id <> :id "
                        "AND state IN ('RESERVED', 'UNKNOWN')"
                    ),
                    {
                        "handoff": handoff_id,
                        "coverage": coverage,
                        "id": row["reservation_id"],
                    },
                )
            remaining -= qty
        else:
            connection.execute(
                text(
                    "UPDATE lane4a_exit_reservations SET quantity = :qty "
                    "WHERE reservation_id = :id"
                ),
                {
                    "qty": format(qty - remaining, "f"),
                    "id": row["reservation_id"],
                },
            )
            coverage = connection.execute(
                text(
                    "SELECT coverage_group FROM lane4a_exit_reservations "
                    "WHERE reservation_id = :id"
                ),
                {"id": row["reservation_id"]},
            ).scalar()
            if coverage:
                connection.execute(
                    text(
                        "UPDATE lane4a_exit_reservations SET state = 'CANCELLED' "
                        "WHERE handoff_id = :handoff AND coverage_group = :coverage "
                        "AND reservation_id <> :id "
                        "AND state IN ('RESERVED', 'UNKNOWN')"
                    ),
                    {
                        "handoff": handoff_id,
                        "coverage": coverage,
                        "id": row["reservation_id"],
                    },
                )
            remaining = Decimal("0")


def _write_accounting(
    connection: Connection,
    handoff_id: str,
    requested: Decimal,
    entry: Decimal,
    exit_fills: Decimal,
    reserved: Decimal,
    revision: int,
) -> None:
    if entry > requested or exit_fills > entry or reserved > (entry - exit_fills):
        raise TradeCompletionDurabilityRejected("QUANTITY_CONSERVATION_FAILED")
    _execute(
        connection,
        "UPDATE lane4a_position_accounting SET requested_entry_qty = :requested, "
        "cumulative_entry_fills = :entry, cumulative_exit_fills = :exits, "
        "outstanding_exit_reservations = :reserved, accounting_revision = :revision "
        "WHERE handoff_id = :id",
        {
            "requested": format(requested, "f"),
            "entry": format(entry, "f"),
            "exits": format(exit_fills, "f"),
            "reserved": format(reserved, "f"),
            "revision": revision,
            "id": handoff_id,
        },
    )


def _insert_fill(
    connection: Connection,
    event_id: str,
    handoff_id: str,
    event: FillEvent,
    qty: Decimal,
    delta: Decimal,
    digest: str,
    applied: bool,
) -> None:
    _execute(
        connection,
        "INSERT INTO lane4a_fill_events ("
        "fill_event_id, handoff_id, broker_order_id, client_order_id, role, "
        "cumulative_qty, incremental_qty, observed_at, payload_digest, applied) "
        "VALUES (:id, :handoff, :broker, :client, :role, :cum, :inc, :observed, "
        ":digest, :applied)",
        {
            "id": event_id,
            "handoff": handoff_id,
            "broker": event.broker_order_id,
            "client": event.client_order_id,
            "role": event.role,
            "cum": format(qty, "f"),
            "inc": format(delta, "f"),
            "observed": event.observed_at,
            "digest": digest,
            "applied": applied,
        },
    )


def _reservation_from_row(row: dict[str, object]) -> ExitReservation:
    coverage = row["coverage_group"]
    return ExitReservation(
        reservation_id=str(row["reservation_id"]),
        handoff_id=str(row["handoff_id"]),
        exit_kind=str(row["exit_kind"]),
        quantity=_qty(row["quantity"]),
        state=str(row["state"]),
        coverage_group=None if coverage is None else str(coverage),
    )


def _qty(value: object) -> Decimal:
    try:
        parsed = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise TradeCompletionDurabilityRejected("QUANTITY_REJECTED") from None
    if not parsed.is_finite() or parsed < 0:
        raise TradeCompletionDurabilityRejected("QUANTITY_REJECTED")
    return parsed


def _one(connection: Connection, sql: str, params: dict[str, object]) -> dict[str, object] | None:
    try:
        row = connection.execute(text(sql), params).mappings().first()
    except SQLAlchemyError:
        raise TradeCompletionDurabilityUnavailable() from None
    return None if row is None else dict(row)


def _execute(connection: Connection, sql: str, params: dict[str, object]) -> None:
    try:
        connection.execute(text(sql), params)
    except SQLAlchemyError as exc:
        message = str(getattr(exc, "orig", exc)).lower()
        if "unique" in message or "duplicate" in message:
            raise TradeCompletionDurabilityConflict("UNIQUE_CONFLICT") from None
        raise TradeCompletionDurabilityUnavailable() from None
