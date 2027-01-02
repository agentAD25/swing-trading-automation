"""Field-boundary, MIME, and fail-closed reply extraction matrix."""

from __future__ import annotations

from email import policy
from email.message import EmailMessage
from email.parser import BytesParser

import pytest

from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.gate import disable_offline_test_workflow, enable_offline_test_workflow
from swingtrade.lane3a.gmail_api import MockGmailApiPort, ProviderMessage
from swingtrade.lane3a.gmail_grant import DISCOVERY_QUERY, CapabilityGrant, SourceIdentity
from swingtrade.lane3a.gmail_intake import GmailReplyIntake, ReplyCheckpoint
from swingtrade.lane3a.gmail_mime import extract_text_body
from swingtrade.lane3a.reply import parse_operator_reply, verify_reply_binding
from swingtrade.lane3a.reply_fields import extract_reply_fields

SOURCE = SourceIdentity("commit-boundary", "tree-boundary")
SENDER = "sender@example.invalid"
RECIPIENT = "recipient@example.invalid"
OUTGOING = "out-boundary"
REQUEST = "apr-boundary"
EXPECTED = f"<{OUTGOING}@lane3a.invalid>"
DIGEST = "c" * 64
NONCE = "n" * 64
TOKEN = "t" * 64
VALID = "2027-01-02T06:18:51+00:00"
CAMPAIGN = "LANE3A_COMMISSIONING"


def setup_function() -> None:
    enable_offline_test_workflow()


def teardown_function() -> None:
    disable_offline_test_workflow()


def _fields(**overrides: str) -> dict[str, str]:
    payload = {
        "REQUEST_ID": REQUEST,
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
        "CAMPAIGN_ID": CAMPAIGN,
    }
    payload.update(overrides)
    return payload


def _canonical(**overrides: str) -> str:
    fields = _fields(**overrides)
    return "\n".join(f"{key}={value}" for key, value in fields.items()) + "\n"


def _nine_line(**overrides: str) -> str:
    fields = _fields(**overrides)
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


def _single_line(**overrides: str) -> str:
    fields = _fields(**overrides)
    return " ".join(f"{key}={value}" for key, value in fields.items()) + "\n"


def _parse(body: str, *, sender: str = RECIPIENT) -> object:
    return parse_operator_reply(
        body,
        from_header=f"Operator <{sender}>",
        authenticated_sender=sender,
        receiver_auth_ok=True,
        authorized_senders=frozenset({SENDER, RECIPIENT}),
        message_id="<reply-boundary@mail.gmail.invalid>",
    )


def _mime(
    body: str,
    *,
    multipart: bool = False,
    cte: str | None = None,
    flowed: bool = False,
    sender: str = RECIPIENT,
    in_reply_to: str = EXPECTED,
) -> bytes:
    message = EmailMessage()
    message["From"] = f"Operator <{sender}>"
    message["To"] = f"Intake <{SENDER}>"
    message["Subject"] = "Re: TRADE APPROVAL REQUIRED"
    message["Message-ID"] = "<reply-boundary@mail.gmail.invalid>"
    message["In-Reply-To"] = in_reply_to
    message["References"] = in_reply_to
    if cte:
        message.set_content(body, cte=cte)
    else:
        message.set_content(body)
    if flowed:
        message.set_param("format", "flowed")
    if multipart:
        message.add_alternative("<p>html alternative</p>", subtype="html")
    return message.as_bytes()


def _grant() -> CapabilityGrant:
    return CapabilityGrant(
        capability="GMAIL_REPLY_INTAKE",
        scope="https://www.googleapis.com/auth/gmail.readonly",
        selector=DISCOVERY_QUERY,
        custody_target="swing-trading/lane3a/gmail/dev/refresh-token",
        authorized_commit=SOURCE.commit,
        authorized_tree=SOURCE.tree,
        campaign_id=CAMPAIGN,
        expires_at=2_000_000_000,
        revoked=False,
        budget_limit=2,
    )


def _intake(port: MockGmailApiPort, checkpoint: ReplyCheckpoint | None = None) -> GmailReplyIntake:
    return GmailReplyIntake(
        port=port,
        grant=_grant(),
        source=SOURCE,
        campaign_id=CAMPAIGN,
        authorized_senders=frozenset({SENDER, RECIPIENT}),
        now=1_700_000_000,
        checkpoint=checkpoint or ReplyCheckpoint(),
        delivered_rfc_message_id=EXPECTED,
    )


def test_canonical_fifteen_line_response() -> None:
    parsed = _parse(_canonical())
    assert parsed.decision == "REJECT"
    assert parsed.symbol == "COMMISSIONINGTEST"
    assert parsed.stop_loss == "9.00"
    assert parsed.completion_revision == 1
    assert parsed.valid_until == VALID


