"""Versioned Lane 2A consumer contract for an approved durable handoff.

Compatible with Lane 3A ``lane3a.completion.1`` economics and Lane 4A durable
admission/outbox identities. This module does not import unmerged Lane 3A
runtime source and does not treat email as an execution command.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation

from swingtrade.alpaca_paper_campaign import LIVE_HOST, PAPER_HOST
from swingtrade.lane2a.errors import Lane2ARejected
from swingtrade.persistence import canonical_decimal

SCHEMA_VERSION = "lane2a.approved_trade.1"
LANE3A_SCHEMA_VERSION = "lane3a.completion.1"
CONTRACT_VERSION = "lane2a.consumer.1"

SUPPORTED_TIME_RULES = frozenset(
    {
        "CLOSE_BY_INSTANT",
        "CLOSE_AT_SESSION_END",
        "CANCEL_UNFILLED_ENTRY_AFTER",
        "EXIT_IF_TARGET_NOT_REACHED_BY",
        "EXIT_AFTER_MAX_HOLDING",
        "EVALUATE_CONDITION_AT",
        "CANCEL_PROTECTIVE_AFTER_CLOSE",
    }
)
SUPPORTED_CONDITIONS = frozenset(
    {
        "LAST_PRICE_AT_OR_BELOW_STOP",
        "LAST_PRICE_AT_OR_ABOVE_TARGET",
        "TARGET_NOT_REACHED",
        "POSITION_STILL_OPEN",
    }
)


@dataclass(frozen=True)
class ProfitTarget:
    rank: int
    price: Decimal
    quantity: Decimal | None
    percent: Decimal | None
    trigger: str = "LIMIT"


@dataclass(frozen=True)
class TimeRule:
    kind: str
    instant: datetime | None
    session_date: str | None
    condition: str | None


@dataclass(frozen=True)
class ApprovedTradeHandoff:
    """Immutable approved instruction plus durable admission identities."""

    schema_version: str
    source_instruction_id: str
    source_content_digest: str
    source_fingerprint: str
    completion_revision: int
    approval_request_id: str
    approval_identity: str
    approval_receipt_digest: str
    approval_expiration: datetime
    campaign_id: str
    account_id: str
    durable_admission_id: str
    outbox_delivery_id: str
    instrument: str
    side: str
    quantity: Decimal
    entry_order_type: str
    entry_limit_price: Decimal
    time_in_force: str
    entry_valid_until: datetime
    max_notional: Decimal
    stop_loss_price: Decimal | None
    stop_trigger_type: str | None
    take_profit_targets: tuple[ProfitTarget, ...]
    time_rules: tuple[TimeRule, ...]
    host: str
    economic_authorization_ref: str
    broker_idempotency_identity: str
    entry_eligible: bool
    exit_eligible: bool
    attended_confirmation: bool
    durable_approval: bool
    authenticated: bool
    gmail_callback: bool
    instruction_status: str

    def protection_requested(self) -> bool:
        return self.stop_loss_price is not None or bool(self.take_profit_targets)

    def economics_digest(self) -> str:
        targets = ",".join(
            (
                f"{target.rank}:{canonical_decimal(target.price)}:"
                f"{'' if target.quantity is None else canonical_decimal(target.quantity)}:"
                f"{'' if target.percent is None else canonical_decimal(target.percent)}"
            )
            for target in self.take_profit_targets
        )
        payload = "|".join(
            (
                self.schema_version,
                self.source_instruction_id,
                self.source_content_digest,
                str(self.completion_revision),
                self.instrument,
                self.side,
                canonical_decimal(self.quantity),
                self.entry_order_type,
                canonical_decimal(self.entry_limit_price),
                self.time_in_force,
                "" if self.stop_loss_price is None else canonical_decimal(self.stop_loss_price),
                targets,
                self.campaign_id,
            )
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def parse_decimal(value: object, *, field: str) -> Decimal:
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError) as error:
        raise Lane2ARejected("DECIMAL_REJECTED") from error
    if not parsed.is_finite():
        raise Lane2ARejected("DECIMAL_REJECTED")
    del field
    return parsed


def require_aware(moment: datetime) -> datetime:
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise Lane2ARejected("NAIVE_TIMESTAMP_REJECTED")
    return moment


def require_digest(value: str) -> str:
    if len(value) != 64 or any(char not in "0123456789abcdef" for char in value):
        raise Lane2ARejected("PROVENANCE_REJECTED")
    return value


def validate_handoff(handoff: ApprovedTradeHandoff, *, now: datetime) -> ApprovedTradeHandoff:
    """Refuse an unauthenticated, mutable, or incompletely admitted instruction."""

    require_aware(now)
    if handoff.gmail_callback:
        raise Lane2ARejected("GMAIL_CALLBACK_NOT_AUTHORIZATION")
    if not handoff.authenticated:
        raise Lane2ARejected("INSTRUCTION_UNAUTHENTICATED")
    if not handoff.durable_approval:
        raise Lane2ARejected("DURABLE_APPROVAL_REQUIRED")
    if not handoff.attended_confirmation:
        raise Lane2ARejected("ATTENDED_CONFIRMATION_REQUIRED")
    if handoff.schema_version not in {SCHEMA_VERSION, LANE3A_SCHEMA_VERSION}:
        raise Lane2ARejected("SCHEMA_VERSION_REJECTED")
    if handoff.instruction_status not in {"APPROVED_NOT_EXECUTABLE", "APPROVED_DURABLY_ADMITTED"}:
        raise Lane2ARejected("INSTRUCTION_STATUS_REJECTED")
    if handoff.host == LIVE_HOST:
        raise Lane2ARejected("LIVE_HOST_DENIED")
    if handoff.host != PAPER_HOST:
        raise Lane2ARejected("HOST_DENIED")
    require_digest(handoff.source_content_digest)
    require_digest(handoff.source_fingerprint)
    require_digest(handoff.approval_receipt_digest)
    if handoff.source_instruction_id == "" or handoff.approval_identity == "":
        raise Lane2ARejected("PROVENANCE_REJECTED")
    if handoff.completion_revision < 1:
        raise Lane2ARejected("REVISION_REJECTED")
    if handoff.durable_admission_id == "" or handoff.outbox_delivery_id == "":
        raise Lane2ARejected("DURABLE_ADMISSION_REQUIRED")
    if handoff.broker_idempotency_identity == "":
        raise Lane2ARejected("IDEMPOTENCY_IDENTITY_REQUIRED")
    if handoff.campaign_id == "" or handoff.account_id == "":
        raise Lane2ARejected("CAMPAIGN_IDENTITY_REQUIRED")
    require_aware(handoff.approval_expiration)
    require_aware(handoff.entry_valid_until)
    if now >= handoff.approval_expiration:
        raise Lane2ARejected("AUTHORIZATION_EXPIRED")
    if now >= handoff.entry_valid_until:
        raise Lane2ARejected("ENTRY_EXPIRED")
    if not handoff.entry_eligible:
        raise Lane2ARejected("ENTRY_NOT_ELIGIBLE")
    if handoff.quantity <= 0:
        raise Lane2ARejected("QUANTITY_REJECTED")
    if handoff.entry_limit_price <= 0:
        raise Lane2ARejected("LIMIT_PRICE_REQUIRED")
    if handoff.side not in {"BUY", "SELL"}:
        raise Lane2ARejected("SIDE_REJECTED")
    _validate_targets(handoff)
    _validate_time_rules(handoff.time_rules)
    notional = handoff.quantity * handoff.entry_limit_price
    if notional > handoff.max_notional:
        raise Lane2ARejected("MAX_NOTIONAL_EXCEEDED")
    if handoff.protection_requested() and not handoff.exit_eligible:
        raise Lane2ARejected("EXIT_NOT_ELIGIBLE")
    if handoff.stop_loss_price is not None:
        if handoff.side == "BUY" and handoff.stop_loss_price >= handoff.entry_limit_price:
            raise Lane2ARejected("STOP_NOT_PROTECTIVE")
        if handoff.side == "SELL" and handoff.stop_loss_price <= handoff.entry_limit_price:
            raise Lane2ARejected("STOP_NOT_PROTECTIVE")
    return handoff


def _validate_targets(handoff: ApprovedTradeHandoff) -> None:
    allocated = Decimal("0")
    percents = Decimal("0")
    saw_qty = False
    saw_pct = False
    ranks: set[int] = set()
    for target in handoff.take_profit_targets:
        if target.rank < 1 or target.rank in ranks:
            raise Lane2ARejected("TARGET_RANK_REJECTED")
        ranks.add(target.rank)
        if target.price <= 0:
            raise Lane2ARejected("TARGET_PRICE_REJECTED")
        if handoff.side == "BUY" and target.price <= handoff.entry_limit_price:
            raise Lane2ARejected("TARGET_NOT_PROFITABLE")
        if handoff.side == "SELL" and target.price >= handoff.entry_limit_price:
            raise Lane2ARejected("TARGET_NOT_PROFITABLE")
        if target.quantity is not None and target.percent is not None:
            raise Lane2ARejected("TARGET_ALLOCATION_CONFLICT")
        if target.quantity is not None:
            saw_qty = True
            if target.quantity <= 0:
                raise Lane2ARejected("TARGET_ALLOCATION_INVALID")
            allocated += target.quantity
        elif target.percent is not None:
            saw_pct = True
            if target.percent <= 0:
                raise Lane2ARejected("TARGET_ALLOCATION_INVALID")
            percents += target.percent
        else:
            raise Lane2ARejected("TARGET_ALLOCATION_MISSING")
        if target.trigger != "LIMIT":
            raise Lane2ARejected("TARGET_TRIGGER_UNSUPPORTED")
    if saw_qty and saw_pct:
        raise Lane2ARejected("TARGET_ALLOCATION_CONFLICT")
    if saw_qty and allocated > handoff.quantity:
        raise Lane2ARejected("TARGET_ALLOCATION_EXCEEDS_POSITION")
    if saw_pct and percents > Decimal("100"):
        raise Lane2ARejected("TARGET_ALLOCATION_EXCEEDS_POSITION")


def _validate_time_rules(rules: tuple[TimeRule, ...]) -> None:
    kinds = [rule.kind for rule in rules]
    if len(kinds) != len(set(kinds)):
        raise Lane2ARejected("CONTRADICTORY_TIME_RULES")
    for rule in rules:
        if rule.kind not in SUPPORTED_TIME_RULES:
            raise Lane2ARejected("TIME_RULE_UNSUPPORTED")
        if rule.kind == "CLOSE_AT_SESSION_END":
            if not rule.session_date:
                raise Lane2ARejected("INVALID_MARKET_DATE")
        elif rule.kind == "CANCEL_PROTECTIVE_AFTER_CLOSE":
            continue
        elif rule.kind == "EVALUATE_CONDITION_AT":
            if not rule.condition or rule.instant is None:
                raise Lane2ARejected("CONDITION_REQUIRED")
            if rule.condition not in SUPPORTED_CONDITIONS:
                raise Lane2ARejected("CONDITION_UNSUPPORTED")
            require_aware(rule.instant)
        else:
            if rule.instant is None:
                raise Lane2ARejected("TIME_RULE_INSTANT_REQUIRED")
            require_aware(rule.instant)


def allocate_target_quantities(
    quantity: Decimal, targets: tuple[ProfitTarget, ...]
) -> tuple[Decimal, ...]:
    """Allocate whole-share target quantities. Remainder stays unallocated."""

    if not targets:
        return ()
    allocated: list[Decimal] = []
    used = Decimal("0")
    ordered = tuple(sorted(targets, key=lambda item: item.rank))
    for target in ordered:
        if target.quantity is not None:
            qty = target.quantity
        elif target.percent is not None:
            qty = (quantity * target.percent) / Decimal("100")
        else:
            raise Lane2ARejected("TARGET_ALLOCATION_MISSING")
        if qty != qty.to_integral_value():
            raise Lane2ARejected("TARGET_ROUNDING_UNRESOLVED")
        if qty <= 0:
            raise Lane2ARejected("TARGET_ALLOCATION_INVALID")
        used += qty
        allocated.append(qty)
    if used > quantity:
        raise Lane2ARejected("TARGET_ALLOCATION_EXCEEDS_POSITION")
    return tuple(allocated)
