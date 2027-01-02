"""Offline production-path acceptance. Mock transport only. No Gmail."""

from __future__ import annotations

from email.message import EmailMessage

import pytest

from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.gate import (
    TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED,
    disable_offline_test_workflow,
)
from swingtrade.lane3a.production_path import (
    accept_authenticated_reply,
    intake_authenticated_instruction,
    production_feature_gate_closed,
    send_bounded_request,
)
from swingtrade.lane3a.types import IdeaClassification
from tests.unit.lane3a_support import SENDER, approval_body, context
from tests.unit.test_lane3a_uso_incomplete import AUTH, FINGERPRINT, RECEIVED, SUBJECT, USO_PREVIEW

AAPL_INCOMPLETE = (
    "Here's my exact buy in $AAPL. Buy $10.00.\n"
    "Stop and target are withheld pending member details.\n"
)
COMPLETE_AAPL = (
    "Here's my exact buy in $AAPL. Buy $10.00. Stop-loss $9.00. Target $12.00.\n"
)


def setup_function() -> None:
    disable_offline_test_workflow()


def _mime(subject: str, body: str, message_id: str) -> bytes:
    message = EmailMessage()
    message["Message-ID"] = message_id
    message["From"] = "Desk <research@statsedge.example>"
    message["Subject"] = subject
    message["Authentication-Results"] = AUTH
    message.set_content(body)
    return message.as_bytes()


def test_feature_gate_stays_closed_until_offline_override() -> None:
    assert TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED is False
    assert production_feature_gate_closed() is True
    raw = _mime(SUBJECT, USO_PREVIEW, "<uso-gate@example.invalid>")
    ctx = context()
    disable_offline_test_workflow()
    with pytest.raises(TradeCompletionRejected) as caught:
        intake_authenticated_instruction(
            raw,
            ctx,
            source_instruction_id="uso_gate",
            source_fingerprint=FINGERPRINT,
            source_received_at=RECEIVED,
            sender="lane3a-sender@example.invalid",
        )
    assert caught.value.code == "TRADE_COMPLETION_EMAIL_WORKFLOW_DISABLED"


def test_uso_incomplete_produces_one_request_and_duplicate_poll_reuses_it() -> None:
    ctx = context()
    raw = _mime(SUBJECT, USO_PREVIEW, "<uso-path@example.invalid>")
    first = intake_authenticated_instruction(
        raw,
        ctx,
        source_instruction_id="uso_path",
        source_fingerprint=FINGERPRINT,
        source_received_at=RECEIVED,
        sender="lane3a-sender@example.invalid",
    )
    assert first.primary_lane3_bypass is False
    assert first.prepared is not None
    assert first.mime is not None
    assert "SOURCE_INSTRUCTION_ID=uso_path" in first.prepared.email.body
    assert "MISSING_FIELDS=" in first.prepared.email.body
    assert "SYMBOL=USO" in first.prepared.email.body
    assert b"quoted-printable" in first.mime or b"SOURCE_INSTRUCTION_ID" in first.mime
    second = intake_authenticated_instruction(
        raw,
        ctx,
        source_instruction_id="uso_path",
        source_fingerprint=FINGERPRINT,
        source_received_at=RECEIVED,
        sender="lane3a-sender@example.invalid",
    )
    assert second.prepared is not None
    assert second.prepared.record.request_id == first.prepared.record.request_id
    outcome, _ = send_bounded_request(first.prepared, ctx)
    assert outcome == "SENT"
    again, _ = send_bounded_request(first.prepared, ctx)
    assert again == "SENT"


def test_complete_instruction_does_not_create_supplemental_request() -> None:
    ctx = context()
    raw = _mime("AAPL exact buy", COMPLETE_AAPL, "<aapl-bypass@example.invalid>")
    result = intake_authenticated_instruction(
        raw,
        ctx,
        source_instruction_id="aapl_bypass",
        source_fingerprint=FINGERPRINT,
        source_received_at=RECEIVED,
        sender="lane3a-sender@example.invalid",
    )
    assert result.primary_lane3_bypass is True
    assert result.prepared is None
    assert result.idea.classification == IdeaClassification.COMPLETE_INSTRUCTION_CANDIDATE.value


