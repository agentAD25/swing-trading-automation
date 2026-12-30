"""Autonomous PAPER entry-to-exit orchestration. Not an operational grant.

The production route remains closed. Engineering tests may exercise the
state machine with a non-operational grant and a synthetic broker. UNKNOWN
never resubmits. A queued entry is not treated as active protection.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from swingtrade.lane2a.authority import (
    CURRENT_PRODUCTION_GRANT,
    EconomicGrant,
    load_effective_production_grant,
    require_grant,
)
from swingtrade.lane2a.broker import SyntheticLane2ABroker
from swingtrade.lane2a.capability import classify_protection
from swingtrade.lane2a.contract import ApprovedTradeHandoff, validate_structure
from swingtrade.lane2a.durability import DurabilityPort, DurableTradeRecord
from swingtrade.lane2a.errors import Lane2ARejected
from swingtrade.lane2a.exits import market_closed_at
from swingtrade.lane2a.lifecycle import (
    ApprovedTradeResult,
    _client_id,
    _protection_from_broker,
    _result_from_record,
    confirm_entry_fill,
    run_approved_trade_lifecycle,
)
from swingtrade.lane2a.native_oco import observation_from_broker_payload
from swingtrade.lane2a.serializer import (
    PROTECTED_ORDER_CLASSES,
    serialize_entry,
    serialize_oco_exit,
)

AUTONOMOUS_PROTECTED_ROUTE_ENABLED = False
ACTIVE_LEG_STATUSES = frozenset({"accepted", "new", "partially_filled"})
CANCELED_STATUSES = frozenset({"canceled", "cancelled", "expired"})
FILLED_STATUSES = frozenset({"filled"})


def production_autonomous_route_enabled() -> bool:
    """Production wiring stays closed until a later accepted protected policy."""

    return AUTONOMOUS_PROTECTED_ROUTE_ENABLED


def require_submission_window(
    handoff: ApprovedTradeHandoff, *, now: datetime, order_class: str
) -> str:
    """Allow queued simple orders before the open. Refuse extended-hours protection."""

    if handoff.time_in_force not in {"DAY", "GTC"}:
        raise Lane2ARejected("BRACKET_TIF_UNSUPPORTED")
    closed = market_closed_at(now)
    if closed and order_class in PROTECTED_ORDER_CLASSES:
        raise Lane2ARejected("EXTENDED_HOURS_PROTECTION_UNSUPPORTED")
    if closed:
        return "QUEUED_PREMARKET"
    return "REGULAR_SESSION"


def reject_unconfirmed_premarket_fill(*, now: datetime, entry_state: str) -> None:
    """A closed session cannot claim a synthetic or inferred fill."""

    if market_closed_at(now) and entry_state in {"FILLED", "PARTIALLY_FILLED"}:
        raise Lane2ARejected("PREMARKET_FILL_UNCONFIRMED")


def run_autonomous_protected_lifecycle(
    handoff: ApprovedTradeHandoff,
    *,
    now: datetime,
    durability: DurabilityPort,
    broker: SyntheticLane2ABroker | None,
    grant: EconomicGrant | None = None,
    crash_after_post: bool = False,
) -> ApprovedTradeResult:
    """Run the Lane 2A protected state machine. Do not activate production."""

    validate_structure(handoff)
    active = grant if grant is not None else load_effective_production_grant(now=now)
    if handoff.protection_requested() and (
        active.operational or production_autonomous_route_enabled()
    ):
        raise Lane2ARejected("PROTECTIVE_EXIT_UNAUTHORIZED")
    require_grant(handoff, active, now=now)
    plan = classify_protection(handoff) if handoff.protection_requested() else None
    model = "NONE" if plan is None else plan.model
    request = serialize_entry(handoff, "preview", model)
    require_submission_window(handoff, now=now, order_class=str(request["order_class"]))
    result = run_approved_trade_lifecycle(
        handoff,
        now=now,
        durability=durability,
        broker=broker,
        grant=active,
        crash_after_post=crash_after_post,
    )
    reject_unconfirmed_premarket_fill(now=now, entry_state=result.entry_state)
    return result


def submit_native_oco_after_fill(
    handoff: ApprovedTradeHandoff,
    durability: DurabilityPort,
    broker: SyntheticLane2ABroker,
    *,
    now: datetime,
    grant: EconomicGrant,
) -> ApprovedTradeResult:
    """Submit a native OCO only after a verified fill and nested broker identities."""

    del now
    if grant.operational:
        raise Lane2ARejected("PROTECTIVE_EXIT_UNAUTHORIZED")
    record = durability.require_admitted(handoff)
    if record.entry_state != "FILLED" or record.accounting.open_position <= 0:
        raise Lane2ARejected("PARENT_FILL_REQUIRED")
    if record.protection_state == "PROTECTED":
        return _result_from_record(record, reason="PROTECTION_ALREADY_ACTIVE")
    if broker.synthetic_boundary is not True:
        raise Lane2ARejected("SYNTHETIC_BOUNDARY_REQUIRED")
    client_id = _client_id(handoff, "oco")
    request = serialize_oco_exit(handoff, client_id, record.accounting.open_position)
    durability.persist_state(
        handoff.source_instruction_id,
        entry_state=record.entry_state,
        protection_state="PROTECTION_PENDING",
    )
    try:
        response = broker.submit(request, host=handoff.host)
    except TimeoutError:
        durability.persist_state(
            handoff.source_instruction_id,
            entry_state=record.entry_state,
            protection_state="UNRESOLVED",
            blocked_reason="BROKER_OUTCOME_UNKNOWN",
        )
        return _result_from_record(
            durability.restart_view(handoff.source_instruction_id),
            reason="BROKER_OUTCOME_UNKNOWN",
        )
    try:
        observation_from_broker_payload(
            response,
            account_binding=str(getattr(durability, "account_binding", handoff.account_id)),
            reservation_id_stop=f"{handoff.source_instruction_id}:stop",
            reservation_id_target=f"{handoff.source_instruction_id}:target",
            synthetic_boundary=True,
        )
    except Lane2ARejected:
        durability.persist_state(
            handoff.source_instruction_id,
            entry_state=record.entry_state,
            protection_state="PROTECTION_GAP",
            blocked_reason="BROKER_NATIVE_OCO_UNSUPPORTED",
        )
        raise
    protection = _protection_from_broker(response, handoff)
    if protection != "PROTECTED":
        protection = "PROTECTION_GAP"
    durability.record_exit_intent(handoff.source_instruction_id, "oco_client", client_id)
    durability.persist_state(
        handoff.source_instruction_id,
        entry_state=record.entry_state,
        protection_state=protection,
        remaining_qty=record.accounting.open_position,
        blocked_reason=None if protection == "PROTECTED" else "PROTECTION_GAP",
    )
    updated = durability.restart_view(handoff.source_instruction_id)
    return ApprovedTradeResult(
        "PROTECTION_ACTIVE" if protection == "PROTECTED" else "PROTECTION_GAP",
        updated.entry_state,
        protection,
        1,
        False,
        updated.client_order_id,
        updated.filled_qty,
        updated.accounting.open_position,
        None,
        updated.accounting.unfilled_entry_qty,
        updated.accounting.open_position,
    )


def reconcile_protective_exits(
    handoff: ApprovedTradeHandoff,
    durability: DurabilityPort,
    broker: SyntheticLane2ABroker,
) -> ApprovedTradeResult:
    """Account broker-held exits. Do not submit a new SELL and do not infer cancels."""

    record = durability.require_admitted(handoff)
    parent = _protection_parent(record, broker)
    if parent is None:
        return _escalate(durability, handoff, record, "MISSING_PROTECTIVE_CHILD")
    legs = parent.get("legs")
    if not isinstance(legs, list) or not legs:
        if record.accounting.open_position > 0:
            return _escalate(durability, handoff, record, "MISSING_PROTECTIVE_CHILD")
        return _result_from_record(record, reason="HOLD")
    filled = [
        item
        for item in legs
        if isinstance(item, dict) and str(item.get("status")) in FILLED_STATUSES
    ]
    partial = [
        item
        for item in legs
        if isinstance(item, dict) and str(item.get("status")) == "partially_filled"
    ]
    if len(filled) > 1:
        return _escalate(durability, handoff, record, "SIMULTANEOUS_EXIT_CONFLICT")
    if filled:
        chosen = filled[0]
        siblings = [item for item in legs if isinstance(item, dict) and item is not chosen]
        if siblings and not _siblings_canceled(siblings):
            return _escalate(durability, handoff, record, "SIBLING_CANCEL_UNCONFIRMED")
        qty = Decimal(str(chosen.get("filled_qty", "0")))
        event = str(
            chosen.get("fill_event_id") or f"{record.client_order_id}:{chosen.get('leg')}:{qty}"
        )
        try:
            record.accounting.apply_exit_fill(event, record.accounting.cumulative_exit_fills + qty)
        except Lane2ARejected as error:
            return _escalate(durability, handoff, record, error.reason)
        open_qty = record.accounting.open_position
        closed = open_qty == 0
        durability.persist_state(
            handoff.source_instruction_id,
            entry_state="FILLED",
            remaining_qty=open_qty,
            protection_state="CLOSED" if closed else "PROTECTED",
            closed=closed,
            last_outcome="FILL",
        )
        if broker.position != open_qty:
            return _escalate(
                durability,
                handoff,
                durability.restart_view(handoff.source_instruction_id),
                "POSITION_RECONCILIATION_REQUIRED",
            )
        updated = durability.restart_view(handoff.source_instruction_id)
        return ApprovedTradeResult(
            "CLOSED" if closed else "PARTIAL_EXIT",
            "FILLED",
            "CLOSED" if closed else updated.protection_state,
            0,
            False,
            updated.client_order_id,
            updated.filled_qty,
            open_qty,
            None,
            updated.accounting.unfilled_entry_qty,
            open_qty,
        )
    if partial:
        chosen = partial[0]
        qty = Decimal(str(chosen.get("filled_qty", "0")))
        event = str(
            chosen.get("fill_event_id")
            or f"{record.client_order_id}:{chosen.get('leg')}:partial:{qty}"
        )
        record.accounting.apply_exit_fill(event, record.accounting.cumulative_exit_fills + qty)
        open_qty = record.accounting.open_position
        durability.persist_state(
            handoff.source_instruction_id,
            entry_state="FILLED",
            remaining_qty=open_qty,
            protection_state="EXIT_PARTIALLY_FILLED",
            last_outcome="PARTIAL_EXIT",
        )
        updated = durability.restart_view(handoff.source_instruction_id)
        return ApprovedTradeResult(
            "EXIT_PARTIALLY_FILLED",
            "FILLED",
            "EXIT_PARTIALLY_FILLED",
            0,
            False,
            updated.client_order_id,
            updated.filled_qty,
            open_qty,
            None,
            updated.accounting.unfilled_entry_qty,
            open_qty,
        )
    protection = _protection_from_broker(parent, handoff)
    if record.entry_state == "FILLED" and protection != "PROTECTED":
        return _escalate(durability, handoff, record, "PROTECTION_GAP")
    return _result_from_record(record, reason="HOLD")


def recover_autonomous_lifecycle(
    handoff: ApprovedTradeHandoff,
    durability: DurabilityPort,
    broker: SyntheticLane2ABroker | None,
    *,
    now: datetime,
    grant: EconomicGrant,
) -> ApprovedTradeResult:
    """Rebuild from durable state. UNKNOWN never resubmits."""

    record = durability.require_admitted_handoff(handoff)
    if record.entry_state == "UNKNOWN":
        return _result_from_record(record, reason="AMBIGUOUS_RESULT_NO_RESUBMIT")
    if record.closed or record.protection_state == "CLOSED":
        return _result_from_record(record, reason="CLOSED")
    if record.entry_state == "FILLED" and broker is not None:
        return reconcile_protective_exits(handoff, durability, broker)
    return run_autonomous_protected_lifecycle(
        handoff,
        now=now,
        durability=durability,
        broker=broker,
        grant=grant,
    )


def confirm_and_reconcile_entry(
    handoff: ApprovedTradeHandoff,
    durability: DurabilityPort,
    broker: SyntheticLane2ABroker,
    *,
    filled_qty: Decimal,
    now: datetime,
) -> ApprovedTradeResult:
    reject_unconfirmed_premarket_fill(
        now=now, entry_state="FILLED" if filled_qty > 0 else "ACKNOWLEDGED"
    )
    return confirm_entry_fill(handoff, durability, broker, filled_qty=filled_qty)


def _protection_parent(
    record: DurableTradeRecord, broker: SyntheticLane2ABroker
) -> dict[str, object] | None:
    oco_client = record.exit_intents.get("oco_client")
    if oco_client:
        found = broker.lookup(oco_client)
        if found is not None:
            return found
    if record.client_order_id is None:
        return None
    return broker.lookup(record.client_order_id)


def _siblings_canceled(siblings: list[dict[str, object]]) -> bool:
    for item in siblings:
        if not isinstance(item, dict):
            return False
        if str(item.get("status")) not in CANCELED_STATUSES:
            return False
    return True


def _escalate(
    durability: DurabilityPort,
    handoff: ApprovedTradeHandoff,
    record: DurableTradeRecord,
    reason: str,
) -> ApprovedTradeResult:
    durability.persist_state(
        handoff.source_instruction_id,
        entry_state=record.entry_state,
        protection_state="UNRESOLVED",
        blocked_reason=reason,
        remaining_qty=record.accounting.open_position,
    )
    updated = durability.restart_view(handoff.source_instruction_id)
    return ApprovedTradeResult(
        reason,
        updated.entry_state,
        "UNRESOLVED",
        0,
        False,
        updated.client_order_id,
        updated.filled_qty,
        updated.accounting.open_position,
        None,
        updated.accounting.unfilled_entry_qty,
        updated.accounting.open_position,
    )


def current_production_grant_denies_protection() -> bool:
    grant = CURRENT_PRODUCTION_GRANT
    return not (
        grant.allow_stop
        or grant.allow_target
        or grant.allow_bracket
        or grant.allow_timed_exit
        or grant.allow_close_exit
    )
