"""Broker-neutral StatsEdge eligibility tests. No mailbox, broker, or database."""

from __future__ import annotations

import json
import os
import subprocess
from email.message import EmailMessage
from pathlib import Path
from types import SimpleNamespace

import pytest

from swingtrade.group4_email.contract import (
    EMAIL_RETENTION_POLICY,
    PARSER_VERSION,
    SCHEMA_VERSION,
    CanonicalInstructionEnvelope,
    Disposition,
    FieldEvidence,
    MessageType,
    ParseOutcome,
    ParseProvenance,
    TradeAmendmentInstruction,
)
from swingtrade.group4_email.normalize import content_digest, inspect_visible_source
from swingtrade.group4_email.research_delivery import ResearchCandidateStore
from swingtrade.group4_email.signal_candidate import classify_signal, no_order_handoff
from swingtrade.group4_email.signal_eligibility import (
    ACTIVATION_DECISION,
    ACTIVATION_SCOPE,
    CAMPAIGN_EXTENSION_NONE,
    CAMPAIGN_EXTENSION_REQUIRED,
    CERTIFIED_SOURCE_COMMIT,
    CONTRACT_GAPS,
    ECONOMIC_FIELD_GAPS,
    EXECUTABLE_AAPL_NONE,
    FORWARD_HANDOFF_BANNER,
    HANDOFF_BANNER,
    LIFECYCLE_REPLAY,
    LIFECYCLE_RETAINED,
    PAPER_CAMPAIGN_INSTRUMENT,
    PAPER_ORDERS_SENT,
    InspectionOutcome,
    ProposedHandoffState,
    admit_fixture_correlation,
    append_forward_handoffs,
    arm_forward_intake_poll,
    campaign_extension_code,
    disarm_forward_intake_poll,
    drain_forward_handoffs,
    economic_admission_accepted,
    eligibility_from_acquired,
    evaluate_inspection_activation,
    evaluate_research_record,
    evaluate_signal_eligibility,
    forward_intake_poll_armed,
    inspect_acquired_if_enabled,
    inventory_executable_aapl,
    production_forward_intake_enabled,
    render_forward_handoff,
    render_two_order_handoff,
)
from swingtrade.group4_email.signal_taxonomy import Completeness, SignalCategory
from swingtrade.group4_email.source_authentication import assess_source_authentication
from swingtrade.instruction_receipt import (
    InMemoryReceiptStore,
    ReceiptEvidenceRejected,
    ReceiptKind,
    ReceiptStoreUnavailable,
    admit_instruction_receipt,
)

DIGEST_A = content_digest(b"synthetic-receipt-a")
DIGEST_B = content_digest(b"synthetic-receipt-b")


def _mime(
    text: str,
    message_id: str,
    *,
    html: str | None = None,
    aligned: bool = False,
) -> bytes:
    message = EmailMessage()
    message["Message-ID"] = message_id
    message["From"] = "Desk <signals@example.invalid>"
    message["Subject"] = "fixture"
    if aligned:
        message["Authentication-Results"] = (
            "mx.google.com; dkim=pass header.d=example.invalid; "
            "spf=pass smtp.mailfrom=example.invalid; "
            "dmarc=pass header.from=example.invalid"
        )
    if html is None:
        message.set_content(text)
    else:
        message.set_content(text)
        message.add_alternative(html, subtype="html")
    return message.as_bytes()


def _classify(
    subject: str,
    text: str,
    provider: str,
    message_id: str,
    *,
    aligned: bool = False,
) -> tuple[object, str]:
    raw = _mime(text, message_id, aligned=aligned)
    visible = inspect_visible_source(raw)
    candidate = classify_signal(
        subject=subject,
        visible=visible,
        authentication=assess_source_authentication(raw),
        provider_message_id=provider,
    )
    digest = "" if visible is None else visible.content_digest
    return candidate, digest


def _acquired(
    candidate: object,
    digest: str,
    *,
    received: str = "2026-12-19 09:00:00 EST",
    provider: str = "provider-forward",
    duplicate: bool = False,
) -> SimpleNamespace:
    return SimpleNamespace(
        content_digest=digest,
        received_at=received,
        signal_category=candidate.category,
        signal_relevant=candidate.relevant,
        completeness=candidate.completeness,
        evidence_basis=candidate.evidence_basis,
        rfc_recognized=candidate.rfc_recognized,
        source_authentication=candidate.source_authentication,
        extracted_symbol=candidate.symbol,
        extracted_direction=candidate.direction,
        entry_text=candidate.entry_text,
        stop_text=candidate.stop_text,
        target_text=candidate.target_text,
        timing_text=candidate.timing_text,
        missing_fields=candidate.missing_fields,
        candidate_id=candidate.candidate_id,
        trade_horizon=candidate.trade_horizon,
        content_role=candidate.content_role,
        omitted=candidate.omitted,
        omit_reason=candidate.omit_reason,
        timing_resolution=candidate.timing_resolution,
        ambiguity=candidate.ambiguity,
        mentioned_symbols=candidate.mentioned_symbols,
        validated_instrument=candidate.validated_instrument,
        trade_instrument=candidate.trade_instrument,
        instrument_confidence=candidate.instrument_confidence,
        article_access=candidate.article_access,
        auth_trust_limitation=candidate.auth_trust_limitation,
        provider_message_id=provider,
        duplicate=duplicate,
    )


def _instruction(digest: str) -> CanonicalInstructionEnvelope:
    return CanonicalInstructionEnvelope(
        instruction_id=f"v1:email_instruction:{digest}:0",
        message_type=MessageType.NEW_TRADE,
        payload=TradeAmendmentInstruction(
            evidence=(FieldEvidence("quantity", "EXAMPLE_QUANTITY_77"),)
        ),
        evidence=(FieldEvidence("body", "RAW_MIME_BODY_TOKEN"),),
    )


def _outcome(
    *,
    digest: str = DIGEST_A,
    message_id: str | None = "<tday@example.invalid>",
    provider_type: str = "FIXTURE",
) -> ParseOutcome:
    return ParseOutcome(
        disposition=Disposition.ACCEPT,
        message_type=MessageType.NEW_TRADE,
        reasons=(),
        instructions=(_instruction(digest),),
        evidence=(FieldEvidence("price", "PRICE_51.0000"),),
        content_digest=digest,
        message_id=message_id,
        provenance=ParseProvenance(
            retention_policy=EMAIL_RETENTION_POLICY,
            provider_type=provider_type,
            provider_message_ref=message_id,
            raw_sha256=digest,
            parser_version=PARSER_VERSION,
            schema_version=SCHEMA_VERSION,
            source_timestamp="2024-01-01T00:00:00Z",
        ),
    )


