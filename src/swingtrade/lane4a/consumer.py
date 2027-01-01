"""Typed Lane 2A consumption interface for Lane 4A durability.

The caller owns the connection and commit. This module does not submit
orders, open sockets, or treat a caller account identifier as authentication.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy.engine import Connection

from swingtrade.lane4a.accounting import (
    ArbitrationResult,
    ExitObservation,
    ExitReservation,
    FillApplyResult,
    FillEvent,
    NativeOcoEvidence,
    PositionSnapshot,
    arbitrate_exit,
    begin_cancel_replace,
    bind_exit_broker_order,
    mark_exit_unknown,
    read_position,
    record_coverage_evidence,
    record_exit_observation,
    record_fill_event,
    record_native_oco_evidence,
    release_exit_reservation,
    reserve_exit,
)
from swingtrade.lane4a.admission import (
    AdmissionResult,
    OperationalGrant,
    admit_handoff,
    admit_protected_handoff,
    load_existing_admission,
)
from swingtrade.lane4a.capacity import ClosingCapacityView, inspect_closing_capacity
from swingtrade.lane4a.errors import TradeCompletionDurabilityRejected
from swingtrade.lane4a.handoff import (
    HandoffClaim,
    claim_handoff,
    claim_reconciliation,
    consume_handoff,
    note_submission,
    record_unknown_broker_outcome,
    recover_handoff,
)
from swingtrade.lane4a.protected_lifecycle import (
    BrokerOrderAccountingView,
    FreshProcessLifecycleView,
    ProtectedLifecycleView,
    bind_parent_broker_order,
    confirm_terminal_agreement,
    read_broker_order_accounting,
    read_fill_economics,
    reconstruct_fresh_process_lifecycle,
    reconstruct_protected_lifecycle,
    record_broker_position_observation,
    record_protection_event,
)
from swingtrade.lane4a.protection import ProtectedPlanResult, persist_protected_plan
from swingtrade.lane4a.store import (
    ApprovalSnapshot,
    load_economics,
    load_handoff_account,
    load_request,
)
from swingtrade.lane4a.types import (
    AUTHORIZES_SUBMISSION,
    CONTRACT_VERSION,
    PAPER_ENVIRONMENT,
    PAPER_HOST,
    TRUST_BOUNDARY,
)


@dataclass(frozen=True)
class ConsumerContract:
    contract_version: str
    authorizes_submission: bool
    trust_boundary: str
    operational_permission_required: bool


@dataclass(frozen=True)
class AdmittedHandoffView:
    approval: ApprovalSnapshot
    admission: AdmissionResult
    economics_digest: str
    account_binding: str
    campaign_id: str
    authorizes_submission: bool


def consumer_contract() -> ConsumerContract:
    return ConsumerContract(
        contract_version=CONTRACT_VERSION,
        authorizes_submission=AUTHORIZES_SUBMISSION,
        trust_boundary=TRUST_BOUNDARY,
        operational_permission_required=True,
    )


def require_authenticated_approval(
    connection: Connection, approval_request_id: str
) -> ApprovalSnapshot:
    current = load_request(connection, approval_request_id)
    if current is None:
        raise TradeCompletionDurabilityRejected("REQUEST_ABSENT")
    if current.approval_receipt_id is None or not current.attended_confirmed:
        raise TradeCompletionDurabilityRejected("DURABLE_APPROVAL_REQUIRED")
    if current.revoked:
        raise TradeCompletionDurabilityRejected("APPROVAL_REVOKED")
    return current


def require_existing_admission(
    connection: Connection,
    approval_request_id: str,
    *,
    grant: OperationalGrant,
) -> AdmittedHandoffView:
    """Return an existing admission. Never creates one."""

    approval = require_authenticated_approval(connection, approval_request_id)
    admission = load_existing_admission(connection, approval_request_id)
    economics = load_economics(connection, approval_request_id, approval.completion_revision)
    if economics is None:
        raise TradeCompletionDurabilityRejected("ECONOMICS_ABSENT")
    stored = load_handoff_account(connection, admission.handoff_id)
    if stored["account_binding"] != grant.account_binding:
        raise TradeCompletionDurabilityRejected("ACCOUNT_BINDING_MISMATCH")
    if stored["campaign_id"] != grant.campaign_id:
        raise TradeCompletionDurabilityRejected("CAMPAIGN_BINDING_MISMATCH")
    if grant.environment != PAPER_ENVIRONMENT or grant.host != PAPER_HOST:
        raise TradeCompletionDurabilityRejected("HOST_DENIED")
    return AdmittedHandoffView(
        approval=approval,
        admission=admission,
        economics_digest=str(economics["economics_digest"]),
        account_binding=stored["account_binding"],
        campaign_id=stored["campaign_id"],
        authorizes_submission=False,
    )


def admit_protected_developmental_handoff(
    connection: Connection,
    approval_request_id: str,
    *,
    grant: OperationalGrant,
    recorded_at: datetime,
    event_id: str,
    max_notional: str | None = None,
    authorization_ref: str | None = None,
) -> AdmittedHandoffView:
    """Isolated protected admission. This is not operational submission authority."""

    approval = require_authenticated_approval(connection, approval_request_id)
    admission = admit_protected_handoff(
        connection,
        approval_request_id,
        grant=grant,
        recorded_at=recorded_at,
        event_id=event_id,
        max_notional=max_notional,
        authorization_ref=authorization_ref,
    )
    economics = load_economics(connection, approval_request_id, approval.completion_revision)
    if economics is None:
        raise TradeCompletionDurabilityRejected("ECONOMICS_ABSENT")
    stored = load_handoff_account(connection, admission.handoff_id)
    if stored["account_binding"] != grant.account_binding:
        raise TradeCompletionDurabilityRejected("ACCOUNT_BINDING_MISMATCH")
    if stored["campaign_id"] != grant.campaign_id:
        raise TradeCompletionDurabilityRejected("CAMPAIGN_BINDING_MISMATCH")
    return AdmittedHandoffView(
        approval=approval,
        admission=admission,
        economics_digest=str(economics["economics_digest"]),
        account_binding=stored["account_binding"],
        campaign_id=stored["campaign_id"],
        authorizes_submission=False,
    )


def require_admitted_handoff(
    connection: Connection,
    approval_request_id: str,
    *,
    grant: OperationalGrant,
    recorded_at: datetime,
    event_id: str,
) -> AdmittedHandoffView:
    approval = require_authenticated_approval(connection, approval_request_id)
    admission = admit_handoff(
        connection,
        approval_request_id,
        grant=grant,
        recorded_at=recorded_at,
        event_id=event_id,
    )
    economics = load_economics(connection, approval_request_id, approval.completion_revision)
    if economics is None:
        raise TradeCompletionDurabilityRejected("ECONOMICS_ABSENT")
    stored = load_handoff_account(connection, admission.handoff_id)
    if stored["account_binding"] != grant.account_binding:
        raise TradeCompletionDurabilityRejected("ACCOUNT_BINDING_MISMATCH")
    if stored["campaign_id"] != grant.campaign_id:
        raise TradeCompletionDurabilityRejected("CAMPAIGN_BINDING_MISMATCH")
    return AdmittedHandoffView(
        approval=approval,
        admission=admission,
        economics_digest=str(economics["economics_digest"]),
        account_binding=stored["account_binding"],
        campaign_id=stored["campaign_id"],
        authorizes_submission=False,
    )


def claim_exclusive_attempt(
    connection: Connection,
    handoff_id: str,
    *,
    lease_owner: str,
    now: datetime,
    lease_seconds: int = 30,
) -> HandoffClaim:
    return claim_handoff(
        connection,
        handoff_id,
        lease_owner=lease_owner,
        now=now,
        lease_seconds=lease_seconds,
    )


def claim_reconciliation_attempt(
    connection: Connection,
    handoff_id: str,
    *,
    lease_owner: str,
    now: datetime,
    lease_seconds: int = 30,
) -> HandoffClaim:
    return claim_reconciliation(
        connection,
        handoff_id,
        lease_owner=lease_owner,
        now=now,
        lease_seconds=lease_seconds,
    )


def persist_pre_dispatch(
    connection: Connection,
    handoff_id: str,
    *,
    lease_owner: str,
    claim_generation: int,
    now: datetime,
) -> HandoffClaim:
    return note_submission(
        connection,
        handoff_id,
        lease_owner=lease_owner,
        claim_generation=claim_generation,
        now=now,
    )


def persist_unknown(
    connection: Connection,
    handoff_id: str,
    *,
    lease_owner: str,
    claim_generation: int,
    now: datetime,
) -> HandoffClaim:
    return record_unknown_broker_outcome(
        connection,
        handoff_id,
        lease_owner=lease_owner,
        claim_generation=claim_generation,
        now=now,
    )


def persist_fill_event(
    connection: Connection,
    handoff_id: str,
    event: FillEvent,
    *,
    lease_owner: str,
    claim_generation: int,
    now: datetime,
) -> FillApplyResult:
    return record_fill_event(
        connection,
        handoff_id,
        event,
        lease_owner=lease_owner,
        claim_generation=claim_generation,
        now=now,
    )


def reserve_exit_quantity(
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
    return reserve_exit(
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


def bind_exit_order(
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
    return bind_exit_broker_order(
        connection,
        reservation_id,
        broker_order_id=broker_order_id,
        client_order_id=client_order_id,
        account_binding=account_binding,
        lease_owner=lease_owner,
        claim_generation=claim_generation,
        now=now,
    )


def persist_exit_observation(
    connection: Connection,
    observation: ExitObservation,
    *,
    lease_owner: str,
    claim_generation: int,
    now: datetime,
) -> ExitObservation:
    return record_exit_observation(
        connection,
        observation,
        lease_owner=lease_owner,
        claim_generation=claim_generation,
        now=now,
    )


def persist_native_oco_evidence(
    connection: Connection,
    evidence: NativeOcoEvidence,
    *,
    lease_owner: str,
    claim_generation: int,
    now: datetime,
) -> NativeOcoEvidence:
    return record_native_oco_evidence(
        connection,
        evidence,
        lease_owner=lease_owner,
        claim_generation=claim_generation,
        now=now,
    )


def persist_coverage_evidence(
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
    record_coverage_evidence(
        connection,
        handoff_id,
        coverage_group=coverage_group,
        reservation_ids=reservation_ids,
        account_binding=account_binding,
        lease_owner=lease_owner,
        claim_generation=claim_generation,
        now=now,
    )


def start_cancel_replace(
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
    return begin_cancel_replace(
        connection,
        reservation_id,
        replacement_reservation_id=replacement_reservation_id,
        replacement_client_order_id=replacement_client_order_id,
        account_binding=account_binding,
        lease_owner=lease_owner,
        claim_generation=claim_generation,
        recorded_at=recorded_at,
        now=now,
    )


def hold_unknown_exit(
    connection: Connection,
    reservation_id: str,
    *,
    account_binding: str,
    lease_owner: str,
    claim_generation: int,
    now: datetime,
) -> ExitReservation:
    return mark_exit_unknown(
        connection,
        reservation_id,
        account_binding=account_binding,
        lease_owner=lease_owner,
        claim_generation=claim_generation,
        now=now,
    )


def release_exit(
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
    return release_exit_reservation(
        connection,
        reservation_id,
        account_binding=account_binding,
        lease_owner=lease_owner,
        claim_generation=claim_generation,
        reason=reason,
        now=now,
        observation_id=observation_id,
    )


def arbitrate_competing_exit(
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
    return arbitrate_exit(
        connection,
        handoff_id,
        trigger_kind=trigger_kind,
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


def read_position_accounting(
    connection: Connection, handoff_id: str
) -> PositionSnapshot:
    return read_position(connection, handoff_id)


def reconcile_handoff_view(
    connection: Connection, handoff_id: str
) -> dict[str, object]:
    recovered = recover_handoff(connection, handoff_id)
    recovered["position"] = read_position(connection, handoff_id)
    recovered["authorizes_submission"] = False
    recovered["may_resubmit"] = False
    return recovered


def consume_admitted_handoff(
    connection: Connection,
    handoff_id: str,
    *,
    lease_owner: str,
    claim_generation: int,
    now: datetime,
) -> HandoffClaim:
    return consume_handoff(
        connection,
        handoff_id,
        lease_owner=lease_owner,
        claim_generation=claim_generation,
        now=now,
    )


def store_protected_plan(
    connection: Connection,
    approval_request_id: str,
    *,
    grant: OperationalGrant | None,
    recorded_at: datetime,
) -> ProtectedPlanResult:
    return persist_protected_plan(
        connection,
        approval_request_id,
        grant=grant,
        recorded_at=recorded_at,
    )


def reconstruct_protected_lifecycle_view(
    connection: Connection, handoff_id: str
) -> ProtectedLifecycleView:
    return reconstruct_protected_lifecycle(connection, handoff_id)


def persist_parent_broker_identity(
    connection: Connection,
    handoff_id: str,
    *,
    broker_order_id: str,
    recorded_at: datetime,
) -> None:
    bind_parent_broker_order(
        connection,
        handoff_id,
        broker_order_id=broker_order_id,
        recorded_at=recorded_at,
    )


def persist_protection_event(
    connection: Connection,
    handoff_id: str,
    *,
    kind: str,
    payload: dict[str, object],
    recorded_at: datetime,
) -> str:
    return record_protection_event(
        connection,
        handoff_id,
        kind=kind,
        payload=payload,
        recorded_at=recorded_at,
    )


def read_observed_fill_economics(
    connection: Connection, handoff_id: str
) -> dict[str, object]:
    return read_fill_economics(connection, handoff_id)


def inspect_admission_capacity(
    connection: Connection,
    *,
    campaign_id: str,
    account_namespace: str,
    daily_risk_id: str,
    parent_intent_id: str | None = None,
    parent_digest: str | None = None,
) -> ClosingCapacityView:
    return inspect_closing_capacity(
        connection,
        campaign_id=campaign_id,
        account_namespace=account_namespace,
        daily_risk_id=daily_risk_id,
        parent_intent_id=parent_intent_id,
        parent_digest=parent_digest,
    )


def reconstruct_fresh_process_lifecycle_view(
    connection: Connection,
    handoff_id: str,
    *,
    now: datetime | None = None,
) -> FreshProcessLifecycleView:
    return reconstruct_fresh_process_lifecycle(connection, handoff_id, now=now)


def read_per_order_accounting(
    connection: Connection, handoff_id: str
) -> tuple[BrokerOrderAccountingView, ...]:
    return read_broker_order_accounting(connection, handoff_id)


def persist_broker_position_observation(
    connection: Connection,
    handoff_id: str,
    *,
    observation_id: str,
    account_binding: str,
    evidence_kind: str,
    broker_position_qty: str | None,
    observed_at: datetime,
) -> FreshProcessLifecycleView:
    return record_broker_position_observation(
        connection,
        handoff_id,
        observation_id=observation_id,
        account_binding=account_binding,
        evidence_kind=evidence_kind,
        broker_position_qty=broker_position_qty,
        observed_at=observed_at,
    )


def confirm_broker_ledger_terminal_agreement(
    connection: Connection, handoff_id: str, *, recorded_at: datetime
) -> FreshProcessLifecycleView:
    return confirm_terminal_agreement(connection, handoff_id, recorded_at=recorded_at)
