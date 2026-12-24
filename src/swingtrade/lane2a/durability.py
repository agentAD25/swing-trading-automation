"""Synthetic Lane 4A durability port. Not PostgreSQL schema and not production proof."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from swingtrade.lane2a.contract import ApprovedTradeHandoff
from swingtrade.lane2a.errors import Lane2ARejected


@dataclass
class DurableTradeRecord:
    handoff: ApprovedTradeHandoff
    admission_id: str
    outbox_id: str
    economics_digest: str
    entry_state: str = "PREPARED"
    protection_state: str = "UNPROTECTED"
    filled_qty: Decimal = Decimal("0")
    remaining_qty: Decimal = Decimal("0")
    broker_entry_id: str | None = None
    client_order_id: str | None = None
    last_outcome: str = "NONE"
    exit_intents: dict[str, str] = field(default_factory=dict)
    closed: bool = False
    revision: int = 1


class SyntheticDurabilityPort:
    """In-memory durable handoff, admission, outbox, and lifecycle store."""

    synthetic_boundary = True

    def __init__(self) -> None:
        self.approvals: dict[str, ApprovedTradeHandoff] = {}
        self.admissions: dict[str, str] = {}
        self.outbox: dict[str, str] = {}
        self.records: dict[str, DurableTradeRecord] = {}
        self.idempotency: dict[str, str] = {}
        self.acks: dict[str, dict[str, object]] = {}

    def admit(self, handoff: ApprovedTradeHandoff) -> DurableTradeRecord:
        existing = self.records.get(handoff.source_instruction_id)
        digest = handoff.economics_digest()
        if existing is not None:
            if existing.economics_digest != digest:
                raise Lane2ARejected("APPROVAL_REVISION_CONFLICT")
            if existing.handoff.completion_revision != handoff.completion_revision:
                raise Lane2ARejected("APPROVAL_REVISION_CONFLICT")
            return existing
        prior = self.idempotency.get(handoff.broker_idempotency_identity)
        if prior is not None and prior != handoff.source_instruction_id:
            raise Lane2ARejected("DUPLICATE_INSTRUCTION")
        if handoff.durable_admission_id in self.admissions:
            owner = self.admissions[handoff.durable_admission_id]
            if owner != handoff.source_instruction_id:
                raise Lane2ARejected("DUPLICATE_INSTRUCTION")
        self.approvals[handoff.approval_identity] = handoff
        self.admissions[handoff.durable_admission_id] = handoff.source_instruction_id
        self.outbox[handoff.outbox_delivery_id] = handoff.source_instruction_id
        self.idempotency[handoff.broker_idempotency_identity] = handoff.source_instruction_id
        record = DurableTradeRecord(
            handoff=handoff,
            admission_id=handoff.durable_admission_id,
            outbox_id=handoff.outbox_delivery_id,
            economics_digest=digest,
            remaining_qty=handoff.quantity,
            revision=handoff.completion_revision,
        )
        self.records[handoff.source_instruction_id] = record
        return record

    def require_admitted(self, handoff: ApprovedTradeHandoff) -> DurableTradeRecord:
        record = self.records.get(handoff.source_instruction_id)
        if record is None:
            raise Lane2ARejected("DURABLE_ADMISSION_REQUIRED")
        if record.admission_id != handoff.durable_admission_id:
            raise Lane2ARejected("DURABLE_ADMISSION_REQUIRED")
        if record.outbox_id != handoff.outbox_delivery_id:
            raise Lane2ARejected("OUTBOX_DELIVERY_REQUIRED")
        if record.economics_digest != handoff.economics_digest():
            raise Lane2ARejected("APPROVAL_REVISION_CONFLICT")
        return record

    def persist_ack(self, instruction_id: str, payload: dict[str, object]) -> None:
        self.acks[instruction_id] = dict(payload)

    def persist_state(
        self,
        instruction_id: str,
        *,
        entry_state: str,
        protection_state: str | None = None,
        filled_qty: Decimal | None = None,
        remaining_qty: Decimal | None = None,
        last_outcome: str | None = None,
        client_order_id: str | None = None,
        broker_entry_id: str | None = None,
        closed: bool | None = None,
    ) -> DurableTradeRecord:
        record = self.records[instruction_id]
        record.entry_state = entry_state
        if protection_state is not None:
            record.protection_state = protection_state
        if filled_qty is not None:
            record.filled_qty = filled_qty
        if remaining_qty is not None:
            record.remaining_qty = remaining_qty
        if last_outcome is not None:
            record.last_outcome = last_outcome
        if client_order_id is not None:
            record.client_order_id = client_order_id
        if broker_entry_id is not None:
            record.broker_entry_id = broker_entry_id
        if closed is not None:
            record.closed = closed
        return record

    def record_exit_intent(self, instruction_id: str, intent_id: str, state: str) -> None:
        record = self.records[instruction_id]
        prior = record.exit_intents.get(intent_id)
        if prior in {"FILLED", "CANCELED", "CLOSED"} and state != prior:
            raise Lane2ARejected("EXIT_INTENT_TERMINAL")
        record.exit_intents[intent_id] = state

    def restart_view(self, instruction_id: str) -> DurableTradeRecord:
        record = self.records.get(instruction_id)
        if record is None:
            raise Lane2ARejected("DURABLE_ADMISSION_REQUIRED")
        return record


def require_fresh_observation(
    observed_at: datetime, *, now: datetime, max_age_seconds: int
) -> None:
    age = (now - observed_at).total_seconds()
    if age < 0 or age > max_age_seconds:
        raise Lane2ARejected("OBSERVATION_STALE")