def _record(**fields: object) -> dict[str, object]:
    base: dict[str, object] = {
        "record_id": "aa" * 32,
        "operator_research_class": "CONFLICTING_OR_AMBIGUOUS",
        "mentioned_symbols": ["MRNA", "PDF", "PYPL"],
        "ambiguity": "MULTIPLE_SYMBOLS",
        "completeness": "INCOMPLETE",
        "signal_category": "UNSUPPORTED_OR_AMBIGUOUS",
        "missing_fields": ["MULTIPLE_SYMBOLS", "ambiguous_selection"],
        "received_date": "2026-12-11",
        "economic_dispatch": False,
        "order_intent": "NONE",
    }
    base.update(fields)
    return base


def test_complete_aapl_review_is_not_economically_authorized() -> None:
    candidate, digest = _classify(
        "AAPL exact buy",
        "Here's my exact buy in $AAPL. Buy $185.00. Stop-loss $180.00.",
        "provider-aapl",
        "<aapl@example.invalid>",
    )
    eligibility = evaluate_signal_eligibility(candidate, digest, received_date="2026-12-19")
    handoff = no_order_handoff(candidate, digest)

    assert candidate.symbol == "AAPL"
    assert candidate.completeness == Completeness.COMPLETE_FOR_REVIEW.value
    assert eligibility.campaign_eligible is True
    assert eligibility.instruction_complete is True
    assert eligibility.instruction_current is True
    assert eligibility.campaign_instrument_authorized is True
    assert eligibility.economic_admission_authorized is economic_admission_accepted()
    assert eligibility.broker_submission_authorized is False
    assert eligibility.inspection_outcome == (
        InspectionOutcome.AUTHENTIC_LACKING_DURABLE_RECEIPT.value
        if economic_admission_accepted()
        else InspectionOutcome.AUTHENTIC_LACKING_ECONOMIC_ADMISSION.value
    )
    assert eligibility.proposed_state == (
        ProposedHandoffState.ELIGIBLE_UNDER_ACCEPTED_CONTRACT.value
        if economic_admission_accepted()
        else ProposedHandoffState.COMPLETE_BUT_NOT_ECONOMICALLY_AUTHORIZED.value
    )
    assert eligibility.executable is False
    assert eligibility.economic_dispatch is False
    assert eligibility.order_intent is None
    assert eligibility.lifecycle == LIFECYCLE_REPLAY
    assert eligibility.actionable_language == "IMMEDIATE"
    assert "quantity_or_sizing_authority" in eligibility.missing_fields
    assert "time_in_force" in eligibility.missing_fields
    assert "economic_admission_grant" in eligibility.missing_fields
    assert handoff is not None
    assert handoff.executable is False
    assert handoff.order_intent is None


def test_non_aapl_complete_review_is_unsupported_for_the_campaign() -> None:
    candidate, digest = _classify(
        "Rubrik exact buy",
        "Here's my exact buy in $RBRK. Buy $12.00. Stop-loss $10.00.",
        "provider-rbrk",
        "<rbrk@example.invalid>",
    )
    eligibility = evaluate_signal_eligibility(candidate, digest)

    assert candidate.completeness == Completeness.COMPLETE_FOR_REVIEW.value
    assert eligibility.campaign_eligible is False
    assert eligibility.aapl_reason == "CAMPAIGN_INSTRUMENT_NOT_AAPL"
    assert eligibility.instruction_complete is True
    assert eligibility.instrument_supported is True
    assert eligibility.campaign_instrument_authorized is False
    assert eligibility.inspection_outcome == (
        InspectionOutcome.COMPLETE_CURRENT_NON_CAMPAIGN.value
    )
    assert eligibility.proposed_state == (
        ProposedHandoffState.COMPLETE_BUT_NOT_ECONOMICALLY_AUTHORIZED.value
    )
    assert eligibility.executable is False


def test_existing_inventory_has_no_executable_aapl() -> None:
    records = (
        _record(
            record_id=(
                "3223d9df90535d9a0eadfafc92a9a614"
                "41ca46a959b49a7ca51474fb224b626b"
            ),
        ),
        _record(
            record_id=(
                "69eb613fe135d8a03e9188d95c99ffb7"
                "ceb0539fb38352f58716bec799c80f79"
            ),
            mentioned_symbols=["PYPL", "PDF"],
            received_date="2026-12-10",
        ),
        _record(
            record_id=(
                "65a00f5e4f1e980644947fa2499e62e5"
                "6e7934bfe4522c79884a4143ee46ac01"
            ),
            mentioned_symbols=["NTRA"],
            ambiguity="CONFLICTING_ENTRY_PRICES",
            missing_fields=["CONFLICTING_ENTRY_PRICES", "ambiguous_selection"],
            received_date="2026-12-09",
        ),
        _record(
            record_id=(
                "f56429aaffd1e3f622a0b648ecd44729"
                "db0584fda189e415b5b82c15c3a4a672"
            ),
            mentioned_symbols=["SMMT"],
            ambiguity="MIXED_OR_CONFLICTING_STATEMENTS",
            received_date="2026-12-08",
        ),
        _record(
            record_id=(
                "04e004e81fb4ff1092210190fe5b6620"
                "868770f8d59ae40404dcdc7d1ae07c88"
            ),
            mentioned_symbols=["RXST"],
            ambiguity="MIXED_OR_CONFLICTING_STATEMENTS",
            received_date="2026-12-03",
        ),
    )
    rows = tuple(evaluate_research_record(item) for item in records)

    assert inventory_executable_aapl(records) == EXECUTABLE_AAPL_NONE
    assert all(row.proposed_state == ProposedHandoffState.REJECTED_AMBIGUOUS.value for row in rows)
    assert all(row.campaign_eligible is False for row in rows)
    assert all(row.executable is False for row in rows)
    assert all(row.order_intent is None for row in rows)
    assert all(row.lifecycle == LIFECYCLE_RETAINED for row in rows)
    assert all(row.actionable_language == "NOT_ACTIONABLE" for row in rows)
    packet = render_two_order_handoff(records)
    assert packet.splitlines()[0] == HANDOFF_BANNER
    assert "statsedge_readiness=" + EXECUTABLE_AAPL_NONE in packet
    assert "direct_aapl_readiness=LANE3_NOT_BROKER_OWNER" in packet
    assert "real_postgresql=NOT_RUN" in packet
    assert "broker_execution_authorization=NOT_AUTHORIZED" in packet
    assert f"paper_orders_sent={PAPER_ORDERS_SENT}" in packet
    assert "current_test_b_count=0" in packet
    assert "historical_replay_count=5" in packet
    assert "test_a_symbol=AAPL" in packet
    assert "test_a_quantity=1" in packet
    assert "test_a_owner=LANE2" in packet
    assert "contract_gaps=" + ",".join(CONTRACT_GAPS) in packet
    assert campaign_extension_code(records) == CAMPAIGN_EXTENSION_NONE
    assert f"campaign_extension_proposed={CAMPAIGN_EXTENSION_NONE}" in packet
    assert rows[0].instruction_current is False
    assert rows[2].instrument_supported is True
    assert rows[2].campaign_instrument_authorized is False
    assert rows[2].inspection_outcome == (
        InspectionOutcome.AUTHENTIC_INCOMPLETE.value
    )


