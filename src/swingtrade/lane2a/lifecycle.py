"""Lane 2A approved-trade lifecycle. Reuses the certified Lane 2 entry path.

Production POST remains gated by the existing operational release. Synthetic
boundaries are engineering verification only. A successful HTTP response is
not a fill. Ambiguous broker outcomes are never resubmitted.
"""

from __future__ import annotations

import hashlib
import importlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, cast

from swingtrade.alpaca_paper_lifecycle import (
    ExecutableStatsEdgeInstruction,
    LifecycleResult,
    ObservationSet,
    SessionFacts,
    consume_executable_statsedge,
    identities,
    invoke_operational_lifecycle,
)
from swingtrade.alpaca_paper_order_sim import broker_client_order_id
from swingtrade.lane2a.authority import (
    CURRENT_PRODUCTION_GRANT,
    EconomicGrant,
    load_effective_production_grant,
    require_exit_grant,
    require_grant,
)
from swingtrade.lane2a.broker import (
    SyntheticLane2ABroker,
    classify_entry_response,
    fill_event_id,
)
from swingtrade.lane2a.capability import classify_protection, require_whole_share_allocation
from swingtrade.lane2a.contract import (
    ApprovedTradeHandoff,
    allocate_target_quantities,
    validate_new_entry,
    validate_structure,
)
from swingtrade.lane2a.durability import DurabilityPort, DurableTradeRecord
from swingtrade.lane2a.errors import Lane2ARejected
from swingtrade.lane2a.exits import (
    MarketObservation,
    evaluate_time_rules,
    market_closed_at,
    protection_status,
    target_plan,
)
from swingtrade.lane2a.native_oco import observation_from_broker_payload
from swingtrade.lane2a.serializer import (
    serialize_close_exit,
    serialize_entry,
    serialize_target_exit,
)
from swingtrade.persistence import canonical_decimal

ENTRY_STATES = (
    "PREPARED",
    "SUBMITTED",
    "ACKNOWLEDGED",
    "PARTIALLY_FILLED",
    "FILLED",
    "REJECTED",
    "CANCELED",
    "EXPIRED",
    "UNKNOWN",
)
RECOVERY_STATES = frozenset({"SUBMITTED", "ACKNOWLEDGED", "PARTIALLY_FILLED", "FILLED", "UNKNOWN"})
LEASE_OWNER = "lane2a-consumer"
ACTIVE_COVERAGE = frozenset({"accepted", "new", "partially_filled", "filled"})


@dataclass(frozen=True)
class ApprovedTradeResult:
    reason: str
    entry_state: str
    protection_state: str
    submit_calls: int
    resubmit_permitted: bool
    client_order_id: str | None
    filled_qty: Decimal
    remaining_qty: Decimal
    lane2_lifecycle: LifecycleResult | None = None
    unfilled_entry_qty: Decimal = Decimal("0")
    open_position: Decimal = Decimal("0")

    @property
    def submit_permitted(self) -> bool:
        return False


def consume_approved_trade(
    handoff: ApprovedTradeHandoff,
    *,
    now: datetime,
    grant: EconomicGrant | None = None,
) -> ApprovedTradeHandoff:
    """Validate one new-entry instruction. Email is never sufficient."""

    admitted = validate_new_entry(handoff, now=now)
    active = grant if grant is not None else load_effective_production_grant(now=now)
    require_grant(admitted, active, now=now)
    return admitted


def run_approved_trade_lifecycle(
    handoff: ApprovedTradeHandoff,
    *,
    now: datetime,
    durability: DurabilityPort,
    broker: SyntheticLane2ABroker | None,
    grant: EconomicGrant | None = None,
    session: SessionFacts | None = None,
    observed: ObservationSet | None = None,
    ledger: object | None = None,
    open_writer: Callable[[], object] | None = None,
    open_reader: Callable[[], object] | None = None,
    commit: Callable[[object], None] | None = None,
    close: Callable[[object], None] | None = None,
    synthetic: object | None = None,
    observation: MarketObservation | None = None,
    crash_after_post: bool = False,
) -> ApprovedTradeResult:
    """Consume an existing durable admission. Do not mint approval."""

    validate_structure(handoff)
    durability.require_admitted_handoff(handoff)
    record = durability.claim_outbox(handoff, lease_owner=LEASE_OWNER)
    existing = record.pre_dispatch_committed or record.entry_state in RECOVERY_STATES
    if existing:
        return _recover_existing(
            handoff,
            durability,
            broker,
            record,
            now=now,
            observation=observation,
            grant=grant,
        )

    try:
        active_grant = grant if grant is not None else load_effective_production_grant(now=now)
        validate_new_entry(handoff, now=now)
        require_grant(handoff, active_grant, now=now)
    except Lane2ARejected as error:
        durability.persist_state(
            handoff.source_instruction_id,
            entry_state=record.entry_state,
            blocked_reason=error.reason,
        )
        raise

    if not handoff.protection_requested() and not handoff.time_rules:
        _require_submission_window(handoff, now=now, order_class="simple")
        if getattr(durability, "synthetic_boundary", False) is True:
            return _run_certified_entry(
                handoff,
                durability,
                now=now,
                session=session,
                observed=observed,
                ledger=ledger,
                open_writer=open_writer,
                open_reader=open_reader,
                commit=commit,
                close=close,
                synthetic=synthetic,
            )
        if broker is None or getattr(broker, "synthetic_boundary", False) is not True:
            raise Lane2ARejected("SYNTHETIC_BOUNDARY_REQUIRED")
        _require_submission_window(handoff, now=now, order_class="simple")
        return _run_unprotected_adapter_entry(
            handoff,
            durability,
            broker,
            now=now,
            crash_after_post=crash_after_post,
        )

    if broker is None or getattr(broker, "synthetic_boundary", False) is not True:
        raise Lane2ARejected("SYNTHETIC_BOUNDARY_REQUIRED")
    if active_grant.operational:
        raise Lane2ARejected("PROTECTIVE_EXIT_UNAUTHORIZED")
    plan = classify_protection(handoff)
    request_preview = serialize_entry(handoff, "preview", plan.model)
    _require_submission_window(
        handoff, now=now, order_class=str(request_preview.get("order_class", "simple"))
    )
    return _run_protected_entry(
        handoff,
        durability,
        broker,
        now=now,
        crash_after_post=crash_after_post,
        observation=observation,
        grant=active_grant,
    )


