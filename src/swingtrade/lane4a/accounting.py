"""Durable fill-event, position, reservation, and exit-arbitration accounting."""

from __future__ import annotations

import json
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

_ACTIVE_RESERVATION = frozenset({"RESERVED", "UNKNOWN", "REPLACE_PENDING"})
_TERMINAL_RESERVATION = frozenset({"FILLED", "RELEASED", "CANCELLED"})
_EXIT_KINDS = frozenset(
    {"STOP", "TARGET", "TIMED", "CONDITIONAL", "OCO", "CANCEL_REPLACE"}
)
_RELEASE_KINDS = frozenset({"CANCELLED", "REJECTED", "REPLACED", "FILLED"})
_OBSERVATION_KINDS = _RELEASE_KINDS | frozenset(
    {"CANCEL_PENDING", "OCO_GROUP", "ACKNOWLEDGED", "EXPIRED"}
)
_FILLABLE_RESERVATION = _ACTIVE_RESERVATION | _TERMINAL_RESERVATION


@dataclass(frozen=True)
class FillEvent:
    broker_fill_id: str
    broker_order_id: str
    client_order_id: str
    role: str
    cumulative_qty: Decimal
    observed_at: datetime
    account_binding: str
    reservation_id: str | None = None
    fill_price: Decimal | None = None


@dataclass(frozen=True)
class FillApplyResult:
    fill_event_id: str
    inserted: bool
    applied_delta: Decimal
    replay: bool
    frozen: bool = False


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
    execution_frozen: bool


@dataclass(frozen=True)
class ExitReservation:
    reservation_id: str
    handoff_id: str
    exit_kind: str
    quantity: Decimal
    state: str
    coverage_group: str | None
    client_order_id: str | None = None
    broker_order_id: str | None = None
    original_quantity: Decimal | None = None
    filled_quantity: Decimal | None = None


@dataclass(frozen=True)
class ExitObservation:
    observation_id: str
    reservation_id: str
    broker_order_id: str
    client_order_id: str
    kind: str
    observed_at: datetime
    account_binding: str


@dataclass(frozen=True)
class ArbitrationResult:
    arbitration_id: str
    winner_reservation_id: str | None
    outcome: str
    replay: bool