def test_two_order_handoff_empty_and_malformed_records_remain_non_executable() -> None:
    empty = render_two_order_handoff(())
    malformed = render_two_order_handoff("not-a-tuple")
    assert empty == malformed
    assert empty.splitlines()[0] == HANDOFF_BANNER
    assert "historical_replay_count=0" in empty
    assert "current_test_b_count=0" in empty
    assert "statsedge_readiness=" + EXECUTABLE_AAPL_NONE in empty
    assert "paper_orders_sent=0" in empty
    assert "executable=True" not in empty
    assert "order_intent=BUY" not in empty


def test_complete_non_aapl_record_names_campaign_extension_only() -> None:
    complete = _record(
        operator_research_class="COMPLETE_FOR_HUMAN_REVIEW",
        mentioned_symbols=["RBRK"],
        ambiguity="",
        completeness="COMPLETE_FOR_REVIEW",
        signal_category="PROPOSED_ENTRY",
        missing_fields=[],
        received_date="2026-12-19",
    )
    eligibility = evaluate_research_record(complete)

    assert eligibility.campaign_eligible is False
    assert eligibility.executable is False
    assert eligibility.aapl_reason == "CAMPAIGN_INSTRUMENT_NOT_AAPL"
    assert campaign_extension_code((complete,)) == CAMPAIGN_EXTENSION_REQUIRED
    assert inventory_executable_aapl((complete,)) == EXECUTABLE_AAPL_NONE
    assert eligibility.campaign_instrument_authorized is False
    assert eligibility.broker_submission_authorized is False


def test_two_fixture_identities_do_not_share_a_receipt() -> None:
    first, digest_a = _classify(
        "AAPL exact buy",
        "Here's my exact buy in $AAPL. Buy $185.00. Stop-loss $180.00.",
        "provider-one",
        "<one@example.invalid>",
    )
    second, digest_b = _classify(
        "Rubrik exact buy",
        "Here's my exact buy in $RBRK. Buy $12.00. Stop-loss $10.00.",
        "provider-two",
        "<two@example.invalid>",
    )
    store = InMemoryReceiptStore()
    a = admit_fixture_correlation(
        _outcome(digest=digest_a, message_id="<one@example.invalid>"),
        store,
        evaluate_signal_eligibility(first, digest_a),
    )
    b = admit_fixture_correlation(
        _outcome(digest=digest_b, message_id="<two@example.invalid>"),
        store,
        evaluate_signal_eligibility(second, digest_b),
    )

    assert digest_a != digest_b
    assert a.receipt_key != b.receipt_key
    assert a.replay == "NEW"
    assert b.replay == "NEW"
    assert len(store) == 2
    assert a.executable is False
    assert b.executable is False


def test_pdf_label_and_historical_unfilled_are_not_new_aapl() -> None:
    candidate, digest = _classify(
        "Evening Note",
        "Primary ticker (MRNA). trade sheet (PDF). PYPL did not fill. Members-only preview.",
        "provider-mrna",
        "<mrna@example.invalid>",
    )
    eligibility = evaluate_signal_eligibility(candidate, digest)

    assert "PDF" not in candidate.mentioned_symbols
    assert "AAPL" not in candidate.mentioned_symbols
    assert eligibility.campaign_eligible is False
    assert eligibility.executable is False


def test_missing_direction_and_missing_entry_stay_research_only() -> None:
    missing_entry, digest = _classify(
        "Watchlist",
        "Ticker: AAPL. No exact buy is given.",
        "provider-watch",
        "<watch@example.invalid>",
    )
    eligibility = evaluate_signal_eligibility(missing_entry, digest)

    assert missing_entry.entry_text == ""
    assert eligibility.proposed_state == ProposedHandoffState.RESEARCH_ONLY.value
    assert "entry_price_or_trigger" in eligibility.missing_fields
    assert eligibility.executable is False


def test_conditional_monday_and_completed_historical_are_not_orders() -> None:
    conditional, digest_a = _classify(
        "Plan",
        "Here's my exact buy in $AAPL. Buy $185.00. Stop-loss $180.00. Good for Monday only.",
        "provider-mon",
        "<mon@example.invalid>",
    )
    historical, digest_b = _classify(
        "Completed sell +36%",
        "I sold $AAPL today and booked +36%. The trade is closed.",
        "provider-sold",
        "<sold@example.invalid>",
    )
    cond = evaluate_signal_eligibility(conditional, digest_a)
    hist = evaluate_signal_eligibility(historical, digest_b)

    assert conditional.category == SignalCategory.CONDITIONAL_ENTRY.value
    assert cond.proposed_state == (
        ProposedHandoffState.ELIGIBLE_UNDER_ACCEPTED_CONTRACT.value
        if economic_admission_accepted()
        and cond.campaign_eligible
        and cond.instruction_complete
        else ProposedHandoffState.RESEARCH_ONLY.value
    )
    assert cond.actionable_language == "CONDITIONAL"
    assert cond.instruction_current is False
    assert hist.proposed_state == ProposedHandoffState.REJECTED_STALE.value
    assert hist.actionable_language == "HISTORICAL"
    assert hist.inspection_outcome == InspectionOutcome.COMPLETE_STALE.value
    assert hist.executable is False