def test_valid_approve_publishes_handoff_without_broker_authorization() -> None:
    ctx = context()
    raw = _mime("AAPL incomplete", AAPL_INCOMPLETE, "<aapl-approve@example.invalid>")
    intake = intake_authenticated_instruction(
        raw,
        ctx,
        source_instruction_id="aapl_approve",
        source_fingerprint=FINGERPRINT,
        source_received_at=RECEIVED,
        sender="lane3a-sender@example.invalid",
    )
    assert intake.prepared is not None
    send_bounded_request(intake.prepared, ctx)
    body = approval_body(
        intake.prepared,
        SYMBOL=intake.idea.instrument.value or "AAPL",
        SIDE=intake.idea.side.value or "BUY",
        ENTRY_LIMIT=intake.idea.entry.value or "10.00",
        SOURCE_CONTENT_DIGEST=intake.idea.source_content_digest,
        SOURCE_INSTRUCTION_ID=intake.idea.source_instruction_id,
        VALID_UNTIL="2026-12-28T20:00:00+00:00",
    )
    result = accept_authenticated_reply(
        intake.prepared,
        ctx,
        raw_body=body,
        from_header="Operator <operator@example.invalid>",
        authenticated_sender=SENDER,
        receiver_auth_ok=True,
        message_id="<approve@example.invalid>",
        account_id="acct_offline",
    )
    assert result.decision == "APPROVE"
    assert result.instruction is not None
    assert result.handoff is not None
    assert result.handoff.broker_authorization is False
    assert result.handoff.live_denied is True
    assert result.executable is False
    assert result.broker_authorization is False
    assert result.instruction.instruction_status == "APPROVED_NOT_EXECUTABLE"
    assert result.handoff.durable_admission_id == ""
    assert result.handoff.broker_idempotency_identity == ""
    assert result.handoff.lane2a_structure_valid is False
    assert "DURABLE_ADMISSION_REQUIRED" in result.handoff.lane2a_refusal


def test_valid_reject_produces_no_executable_instruction() -> None:
    ctx = context()
    raw = _mime(SUBJECT, USO_PREVIEW, "<uso-reject@example.invalid>")
    intake = intake_authenticated_instruction(
        raw,
        ctx,
        source_instruction_id="uso_reject",
        source_fingerprint=FINGERPRINT,
        source_received_at=RECEIVED,
        sender="lane3a-sender@example.invalid",
    )
    assert intake.prepared is not None
    send_bounded_request(intake.prepared, ctx)
    body = approval_body(
        intake.prepared,
        SYMBOL="USO",
        SIDE="BUY",
        DECISION="REJECT",
        SOURCE_CONTENT_DIGEST=intake.idea.source_content_digest,
        SOURCE_INSTRUCTION_ID=intake.idea.source_instruction_id,
        VALID_UNTIL="2026-12-28T20:00:00+00:00",
    )
    result = accept_authenticated_reply(
        intake.prepared,
        ctx,
        raw_body=body,
        from_header="Operator <operator@example.invalid>",
        authenticated_sender=SENDER,
        receiver_auth_ok=True,
        message_id="<reject@example.invalid>",
        account_id="acct_offline",
    )
    assert result.decision == "REJECT"
    assert result.instruction is None
    assert result.handoff is None
    assert result.executable is False