@dataclass(frozen=True)
class NativeOcoEvidence:
    evidence_id: str
    handoff_id: str
    coverage_group: str
    account_binding: str
    reservation_id_a: str
    reservation_id_b: str
    client_order_id_a: str
    client_order_id_b: str
    broker_order_id_a: str
    broker_order_id_b: str
    observed_at: datetime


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
        allow_frozen=True,
    )
    if event.role not in {"ENTRY", "EXIT"}:
        raise TradeCompletionDurabilityRejected("FILL_ROLE_REJECTED")
    if event.role == "ENTRY" and event.client_order_id != str(row["client_order_id"]):
        raise TradeCompletionDurabilityRejected("BROKER_IDENTITY_CONFLICT")
    if event.role == "ENTRY" and event.reservation_id is not None:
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
                event.reservation_id or "",
                handoff_id,
                "" if event.fill_price is None else format(event.fill_price, "f"),
            )
        )
    )
    if event.fill_price is not None and event.fill_price <= 0:
        raise TradeCompletionDurabilityRejected("FILL_PRICE_REJECTED")
    accounting = _lock_accounting(connection, handoff_id)
    existing = _one(
        connection,
        "SELECT handoff_id, payload_digest FROM lane4a_fill_events "
        "WHERE fill_event_id = :id",
        {"id": event_id},
    )
    if existing is not None:
        if str(existing["handoff_id"]) != handoff_id:
            raise TradeCompletionDurabilityConflict("FILL_EVENT_HANDOFF_CONFLICT")
        if str(existing["payload_digest"]) != digest:
            raise TradeCompletionDurabilityConflict("FILL_EVENT_CONFLICT")
        return FillApplyResult(
            event_id, False, Decimal("0"), True, bool(row.get("execution_frozen"))
        )
    reservation = None
    if event.role == "EXIT":
        reservation = _require_bound_exit(connection, handoff_id, event)
    order = _lock_or_create_order(
        connection,
        handoff_id=handoff_id,
        account_binding=event.account_binding,
        broker_order_id=event.broker_order_id,
        client_order_id=event.client_order_id,
        role=event.role,
        reservation_id=event.reservation_id,
        claim_generation=claim_generation,
    )
    previous = _qty(order["accepted_cumulative_qty"])
    requested = _qty(accounting["requested_entry_qty"])
    entry = _qty(accounting["cumulative_entry_fills"])
    exit_fills = _qty(accounting["cumulative_exit_fills"])
    applied = False
    delta = Decimal("0")
    frozen = bool(row.get("execution_frozen"))
    if qty < previous:
        applied = False
    elif qty > previous:
        delta = qty - previous
        if event.role == "ENTRY":
            if entry + delta > requested:
                _freeze_discrepancy(
                    connection,
                    handoff_id,
                    "ENTRY_OVERFILL",
                    {"event": event_id, "qty": format(qty, "f")},
                    now,
                )
                frozen = True
                delta = Decimal("0")
            else:
                entry = entry + delta
                applied = True
        else:
            open_position = entry - exit_fills
            remaining = (
                Decimal("0")
                if reservation is None
                else _qty(reservation["quantity"])
            )
            original = (
                remaining
                if reservation is None
                else _qty(reservation.get("original_quantity") or reservation["quantity"])
            )
            filled_qty = (
                Decimal("0")
                if reservation is None
                else _qty(reservation.get("filled_quantity") or "0")
            )
            if filled_qty + delta > original or delta > remaining:
                _freeze_discrepancy(
                    connection,
                    handoff_id,
                    "RESERVATION_OVERFILL",
                    {
                        "event": event_id,
                        "reservation_id": event.reservation_id,
                        "observed": format(qty, "f"),
                        "accepted": format(previous, "f"),
                        "remaining": format(remaining, "f"),
                    },
                    now,
                )
                frozen = True
                delta = Decimal("0")
            elif delta > open_position:
                _freeze_discrepancy(
                    connection,
                    handoff_id,
                    "EXIT_OVERFILL_OR_COVERAGE",
                    {
                        "event": event_id,
                        "reservation_id": event.reservation_id,
                        "delta": format(delta, "f"),
                    },
                    now,
                )
                frozen = True
                delta = Decimal("0")
            else:
                _apply_bound_exit_fill(connection, reservation, delta)
                exit_fills = exit_fills + delta
                applied = True
                if reservation is not None and str(reservation["state"]) in {
                    "CANCELLED",
                    "RELEASED",
                }:
                    _freeze_discrepancy(
                        connection,
                        handoff_id,
                        "LATE_FILL_AFTER_TERMINAL",
                        {
                            "event": event_id,
                            "reservation_id": event.reservation_id,
                            "state": str(reservation["state"]),
                        },
                        now,
                    )
                    frozen = True
        if applied:
            _execute(
                connection,
                "UPDATE lane4a_broker_order_accounting SET accepted_cumulative_qty = :qty "
                "WHERE handoff_id = :handoff AND broker_order_id = :broker AND role = :role",
                {
                    "qty": format(qty, "f"),
                    "handoff": handoff_id,
                    "broker": event.broker_order_id,
                    "role": event.role,
                },
            )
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
            allow_over_reserved=True,
        )
    _audit(
        connection,
        "execution_handoff",
        handoff_id,
        "FILL_EVENT",
        {"event": event_id, "applied": applied, "frozen": frozen},
    )
    return FillApplyResult(event_id, True, delta, False, frozen)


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
    if unfilled < 0 or open_position < 0:
        raise TradeCompletionDurabilityRejected("QUANTITY_CONSERVATION_FAILED")
    if available < 0:
        available = Decimal("0")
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
        execution_frozen=bool(row.get("execution_frozen")),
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
    client_order_id: str,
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
    if client_order_id.strip() == "":
        raise TradeCompletionDurabilityRejected("BROKER_IDENTITY_CONFLICT")
    qty = _qty(quantity)
    if qty <= 0:
        raise TradeCompletionDurabilityRejected("QUANTITY_REJECTED")
    _lock_accounting(connection, handoff_id)
    existing = _one(
        connection,
        "SELECT * FROM lane4a_exit_reservations WHERE reservation_id = :id FOR UPDATE",
        {"id": reservation_id},
    )
    if existing is not None:
        if (
            str(existing["handoff_id"]) != handoff_id
            or str(existing["exit_kind"]) != exit_kind
            or _qty(existing["original_quantity"] or existing["quantity"]) != qty
            or (existing["coverage_group"] or None) != coverage_group
            or str(existing.get("client_order_id") or "") != client_order_id
        ):
            raise TradeCompletionDurabilityConflict("EXIT_RESERVATION_CONFLICT")
        return _reservation_from_row(existing)
    snapshot = read_position(connection, handoff_id)
    projected = _projected_outstanding(connection, handoff_id, qty, coverage_group)
    native_pair = _native_oco_allows_reservation(
        connection,
        handoff_id,
        reservation_id=reservation_id,
        coverage_group=coverage_group,
        account_binding=account_binding,
        client_order_id=client_order_id,
    )
    if projected > snapshot.open_position and not native_pair:
        raise TradeCompletionDurabilityRejected("OVERFILL_DENIED")
    if qty > snapshot.open_position:
        raise TradeCompletionDurabilityRejected("OVERFILL_DENIED")
    _execute(
        connection,
        "INSERT INTO lane4a_exit_reservations ("
        "reservation_id, handoff_id, exit_kind, quantity, state, coverage_group, created_at, "
        "account_binding, claim_generation, client_order_id, original_quantity, filled_quantity, "
        "coverage_verified) VALUES ("
        ":id, :handoff, :kind, :qty, 'RESERVED', :coverage, :created_at, :account, :generation, "
        ":client, :qty, '0', FALSE)",
        {
            "id": reservation_id,
            "handoff": handoff_id,
            "kind": exit_kind,
            "qty": format(qty, "f"),
            "coverage": coverage_group,
            "created_at": recorded_at,
            "account": account_binding,
            "generation": claim_generation,
            "client": client_order_id,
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
        allow_over_reserved=native_pair,
    )
    _audit(connection, "execution_handoff", handoff_id, "EXIT_RESERVED", {"id": reservation_id})
    loaded = _lock_reservation(connection, reservation_id)
    return _reservation_from_row(loaded)


def bind_exit_broker_order(
    connection: Connection,
    reservation_id: str,
    *,
    broker_order_id: str,
    client_order_id: str,
    account_binding: str,
    lease_owner: str,
    claim_generation: int,
    now: datetime,
) -> ExitReservation:
    reservation = _lock_reservation_after_handoff(connection, reservation_id)
    _require_accounted_handoff(
        connection,
        str(reservation["handoff_id"]),
        lease_owner=lease_owner,
        claim_generation=claim_generation,
        account_binding=account_binding,
        now=now,
        require_dispatched=True,
    )
    if broker_order_id.strip() == "" or client_order_id.strip() == "":
        raise TradeCompletionDurabilityRejected("BROKER_IDENTITY_CONFLICT")
    if str(reservation.get("client_order_id") or "") != client_order_id:
        raise TradeCompletionDurabilityRejected("BROKER_IDENTITY_CONFLICT")
    current = reservation.get("broker_order_id")
    if current not in {None, ""} and str(current) != broker_order_id:
        raise TradeCompletionDurabilityConflict("BROKER_IDENTITY_CONFLICT")
    conflict = _one(
        connection,
        "SELECT handoff_id, reservation_id FROM lane4a_broker_order_accounting "
        "WHERE account_binding = :account AND broker_order_id = :broker AND role = 'EXIT'",
        {"account": account_binding, "broker": broker_order_id},
    )
    if conflict is not None and str(conflict["reservation_id"] or "") not in {
        "",
        reservation_id,
    }:
        raise TradeCompletionDurabilityConflict("BROKER_IDENTITY_CONFLICT")
    bound_elsewhere = _one(
        connection,
        "SELECT reservation_id, handoff_id FROM lane4a_exit_reservations "
        "WHERE account_binding = :account AND broker_order_id = :broker "
        "AND reservation_id <> :id FOR UPDATE",
        {"account": account_binding, "broker": broker_order_id, "id": reservation_id},
    )
    if bound_elsewhere is not None:
        raise TradeCompletionDurabilityConflict("BROKER_IDENTITY_CONFLICT")
    _execute(
        connection,
        "UPDATE lane4a_exit_reservations SET broker_order_id = :broker "
        "WHERE reservation_id = :id",
        {"broker": broker_order_id, "id": reservation_id},
    )
    loaded = _lock_reservation(connection, reservation_id)
    return _reservation_from_row(loaded)


def record_exit_observation(
    connection: Connection,
    observation: ExitObservation,
    *,
    lease_owner: str,
    claim_generation: int,
    now: datetime,
) -> ExitObservation:
    if observation.kind not in _OBSERVATION_KINDS:
        raise TradeCompletionDurabilityRejected("EXIT_OBSERVATION_REJECTED")
    reservation = _lock_reservation_after_handoff(connection, observation.reservation_id)
    handoff_id = str(reservation["handoff_id"])
    _require_accounted_handoff(
        connection,
        handoff_id,
        lease_owner=lease_owner,
        claim_generation=claim_generation,
        account_binding=observation.account_binding,
        now=now,
        require_dispatched=True,
        allow_frozen=True,
    )
    if str(reservation.get("client_order_id") or "") != observation.client_order_id:
        raise TradeCompletionDurabilityRejected("BROKER_IDENTITY_CONFLICT")
    bound = reservation.get("broker_order_id")
    if bound not in {None, ""} and str(bound) != observation.broker_order_id:
        raise TradeCompletionDurabilityRejected("BROKER_IDENTITY_CONFLICT")
    digest = sha256_hex(
        "|".join(
            (
                observation.observation_id,
                observation.reservation_id,
                observation.broker_order_id,
                observation.client_order_id,
                observation.kind,
                observation.account_binding,
                handoff_id,
            )
        )
    )
    existing = _one(
        connection,
        "SELECT payload_digest, handoff_id FROM lane4a_exit_observations "
        "WHERE observation_id = :id",
        {"id": observation.observation_id},
    )
    if existing is not None:
        if str(existing["handoff_id"]) != handoff_id or str(existing["payload_digest"]) != digest:
            raise TradeCompletionDurabilityConflict("EXIT_OBSERVATION_CONFLICT")
        return observation
    if bound in {None, ""}:
        bound_elsewhere = _one(
            connection,
            "SELECT reservation_id FROM lane4a_exit_reservations "
            "WHERE account_binding = :account AND broker_order_id = :broker "
            "AND reservation_id <> :id FOR UPDATE",
            {
                "account": observation.account_binding,
                "broker": observation.broker_order_id,
                "id": observation.reservation_id,
            },
        )
        if bound_elsewhere is not None:
            raise TradeCompletionDurabilityConflict("BROKER_IDENTITY_CONFLICT")
        _execute(
            connection,
            "UPDATE lane4a_exit_reservations SET broker_order_id = :broker "
            "WHERE reservation_id = :id",
            {"broker": observation.broker_order_id, "id": observation.reservation_id},
        )
    _execute(
        connection,
        "INSERT INTO lane4a_exit_observations ("
        "observation_id, handoff_id, reservation_id, account_binding, broker_order_id, "
        "client_order_id, kind, payload_digest, observed_at) VALUES ("
        ":id, :handoff, :reservation, :account, :broker, :client, :kind, :digest, :observed)",
        {
            "id": observation.observation_id,
            "handoff": handoff_id,
            "reservation": observation.reservation_id,
            "account": observation.account_binding,
            "broker": observation.broker_order_id,
            "client": observation.client_order_id,
            "kind": observation.kind,
            "digest": digest,
            "observed": observation.observed_at,
        },
    )
    kinds = {
        str(row[0])
        for row in connection.execute(
            text(
                "SELECT kind FROM lane4a_exit_observations "
                "WHERE reservation_id = :id"
            ),
            {"id": observation.reservation_id},
        )
    }
    if "CANCELLED" in kinds and "FILLED" in kinds:
        _freeze_discrepancy(
            connection,
            handoff_id,
            "CONFLICTING_TERMINAL_OBSERVATION",
            {"reservation_id": observation.reservation_id},
            now,
        )
    return observation


def record_native_oco_evidence(
    connection: Connection,
    evidence: NativeOcoEvidence,
    *,
    lease_owner: str,
    claim_generation: int,
    now: datetime,
) -> NativeOcoEvidence:
    _require_accounted_handoff(
        connection,
        evidence.handoff_id,
        lease_owner=lease_owner,
        claim_generation=claim_generation,
        account_binding=evidence.account_binding,
        now=now,
        require_dispatched=True,
    )
    if evidence.coverage_group.strip() == "":
        raise TradeCompletionDurabilityRejected("COVERAGE_EVIDENCE_REQUIRED")
    if (
        evidence.reservation_id_a.strip() == ""
        or evidence.reservation_id_b.strip() == ""
        or evidence.reservation_id_a == evidence.reservation_id_b
        or evidence.client_order_id_a.strip() == ""
        or evidence.client_order_id_b.strip() == ""
        or evidence.client_order_id_a == evidence.client_order_id_b
    ):
        raise TradeCompletionDurabilityRejected("COVERAGE_EVIDENCE_REQUIRED")
    if (
        evidence.broker_order_id_a
        and evidence.broker_order_id_b
        and evidence.broker_order_id_a == evidence.broker_order_id_b
    ):
        raise TradeCompletionDurabilityRejected("BROKER_IDENTITY_CONFLICT")
    _lock_accounting(connection, evidence.handoff_id)
    digest = sha256_hex(
        "|".join(
            (
                evidence.evidence_id,
                evidence.handoff_id,
                evidence.coverage_group,
                evidence.account_binding,
                evidence.reservation_id_a,
                evidence.reservation_id_b,
                evidence.client_order_id_a,
                evidence.client_order_id_b,
                evidence.broker_order_id_a,
                evidence.broker_order_id_b,
            )
        )
    )
    existing = _one(
        connection,
        "SELECT payload_digest FROM lane4a_native_oco_evidence WHERE evidence_id = :id",
        {"id": evidence.evidence_id},
    )
    if existing is not None:
        if str(existing["payload_digest"]) != digest:
            raise TradeCompletionDurabilityConflict("NATIVE_OCO_EVIDENCE_CONFLICT")
        return evidence
    group = _one(
        connection,
        "SELECT evidence_id FROM lane4a_native_oco_evidence "
        "WHERE handoff_id = :handoff AND coverage_group = :coverage",
        {"handoff": evidence.handoff_id, "coverage": evidence.coverage_group},
    )
    if group is not None:
        raise TradeCompletionDurabilityConflict("NATIVE_OCO_EVIDENCE_CONFLICT")
    _execute(
        connection,
        "INSERT INTO lane4a_native_oco_evidence ("
        "evidence_id, handoff_id, coverage_group, account_binding, reservation_id_a, "
        "reservation_id_b, client_order_id_a, client_order_id_b, broker_order_id_a, "
        "broker_order_id_b, payload_digest, observed_at) VALUES ("
        ":id, :handoff, :coverage, :account, :resa, :resb, :clia, :clib, :brk_a, "
        ":brk_b, :digest, :observed)",
        {
            "id": evidence.evidence_id,
            "handoff": evidence.handoff_id,
            "coverage": evidence.coverage_group,
            "account": evidence.account_binding,
            "resa": evidence.reservation_id_a,
            "resb": evidence.reservation_id_b,
            "clia": evidence.client_order_id_a,
            "clib": evidence.client_order_id_b,
            "brk_a": evidence.broker_order_id_a,
            "brk_b": evidence.broker_order_id_b,
            "digest": digest,
            "observed": evidence.observed_at,
        },
    )
    return evidence


def record_coverage_evidence(
    connection: Connection,
    handoff_id: str,
    *,
    coverage_group: str,
    reservation_ids: tuple[str, ...],
    account_binding: str,
    lease_owner: str,
    claim_generation: int,
    now: datetime,
) -> None:
    _require_accounted_handoff(
        connection,
        handoff_id,
        lease_owner=lease_owner,
        claim_generation=claim_generation,
        account_binding=account_binding,
        now=now,
        require_dispatched=True,
    )
    if coverage_group.strip() == "" or len(reservation_ids) < 2:
        raise TradeCompletionDurabilityRejected("COVERAGE_EVIDENCE_REQUIRED")
    _lock_accounting(connection, handoff_id)
    evidence = _load_native_oco_evidence(connection, handoff_id, coverage_group)
    if evidence is None:
        raise TradeCompletionDurabilityRejected("NATIVE_OCO_EVIDENCE_REQUIRED")
    if str(evidence["account_binding"]) != account_binding:
        raise TradeCompletionDurabilityRejected("ACCOUNT_BINDING_MISMATCH")
    expected_ids = {
        str(evidence["reservation_id_a"]),
        str(evidence["reservation_id_b"]),
    }
    if set(reservation_ids) != expected_ids or len(set(reservation_ids)) != 2:
        raise TradeCompletionDurabilityRejected("COVERAGE_EVIDENCE_REQUIRED")
    expected_brokers = {
        str(evidence["reservation_id_a"]): str(evidence["broker_order_id_a"] or ""),
        str(evidence["reservation_id_b"]): str(evidence["broker_order_id_b"] or ""),
    }
    expected_clients = {
        str(evidence["reservation_id_a"]): str(evidence["client_order_id_a"]),
        str(evidence["reservation_id_b"]): str(evidence["client_order_id_b"]),
    }
    seen_brokers: set[str] = set()
    for reservation_id in reservation_ids:
        row = _lock_reservation(connection, reservation_id)
        if str(row["handoff_id"]) != handoff_id:
            raise TradeCompletionDurabilityRejected("EXIT_RESERVATION_ABSENT")
        if str(row.get("coverage_group") or "") != coverage_group:
            raise TradeCompletionDurabilityRejected("COVERAGE_EVIDENCE_REQUIRED")
        broker_order_id = str(row.get("broker_order_id") or "")
        client_order_id = str(row.get("client_order_id") or "")
        if broker_order_id == "" or client_order_id != expected_clients[reservation_id]:
            raise TradeCompletionDurabilityRejected("COVERAGE_EVIDENCE_REQUIRED")
        recorded_broker = expected_brokers[reservation_id]
        if recorded_broker not in {"", broker_order_id}:
            raise TradeCompletionDurabilityRejected("BROKER_IDENTITY_CONFLICT")
        if broker_order_id in seen_brokers:
            raise TradeCompletionDurabilityRejected("COVERAGE_EVIDENCE_REQUIRED")
        seen_brokers.add(broker_order_id)
        _execute(
            connection,
            "UPDATE lane4a_exit_reservations SET coverage_verified = TRUE "
            "WHERE reservation_id = :id",
            {"id": reservation_id},
        )
    if len(seen_brokers) != 2:
        raise TradeCompletionDurabilityRejected("COVERAGE_EVIDENCE_REQUIRED")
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
        allow_over_reserved=True,
    )


