"""Autonomous PAPER entry-to-exit orchestration. Not an operational grant.

The production route remains closed. Engineering tests may exercise the
state machine with a non-operational grant and a synthetic broker. UNKNOWN
never resubmits. A queued entry is not treated as active protection.
"""

from __future__ import annotations

from collections.abc import Mapping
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
    persist_durable_broker_held_exit,
    run_approved_trade_lifecycle,
)
from swingtrade.lane2a.native_oco import (
    normalize_protection_legs,
    observation_from_broker_payload,
)
from swingtrade.lane2a.serializer import (
    PROTECTED_ORDER_CLASSES,
    serialize_entry,
    serialize_oco_exit,
)

AUTONOMOUS_PROTECTED_ROUTE_ENABLED = False
ACTIVE_LEG_STATUSES = frozenset({"accepted", "new", "partially_filled"})
CANCELED_STATUSES = frozenset({"canceled", "cancelled", "expired"})
FILLED_STATUSES = frozenset({"filled"})
STOP_LEGS = frozenset({"stop_loss", "stop"})
TARGET_LEGS = frozenset({"take_profit", "limit", "target"})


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
    inspect = getattr(durability, "inspect_admission_capacity", None)
    if callable(inspect):
        capacity = inspect()
        if getattr(capacity, "authorizes_submission", False):
            raise Lane2ARejected("SUBMISSION_NOT_AUTHORIZED")
        if getattr(capacity, "daily_ceiling", 3) != 3 or getattr(
            capacity, "campaign_ceiling", 8
        ) != 8:
            raise Lane2ARejected("ADMISSION_CEILING_MISMATCH")
    plan = classify_protection(handoff) if handoff.protection_requested() else None
    model = "NONE" if plan is None else plan.model
    request = serialize_entry(handoff, "preview", model)
    order_class = str(request.get("order_class") or "simple")
    require_submission_window(handoff, now=now, order_class=order_class)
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
    request = serialize_oco_exit(
        handoff,
        client_id,
        record.accounting.open_position,
        confirmed_filled=record.filled_qty,
        open_position=record.accounting.open_position,
        available_capacity=record.accounting.remaining_available_exit_qty,
    )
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
    protection = _protection_from_broker(_normalized_parent(response), handoff)
    if protection != "PROTECTED":
        protection = "PROTECTION_GAP"
    durability.record_exit_intent(handoff.source_instruction_id, "oco_client", client_id)
    _remember_children(record, response)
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
    if record.blocked_reason and record.protection_state == "UNRESOLVED":
        return _result_from_record(record, reason=record.blocked_reason)
    parent = _protection_parent(record, broker)
    if parent is None:
        return _escalate(durability, handoff, record, "MISSING_PROTECTIVE_CHILD")
    legs = [item for item in normalize_protection_legs(parent) if isinstance(item, dict)]
    relationship = _require_relationship(handoff, parent, legs, record)
    if relationship is not None:
        return _escalate(durability, handoff, record, relationship)
    _remember_children(record, parent)
    filled = [item for item in legs if str(item.get("status")) in FILLED_STATUSES]
    partial = [item for item in legs if str(item.get("status")) == "partially_filled"]
    if len(filled) > 1:
        return _escalate(durability, handoff, record, "SIMULTANEOUS_EXIT_CONFLICT")
    observed_position = broker.observe_position()
    if filled or partial:
        chosen = filled[0] if filled else partial[0]
        if filled:
            siblings = [item for item in legs if item is not chosen]
            sibling_error = _require_sibling_cancellation(handoff, parent, siblings)
            if sibling_error is not None:
                return _escalate(durability, handoff, record, sibling_error)
            persist_event = getattr(durability, "persist_protection_event", None)
            if callable(persist_event) and siblings:
                persist_event(
                    handoff.source_instruction_id,
                    kind="SIBLING_CANCELLED",
                    payload={
                        "filled_broker_order_id": chosen.get("id"),
                        "canceled_broker_order_ids": [item.get("id") for item in siblings],
                    },
                )
        try:
            _apply_leg_observation(record, chosen)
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
                chosen,
                exit_kind=(
                    "STOP"
                    if str(chosen.get("leg") or chosen.get("order_group_role") or "")
                    in STOP_LEGS
                    else "TARGET"
                ),
            )
        except Lane2ARejected as error:
            return _escalate(durability, handoff, record, error.reason)
        open_qty = record.accounting.open_position
        durability.persist_state(
            handoff.source_instruction_id,
            entry_state="FILLED",
            remaining_qty=open_qty,
            protection_state="EXIT_PARTIALLY_FILLED" if open_qty > 0 else record.protection_state,
            last_outcome="PARTIAL_EXIT" if partial and not filled else "FILL",
        )
        if observed_position is None:
            return _escalate(
                durability,
                handoff,
                durability.restart_view(handoff.source_instruction_id),
                "POSITION_OBSERVATION_MISSING",
            )
        if observed_position != open_qty:
            return _escalate(
                durability,
                handoff,
                durability.restart_view(handoff.source_instruction_id),
                "POSITION_RECONCILIATION_REQUIRED",
            )
        if open_qty == 0 and observed_position == 0:
            from swingtrade.lane2a.lifecycle import (
                _confirm_durable_terminal_flat,
                _release_canceled_sibling_reservation,
            )

            _release_canceled_sibling_reservation(
                durability, handoff.source_instruction_id, parent, chosen
            )
            _confirm_durable_terminal_flat(
                durability,
                handoff.source_instruction_id,
                observed_qty=observed_position,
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
            updated = durability.restart_view(handoff.source_instruction_id)
            return ApprovedTradeResult(
                "CLOSED",
                "FILLED",
                "CLOSED",
                0,
                False,
                updated.client_order_id,
                updated.filled_qty,
                open_qty,
                None,
                updated.accounting.unfilled_entry_qty,
                open_qty,
            )
        updated = durability.restart_view(handoff.source_instruction_id)
        reason = "EXIT_PARTIALLY_FILLED" if partial and not filled else "PARTIAL_EXIT"
        return ApprovedTradeResult(
            reason,
            "FILLED",
            "EXIT_PARTIALLY_FILLED" if partial and not filled else updated.protection_state,
            0,
            False,
            updated.client_order_id,
            updated.filled_qty,
            open_qty,
            None,
            updated.accounting.unfilled_entry_qty,
            open_qty,
        )
    if observed_position == 0 and record.accounting.open_position > 0:
        return _escalate(durability, handoff, record, "FLAT_WITHOUT_EXIT_EVIDENCE")
    if observed_position is None and record.accounting.open_position > 0:
        return _escalate(durability, handoff, record, "POSITION_OBSERVATION_MISSING")
    protection = _protection_from_broker(_normalized_parent(parent), handoff)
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
    if record.protection_state == "UNRESOLVED":
        return _result_from_record(record, reason=record.blocked_reason or "UNRESOLVED")
    if record.closed and record.terminal_closure_confirmed:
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
    result = confirm_entry_fill(handoff, durability, broker, filled_qty=filled_qty)
    record = durability.restart_view(handoff.source_instruction_id)
    parent = None if record.client_order_id is None else broker.lookup(record.client_order_id)
    if parent is not None:
        _remember_children(record, parent)
    return result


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


def _normalized_parent(parent: Mapping[str, object]) -> dict[str, object]:
    payload = dict(parent)
    payload["legs"] = [dict(item) for item in normalize_protection_legs(parent)]
    if str(payload.get("order_class") or "") == "oco":
        payload["status"] = "filled"
    return payload


def _remember_children(record: DurableTradeRecord, parent: Mapping[str, object]) -> None:
    parent_id = str(parent.get("id") or "")
    if parent_id:
        record.known_parent_id = parent_id
    for item in normalize_protection_legs(parent):
        role = str(item.get("leg") or item.get("order_group_role") or "")
        child_id = str(item.get("id") or "")
        if role and child_id:
            record.known_child_ids[role] = child_id


def _require_relationship(
    handoff: ApprovedTradeHandoff,
    parent: Mapping[str, object],
    legs: list[dict[str, object]],
    record: DurableTradeRecord,
) -> str | None:
    order_class = str(parent.get("order_class") or "").lower()
    expected = _expected_roles(handoff, order_class)
    observed = {
        str(item.get("leg") or item.get("order_group_role") or "")
        for item in legs
        if str(item.get("leg") or item.get("order_group_role") or "")
    }
    if expected - observed:
        return "MISSING_PROTECTIVE_CHILD"
    if observed - expected:
        return "UNEXPECTED_SIBLING"
    parent_id = str(parent.get("id") or "")
    if parent_id == "":
        return "BROKER_IDENTITY_CONFLICT"
    if record.known_parent_id not in {None, parent_id}:
        return "BROKER_IDENTITY_CONFLICT"
    if parent.get("stale") is True:
        return "OBSERVATION_STALE"
    for role, child_id in record.known_child_ids.items():
        current = next(
            (
                str(item.get("id") or "")
                for item in legs
                if str(item.get("leg") or item.get("order_group_role") or "") == role
            ),
            "",
        )
        if current == "":
            return "MISSING_PROTECTIVE_CHILD"
        if current != child_id:
            return "BROKER_IDENTITY_CONFLICT"
    return None


def _expected_roles(handoff: ApprovedTradeHandoff, order_class: str) -> set[str]:
    if order_class == "oto":
        roles: set[str] = set()
        if handoff.stop_loss_price is not None:
            roles.add("stop_loss")
        if handoff.take_profit_targets:
            roles.add("take_profit")
        return roles
    if order_class in {"bracket", "oco"}:
        return {"stop_loss", "take_profit"}
    roles = set()
    if handoff.stop_loss_price is not None:
        roles.add("stop_loss")
    if handoff.take_profit_targets:
        roles.add("take_profit")
    return roles


def _require_sibling_cancellation(
    handoff: ApprovedTradeHandoff,
    parent: Mapping[str, object],
    siblings: list[dict[str, object]],
) -> str | None:
    order_class = str(parent.get("order_class") or "").lower()
    sibling_required = order_class in {"bracket", "oco"} or (
        handoff.stop_loss_price is not None and bool(handoff.take_profit_targets)
    )
    if sibling_required and not siblings:
        return "MISSING_SIBLING"
    if siblings and not _siblings_canceled(siblings):
        return "SIBLING_CANCEL_UNCONFIRMED"
    return None


def _siblings_canceled(siblings: list[dict[str, object]]) -> bool:
    for item in siblings:
        if str(item.get("status")) not in CANCELED_STATUSES:
            return False
    return True


def _apply_leg_observation(record: DurableTradeRecord, chosen: Mapping[str, object]) -> None:
    broker_order_id = str(chosen.get("id") or "")
    qty = Decimal(str(chosen.get("filled_qty", "0")))
    fill_id = chosen.get("fill_event_id")
    execution = isinstance(fill_id, str) and fill_id != ""
    observation_id = str(fill_id) if execution else f"snapshot:{broker_order_id}"
    record.accounting.apply_exit_order_observation(
        broker_order_id=broker_order_id,
        observation_id=observation_id,
        cumulative_qty=qty,
        execution_event=execution,
    )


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