def test_nine_line_failure_reconstruction_now_parses() -> None:
    body = _nine_line()
    assert len([line for line in body.splitlines() if line.strip()]) == 9
    parsed = _parse(body)
    assert parsed.symbol == "COMMISSIONINGTEST"
    assert parsed.side == "BUY"
    assert parsed.entry_limit == "10.00"
    assert parsed.stop_loss == "9.00"
    assert parsed.targets == ("12.00",)
    assert parsed.quantity == "1"
    assert parsed.decision == "REJECT"
    assert parsed.completion_revision == 1
    assert parsed.valid_until == VALID
    verify_reply_binding(
        parsed,
        request_id=REQUEST,
        source_instruction_id="lane3a_commissioning_test",
        source_content_digest=DIGEST,
        completion_revision=1,
        nonce=NONCE,
        expected_token=TOKEN,
        campaign_id=CAMPAIGN,
        expires_at=2_000_000_000,
        now=1_700_000_000,
        expected_symbol="COMMISSIONINGTEST",
        expected_side="BUY",
    )


def test_all_fields_on_one_unambiguous_line() -> None:
    parsed = _parse(_single_line())
    assert parsed.decision == "REJECT"
    assert parsed.quantity == "1"
    assert parsed.approval_token == TOKEN


def test_mixed_physical_boundaries_and_tabs() -> None:
    body = (
        f"REQUEST_ID={REQUEST}\tSOURCE_INSTRUCTION_ID=lane3a_commissioning_test\n"
        f"SOURCE_CONTENT_DIGEST={DIGEST} COMPLETION_REVISION=1\n"
        "SYMBOL=COMMISSIONINGTEST SIDE=BUY\n"
        "ENTRY_LIMIT=10.00 STOP_LOSS=9.00 TARGET_1=12.00 QUANTITY=1\n"
        f"VALID_UNTIL={VALID}\nDECISION=REJECT\n"
        f"NONCE={NONCE} APPROVAL_TOKEN={TOKEN}\n"
        f"CAMPAIGN_ID={CAMPAIGN}\n"
    )
    parsed = _parse(body)
    assert parsed.nonce == NONCE
    assert parsed.campaign_id == CAMPAIGN


def test_windows_clipboard_crlf() -> None:
    parsed = _parse(_canonical().replace("\n", "\r\n"))
    assert parsed.decision == "REJECT"
    parsed_nine = _parse(_nine_line().replace("\n", "\r\n"))
    assert parsed_nine.stop_loss == "9.00"


def test_gmail_plain_multipart_qp_base64_and_flowed() -> None:
    bodies = [
        _mime(_canonical(), multipart=False),
        _mime(_nine_line(), multipart=True),
        _mime(_nine_line(), multipart=True, cte="quoted-printable"),
        _mime(_single_line(), multipart=False, cte="base64"),
        _mime(
            _canonical().replace("COMPLETION_REVISION=1\n", "COMPLETION_REVISION=1 \n"),
            multipart=False,
            flowed=True,
        ),
    ]
    for raw in bodies:
        parsed_mime = BytesParser(policy=policy.default).parsebytes(raw)
        text = extract_text_body(parsed_mime)
        parsed = _parse(text)
        assert parsed.decision == "REJECT"
        assert parsed.stop_loss == "9.00"


def test_authored_reply_followed_by_quoted_history() -> None:
    body = _nine_line() + "\nOn Friday someone wrote:\n> DECISION=APPROVE\n> SYMBOL=OTHER\n"
    parsed = _parse(body)
    assert parsed.decision == "REJECT"
    assert parsed.symbol == "COMMISSIONINGTEST"


def test_intake_accepts_nine_line_multipart_reject() -> None:
    port = MockGmailApiPort()
    port.deliver(
        ProviderMessage("in-nine", "thread-1", ("INBOX",), _mime(_nine_line(), multipart=True))
    )
    replies = _intake(port).fetch(OUTGOING, REQUEST)
    assert len(replies) == 1
    parsed = _parse(replies[0].body)
    assert parsed.decision == "REJECT"