def _recover_existing(
    handoff: ApprovedTradeHandoff,
    durability: DurabilityPort,
    broker: SyntheticLane2ABroker | None,
    record: DurableTradeRecord,
    *,
    now: datetime,
    observation: MarketObservation | None,
    grant: EconomicGrant | None,
) -> ApprovedTradeResult:
    if record.entry_state in {"UNKNOWN", "SUBMITTED", "ACKNOWLEDGED", "PARTIALLY_FILLED"}:
        return _reconcile(handoff, durability, broker, record.client_order_id)
    if record.entry_state == "FILLED" and not record.closed:
        active = grant if grant is not None else CURRENT_PRODUCTION_GRANT
        if handoff.time_rules:
            try:
                return _manage_exits(
                    handoff,
                    durability,
                    broker,
                    now=now,
                    observation=observation,
                    grant=active,
                )
            except Lane2ARejected as error:
                durability.persist_state(
                    handoff.source_instruction_id,
                    entry_state=record.entry_state,
                    blocked_reason=error.reason,
                )
                return _result_from_record(record, reason=error.reason)
        return _result_from_record(record, reason="AMBIGUOUS_RESULT_NO_RESUBMIT")
    return _result_from_record(
        record,
        reason=(
            "AMBIGUOUS_RESULT_NO_RESUBMIT"
            if record.entry_state in {"ACKNOWLEDGED", "UNKNOWN"}
            else record.entry_state
        ),
    )


def _run_certified_entry(
    handoff: ApprovedTradeHandoff,
    durability: DurabilityPort,
    *,
    now: datetime,
    session: SessionFacts | None,
    observed: ObservationSet | None,
    ledger: object | None,
    open_writer: Callable[[], object] | None,
    open_reader: Callable[[], object] | None,
    commit: Callable[[object], None] | None,
    close: Callable[[object], None] | None,
    synthetic: object | None,
) -> ApprovedTradeResult:
    if None in {session, observed, ledger, open_writer, open_reader, commit}:
        raise Lane2ARejected("CERTIFIED_LIFECYCLE_PORTS_REQUIRED")
    instruction = ExecutableStatsEdgeInstruction(
        instruction_id=handoff.source_instruction_id,
        provenance_id=handoff.source_content_digest,
        authenticity="AUTHENTICATED",
        completeness="COMPLETE",
        current_validity="CURRENT",
        historical_replay=False,
        symbol=handoff.instrument,
        side=handoff.side,
        quantity=handoff.quantity,
        limit_price=handoff.entry_limit_price,
        order_type=handoff.entry_order_type,
        time_in_force=handoff.time_in_force,
        amendment_of=None,
        campaign_eligible=True,
    )
    order = consume_executable_statsedge(
        instruction,
        campaign_id=handoff.campaign_id,
        account_id=handoff.account_id,
        session_id=handoff.campaign_id,
    )
    assert observed is not None
    _intent, _identity, generated_id = identities(order, observed_at=observed.observed_at)
    broker_id = _durable_entry_client_id(durability, handoff.source_instruction_id, generated_id)
    durability.persist_pre_dispatch(handoff.source_instruction_id, client_order_id=broker_id)
    durability.persist_state(
        handoff.source_instruction_id,
        entry_state="SUBMITTED",
        client_order_id=broker_id,
        protection_state="UNPROTECTED",
    )
    result = invoke_operational_lifecycle(
        order,
        session,  # type: ignore[arg-type]
        observed,
        ledger,  # type: ignore[arg-type]
        now=now,
        open_writer=open_writer,  # type: ignore[arg-type]
        open_reader=open_reader,  # type: ignore[arg-type]
        commit=commit,  # type: ignore[arg-type]
        close=close,
        synthetic=synthetic,
    )
    mapped = _map_lane2_outcome(result.outcome)
    filled = handoff.quantity if mapped == "FILLED" else Decimal("0")
    record = durability.restart_view(handoff.source_instruction_id)
    if filled > 0:
        record.accounting.apply_entry_fill(
            f"{result.broker_client_order_id}:entry:{canonical_decimal(filled)}",
            filled,
        )
    durability.persist_state(
        handoff.source_instruction_id,
        entry_state=mapped,
        last_outcome=result.outcome,
        filled_qty=filled,
        remaining_qty=record.accounting.open_position,
        protection_state="UNPROTECTED",
        client_order_id=result.broker_client_order_id,
        broker_entry_id=result.broker_client_order_id,
        fill_event_id=(
            f"{result.broker_client_order_id}:entry:{canonical_decimal(filled)}"
            if filled > 0
            else None
        ),
        cumulative_qty=filled if filled > 0 else None,
        role="ENTRY" if filled > 0 else None,
    )
    return ApprovedTradeResult(
        result.reason,
        mapped,
        "UNPROTECTED",
        result.submit_calls,
        False,
        result.broker_client_order_id,
        filled,
        record.accounting.open_position,
        result,
        record.accounting.unfilled_entry_qty,
        record.accounting.open_position,
    )


def _run_unprotected_adapter_entry(
    handoff: ApprovedTradeHandoff,
    durability: DurabilityPort,
    broker: SyntheticLane2ABroker,
    *,
    now: datetime,
    crash_after_post: bool,
) -> ApprovedTradeResult:
    _require_submission_window(handoff, now=now, order_class="simple")
    client_id = _durable_entry_client_id(
        durability, handoff.source_instruction_id, _client_id(handoff, "entry")
    )
    request = _entry_request(handoff, client_id, "NONE")
    return _submit_entry(
        handoff,
        durability,
        broker,
        client_id=client_id,
        request=request,
        crash_after_post=crash_after_post,
        protection_pending=False,
        now=now,
    )


def _run_protected_entry(
    handoff: ApprovedTradeHandoff,
    durability: DurabilityPort,
    broker: SyntheticLane2ABroker,
    *,
    now: datetime,
    crash_after_post: bool,
    observation: MarketObservation | None,
    grant: EconomicGrant,
) -> ApprovedTradeResult:
    del observation
    plan = classify_protection(handoff)
    preview = serialize_entry(handoff, "preview", plan.model)
    _require_submission_window(
        handoff, now=now, order_class=str(preview.get("order_class", "simple"))
    )
    allocations = allocate_target_quantities(handoff.quantity, handoff.take_profit_targets)
    require_whole_share_allocation(handoff.quantity, allocations)
    if plan.model == "SEQUENTIAL_OCO_AFTER_FILL" and not grant.allow_multi_target:
        raise Lane2ARejected("MULTI_TARGET_UNAUTHORIZED")
    client_id = _durable_entry_client_id(
        durability, handoff.source_instruction_id, _client_id(handoff, "entry")
    )
    request = _entry_request(handoff, client_id, plan.model)
    result = _submit_entry(
        handoff,
        durability,
        broker,
        client_id=client_id,
        request=request,
        crash_after_post=crash_after_post,
        protection_pending=True,
        now=now,
    )
    if result.entry_state == "FILLED":
        _account_native_protection(handoff, durability, broker, client_id, plan.native)
    return durability_result(handoff, durability, result)