def test_paywall_forward_and_malformed_body_fail_closed() -> None:
    paywall, digest = _classify(
        "AAPL exact buy",
        "Here's my exact buy. Subscribers only. Continue reading the full article.",
        "provider-pay",
        "<pay@example.invalid>",
    )
    quoted, digest_q = _classify(
        "Fwd: note",
        "On Mon, Desk wrote:\n> Here's my exact buy in $AAPL. Buy $185.00.",
        "provider-fwd",
        "<fwd@example.invalid>",
    )
    missing = classify_signal(
        subject="empty",
        visible=None,
        authentication=assess_source_authentication(b""),
        provider_message_id="provider-none",
    )
    pay = evaluate_signal_eligibility(paywall, digest)
    fwd = evaluate_signal_eligibility(quoted, digest_q)
    none = evaluate_signal_eligibility(missing, "")

    assert paywall.article_access == "PAYWALL_OR_PREVIEW"
    assert pay.proposed_state == ProposedHandoffState.RESEARCH_ONLY.value
    assert fwd.executable is False
    assert none.completeness != Completeness.COMPLETE_FOR_REVIEW.value
    assert none.executable is False


def test_duplicate_digest_and_conflicting_receipt_replay() -> None:
    candidate, digest = _classify(
        "AAPL exact buy",
        "Here's my exact buy in $AAPL. Buy $185.00. Stop-loss $180.00.",
        "provider-dup",
        "<dup@example.invalid>",
    )
    first = evaluate_signal_eligibility(candidate, digest)
    store = InMemoryReceiptStore()
    new = admit_fixture_correlation(_outcome(digest=digest), store, first)
    matching = admit_fixture_correlation(_outcome(digest=digest), store, first)
    conflict_outcome = _outcome(digest=DIGEST_B)

    assert new.replay == "NEW"
    assert matching.replay == "MATCHING"
    decision = admit_instruction_receipt(conflict_outcome, store)
    assert decision.kind is ReceiptKind.CONFLICT
    bound = admit_fixture_correlation(conflict_outcome, store, first)
    assert bound.replay == "CONFLICTING"
    assert bound.executable is False


def test_non_fixture_provenance_is_rejected_before_sql() -> None:
    candidate, digest = _classify(
        "AAPL exact buy",
        "Here's my exact buy in $AAPL. Buy $185.00. Stop-loss $180.00.",
        "provider-mail",
        "<mail@example.invalid>",
    )
    eligibility = evaluate_signal_eligibility(candidate, digest)
    store = InMemoryReceiptStore()

    with pytest.raises(ReceiptEvidenceRejected):
        admit_fixture_correlation(
            _outcome(digest=digest, provider_type="MAILBOX"), store, eligibility
        )
    assert len(store) == 0


def test_unavailable_store_does_not_dispatch() -> None:
    class Boom:
        def compare_and_insert(self, key: str, receipt: object) -> object:
            raise RuntimeError("disk")

    candidate, digest = _classify(
        "AAPL exact buy",
        "Here's my exact buy in $AAPL. Buy $185.00. Stop-loss $180.00.",
        "provider-boom",
        "<boom@example.invalid>",
    )
    eligibility = evaluate_signal_eligibility(candidate, digest)

    with pytest.raises(ReceiptStoreUnavailable):
        admit_fixture_correlation(_outcome(digest=digest), Boom(), eligibility)
    assert eligibility.economic_dispatch is False
    assert eligibility.order_intent is None


def test_different_provider_same_digest_keeps_one_identity() -> None:
    first, digest = _classify(
        "AAPL exact buy",
        "Here's my exact buy in $AAPL. Buy $185.00. Stop-loss $180.00.",
        "provider-one",
        "<same@example.invalid>",
    )
    second, again = _classify(
        "AAPL exact buy",
        "Here's my exact buy in $AAPL. Buy $185.00. Stop-loss $180.00.",
        "provider-two",
        "<same@example.invalid>",
    )
    a = evaluate_signal_eligibility(first, digest)
    b = evaluate_signal_eligibility(second, again)

    assert digest == again
    assert a.content_digest == b.content_digest
    assert a.candidate_id != b.candidate_id
    assert a.executable is False
    assert b.executable is False
    assert all(gap in a.missing_fields for gap in ECONOMIC_FIELD_GAPS)


def test_quoted_price_is_not_an_entry() -> None:
    candidate, digest = _classify(
        "Tape",
        "Ticker: AAPL last traded at $185.00. No exact buy.",
        "provider-quote",
        "<quote@example.invalid>",
    )
    eligibility = evaluate_signal_eligibility(candidate, digest)

    assert candidate.entry_text == ""
    assert eligibility.proposed_state != (
        ProposedHandoffState.COMPLETE_BUT_NOT_ECONOMICALLY_AUTHORIZED.value
    )
    assert eligibility.executable is False
    assert PAPER_CAMPAIGN_INSTRUMENT == "AAPL"


def test_authenticated_aapl_forward_handoff_is_not_an_order() -> None:
    candidate, digest = _classify(
        "AAPL exact buy",
        "Here's my exact buy in $AAPL. Buy $185.00. Stop-loss $180.00.",
        "provider-aapl-auth",
        "<aapl-auth@example.invalid>",
        aligned=True,
    )
    message = _acquired(candidate, digest, provider="provider-aapl-auth")
    eligibility = eligibility_from_acquired(message)
    packet = render_forward_handoff(eligibility)

    assert candidate.source_authentication == "HEADER_REPORTED_ALIGNMENT"
    assert eligibility.source_authenticated is True
    assert eligibility.instruction_complete is True
    assert eligibility.instruction_current is True
    assert eligibility.campaign_instrument_authorized is True
    assert eligibility.inspection_outcome == (
        InspectionOutcome.AUTHENTIC_LACKING_DURABLE_RECEIPT.value
        if economic_admission_accepted()
        else InspectionOutcome.AUTHENTIC_LACKING_ECONOMIC_ADMISSION.value
    )
    assert eligibility.economic_admission_authorized is economic_admission_accepted()
    assert eligibility.broker_submission_authorized is False
    assert eligibility.executable is False
    assert eligibility.order_intent is None
    assert production_forward_intake_enabled(True) is False
    assert packet.splitlines()[0] == FORWARD_HANDOFF_BANNER
    assert "status=AAPL_CAMPAIGN" in packet
    assert "order_intent=NONE" in packet
    assert f"production_intake_enabled={production_forward_intake_enabled()}" in packet
    assert "provider-aapl-auth" not in packet
    assert "@example.invalid" not in packet
    assert "quantity=NONE" in packet
    assert "order_type=NONE" in packet
    assert "time_in_force=NONE" in packet
    assert "quantity_or_sizing_authority" in eligibility.missing_fields
    assert "validity_or_expiration" in eligibility.missing_fields


