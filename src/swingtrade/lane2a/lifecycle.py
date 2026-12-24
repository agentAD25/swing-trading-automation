"""Lane 2A approved-trade lifecycle. Reuses the certified Lane 2 entry path.

Production POST remains gated by the existing operational release. Synthetic
boundaries are engineering verification only. A successful HTTP response is
not a fill. Ambiguous broker outcomes are never resubmitted.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from swingtrade.alpaca_paper_campaign import PAPER_HOST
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
from swingtrade.lane2a.authority import CURRENT_PRODUCTION_GRANT, EconomicGrant, require_grant
from swingtrade.lane2a.broker import SyntheticLane2ABroker, classify_entry_response
from swingtrade.lane2a.capability import classify_protection, require_whole_share_allocation
from swingtrade.lane2a.contract import (
    ApprovedTradeHandoff,
    allocate_target_quantities,
    validate_handoff,
)
from swingtrade.lane2a.durability import SyntheticDurabilityPort
from swingtrade.lane2a.errors import Lane2ARejected
from swingtrade.lane2a.exits import (
    MarketObservation,
    evaluate_time_rules,
    protection_status,
    target_plan,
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

    @property
    def submit_permitted(self) -> bool:
        return False


def consume_approved_trade(
    handoff: ApprovedTradeHandoff,
    *,
    now: datetime,
    grant: EconomicGrant | None = None,
) -> ApprovedTradeHandoff:
    """Admit one immutable approved handoff. Email is never sufficient."""

    admitted = validate_handoff(handoff, now=now)
    require_grant(admitted, grant or CURRENT_PRODUCTION_GRANT, now=now)
    return admitted


def run_approved_trade_lifecycle(
    handoff: ApprovedTradeHandoff,
    *,
    now: datetime,
    durability: SyntheticDurabilityPort,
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
    """Run the approved-trade lifecycle against durability and broker ports."""

    active_grant = grant or CURRENT_PRODUCTION_GRANT
    consume_approved_trade(handoff, now=now, grant=active_grant)
    record = durability.admit(handoff)
    if record.entry_state in {"UNKNOWN", "SUBMITTED"}:
        return _reconcile(handoff, durability, broker, record.client_order_id)
    if record.entry_state in {"ACKNOWLEDGED", "FILLED", "REJECTED", "CANCELED", "EXPIRED"}:
        if record.entry_state == "FILLED":
            return _manage_exits(
                handoff,
                durability,
                broker,
                now=now,
                observation=observation,
                grant=active_grant,
            )
        return ApprovedTradeResult(
            "AMBIGUOUS_RESULT_NO_RESUBMIT"
            if record.entry_state in {"ACKNOWLEDGED", "UNKNOWN"}
            else record.entry_state,
            record.entry_state,
            record.protection_state,
            0,
            False,
            record.client_order_id,
            record.filled_qty,
            record.remaining_qty,
        )
    if record.last_outcome in {"UNKNOWN", "ACKNOWLEDGED", "FILL", "REJECTED"}:
        return ApprovedTradeResult(
            "AMBIGUOUS_RESULT_NO_RESUBMIT",
            record.entry_state,
            record.protection_state,
            0,
            False,
            record.client_order_id,
            record.filled_qty,
            record.remaining_qty,
        )

    if not handoff.protection_requested() and not handoff.time_rules:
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
    if active_grant.operational:
        raise Lane2ARejected("PROTECTIVE_EXIT_UNAUTHORIZED")
    return _run_protected_entry(
        handoff,
        durability,
        broker,
        now=now,
        crash_after_post=crash_after_post,
        observation=observation,
        grant=active_grant,
    )


def _run_certified_entry(
    handoff: ApprovedTradeHandoff,
    durability: SyntheticDurabilityPort,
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
    _intent, _identity, broker_id = identities(order, observed_at=observed.observed_at)
    durability.persist_state(
        handoff.source_instruction_id,
        entry_state="PREPARED",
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
    durability.persist_state(
        handoff.source_instruction_id,
        entry_state=mapped,
        last_outcome=result.outcome,
        filled_qty=filled,
        remaining_qty=handoff.quantity - filled,
        protection_state="UNPROTECTED",
        client_order_id=result.broker_client_order_id,
    )
    return ApprovedTradeResult(
        result.reason,
        mapped,
        "UNPROTECTED",
        result.submit_calls,
        False,
        result.broker_client_order_id,
        filled,
        handoff.quantity - filled,
        result,
    )


def _run_protected_entry(
    handoff: ApprovedTradeHandoff,
    durability: SyntheticDurabilityPort,
    broker: SyntheticLane2ABroker,
    *,
    now: datetime,
    crash_after_post: bool,
    observation: MarketObservation | None,
    grant: EconomicGrant,
) -> ApprovedTradeResult:
    del now
    plan = classify_protection(handoff)
    allocations = allocate_target_quantities(handoff.quantity, handoff.take_profit_targets)
    require_whole_share_allocation(handoff.quantity, allocations)
    if plan.model == "SEQUENTIAL_OCO_AFTER_FILL" and not grant.allow_multi_target:
        raise Lane2ARejected("MULTI_TARGET_UNAUTHORIZED")
    client_id = _client_id(handoff, "entry")
    request = _entry_request(handoff, client_id, plan.model)
    durability.persist_state(
        handoff.source_instruction_id,
        entry_state="PREPARED",
        client_order_id=client_id,
        protection_state="PROTECTION_PENDING",
    )
    durability.persist_state(handoff.source_instruction_id, entry_state="SUBMITTED")
    try:
        if crash_after_post:
            broker.fault = "crash_after_post"
        response = broker.submit(request, host=handoff.host)
    except TimeoutError:
        durability.persist_state(
            handoff.source_instruction_id,
            entry_state="UNKNOWN",
            last_outcome="UNKNOWN",
            protection_state="PROTECTION_PENDING",
        )
        return ApprovedTradeResult(
            "BROKER_OUTCOME_UNKNOWN",
            "UNKNOWN",
            "PROTECTION_PENDING",
            1,
            False,
            client_id,
            Decimal("0"),
            handoff.quantity,
        )
    durability.persist_ack(handoff.source_instruction_id, dict(response))
    state, filled = classify_entry_response(
        response, expected_client_order_id=client_id, expected_qty=handoff.quantity
    )
    filled_qty = filled or Decimal("0")
    protection = "PROTECTION_PENDING"
    if state == "FILLED":
        protection = _protection_from_broker(response)
        if protection != "PROTECTED":
            protection = "PROTECTION_GAP"
    durability.persist_state(
        handoff.source_instruction_id,
        entry_state=state,
        last_outcome=state,
        filled_qty=filled_qty,
        remaining_qty=filled_qty,
        protection_state=protection,
        broker_entry_id=str(response.get("id", "")),
        client_order_id=client_id,
    )
    return ApprovedTradeResult(
        state,
        state,
        protection,
        1,
        False,
        client_id,
        filled_qty,
        filled_qty,
    )


def confirm_entry_fill(
    handoff: ApprovedTradeHandoff,
    durability: SyntheticDurabilityPort,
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
    protection = "UNPROTECTED"
    if handoff.protection_requested():
        protection = _protection_from_broker(response)
        if state == "PARTIALLY_FILLED":
            protection = "PROTECTION_GAP"
        elif protection != "PROTECTED":
            protection = "PROTECTION_GAP"
    durability.persist_state(
        handoff.source_instruction_id,
        entry_state=state,
        filled_qty=qty,
        remaining_qty=qty,
        protection_state=protection,
        last_outcome=state,
    )
    return ApprovedTradeResult(
        state,
        state,
        protection,
        0,
        False,
        record.client_order_id,
        qty,
        qty,
    )


def trigger_protective_leg(
    handoff: ApprovedTradeHandoff,
    durability: SyntheticDurabilityPort,
    broker: SyntheticLane2ABroker,
    *,
    leg: str,
) -> ApprovedTradeResult:
    record = durability.require_admitted(handoff)
    if record.protection_state != "PROTECTED":
        raise Lane2ARejected("PROTECTION_GAP")
    if record.client_order_id is None:
        raise Lane2ARejected("CLIENT_ORDER_ID_REJECTED")
    broker.trigger_leg(record.client_order_id, leg)
    durability.persist_state(
        handoff.source_instruction_id,
        entry_state="FILLED",
        filled_qty=record.filled_qty,
        remaining_qty=Decimal("0"),
        protection_state="CLOSED",
        closed=True,
        last_outcome="FILL",
    )
    durability.record_exit_intent(handoff.source_instruction_id, f"{leg}", "FILLED")
    return ApprovedTradeResult(
        "CLOSED",
        "FILLED",
        "CLOSED",
        0,
        False,
        record.client_order_id,
        record.filled_qty,
        Decimal("0"),
    )


def manage_time_exit(
    handoff: ApprovedTradeHandoff,
    durability: SyntheticDurabilityPort,
    broker: SyntheticLane2ABroker | None,
    *,
    now: datetime,
    observation: MarketObservation | None,
    grant: EconomicGrant,
) -> ApprovedTradeResult:
    return _manage_exits(
        handoff, durability, broker, now=now, observation=observation, grant=grant
    )


def _manage_exits(
    handoff: ApprovedTradeHandoff,
    durability: SyntheticDurabilityPort,
    broker: SyntheticLane2ABroker | None,
    *,
    now: datetime,
    observation: MarketObservation | None,
    grant: EconomicGrant,
) -> ApprovedTradeResult:
    record = durability.require_admitted(handoff)
    if not grant.allow_timed_exit and handoff.time_rules:
        raise Lane2ARejected("TIMED_EXIT_UNAUTHORIZED")
    if not grant.allow_close_exit and handoff.time_rules:
        raise Lane2ARejected("TIMED_EXIT_UNAUTHORIZED")
    decision = evaluate_time_rules(
        handoff,
        now=now,
        position_qty=record.filled_qty if not record.closed else Decimal("0"),
        observation=observation,
        already_closed=record.closed,
        filled_target=False,
    )
    if decision is None or not decision.due:
        return ApprovedTradeResult(
            "HOLD",
            record.entry_state,
            record.protection_state,
            0,
            False,
            record.client_order_id,
            record.filled_qty,
            record.remaining_qty,
        )
    prior = record.exit_intents.get(decision.once_only_id)
    if prior in {"SUBMITTED", "FILLED", "CLOSED"}:
        return ApprovedTradeResult(
            "EXIT_ALREADY_INTENDED",
            record.entry_state,
            record.protection_state,
            0,
            False,
            record.client_order_id,
            record.filled_qty,
            record.remaining_qty,
        )
    if decision.reason == "EXIT_DEFERRED_MARKET_CLOSED":
        durability.record_exit_intent(
            handoff.source_instruction_id, decision.once_only_id, "DEFERRED"
        )
        return ApprovedTradeResult(
            "EXIT_DEFERRED_MARKET_CLOSED",
            record.entry_state,
            record.protection_state,
            0,
            False,
            record.client_order_id,
            record.filled_qty,
            record.remaining_qty,
        )
    if broker is None:
        raise Lane2ARejected("SYNTHETIC_BOUNDARY_REQUIRED")
    if decision.close_quantity > broker.position:
        raise Lane2ARejected("OVERFILL_DENIED")
    durability.record_exit_intent(
        handoff.source_instruction_id, decision.once_only_id, "SUBMITTED"
    )
    if record.client_order_id:
        broker.cancel(record.client_order_id)
        broker.position = max(Decimal("0"), broker.position - decision.close_quantity)
    durability.persist_state(
        handoff.source_instruction_id,
        entry_state=record.entry_state,
        remaining_qty=Decimal("0"),
        protection_state="CLOSED",
        closed=True,
    )
    durability.record_exit_intent(
        handoff.source_instruction_id, decision.once_only_id, "CLOSED"
    )
    return ApprovedTradeResult(
        decision.reason,
        record.entry_state,
        "CLOSED",
        1,
        False,
        record.client_order_id,
        record.filled_qty,
        Decimal("0"),
    )


def _reconcile(
    handoff: ApprovedTradeHandoff,
    durability: SyntheticDurabilityPort,
    broker: SyntheticLane2ABroker | None,
    client_order_id: str | None,
) -> ApprovedTradeResult:
    if broker is None or client_order_id is None:
        return ApprovedTradeResult(
            "RECONCILE_REQUIRED",
            "UNKNOWN",
            "PROTECTION_PENDING",
            0,
            False,
            client_order_id,
            Decimal("0"),
            handoff.quantity,
        )
    found = broker.lookup(client_order_id)
    if found is None:
        return ApprovedTradeResult(
            "RECONCILE_REQUIRED",
            "UNKNOWN",
            "PROTECTION_PENDING",
            0,
            False,
            client_order_id,
            Decimal("0"),
            handoff.quantity,
        )
    state, filled = classify_entry_response(
        found, expected_client_order_id=client_order_id, expected_qty=handoff.quantity
    )
    qty = filled or Decimal("0")
    protection = "UNPROTECTED"
    if handoff.protection_requested():
        protection = _protection_from_broker(found)
        if state != "FILLED" or protection != "PROTECTED":
            protection = "PROTECTION_GAP" if state == "FILLED" else "PROTECTION_PENDING"
    durability.persist_state(
        handoff.source_instruction_id,
        entry_state=state,
        filled_qty=qty,
        remaining_qty=qty,
        protection_state=protection,
        last_outcome=state,
        broker_entry_id=str(found.get("id", "")),
    )
    return ApprovedTradeResult(
        "RECONCILED",
        state,
        protection,
        0,
        False,
        client_order_id,
        qty,
        qty,
    )


def _entry_request(
    handoff: ApprovedTradeHandoff, client_id: str, model: str
) -> dict[str, object]:
    request: dict[str, object] = {
        "symbol": handoff.instrument,
        "qty": canonical_decimal(handoff.quantity),
        "side": "buy" if handoff.side == "BUY" else "sell",
        "type": "limit",
        "time_in_force": handoff.time_in_force.lower(),
        "limit_price": canonical_decimal(handoff.entry_limit_price),
        "client_order_id": client_id,
        "host": PAPER_HOST,
    }
    if model == "BRACKET":
        target = handoff.take_profit_targets[0]
        request["order_class"] = "bracket"
        request["take_profit"] = {"limit_price": canonical_decimal(target.price)}
        stop_price = canonical_decimal(handoff.stop_loss_price or Decimal("0"))
        request["stop_loss"] = {"stop_price": stop_price}
    elif model == "SEQUENTIAL_OCO_AFTER_FILL":
        request["order_class"] = "simple"
        request["multi_target_plan"] = [
            {
                "rank": target.rank,
                "price": canonical_decimal(target.price),
            }
            for target in handoff.take_profit_targets
        ]
    return request


def _protection_from_broker(response: Mapping[str, object]) -> str:
    legs = response.get("legs")
    if not isinstance(legs, list) or not legs:
        marker = response.get("protection")
        if marker == "PROTECTED":
            return "PROTECTED"
        return "PROTECTION_GAP"
    stop_accepted = False
    target_accepted = False
    stop_rejected = False
    target_rejected = False
    for item in legs:
        if not isinstance(item, dict):
            continue
        status = str(item.get("status", ""))
        if item.get("leg") == "stop_loss":
            stop_accepted = status in {"accepted", "new", "held", "filled"}
            stop_rejected = status == "rejected"
        if item.get("leg") == "take_profit":
            target_accepted = status in {"accepted", "new", "held", "filled"}
            target_rejected = status == "rejected"
    parent_filled = str(response.get("status")) == "filled"
    return protection_status(
        parent_filled=parent_filled,
        stop_accepted=stop_accepted,
        target_accepted=target_accepted,
        stop_rejected=stop_rejected,
        target_rejected=target_rejected,
    )


def _map_lane2_outcome(outcome: str) -> str:
    mapping = {
        "ACKNOWLEDGED": "ACKNOWLEDGED",
        "FILL": "FILLED",
        "REJECTED": "REJECTED",
        "UNKNOWN": "UNKNOWN",
        "NONE": "PREPARED",
    }
    return mapping.get(outcome, outcome if outcome in ENTRY_STATES else "UNKNOWN")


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


def apply_multi_target_fill(
    handoff: ApprovedTradeHandoff,
    durability: SyntheticDurabilityPort,
    *,
    rank: int,
    filled_qty: Decimal,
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
    if filled_qty > allocation or filled_qty > record.remaining_qty:
        raise Lane2ARejected("OVERFILL_DENIED")
    remaining = record.remaining_qty - filled_qty
    durability.record_exit_intent(
        handoff.source_instruction_id, f"target-{rank}", "FILLED"
    )
    durability.persist_state(
        handoff.source_instruction_id,
        entry_state="FILLED",
        remaining_qty=remaining,
        protection_state="PROTECTED" if remaining > 0 else "CLOSED",
        closed=remaining == 0,
    )
    return ApprovedTradeResult(
        "TARGET_FILL",
        "FILLED",
        "PROTECTED" if remaining > 0 else "CLOSED",
        0,
        False,
        record.client_order_id,
        record.filled_qty,
        remaining,
    )
