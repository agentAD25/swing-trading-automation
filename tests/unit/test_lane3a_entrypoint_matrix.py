"""Ordinary Lane 3A entrypoint matrix. Recovery scripts are not used."""

from __future__ import annotations

from email.message import EmailMessage

import pytest

from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.gate import (
    TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED,
    disable_offline_test_workflow,
    enable_offline_test_workflow,
)
from swingtrade.lane3a.gmail_api import MockGmailApiPort, ProviderMessage
from swingtrade.lane3a.gmail_grant import DISCOVERY_QUERY, CapabilityGrant, SourceIdentity
from swingtrade.lane3a.gmail_intake import GmailReplyIntake, ReplyCheckpoint
from swingtrade.lane3a.production_path import (
    accept_authenticated_reply,
    intake_authenticated_instruction,
    production_feature_gate_closed,
    send_bounded_request,
)
from swingtrade.lane3a.reply_fields import extract_template_field
from tests.unit.lane3a_support import SENDER, approval_body, context
from tests.unit.test_lane3a_production_path import AAPL_INCOMPLETE, COMPLETE_AAPL, _mime
from tests.unit.test_lane3a_uso_incomplete import FINGERPRINT, RECEIVED, SUBJECT, USO_PREVIEW

SOURCE = SourceIdentity("commit-matrix", "tree-matrix")
OUTGOING = "out-matrix"
EXPECTED = f"<{OUTGOING}@lane3a.invalid>"
DIGEST = "c" * 64
NONCE = "n" * 64
TOKEN = "t" * 64
VALID = "2027-01-02T06:18:51+00:00"


def setup_function() -> None:
    disable_offline_test_workflow()


def _fields(**overrides: str) -> dict[str, str]:
    payload = {
        "REQUEST_ID": "apr-matrix",
        "SOURCE_INSTRUCTION_ID": "lane3a_commissioning_test",
        "SOURCE_CONTENT_DIGEST": DIGEST,
        "COMPLETION_REVISION": "1",
        "SYMBOL": "COMMISSIONINGTEST",
        "SIDE": "BUY",
        "ENTRY_LIMIT": "10.00",
        "STOP_LOSS": "9.00",
        "TARGET_1": "12.00",
        "QUANTITY": "1",
        "VALID_UNTIL": VALID,
        "DECISION": "REJECT",
        "NONCE": NONCE,
        "APPROVAL_TOKEN": TOKEN,
        "CAMPAIGN_ID": "LANE3A_COMMISSIONING",
    }
    payload.update(overrides)
    return payload


def _nine_line() -> str:
    fields = _fields()
    return (
        "\n".join(
            [
                f"REQUEST_ID={fields['REQUEST_ID']}",
                f"SOURCE_INSTRUCTION_ID={fields['SOURCE_INSTRUCTION_ID']}",
                f"SOURCE_CONTENT_DIGEST={fields['SOURCE_CONTENT_DIGEST']}",
                (
                    f"COMPLETION_REVISION={fields['COMPLETION_REVISION']} "
                    f"SYMBOL={fields['SYMBOL']} SIDE={fields['SIDE']} "
                    f"ENTRY_LIMIT={fields['ENTRY_LIMIT']}"
                ),
                (
                    f"STOP_LOSS={fields['STOP_LOSS']} TARGET_1={fields['TARGET_1']} "
                    f"QUANTITY={fields['QUANTITY']}"
                ),
                f"VALID_UNTIL={fields['VALID_UNTIL']} DECISION={fields['DECISION']}",
                f"NONCE={fields['NONCE']}",
                f"APPROVAL_TOKEN={fields['APPROVAL_TOKEN']}",
                f"CAMPAIGN_ID={fields['CAMPAIGN_ID']}",
            ]
        )
        + "\n"
    )


def _reply_mime(body: str, *, multipart: bool = True, sender: str = SENDER) -> bytes:
    message = EmailMessage()
    message["From"] = f"Operator <{sender}>"
    message["To"] = "Intake <intake@example.invalid>"
    message["Subject"] = "Re: TRADE APPROVAL REQUIRED"
    message["Message-ID"] = "<reply-matrix@mail.gmail.invalid>"
    message["In-Reply-To"] = EXPECTED
    message["References"] = EXPECTED
    message.set_content(body)
    if multipart:
        message.add_alternative("<p>html alternative</p>", subtype="html")
    return message.as_bytes()


def _intake(port: MockGmailApiPort) -> GmailReplyIntake:
    enable_offline_test_workflow()
    grant = CapabilityGrant(
        capability="GMAIL_REPLY_INTAKE",
        scope="https://www.googleapis.com/auth/gmail.readonly",
        selector=DISCOVERY_QUERY,
        custody_target="swing-trading/lane3a/gmail/dev/refresh-token",
        authorized_commit=SOURCE.commit,
        authorized_tree=SOURCE.tree,
        campaign_id="LANE3A_COMMISSIONING",
        expires_at=2_000_000_000,
        revoked=False,
        budget_limit=2,
    )
    return GmailReplyIntake(
        port=port,
        grant=grant,
        source=SOURCE,
        campaign_id="LANE3A_COMMISSIONING",
        authorized_senders=frozenset({SENDER, "intake@example.invalid"}),
        now=1_700_000_000,
        checkpoint=ReplyCheckpoint(),
        delivered_rfc_message_id=EXPECTED,
    )