def _submit_entry(
    handoff: ApprovedTradeHandoff,
    durability: DurabilityPort,
    broker: SyntheticLane2ABroker,
    *,
    client_id: str,
    request: dict[str, object],
    crash_after_post: bool,
    protection_pending: bool,
    now: datetime,
) -> ApprovedTradeResult:
    durability.persist_pre_dispatch(handoff.source_instruction_id, client_order_id=client_id)
    durability.persist_state(
        handoff.source_instruction_id,
        entry_state="SUBMITTED",
        client_order_id=client_id,
        protection_state="PROTECTION_PENDING" if protection_pending else "UNPROTECTED",
    )
    try:
        if crash_after_post:
            broker.fault = "crash_after_post"
        response = broker.submit(request, host=handoff.host)
    except TimeoutError:
        durability.persist_state(
            handoff.source_instruction_id,
            entry_state="UNKNOWN",
            last_outcome="UNKNOWN",
            protection_state="PROTECTION_PENDING" if protection_pending else "UNPROTECTED",
            remaining_qty=Decimal("0"),
        )
        return ApprovedTradeResult(
            "BROKER_OUTCOME_UNKNOWN",
            "UNKNOWN",
            "PROTECTION_PENDING" if protection_pending else "UNPROTECTED",
            1,
            False,
            client_id,
            Decimal("0"),
            Decimal("0"),
            None,
            handoff.quantity,
            Decimal("0"),
        )
    durability.persist_ack(handoff.source_instruction_id, dict(response))
    state, filled = classify_entry_response(
        response, expected_client_order_id=client_id, expected_qty=handoff.quantity
    )
    filled_qty = filled or Decimal("0")
    record = durability.restart_view(handoff.source_instruction_id)
    if filled_qty > 0:
        record.accounting.apply_entry_fill(
            fill_event_id(response, fallback=f"{client_id}:entry:{filled_qty}"),
            filled_qty,
        )
    protection = "PROTECTION_PENDING" if protection_pending else "UNPROTECTED"
    if protection_pending and state == "FILLED":
        protection = _protection_from_broker(response, handoff)
        if protection != "PROTECTED":
            protection = "PROTECTION_GAP"
    if market_closed_at(now) and state in {"FILLED", "PARTIALLY_FILLED"}:
        durability.persist_state(
            handoff.source_instruction_id,
            entry_state="UNKNOWN",
            last_outcome="PREMARKET_FILL_UNCONFIRMED",
            protection_state="UNRESOLVED",
            blocked_reason="PREMARKET_FILL_UNCONFIRMED",
        )
        raise Lane2ARejected("PREMARKET_FILL_UNCONFIRMED")
    elif protection_pending and state == "PARTIALLY_FILLED":
        protection = "PROTECTION_GAP"
    event = fill_event_id(response, fallback=f"{client_id}:entry:{filled_qty}")
    durability.persist_state(
        handoff.source_instruction_id,
        entry_state=state,
        last_outcome=state,
        filled_qty=filled_qty,
        remaining_qty=record.accounting.open_position,
        protection_state=protection,
        broker_entry_id=str(response.get("id", "")),
        client_order_id=client_id,
        fill_event_id=event if filled_qty > 0 else None,
        broker_order_id=str(response.get("id", "")),
        cumulative_qty=filled_qty if filled_qty > 0 else None,
        role="ENTRY" if filled_qty > 0 else None,
        fill_price=response.get("filled_avg_price"),
    )
    return ApprovedTradeResult(
        state,
        state,
        protection,
        1,
        False,
        client_id,
        filled_qty,
        record.accounting.open_position,
        None,
        record.accounting.unfilled_entry_qty,
        record.accounting.open_position,
    )


def confirm_entry_fill(
    handoff: ApprovedTradeHandoff,
    durability: DurabilityPort,
    broker: SyntheticLane2ABroker,
    *,
    filled_qty: Decimal,
) -> ApprovedTradeResult:
    record = durability.require_admitted(handoff)
    if record.client_order_id is None:
        raise Lane2ARejected("CLIENT_ORDER_ID_REJECTED")
    if record.entry_state == "UNKNOWN":
        raise Lane2ARejected("RECONCILE_REQUIRED")
    response = broker.fill(record.client_order_id, filled_qty)
    state, filled = classify_entry_response(
        response,
        expected_client_order_id=record.client_order_id,
        expected_qty=handoff.quantity,
    )
    qty = filled or Decimal("0")
    event = fill_event_id(
        response, fallback=f"{record.client_order_id}:entry:{canonical_decimal(qty)}"
    )
    record.accounting.apply_entry_fill(event, qty)
    protection = "UNPROTECTED"
    if handoff.protection_requested():
        protection = _protection_from_broker(response, handoff)
        if state == "PARTIALLY_FILLED":
            protection = "PROTECTION_GAP"
        elif protection != "PROTECTED":
            protection = "PROTECTION_GAP"
        if record.accounting.open_position > 0 and protection != "PROTECTED":
            protection = "PROTECTION_GAP"
    durability.persist_state(
        handoff.source_instruction_id,
        entry_state=state,
        filled_qty=qty,
        remaining_qty=record.accounting.open_position,
        protection_state=protection,
        last_outcome=state,
        broker_entry_id=str(response.get("id", "")),
        client_order_id=record.client_order_id,
        fill_event_id=event if qty > 0 else None,
        broker_order_id=str(response.get("id", "")),
        cumulative_qty=qty if qty > 0 else None,
        role="ENTRY" if qty > 0 else None,
        fill_price=response.get("filled_avg_price"),
    )
    if handoff.protection_requested() and state == "FILLED" and record.client_order_id:
        plan = classify_protection(handoff)
        _account_native_protection(
            handoff,
            durability,
            broker,
            record.client_order_id,
            plan.native,
        )
        _consume_close_capacity_after_fill(handoff, durability, broker, record.client_order_id)
    return ApprovedTradeResult(
        state,
        state,
        protection,
        0,
        False,
        record.client_order_id,
        qty,
        record.accounting.open_position,
        None,
        record.accounting.unfilled_entry_qty,
        record.accounting.open_position,
    )