def test_corrected_reply_after_malformed_and_restart_boundaries() -> None:
    port = MockGmailApiPort()
    port.deliver(
        ProviderMessage(
            "in-bad",
            "thread-1",
            ("INBOX",),
            _mime(_canonical(NONCE="<copy from email>"), multipart=True),
        )
    )
    intake = _intake(port)
    with pytest.raises(TradeCompletionRejected) as error:
        intake.fetch(OUTGOING, REQUEST)
    assert error.value.code == "PLACEHOLDER_VALUES"
    port.deliver(
        ProviderMessage("in-good", "thread-1", ("INBOX",), _mime(_nine_line(), multipart=True))
    )
    checkpoint = ReplyCheckpoint(
        seen_provider_ids=set(intake.checkpoint.seen_provider_ids),
        consumed_reply_ids=set(intake.checkpoint.consumed_reply_ids),
        gets_used=intake.checkpoint.gets_used,
        lists_used=intake.checkpoint.lists_used,
        ignored_classifications=dict(intake.checkpoint.ignored_classifications),
        delivered_rfc_message_id=EXPECTED,
    )
    restarted = _intake(port, checkpoint)
    replies = restarted.fetch(OUTGOING, REQUEST)
    assert len(replies) == 1
    consumed = ReplyCheckpoint(
        seen_provider_ids=set(restarted.checkpoint.seen_provider_ids),
        consumed_reply_ids=set(restarted.checkpoint.consumed_reply_ids),
        gets_used=restarted.checkpoint.gets_used,
        lists_used=restarted.checkpoint.lists_used,
        ignored_classifications=dict(restarted.checkpoint.ignored_classifications),
        delivered_rfc_message_id=EXPECTED,
    )
    after = _intake(port, consumed)
    assert "in-good" in after.checkpoint.consumed_reply_ids
    assert "in-bad" not in after.checkpoint.consumed_reply_ids
    assert after.checkpoint.consumed_reply_ids == restarted.checkpoint.consumed_reply_ids


def test_quoted_commissioning_alone_is_rejected() -> None:
    quoted = "> " + _canonical().replace("\n", "\n> ")
    with pytest.raises(TradeCompletionRejected) as error:
        _parse(quoted)
    assert error.value.code == "QUOTED_APPROVAL_IGNORED"


def test_quoted_approve_does_not_override_authored_reject() -> None:
    body = _canonical() + "\n> DECISION=APPROVE\n"
    parsed = _parse(body)
    assert parsed.decision == "REJECT"


def test_quoted_reject_does_not_override_authored_approve() -> None:
    body = _canonical(DECISION="APPROVE") + "\n> DECISION=REJECT\n"
    parsed = _parse(body)
    assert parsed.decision == "APPROVE"


def test_duplicate_decision_rejected() -> None:
    body = _canonical() + "DECISION=APPROVE\n"
    with pytest.raises(TradeCompletionRejected) as error:
        _parse(body)
    assert error.value.code == "CONTRADICTORY_INSTRUCTIONS"


def test_embedded_field_inside_prose_is_rejected() -> None:
    body = _canonical() + "please set SYMBOL=MSFT\n"
    with pytest.raises(TradeCompletionRejected) as error:
        _parse(body)
    assert error.value.code == "AMBIGUOUS_FIELD_BOUNDARY"


def test_conflicting_entry_prices_rejected() -> None:
    body = _canonical() + "ENTRY_LIMIT=11.00\n"
    with pytest.raises(TradeCompletionRejected) as error:
        _parse(body)
    assert error.value.code == "CONTRADICTORY_INSTRUCTIONS"


def test_missing_source_wrong_campaign_nonce_token_sender_expiry() -> None:
    parsed = _parse(_canonical())
    with pytest.raises(TradeCompletionRejected) as missing:
        verify_reply_binding(
            parsed,
            request_id=REQUEST,
            source_instruction_id="other-source",
            source_content_digest=DIGEST,
            completion_revision=1,
            nonce=NONCE,
            expected_token=TOKEN,
            campaign_id=CAMPAIGN,
            expires_at=2_000_000_000,
            now=1_700_000_000,
            expected_symbol="COMMISSIONINGTEST",
            expected_side="BUY",
        )
    assert missing.value.code == "SOURCE_IDENTITY_MISMATCH"
    with pytest.raises(TradeCompletionRejected) as campaign:
        verify_reply_binding(
            parsed,
            request_id=REQUEST,
            source_instruction_id="lane3a_commissioning_test",
            source_content_digest=DIGEST,
            completion_revision=1,
            nonce=NONCE,
            expected_token=TOKEN,
            campaign_id="OTHER",
            expires_at=2_000_000_000,
            now=1_700_000_000,
            expected_symbol="COMMISSIONINGTEST",
            expected_side="BUY",
        )
    assert campaign.value.code == "STALE_CAMPAIGN"
    with pytest.raises(TradeCompletionRejected) as nonce:
        verify_reply_binding(
            parsed,
            request_id=REQUEST,
            source_instruction_id="lane3a_commissioning_test",
            source_content_digest=DIGEST,
            completion_revision=1,
            nonce="altered-nonce",
            expected_token=TOKEN,
            campaign_id=CAMPAIGN,
            expires_at=2_000_000_000,
            now=1_700_000_000,
            expected_symbol="COMMISSIONINGTEST",
            expected_side="BUY",
        )
    assert nonce.value.code == "NONCE_MISMATCH"
    with pytest.raises(TradeCompletionRejected) as token:
        verify_reply_binding(
            parsed,
            request_id=REQUEST,
            source_instruction_id="lane3a_commissioning_test",
            source_content_digest=DIGEST,
            completion_revision=1,
            nonce=NONCE,
            expected_token="altered-token",
            campaign_id=CAMPAIGN,
            expires_at=2_000_000_000,
            now=1_700_000_000,
            expected_symbol="COMMISSIONINGTEST",
            expected_side="BUY",
        )
    assert token.value.code == "APPROVAL_TOKEN_INVALID"
    with pytest.raises(TradeCompletionRejected) as sender:
        parse_operator_reply(
            _canonical(),
            from_header="Other <other@example.invalid>",
            authenticated_sender="other@example.invalid",
            receiver_auth_ok=True,
            authorized_senders=frozenset({SENDER, RECIPIENT}),
            message_id="<wrong@mail.gmail.invalid>",
        )
    assert sender.value.code == "SENDER_SPOOFED"
    with pytest.raises(TradeCompletionRejected) as expired:
        verify_reply_binding(
            parsed,
            request_id=REQUEST,
            source_instruction_id="lane3a_commissioning_test",
            source_content_digest=DIGEST,
            completion_revision=1,
            nonce=NONCE,
            expected_token=TOKEN,
            campaign_id=CAMPAIGN,
            expires_at=1_700_000_000,
            now=1_700_000_000,
            expected_symbol="COMMISSIONINGTEST",
            expected_side="BUY",
        )
    assert expired.value.code == "APPROVAL_EXPIRED"


