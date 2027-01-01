"""Versioned instruction-completion schema. This is not a broker grant."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from swingtrade.lane3a.calendar_rules import require_trading_instant, session_close_instant
from swingtrade.lane3a.decimals import canonical_decimal, parse_decimal
from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.types import (
    LIVE_HOST,
    PAPER_HOST,
    SCHEMA_VERSION,
    FieldProvenance,
    ProvenancedValue,
    TimeRuleKind,
)


@dataclass(frozen=True)
class ProfitTarget:
    price: Decimal
    quantity: Decimal | None
    percent: Decimal | None
    provenance: FieldProvenance


@dataclass(frozen=True)
class TimeRule:
    kind: TimeRuleKind
    instant: datetime | None
    session_date: str | None
    condition: str | None
    provenance: FieldProvenance


@dataclass(frozen=True)
class CompletedInstruction:
    """Deterministic completed instruction. Approval is not execution authority."""

    schema_version: str
    source_instruction_id: str
    source_content_digest: str
    source_fingerprint: str
    source_received_at: datetime
    source_signal_at: datetime | None
    approval_request_id: str
    completion_revision: int
    instrument: str
    side: str
    quantity: Decimal
    entry_order_type: str
    entry_limit_price: Decimal
    time_in_force: str
    entry_valid_until: datetime
    max_notional: Decimal
    stop_loss_price: Decimal
    stop_trigger_type: str
    take_profit_targets: tuple[ProfitTarget, ...]
    maximum_position_risk: Decimal | None
    maximum_holding_period: str | None
    time_rules: tuple[TimeRule, ...]
    environment: str
    host: str
    economic_authorization_ref: str
    approval_identity: str
    approval_expiration: datetime
    campaign_id: str
    instruction_status: str
    idempotency_key: str
    field_provenance: tuple[tuple[str, str], ...]

    def target_quantities(self) -> tuple[Decimal, ...]:
        allocated = Decimal("0")
        quantities: list[Decimal] = []
        for target in self.take_profit_targets:
            if target.quantity is not None:
                qty = target.quantity
            elif target.percent is not None:
                qty = (self.quantity * target.percent) / Decimal("100")
            else:
                raise TradeCompletionRejected("TARGET_ALLOCATION_MISSING")
            allocated += qty
            quantities.append(qty)
        if allocated > self.quantity:
            raise TradeCompletionRejected("TARGET_ALLOCATION_EXCEEDS_POSITION")
        return tuple(quantities)


def complete_instruction(
    *,
    source_instruction_id: str,
    source_content_digest: str,
    source_fingerprint: str,
    source_received_at: datetime,
    source_signal_at: datetime | None,
    approval_request_id: str,
    completion_revision: int,
    instrument: ProvenancedValue,
    side: ProvenancedValue,
    quantity: ProvenancedValue,
    entry_order_type: ProvenancedValue,
    entry_limit_price: ProvenancedValue,
    time_in_force: ProvenancedValue,
    entry_valid_until: datetime,
    max_notional: Decimal,
    stop_loss_price: ProvenancedValue,
    stop_trigger_type: str,
    targets: tuple[ProfitTarget, ...],
    time_rules: tuple[TimeRule, ...],
    economic_authorization_ref: str,
    approval_identity: str,
    approval_expiration: datetime,
    campaign_id: str,
    host: str = PAPER_HOST,
) -> CompletedInstruction:
    """Validate and freeze one completed instruction. LIVE hosts are refused."""

    if host == LIVE_HOST or host != PAPER_HOST:
        raise TradeCompletionRejected("LIVE_HOST_DENIED" if host == LIVE_HOST else "HOST_DENIED")
    if completion_revision < 1:
        raise TradeCompletionRejected("REVISION_REJECTED")
    _require_digest(source_content_digest)
    _require_digest(source_fingerprint)
    qty = parse_decimal(quantity.value, field="quantity")
    limit = parse_decimal(entry_limit_price.value, field="entry_limit_price")
    stop = parse_decimal(stop_loss_price.value, field="stop_loss_price")
    if not targets:
        raise TradeCompletionRejected("TARGET_REQUIRED")
    if stop_trigger_type not in {"STOP", "STOP_LIMIT", "LAST", "CLOSE"}:
        raise TradeCompletionRejected("STOP_TRIGGER_UNSUPPORTED")
    if side.value not in {"BUY", "SELL"}:
        raise TradeCompletionRejected("SIDE_REJECTED")
    if side.value == "BUY" and stop >= limit:
        raise TradeCompletionRejected("STOP_NOT_PROTECTIVE")
    if side.value == "SELL" and stop <= limit:
        raise TradeCompletionRejected("STOP_NOT_PROTECTIVE")
    for target in targets:
        if side.value == "BUY" and target.price <= limit:
            raise TradeCompletionRejected("TARGET_NOT_PROFITABLE")
        if side.value == "SELL" and target.price >= limit:
            raise TradeCompletionRejected("TARGET_NOT_PROFITABLE")
    require_trading_instant(entry_valid_until)
    require_trading_instant(approval_expiration)
    _validate_targets(qty, targets)
    _validate_time_rules(time_rules)
    notional = qty * limit
    if notional > max_notional:
        raise TradeCompletionRejected("MAX_NOTIONAL_EXCEEDED")
    provenance = (
        ("instrument", instrument.provenance.value),
        ("side", side.provenance.value),
        ("quantity", quantity.provenance.value),
        ("entry_order_type", entry_order_type.provenance.value),
        ("entry_limit_price", entry_limit_price.provenance.value),
        ("time_in_force", time_in_force.provenance.value),
        ("stop_loss_price", stop_loss_price.provenance.value),
    )
    identity = "|".join(
        (
            SCHEMA_VERSION,
            source_instruction_id,
            source_content_digest,
            approval_request_id,
            str(completion_revision),
            instrument.value,
            side.value,
            canonical_decimal(qty),
            canonical_decimal(limit),
            canonical_decimal(stop),
        )
    )
    return CompletedInstruction(
        schema_version=SCHEMA_VERSION,
        source_instruction_id=source_instruction_id,
        source_content_digest=source_content_digest,
        source_fingerprint=source_fingerprint,
        source_received_at=source_received_at,
        source_signal_at=source_signal_at,
        approval_request_id=approval_request_id,
        completion_revision=completion_revision,
        instrument=instrument.value,
        side=side.value,
        quantity=qty,
        entry_order_type=entry_order_type.value,
        entry_limit_price=limit,
        time_in_force=time_in_force.value,
        entry_valid_until=entry_valid_until,
        max_notional=max_notional,
        stop_loss_price=stop,
        stop_trigger_type=stop_trigger_type,
        take_profit_targets=targets,
        maximum_position_risk=None,
        maximum_holding_period=None if not time_rules else _holding_label(time_rules),
        time_rules=time_rules,
        environment="PAPER",
        host=PAPER_HOST,
        economic_authorization_ref=economic_authorization_ref,
        approval_identity=approval_identity,
        approval_expiration=approval_expiration,
        campaign_id=campaign_id,
        instruction_status="APPROVED_NOT_EXECUTABLE",
        idempotency_key=identity,
        field_provenance=provenance,
    )


def _validate_targets(quantity: Decimal, targets: tuple[ProfitTarget, ...]) -> None:
    allocated = Decimal("0")
    percents = Decimal("0")
    saw_qty = False
    saw_pct = False
    for target in targets:
        if target.quantity is not None and target.percent is not None:
            raise TradeCompletionRejected("TARGET_ALLOCATION_CONFLICT")
        if target.quantity is not None:
            saw_qty = True
            if target.quantity <= 0:
                raise TradeCompletionRejected("TARGET_ALLOCATION_INVALID")
            allocated += target.quantity
        elif target.percent is not None:
            saw_pct = True
            if target.percent <= 0:
                raise TradeCompletionRejected("TARGET_ALLOCATION_INVALID")
            percents += target.percent
        else:
            raise TradeCompletionRejected("TARGET_ALLOCATION_MISSING")
    if saw_qty and saw_pct:
        raise TradeCompletionRejected("TARGET_ALLOCATION_CONFLICT")
    if saw_qty and allocated > quantity:
        raise TradeCompletionRejected("TARGET_ALLOCATION_EXCEEDS_POSITION")
    if saw_pct and percents > Decimal("100"):
        raise TradeCompletionRejected("TARGET_ALLOCATION_EXCEEDS_POSITION")


def _validate_time_rules(rules: tuple[TimeRule, ...]) -> None:
    kinds = [rule.kind for rule in rules]
    if len(kinds) != len(set(kinds)):
        raise TradeCompletionRejected("CONTRADICTORY_TIME_RULES")
    for rule in rules:
        if rule.kind is TimeRuleKind.CLOSE_AT_SESSION_END:
            if not rule.session_date:
                raise TradeCompletionRejected("INVALID_MARKET_DATE")
            session_close_instant(rule.session_date)
        elif rule.kind is TimeRuleKind.CANCEL_PROTECTIVE_AFTER_CLOSE:
            continue
        elif rule.kind is TimeRuleKind.EVALUATE_CONDITION_AT:
            if not rule.condition or rule.instant is None:
                raise TradeCompletionRejected("CONDITION_REQUIRED")
            require_trading_instant(rule.instant)
        else:
            if rule.instant is None:
                raise TradeCompletionRejected("TIME_RULE_INSTANT_REQUIRED")
            require_trading_instant(rule.instant)


def _holding_label(rules: tuple[TimeRule, ...]) -> str | None:
    for rule in rules:
        if rule.kind is TimeRuleKind.EXIT_AFTER_MAX_HOLDING and rule.session_date:
            return rule.session_date
    return None


def _require_digest(value: str) -> None:
    if len(value) != 64 or any(char not in "0123456789abcdef" for char in value):
        raise TradeCompletionRejected("PROVENANCE_REJECTED")