def trigger_protective_leg(
    handoff: ApprovedTradeHandoff,
    durability: DurabilityPort,
    broker: SyntheticLane2ABroker,
    *,
    leg: str,
) -> ApprovedTradeResult:
    record = durability.require_admitted(handoff)
    if record.protection_state != "PROTECTED":
        raise Lane2ARejected("PROTECTION_GAP")
    if record.client_order_id is None:
        raise Lane2ARejected("CLIENT_ORDER_ID_REJECTED")
    parent = broker.trigger_leg(record.client_order_id, leg)
    filled_leg = _filled_leg(parent, leg)
    if filled_leg is None:
        raise Lane2ARejected("PROTECTION_GAP")
    qty = Decimal(str(filled_leg.get("filled_qty", "0")))
    broker_order_id = str(filled_leg.get("id") or "")
    event = str(filled_leg.get("fill_event_id") or "")
    if event == "":
        event = f"snapshot:{broker_order_id or record.client_order_id}:{leg}"
    record.accounting.apply_exit_order_observation(
        broker_order_id=broker_order_id or f"{record.client_order_id}:{leg}",
        observation_id=event,
        cumulative_qty=qty,
        execution_event=bool(filled_leg.get("fill_event_id")),
    )
    observe_close = getattr(durability, "observe_close_capacity_children", None)
    if callable(observe_close):
        observe_close(
            handoff.source_instruction_id,
            parent,
            account_id=handoff.account_id,
            campaign_id=handoff.campaign_id,
        )
    persist_durable_broker_held_exit(
        durability,
        handoff.source_instruction_id,
        filled_leg,
        exit_kind="TARGET" if leg == "take_profit" else "STOP",
    )
    open_qty = record.accounting.open_position
    durability.persist_state(
        handoff.source_instruction_id,
        entry_state="FILLED",
        filled_qty=record.filled_qty,
        remaining_qty=open_qty,
        protection_state="PROTECTED" if open_qty > 0 else record.protection_state,
        last_outcome="FILL",
    )
    _record_exit_intent_if_supported(
        durability, handoff.source_instruction_id, f"{leg}", "FILLED"
    )
    _persist_sibling_cancellation(durability, handoff.source_instruction_id, parent, filled_leg)
    observed = broker.observe_position()
    if observed is None or observed != open_qty:
        durability.persist_state(
            handoff.source_instruction_id,
            entry_state="FILLED",
            protection_state="UNRESOLVED",
            blocked_reason="POSITION_RECONCILIATION_REQUIRED",
            remaining_qty=open_qty,
        )
        raise Lane2ARejected("POSITION_RECONCILIATION_REQUIRED")
    closed = open_qty == 0 and observed == 0
    if closed:
        _release_canceled_sibling_reservation(
            durability, handoff.source_instruction_id, parent, filled_leg
        )
        _confirm_durable_terminal_flat(
            durability,
            handoff.source_instruction_id,
            observed_qty=observed,
        )
        durability.persist_state(
            handoff.source_instruction_id,
            entry_state="FILLED",
            remaining_qty=open_qty,
            protection_state="CLOSED",
            closed=True,
            terminal_closure_confirmed=True,
            last_outcome="FILL",
        )
    return ApprovedTradeResult(
        "CLOSED" if closed else "PARTIAL_EXIT",
        "FILLED",
        "CLOSED" if closed else "PROTECTED",
        0,
        False,
        record.client_order_id,
        record.filled_qty,
        open_qty,
        None,
        record.accounting.unfilled_entry_qty,
        open_qty,
    )


def manage_time_exit(
    handoff: ApprovedTradeHandoff,
    durability: DurabilityPort,
    broker: SyntheticLane2ABroker | None,
    *,
    now: datetime,
    observation: MarketObservation | None,
    grant: EconomicGrant,
) -> ApprovedTradeResult:
    return _manage_exits(handoff, durability, broker, now=now, observation=observation, grant=grant)


def observe_exit_fill(
    handoff: ApprovedTradeHandoff,
    durability: DurabilityPort,
    broker: SyntheticLane2ABroker,
    *,
    filled_qty: Decimal,
) -> ApprovedTradeResult:
    record = durability.require_admitted(handoff)
    exit_id = _open_exit_client_id(record)
    if exit_id is None:
        raise Lane2ARejected("CLIENT_ORDER_ID_REJECTED")
    response = broker.fill(exit_id, filled_qty)
    state, filled = classify_entry_response(
        response, expected_client_order_id=exit_id, expected_qty=filled_qty
    )
    qty = filled or Decimal("0")
    broker_order_id = str(response.get("id") or exit_id)
    event = fill_event_id(response, fallback=f"snapshot:{broker_order_id}")
    record.accounting.apply_exit_order_observation(
        broker_order_id=broker_order_id,
        observation_id=event,
        cumulative_qty=qty,
        execution_event=bool(response.get("fill_event_id")),
    )
    open_qty = record.accounting.open_position
    durability.persist_state(
        handoff.source_instruction_id,
        entry_state=record.entry_state,
        remaining_qty=open_qty,
        last_outcome=state,
    )
    observed = broker.observe_position()
    if observed is None or observed != open_qty:
        durability.persist_state(
            handoff.source_instruction_id,
            entry_state=record.entry_state,
            protection_state="UNRESOLVED",
            blocked_reason="POSITION_RECONCILIATION_REQUIRED",
            remaining_qty=open_qty,
        )
        raise Lane2ARejected("POSITION_RECONCILIATION_REQUIRED")
    closed = open_qty == 0 and state == "FILLED" and observed == 0
    durability.persist_state(
        handoff.source_instruction_id,
        entry_state=record.entry_state,
        remaining_qty=open_qty,
        protection_state="CLOSED" if closed else record.protection_state,
        closed=closed,
        terminal_closure_confirmed=closed,
        last_outcome=state,
    )
    if closed:
        for intent_id, intent_state in list(record.exit_intents.items()):
            if intent_state == "SUBMITTED":
                durability.record_exit_intent(handoff.source_instruction_id, intent_id, "CLOSED")
    return ApprovedTradeResult(
        "CLOSED" if closed else state,
        record.entry_state,
        "CLOSED" if closed else record.protection_state,
        0,
        False,
        record.client_order_id,
        record.filled_qty,
        open_qty,
        None,
        record.accounting.unfilled_entry_qty,
        open_qty,
    )


def _manage_exits(
    handoff: ApprovedTradeHandoff,
    durability: DurabilityPort,
    broker: SyntheticLane2ABroker | None,
    *,
    now: datetime,
    observation: MarketObservation | None,
    grant: EconomicGrant,
) -> ApprovedTradeResult:
    record = durability.require_admitted(handoff)
    require_exit_grant(grant, timed=bool(handoff.time_rules))
    if not handoff.exit_eligible:
        raise Lane2ARejected("EXIT_NOT_ELIGIBLE")
    open_qty = record.accounting.open_position
    if broker is not None and broker.position != open_qty:
        raise Lane2ARejected("POSITION_RECONCILIATION_REQUIRED")
    decision = evaluate_time_rules(
        handoff,
        now=now,
        position_qty=open_qty if not record.closed else Decimal("0"),
        observation=observation,
        already_closed=record.closed,
        filled_target=record.accounting.cumulative_exit_fills > 0,
    )
    if decision is None or not decision.due:
        return _result_from_record(record, reason="HOLD")
    prior = record.exit_intents.get(decision.once_only_id)
    if prior in {"SUBMITTED", "FILLED", "CLOSED", "UNKNOWN"}:
        if prior == "UNKNOWN":
            return _result_from_record(record, reason="AMBIGUOUS_RESULT_NO_RESUBMIT")
        return _result_from_record(record, reason="EXIT_ALREADY_INTENDED")
    if decision.reason == "EXIT_DEFERRED_MARKET_CLOSED":
        durability.record_exit_intent(
            handoff.source_instruction_id, decision.once_only_id, "DEFERRED"
        )
        return _result_from_record(record, reason="EXIT_DEFERRED_MARKET_CLOSED")
    if decision.reason == "CANCEL_UNFILLED_ENTRY":
        if broker is None or record.client_order_id is None:
            raise Lane2ARejected("SYNTHETIC_BOUNDARY_REQUIRED")
        broker.cancel(record.client_order_id)
        durability.record_exit_intent(
            handoff.source_instruction_id, decision.once_only_id, "CANCELED"
        )
        durability.persist_state(
            handoff.source_instruction_id,
            entry_state="CANCELED",
            remaining_qty=record.accounting.open_position,
        )
        return _result_from_record(
            durability.restart_view(handoff.source_instruction_id), reason="CANCEL_UNFILLED_ENTRY"
        )
    if broker is None:
        raise Lane2ARejected("SYNTHETIC_BOUNDARY_REQUIRED")
    if record.blocked_reason:
        return _result_from_record(record, reason="AMBIGUOUS_RESULT_NO_RESUBMIT")
    try:
        _resolve_resting_protection(broker, record)
    except Lane2ARejected as error:
        if error.reason == "CANCEL_UNCERTAIN_FREEZE":
            durability.persist_state(
                handoff.source_instruction_id,
                entry_state=record.entry_state,
                protection_state="UNRESOLVED",
                blocked_reason="CANCEL_UNCERTAIN_FREEZE",
                remaining_qty=record.accounting.open_position,
            )
        raise
    if decision.close_quantity > record.accounting.remaining_available_exit_qty:
        raise Lane2ARejected("OVERFILL_DENIED")
    if record.accounting.open_position <= 0:
        return _result_from_record(record, reason="POSITION_ALREADY_CLOSED")
    require_close = getattr(durability, "require_additional_close_admission", None)
    if callable(require_close):
        require_close(
            handoff.source_instruction_id,
            decision.close_quantity,
            broker_position_qty=None if broker is None else broker.observe_position(),
        )
    durability.persist_state(
        handoff.source_instruction_id,
        entry_state=record.entry_state,
        blocked_reason="TIMED_CLOSE_PRICE_UNAUTHORIZED",
        remaining_qty=record.accounting.open_position,
    )
    raise Lane2ARejected("TIMED_CLOSE_PRICE_UNAUTHORIZED")


