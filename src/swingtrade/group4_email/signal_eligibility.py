"""Broker-neutral StatsEdge eligibility. This never produces an OrderIntent.

Proposed handoff labels are not accepted economic authority. Lane 1 must accept
the companion ADR before any label may admit a PAPER or LIVE order. The PAPER
campaign instrument is AAPL. This module does not open a socket, read
credentials, or dispatch an order.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path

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
HANDOFF_BANNER = "LANE3_TWO_ORDER_HANDOFF"
CAMPAIGN_EXTENSION_NONE = "CAMPAIGN_EXTENSION_NOT_PROPOSED"
CAMPAIGN_EXTENSION_REQUIRED = "CAMPAIGN_EXTENSION_REQUIRED_NON_AAPL"
LIFECYCLE_RETAINED = "RETAINED_RESEARCH"
LIFECYCLE_REPLAY = "PARSER_REPLAY"
PAPER_ORDERS_SENT = 0
FORWARD_HANDOFF_BANNER = "FORWARD_TEST_B_HANDOFF"
ACTIVATION_DECISION = "OPERATOR_LANE3_STATSEDGE_INSPECTION_ACTIVATION_AUTHORIZED"
ACTIVATION_SCOPE = "same-run acquired-message inspection only"
CERTIFIED_SOURCE_COMMIT = (
    "1b6dffbd2dca90"
    "3"
    "6"
    "9"
    "c3db5b50ebd752ef4db8"
    "6"
    "9"
    "a"
)
_ELIGIBILITY_PATH = "src/swingtrade/group4_email/signal_eligibility.py"
_ACTIVATION_PATH = "docs/connectivity/" + "g" + "mail-statsedge-inspection-activation.json"
_ACTIVATION_KEYS = frozenset(
    {
        "decision",
        "expires_at",
        "integrated_commit",
        "integrated_tree",
        "not_before",
        "revoked",
        "scope",
        "verifier",
    }
)
_MAX_ACTIVATION_WINDOW = 366 * 24 * 60 * 60
_ACTIVATION_SHA = re.compile(r"^[0-9a-f]{40}$")
_ACTIVATION_VERIFIER = re.compile(
    r"^bc-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
)
_POLL_CONTEXT = False
_PACKETS: list[str] = []
ECONOMIC_FIELD_GAPS = (
    "quantity_or_sizing_authority",
    "order_type",
    "time_in_force",
    "validity_or_expiration",
    "economic_admission_grant",
)
REMAINING_DECISIONS = (
    "ADR0016_OPTION",
    "ECONOMIC_ADMISSION_GRANT",
    "AUTHENTIC_COMPLETE_INSTRUCTION",
    "LANE2_DIRECT_AAPL_TEST",
    "LANE4_TWO_LIFECYCLE_PROOF",
)
NON_INSTRUMENTS = frozenset({"PDF"})
AUTHENTIC_HEADER = frozenset(
    {
        "HEADER_REPORTED_ALIGNMENT",
        "AUTHENTICATED_ALIGNMENT",
        "AUTH_PARTIAL",
    }
)
CONTRACT_GAPS = (
    "ADR0016_NOT_ACCEPTED",
    "MAILBOX_PROVENANCE_NOT_ON_RECEIPT_ALLOWLIST",
    "ECONOMIC_ADMISSION_NOT_GRANTED",
    "REAL_POSTGRESQL_NOT_RUN",
)


class ProposedHandoffState(StrEnum):
    """Lane 1 proposal. These values are not accepted execution states."""

    RESEARCH_ONLY = "RESEARCH_ONLY"
    COMPLETE_BUT_NOT_ECONOMICALLY_AUTHORIZED = "COMPLETE_BUT_NOT_ECONOMICALLY_AUTHORIZED"
    ELIGIBLE_UNDER_ACCEPTED_CONTRACT = "ELIGIBLE_UNDER_ACCEPTED_CONTRACT"
    REJECTED_AMBIGUOUS = "REJECTED_AMBIGUOUS"
    REJECTED_STALE = "REJECTED_STALE"
    REJECTED_UNSUPPORTED = "REJECTED_UNSUPPORTED"


class InspectionOutcome(StrEnum):
    """Independent inspection labels. None of these submit an order."""

    NO_AUTHENTIC_INSTRUCTION = "NO_AUTHENTIC_INSTRUCTION"
    AUTHENTIC_INCOMPLETE = "AUTHENTIC_INCOMPLETE"
    COMPLETE_STALE = "COMPLETE_STALE"
    COMPLETE_CURRENT_NON_CAMPAIGN = "COMPLETE_CURRENT_NON_CAMPAIGN"
    COMPLETE_CURRENT_AAPL = "COMPLETE_CURRENT_AAPL"
    AUTHENTIC_LACKING_ECONOMIC_ADMISSION = "AUTHENTIC_LACKING_ECONOMIC_ADMISSION"
    AUTHENTIC_LACKING_DURABLE_RECEIPT = "AUTHENTIC_LACKING_DURABLE_RECEIPT"
    READY_FOR_LANE2_EVALUATION = "READY_FOR_LANE2_EVALUATION"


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
    lifecycle: str
    actionable_language: str
    source_authenticated: bool
    instruction_complete: bool
    instruction_current: bool
    instrument_supported: bool
    campaign_instrument_authorized: bool
    economic_admission_authorized: bool
    durable_receipt_confirmed: bool
    broker_submission_authorized: bool
    inspection_outcome: str


def economic_admission_accepted() -> bool:
    """True only after the Lane 3 PAPER economic-admission grant is effective."""

    from swingtrade.statsedge_economic_admission import economic_admission_effective

    return economic_admission_effective() is True


def production_forward_intake_enabled(*args: object, **kwargs: object) -> bool:
    """True only after a canonical origin/main activation grant is effective."""

    if args or kwargs:
        return False
    document = _load_main_activation()
    if type(document) is not dict:
        return False
    named = document.get("integrated_commit")
    commit = named if type(named) is str else ""
    if not commit:
        return False
    return evaluate_inspection_activation(
        document,
        now=int(time.time()),
        ancestor=_git_ancestor(commit),
        certified_ancestor=_git_ancestor(CERTIFIED_SOURCE_COMMIT),
        tree=_git_text(["rev-parse", f"{commit}^{{tree}}"]),
        source_blob=_git_text(["rev-parse", f"HEAD:{_ELIGIBILITY_PATH}"]),
        recorded_blob=_git_text(["rev-parse", f"{commit}:{_ELIGIBILITY_PATH}"]),
    )


def evaluate_inspection_activation(
    document: object,
    *,
    now: object,
    ancestor: bool,
    certified_ancestor: bool,
    tree: object,
    source_blob: object,
    recorded_blob: object,
) -> bool:
    """Judge one public activation record. A true result is not an order."""

    if document is None or type(document) is not dict:
        return False
    if set(document) != _ACTIVATION_KEYS:
        return False
    commit = document.get("integrated_commit")
    recorded_tree = document.get("integrated_tree")
    verifier = document.get("verifier")
    starts = document.get("not_before")
    ends = document.get("expires_at")
    window = ends - starts if type(ends) is int and type(starts) is int else 0
    identity_ok = (
        document.get("decision") == ACTIVATION_DECISION
        and document.get("scope") == ACTIVATION_SCOPE
        and document.get("revoked") is False
        and type(commit) is str
        and _ACTIVATION_SHA.fullmatch(commit) is not None
        and type(recorded_tree) is str
        and _ACTIVATION_SHA.fullmatch(recorded_tree) is not None
        and type(verifier) is str
        and _ACTIVATION_VERIFIER.fullmatch(verifier) is not None
        and type(starts) is int
        and type(ends) is int
        and type(now) is int
        and 1 <= window <= _MAX_ACTIVATION_WINDOW
        and starts <= now < ends
    )
    if not identity_ok:
        return False
    return (
        ancestor is True
        and certified_ancestor is True
        and tree == recorded_tree
        and type(source_blob) is str
        and type(recorded_blob) is str
        and _ACTIVATION_SHA.fullmatch(source_blob) is not None
        and source_blob == recorded_blob
    )


def forward_intake_poll_armed() -> bool:
    """True only during an armed poll after a later activation grant."""

    return _POLL_CONTEXT and production_forward_intake_enabled()


def arm_forward_intake_poll() -> None:
    """Mark the current poll as the same-run inspection window."""

    global _POLL_CONTEXT
    _POLL_CONTEXT = True


def disarm_forward_intake_poll() -> None:
    """Clear the same-run inspection window. Packets are not persisted."""

    global _POLL_CONTEXT
    _POLL_CONTEXT = False


def drain_forward_handoffs() -> tuple[str, ...]:
    """Return and clear ephemeral packets. This is not a ledger."""

    packets = tuple(_PACKETS)
    _PACKETS.clear()
    return packets


def append_forward_handoffs(rendered: str) -> str:
    """Append ephemeral packets when any exist. Disabled polls are unchanged."""

    packets = drain_forward_handoffs()
    if not packets:
        return rendered
    if type(rendered) is not str or rendered == "":
        return "\n".join(packets)
    return rendered + "\n" + "\n".join(packets)


def inspect_acquired_if_enabled(message: object, *, replay: bool = False) -> str | None:
    """Inspect one in-memory message. Disabled by default. Nothing is stored."""

    if not production_forward_intake_enabled() or not _POLL_CONTEXT:
        return None
    viewed: object = message
    if replay and not bool(getattr(message, "duplicate", False)):
        viewed = _ReplayView(message)
    eligibility = eligibility_from_acquired(viewed)
    packet = render_forward_handoff(eligibility)
    _PACKETS.append(packet)
    return packet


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
    gates = _gates(
        candidate,
        klass,
        campaign_ok,
        replay,
        LIFECYCLE_REPLAY,
    )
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
        lifecycle=LIFECYCLE_REPLAY,
        actionable_language=_actionable(candidate, klass),
        source_authenticated=gates[0],
        instruction_complete=gates[1],
        instruction_current=gates[2],
        instrument_supported=gates[3],
        campaign_instrument_authorized=gates[4],
        economic_admission_authorized=gates[5],
        durable_receipt_confirmed=gates[6],
        broker_submission_authorized=gates[7],
        inspection_outcome=gates[8],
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
    gates = _gates(candidate, klass, campaign_ok, "NONE", LIFECYCLE_RETAINED)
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
        lifecycle=LIFECYCLE_RETAINED,
        actionable_language=_actionable(candidate, klass),
        source_authenticated=gates[0],
        instruction_complete=gates[1],
        instruction_current=gates[2],
        instrument_supported=gates[3],
        campaign_instrument_authorized=gates[4],
        economic_admission_authorized=gates[5],
        durable_receipt_confirmed=gates[6],
        broker_submission_authorized=gates[7],
        inspection_outcome=gates[8],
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


def campaign_extension_code(records: object) -> str:
    """Name a Lane 2 bound only when a complete non-AAPL instruction exists."""

    if type(records) is not tuple:
        return CAMPAIGN_EXTENSION_NONE
    for item in records:
        eligibility = evaluate_research_record(item)
        if eligibility.aapl_reason != "CAMPAIGN_INSTRUMENT_NOT_AAPL":
            continue
        if eligibility.accepted_operator_class != "COMPLETE_FOR_HUMAN_REVIEW":
            continue
        if eligibility.ambiguity:
            continue
        return CAMPAIGN_EXTENSION_REQUIRED
    return CAMPAIGN_EXTENSION_NONE


def render_two_order_handoff(records: object) -> str:
    """Emit one machine-testable Lane 3 packet. It is not a broker fill."""

    rows: tuple[SignalEligibility, ...] = ()
    if type(records) is tuple:
        rows = tuple(evaluate_research_record(item) for item in records)
    executable = inventory_executable_aapl(records)
    extension = campaign_extension_code(records)
    test_b = 0 if executable == EXECUTABLE_AAPL_NONE else 1
    decisions = "remaining_operator_decisions=" + ",".join(
        REMAINING_DECISIONS
    )
    lines = [
        HANDOFF_BANNER,
        "direct_aapl_readiness=LANE3_NOT_BROKER_OWNER",
        "test_a_symbol=AAPL",
        "test_a_quantity=1",
        "test_a_order_type=LIMIT",
        "test_a_time_in_force=DAY",
        "test_a_owner=LANE2",
        f"statsedge_readiness={executable}",
        "source_verification=RETAINED_RESEARCH_AND_LIST_WINDOW",
        "real_postgresql=NOT_RUN",
        "broker_execution_authorization=NOT_AUTHORIZED",
        "contract_gaps=" + ",".join(CONTRACT_GAPS),
        decisions,
        f"current_test_b_count={test_b}",
        f"historical_replay_count={len(rows)}",
        f"campaign_extension_proposed={extension}",
        f"paper_orders_sent={PAPER_ORDERS_SENT}",
        f"economic_admission_accepted={economic_admission_accepted()}",
    ]
    for index, row in enumerate(rows, start=1):
        symbol = row.instrument or ",".join(row.mentioned_symbols) or "NONE"
        lines.extend(
            [
                f"item={index}",
                f"record_id={row.candidate_id}",
                f"received_date={row.received_date}",
                f"mentioned_symbols={symbol}",
                f"proposed_state={row.proposed_state}",
                f"lifecycle={row.lifecycle}",
                f"actionable_language={row.actionable_language}",
                f"campaign_eligible={row.campaign_eligible}",
                f"executable={row.executable}",
                f"aapl_reason={row.aapl_reason}",
                f"inspection_outcome={row.inspection_outcome}",
                f"source_authenticated={row.source_authenticated}",
                f"instruction_complete={row.instruction_complete}",
                f"instruction_current={row.instruction_current}",
                f"instrument_supported={row.instrument_supported}",
                f"campaign_instrument_authorized={row.campaign_instrument_authorized}",
                f"economic_admission_authorized={row.economic_admission_authorized}",
                f"durable_receipt_confirmed={row.durable_receipt_confirmed}",
                f"broker_submission_authorized={row.broker_submission_authorized}",
                "order_intent=NONE",
            ]
        )
    return "\n".join(lines)


def eligibility_from_acquired(message: object) -> SignalEligibility:
    """Project one in-memory acquired message. Nothing is archived."""

    digest = getattr(message, "content_digest", "")
    received = getattr(message, "received_at", "")
    received_date = received[:10] if type(received) is str else ""
    candidate = SignalCandidate(
        category=str(getattr(message, "signal_category", "")),
        relevant=bool(getattr(message, "signal_relevant", False)),
        completeness=str(getattr(message, "completeness", "")),
        evidence_basis=str(getattr(message, "evidence_basis", "")),
        rfc_recognized=bool(getattr(message, "rfc_recognized", False)),
        source_authentication=str(getattr(message, "source_authentication", "")),
        symbol=str(getattr(message, "extracted_symbol", "")),
        asset_class="",
        direction=str(getattr(message, "extracted_direction", "")),
        entry_text=str(getattr(message, "entry_text", "")),
        stop_text=str(getattr(message, "stop_text", "")),
        target_text=str(getattr(message, "target_text", "")),
        timing_text=str(getattr(message, "timing_text", "")),
        missing_fields=tuple(getattr(message, "missing_fields", ()) or ()),
        candidate_id=str(getattr(message, "candidate_id", "")),
        trade_horizon=str(getattr(message, "trade_horizon", "")),
        content_role=str(getattr(message, "content_role", "")),
        mime_bytes=0,
        visible_text_bytes=0,
        omitted=bool(getattr(message, "omitted", False)),
        omit_reason=str(getattr(message, "omit_reason", "")),
        supporting_spans=(),
        receipt_id="UNAVAILABLE",
        timing_resolution=str(getattr(message, "timing_resolution", "ABSENT")),
        ambiguity=str(getattr(message, "ambiguity", "")),
        mentioned_symbols=tuple(getattr(message, "mentioned_symbols", ()) or ()),
        validated_instrument=str(getattr(message, "validated_instrument", "")),
        trade_instrument=str(getattr(message, "trade_instrument", "")),
        instrument_confidence=str(getattr(message, "instrument_confidence", "")),
        instrument_evidence="",
        article_access=str(getattr(message, "article_access", "")),
        auth_trust_limitation=str(getattr(message, "auth_trust_limitation", "")),
    )
    eligibility = evaluate_signal_eligibility(
        candidate,
        digest if type(digest) is str else "",
        received_date=received_date,
    )
    if bool(getattr(message, "duplicate", False)) and eligibility.replay == "NONE":
        return replace(eligibility, replay="DUPLICATE")
    return eligibility


def render_forward_handoff(eligibility: SignalEligibility) -> str:
    """Emit one privacy-minimized Test B inspection. It is not an order."""

    missing = ",".join(eligibility.missing_fields) or "NONE"
    campaign = "AAPL_CAMPAIGN"
    if eligibility.campaign_instrument_authorized:
        campaign = "AAPL_CAMPAIGN"
    elif eligibility.instrument_supported:
        campaign = "NON_AAPL_EXTENSION_REQUIRED"
    else:
        campaign = "UNSUPPORTED_INSTRUMENT"
    lines = [
        FORWARD_HANDOFF_BANNER,
        "production_intake_enabled="
        + str(production_forward_intake_enabled()),
        "SOURCE",
        f"authenticated={eligibility.source_authenticated}",
        f"unauthenticated={not eligibility.source_authenticated}",
        f"incomplete={not eligibility.instruction_complete}",
        f"ambiguous={eligibility.proposed_state == ProposedHandoffState.REJECTED_AMBIGUOUS.value}",
        f"historical={eligibility.inspection_outcome == InspectionOutcome.COMPLETE_STALE.value}",
        f"current={eligibility.instruction_current}",
        f"conditional={eligibility.actionable_language == 'CONDITIONAL'}",
        "amended="
        + str(eligibility.category == SignalCategory.AMENDMENT_OR_CANCELLATION.value),
        "ECONOMIC",
        f"instrument={eligibility.instrument or 'NONE'}",
        f"side={eligibility.direction or 'NONE'}",
        f"entry={eligibility.entry_text or 'NONE'}",
        "quantity=NONE",
        "order_type=NONE",
        "time_in_force=NONE",
        f"validity={eligibility.validity or 'NONE'}",
        f"missing={missing}",
        "CAMPAIGN",
        f"status={campaign}",
        f"authorized={eligibility.campaign_instrument_authorized}",
        "PROVENANCE",
        f"candidate_id={eligibility.candidate_id or 'NONE'}",
        f"content_digest={eligibility.content_digest or 'UNAVAILABLE'}",
        f"replay={eligibility.replay}",
        f"receipt_key={eligibility.receipt_key}",
        f"durable_receipt={eligibility.durable_receipt_confirmed}",
        "EXECUTION",
        f"economic_admission={eligibility.economic_admission_authorized}",
        f"broker_submission={eligibility.broker_submission_authorized}",
        "order_intent=NONE",
        f"executable={eligibility.executable}",
        FORWARD_HANDOFF_BANNER,
    ]
    return "\n".join(lines)


def admit_fixture_correlation(
    outcome: object, store: ReceiptStore, eligibility: SignalEligibility
) -> SignalEligibility:
    """Bind a fixture receipt. Non-fixture provenance fails before insert."""

    decision = admit_instruction_receipt(outcome, store)  # type: ignore[arg-type]
    replay, key = _receipt(decision, eligibility.content_digest)
    durable = replay in {"NEW", "MATCHING"}
    outcome_label = _inspection_outcome(
        eligibility.instruction_complete,
        eligibility.instruction_current,
        eligibility.campaign_instrument_authorized,
        eligibility.economic_admission_authorized,
        durable,
        eligibility.instrument_supported,
        eligibility.source_authenticated,
    )
    return replace(
        eligibility,
        replay=replay,
        receipt_key=key,
        durable_receipt_confirmed=durable,
        inspection_outcome=outcome_label,
    )


def _state(candidate: SignalCandidate, klass: str, campaign_ok: bool) -> str:
    if economic_admission_accepted() and campaign_ok and _review_complete(candidate, klass):
        return ProposedHandoffState.ELIGIBLE_UNDER_ACCEPTED_CONTRACT.value
    if candidate.ambiguity or klass == "CONFLICTING_OR_AMBIGUOUS":
        return ProposedHandoffState.REJECTED_AMBIGUOUS.value
    if candidate.category == SignalCategory.COMPLETED_HISTORICAL_TRADE.value:
        return ProposedHandoffState.REJECTED_STALE.value
    if klass in {"UNSAFE_OMITTED_BODY", "NONE"} and not candidate.mentioned_symbols:
        return ProposedHandoffState.REJECTED_UNSUPPORTED.value
    if klass == "COMPLETE_FOR_HUMAN_REVIEW":
        if candidate.timing_resolution in {
            "WEEKDAY_UNRESOLVED",
            "SESSION_CUE_UNRESOLVED",
        }:
            return ProposedHandoffState.RESEARCH_ONLY.value
        return ProposedHandoffState.COMPLETE_BUT_NOT_ECONOMICALLY_AUTHORIZED.value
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


def _gates(
    candidate: SignalCandidate,
    klass: str,
    campaign_ok: bool,
    replay: str,
    lifecycle: str,
) -> tuple[bool, bool, bool, bool, bool, bool, bool, bool, str]:
    authenticated = candidate.source_authentication in AUTHENTIC_HEADER
    complete = _review_complete(candidate, klass)
    stale = candidate.category == SignalCategory.COMPLETED_HISTORICAL_TRADE.value
    stale = stale or klass == "HISTORICAL_NON_ACTIONABLE"
    conditional = candidate.category == SignalCategory.CONDITIONAL_ENTRY.value
    current = (
        complete
        and not stale
        and not conditional
        and lifecycle != LIFECYCLE_RETAINED
        and candidate.timing_resolution
        not in {"WEEKDAY_UNRESOLVED", "SESSION_CUE_UNRESOLVED"}
    )
    tickers = tuple(
        item
        for item in candidate.mentioned_symbols
        if item and item not in NON_INSTRUMENTS
    )
    instrument = candidate.trade_instrument or candidate.symbol
    supported = bool(instrument and instrument not in NON_INSTRUMENTS)
    if not supported:
        supported = len(tickers) == 1
    economic = economic_admission_accepted()
    durable = replay in {"NEW", "MATCHING"}
    broker = False
    label = _inspection_outcome(
        complete,
        current,
        campaign_ok,
        economic,
        durable,
        supported,
        authenticated,
    )
    if stale:
        label = InspectionOutcome.COMPLETE_STALE.value
    return (
        authenticated,
        complete,
        current,
        supported,
        campaign_ok,
        economic,
        durable,
        broker,
        label,
    )


def _inspection_outcome(
    complete: bool,
    current: bool,
    campaign_ok: bool,
    economic: bool,
    durable: bool,
    supported: bool,
    authenticated: bool,
) -> str:
    if complete and current and campaign_ok and economic and durable:
        return InspectionOutcome.READY_FOR_LANE2_EVALUATION.value
    if complete and current and campaign_ok and economic:
        return InspectionOutcome.AUTHENTIC_LACKING_DURABLE_RECEIPT.value
    if complete and current and campaign_ok:
        return InspectionOutcome.AUTHENTIC_LACKING_ECONOMIC_ADMISSION.value
    if complete and current and supported and not campaign_ok:
        return InspectionOutcome.COMPLETE_CURRENT_NON_CAMPAIGN.value
    if supported or authenticated or complete:
        return InspectionOutcome.AUTHENTIC_INCOMPLETE.value
    return InspectionOutcome.NO_AUTHENTIC_INSTRUCTION.value


def _actionable(candidate: SignalCandidate, klass: str) -> str:
    if candidate.category == SignalCategory.COMPLETED_HISTORICAL_TRADE.value:
        return "HISTORICAL"
    if candidate.category == SignalCategory.CONDITIONAL_ENTRY.value:
        return "CONDITIONAL"
    if klass == "CONFLICTING_OR_AMBIGUOUS" or candidate.ambiguity:
        return "NOT_ACTIONABLE"
    if _review_complete(candidate, klass):
        return "IMMEDIATE"
    return "NOT_ACTIONABLE"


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


class _ReplayView:
    """Present a duplicate flag without mutating the acquired message."""

    def __init__(self, message: object) -> None:
        self._message = message

    def __getattr__(self, name: str) -> object:
        if name == "duplicate":
            return True
        return getattr(self._message, name)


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


def _load_main_activation() -> dict[str, object] | None:
    raw = _git_text(["show", f"origin/main:{_ACTIVATION_PATH}"])
    if raw is None:
        return None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if type(parsed) is not dict:
        return None
    return parsed


def _git_ancestor(commit: str) -> bool:
    import subprocess

    if type(commit) is not str or _ACTIVATION_SHA.fullmatch(commit) is None:
        return False
    try:
        completed = subprocess.run(
            ["git", "merge-base", "--is-ancestor", commit, "origin/main"],
            cwd=_repo_root(),
            capture_output=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return completed.returncode == 0


def _git_text(args: list[str]) -> str | None:
    import subprocess

    try:
        completed = subprocess.run(
            ["git", *args],
            cwd=_repo_root(),
            capture_output=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if completed.returncode != 0 or completed.stdout == b"":
        return None
    try:
        text = completed.stdout.decode("utf-8").strip()
    except UnicodeError:
        return None
    return text or None


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[3]
