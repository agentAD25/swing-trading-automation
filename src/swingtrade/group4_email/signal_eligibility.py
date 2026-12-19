"""Broker-neutral StatsEdge eligibility. This never produces an OrderIntent.

Proposed handoff labels are not accepted economic authority. Lane 1 must accept
the companion ADR before any label may admit a PAPER or LIVE order. The PAPER
campaign instrument is AAPL. This module does not open a socket, read
credentials, or dispatch an order.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum

from swingtrade.group4_email.signal_candidate import SignalCandidate, operator_research_class
from swingtrade.group4_email.signal_taxonomy import Completeness, SignalCategory
from swingtrade.instruction_receipt import (
    ReceiptDecision,
    ReceiptKind,
    ReceiptStore,
    admit_instruction_receipt,
)

PAPER_CAMPAIGN_INSTRUMENT = "AAPL"
EXECUTABLE_AAPL_NONE = "STATSEDGE_EXECUTABLE_AAPL_CANDIDATE_NONE"
ECONOMIC_FIELD_GAPS = (
    "quantity_or_sizing_authority",
    "order_type",
    "time_in_force",
    "validity_or_expiration",
    "economic_admission_grant",
)


class ProposedHandoffState(StrEnum):
    """Lane 1 proposal. These values are not accepted execution states."""

    RESEARCH_ONLY = "RESEARCH_ONLY"
    COMPLETE_BUT_NOT_ECONOMICALLY_AUTHORIZED = "COMPLETE_BUT_NOT_ECONOMICALLY_AUTHORIZED"
    ELIGIBLE_UNDER_ACCEPTED_CONTRACT = "ELIGIBLE_UNDER_ACCEPTED_CONTRACT"
    REJECTED_AMBIGUOUS = "REJECTED_AMBIGUOUS"
    REJECTED_STALE = "REJECTED_STALE"
    REJECTED_UNSUPPORTED = "REJECTED_UNSUPPORTED"


@dataclass(frozen=True)
class SignalEligibility:
    """Privacy-minimized, non-executable inspection record."""

    proposed_state: str
    accepted_operator_class: str
    campaign_instrument: str
    campaign_eligible: bool
    executable: bool
    economic_dispatch: bool
    order_intent: None
    candidate_id: str
    content_digest: str
    receipt_key: str
    replay: str
    source_authentication: str
    received_date: str
    instrument: str
    mentioned_symbols: tuple[str, ...]
    direction: str
    entry_text: str
    order_type: str
    time_in_force: str
    quantity: str
    validity: str
    category: str
    completeness: str
    ambiguity: str
    missing_fields: tuple[str, ...]
    aapl_reason: str
    contract_status: str


def economic_admission_accepted() -> bool:
    """StatsEdge mail has no accepted path to an OrderIntent."""

    return False


def evaluate_signal_eligibility(
    candidate: SignalCandidate,
    content_digest: str,
    *,
    received_date: str = "",
    receipt: ReceiptDecision | None = None,
) -> SignalEligibility:
    """Project one classified candidate. A matching receipt is correlation only."""

    klass = operator_research_class(candidate)
    mentions = candidate.mentioned_symbols
    instrument = candidate.trade_instrument or candidate.symbol
    campaign_ok, aapl_reason = _campaign(instrument, mentions, candidate.ambiguity)
    missing = _economic_gaps(candidate)
    state = _state(candidate, klass, campaign_ok)
    replay, receipt_key = _receipt(receipt, content_digest)
    digest = content_digest if _digest_ok(content_digest) else ""
    return SignalEligibility(
        proposed_state=state,
        accepted_operator_class=klass,
        campaign_instrument=PAPER_CAMPAIGN_INSTRUMENT,
        campaign_eligible=campaign_ok,
        executable=False,
        economic_dispatch=False,
        order_intent=None,
        candidate_id=candidate.candidate_id,
        content_digest=digest,
        receipt_key=receipt_key,
        replay=replay,
        source_authentication=candidate.source_authentication,
        received_date=received_date,
        instrument=instrument,
        mentioned_symbols=mentions,
        direction=candidate.direction,
        entry_text=candidate.entry_text,
        order_type="",
        time_in_force="",
        quantity="",
        validity=candidate.timing_resolution,
        category=candidate.category,
        completeness=candidate.completeness,
        ambiguity=candidate.ambiguity,
        missing_fields=missing,
        aapl_reason=aapl_reason,
        contract_status="PROPOSED_NOT_ACCEPTED",
    )


def evaluate_research_record(record: object) -> SignalEligibility:
    """Classify a stored research row. Missing digest is not invented."""

    if type(record) is not dict:
        raise TypeError("research record")
    klass = _text(record.get("operator_research_class"))
    mentions = _symbols(record.get("mentioned_symbols"))
    ambiguity = _text(record.get("ambiguity"))
    completeness = _text(record.get("completeness"))
    category = _text(record.get("signal_category"))
    missing_stored = _texts(record.get("missing_fields"))
    instrument = mentions[0] if len(mentions) == 1 and not ambiguity else ""
    campaign_ok, aapl_reason = _campaign(instrument, mentions, ambiguity)
    candidate = _proxy(
        klass=klass,
        category=category,
        completeness=completeness,
        ambiguity=ambiguity,
        instrument=instrument,
        mentions=mentions,
        missing=missing_stored,
    )
    state = _state(candidate, klass, campaign_ok)
    missing = tuple(dict.fromkeys((*missing_stored, *ECONOMIC_FIELD_GAPS)))
    if not campaign_ok and "campaign_instrument" not in missing:
        missing = (*missing, "campaign_instrument")
    return SignalEligibility(
        proposed_state=state,
        accepted_operator_class=klass,
        campaign_instrument=PAPER_CAMPAIGN_INSTRUMENT,
        campaign_eligible=campaign_ok,
        executable=False,
        economic_dispatch=False,
        order_intent=None,
        candidate_id=_text(record.get("record_id")),
        content_digest="",
        receipt_key="UNAVAILABLE",
        replay="NONE",
        source_authentication="",
        received_date=_text(record.get("received_date")),
        instrument=instrument,
        mentioned_symbols=mentions,
        direction="",
        entry_text="",
        order_type="",
        time_in_force="",
        quantity="",
        validity="",
        category=category,
        completeness=completeness,
        ambiguity=ambiguity,
        missing_fields=missing,
        aapl_reason=aapl_reason,
        contract_status="PROPOSED_NOT_ACCEPTED",
    )


def inventory_executable_aapl(records: object) -> str:
    """Return the none-code unless a live eligible AAPL instruction exists."""

    if type(records) is not tuple:
        return EXECUTABLE_AAPL_NONE
    for item in records:
        eligibility = evaluate_research_record(item)
        if (
            eligibility.campaign_eligible
            and eligibility.proposed_state
            == ProposedHandoffState.ELIGIBLE_UNDER_ACCEPTED_CONTRACT.value
        ):
            return eligibility.candidate_id
    return EXECUTABLE_AAPL_NONE


def admit_fixture_correlation(
    outcome: object, store: ReceiptStore, eligibility: SignalEligibility
) -> SignalEligibility:
    """Bind a fixture receipt. Non-fixture provenance fails before insert."""

    decision = admit_instruction_receipt(outcome, store)  # type: ignore[arg-type]
    replay, key = _receipt(decision, eligibility.content_digest)
    return replace(eligibility, replay=replay, receipt_key=key)


def _state(candidate: SignalCandidate, klass: str, campaign_ok: bool) -> str:
    if economic_admission_accepted() and campaign_ok and _review_complete(candidate, klass):
        return ProposedHandoffState.ELIGIBLE_UNDER_ACCEPTED_CONTRACT.value
    if candidate.ambiguity or klass == "CONFLICTING_OR_AMBIGUOUS":
        return ProposedHandoffState.REJECTED_AMBIGUOUS.value
    if candidate.category == SignalCategory.COMPLETED_HISTORICAL_TRADE.value:
        return ProposedHandoffState.REJECTED_STALE.value
    if klass in {"UNSAFE_OMITTED_BODY", "NONE"} and not candidate.mentioned_symbols:
        return ProposedHandoffState.REJECTED_UNSUPPORTED.value
    if klass == "COMPLETE_FOR_HUMAN_REVIEW" and campaign_ok:
        if candidate.timing_resolution in {"WEEKDAY_UNRESOLVED", "SESSION_CUE_UNRESOLVED"}:
            return ProposedHandoffState.RESEARCH_ONLY.value
        return ProposedHandoffState.COMPLETE_BUT_NOT_ECONOMICALLY_AUTHORIZED.value
    if klass == "COMPLETE_FOR_HUMAN_REVIEW" and not campaign_ok:
        return ProposedHandoffState.REJECTED_UNSUPPORTED.value
    if candidate.category in {
        SignalCategory.EDUCATIONAL_EXAMPLE.value,
        SignalCategory.MARKET_COMMENTARY.value,
        SignalCategory.SUBSCRIPTION_PREVIEW.value,
        SignalCategory.INSUFFICIENT_INFORMATION.value,
        SignalCategory.UNSUPPORTED_OR_AMBIGUOUS.value,
    }:
        if klass == "HISTORICAL_NON_ACTIONABLE":
            return ProposedHandoffState.REJECTED_STALE.value
        if klass == "CONFLICTING_OR_AMBIGUOUS":
            return ProposedHandoffState.REJECTED_AMBIGUOUS.value
        return ProposedHandoffState.RESEARCH_ONLY.value
    return ProposedHandoffState.RESEARCH_ONLY.value


def _campaign(instrument: str, mentions: tuple[str, ...], ambiguity: str) -> tuple[bool, str]:
    if ambiguity or "MULTIPLE_SYMBOLS" in ambiguity:
        return False, "AMBIGUOUS_OR_MULTIPLE_SYMBOLS"
    symbols = tuple(item for item in mentions if item)
    if not instrument and len(symbols) != 1:
        return False, "AAPL_NOT_PRESENT"
    token = instrument or symbols[0]
    if token != PAPER_CAMPAIGN_INSTRUMENT:
        return False, "CAMPAIGN_INSTRUMENT_NOT_AAPL"
    return True, "AAPL_IDENTITY_MATCH"


def _economic_gaps(candidate: SignalCandidate) -> tuple[str, ...]:
    missing = list(candidate.missing_fields)
    if not candidate.direction:
        missing.append("direction")
    if not candidate.entry_text:
        missing.append("entry_price_or_trigger")
    missing.extend(ECONOMIC_FIELD_GAPS)
    if candidate.trade_instrument != PAPER_CAMPAIGN_INSTRUMENT:
        missing.append("campaign_instrument")
    return tuple(dict.fromkeys(item for item in missing if item))


def _review_complete(candidate: SignalCandidate, klass: str) -> bool:
    return (
        klass == "COMPLETE_FOR_HUMAN_REVIEW"
        and candidate.completeness == Completeness.COMPLETE_FOR_REVIEW.value
        and not candidate.ambiguity
        and bool(candidate.direction)
        and bool(candidate.entry_text)
    )


def _receipt(decision: ReceiptDecision | None, digest: str) -> tuple[str, str]:
    if decision is None:
        return "NONE", "UNAVAILABLE"
    key = decision.receipt.receipt_key
    if decision.kind is ReceiptKind.CONFLICT:
        return "CONFLICTING", key
    if decision.kind is ReceiptKind.REPLAY:
        return "MATCHING", key
    if decision.receipt.content_digest != digest:
        return "CONFLICTING", key
    return "NEW", key


def _digest_ok(value: object) -> bool:
    return (
        type(value) is str
        and len(value) == 64
        and all(character in "0123456789abcdef" for character in value)
    )


def _text(value: object) -> str:
    return value if type(value) is str else ""


def _texts(value: object) -> tuple[str, ...]:
    if type(value) is not list:
        return ()
    return tuple(item for item in value if type(item) is str)


def _symbols(value: object) -> tuple[str, ...]:
    if type(value) is tuple:
        return tuple(item for item in value if type(item) is str)
    if type(value) is list:
        return tuple(item for item in value if type(item) is str)
    return ()


def _proxy(
    *,
    klass: str,
    category: str,
    completeness: str,
    ambiguity: str,
    instrument: str,
    mentions: tuple[str, ...],
    missing: tuple[str, ...],
) -> SignalCandidate:
    return SignalCandidate(
        category=category or SignalCategory.UNSUPPORTED_OR_AMBIGUOUS.value,
        relevant=False,
        completeness=completeness or Completeness.INCOMPLETE.value,
        evidence_basis="",
        rfc_recognized=False,
        source_authentication="",
        symbol=instrument,
        asset_class="",
        direction="",
        entry_text="",
        stop_text="",
        target_text="",
        timing_text="",
        missing_fields=missing,
        candidate_id="",
        trade_horizon="",
        content_role="",
        mime_bytes=0,
        visible_text_bytes=0,
        omitted=False,
        omit_reason="",
        supporting_spans=(),
        receipt_id="UNAVAILABLE",
        timing_resolution="",
        ambiguity=ambiguity,
        mentioned_symbols=mentions,
        validated_instrument=instrument,
        trade_instrument=instrument if klass == "COMPLETE_FOR_HUMAN_REVIEW" else "",
        instrument_confidence="",
        instrument_evidence="",
        article_access="",
        auth_trust_limitation="",
    )