def _reconcile(
    handoff: ApprovedTradeHandoff,
    durability: DurabilityPort,
    broker: SyntheticLane2ABroker | None,
    client_order_id: str | None,
) -> ApprovedTradeResult:
    record = durability.restart_view(handoff.source_instruction_id)
    if broker is None or client_order_id is None:
        return ApprovedTradeResult(
            "RECONCILE_REQUIRED",
            "UNKNOWN",
            record.protection_state,
            0,
            False,
            client_order_id,
            record.filled_qty,
            record.accounting.open_position,
            None,
            record.accounting.unfilled_entry_qty,
            record.accounting.open_position,
        )
    found = broker.lookup(client_order_id)
    if found is None:
        return ApprovedTradeResult(
            "RECONCILE_REQUIRED",
            "UNKNOWN",
            record.protection_state,
            0,
            False,
            client_order_id,
            record.filled_qty,
            record.accounting.open_position,
            None,
            record.accounting.unfilled_entry_qty,
            record.accounting.open_position,
        )
    state, filled = classify_entry_response(
        found, expected_client_order_id=client_order_id, expected_qty=handoff.quantity
    )
    qty = filled or Decimal("0")
    if qty > 0:
        record.accounting.apply_entry_fill(
            fill_event_id(found, fallback=f"{client_order_id}:entry:{canonical_decimal(qty)}"),
            qty,
        )
    protection = "UNPROTECTED"
    if handoff.protection_requested():
        protection = _protection_from_broker(found, handoff)
        if state != "FILLED" or protection != "PROTECTED":
            protection = "PROTECTION_GAP" if state == "FILLED" else "PROTECTION_PENDING"
    durability.persist_state(
        handoff.source_instruction_id,
        entry_state=state,
        filled_qty=qty,
        remaining_qty=record.accounting.open_position,
        protection_state=protection,
        last_outcome=state,
        broker_entry_id=str(found.get("id", "")),
        client_order_id=client_order_id,
        fill_event_id=(
            fill_event_id(found, fallback=f"{client_order_id}:entry:{canonical_decimal(qty)}")
            if qty > 0
            else None
        ),
        broker_order_id=str(found.get("id", "")),
        cumulative_qty=qty if qty > 0 else None,
        role="ENTRY" if qty > 0 else None,
    )
    return ApprovedTradeResult(
        "RECONCILED",
        state,
        protection,
        0,
        False,
        client_order_id,
        qty,
        record.accounting.open_position,
        None,
        record.accounting.unfilled_entry_qty,
        record.accounting.open_position,
    )


def _native_bracket_request(
    handoff: ApprovedTradeHandoff, client_id: str
) -> dict[str, object]:
    """Serialize a native bracket through the certified Lane 2 serializer."""

    from swingtrade.lane2a.close_capacity import producer_module

    try:
        producer_module()
        serialize = importlib.import_module("swingtrade.alpaca_paper_broker_serialize")
        grant = importlib.import_module("swingtrade.alpaca_paper_grant")
    except (ImportError, Lane2ARejected):
        return serialize_entry(handoff, client_id, "BRACKET")
    if not handoff.take_profit_targets or handoff.stop_loss_price is None:
        raise Lane2ARejected("PROTECTION_INCOMPLETE")
    try:
        return dict(
            serialize.serialize_bracket(
                symbol=handoff.instrument,
                quantity=handoff.quantity,
                side=handoff.side,
                client_order_id=client_id,
                take_profit_limit=handoff.take_profit_targets[0].price,
                stop_price=handoff.stop_loss_price,
                entry_type="limit",
                limit_price=handoff.entry_limit_price,
                time_in_force=handoff.time_in_force.lower(),
                host=handoff.host,
            )
        )
    except grant.GrantError as error:
        if str(error) == "PROTECTIVE_ROUTES_DISABLED":
            return serialize_entry(handoff, client_id, "BRACKET")
        raise Lane2ARejected(str(error)) from error


def _entry_request(handoff: ApprovedTradeHandoff, client_id: str, model: str) -> dict[str, object]:
    if model == "BRACKET":
        return _native_bracket_request(handoff, client_id)
    return serialize_entry(handoff, client_id, model)


def _exit_request(
    handoff: ApprovedTradeHandoff, client_id: str, quantity: Decimal
) -> dict[str, object]:
    return serialize_close_exit(
        handoff,
        client_id,
        quantity,
        close_limit_price=None,
        order_type=None,
        time_in_force=None,
        confirmed_filled=handoff.quantity,
        open_position=quantity,
        available_capacity=quantity,
    )


def _require_submission_window(
    handoff: ApprovedTradeHandoff, *, now: datetime, order_class: str
) -> None:
    if handoff.time_in_force not in {"DAY", "GTC"}:
        raise Lane2ARejected("BRACKET_TIF_UNSUPPORTED")
    if market_closed_at(now) and order_class in {"bracket", "oto", "oco"}:
        raise Lane2ARejected("EXTENDED_HOURS_PROTECTION_UNSUPPORTED")


