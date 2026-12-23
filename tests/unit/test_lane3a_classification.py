"""Incomplete-idea classification. Existing eligibility is not weakened."""

from __future__ import annotations

import pytest

from swingtrade.group4_email.signal_candidate import SignalCandidate
from swingtrade.lane3a.classification import (
    classify_trade_idea,
    merge_operator_value,
    observation_from_candidate,
)
from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.gate import (
    TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED,
    disable_offline_test_workflow,
    workflow_enabled,
)
from swingtrade.lane3a.types import FieldProvenance, IdeaClassification
from tests.unit.lane3a_support import DIGEST, FINGERPRINT, RECEIVED, observation


def test_feature_gate_defaults_closed() -> None:
    disable_offline_test_workflow()
    assert TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED is False
    assert workflow_enabled() is False


def test_missing_stop_only() -> None:
    idea = classify_trade_idea(
        observation(
            stop_text="",
            target_text="$12",
            quantity_text="1",
            order_type_text="LIMIT",
            time_in_force_text="DAY",
            valid_until_text="2026-12-23T20:00:00+00:00",
        )
    )
    assert idea.classification == IdeaClassification.TRADE_IDEA_NEEDS_COMPLETION.value
    assert idea.missing_fields == ("stop_loss_price",)
    assert idea.executable is False
    assert idea.stop.provenance is FieldProvenance.UNRESOLVED
    assert idea.entry.provenance is FieldProvenance.STATSEDGE_SOURCE


def test_missing_target_only() -> None:
    idea = classify_trade_idea(
        observation(
            stop_text="$9",
            target_text="",
            quantity_text="1",
            order_type_text="LIMIT",
            time_in_force_text="DAY",
            valid_until_text="2026-12-23T20:00:00+00:00",
        )
    )
    assert "take_profit_targets" in idea.missing_fields
    assert idea.classification == IdeaClassification.TRADE_IDEA_NEEDS_COMPLETION.value


def test_missing_entry() -> None:
    idea = classify_trade_idea(observation(entry_text=""))
    assert "entry_limit_price" in idea.missing_fields


def test_missing_multiple_fields() -> None:
    idea = classify_trade_idea(observation())
    assert idea.classification == IdeaClassification.TRADE_IDEA_NEEDS_COMPLETION.value
    assert "stop_loss_price" in idea.missing_fields
    assert "quantity" in idea.missing_fields


def test_missing_conditional_expiry() -> None:
    idea = classify_trade_idea(
        observation(
            stop_text="$9",
            target_text="$12",
            quantity_text="1",
            order_type_text="LIMIT",
            time_in_force_text="DAY",
            valid_until_text="",
        )
    )
    assert "entry_valid_until" in idea.missing_fields


def test_multiple_instruments_are_ambiguous() -> None:
    idea = classify_trade_idea(observation(mentioned_symbols=("AAPL", "MSFT")))
    assert idea.classification == IdeaClassification.REJECTED_AMBIGUOUS.value
    assert "MULTIPLE_INSTRUMENTS" in idea.conflicts


def test_conflicting_prices_are_ambiguous() -> None:
    idea = classify_trade_idea(observation(conflicting_prices=True))
    assert idea.classification == IdeaClassification.REJECTED_AMBIGUOUS.value


def test_commentary_is_not_a_trade() -> None:
    idea = classify_trade_idea(observation(category="MARKET_COMMENTARY"))
    assert idea.classification == IdeaClassification.NOT_A_TRADE.value


def test_historical_and_expired_are_stale() -> None:
    historical = classify_trade_idea(observation(historical=True))
    expired = classify_trade_idea(observation(expired=True, current=False))
    assert historical.classification == IdeaClassification.REJECTED_STALE.value
    assert expired.classification == IdeaClassification.REJECTED_STALE.value


def test_amendment_and_cancellation_are_rejected() -> None:
    idea = classify_trade_idea(observation(amendment=True))
    assert idea.classification == IdeaClassification.REJECTED_AMENDMENT_OR_CANCEL.value


def test_duplicate_provider_message() -> None:
    idea = classify_trade_idea(observation(duplicate=True))
    assert idea.classification == IdeaClassification.DUPLICATE_PROVIDER_MESSAGE.value


def test_quoted_forwarded_does_not_become_executable() -> None:
    idea = classify_trade_idea(observation(quoted_or_forwarded=True))
    assert idea.executable is False
    assert idea.classification == IdeaClassification.REJECTED_MALFORMED.value
    assert "QUOTED_OR_FORWARDED_CONTENT" in idea.reasons


def test_malformed_and_unauthenticated_fail_closed() -> None:
    malformed = classify_trade_idea(observation(malformed=True))
    unauth = classify_trade_idea(observation(authenticated=False))
    assert malformed.classification == IdeaClassification.REJECTED_MALFORMED.value
    assert unauth.classification == IdeaClassification.REJECTED_UNAUTHENTICATED.value


def test_source_value_is_not_overwritten() -> None:
    source = classify_trade_idea(observation()).entry
    kept = merge_operator_value(source, "10", field="entry_limit_price")
    assert kept.provenance is FieldProvenance.STATSEDGE_SOURCE
    with pytest.raises(TradeCompletionRejected) as caught:
        merge_operator_value(source, "11", field="entry_limit_price")
    assert caught.value.code == "SOURCE_VALUE_OVERWRITE_DENIED"


def test_candidate_adapter_reuses_existing_parser_fields() -> None:
    candidate = SignalCandidate(
        category="NEW_ENTRY_CANDIDATE",
        relevant=True,
        completeness="INCOMPLETE",
        evidence_basis="FULL_VISIBLE_TEXT",
        rfc_recognized=True,
        source_authentication="AUTHENTICATED_ALIGNMENT",
        symbol="AAPL",
        asset_class="EQUITY",
        direction="LONG",
        entry_text="$10",
        stop_text="",
        target_text="",
        timing_text="",
        missing_fields=("stop",),
        candidate_id="cand_01",
        trade_horizon="CURRENT",
        content_role="RECOMMENDATION",
        mime_bytes=10,
        visible_text_bytes=10,
        omitted=False,
        omit_reason="",
        supporting_spans=(),
        receipt_id="r1",
        timing_resolution="ABSENT",
        ambiguity="",
        mentioned_symbols=("AAPL",),
        trade_instrument="AAPL",
    )
    observed = observation_from_candidate(
        candidate,
        source_instruction_id="cand_01",
        source_content_digest=DIGEST,
        source_fingerprint=FINGERPRINT,
        source_received_at=RECEIVED,
    )
    idea = classify_trade_idea(observed)
    assert idea.classification == IdeaClassification.TRADE_IDEA_NEEDS_COMPLETION.value
    assert idea.side.value == "BUY"
