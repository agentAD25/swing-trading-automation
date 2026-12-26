"""Immutable economic instruction revision matching lane3a.completion.1."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation

from swingtrade.lane4a.digest import economics_digest, require_digest
from swingtrade.lane4a.errors import TradeCompletionDurabilityRejected
from swingtrade.lane4a.types import (
    LIVE_HOST,
    PAPER_HOST,
    SCHEMA_VERSION,
    FieldProvenance,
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
class EconomicRevision:
    """One immutable approved economic instruction. Missing values stay missing."""

    schema_version: str
    source_instruction_id: str
    source_content_digest: str
    source_fingerprint: str
    approval_request_id: str
    completion_revision: int
    instrument: str
    side: str
    quantity: Decimal
    entry_order_type: str
    entry_limit_price: Decimal
    time_in_force: str
    entry_valid_until: datetime
    stop_loss_price: Decimal | None
    stop_trigger_type: str
    take_profit_targets: tuple[ProfitTarget, ...]
    time_rules: tuple[TimeRule, ...]
    host: str
    campaign_id: str
    approval_identity: str
    approval_expiration: datetime
    timezone: str
    calendar: str
    field_provenance: tuple[tuple[str, str], ...]
    economics_digest: str

    def target_prices(self) -> tuple[str, ...]:
        return tuple(canonical_decimal(target.price) for target in self.take_profit_targets)


def parse_decimal(value: object, *, field: str) -> Decimal:
    if value is None or value == "" or value == "NONE" or value == "UNRESOLVED":
        raise TradeCompletionDurabilityRejected(f"{field.upper()}_UNRESOLVED")
    try:
        parsed = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise TradeCompletionDurabilityRejected(f"{field.upper()}_REJECTED") from None
    if not parsed.is_finite():
        raise TradeCompletionDurabilityRejected(f"{field.upper()}_REJECTED")
    return parsed


def canonical_decimal(value: Decimal) -> str:
    return format(value.normalize(), "f")


def freeze_revision(
    *,
    source_instruction_id: str,
    source_content_digest: str,
    source_fingerprint: str,
    approval_request_id: str,
    completion_revision: int,
    instrument: str,
    side: str,
    quantity: object,
    entry_order_type: str,
    entry_limit_price: object,
    time_in_force: str,
    entry_valid_until: datetime,
    stop_loss_price: object,
    stop_trigger_type: str,
    targets: tuple[ProfitTarget, ...],
    time_rules: tuple[TimeRule, ...],
    campaign_id: str,
    approval_identity: str,
    approval_expiration: datetime,
    timezone: str,
    calendar: str,
    field_provenance: tuple[tuple[str, str], ...],
    host: str = PAPER_HOST,
    decision: str = "APPROVE",
) -> EconomicRevision:
    """Validate and freeze one completed instruction. LIVE hosts are refused."""

    if host == LIVE_HOST or host != PAPER_HOST:
        raise TradeCompletionDurabilityRejected(
            "LIVE_HOST_DENIED" if host == LIVE_HOST else "HOST_DENIED"
        )
    if completion_revision < 1:
        raise TradeCompletionDurabilityRejected("REVISION_REJECTED")
    require_digest(source_content_digest)
    require_digest(source_fingerprint)
    qty = parse_decimal(quantity, field="quantity")
    limit = parse_decimal(entry_limit_price, field="entry_limit_price")
    stop = None if stop_loss_price in {None, "", "NONE", "UNRESOLVED"} else parse_decimal(
        stop_loss_price, field="stop_loss_price"
    )
    protection_required = stop is not None or bool(targets) or bool(time_rules)
    if protection_required and stop is None:
        raise TradeCompletionDurabilityRejected("STOP_LOSS_PRICE_UNRESOLVED")
    if protection_required and not targets:
        raise TradeCompletionDurabilityRejected("TARGET_REQUIRED")
    if side not in {"BUY", "SELL"}:
        raise TradeCompletionDurabilityRejected("SIDE_REJECTED")
    if stop is not None and side == "BUY" and stop >= limit:
        raise TradeCompletionDurabilityRejected("STOP_NOT_PROTECTIVE")
    if stop is not None and side == "SELL" and stop <= limit:
        raise TradeCompletionDurabilityRejected("STOP_NOT_PROTECTIVE")
    for target in targets:
        if side == "BUY" and target.price <= limit:
            raise TradeCompletionDurabilityRejected("TARGET_NOT_PROFITABLE")
        if side == "SELL" and target.price >= limit:
            raise TradeCompletionDurabilityRejected("TARGET_NOT_PROFITABLE")
    _require_aware(entry_valid_until)
    _require_aware(approval_expiration)
    if targets:
        _validate_targets(qty, targets)
    if timezone.strip() == "" or calendar.strip() == "":
        raise TradeCompletionDurabilityRejected("CALENDAR_UNRESOLVED")
    digest = economics_digest(
        symbol=instrument,
        side=side,
        entry_limit=canonical_decimal(limit),
        stop_loss="" if stop is None else canonical_decimal(stop),
        targets=tuple(canonical_decimal(target.price) for target in targets),
        quantity=canonical_decimal(qty),
        valid_until=entry_valid_until.isoformat(),
        order_type=entry_order_type,
        time_in_force=time_in_force,
        decision=decision,
    )
    return EconomicRevision(
        schema_version=SCHEMA_VERSION,
        source_instruction_id=source_instruction_id,
        source_content_digest=source_content_digest,
        source_fingerprint=source_fingerprint,
        approval_request_id=approval_request_id,
        completion_revision=completion_revision,
        instrument=instrument,
        side=side,
        quantity=qty,
        entry_order_type=entry_order_type,
        entry_limit_price=limit,
        time_in_force=time_in_force,
        entry_valid_until=entry_valid_until,
        stop_loss_price=stop,
        stop_trigger_type=stop_trigger_type,
        take_profit_targets=targets,
        time_rules=time_rules,
        host=PAPER_HOST,
        campaign_id=campaign_id,
        approval_identity=approval_identity,
        approval_expiration=approval_expiration,
        timezone=timezone,
        calendar=calendar,
        field_provenance=field_provenance,
        economics_digest=digest,
    )


def campaign_entry_supported(revision: EconomicRevision) -> bool:
    """Current Lane 2 campaign envelope: AAPL BUY 1 LIMIT DAY."""

    return (
        revision.instrument == "AAPL"
        and revision.side == "BUY"
        and revision.quantity == Decimal("1")
        and revision.entry_order_type == "LIMIT"
        and revision.time_in_force == "DAY"
        and revision.host == PAPER_HOST
    )


def protection_required(revision: EconomicRevision) -> bool:
    return (
        revision.stop_loss_price is not None
        or bool(revision.take_profit_targets)
        or bool(revision.time_rules)
    )


def _validate_targets(quantity: Decimal, targets: tuple[ProfitTarget, ...]) -> None:
    allocated = Decimal("0")
    percents = Decimal("0")
    saw_qty = False
    saw_pct = False
    for target in targets:
        if target.quantity is not None and target.percent is not None:
            raise TradeCompletionDurabilityRejected("TARGET_ALLOCATION_CONFLICT")
        if target.quantity is not None:
            saw_qty = True
            if target.quantity <= 0:
                raise TradeCompletionDurabilityRejected("TARGET_ALLOCATION_INVALID")
            allocated += target.quantity
        elif target.percent is not None:
            saw_pct = True
            if target.percent <= 0:
                raise TradeCompletionDurabilityRejected("TARGET_ALLOCATION_INVALID")
            percents += target.percent
        else:
            raise TradeCompletionDurabilityRejected("TARGET_ALLOCATION_MISSING")
    if saw_qty and saw_pct:
        raise TradeCompletionDurabilityRejected("TARGET_ALLOCATION_CONFLICT")
    if saw_qty and allocated > quantity:
        raise TradeCompletionDurabilityRejected("TARGET_ALLOCATION_EXCEEDS_POSITION")
    if saw_pct and percents > Decimal("100"):
        raise TradeCompletionDurabilityRejected("TARGET_ALLOCATION_EXCEEDS_POSITION")


def _require_aware(value: datetime) -> None:
    if value.tzinfo is None or value.tzinfo.utcoffset(value) is None:
        raise TradeCompletionDurabilityRejected("TIMEZONE_REQUIRED")