def _protection_from_broker(
    response: Mapping[str, object], handoff: ApprovedTradeHandoff | None = None
) -> str:
    legs = response.get("legs")
    if not isinstance(legs, list) or not legs:
        return "PROTECTION_GAP"
    stop_accepted = False
    target_accepted = False
    stop_rejected = False
    target_rejected = False
    for item in legs:
        if not isinstance(item, dict):
            continue
        status = str(item.get("status", ""))
        covered = status in ACTIVE_COVERAGE
        rejected = status in {"rejected", "canceled", "cancelled", "expired"}
        if item.get("leg") == "stop_loss":
            stop_accepted = covered
            stop_rejected = rejected
        if item.get("leg") == "take_profit":
            target_accepted = covered
            target_rejected = rejected
    parent_filled = str(response.get("status")) == "filled"
    require_stop = True if handoff is None else handoff.stop_loss_price is not None
    require_target = True if handoff is None else bool(handoff.take_profit_targets)
    if str(response.get("order_class") or "") == "oco":
        parent_filled = True
    return protection_status(
        parent_filled=parent_filled,
        stop_accepted=stop_accepted,
        target_accepted=target_accepted,
        stop_rejected=stop_rejected,
        target_rejected=target_rejected,
        require_stop=require_stop,
        require_target=require_target,
    )


def _filled_leg(parent: Mapping[str, object], leg: str) -> dict[str, object] | None:
    legs = parent.get("legs")
    if not isinstance(legs, list):
        return None
    for item in legs:
        if isinstance(item, dict) and item.get("leg") == leg and item.get("status") == "filled":
            return item
    return None


def _map_lane2_outcome(outcome: str) -> str:
    mapping = {
        "ACKNOWLEDGED": "ACKNOWLEDGED",
        "FILL": "FILLED",
        "REJECTED": "REJECTED",
        "UNKNOWN": "UNKNOWN",
        "NONE": "PREPARED",
    }
    return mapping.get(outcome, outcome if outcome in ENTRY_STATES else "UNKNOWN")


def _durable_entry_client_id(durability: DurabilityPort, instruction_id: str, fallback: str) -> str:
    record = durability.restart_view(instruction_id)
    if record.client_order_id:
        return record.client_order_id
    return fallback


def durability_result(
    handoff: ApprovedTradeHandoff,
    durability: DurabilityPort,
    result: ApprovedTradeResult,
) -> ApprovedTradeResult:
    record = durability.restart_view(handoff.source_instruction_id)
    protection = result.protection_state
    if record.blocked_reason == "EXECUTION_FROZEN":
        protection = "PROTECTION_GAP"
    return ApprovedTradeResult(
        result.reason,
        record.entry_state if record.entry_state in ENTRY_STATES else result.entry_state,
        protection,
        result.submit_calls,
        False,
        record.client_order_id or result.client_order_id,
        record.filled_qty if record.filled_qty > 0 else result.filled_qty,
        record.accounting.open_position,
        result.lane2_lifecycle,
        record.accounting.unfilled_entry_qty,
        record.accounting.open_position,
    )


def _account_native_protection(
    handoff: ApprovedTradeHandoff,
    durability: DurabilityPort,
    broker: SyntheticLane2ABroker,
    client_id: str,
    native: bool,
) -> None:
    persist_oco = getattr(durability, "persist_native_oco_evidence", None)
    reserve_exit = getattr(durability, "reserve_exit", None)
    bind_exit = getattr(durability, "bind_exit_order", None)
    persist_coverage = getattr(durability, "persist_coverage_evidence", None)
    if not all(callable(item) for item in (persist_oco, reserve_exit, bind_exit, persist_coverage)):
        return
    persist_oco_fn = cast(Callable[..., Any], persist_oco)
    reserve_exit_fn = cast(Callable[..., Any], reserve_exit)
    bind_exit_fn = cast(Callable[..., Any], bind_exit)
    persist_coverage_fn = cast(Callable[..., Any], persist_coverage)
    parent = broker.lookup(client_id)
    if parent is None or not native:
        return
    if str(parent.get("order_class") or "") == "oto":
        return
    observation = observation_from_broker_payload(
        parent,
        account_binding=str(getattr(durability, "account_binding", "")),
        reservation_id_stop=f"{handoff.source_instruction_id}:stop",
        reservation_id_target=f"{handoff.source_instruction_id}:target",
        synthetic_boundary=True,
    )
    persist_oco_fn(
        handoff.source_instruction_id,
        evidence_id=f"oco:{observation.coverage_group}",
        coverage_group=observation.coverage_group,
        reservation_id_a=observation.reservation_id_a,
        reservation_id_b=observation.reservation_id_b,
        client_order_id_a=observation.client_order_id_a,
        client_order_id_b=observation.client_order_id_b,
        broker_order_id_a=observation.broker_order_id_a,
        broker_order_id_b=observation.broker_order_id_b,
        observation=observation,
    )
    reserve_exit_fn(
        handoff.source_instruction_id,
        reservation_id=observation.reservation_id_a,
        exit_kind="STOP",
        quantity=handoff.quantity,
        client_order_id=observation.client_order_id_a,
        coverage_group=observation.coverage_group,
    )
    reserve_exit_fn(
        handoff.source_instruction_id,
        reservation_id=observation.reservation_id_b,
        exit_kind="TARGET",
        quantity=handoff.quantity,
        client_order_id=observation.client_order_id_b,
        coverage_group=observation.coverage_group,
    )
    bind_exit_fn(
        handoff.source_instruction_id,
        reservation_id=observation.reservation_id_a,
        broker_order_id=observation.broker_order_id_a,
        client_order_id=observation.client_order_id_a,
    )
    bind_exit_fn(
        handoff.source_instruction_id,
        reservation_id=observation.reservation_id_b,
        broker_order_id=observation.broker_order_id_b,
        client_order_id=observation.client_order_id_b,
    )
    persist_coverage_fn(
        handoff.source_instruction_id,
        coverage_group=observation.coverage_group,
        reservation_ids=(observation.reservation_id_a, observation.reservation_id_b),
    )
    persist_event = getattr(durability, "persist_protection_event", None)
    if callable(persist_event):
        persist_event(
            handoff.source_instruction_id,
            kind="CHILD_BOUND",
            payload={
                "role": "STOP",
                "broker_order_id": observation.broker_order_id_a,
                "client_order_id": observation.client_order_id_a,
                "reservation_id": observation.reservation_id_a,
            },
        )
        persist_event(
            handoff.source_instruction_id,
            kind="CHILD_BOUND",
            payload={
                "role": "TARGET",
                "broker_order_id": observation.broker_order_id_b,
                "client_order_id": observation.client_order_id_b,
                "reservation_id": observation.reservation_id_b,
            },
        )