def mark_exit_unknown(
    connection: Connection,
    reservation_id: str,
    *,
    account_binding: str,
    lease_owner: str,
    claim_generation: int,
    now: datetime,
) -> ExitReservation:
    row = _lock_reservation_after_handoff(connection, reservation_id)
    _require_accounted_handoff(
        connection,
        str(row["handoff_id"]),
        lease_owner=lease_owner,
        claim_generation=claim_generation,
        account_binding=account_binding,
        now=now,
        require_dispatched=True,
        allow_frozen=True,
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
    observation_id: str | None = None,
) -> ExitReservation:
    if observation_id is None or observation_id.strip() == "":
        raise TradeCompletionDurabilityRejected("RELEASE_EVIDENCE_REQUIRED")
    if reason not in _RELEASE_KINDS:
        raise TradeCompletionDurabilityRejected("EXIT_RELEASE_REASON_REJECTED")
    row = _lock_reservation_after_handoff(connection, reservation_id)
    handoff_id = str(row["handoff_id"])
    _require_accounted_handoff(
        connection,
        handoff_id,
        lease_owner=lease_owner,
        claim_generation=claim_generation,
        account_binding=account_binding,
        now=now,
        require_dispatched=True,
        allow_frozen=True,
    )
    observation = _one(
        connection,
        "SELECT * FROM lane4a_exit_observations WHERE observation_id = :id",
        {"id": observation_id},
    )
    if observation is None:
        raise TradeCompletionDurabilityRejected("RELEASE_EVIDENCE_REQUIRED")
    if (
        str(observation["reservation_id"]) != reservation_id
        or str(observation["handoff_id"]) != handoff_id
        or str(observation["account_binding"]) != account_binding
        or str(observation["kind"]) != reason
    ):
        raise TradeCompletionDurabilityRejected("RELEASE_EVIDENCE_REQUIRED")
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
        allow_over_reserved=True,
    )
    loaded = _lock_reservation(connection, reservation_id)
    return _reservation_from_row(loaded)