def test_missing_fields_expired_forged_and_unknown_send_fail_closed() -> None:
    ctx = context()
    raw = _mime("AAPL incomplete", AAPL_INCOMPLETE, "<aapl-deny@example.invalid>")
    intake = intake_authenticated_instruction(
        raw,
        ctx,
        source_instruction_id="aapl_deny",
        source_fingerprint=FINGERPRINT,
        source_received_at=RECEIVED,
        sender="lane3a-sender@example.invalid",
    )
    assert intake.prepared is not None
    send_bounded_request(intake.prepared, ctx)
    missing = approval_body(
        intake.prepared,
        QUANTITY="",
        SOURCE_CONTENT_DIGEST=intake.idea.source_content_digest,
        SOURCE_INSTRUCTION_ID=intake.idea.source_instruction_id,
        SYMBOL=intake.idea.instrument.value or "AAPL",
        SIDE=intake.idea.side.value or "BUY",
        ENTRY_LIMIT=intake.idea.entry.value or "10.00",
    )
    with pytest.raises(TradeCompletionRejected) as missing_caught:
        accept_authenticated_reply(
            intake.prepared,
            ctx,
            raw_body=missing,
            from_header="Operator <operator@example.invalid>",
            authenticated_sender=SENDER,
            receiver_auth_ok=True,
            message_id="<missing@example.invalid>",
            account_id="acct_offline",
        )
    assert missing_caught.value.code == "MISSING_REQUIRED_FIELDS"

    ctx.now = ctx.expires_at
    with pytest.raises(TradeCompletionRejected) as expired:
        accept_authenticated_reply(
            intake.prepared,
            ctx,
            raw_body=approval_body(
                intake.prepared,
                SOURCE_CONTENT_DIGEST=intake.idea.source_content_digest,
                SOURCE_INSTRUCTION_ID=intake.idea.source_instruction_id,
                SYMBOL=intake.idea.instrument.value or "AAPL",
                SIDE=intake.idea.side.value or "BUY",
                ENTRY_LIMIT=intake.idea.entry.value or "10.00",
            ),
            from_header="Operator <operator@example.invalid>",
            authenticated_sender=SENDER,
            receiver_auth_ok=True,
            message_id="<expired@example.invalid>",
            account_id="acct_offline",
        )
    assert expired.value.code == "APPROVAL_EXPIRED"

    ctx_unknown = context()
    unknown_intake = intake_authenticated_instruction(
        raw,
        ctx_unknown,
        source_instruction_id="aapl_unknown",
        source_fingerprint=FINGERPRINT,
        source_received_at=RECEIVED,
        sender="lane3a-sender@example.invalid",
    )
    assert unknown_intake.prepared is not None
    ctx_unknown.transport.unknown_next = True
    outcome, _ = send_bounded_request(unknown_intake.prepared, ctx_unknown)
    assert outcome == "UNKNOWN"
    with pytest.raises(TradeCompletionRejected) as frozen:
        send_bounded_request(unknown_intake.prepared, ctx_unknown)
    assert frozen.value.code == "SEND_UNKNOWN_REQUIRES_RECONCILIATION"

    ctx_forged = context()
    forged_intake = intake_authenticated_instruction(
        raw,
        ctx_forged,
        source_instruction_id="aapl_forged",
        source_fingerprint=FINGERPRINT,
        source_received_at=RECEIVED,
        sender="lane3a-sender@example.invalid",
    )
    assert forged_intake.prepared is not None
    send_bounded_request(forged_intake.prepared, ctx_forged)
    with pytest.raises(TradeCompletionRejected) as forged_caught:
        accept_authenticated_reply(
            forged_intake.prepared,
            ctx_forged,
            raw_body=approval_body(
                forged_intake.prepared,
                APPROVAL_TOKEN="0" * 64,
                SOURCE_CONTENT_DIGEST=forged_intake.idea.source_content_digest,
                SOURCE_INSTRUCTION_ID=forged_intake.idea.source_instruction_id,
                SYMBOL=forged_intake.idea.instrument.value or "AAPL",
                SIDE=forged_intake.idea.side.value or "BUY",
                ENTRY_LIMIT=forged_intake.idea.entry.value or "10.00",
            ),
            from_header="Operator <operator@example.invalid>",
            authenticated_sender=SENDER,
            receiver_auth_ok=True,
            message_id="<forged@example.invalid>",
            account_id="acct_offline",
        )
    assert forged_caught.value.code == "APPROVAL_TOKEN_INVALID"