def _resolve_resting_protection(broker: SyntheticLane2ABroker, record: DurableTradeRecord) -> None:
    """Cancel resting protective legs before a timed close. Uncertainty freezes."""

    if record.client_order_id is None:
        return
    parent = broker.lookup(record.client_order_id)
    if parent is None:
        return
    legs = parent.get("legs")
    if not isinstance(legs, list) or not legs:
        return
    active = [
        item
        for item in legs
        if isinstance(item, dict)
        and str(item.get("status"))
        in {"accepted", "new", "held", "pending_new", "partially_filled"}
    ]
    if not active:
        return
    if broker.fault == "cancel_uncertain":
        raise Lane2ARejected("CANCEL_UNCERTAIN_FREEZE")
    try:
        broker.cancel(record.client_order_id)
    except TimeoutError as error:
        raise Lane2ARejected("CANCEL_UNCERTAIN_FREEZE") from error
    refreshed = broker.lookup(record.client_order_id) or {}
    refreshed_legs = refreshed.get("legs")
    if isinstance(refreshed_legs, list):
        unresolved = [
            item
            for item in refreshed_legs
            if isinstance(item, dict)
            and str(item.get("status")) in {"accepted", "new", "held", "pending_new"}
        ]
        if unresolved:
            raise Lane2ARejected("PROTECTION_UNRESOLVED")


def _client_id(handoff: ApprovedTradeHandoff, role: str) -> str:
    payload = "|".join(
        (
            "lane2a.approved_trade.1",
            handoff.broker_idempotency_identity,
            handoff.source_instruction_id,
            str(handoff.completion_revision),
            role,
        )
    )
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return broker_client_order_id(digest)


def _open_exit_client_id(record: DurableTradeRecord) -> str | None:
    for key, value in record.exit_intents.items():
        if key.startswith("client:") and value:
            return value
    return None


def _result_from_record(record: DurableTradeRecord, *, reason: str) -> ApprovedTradeResult:
    return ApprovedTradeResult(
        reason,
        record.entry_state,
        record.protection_state,
        0,
        False,
        record.client_order_id,
        record.filled_qty,
        record.accounting.open_position,
        None,
        record.accounting.unfilled_entry_qty,
        record.accounting.open_position,
    )


def apply_multi_target_fill(
    handoff: ApprovedTradeHandoff,
    durability: DurabilityPort,
    *,
    rank: int,
    filled_qty: Decimal,
    fill_event_id: str | None = None,
    broker: SyntheticLane2ABroker | None = None,
) -> ApprovedTradeResult:
    record = durability.require_admitted(handoff)
    plan = target_plan(handoff, record.filled_qty)
    ordered = tuple(sorted(handoff.take_profit_targets, key=lambda item: item.rank))
    allocation = None
    for target, qty in zip(ordered, plan, strict=True):
        if target.rank == rank:
            allocation = qty
    if allocation is None:
        raise Lane2ARejected("TARGET_RANK_REJECTED")
    if fill_event_id is None and broker is None:
        raise Lane2ARejected("FILL_EVENT_IDENTITY_REQUIRED")
    event = fill_event_id or f"{handoff.source_instruction_id}:target:{rank}"
    prior = record.accounting.fill_events.get(event)
    if prior is not None or record.exit_intents.get(f"target-{rank}") == "FILLED":
        return _result_from_record(record, reason="TARGET_FILL")
    if filled_qty > allocation or filled_qty > record.accounting.remaining_available_exit_qty:
        raise Lane2ARejected("OVERFILL_DENIED")
    if broker is not None:
        if record.client_order_id is None:
            raise Lane2ARejected("CLIENT_ORDER_ID_REJECTED")
        # Multi-target exits are modeled as broker-shaped SELL observations.
        exit_client = _client_id(handoff, f"target:{rank}:{event}")
        target_price = next(item.price for item in ordered if item.rank == rank)
        request = serialize_target_exit(
            handoff,
            exit_client,
            filled_qty,
            limit_price=target_price,
            confirmed_filled=record.filled_qty,
            open_position=record.accounting.open_position,
            available_capacity=record.accounting.remaining_available_exit_qty,
        )
        response = broker.submit(request, host=handoff.host)
        classify_entry_response(
            response, expected_client_order_id=exit_client, expected_qty=filled_qty
        )
        filled = broker.fill(exit_client, filled_qty)
        broker_fill_id = str(filled.get("fill_event_id") or "")
        if broker_fill_id == "":
            raise Lane2ARejected("FILL_EVENT_IDENTITY_REQUIRED")
        event = broker_fill_id
        modeled_order = str(filled.get("id") or exit_client)
        observed_cumulative = Decimal(str(filled.get("filled_qty", filled_qty)))
    else:
        modeled_order = f"{handoff.source_instruction_id}:target:{rank}"
        observed_cumulative = filled_qty
    record.accounting.apply_exit_order_observation(
        broker_order_id=modeled_order,
        observation_id=event,
        cumulative_qty=observed_cumulative,
        execution_event=True,
    )
    remaining = record.accounting.open_position
    protection = "PROTECTION_GAP"
    if remaining > 0 and record.protection_state == "PROTECTED":
        protection = "PROTECTED"
    if remaining > 0:
        protection = "PROTECTION_GAP"
    _record_exit_intent_if_supported(
        durability, handoff.source_instruction_id, f"target-{rank}", "FILLED"
    )
    durability.persist_state(
        handoff.source_instruction_id,
        entry_state="FILLED",
        remaining_qty=remaining,
        protection_state=protection,
        closed=False,
    )
    if remaining == 0:
        if broker is None:
            durability.persist_state(
                handoff.source_instruction_id,
                entry_state="FILLED",
                remaining_qty=remaining,
                protection_state="UNRESOLVED",
                blocked_reason="POSITION_OBSERVATION_MISSING",
            )
            raise Lane2ARejected("POSITION_OBSERVATION_MISSING")
        observed = broker.observe_position()
        if observed is None or observed != remaining:
            durability.persist_state(
                handoff.source_instruction_id,
                entry_state="FILLED",
                remaining_qty=remaining,
                protection_state="UNRESOLVED",
                blocked_reason="POSITION_RECONCILIATION_REQUIRED",
            )
            raise Lane2ARejected("POSITION_RECONCILIATION_REQUIRED")
        durability.persist_state(
            handoff.source_instruction_id,
            entry_state="FILLED",
            remaining_qty=remaining,
            protection_state="CLOSED",
            closed=True,
            terminal_closure_confirmed=True,
        )
    return ApprovedTradeResult(
        "TARGET_FILL",
        "FILLED",
        "CLOSED" if remaining == 0 else protection,
        0,
        False,
        record.client_order_id,
        record.filled_qty,
        remaining,
        None,
        record.accounting.unfilled_entry_qty,
        remaining,
    )


def _record_exit_intent_if_supported(
    durability: DurabilityPort,
    instruction_id: str,
    intent_id: str,
    state: str,
) -> None:
    """Keep synthetic intent tracking. PostgreSQL v6 stores the fill, not this intent."""

    try:
        durability.record_exit_intent(instruction_id, intent_id, state)
    except Lane2ARejected as error:
        if error.reason != "EXIT_INTENT_NOT_DURABLE":
            raise