def test_a_complete_instruction_bypasses_supplemental_path() -> None:
    ctx = context()
    raw = _mime("AAPL exact buy", COMPLETE_AAPL, "<aapl-complete-matrix@example.invalid>")
    result = intake_authenticated_instruction(
        raw,
        ctx,
        source_instruction_id="aapl_complete_matrix",
        source_fingerprint=FINGERPRINT,
        source_received_at=RECEIVED,
        sender="lane3a-sender@example.invalid",
    )
    assert result.primary_lane3_bypass is True
    assert result.prepared is None


def test_b_incomplete_uso_preview_creates_one_request() -> None:
    ctx = context()
    raw = _mime(SUBJECT, USO_PREVIEW, "<uso-matrix@example.invalid>")
    first = intake_authenticated_instruction(
        raw,
        ctx,
        source_instruction_id="uso_matrix",
        source_fingerprint=FINGERPRINT,
        source_received_at=RECEIVED,
        sender="lane3a-sender@example.invalid",
    )
    second = intake_authenticated_instruction(
        raw,
        ctx,
        source_instruction_id="uso_matrix",
        source_fingerprint=FINGERPRINT,
        source_received_at=RECEIVED,
        sender="lane3a-sender@example.invalid",
    )
    assert first.prepared is not None
    assert second.prepared is not None
    assert first.prepared.record.request_id == second.prepared.record.request_id
    assert "SYMBOL=USO" in first.prepared.email.body
    assert "136.02" not in first.prepared.email.body


def test_c_and_d_ordinary_intake_accepts_nine_line_and_single_line() -> None:
    for body in (_nine_line(), " ".join(f"{k}={v}" for k, v in _fields().items()) + "\n"):
        port = MockGmailApiPort()
        port.mailbox["prov-1"] = ProviderMessage(
            "prov-1", "thread-1", ("INBOX",), _reply_mime(body)
        )
        intake = _intake(port)
        replies = intake.fetch(OUTGOING, "apr-matrix")
        assert len(replies) == 1
        assert intake.last_classifications["prov-1"] == "ELIGIBLE_REPLY"


def test_e_multipart_quoted_history_keeps_authored_reject() -> None:
    body = _nine_line() + "\nOn Friday wrote:\n> DECISION=APPROVE\n"
    port = MockGmailApiPort()
    port.mailbox["prov-q"] = ProviderMessage("prov-q", "thread-q", ("INBOX",), _reply_mime(body))
    replies = _intake(port).fetch(OUTGOING, "apr-matrix")
    assert len(replies) == 1


def test_f_altered_token_fails_closed_on_ordinary_path() -> None:
    ctx = context()
    raw = _mime("AAPL incomplete", AAPL_INCOMPLETE, "<aapl-token-matrix@example.invalid>")
    intake = intake_authenticated_instruction(
        raw,
        ctx,
        source_instruction_id="aapl_token_matrix",
        source_fingerprint=FINGERPRINT,
        source_received_at=RECEIVED,
        sender="lane3a-sender@example.invalid",
    )
    assert intake.prepared is not None
    send_bounded_request(intake.prepared, ctx)
    with pytest.raises(TradeCompletionRejected) as caught:
        accept_authenticated_reply(
            intake.prepared,
            ctx,
            raw_body=approval_body(
                intake.prepared,
                APPROVAL_TOKEN="0" * 64,
                SOURCE_CONTENT_DIGEST=intake.idea.source_content_digest,
                SOURCE_INSTRUCTION_ID=intake.idea.source_instruction_id,
                SYMBOL=intake.idea.instrument.value or "AAPL",
                SIDE=intake.idea.side.value or "BUY",
                ENTRY_LIMIT=intake.idea.entry.value or "10.00",
            ),
            from_header="Operator <operator@example.invalid>",
            authenticated_sender=SENDER,
            receiver_auth_ok=True,
            message_id="<altered@example.invalid>",
            account_id="acct_offline",
        )
    assert caught.value.code == "APPROVAL_TOKEN_INVALID"


def test_g_h_duplicate_and_restart_boundaries() -> None:
    port = MockGmailApiPort()
    port.mailbox["prov-1"] = ProviderMessage(
        "prov-1", "thread-1", ("INBOX",), _reply_mime(_nine_line())
    )
    intake = _intake(port)
    first = intake.fetch(OUTGOING, "apr-matrix")
    assert len(first) == 1
    second = intake.fetch(OUTGOING, "apr-matrix")
    assert second == ()
    restarted = _intake(port)
    restarted.checkpoint = intake.checkpoint
    replay = restarted.reprocess_seen(OUTGOING, "apr-matrix")
    assert replay == ()
    assert "prov-1" in restarted.checkpoint.consumed_reply_ids