def begin_cancel_replace(
    connection: Connection,
    reservation_id: str,
    *,
    replacement_reservation_id: str,
    replacement_client_order_id: str,
    account_binding: str,
    lease_owner: str,
    claim_generation: int,
    recorded_at: datetime,
    now: datetime,
) -> ExitReservation:
    row = _lock_reservation_after_handoff(connection, reservation_id)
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
    if str(row["state"]) not in _ACTIVE_RESERVATION:
        raise TradeCompletionDurabilityRejected("EXIT_INTENT_TERMINAL")
    _execute(
        connection,
        "UPDATE lane4a_exit_reservations SET state = 'REPLACE_PENDING', "
        "replacement_reservation_id = :replacement WHERE reservation_id = :id",
        {"replacement": replacement_reservation_id, "id": reservation_id},
    )
    existing = _one(
        connection,
        "SELECT reservation_id FROM lane4a_exit_reservations WHERE reservation_id = :id",
        {"id": replacement_reservation_id},
    )
    if existing is None:
        _execute(
            connection,
            "INSERT INTO lane4a_exit_reservations ("
            "reservation_id, handoff_id, exit_kind, quantity, state, coverage_group, created_at, "
            "account_binding, claim_generation, client_order_id, original_quantity, "
            "filled_quantity, coverage_verified) VALUES ("
            ":id, :handoff, 'CANCEL_REPLACE', :qty, 'RESERVED', :coverage, :created_at, :account, "
            ":generation, :client, :qty, '0', FALSE)",
            {
                "id": replacement_reservation_id,
                "handoff": handoff_id,
                "qty": str(row["quantity"]),
                "coverage": row.get("coverage_group"),
                "created_at": recorded_at,
                "account": account_binding,
                "generation": claim_generation,
                "client": replacement_client_order_id,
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
        allow_over_reserved=True,
    )
    return _reservation_from_row(_lock_reservation(connection, reservation_id))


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
    client_order_id: str,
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
    qty = _qty(quantity)
    payload = sha256_hex(
        "|".join(
            (
                handoff_id,
                trigger_kind,
                reservation_id,
                exit_kind,
                format(qty, "f"),
                coverage_group or "",
                client_order_id,
                account_binding,
            )
        )
    )
    arbitration_id = canonical_token("arb", f"{handoff_id}|{trigger_kind}|{reservation_id}")
    existing = _one(
        connection,
        "SELECT * FROM lane4a_exit_arbitrations WHERE arbitration_id = :id",
        {"id": arbitration_id},
    )
    if existing is not None:
        stored = existing.get("payload_digest")
        if stored not in {None, ""} and str(stored) != payload:
            raise TradeCompletionDurabilityConflict("ARBITRATION_CONFLICT")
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
            client_order_id=client_order_id,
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
        "arbitration_id, handoff_id, trigger_kind, winner_reservation_id, outcome, recorded_at, "
        "payload_digest) VALUES ("
        ":id, :handoff, :trigger, :winner, :outcome, :recorded_at, :digest)",
        {
            "id": arbitration_id,
            "handoff": handoff_id,
            "trigger": trigger_kind,
            "winner": winner,
            "outcome": outcome,
            "recorded_at": recorded_at,
            "digest": payload,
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
    allow_frozen: bool = False,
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
    if bool(row.get("execution_frozen")) and not allow_frozen:
        raise TradeCompletionDurabilityRejected("EXECUTION_FROZEN")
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


def _lock_reservation_after_handoff(
    connection: Connection, reservation_id: str
) -> dict[str, object]:
    found = _one(
        connection,
        "SELECT handoff_id FROM lane4a_exit_reservations WHERE reservation_id = :id",
        {"id": reservation_id},
    )
    if found is None:
        raise TradeCompletionDurabilityRejected("EXIT_RESERVATION_ABSENT")
    _lock_handoff(connection, str(found["handoff_id"]))
    _lock_accounting(connection, str(found["handoff_id"]))
    row = _lock_reservation(connection, reservation_id)
    if str(row["handoff_id"]) != str(found["handoff_id"]):
        raise TradeCompletionDurabilityRejected("EXIT_RESERVATION_ABSENT")
    return row


def _require_bound_exit(
    connection: Connection, handoff_id: str, event: FillEvent
) -> dict[str, object]:
    if event.reservation_id is None or event.reservation_id.strip() == "":
        raise TradeCompletionDurabilityRejected("EXIT_RESERVATION_REQUIRED")
    row = _lock_reservation(connection, event.reservation_id)
    if str(row["handoff_id"]) != handoff_id:
        raise TradeCompletionDurabilityRejected("EXIT_RESERVATION_ABSENT")
    if str(row.get("account_binding") or "") != event.account_binding:
        raise TradeCompletionDurabilityRejected("ACCOUNT_BINDING_MISMATCH")
    if str(row.get("client_order_id") or "") != event.client_order_id:
        raise TradeCompletionDurabilityRejected("BROKER_IDENTITY_CONFLICT")
    bound = row.get("broker_order_id")
    if bound in {None, ""}:
        raise TradeCompletionDurabilityRejected("BROKER_ORDER_UNBOUND")
    if str(bound) != event.broker_order_id:
        raise TradeCompletionDurabilityRejected("BROKER_IDENTITY_CONFLICT")
    if str(row["state"]) not in _FILLABLE_RESERVATION:
        raise TradeCompletionDurabilityRejected("EXIT_INTENT_TERMINAL")
    return row


def _lock_or_create_order(
    connection: Connection,
    *,
    handoff_id: str,
    account_binding: str,
    broker_order_id: str,
    client_order_id: str,
    role: str,
    reservation_id: str | None,
    claim_generation: int,
) -> dict[str, object]:
    foreign = _one(
        connection,
        "SELECT handoff_id, client_order_id FROM lane4a_broker_order_accounting "
        "WHERE account_binding = :account AND broker_order_id = :broker AND role = :role "
        "FOR UPDATE",
        {"account": account_binding, "broker": broker_order_id, "role": role},
    )
    if foreign is not None and str(foreign["handoff_id"]) != handoff_id:
        raise TradeCompletionDurabilityConflict("BROKER_IDENTITY_CONFLICT")
    row = _one(
        connection,
        "SELECT * FROM lane4a_broker_order_accounting WHERE handoff_id = :handoff "
        "AND broker_order_id = :broker AND role = :role FOR UPDATE",
        {"handoff": handoff_id, "broker": broker_order_id, "role": role},
    )
    if row is not None:
        if str(row["client_order_id"]) != client_order_id:
            raise TradeCompletionDurabilityConflict("BROKER_IDENTITY_CONFLICT")
        if reservation_id and str(row.get("reservation_id") or "") not in {"", reservation_id}:
            raise TradeCompletionDurabilityConflict("BROKER_IDENTITY_CONFLICT")
        return row
    _execute(
        connection,
        "INSERT INTO lane4a_broker_order_accounting ("
        "handoff_id, account_binding, broker_order_id, client_order_id, role, reservation_id, "
        "accepted_cumulative_qty, claim_generation) VALUES ("
        ":handoff, :account, :broker, :client, :role, :reservation, '0', :generation)",
        {
            "handoff": handoff_id,
            "account": account_binding,
            "broker": broker_order_id,
            "client": client_order_id,
            "role": role,
            "reservation": reservation_id,
            "generation": claim_generation,
        },
    )
    loaded = _one(
        connection,
        "SELECT * FROM lane4a_broker_order_accounting WHERE handoff_id = :handoff "
        "AND broker_order_id = :broker AND role = :role FOR UPDATE",
        {"handoff": handoff_id, "broker": broker_order_id, "role": role},
    )
    if loaded is None:
        raise TradeCompletionDurabilityUnavailable()
    return loaded


def _apply_bound_exit_fill(
    connection: Connection, reservation: dict[str, object] | None, delta: Decimal
) -> None:
    if reservation is None:
        raise TradeCompletionDurabilityRejected("EXIT_RESERVATION_REQUIRED")
    remaining = _qty(reservation["quantity"])
    filled = _qty(reservation.get("filled_quantity") or "0")
    consumed = delta if delta <= remaining else remaining
    next_remaining = remaining - consumed
    next_filled = filled + delta
    state = "FILLED" if next_remaining == 0 else str(reservation["state"])
    _execute(
        connection,
        "UPDATE lane4a_exit_reservations SET quantity = :qty, filled_quantity = :filled, "
        "state = :state WHERE reservation_id = :id",
        {
            "qty": format(next_remaining, "f"),
            "filled": format(next_filled, "f"),
            "state": state,
            "id": reservation["reservation_id"],
        },
    )


def _outstanding_reservations(connection: Connection, handoff_id: str) -> Decimal:
    rows = connection.execute(
        text(
            "SELECT quantity, coverage_group, state, coverage_verified "
            "FROM lane4a_exit_reservations WHERE handoff_id = :id "
            "ORDER BY reservation_id FOR UPDATE"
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
        verified = bool(row.get("coverage_verified"))
        if group and verified:
            key = str(group)
            grouped[key] = max(grouped.get(key, Decimal("0")), qty)
        else:
            total += qty
    return total + sum(grouped.values(), Decimal("0"))


def _load_native_oco_evidence(
    connection: Connection, handoff_id: str, coverage_group: str
) -> dict[str, object] | None:
    return _one(
        connection,
        "SELECT * FROM lane4a_native_oco_evidence "
        "WHERE handoff_id = :handoff AND coverage_group = :coverage",
        {"handoff": handoff_id, "coverage": coverage_group},
    )


def _native_oco_allows_reservation(
    connection: Connection,
    handoff_id: str,
    *,
    reservation_id: str,
    coverage_group: str | None,
    account_binding: str,
    client_order_id: str,
) -> bool:
    if coverage_group is None or coverage_group.strip() == "":
        return False
    evidence = _load_native_oco_evidence(connection, handoff_id, coverage_group)
    if evidence is None:
        return False
    if str(evidence["account_binding"]) != account_binding:
        return False
    pair = {
        str(evidence["reservation_id_a"]): str(evidence["client_order_id_a"]),
        str(evidence["reservation_id_b"]): str(evidence["client_order_id_b"]),
    }
    if pair.get(reservation_id) != client_order_id:
        return False
    rows = connection.execute(
        text(
            "SELECT reservation_id FROM lane4a_exit_reservations "
            "WHERE handoff_id = :id AND coverage_group = :coverage"
        ),
        {"id": handoff_id, "coverage": coverage_group},
    ).mappings().all()
    members = {str(row["reservation_id"]) for row in rows}
    members.add(reservation_id)
    return members <= set(pair) and len(members) <= 2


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
            "SELECT quantity, state, coverage_verified FROM lane4a_exit_reservations "
            "WHERE handoff_id = :id AND coverage_group = :coverage"
        ),
        {"id": handoff_id, "coverage": coverage_group},
    ).mappings().all()
    verified = any(bool(row.get("coverage_verified")) for row in rows)
    if not verified:
        return current + quantity
    group_qty = Decimal("0")
    for row in rows:
        if str(row["state"]) in _ACTIVE_RESERVATION:
            group_qty = max(group_qty, _qty(row["quantity"]))
    if group_qty == 0:
        return current + quantity
    if quantity > group_qty:
        return current - group_qty + quantity
    return current


def _freeze_discrepancy(
    connection: Connection,
    handoff_id: str,
    kind: str,
    payload: dict[str, object],
    recorded_at: datetime,
) -> None:
    discrepancy_id = canonical_token("disc", f"{handoff_id}|{kind}|{payload}")
    existing = _one(
        connection,
        "SELECT discrepancy_id FROM lane4a_accounting_discrepancies WHERE discrepancy_id = :id",
        {"id": discrepancy_id},
    )
    if existing is None:
        _execute(
            connection,
            "INSERT INTO lane4a_accounting_discrepancies ("
            "discrepancy_id, handoff_id, kind, payload, recorded_at) "
            "VALUES (:id, :handoff, :kind, CAST(:payload AS JSONB), :recorded_at)",
            {
                "id": discrepancy_id,
                "handoff": handoff_id,
                "kind": kind,
                "payload": json.dumps(payload, sort_keys=True),
                "recorded_at": recorded_at,
            },
        )
    _execute(
        connection,
        "UPDATE lane4a_execution_handoffs SET execution_frozen = TRUE WHERE handoff_id = :id",
        {"id": handoff_id},
    )


def _write_accounting(
    connection: Connection,
    handoff_id: str,
    requested: Decimal,
    entry: Decimal,
    exit_fills: Decimal,
    reserved: Decimal,
    revision: int,
    *,
    allow_over_reserved: bool = False,
) -> None:
    if entry > requested or exit_fills > entry:
        raise TradeCompletionDurabilityRejected("QUANTITY_CONSERVATION_FAILED")
    if reserved > (entry - exit_fills) and not allow_over_reserved:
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
        "cumulative_qty, incremental_qty, observed_at, payload_digest, applied, "
        "account_binding, reservation_id, fill_price, fill_value) "
        "VALUES (:id, :handoff, :broker, :client, :role, :cum, :inc, :observed, "
        ":digest, :applied, :account, :reservation, :price, :value)",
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
            "account": event.account_binding,
            "reservation": event.reservation_id,
            "price": None if event.fill_price is None else format(event.fill_price, "f"),
            "value": (
                None
                if event.fill_price is None
                else format(delta * event.fill_price, "f")
            ),
        },
    )


def _reservation_from_row(row: dict[str, object]) -> ExitReservation:
    coverage = row["coverage_group"]
    original = row.get("original_quantity")
    filled = row.get("filled_quantity")
    client = row.get("client_order_id")
    broker = row.get("broker_order_id")
    return ExitReservation(
        reservation_id=str(row["reservation_id"]),
        handoff_id=str(row["handoff_id"]),
        exit_kind=str(row["exit_kind"]),
        quantity=_qty(row["quantity"]),
        state=str(row["state"]),
        coverage_group=None if coverage is None else str(coverage),
        client_order_id=None if client in {None, ""} else str(client),
        broker_order_id=None if broker in {None, ""} else str(broker),
        original_quantity=None if original in {None, ""} else _qty(original),
        filled_quantity=None if filled in {None, ""} else _qty(filled),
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
