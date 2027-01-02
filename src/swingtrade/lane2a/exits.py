"""Offline protective, multi-target, and time-based exit evaluation."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from swingtrade.alpaca_paper_market_calendar import (
    EARLY_CLOSE,
    EARLY_CLOSES,
    EASTERN,
    REGULAR_CLOSE,
    REGULAR_OPEN,
    eastern_moment,
    is_holiday,
)
from swingtrade.lane2a.contract import (
    SUPPORTED_CONDITIONS,
    ApprovedTradeHandoff,
    TimeRule,
    allocate_target_quantities,
)
from swingtrade.lane2a.errors import Lane2ARejected


@dataclass(frozen=True)
class MarketObservation:
    last_price: Decimal | None
    observed_at: datetime
    stale: bool = False


@dataclass(frozen=True)
class ExitDecision:
    due: bool
    reason: str
    once_only_id: str
    close_quantity: Decimal


def session_close_instant(session_date: str) -> datetime:
    try:
        day = date.fromisoformat(session_date)
    except ValueError as error:
        raise Lane2ARejected("INVALID_MARKET_DATE") from error
    noon = datetime.combine(day, time(12, 0), tzinfo=EASTERN)
    if is_holiday(noon):
        raise Lane2ARejected("INVALID_MARKET_DATE")
    close_time = EARLY_CLOSE if day in EARLY_CLOSES else REGULAR_CLOSE
    return datetime.combine(day, close_time, tzinfo=EASTERN)


def market_closed_at(moment: datetime) -> bool:
    local = eastern_moment(moment)
    if is_holiday(local):
        return True
    clock = local.timetz().replace(tzinfo=None)
    close_time = EARLY_CLOSE if local.date() in EARLY_CLOSES else REGULAR_CLOSE
    return clock < REGULAR_OPEN or clock >= close_time


def next_regular_open(moment: datetime) -> datetime:
    local = eastern_moment(moment)
    candidate = local
    for _ in range(10):
        open_at = datetime.combine(candidate.date(), REGULAR_OPEN, tzinfo=EASTERN)
        if not is_holiday(open_at) and candidate <= open_at:
            return open_at
        next_day = candidate.date() + timedelta(days=1)
        candidate = datetime.combine(next_day, time(12, 0), tzinfo=EASTERN)
    raise Lane2ARejected("INVALID_MARKET_DATE")


def evaluate_time_rules(
    handoff: ApprovedTradeHandoff,
    *,
    now: datetime,
    position_qty: Decimal,
    observation: MarketObservation | None,
    already_closed: bool,
    filled_target: bool,
) -> ExitDecision | None:
    if already_closed or position_qty <= 0:
        return ExitDecision(False, "POSITION_ALREADY_CLOSED", "none", Decimal("0"))
    due: list[ExitDecision] = []
    for rule in handoff.time_rules:
        decision = _evaluate_rule(
            handoff,
            rule,
            now=now,
            position_qty=position_qty,
            observation=observation,
            filled_target=filled_target,
        )
        if decision is not None and decision.due:
            due.append(decision)
    if not due:
        return None
    winner = due[0]
    return ExitDecision(True, winner.reason, winner.once_only_id, position_qty)


def protection_status(
    *,
    parent_filled: bool,
    stop_accepted: bool,
    target_accepted: bool,
    stop_rejected: bool,
    target_rejected: bool,
    require_stop: bool = True,
    require_target: bool = True,
) -> str:
    if not parent_filled:
        return "PROTECTION_PENDING"
    if require_stop and (stop_rejected or not stop_accepted):
        return "PROTECTION_GAP"
    if require_target and (target_rejected or not target_accepted):
        return "PROTECTION_GAP"
    if not require_stop and not require_target:
        return "PROTECTION_GAP"
    return "PROTECTED"


def remaining_after_targets(filled_qty: Decimal, allocated: tuple[Decimal, ...]) -> Decimal:
    used = sum(allocated, Decimal("0"))
    if used > filled_qty:
        raise Lane2ARejected("OVERFILL_DENIED")
    return filled_qty - used


def target_plan(handoff: ApprovedTradeHandoff, filled_qty: Decimal) -> tuple[Decimal, ...]:
    allocations = allocate_target_quantities(handoff.quantity, handoff.take_profit_targets)
    if sum(allocations, Decimal("0")) > filled_qty:
        raise Lane2ARejected("OVERFILL_DENIED")
    return allocations


def _evaluate_rule(
    handoff: ApprovedTradeHandoff,
    rule: TimeRule,
    *,
    now: datetime,
    position_qty: Decimal,
    observation: MarketObservation | None,
    filled_target: bool,
) -> ExitDecision | None:
    once = f"{handoff.source_instruction_id}:{rule.kind}"
    if rule.kind == "CANCEL_PROTECTIVE_AFTER_CLOSE":
        return None
    if rule.kind == "CLOSE_AT_SESSION_END":
        close_at = session_close_instant(rule.session_date or "")
        if now >= close_at:
            return ExitDecision(True, "SESSION_END_EXIT", once, position_qty)
        return ExitDecision(False, "SESSION_END_PENDING", once, Decimal("0"))
    instant = rule.instant
    if instant is None:
        raise Lane2ARejected("TIME_RULE_INSTANT_REQUIRED")
    if now < instant:
        return ExitDecision(False, "TIME_RULE_PENDING", once, Decimal("0"))
    if market_closed_at(now) and rule.kind != "CANCEL_UNFILLED_ENTRY_AFTER":
        return ExitDecision(True, "EXIT_DEFERRED_MARKET_CLOSED", once, position_qty)
    if rule.kind == "CLOSE_BY_INSTANT":
        return ExitDecision(True, "CLOSE_BY_INSTANT", once, position_qty)
    if rule.kind == "CANCEL_UNFILLED_ENTRY_AFTER":
        return ExitDecision(True, "CANCEL_UNFILLED_ENTRY", once, Decimal("0"))
    if rule.kind == "EXIT_AFTER_MAX_HOLDING":
        return ExitDecision(True, "MAX_HOLDING_EXIT", once, position_qty)
    if rule.kind == "EXIT_IF_TARGET_NOT_REACHED_BY":
        if filled_target:
            return ExitDecision(False, "TARGET_ALREADY_REACHED", once, Decimal("0"))
        return ExitDecision(True, "TARGET_NOT_REACHED_EXIT", once, position_qty)
    if rule.kind == "EVALUATE_CONDITION_AT":
        return _evaluate_condition(
            handoff, rule, now=now, position_qty=position_qty, observation=observation, once=once
        )
    raise Lane2ARejected("TIME_RULE_UNSUPPORTED")


def _evaluate_condition(
    handoff: ApprovedTradeHandoff,
    rule: TimeRule,
    *,
    now: datetime,
    position_qty: Decimal,
    observation: MarketObservation | None,
    once: str,
) -> ExitDecision:
    del now
    if rule.condition not in SUPPORTED_CONDITIONS:
        raise Lane2ARejected("CONDITION_UNSUPPORTED")
    if observation is None or observation.stale or observation.last_price is None:
        raise Lane2ARejected("CONDITION_DATA_UNAVAILABLE")
    price = observation.last_price
    if rule.condition == "POSITION_STILL_OPEN":
        due = position_qty > 0
    elif rule.condition == "TARGET_NOT_REACHED":
        target = handoff.take_profit_targets[0].price if handoff.take_profit_targets else None
        if target is None:
            raise Lane2ARejected("CONDITION_UNSUPPORTED")
        due = price < target
    elif rule.condition == "LAST_PRICE_AT_OR_BELOW_STOP":
        if handoff.stop_loss_price is None:
            raise Lane2ARejected("CONDITION_UNSUPPORTED")
        due = price <= handoff.stop_loss_price
    elif rule.condition == "LAST_PRICE_AT_OR_ABOVE_TARGET":
        target = handoff.take_profit_targets[0].price if handoff.take_profit_targets else None
        if target is None:
            raise Lane2ARejected("CONDITION_UNSUPPORTED")
        due = price >= target
    else:
        raise Lane2ARejected("CONDITION_UNSUPPORTED")
    if due:
        return ExitDecision(True, "CONDITIONAL_EXIT", once, position_qty)
    return ExitDecision(False, "CONDITION_NOT_MET", once, Decimal("0"))