def test_i_unknown_send_is_not_retried() -> None:
    ctx = context()
    raw = _mime("AAPL incomplete", AAPL_INCOMPLETE, "<aapl-unknown-matrix@example.invalid>")
    intake = intake_authenticated_instruction(
        raw,
        ctx,
        source_instruction_id="aapl_unknown_matrix",
        source_fingerprint=FINGERPRINT,
        source_received_at=RECEIVED,
        sender="lane3a-sender@example.invalid",
    )
    assert intake.prepared is not None
    ctx.transport.unknown_next = True
    outcome, _ = send_bounded_request(intake.prepared, ctx)
    assert outcome == "UNKNOWN"
    with pytest.raises(TradeCompletionRejected) as caught:
        send_bounded_request(intake.prepared, ctx)
    assert caught.value.code == "SEND_UNKNOWN_REQUIRES_RECONCILIATION"


def test_j_competing_replies_fail_closed() -> None:
    port = MockGmailApiPort()
    port.mailbox["prov-a"] = ProviderMessage(
        "prov-a", "thread-a", ("INBOX",), _reply_mime(_nine_line())
    )
    port.mailbox["prov-b"] = ProviderMessage(
        "prov-b", "thread-b", ("INBOX",), _reply_mime(_nine_line())
    )
    with pytest.raises(TradeCompletionRejected) as caught:
        _intake(port).fetch(OUTGOING, "apr-matrix")
    assert caught.value.code == "PARALLEL_REPLY_CONFLICT"


def test_k_missing_admission_publishes_no_broker_identity() -> None:
    ctx = context()
    raw = _mime("AAPL incomplete", AAPL_INCOMPLETE, "<aapl-admit-matrix@example.invalid>")
    intake = intake_authenticated_instruction(
        raw,
        ctx,
        source_instruction_id="aapl_admit_matrix",
        source_fingerprint=FINGERPRINT,
        source_received_at=RECEIVED,
        sender="lane3a-sender@example.invalid",
    )
    assert intake.prepared is not None
    send_bounded_request(intake.prepared, ctx)
    result = accept_authenticated_reply(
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
        message_id="<admit@example.invalid>",
        account_id="acct_offline",
    )
    assert result.handoff is not None
    assert result.handoff.durable_admission_id == ""
    assert result.handoff.broker_authorization is False


def test_l_reject_records_no_handoff() -> None:
    ctx = context()
    raw = _mime(SUBJECT, USO_PREVIEW, "<uso-reject-matrix@example.invalid>")
    intake = intake_authenticated_instruction(
        raw,
        ctx,
        source_instruction_id="uso_reject_matrix",
        source_fingerprint=FINGERPRINT,
        source_received_at=RECEIVED,
        sender="lane3a-sender@example.invalid",
    )
    assert intake.prepared is not None
    send_bounded_request(intake.prepared, ctx)
    result = accept_authenticated_reply(
        intake.prepared,
        ctx,
        raw_body=approval_body(
            intake.prepared,
            SYMBOL="USO",
            SIDE="BUY",
            DECISION="REJECT",
            SOURCE_CONTENT_DIGEST=intake.idea.source_content_digest,
            SOURCE_INSTRUCTION_ID=intake.idea.source_instruction_id,
        ),
        from_header="Operator <operator@example.invalid>",
        authenticated_sender=SENDER,
        receiver_auth_ok=True,
        message_id="<reject-matrix@example.invalid>",
        account_id="acct_offline",
    )
    assert result.decision == "REJECT"
    assert result.handoff is None


def test_n_and_o_feature_gate_and_ordinary_parser_need_no_recovery_scripts() -> None:
    assert TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED is False
    assert production_feature_gate_closed() is True
    template = (
        "REQUEST_ID=apr-matrix NONCE=" + NONCE + " APPROVAL_TOKEN=" + TOKEN + "\n"
    )
    assert extract_template_field(template, "NONCE") == NONCE
    assert extract_template_field(template, "APPROVAL_TOKEN") == TOKEN


def test_p_commissioning_approve_is_denied_after_reject_acceptance() -> None:
    from swingtrade.lane3a.commissioning_closeout import refuse_commissioning_approve

    with pytest.raises(TradeCompletionRejected) as caught:
        refuse_commissioning_approve("APPROVE")
    assert caught.value.code == "COMMISSIONING_APPROVE_DENIED"


def test_incomplete_idea_does_not_block_later_complete_instruction() -> None:
    ctx = context()
    incomplete = intake_authenticated_instruction(
        _mime(SUBJECT, USO_PREVIEW, "<uso-then-complete@example.invalid>"),
        ctx,
        source_instruction_id="uso_then_complete",
        source_fingerprint=FINGERPRINT,
        source_received_at=RECEIVED,
        sender="lane3a-sender@example.invalid",
    )
    complete = intake_authenticated_instruction(
        _mime("AAPL exact buy", COMPLETE_AAPL, "<aapl-after-uso@example.invalid>"),
        ctx,
        source_instruction_id="aapl_after_uso",
        source_fingerprint=FINGERPRINT,
        source_received_at=RECEIVED,
        sender="lane3a-sender@example.invalid",
    )
    assert incomplete.prepared is not None
    assert complete.primary_lane3_bypass is True