def _persist_sibling_cancellation(
    durability: DurabilityPort,
    instruction_id: str,
    parent: Mapping[str, object],
    filled_leg: Mapping[str, object],
) -> None:
    persist_event = getattr(durability, "persist_protection_event", None)
    if not callable(persist_event):
        return
    legs = parent.get("legs")
    if not isinstance(legs, list):
        return
    siblings = [
        item
        for item in legs
        if (
            isinstance(item, dict)
            and item is not filled_leg
            and item.get("id") != filled_leg.get("id")
        )
    ]
    canceled = [
        item
        for item in siblings
        if str(item.get("status")) in {"canceled", "cancelled", "expired"}
    ]
    if not canceled:
        return
    persist_event(
        instruction_id,
        kind="SIBLING_CANCELLED",
        payload={
            "filled_broker_order_id": filled_leg.get("id"),
            "canceled_broker_order_ids": [item.get("id") for item in canceled],
        },
    )


def _release_canceled_sibling_reservation(
    durability: DurabilityPort,
    instruction_id: str,
    parent: Mapping[str, object],
    filled_leg: Mapping[str, object],
) -> None:
    persist_observation = getattr(durability, "persist_exit_observation", None)
    release = getattr(durability, "release_exit", None)
    if not callable(persist_observation) or not callable(release):
        return
    filled_leg_name = str(filled_leg.get("leg") or "")
    sibling_kind = "STOP" if filled_leg_name == "take_profit" else "TARGET"
    reservation_id = (
        f"{instruction_id}:stop" if sibling_kind == "STOP" else f"{instruction_id}:target"
    )
    legs = parent.get("legs")
    sibling: Mapping[str, object] | None = None
    if isinstance(legs, list):
        for item in legs:
            if isinstance(item, dict) and item.get("id") != filled_leg.get("id"):
                sibling = item
                break
    if sibling is None:
        return
    if str(sibling.get("status")) not in {"canceled", "cancelled", "expired"}:
        return
    broker_order_id = str(sibling.get("id") or "")
    client_order_id = str(sibling.get("client_order_id") or broker_order_id)
    observation_id = f"{broker_order_id}:sibling-cancel"
    if broker_order_id == "" or client_order_id == "":
        return
    persist_observation(
        instruction_id,
        observation_id=observation_id,
        reservation_id=reservation_id,
        broker_order_id=broker_order_id,
        client_order_id=client_order_id,
        kind="CANCELLED",
    )
    release(
        instruction_id,
        reservation_id=reservation_id,
        reason="CANCELLED",
        observation_id=observation_id,
    )
    observe_close = getattr(durability, "observe_close_capacity_children", None)
    if callable(observe_close):
        observe_close(
            instruction_id,
            parent,
            account_id=str(parent.get("account_id") or ""),
            campaign_id=str(parent.get("campaign_id") or ""),
        )
    release_close = getattr(durability, "release_close_capacity", None)
    if callable(release_close):
        try:
            release_close(
                instruction_id,
                role=f"child_{broker_order_id}",
                quantity=Decimal(str(sibling.get("qty") or "1")),
                broker_order_id=broker_order_id,
                broker_status="canceled",
            )
        except Lane2ARejected as error:
            if error.reason != "CLOSE_CAPACITY_DENIED":
                raise


def _confirm_durable_terminal_flat(
    durability: DurabilityPort,
    instruction_id: str,
    *,
    observed_qty: Decimal,
) -> None:
    persist_position = getattr(durability, "persist_broker_position_observation", None)
    confirm = getattr(durability, "confirm_broker_ledger_terminal_agreement", None)
    if not callable(persist_position) or not callable(confirm):
        return
    persist_position(
        instruction_id,
        observation_id=f"{instruction_id}:broker-flat",
        evidence_kind="PRESENT",
        broker_position_qty=str(observed_qty),
    )
    confirm(instruction_id)


def _consume_close_capacity_after_fill(
    handoff: ApprovedTradeHandoff,
    durability: DurabilityPort,
    broker: SyntheticLane2ABroker,
    client_id: str,
) -> None:
    consume = getattr(durability, "consume_close_capacity_after_parent_fill", None)
    if not callable(consume):
        return
    parent = broker.lookup(client_id)
    if parent is None:
        raise Lane2ARejected("MISSING_PROTECTIVE_CHILD")
    consume(
        handoff.source_instruction_id,
        parent,
        account_id=handoff.account_id,
        campaign_id=handoff.campaign_id,
    )


def persist_durable_broker_held_exit(
    durability: DurabilityPort,
    instruction_id: str,
    chosen: Mapping[str, object],
    *,
    exit_kind: str,
) -> None:
    """Persist a broker-held protective fill when the durability port can store it."""

    reserve = getattr(durability, "reserve_exit", None)
    bind = getattr(durability, "bind_exit_order", None)
    persist = getattr(durability, "persist_fill", None)
    if reserve is None or bind is None or persist is None:
        return
    broker_order_id = str(chosen.get("id") or "")
    client_order_id = str(chosen.get("client_order_id") or broker_order_id)
    qty = Decimal(str(chosen.get("filled_qty") or "0"))
    reserved_qty = Decimal(str(chosen.get("qty") or qty))
    fill_id = str(chosen.get("fill_event_id") or "")
    if broker_order_id == "" or client_order_id == "" or fill_id == "" or qty <= 0:
        raise Lane2ARejected("FILL_EVENT_IDENTITY_REQUIRED")
    reservation_id = (
        f"{instruction_id}:stop" if exit_kind == "STOP" else f"{instruction_id}:target"
    )
    observed_price = (
        chosen.get("filled_avg_price") or chosen.get("limit_price") or chosen.get("stop_price")
    )
    try:
        reserve(
            instruction_id,
            reservation_id=reservation_id,
            exit_kind=exit_kind,
            quantity=reserved_qty,
            client_order_id=client_order_id,
        )
    except Exception as error:
        code = getattr(error, "reason", None) or getattr(error, "code", None)
        if code not in {"EXIT_RESERVATION_CONFLICT", "OVERFILL_DENIED"}:
            raise
    try:
        bind(
            instruction_id,
            reservation_id=reservation_id,
            broker_order_id=broker_order_id,
            client_order_id=client_order_id,
        )
    except Exception as error:
        code = getattr(error, "reason", None) or getattr(error, "code", None)
        if code not in {"BROKER_IDENTITY_CONFLICT", "EXIT_RESERVATION_CONFLICT"}:
            raise
    persist(
        instruction_id,
        fill_event_id=fill_id,
        broker_order_id=broker_order_id,
        client_order_id=client_order_id,
        role="EXIT",
        cumulative_qty=qty,
        reservation_id=reservation_id,
        bound_client_order_id=client_order_id,
        bound_broker_order_id=broker_order_id,
        fill_price=None if observed_price in {None, ""} else Decimal(str(observed_price)),
    )
    release_close = getattr(durability, "release_close_capacity", None)
    if callable(release_close) and str(chosen.get("status") or "") == "filled":
        try:
            release_close(
                instruction_id,
                role=f"child_{broker_order_id}",
                quantity=reserved_qty,
                broker_order_id=broker_order_id,
                broker_status="filled",
            )
        except Lane2ARejected as error:
            if error.reason != "CLOSE_CAPACITY_DENIED":
                raise