def test_authenticated_non_aapl_is_complete_not_poor_source() -> None:
    candidate, digest = _classify(
        "Rubrik exact buy",
        "Here's my exact buy in $RBRK. Buy $12.00. Stop-loss $10.00.",
        "provider-rbrk-auth",
        "<rbrk-auth@example.invalid>",
        aligned=True,
    )
    eligibility = eligibility_from_acquired(_acquired(candidate, digest))
    packet = render_forward_handoff(eligibility)

    assert eligibility.source_authenticated is True
    assert eligibility.instruction_complete is True
    assert eligibility.instrument_supported is True
    assert eligibility.campaign_instrument_authorized is False
    assert eligibility.inspection_outcome == (
        InspectionOutcome.COMPLETE_CURRENT_NON_CAMPAIGN.value
    )
    assert eligibility.executable is False
    assert "status=NON_AAPL_EXTENSION_REQUIRED" in packet
    assert packet.count("NO_AUTHENTIC_INSTRUCTION") == 0
    assert "AUTHENTIC_INCOMPLETE" not in packet


def test_missing_economic_terms_stay_non_executable() -> None:
    candidate, digest = _classify(
        "AAPL exact buy",
        "Here's my exact buy in $AAPL. Buy $185.00. Stop-loss $180.00.",
        "provider-gaps",
        "<gaps@example.invalid>",
        aligned=True,
    )
    eligibility = eligibility_from_acquired(_acquired(candidate, digest))

    assert "quantity_or_sizing_authority" in eligibility.missing_fields
    assert "order_type" in eligibility.missing_fields
    assert "time_in_force" in eligibility.missing_fields
    assert "validity_or_expiration" in eligibility.missing_fields
    assert eligibility.quantity == ""
    assert eligibility.order_type == ""
    assert eligibility.time_in_force == ""
    assert eligibility.executable is False


def test_amendment_and_unauthenticated_sender_are_not_orders() -> None:
    amended, digest_a = _classify(
        "Change",
        "Cancel the buy in $AAPL. Replace the buy at $190.00.",
        "provider-amend",
        "<amend@example.invalid>",
        aligned=True,
    )
    unknown, digest_b = _classify(
        "AAPL exact buy",
        "Here's my exact buy in $AAPL. Buy $185.00. Stop-loss $180.00.",
        "provider-unknown",
        "<unknown@example.invalid>",
    )
    amend = eligibility_from_acquired(_acquired(amended, digest_a))
    unauth = eligibility_from_acquired(_acquired(unknown, digest_b))
    packet = render_forward_handoff(amend)

    assert amended.category == SignalCategory.AMENDMENT_OR_CANCELLATION.value
    assert "amended=True" in packet
    assert amend.executable is False
    assert unauth.source_authenticated is False
    assert "unauthenticated=True" in render_forward_handoff(unauth)
    assert unauth.executable is False


def test_duplicate_provider_event_is_marked_without_admission() -> None:
    candidate, digest = _classify(
        "AAPL exact buy",
        "Here's my exact buy in $AAPL. Buy $185.00. Stop-loss $180.00.",
        "provider-dup-evt",
        "<dup-evt@example.invalid>",
        aligned=True,
    )
    first = eligibility_from_acquired(_acquired(candidate, digest))
    again = eligibility_from_acquired(
        _acquired(candidate, digest, duplicate=True)
    )

    assert first.replay == "NONE"
    assert again.replay == "DUPLICATE"
    assert again.executable is False
    assert again.economic_admission_authorized is economic_admission_accepted()
    assert again.durable_receipt_confirmed is False
    assert again.broker_submission_authorized is False


def test_hmac_restart_cannot_reconstruct_digest_or_entry(tmp_path: Path) -> None:
    candidate, digest = _classify(
        "AAPL exact buy",
        "Here's my exact buy in $AAPL. Buy $185.00. Stop-loss $180.00.",
        "provider-hmac",
        "<hmac@example.invalid>",
        aligned=True,
    )
    same_run = eligibility_from_acquired(_acquired(candidate, digest))
    store = ResearchCandidateStore(
        tmp_path,
        b"k" * 32,
        now=lambda: 1_766_145_600,
        protect=lambda _path: None,
    )
    delivered = store.deliver(_acquired(candidate, digest, provider="providerhmac"))
    rows, _purged, _removed = store.maintain()
    retained = evaluate_research_record(rows[0])
    inspect = store.inspect()

    assert delivered == "DELIVERED"
    assert same_run.content_digest == digest
    assert same_run.direction == "LONG"
    assert same_run.entry_text
    assert retained.content_digest == ""
    assert retained.direction == ""
    assert retained.entry_text == ""
    assert retained.instruction_complete is False
    assert retained.lifecycle == LIFECYCLE_RETAINED
    assert "content_digest" not in inspect
    assert "provider-hmac" not in inspect
    assert "@example.invalid" not in inspect
    assert "order_intent=NONE" in inspect


def test_forward_handoff_never_submits_and_production_stays_disabled() -> None:
    candidate, digest = _classify(
        "AAPL exact buy",
        "Here's my exact buy in $AAPL. Buy $185.00. Stop-loss $180.00.",
        "provider-final",
        "<final@example.invalid>",
        aligned=True,
    )
    eligibility = eligibility_from_acquired(_acquired(candidate, digest))
    packet = render_forward_handoff(eligibility)

    assert production_forward_intake_enabled(True) is False
    assert eligibility.broker_submission_authorized is False
    assert eligibility.economic_dispatch is False
    assert PAPER_ORDERS_SENT == 0
    assert "EXECUTION" in packet
    assert f"economic_admission={eligibility.economic_admission_authorized}" in packet
    assert "broker_submission=False" in packet
    assert "executable=False" in packet


