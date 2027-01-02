"""Classify incomplete authentic StatsEdge ideas. This never produces an order.

Existing complete-instruction eligibility is not weakened. Historical or
rejected signals are not reinterpreted as executable.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime

from swingtrade.group4_email.signal_candidate import SignalCandidate
from swingtrade.group4_email.signal_taxonomy import (
    Completeness,
    SignalCategory,
    SourceAuth,
)
from swingtrade.lane3a.decimals import canonical_decimal, parse_decimal
from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.types import (
    REQUIRED_COMPLETION_FIELDS,
    FieldProvenance,
    IdeaClassification,
    ProvenancedValue,
)

_PRICE_IN_TEXT = re.compile(r"\$?(\d+(?:\.\d+)?)")
_AUTHENTIC = frozenset(
    {
        SourceAuth.AUTHENTICATED_ALIGNMENT.value,
        SourceAuth.HEADER_REPORTED_ALIGNMENT.value,
    }
)
_HARD_NON_TRADE = frozenset(
    {
        SignalCategory.MARKET_COMMENTARY.value,
        SignalCategory.EDUCATIONAL_EXAMPLE.value,
        SignalCategory.COMPLETED_HISTORICAL_TRADE.value,
    }
)
_INCOMPLETE_LANE3 = frozenset(
    {
        SignalCategory.SUBSCRIPTION_PREVIEW.value,
        SignalCategory.INSUFFICIENT_INFORMATION.value,
        SignalCategory.UNSUPPORTED_OR_AMBIGUOUS.value,
    }
)
_TRUE_CONFLICT = frozenset(
    {
        "MULTIPLE_SYMBOLS",
        "CONFLICTING_ENTRY_PRICES",
        "MULTIPLE_SYMBOLS+CONFLICTING_ENTRY_PRICES",
        "CONFLICTING_ENTRY_PRICES+MULTIPLE_SYMBOLS",
    }
)
_INSTRUMENT_LABEL = re.compile(
    r"(?i)\b(?:instrument(?:\s+discussed)?|ticker|symbol)\s*:\s*\$?([A-Z]{1,5})\b"
)
_DOLLAR_TICKER = re.compile(r"\$([A-Z]{2,5})\b")
_PAREN_TICKER = re.compile(r"\(([A-Z]{2,5})\)")
_INCOMPLETE_PLAN = re.compile(
    r"(?i)\b(?:incomplete\s+trade(?:\s+plan)?|trade\s+plan|preview|"
    r"exact\s+economics\s+(?:are\s+)?withheld|economics\s+withheld|"
    r"free\s+pick|position\s+sizing|entry\s+rule|protective\s+stop|"
    r"members[- ]only)\b"
)
_FILE_EXTENSIONS = frozenset({"PDF", "CSV", "XLS", "XLSX", "DOCX", "HTML", "XML"})
_TICKER_STOPWORDS = frozenset(
    {"THE", "AND", "FOR", "WITH", "FROM", "THIS", "THAT", "WTI", "USD", "CEO", "ETF"}
)


@dataclass(frozen=True)
class TradeIdeaObservation:
    """Privacy-minimized idea facts. Raw newsletter bodies are absent."""

    source_instruction_id: str
    source_content_digest: str
    source_fingerprint: str
    source_received_at: datetime
    source_signal_at: datetime | None
    authenticated: bool
    category: str
    completeness: str
    instrument: str
    mentioned_symbols: tuple[str, ...]
    side: str
    entry_text: str
    stop_text: str
    target_text: str
    timing_text: str
    quantity_text: str
    order_type_text: str
    time_in_force_text: str
    valid_until_text: str
    amendment: bool
    cancellation: bool
    historical: bool
    quoted_or_forwarded: bool
    duplicate: bool
    malformed: bool
    current: bool
    expired: bool
    conflicting_prices: bool
    incomplete_plan: bool = False
    lane3_ambiguity: str = ""


@dataclass(frozen=True)
class ClassifiedTradeIdea:
    """Non-executable classification. Missing fields stay missing."""

    classification: str
    executable: bool
    economic_dispatch: bool
    order_intent: str
    source_instruction_id: str
    source_content_digest: str
    source_fingerprint: str
    instrument: ProvenancedValue
    side: ProvenancedValue
    entry: ProvenancedValue
    stop: ProvenancedValue
    targets: ProvenancedValue
    quantity: ProvenancedValue
    order_type: ProvenancedValue
    time_in_force: ProvenancedValue
    valid_until: ProvenancedValue
    timing: ProvenancedValue
    missing_fields: tuple[str, ...]
    conflicts: tuple[str, ...]
    reasons: tuple[str, ...]
    source_received_at: datetime
    source_signal_at: datetime | None
    authenticated: bool


def observation_from_candidate(
    candidate: SignalCandidate,
    *,
    source_instruction_id: str,
    source_content_digest: str,
    source_fingerprint: str,
    source_received_at: datetime,
    source_signal_at: datetime | None = None,
    quantity_text: str = "",
    order_type_text: str = "",
    time_in_force_text: str = "",
    valid_until_text: str = "",
    duplicate: bool = False,
    quoted_or_forwarded: bool = False,
    current: bool = True,
    expired: bool = False,
) -> TradeIdeaObservation:
    """Project an existing SignalCandidate. The StatsEdge parser is not replaced."""

    authentic = candidate.source_authentication in _AUTHENTIC
    amendment = candidate.category == SignalCategory.AMENDMENT_OR_CANCELLATION.value
    historical = (
        candidate.category == SignalCategory.COMPLETED_HISTORICAL_TRADE.value
        or candidate.trade_horizon == "COMPLETED"
    )
    mentioned = candidate.mentioned_symbols or ((candidate.symbol,) if candidate.symbol else ())
    unique_mentioned = tuple(dict.fromkeys(item for item in mentioned if item))
    instrument = candidate.trade_instrument or candidate.symbol
    if not instrument and len(unique_mentioned) == 1:
        instrument = unique_mentioned[0]
    return TradeIdeaObservation(
        source_instruction_id=source_instruction_id,
        source_content_digest=source_content_digest,
        source_fingerprint=source_fingerprint,
        source_received_at=source_received_at,
        source_signal_at=source_signal_at,
        authenticated=authentic,
        category=candidate.category,
        completeness=candidate.completeness,
        instrument=instrument,
        mentioned_symbols=unique_mentioned,
        side=_side_from_direction(candidate.direction),
        entry_text=candidate.entry_text,
        stop_text=candidate.stop_text,
        target_text=candidate.target_text,
        timing_text=candidate.timing_text,
        quantity_text=quantity_text,
        order_type_text=order_type_text,
        time_in_force_text=time_in_force_text,
        valid_until_text=valid_until_text or candidate.timing_text,
        amendment=amendment,
        cancellation=amendment and "cancel" in candidate.category.lower(),
        historical=historical,
        quoted_or_forwarded=quoted_or_forwarded,
        duplicate=duplicate,
        malformed=candidate.completeness
        in {Completeness.UNSAFE_TO_EXTRACT.value, Completeness.BODY_UNAVAILABLE.value},
        current=current,
        expired=expired,
        conflicting_prices=_true_price_conflict(candidate.ambiguity),
        incomplete_plan=False,
        lane3_ambiguity=candidate.ambiguity,
    )


def observation_from_authenticated_source(
    candidate: SignalCandidate,
    *,
    sanitized_text: str,
    source_instruction_id: str,
    source_content_digest: str,
    source_fingerprint: str,
    source_received_at: datetime,
    source_signal_at: datetime | None = None,
    quantity_text: str = "",
    order_type_text: str = "",
    time_in_force_text: str = "",
    valid_until_text: str = "",
    duplicate: bool = False,
    quoted_or_forwarded: bool = False,
    current: bool = True,
    expired: bool = False,
) -> TradeIdeaObservation:
    """Project Lane 3 output and recover incomplete-plan facts. Parser unchanged."""

    observed = observation_from_candidate(
        candidate,
        source_instruction_id=source_instruction_id,
        source_content_digest=source_content_digest,
        source_fingerprint=source_fingerprint,
        source_received_at=source_received_at,
        source_signal_at=source_signal_at,
        quantity_text=quantity_text,
        order_type_text=order_type_text,
        time_in_force_text=time_in_force_text,
        valid_until_text=valid_until_text,
        duplicate=duplicate,
        quoted_or_forwarded=quoted_or_forwarded,
        current=current,
        expired=expired,
    )
    recovered = recover_incomplete_instruments(sanitized_text)
    mentioned = tuple(dict.fromkeys((*observed.mentioned_symbols, *recovered)))
    instrument = observed.instrument
    if not instrument and len(mentioned) == 1:
        instrument = mentioned[0]
    incomplete_plan = bool(_INCOMPLETE_PLAN.search(sanitized_text))
    return TradeIdeaObservation(
        source_instruction_id=observed.source_instruction_id,
        source_content_digest=observed.source_content_digest,
        source_fingerprint=observed.source_fingerprint,
        source_received_at=observed.source_received_at,
        source_signal_at=observed.source_signal_at,
        authenticated=observed.authenticated,
        category=observed.category,
        completeness=observed.completeness,
        instrument=instrument,
        mentioned_symbols=mentioned,
        side=observed.side,
        entry_text=observed.entry_text,
        stop_text=observed.stop_text,
        target_text=observed.target_text,
        timing_text=observed.timing_text,
        quantity_text=observed.quantity_text,
        order_type_text=observed.order_type_text,
        time_in_force_text=observed.time_in_force_text,
        valid_until_text=observed.valid_until_text,
        amendment=observed.amendment,
        cancellation=observed.cancellation,
        historical=observed.historical,
        quoted_or_forwarded=observed.quoted_or_forwarded,
        duplicate=observed.duplicate,
        malformed=observed.malformed,
        current=observed.current,
        expired=observed.expired,
        conflicting_prices=observed.conflicting_prices,
        incomplete_plan=incomplete_plan,
        lane3_ambiguity=observed.lane3_ambiguity,
    )


def recover_incomplete_instruments(sanitized_text: str) -> tuple[str, ...]:
    """Recover explicit incomplete-plan instruments. Historical prices stay unused."""

    found: list[str] = []
    for pattern in (_INSTRUMENT_LABEL, _DOLLAR_TICKER, _PAREN_TICKER):
        for match in pattern.finditer(sanitized_text):
            token = match.group(1).upper()
            if (
                token in _TICKER_STOPWORDS
                or token in _FILE_EXTENSIONS
                or not token.isalpha()
                or not match.group(1).isupper()
            ):
                continue
            if token not in found:
                found.append(token)
    return tuple(found)


def classify_trade_idea(observation: TradeIdeaObservation) -> ClassifiedTradeIdea:
    """Return a non-executable classification with field-level provenance."""

    _require_aware(observation.source_received_at)
    reasons: list[str] = []
    conflicts: list[str] = []
    if observation.malformed:
        return _closed(observation, IdeaClassification.REJECTED_MALFORMED, ("MALFORMED_SOURCE",))
    if not observation.authenticated:
        return _closed(
            observation,
            IdeaClassification.REJECTED_UNAUTHENTICATED,
            ("SOURCE_UNAUTHENTICATED",),
        )
    if observation.duplicate:
        return _closed(
            observation,
            IdeaClassification.DUPLICATE_PROVIDER_MESSAGE,
            ("DUPLICATE_PROVIDER_MESSAGE",),
        )
    if observation.quoted_or_forwarded:
        return _closed(
            observation,
            IdeaClassification.REJECTED_MALFORMED,
            ("QUOTED_OR_FORWARDED_CONTENT",),
        )
    if observation.historical or observation.expired or not observation.current:
        return _closed(observation, IdeaClassification.REJECTED_STALE, ("HISTORICAL_OR_EXPIRED",))
    if observation.amendment or observation.cancellation:
        return _closed(
            observation,
            IdeaClassification.REJECTED_AMENDMENT_OR_CANCEL,
            ("AMENDMENT_OR_CANCELLATION",),
        )
    if observation.completeness == Completeness.COMPLETE_FOR_REVIEW.value:
        return _complete_primary_candidate(observation)
    if not _eligible_incomplete_candidate(observation):
        return _closed(observation, IdeaClassification.NOT_A_TRADE, ("NO_GENUINE_TRADE",))
    symbols = tuple(dict.fromkeys(item for item in observation.mentioned_symbols if item))
    if len(symbols) > 1:
        conflicts.append("MULTIPLE_INSTRUMENTS")
    if observation.conflicting_prices or _true_price_conflict(observation.lane3_ambiguity):
        conflicts.append("CONFLICTING_PRICES")
    if "MULTIPLE_SYMBOLS" in observation.lane3_ambiguity:
        conflicts.append("MULTIPLE_INSTRUMENTS")
    instrument = _source_or_unresolved(observation.instrument)
    side = _source_or_unresolved(observation.side)
    entry = _price_field(observation.entry_text)
    stop = _price_field(observation.stop_text)
    targets = _price_field(observation.target_text)
    quantity = _source_or_unresolved(observation.quantity_text)
    order_type = _source_or_unresolved(observation.order_type_text)
    time_in_force = _source_or_unresolved(observation.time_in_force_text)
    valid_until = _source_or_unresolved(observation.valid_until_text)
    timing = _source_or_unresolved(observation.timing_text)
    fields = {
        "instrument": instrument,
        "side": side,
        "quantity": quantity,
        "entry_order_type": order_type,
        "entry_limit_price": entry,
        "time_in_force": time_in_force,
        "entry_valid_until": valid_until,
        "stop_loss_price": stop,
        "take_profit_targets": targets,
    }
    missing = tuple(name for name in REQUIRED_COMPLETION_FIELDS if not fields[name].present())
    if not instrument.present():
        missing = tuple(dict.fromkeys((*missing, "instrument")))
    if conflicts:
        return ClassifiedTradeIdea(
            classification=IdeaClassification.REJECTED_AMBIGUOUS.value,
            executable=False,
            economic_dispatch=False,
            order_intent="NONE",
            source_instruction_id=observation.source_instruction_id,
            source_content_digest=observation.source_content_digest,
            source_fingerprint=observation.source_fingerprint,
            instrument=instrument,
            side=side,
            entry=entry,
            stop=stop,
            targets=targets,
            quantity=quantity,
            order_type=order_type,
            time_in_force=time_in_force,
            valid_until=valid_until,
            timing=timing,
            missing_fields=missing,
            conflicts=tuple(conflicts),
            reasons=("CONFLICTING_OR_AMBIGUOUS", *reasons),
            source_received_at=observation.source_received_at,
            source_signal_at=observation.source_signal_at,
            authenticated=True,
        )
    classification = (
        IdeaClassification.TRADE_IDEA_NEEDS_COMPLETION
        if missing
        else IdeaClassification.COMPLETE_INSTRUCTION_CANDIDATE
    )
    if missing:
        reasons.append("TRADE_IDEA_NEEDS_COMPLETION")
    else:
        reasons.append("COMPLETE_BUT_NOT_ECONOMICALLY_AUTHORIZED")
    return ClassifiedTradeIdea(
        classification=classification.value,
        executable=False,
        economic_dispatch=False,
        order_intent="NONE",
        source_instruction_id=observation.source_instruction_id,
        source_content_digest=observation.source_content_digest,
        source_fingerprint=observation.source_fingerprint,
        instrument=instrument,
        side=side,
        entry=entry,
        stop=stop,
        targets=targets,
        quantity=quantity,
        order_type=order_type,
        time_in_force=time_in_force,
        valid_until=valid_until,
        timing=timing,
        missing_fields=missing,
        conflicts=(),
        reasons=tuple(reasons),
        source_received_at=observation.source_received_at,
        source_signal_at=observation.source_signal_at,
        authenticated=True,
    )


def _eligible_incomplete_candidate(observation: TradeIdeaObservation) -> bool:
    if observation.category in {
        SignalCategory.NEW_ENTRY_CANDIDATE.value,
        SignalCategory.CONDITIONAL_ENTRY.value,
    }:
        return True
    if observation.category in _INCOMPLETE_LANE3 and (
        observation.incomplete_plan
        or observation.instrument
        or observation.mentioned_symbols
        or observation.completeness == Completeness.INCOMPLETE.value
    ):
        return True
    if observation.category in _HARD_NON_TRADE or observation.category == "":
        return bool(
            observation.incomplete_plan
            and (observation.instrument or observation.mentioned_symbols)
        )
    return False


def _complete_primary_candidate(observation: TradeIdeaObservation) -> ClassifiedTradeIdea:
    instrument = _source_or_unresolved(observation.instrument)
    side = _source_or_unresolved(observation.side)
    entry = _price_field(observation.entry_text)
    stop = _price_field(observation.stop_text)
    targets = _price_field(observation.target_text)
    quantity = _source_or_unresolved(observation.quantity_text)
    order_type = _source_or_unresolved(observation.order_type_text)
    time_in_force = _source_or_unresolved(observation.time_in_force_text)
    valid_until = _source_or_unresolved(observation.valid_until_text)
    timing = _source_or_unresolved(observation.timing_text)
    return ClassifiedTradeIdea(
        classification=IdeaClassification.COMPLETE_INSTRUCTION_CANDIDATE.value,
        executable=False,
        economic_dispatch=False,
        order_intent="NONE",
        source_instruction_id=observation.source_instruction_id,
        source_content_digest=observation.source_content_digest,
        source_fingerprint=observation.source_fingerprint,
        instrument=instrument,
        side=side,
        entry=entry,
        stop=stop,
        targets=targets,
        quantity=quantity,
        order_type=order_type,
        time_in_force=time_in_force,
        valid_until=valid_until,
        timing=timing,
        missing_fields=(),
        conflicts=(),
        reasons=("COMPLETE_PRIMARY_LANE3_PATH", "COMPLETE_BUT_NOT_ECONOMICALLY_AUTHORIZED"),
        source_received_at=observation.source_received_at,
        source_signal_at=observation.source_signal_at,
        authenticated=True,
    )


def _true_price_conflict(ambiguity: str) -> bool:
    if ambiguity in _TRUE_CONFLICT:
        return True
    return "CONFLICTING_ENTRY_PRICES" in ambiguity or "MULTIPLE_SYMBOLS" in ambiguity


def merge_operator_value(
    source: ProvenancedValue, operator_value: str, *, field: str
) -> ProvenancedValue:
    """Operator values fill gaps. Source values are never silently overwritten."""

    if source.present() and source.provenance is FieldProvenance.STATSEDGE_SOURCE:
        if operator_value and not _same_economic_value(source.value, operator_value, field):
            raise TradeCompletionRejected("SOURCE_VALUE_OVERWRITE_DENIED")
        return source
    if not operator_value:
        return source
    if field.endswith("price") or field in {"quantity", "entry_limit_price", "stop_loss_price"}:
        parsed = parse_decimal(operator_value, field=field)
        return ProvenancedValue(canonical_decimal(parsed), FieldProvenance.OPERATOR_SUPPLIED)
    return ProvenancedValue(operator_value, FieldProvenance.OPERATOR_SUPPLIED)


def _same_economic_value(source_value: str, operator_value: str, field: str) -> bool:
    if field.endswith("price") or field in {
        "quantity",
        "entry_limit_price",
        "stop_loss_price",
        "take_profit_targets",
    }:
        try:
            return canonical_decimal(parse_decimal(source_value, field=field)) == canonical_decimal(
                parse_decimal(operator_value, field=field)
            )
        except TradeCompletionRejected:
            return False
    return operator_value == source_value


def _closed(
    observation: TradeIdeaObservation,
    classification: IdeaClassification,
    reasons: tuple[str, ...],
) -> ClassifiedTradeIdea:
    unresolved = ProvenancedValue("", FieldProvenance.UNRESOLVED)
    return ClassifiedTradeIdea(
        classification=classification.value,
        executable=False,
        economic_dispatch=False,
        order_intent="NONE",
        source_instruction_id=observation.source_instruction_id,
        source_content_digest=observation.source_content_digest,
        source_fingerprint=observation.source_fingerprint,
        instrument=unresolved,
        side=unresolved,
        entry=unresolved,
        stop=unresolved,
        targets=unresolved,
        quantity=unresolved,
        order_type=unresolved,
        time_in_force=unresolved,
        valid_until=unresolved,
        timing=unresolved,
        missing_fields=REQUIRED_COMPLETION_FIELDS,
        conflicts=(),
        reasons=reasons,
        source_received_at=observation.source_received_at,
        source_signal_at=observation.source_signal_at,
        authenticated=observation.authenticated,
    )


def _source_or_unresolved(value: str) -> ProvenancedValue:
    text = value.strip()
    if text in {"", "NONE"}:
        return ProvenancedValue("", FieldProvenance.UNRESOLVED)
    return ProvenancedValue(text, FieldProvenance.STATSEDGE_SOURCE)


def _price_field(text: str) -> ProvenancedValue:
    if not text.strip():
        return ProvenancedValue("", FieldProvenance.UNRESOLVED)
    match = _PRICE_IN_TEXT.search(text)
    if match is None:
        return ProvenancedValue("", FieldProvenance.UNRESOLVED)
    parsed = parse_decimal(match.group(1), field="price")
    return ProvenancedValue(canonical_decimal(parsed), FieldProvenance.STATSEDGE_SOURCE)


def _side_from_direction(direction: str) -> str:
    mapped = {"LONG": "BUY", "SHORT": "SELL", "BUY": "BUY", "SELL": "SELL"}
    return mapped.get(direction.upper(), direction)


def _require_aware(moment: datetime) -> None:
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise TradeCompletionRejected("NAIVE_TIMESTAMP_REJECTED")
    moment.astimezone(UTC)