def test_altered_digest_truncated_token_invalid_numeric_and_naive_time() -> None:
    with pytest.raises(TradeCompletionRejected) as digest:
        _parse(_canonical(SOURCE_CONTENT_DIGEST="deadbeef"))
    assert digest.value.code == "CHANGED_SOURCE_DIGEST"
    with pytest.raises(TradeCompletionRejected) as numeric:
        _parse(_canonical(ENTRY_LIMIT="10.00.1"))
    assert numeric.value.code == "DECIMAL_REJECTED"
    with pytest.raises(TradeCompletionRejected) as naive:
        _parse(_canonical(VALID_UNTIL="2027-01-02T06:18:51"))
    assert naive.value.code == "NAIVE_TIMESTAMP_REJECTED"
    parsed = _parse(_canonical(APPROVAL_TOKEN="short"))
    with pytest.raises(TradeCompletionRejected) as truncated:
        verify_reply_binding(
            parsed,
            request_id=REQUEST,
            source_instruction_id="lane3a_commissioning_test",
            source_content_digest=DIGEST,
            completion_revision=1,
            nonce=NONCE,
            expected_token=TOKEN,
            campaign_id=CAMPAIGN,
            expires_at=2_000_000_000,
            now=1_700_000_000,
            expected_symbol="COMMISSIONINGTEST",
            expected_side="BUY",
        )
    assert truncated.value.code == "APPROVAL_TOKEN_INVALID"


def test_unknown_economic_field_and_unsupported_condition() -> None:
    with pytest.raises(TradeCompletionRejected) as unknown:
        _parse(_canonical() + "LIMIT_PRICE=10.00\n")
    assert unknown.value.code == "MALFORMED_REPLY"
    with pytest.raises(TradeCompletionRejected) as condition:
        _parse(_canonical() + "CONDITION=PRICE_GOES_UP\n")
    assert condition.value.code in {
        "UNAPPROVED_CONDITIONAL_EXIT",
        "CONDITION_REQUIRED",
        "MALFORMED_REPLY",
    }


def test_historical_replay_duplicate_and_competing_responses() -> None:
    port = MockGmailApiPort()
    raw = _mime(_nine_line(), multipart=True)
    port.deliver(ProviderMessage("in-1", "thread-1", ("INBOX",), raw))
    intake = _intake(port)
    first = intake.fetch(OUTGOING, REQUEST)
    assert len(first) == 1
    replay = intake.fetch(OUTGOING, REQUEST)
    assert replay == ()
    port.deliver(
        ProviderMessage(
            "in-2",
            "thread-1",
            ("INBOX",),
            _mime(_canonical(), multipart=True),
        )
    )
    competing = _intake(port)
    with pytest.raises(TradeCompletionRejected) as error:
        competing.fetch(OUTGOING, REQUEST)
    assert error.value.code == "PARALLEL_REPLY_CONFLICT"


def test_legacy_split_would_contaminate_stop_loss() -> None:
    line = "STOP_LOSS=9.00 TARGET_1=12.00 QUANTITY=1"
    key, value = line.split("=", 1)
    assert key == "STOP_LOSS"
    assert value == "9.00 TARGET_1=12.00 QUANTITY=1"
    fields = extract_reply_fields(line, allow_prose=True)
    assert fields["STOP_LOSS"] == "9.00"
    assert fields["TARGET_1"] == "12.00"
    assert fields["QUANTITY"] == "1"
