"""Lane 2A durability port. Synthetic stores are testing-only.

Lane 2A consumes a previously admitted, independently authenticated durable
handoff. Fixture seeding is not lifecycle admission authority.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Protocol

from swingtrade.lane2a.accounting import PositionAccounting
from swingtrade.lane2a.contract import (
    ApprovedTradeHandoff,
    envelope_digest,
    lane3a_economics_digest,
)
from swingtrade.lane2a.errors import Lane2ARejected


@dataclass(frozen=True)
class ApprovalReceipt:
    approval_identity: str
    approval_request_id: str
    approval_receipt_digest: str
    source_instruction_id: str
    completion_revision: int
    envelope_digest: str
    upstream_digest: str
    campaign_id: str
    account_id: str
    authenticated: bool
    attended_confirmation: bool
    durable_approval: bool
    revoked: bool = False


@dataclass
class DurableTradeRecord:
    handoff: ApprovedTradeHandoff
    admission_id: str
    outbox_id: str
    economics_digest: str
    upstream_digest: str
    campaign_id: str
    account_id: str
    lease_owner: str | None = None
    claim_generation: int = 0
    pre_dispatch_committed: bool = False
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
    accounting: PositionAccounting = field(
        default_factory=lambda: PositionAccounting(requested_entry_qty=Decimal("0"))
    )
    blocked_reason: str | None = None
    known_child_ids: dict[str, str] = field(default_factory=dict)
    known_parent_id: str | None = None
    terminal_closure_confirmed: bool = False


class DurabilityPort(Protocol):
    """Typed consumption port. Implementations must not mint approval."""

    def require_authenticated_approval(self, handoff: ApprovedTradeHandoff) -> ApprovalReceipt: ...

    def require_admitted_handoff(self, handoff: ApprovedTradeHandoff) -> DurableTradeRecord: ...

    def require_admitted(self, handoff: ApprovedTradeHandoff) -> DurableTradeRecord: ...

    def claim_outbox(
        self, handoff: ApprovedTradeHandoff, *, lease_owner: str
    ) -> DurableTradeRecord: ...

    def persist_pre_dispatch(
        self, instruction_id: str, *, client_order_id: str
    ) -> DurableTradeRecord: ...

    def persist_ack(self, instruction_id: str, payload: dict[str, object]) -> None: ...

    def persist_state(self, instruction_id: str, **kwargs: object) -> DurableTradeRecord: ...

    def record_exit_intent(self, instruction_id: str, intent_id: str, state: str) -> None: ...

    def restart_view(self, instruction_id: str) -> DurableTradeRecord: ...


class SyntheticDurabilityPort:
    """In-memory fixture store. Not PostgreSQL and not production proof."""

    synthetic_boundary = True

    def __init__(self) -> None:
        self.approvals: dict[str, ApprovalReceipt] = {}
        self.admissions: dict[str, str] = {}
        self.outbox: dict[str, str] = {}
        self.records: dict[str, DurableTradeRecord] = {}
        self.idempotency: dict[str, str] = {}
        self.acks: dict[str, dict[str, object]] = {}

    def seed_fixture(self, handoff: ApprovedTradeHandoff) -> DurableTradeRecord:
        """Create a trusted fixture receipt and admission. Testing only."""

        existing = self.records.get(handoff.source_instruction_id)
        digest = envelope_digest(handoff)
        upstream = lane3a_economics_digest(handoff)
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
        if handoff.outbox_delivery_id in self.outbox:
            owner = self.outbox[handoff.outbox_delivery_id]
            if owner != handoff.source_instruction_id:
                raise Lane2ARejected("OUTBOX_DELIVERY_REQUIRED")
        receipt = ApprovalReceipt(
            approval_identity=handoff.approval_identity,
            approval_request_id=handoff.approval_request_id,
            approval_receipt_digest=handoff.approval_receipt_digest,
            source_instruction_id=handoff.source_instruction_id,
            completion_revision=handoff.completion_revision,
            envelope_digest=digest,
            upstream_digest=upstream,
            campaign_id=handoff.campaign_id,
            account_id=handoff.account_id,
            authenticated=True,
            attended_confirmation=True,
            durable_approval=True,
        )
        self.approvals[handoff.approval_identity] = receipt
        self.admissions[handoff.durable_admission_id] = handoff.source_instruction_id
        self.outbox[handoff.outbox_delivery_id] = handoff.source_instruction_id
        self.idempotency[handoff.broker_idempotency_identity] = handoff.source_instruction_id
        record = DurableTradeRecord(
            handoff=handoff,
            admission_id=handoff.durable_admission_id,
            outbox_id=handoff.outbox_delivery_id,
            economics_digest=digest,
            upstream_digest=upstream,
            campaign_id=handoff.campaign_id,
            account_id=handoff.account_id,
            remaining_qty=Decimal("0"),
            revision=handoff.completion_revision,
            accounting=PositionAccounting(requested_entry_qty=handoff.quantity),
        )
        self.records[handoff.source_instruction_id] = record
        return record

    def admit(self, handoff: ApprovedTradeHandoff) -> DurableTradeRecord:
        """Compatibility alias for fixture seeding. Lifecycle must not call this."""

        return self.seed_fixture(handoff)

    def require_authenticated_approval(self, handoff: ApprovedTradeHandoff) -> ApprovalReceipt:
        receipt = self.approvals.get(handoff.approval_identity)
        if receipt is None:
            raise Lane2ARejected("DURABLE_APPROVAL_REQUIRED")
        if receipt.revoked:
            raise Lane2ARejected("APPROVAL_REVOKED")
        if not receipt.authenticated or not receipt.durable_approval:
            raise Lane2ARejected("INSTRUCTION_UNAUTHENTICATED")
        if not receipt.attended_confirmation:
            raise Lane2ARejected("ATTENDED_CONFIRMATION_REQUIRED")
        if receipt.approval_receipt_digest != handoff.approval_receipt_digest:
            raise Lane2ARejected("APPROVAL_RECEIPT_CONFLICT")
        if receipt.approval_request_id != handoff.approval_request_id:
            raise Lane2ARejected("APPROVAL_RECEIPT_CONFLICT")
        if receipt.source_instruction_id != handoff.source_instruction_id:
            raise Lane2ARejected("APPROVAL_RECEIPT_CONFLICT")
        if receipt.completion_revision != handoff.completion_revision:
            raise Lane2ARejected("APPROVAL_REVISION_CONFLICT")
        if receipt.envelope_digest != envelope_digest(handoff):
            raise Lane2ARejected("APPROVAL_REVISION_CONFLICT")
        if receipt.upstream_digest != lane3a_economics_digest(handoff):
            raise Lane2ARejected("UPSTREAM_DIGEST_MISMATCH")
        if receipt.campaign_id != handoff.campaign_id or receipt.account_id != handoff.account_id:
            raise Lane2ARejected("CAMPAIGN_IDENTITY_REQUIRED")
        return receipt

    def require_admitted_handoff(self, handoff: ApprovedTradeHandoff) -> DurableTradeRecord:
        self.require_authenticated_approval(handoff)
        record = self.records.get(handoff.source_instruction_id)
        if record is None:
            raise Lane2ARejected("DURABLE_ADMISSION_REQUIRED")
        if record.admission_id != handoff.durable_admission_id:
            raise Lane2ARejected("DURABLE_ADMISSION_REQUIRED")
        if record.outbox_id != handoff.outbox_delivery_id:
            raise Lane2ARejected("OUTBOX_DELIVERY_REQUIRED")
        if self.admissions.get(handoff.durable_admission_id) != handoff.source_instruction_id:
            raise Lane2ARejected("DURABLE_ADMISSION_REQUIRED")
        if self.outbox.get(handoff.outbox_delivery_id) != handoff.source_instruction_id:
            raise Lane2ARejected("OUTBOX_DELIVERY_REQUIRED")
        if record.economics_digest != envelope_digest(handoff):
            raise Lane2ARejected("APPROVAL_REVISION_CONFLICT")
        if record.campaign_id != handoff.campaign_id or record.account_id != handoff.account_id:
            raise Lane2ARejected("CAMPAIGN_IDENTITY_REQUIRED")
        if record.handoff.broker_idempotency_identity != handoff.broker_idempotency_identity:
            raise Lane2ARejected("IDEMPOTENCY_IDENTITY_REQUIRED")
        return record

    def require_admitted(self, handoff: ApprovedTradeHandoff) -> DurableTradeRecord:
        return self.require_admitted_handoff(handoff)

    def claim_outbox(
        self, handoff: ApprovedTradeHandoff, *, lease_owner: str
    ) -> DurableTradeRecord:
        record = self.require_admitted_handoff(handoff)
        if lease_owner == "":
            raise Lane2ARejected("OUTBOX_DELIVERY_REQUIRED")
        if record.lease_owner not in {None, lease_owner}:
            raise Lane2ARejected("OUTBOX_LEASE_HELD")
        record.lease_owner = lease_owner
        record.claim_generation += 1
        return record

    def persist_pre_dispatch(
        self, instruction_id: str, *, client_order_id: str
    ) -> DurableTradeRecord:
        record = self.records[instruction_id]
        if record.client_order_id not in {None, client_order_id}:
            raise Lane2ARejected("BROKER_IDENTITY_CONFLICT")
        record.client_order_id = client_order_id
        record.entry_state = "PREPARED"
        record.pre_dispatch_committed = True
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
        blocked_reason: str | None = None,
        terminal_closure_confirmed: bool | None = None,
        fill_event_id: str | None = None,
        broker_order_id: str | None = None,
        role: str | None = None,
        reservation_id: str | None = None,
        bound_client_order_id: str | None = None,
        bound_broker_order_id: str | None = None,
        cumulative_qty: Decimal | None = None,
        fill_price: object | None = None,
    ) -> DurableTradeRecord:
        del (
            fill_event_id,
            broker_order_id,
            role,
            reservation_id,
            bound_client_order_id,
            bound_broker_order_id,
            cumulative_qty,
            fill_price,
        )
        record = self.records[instruction_id]
        record.entry_state = entry_state
        if protection_state is not None:
            record.protection_state = protection_state
        if filled_qty is not None:
            if filled_qty < record.filled_qty:
                raise Lane2ARejected("FILL_NOT_MONOTONIC")
            record.filled_qty = filled_qty
        if remaining_qty is not None:
            record.remaining_qty = remaining_qty
        if last_outcome is not None:
            record.last_outcome = last_outcome
        if client_order_id is not None:
            if record.client_order_id not in {None, client_order_id}:
                raise Lane2ARejected("BROKER_IDENTITY_CONFLICT")
            record.client_order_id = client_order_id
        if broker_entry_id is not None:
            record.broker_entry_id = broker_entry_id
        if closed is not None:
            record.closed = closed
        if blocked_reason is not None:
            record.blocked_reason = blocked_reason
        if terminal_closure_confirmed is not None:
            record.terminal_closure_confirmed = terminal_closure_confirmed
        record.accounting.requested_entry_qty = record.handoff.quantity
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
