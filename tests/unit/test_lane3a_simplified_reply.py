"""Offline ADR-0024 simplified-reply engineering. Contract stays Proposed."""

from __future__ import annotations

import pytest

from swingtrade.lane3a.composer import compose_simplified_reply_template
from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.gate import (
    SIMPLIFIED_OPERATOR_REPLY_CONTRACT_ENABLED,
    disable_offline_test_workflow,
    enable_offline_simplified_reply,
    enable_offline_test_workflow,
)
from swingtrade.lane3a.production_path import (
    accept_authenticated_reply,
    classify_authenticated_message,
    intake_authenticated_instruction,
    send_bounded_request,
)
from swingtrade.lane3a.reply import parse_simplified_operator_reply
from tests.unit.lane3a_support import SENDER, context
from tests.unit.test_lane3a_production_path import AAPL_INCOMPLETE, _mime
from tests.unit.test_lane3a_uso_incomplete import FINGERPRINT, RECEIVED, SUBJECT, USO_PREVIEW


def setup_function() -> None:
    disable_offline_test_workflow()


def test_simplified_contract_stays_disabled_by_default() -> None:
    assert SIMPLIFIED_OPERATOR_REPLY_CONTRACT_ENABLED is False
    with pytest.raises(TradeCompletionRejected) as caught:
        parse_simplified_operator_reply(
            "DECISION=REJECT\n",
            from_header="Operator <operator@example.invalid>",
            authenticated_sender=SENDER,
            receiver_auth_ok=True,
            authorized_senders=frozenset({SENDER}),
            message_id="<simp@example.invalid>",
            request_id="req",
            source_instruction_id="idea",
            source_content_digest="a" * 64,
            completion_revision=1,
            symbol="AAPL",
            side="BUY",
            valid_until="2026-12-28T20:00:00+00:00",
            nonce="n" * 64,
            approval_token="t" * 64,
            campaign_id="LANE3A_OFFLINE_CAMPAIGN",
        )
    assert caught.value.code == "SIMPLIFIED_REPLY_CONTRACT_DISABLED"


def test_reject_only_body_needs_no_invented_economics() -> None:
    enable_offline_simplified_reply()
    parsed = parse_simplified_operator_reply(
        "DECISION=REJECT\n",
        from_header="Operator <operator@example.invalid>",
        authenticated_sender=SENDER,
        receiver_auth_ok=True,
        authorized_senders=frozenset({SENDER}),
        message_id="<simp-reject@example.invalid>",
        request_id="req",
        source_instruction_id="idea",
        source_content_digest="a" * 64,
        completion_revision=1,
        symbol="USO",
        side="BUY",
        valid_until="2026-12-28T20:00:00+00:00",
        nonce="n" * 64,
        approval_token="t" * 64,
        campaign_id="LANE3A_OFFLINE_CAMPAIGN",
    )
    assert parsed.decision == "REJECT"
    assert parsed.request_id == "req"
    disable_offline_test_workflow()


def test_missing_stop_and_target_can_be_supplied_without_technical_fields() -> None:
    enable_offline_test_workflow()
    enable_offline_simplified_reply()
    ctx = context()
    raw = _mime("AAPL incomplete", AAPL_INCOMPLETE, "<aapl-simp@example.invalid>")
    intake = intake_authenticated_instruction(
        raw,
        ctx,
        source_instruction_id="aapl_simp",
        source_fingerprint=FINGERPRINT,
        source_received_at=RECEIVED,
        sender="lane3a-sender@example.invalid",
    )
    assert intake.prepared is not None
    send_bounded_request(intake.prepared, ctx)
    template = compose_simplified_reply_template(intake.idea)
    assert "REQUEST_ID=" not in template
    assert "NONCE=" not in template
    assert "APPROVAL_TOKEN=" not in template
    result = accept_authenticated_reply(
        intake.prepared,
        ctx,
        raw_body="STOP_LOSS=9.00\nTARGET_1=12.00\nQUANTITY=1\nDECISION=APPROVE\n",
        from_header="Operator <operator@example.invalid>",
        authenticated_sender=SENDER,
        receiver_auth_ok=True,
        message_id="<simp-approve@example.invalid>",
        account_id="acct_offline",
    )
    assert result.decision == "APPROVE"
    assert result.instruction is not None
    assert result.handoff is not None
    assert result.handoff.broker_authorization is False
    disable_offline_test_workflow()


def test_simplified_binding_fails_closed_without_stored_authority() -> None:
    enable_offline_simplified_reply()
    with pytest.raises(TradeCompletionRejected) as caught:
        parse_simplified_operator_reply(
            "DECISION=REJECT\n",
            from_header="Operator <operator@example.invalid>",
            authenticated_sender=SENDER,
            receiver_auth_ok=True,
            authorized_senders=frozenset({SENDER}),
            message_id="<simp-unbound@example.invalid>",
            request_id="",
            source_instruction_id="idea",
            source_content_digest="a" * 64,
            completion_revision=1,
            symbol="USO",
            side="BUY",
            valid_until="2026-12-28T20:00:00+00:00",
            nonce="",
            approval_token="",
            campaign_id="",
        )
    assert caught.value.code == "REQUEST_BINDING_UNAVAILABLE"
    disable_offline_test_workflow()


def test_uso_simplified_template_requests_only_missing_economics() -> None:
    raw = _mime(SUBJECT, USO_PREVIEW, "<uso-template@example.invalid>")
    _, idea = classify_authenticated_message(
        raw,
        source_instruction_id="uso_template",
        source_fingerprint=FINGERPRINT,
        source_received_at=RECEIVED,
    )
    template = compose_simplified_reply_template(idea)
    assert "ENTRY_LIMIT=[required]" in template
    assert "STOP_LOSS=[required]" in template
    assert "TARGET_1=[required]" in template
    assert "QUANTITY=[required]" in template
    assert "REQUEST_ID=" not in template