def test_quoted_replay_wrong_campaign_and_source_overwrite_are_denied() -> None:
    ctx = context()
    raw = _mime("AAPL incomplete", AAPL_INCOMPLETE, "<aapl-adv@example.invalid>")
    intake = intake_authenticated_instruction(
        raw,
        ctx,
        source_instruction_id="aapl_adv",
        source_fingerprint=FINGERPRINT,
        source_received_at=RECEIVED,
        sender="lane3a-sender@example.invalid",
    )
    assert intake.prepared is not None
    send_bounded_request(intake.prepared, ctx)
    quoted = "> " + approval_body(
        intake.prepared,
        SOURCE_CONTENT_DIGEST=intake.idea.source_content_digest,
        SOURCE_INSTRUCTION_ID=intake.idea.source_instruction_id,
        SYMBOL=intake.idea.instrument.value or "AAPL",
        SIDE=intake.idea.side.value or "BUY",
        ENTRY_LIMIT=intake.idea.entry.value or "10.00",
    ).replace("\n", "\n> ")
    with pytest.raises(TradeCompletionRejected) as quoted_caught:
        accept_authenticated_reply(
            intake.prepared,
            ctx,
            raw_body=quoted,
            from_header="Operator <operator@example.invalid>",
            authenticated_sender=SENDER,
            receiver_auth_ok=True,
            message_id="<quoted@example.invalid>",
            account_id="acct_offline",
        )
    assert quoted_caught.value.code in {
        "QUOTED_APPROVAL_IGNORED",
        "AMBIGUOUS_REPLY_BOUNDARY",
    }

    ctx_campaign = context()
    campaign_intake = intake_authenticated_instruction(
        raw,
        ctx_campaign,
        source_instruction_id="aapl_campaign",
        source_fingerprint=FINGERPRINT,
        source_received_at=RECEIVED,
        sender="lane3a-sender@example.invalid",
    )
    assert campaign_intake.prepared is not None
    send_bounded_request(campaign_intake.prepared, ctx_campaign)
    with pytest.raises(TradeCompletionRejected) as campaign_caught:
        accept_authenticated_reply(
            campaign_intake.prepared,
            ctx_campaign,
            raw_body=approval_body(
                campaign_intake.prepared,
                CAMPAIGN_ID="WRONG_CAMPAIGN",
                SOURCE_CONTENT_DIGEST=campaign_intake.idea.source_content_digest,
                SOURCE_INSTRUCTION_ID=campaign_intake.idea.source_instruction_id,
                SYMBOL=campaign_intake.idea.instrument.value or "AAPL",
                SIDE=campaign_intake.idea.side.value or "BUY",
                ENTRY_LIMIT=campaign_intake.idea.entry.value or "10.00",
            ),
            from_header="Operator <operator@example.invalid>",
            authenticated_sender=SENDER,
            receiver_auth_ok=True,
            message_id="<campaign@example.invalid>",
            account_id="acct_offline",
        )
    assert campaign_caught.value.code == "STALE_CAMPAIGN"

    ctx_overwrite = context()
    overwrite_intake = intake_authenticated_instruction(
        raw,
        ctx_overwrite,
        source_instruction_id="aapl_overwrite",
        source_fingerprint=FINGERPRINT,
        source_received_at=RECEIVED,
        sender="lane3a-sender@example.invalid",
    )
    assert overwrite_intake.prepared is not None
    send_bounded_request(overwrite_intake.prepared, ctx_overwrite)
    with pytest.raises(TradeCompletionRejected) as overwrite_caught:
        accept_authenticated_reply(
            overwrite_intake.prepared,
            ctx_overwrite,
            raw_body=approval_body(
                overwrite_intake.prepared,
                SOURCE_CONTENT_DIGEST=overwrite_intake.idea.source_content_digest,
                SOURCE_INSTRUCTION_ID=overwrite_intake.idea.source_instruction_id,
                SYMBOL=overwrite_intake.idea.instrument.value or "AAPL",
                SIDE=overwrite_intake.idea.side.value or "BUY",
                ENTRY_LIMIT="11.00",
            ),
            from_header="Operator <operator@example.invalid>",
            authenticated_sender=SENDER,
            receiver_auth_ok=True,
            message_id="<overwrite@example.invalid>",
            account_id="acct_offline",
        )
    assert overwrite_caught.value.code == "SOURCE_VALUE_OVERWRITE_DENIED"

    ctx_replay = context()
    replay_intake = intake_authenticated_instruction(
        raw,
        ctx_replay,
        source_instruction_id="aapl_replay",
        source_fingerprint=FINGERPRINT,
        source_received_at=RECEIVED,
        sender="lane3a-sender@example.invalid",
    )
    assert replay_intake.prepared is not None
    send_bounded_request(replay_intake.prepared, ctx_replay)
    body = approval_body(
        replay_intake.prepared,
        SOURCE_CONTENT_DIGEST=replay_intake.idea.source_content_digest,
        SOURCE_INSTRUCTION_ID=replay_intake.idea.source_instruction_id,
        SYMBOL=replay_intake.idea.instrument.value or "AAPL",
        SIDE=replay_intake.idea.side.value or "BUY",
        ENTRY_LIMIT=replay_intake.idea.entry.value or "10.00",
        VALID_UNTIL="2026-12-28T20:00:00+00:00",
    )
    first = accept_authenticated_reply(
        replay_intake.prepared,
        ctx_replay,
        raw_body=body,
        from_header="Operator <operator@example.invalid>",
        authenticated_sender=SENDER,
        receiver_auth_ok=True,
        message_id="<replay@example.invalid>",
        account_id="acct_offline",
    )
    assert first.decision == "APPROVE"
    replay = accept_authenticated_reply(
        replay_intake.prepared,
        ctx_replay,
        raw_body=body,
        from_header="Operator <operator@example.invalid>",
        authenticated_sender=SENDER,
        receiver_auth_ok=True,
        message_id="<replay@example.invalid>",
        account_id="acct_offline",
    )
    assert replay.instruction is None