def _enable_poll(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "swingtrade.group4_email.signal_eligibility.production_forward_intake_enabled",
        lambda: True,
    )
    arm_forward_intake_poll()


def _store(root: Path) -> ResearchCandidateStore:
    return ResearchCandidateStore(
        root,
        b"k" * 32,
        now=lambda: 1_766_145_600,
        protect=lambda _path: None,
    )


def test_disabled_integration_does_not_emit_or_arm() -> None:
    candidate, digest = _classify(
        "AAPL exact buy",
        "Here's my exact buy in $AAPL. Buy $185.00. Stop-loss $180.00.",
        "provider-off",
        "<off@example.invalid>",
        aligned=True,
    )
    rendered = "READONLY_RUNTIME_INJECTED_PASS"

    assert production_forward_intake_enabled(True) is False
    assert forward_intake_poll_armed() is False
    assert inspect_acquired_if_enabled(_acquired(candidate, digest)) is None
    assert drain_forward_handoffs() == ()
    assert append_forward_handoffs(rendered) is rendered
    assert FORWARD_HANDOFF_BANNER not in rendered


def test_enabled_poll_emits_aapl_and_non_aapl_without_execution(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    aapl, digest_a = _classify(
        "AAPL exact buy",
        "Here's my exact buy in $AAPL. Buy $185.00. Stop-loss $180.00.",
        "provider-on-aapl",
        "<on-aapl@example.invalid>",
        aligned=True,
    )
    other, digest_b = _classify(
        "Rubrik exact buy",
        "Here's my exact buy in $RBRK. Buy $12.00. Stop-loss $10.00.",
        "provider-on-rbrk",
        "<on-rbrk@example.invalid>",
        aligned=True,
    )
    store = _store(tmp_path)
    _enable_poll(monkeypatch)
    try:
        first = store.deliver(_acquired(aapl, digest_a, provider="provideraapl"))
        second = store.deliver(_acquired(other, digest_b, provider="providerrbrk"))
        packets = drain_forward_handoffs()
    finally:
        disarm_forward_intake_poll()
        drain_forward_handoffs()

    assert first == "DELIVERED"
    assert second == "DELIVERED"
    assert len(packets) == 2
    assert "status=AAPL_CAMPAIGN" in packets[0]
    assert "status=NON_AAPL_EXTENSION_REQUIRED" in packets[1]
    assert "NO_AUTHENTIC_INSTRUCTION" not in packets[1]
    assert all("order_intent=NONE" in item for item in packets)
    assert all("executable=False" in item for item in packets)
    assert all("provider-on" not in item for item in packets)
    assert all("@example.invalid" not in item for item in packets)


def test_enabled_without_poll_context_is_not_recovery_intake(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    candidate, digest = _classify(
        "AAPL exact buy",
        "Here's my exact buy in $AAPL. Buy $185.00. Stop-loss $180.00.",
        "provider-recovery",
        "<recovery@example.invalid>",
        aligned=True,
    )
    monkeypatch.setattr(
        "swingtrade.group4_email.signal_eligibility.production_forward_intake_enabled",
        lambda: True,
    )
    store = _store(tmp_path)
    delivered = store.deliver(_acquired(candidate, digest, provider="providerrec"))

    assert delivered == "DELIVERED"
    assert inspect_acquired_if_enabled(_acquired(candidate, digest)) is None
    assert drain_forward_handoffs() == ()


def test_enabled_duplicate_and_hmac_replay_are_not_admission(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    candidate, digest = _classify(
        "AAPL exact buy",
        "Here's my exact buy in $AAPL. Buy $185.00. Stop-loss $180.00.",
        "provider-replay",
        "<replay@example.invalid>",
        aligned=True,
    )
    store = _store(tmp_path)
    _enable_poll(monkeypatch)
    try:
        first = store.deliver(_acquired(candidate, digest, provider="providerrep"))
        again = store.deliver(_acquired(candidate, digest, provider="providerrep"))
        duplicate = store.deliver(
            _acquired(candidate, digest, provider="providerrep", duplicate=True)
        )
        packets = drain_forward_handoffs()
    finally:
        disarm_forward_intake_poll()
        drain_forward_handoffs()

    assert first == "DELIVERED"
    assert again == "SKIPPED"
    assert duplicate == "SKIPPED"
    assert len(packets) == 3
    assert "replay=DUPLICATE" in packets[1]
    assert "replay=DUPLICATE" in packets[2]
    assert all("executable=False" in item for item in packets)


def test_crash_before_inspect_leaves_checkpoint_untouched(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    candidate, digest = _classify(
        "AAPL exact buy",
        "Here's my exact buy in $AAPL. Buy $185.00. Stop-loss $180.00.",
        "provider-crash-b",
        "<crash-b@example.invalid>",
        aligned=True,
    )
    store = _store(tmp_path)

    def boom(_message: object, *, replay: bool = False) -> str | None:
        raise RuntimeError("crash-before-inspect")

    monkeypatch.setattr(
        "swingtrade.group4_email.research_delivery.inspect_acquired_if_enabled",
        boom,
    )
    _enable_poll(monkeypatch)
    try:
        with pytest.raises(RuntimeError, match="crash-before-inspect"):
            store.deliver(_acquired(candidate, digest, provider="providercrash"))
        rows, _purged, _removed = store.maintain()
    finally:
        disarm_forward_intake_poll()
        drain_forward_handoffs()

    assert rows == []
    assert drain_forward_handoffs() == ()


def test_crash_after_inspect_does_not_checkpoint(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    candidate, digest = _classify(
        "AAPL exact buy",
        "Here's my exact buy in $AAPL. Buy $185.00. Stop-loss $180.00.",
        "provider-crash-a",
        "<crash-a@example.invalid>",
        aligned=True,
    )
    store = _store(tmp_path)

    def fail_save(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("crash-after-inspect")

    monkeypatch.setattr(store, "_upsert", fail_save)
    _enable_poll(monkeypatch)
    try:
        with pytest.raises(RuntimeError, match="crash-after-inspect"):
            store.deliver(_acquired(candidate, digest, provider="providercrash"))
        packets = drain_forward_handoffs()
        rows, _purged, _removed = store.maintain()
    finally:
        disarm_forward_intake_poll()
        drain_forward_handoffs()

    assert len(packets) == 1
    assert "executable=False" in packets[0]
    assert rows == []


def test_incomplete_historical_conditional_conflict_and_unauth_when_enabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    incomplete, digest_i = _classify(
        "Watchlist",
        "Ticker: AAPL. No exact buy is given.",
        "provider-inc",
        "<inc@example.invalid>",
        aligned=True,
    )
    historical, digest_h = _classify(
        "Completed sell +36%",
        "I sold $AAPL today and booked +36%. The trade is closed.",
        "provider-hist",
        "<hist@example.invalid>",
        aligned=True,
    )
    conditional, digest_c = _classify(
        "Plan",
        "Here's my exact buy in $AAPL. Buy $185.00. Stop-loss $180.00. Good for Monday only.",
        "provider-cond",
        "<cond@example.invalid>",
        aligned=True,
    )
    conflict, digest_x = _classify(
        "Evening Note",
        "Primary ticker (MRNA). trade sheet (PDF). PYPL did not fill. Members-only preview.",
        "provider-mix",
        "<mix@example.invalid>",
        aligned=True,
    )
    unauth, digest_u = _classify(
        "AAPL exact buy",
        "Here's my exact buy in $AAPL. Buy $185.00. Stop-loss $180.00.",
        "provider-unauth",
        "<unauth@example.invalid>",
    )
    amended, digest_m = _classify(
        "Change",
        "Cancel the buy in $AAPL. Replace the buy at $190.00.",
        "provider-amd",
        "<amd@example.invalid>",
        aligned=True,
    )
    _enable_poll(monkeypatch)
    try:
        for item, digest in (
            (incomplete, digest_i),
            (historical, digest_h),
            (conditional, digest_c),
            (conflict, digest_x),
            (unauth, digest_u),
            (amended, digest_m),
        ):
            inspect_acquired_if_enabled(_acquired(item, digest))
        packets = drain_forward_handoffs()
    finally:
        disarm_forward_intake_poll()
        drain_forward_handoffs()

    assert len(packets) == 6
    assert "incomplete=True" in packets[0]
    assert "historical=True" in packets[1]
    assert "conditional=True" in packets[2]
    assert "authorized=False" in packets[3]
    assert "status=AAPL_CAMPAIGN" not in packets[3]
    assert "unauthenticated=True" in packets[4]
    assert "amended=True" in packets[5]
    assert all("executable=False" in item for item in packets)
    assert all("order_intent=NONE" in item for item in packets)


def _activation_doc(**overrides: object) -> dict[str, object]:
    document: dict[str, object] = {
        "decision": ACTIVATION_DECISION,
        "expires_at": 86_401,
        "integrated_commit": "a" * 40,
        "integrated_tree": "b" * 40,
        "not_before": 1,
        "revoked": False,
        "scope": ACTIVATION_SCOPE,
        "verifier": "bc-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
    }
    document.update(overrides)
    return document


def _activation_ok(document: object, **overrides: object) -> bool:
    payload: dict[str, object] = {
        "now": 100,
        "ancestor": True,
        "certified_ancestor": True,
        "tree": "b" * 40,
        "source_blob": "c" * 40,
        "recorded_blob": "c" * 40,
    }
    payload.update(overrides)
    return evaluate_inspection_activation(document, **payload)  # type: ignore[arg-type]


def _head_blob(path: str) -> str:
    return subprocess.check_output(
        ["git", "rev-parse", f"HEAD:{path}"],
        cwd=Path(__file__).resolve().parents[2],
        text=True,
    ).strip()


def test_default_activation_gate_is_disabled() -> None:
    assert production_forward_intake_enabled(True) is False
    assert production_forward_intake_enabled(enabled=True) is False
    assert forward_intake_poll_armed() is False


def test_isolated_activation_shape_is_true_only_in_fixtures() -> None:
    assert _activation_ok(_activation_doc()) is True
    assert production_forward_intake_enabled(True) is False


def test_missing_and_malformed_activation_fail_closed() -> None:
    assert _activation_ok(None) is False
    assert _activation_ok("not-json") is False
    extra = _activation_doc()
    extra["unexpected"] = "x"
    assert _activation_ok(extra) is False
    missing = _activation_doc()
    del missing["verifier"]
    assert _activation_ok(missing) is False


def test_forged_decision_and_scope_fail_closed() -> None:
    assert _activation_ok(_activation_doc(decision="OPERATOR_ACCEPTED")) is False
    assert _activation_ok(_activation_doc(decision="")) is False
    inert = "LANE3_STATSEDGE_INSPECTION_AUTHORIZATION_NOT_YET_EFFECTIVE"
    assert _activation_ok(_activation_doc(decision=inert)) is False
    assert _activation_ok(_activation_doc(scope="economic admission")) is False
    assert _activation_ok(_activation_doc(scope="LIVE")) is False


def test_working_tree_activation_copy_cannot_bypass_origin_main() -> None:
    root = Path(__file__).resolve().parents[2]
    name = "g" + "mail-statsedge-inspection-activation.json"
    raw = (root / "docs" / "connectivity" / name).read_text(encoding="utf-8")
    document = json.loads(raw)
    eligibility_blob = _head_blob("src/swingtrade/group4_email/signal_eligibility.py")
    assert document["decision"] == "OPERATOR_LANE3_STATSEDGE_INSPECTION_ACTIVATION_AUTHORIZED"
    assert document["verifier"] == "bc-b732869d-f252-42b2-9266-5c7954474135"
    assert document["integrated_commit"] == "70e20d191d0f0abe9a5ad12562fafc2aaee2b63a"
    assert document["integrated_tree"] == "ba43bac2403eae080eb2c6e720e96882b2f33e4c"
    assert document["scope"] == "same-run acquired-message inspection only"
    assert document["revoked"] is False
    assert document["not_before"] == 1_796_681_911
    assert document["expires_at"] == 1_804_457_911
    assert _activation_ok(document) is False
    assert (
        _activation_ok(
            document,
            now=1_797_000_000,
            ancestor=True,
            certified_ancestor=True,
            tree=document["integrated_tree"],
            source_blob=eligibility_blob,
            recorded_blob=eligibility_blob,
        )
        is True
    )
    assert (
        _activation_ok(
            document,
            now=1_797_000_000,
            ancestor=True,
            certified_ancestor=True,
            tree=document["integrated_tree"],
            source_blob=eligibility_blob,
            recorded_blob="d" * 40,
        )
        is False
    )
    assert production_forward_intake_enabled(True) is False


def test_fixture_enablement_rolls_back_without_mutating_research(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    candidate, digest = _classify(
        "AAPL exact buy",
        "Here's my exact buy in $AAPL. Buy $185.00. Stop-loss $180.00.",
        "provider-rollback",
        "<rollback@example.invalid>",
        aligned=True,
    )
    store = _store(tmp_path)
    before, _purged, _removed = store.maintain()
    _enable_poll(monkeypatch)
    try:
        enabled_packet = inspect_acquired_if_enabled(_acquired(candidate, digest))
        assert enabled_packet is not None
        assert "executable=False" in enabled_packet
        assert "order_intent=NONE" in enabled_packet
    finally:
        monkeypatch.undo()
        disarm_forward_intake_poll()
        drain_forward_handoffs()
    after, _purged_after, _removed_after = store.maintain()
    assert before == []
    assert after == []
    assert production_forward_intake_enabled(True) is False
    assert forward_intake_poll_armed() is False
    assert inspect_acquired_if_enabled(_acquired(candidate, digest)) is None
    assert PAPER_ORDERS_SENT == 0


def test_wrong_commit_tree_and_blob_fail_closed() -> None:
    assert _activation_ok(_activation_doc(), tree="d" * 40) is False
    assert _activation_ok(_activation_doc(), recorded_blob="d" * 40) is False
    assert _activation_ok(_activation_doc(), source_blob="not-a-sha") is False
    assert _activation_ok(_activation_doc(integrated_commit="zzzz")) is False
    assert _activation_ok(_activation_doc(), ancestor=False) is False
    assert _activation_ok(_activation_doc(), certified_ancestor=False) is False
    assert CERTIFIED_SOURCE_COMMIT == "1b6dffbd2dca90369c3db5b50ebd752ef4db869a"


def test_revocation_and_expiry_fail_closed() -> None:
    assert _activation_ok(_activation_doc(revoked=True)) is False
    assert _activation_ok(_activation_doc(revoked="false")) is False
    assert _activation_ok(_activation_doc(), now=86_401) is False
    assert _activation_ok(_activation_doc(), now=0) is False
    assert _activation_ok(_activation_doc(not_before=50, expires_at=60), now=40) is False
    assert _activation_ok(_activation_doc(not_before=1, expires_at=1), now=1) is False
    assert _activation_ok(_activation_doc(expires_at=1 + 367 * 24 * 60 * 60)) is False
    assert _activation_ok(_activation_doc(verifier="not-a-verifier")) is False


def test_environment_and_caller_flags_cannot_activate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("STATSEDGE_INSPECTION", "1")
    monkeypatch.setenv("FORWARD_INTAKE", "true")
    monkeypatch.setenv("production_forward_intake_enabled", "True")
    live = production_forward_intake_enabled()
    assert os.environ["STATSEDGE_INSPECTION"] == "1"
    assert production_forward_intake_enabled() is live
    assert production_forward_intake_enabled(True) is False
    assert production_forward_intake_enabled(enabled=True) is False
    assert production_forward_intake_enabled({"decision": ACTIVATION_DECISION}) is False


def test_recovery_cli_path_does_not_arm_inspection() -> None:
    assert production_forward_intake_enabled(True) is False
    assert forward_intake_poll_armed() is False
    arm_forward_intake_poll()
    try:
        assert forward_intake_poll_armed() is production_forward_intake_enabled()
    finally:
        disarm_forward_intake_poll()
    assert forward_intake_poll_armed() is False


def test_poll_context_clears_after_success_and_exception(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    candidate, digest = _classify(
        "AAPL exact buy",
        "Here's my exact buy in $AAPL. Buy $185.00. Stop-loss $180.00.",
        "provider-cleanup",
        "<cleanup@example.invalid>",
        aligned=True,
    )
    _enable_poll(monkeypatch)
    try:
        inspect_acquired_if_enabled(_acquired(candidate, digest))
        assert drain_forward_handoffs()
    finally:
        disarm_forward_intake_poll()
        drain_forward_handoffs()
    assert forward_intake_poll_armed() is False
    assert drain_forward_handoffs() == ()

    _enable_poll(monkeypatch)
    try:
        raise RuntimeError("poll-exception")
    except RuntimeError:
        disarm_forward_intake_poll()
        drain_forward_handoffs()
    assert forward_intake_poll_armed() is False


def test_inspection_does_not_mutate_research_or_submit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    candidate, digest = _classify(
        "AAPL exact buy",
        "Here's my exact buy in $AAPL. Buy $185.00. Stop-loss $180.00.",
        "provider-store",
        "<store@example.invalid>",
        aligned=True,
    )
    store = _store(tmp_path)
    before, _purged, _removed = store.maintain()
    _enable_poll(monkeypatch)
    try:
        inspect_acquired_if_enabled(_acquired(candidate, digest, provider="providerstore"))
        packets = drain_forward_handoffs()
        after, _purged_after, _removed_after = store.maintain()
    finally:
        disarm_forward_intake_poll()
        drain_forward_handoffs()

    assert before == []
    assert after == []
    assert packets
    assert "executable=False" in packets[0]
    assert "order_intent=NONE" in packets[0]
    assert "@" not in packets[0]
    assert "providerstore" not in packets[0]
    assert PAPER_ORDERS_SENT == 0


def test_certified_pilot_and_standing_json_blobs_unchanged() -> None:
    assert (
        _head_blob("src/swingtrade/group4_email/gmail_readonly_pilot.py")
        == "4a193800011f69a96f943a51f75b4627fe8a443a"
    )
    assert (
        _head_blob("docs/connectivity/gmail-standing-authorization.json")
        == "5010ea6d5269c234c2e83efc0e920c7a9e352321"
    )
