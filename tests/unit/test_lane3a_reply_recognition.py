"""Real Gmail reply recognition, MIME, budget, and recovery fixtures."""

from __future__ import annotations

from email import policy
from email.message import EmailMessage
from email.parser import BytesParser

import pytest

from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.gate import (
    disable_offline_test_workflow,
    enable_offline_simplified_reply,
    enable_offline_test_workflow,
)
from swingtrade.lane3a.gmail_api import MockGmailApiPort, ProviderMessage
from swingtrade.lane3a.gmail_grant import DISCOVERY_QUERY, CapabilityGrant, SourceIdentity
from swingtrade.lane3a.gmail_intake import GmailReplyIntake, ReplyCheckpoint
from swingtrade.lane3a.gmail_mime import extract_text_body
from swingtrade.lane3a.reply import parse_operator_reply, parse_simplified_operator_reply

SOURCE = SourceIdentity("commit-reply", "tree-reply")
SENDER = "sender@example.invalid"
RECIPIENT = "recipient@example.invalid"
OUTGOING = "out-reply"
REQUEST = "apr-reply"
EXPECTED = f"<{OUTGOING}@lane3a.invalid>"
REWRITTEN = "<CAFErewritten@mail.gmail.invalid>"


def setup_function() -> None:
    enable_offline_test_workflow()


def teardown_function() -> None:
    disable_offline_test_workflow()


def _grant() -> CapabilityGrant:
    return CapabilityGrant(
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


def _body(**overrides: str) -> str:
    fields = {
        "REQUEST_ID": REQUEST,
        "SOURCE_INSTRUCTION_ID": "lane3a_commissioning_test",
        "SOURCE_CONTENT_DIGEST": "c" * 64,
        "COMPLETION_REVISION": "1",
        "CAMPAIGN_ID": "LANE3A_COMMISSIONING",
        "SYMBOL": "COMMISSIONINGTEST",
        "SIDE": "BUY",
        "ENTRY_LIMIT": "1.00",
        "STOP_LOSS": "0.50",
        "TARGET_1": "2.00",
        "QUANTITY": "1",
        "VALID_UNTIL": "2027-01-02T06:18:51+00:00",
        "DECISION": "REJECT",
        "NONCE": "nonce-reply",
        "APPROVAL_TOKEN": "token-reply",
    }
    fields.update(overrides)
    return "\n".join(f"{key}={value}" for key, value in fields.items()) + "\n"


def _reply(
    *,
    in_reply_to: str,
    body: str,
    multipart: bool = False,
    quoted: bool = False,
    sender: str = RECIPIENT,
) -> bytes:
    message = EmailMessage()
    message["From"] = f"Operator <{sender}>"
    message["To"] = f"Intake <{SENDER}>"
    message["Subject"] = "Re: TRADE APPROVAL REQUIRED — COMMISSIONING TEST — apr-reply"
    message["Message-ID"] = "<reply-1@mail.gmail.invalid>"
    message["In-Reply-To"] = in_reply_to
    message["References"] = in_reply_to
    text = body + ("\n> REQUEST_ID=quoted\n" if quoted else "")
    if multipart:
        message.set_content(text)
        message.add_alternative("<p>html alternative</p>", subtype="html")
    else:
        message.set_content(text)
    return message.as_bytes()


def _intake(port: MockGmailApiPort, checkpoint: ReplyCheckpoint | None = None) -> GmailReplyIntake:
    return GmailReplyIntake(
        port=port,
        grant=_grant(),
        source=SOURCE,
        campaign_id="LANE3A_COMMISSIONING",
        authorized_senders=frozenset({SENDER, RECIPIENT}),
        now=1_700_000_000,
        checkpoint=checkpoint or ReplyCheckpoint(),
        delivered_rfc_message_id=REWRITTEN,
    )


def test_correct_commissioning_reject_plain_and_multipart() -> None:
    for multipart in (False, True):
        port = MockGmailApiPort()
        raw = _reply(in_reply_to=EXPECTED, body=_body(), multipart=multipart)
        port.deliver(ProviderMessage("in-1", "thread-1", ("INBOX",), raw))
        replies = _intake(port).fetch(OUTGOING, REQUEST)
        assert len(replies) == 1
        parsed = parse_operator_reply(
            replies[0].body,
            from_header=replies[0].from_header,
            authenticated_sender=RECIPIENT,
            receiver_auth_ok=True,
            authorized_senders=frozenset({SENDER, RECIPIENT}),
            message_id=replies[0].message_id,
        )
        assert parsed.decision == "REJECT"


def test_rewritten_rfc_identity_correlates_with_delivered_id() -> None:
    port = MockGmailApiPort()
    port.deliver(
        ProviderMessage(
            "in-1",
            "thread-1",
            ("INBOX",),
            _reply(in_reply_to=REWRITTEN, body=_body(), multipart=True),
        )
    )
    intake = _intake(port)
    replies = intake.fetch(OUTGOING, REQUEST)
    assert len(replies) == 1
    assert intake.last_classifications["in-1"] == "ELIGIBLE_REPLY"


def test_placeholder_reply_is_rejected_and_not_consumed() -> None:
    port = MockGmailApiPort()
    port.deliver(
        ProviderMessage(
            "in-1",
            "thread-1",
            ("INBOX",),
            _reply(
                in_reply_to=EXPECTED,
                body=_body(
                    SOURCE_CONTENT_DIGEST="<copy from email>",
                    NONCE="<copy from email>",
                    APPROVAL_TOKEN="<copy from email>",
                ),
            ),
        )
    )
    intake = _intake(port)
    with pytest.raises(TradeCompletionRejected) as error:
        intake.fetch(OUTGOING, REQUEST)
    assert error.value.code == "PLACEHOLDER_VALUES"
    assert "in-1" not in intake.checkpoint.consumed_reply_ids


def test_corrected_second_reply_is_accepted_after_placeholder() -> None:
    port = MockGmailApiPort()
    port.deliver(
        ProviderMessage(
            "in-1",
            "thread-1",
            ("INBOX",),
            _reply(in_reply_to=EXPECTED, body=_body(NONCE="<copy from email>")),
        )
    )
    intake = _intake(port)
    with pytest.raises(TradeCompletionRejected):
        intake.fetch(OUTGOING, REQUEST)
    port.deliver(
        ProviderMessage(
            "in-2",
            "thread-1",
            ("INBOX",),
            _reply(in_reply_to=EXPECTED, body=_body()),
        )
    )
    replies = intake.fetch(OUTGOING, REQUEST)
    assert len(replies) == 1
    assert "in-2" in intake.checkpoint.consumed_reply_ids


def test_original_sent_message_is_ignored_and_classified() -> None:
    original = EmailMessage()
    original["From"] = SENDER
    original["To"] = RECIPIENT
    original["Subject"] = "TRADE APPROVAL REQUIRED — COMMISSIONING TEST — apr-reply"
    original["Message-ID"] = EXPECTED
    original["X-Lane3A-Request-ID"] = REQUEST
    original.set_content("REQUEST_ID=apr-reply\n")
    port = MockGmailApiPort()
    port.deliver(ProviderMessage("sent-1", "thread-1", ("SENT",), original.as_bytes()))
    intake = _intake(port)
    replies = intake.fetch(OUTGOING, REQUEST)
    assert replies == ()
    assert intake.last_classifications["sent-1"] == "ORIGINAL_OUTBOUND_IGNORED"


def test_quoted_original_content_is_ignored_when_unquoted_fields_present() -> None:
    port = MockGmailApiPort()
    port.deliver(
        ProviderMessage(
            "in-1",
            "thread-1",
            ("INBOX",),
            _reply(in_reply_to=EXPECTED, body=_body(), quoted=True),
        )
    )
    replies = _intake(port).fetch(OUTGOING, REQUEST)
    assert len(replies) == 1
    assert "REQUEST_ID=quoted" not in replies[0].body.split(">")[0]


def test_bottom_posted_unquoted_fields_are_accepted() -> None:
    port = MockGmailApiPort()
    body = "On Friday someone wrote:\n> REQUEST_ID=quoted\n" + _body()
    port.deliver(
        ProviderMessage(
            "in-bottom",
            "thread-1",
            ("INBOX",),
            _reply(in_reply_to=REWRITTEN, body=body, multipart=True),
        )
    )
    replies = _intake(port).fetch(OUTGOING, REQUEST)
    assert len(replies) == 1


def test_quoted_only_approval_is_rejected() -> None:
    port = MockGmailApiPort()
    quoted = "> " + _body().replace("\n", "\n> ")
    port.deliver(
        ProviderMessage(
            "in-1",
            "thread-1",
            ("INBOX",),
            _reply(in_reply_to=EXPECTED, body=quoted),
        )
    )
    with pytest.raises(TradeCompletionRejected) as error:
        _intake(port).fetch(OUTGOING, REQUEST)
    assert error.value.code == "QUOTED_APPROVAL_IGNORED"


def test_duplicate_retrieval_does_not_require_new_acceptance() -> None:
    port = MockGmailApiPort()
    port.deliver(
        ProviderMessage("in-1", "thread-1", ("INBOX",), _reply(in_reply_to=EXPECTED, body=_body()))
    )
    intake = _intake(port)
    first = intake.fetch(OUTGOING, REQUEST)
    second = intake.fetch(OUTGOING, REQUEST)
    assert len(first) == 1
    assert second == ()
    assert intake.last_classifications["in-1"] == "DUPLICATE_REPLY"


def test_exhausted_list_budget_fails_closed() -> None:
    port = MockGmailApiPort()
    checkpoint = ReplyCheckpoint(lists_used=2)
    with pytest.raises(TradeCompletionRejected) as error:
        _intake(port, checkpoint).fetch(OUTGOING, REQUEST)
    assert error.value.code == "BUDGET_EXHAUSTED"


def test_exhausted_get_budget_fails_closed() -> None:
    port = MockGmailApiPort()
    port.deliver(
        ProviderMessage("in-1", "thread-1", ("INBOX",), _reply(in_reply_to=EXPECTED, body=_body()))
    )
    checkpoint = ReplyCheckpoint(gets_used=5)
    with pytest.raises(TradeCompletionRejected) as error:
        _intake(port, checkpoint).fetch(OUTGOING, REQUEST)
    assert error.value.code == "BUDGET_EXHAUSTED"


def test_reprocess_seen_recovers_ignored_reply_without_list() -> None:
    port = MockGmailApiPort()
    port.deliver(
        ProviderMessage(
            "in-1",
            "thread-1",
            ("INBOX",),
            _reply(in_reply_to=REWRITTEN, body=_body(), multipart=True),
        )
    )
    checkpoint = ReplyCheckpoint(
        seen_provider_ids={"in-1"},
        gets_used=1,
        lists_used=2,
        ignored_classifications={"in-1": "WRONG_RFC_CORRELATION"},
        delivered_rfc_message_id=REWRITTEN,
    )
    intake = _intake(port, checkpoint)
    replies = intake.reprocess_seen(OUTGOING, REQUEST)
    assert len(replies) == 1
    assert port.list_calls == 0
    assert "in-1" in intake.checkpoint.consumed_reply_ids


def test_restart_after_rejection_preserves_seen_unconsumed() -> None:
    checkpoint = ReplyCheckpoint(
        seen_provider_ids={"in-1"},
        ignored_classifications={"in-1": "WRONG_RFC_CORRELATION"},
        gets_used=1,
        lists_used=2,
    )
    assert "in-1" not in checkpoint.consumed_reply_ids
    assert checkpoint.ignored_classifications["in-1"] == "WRONG_RFC_CORRELATION"


def test_extract_text_body_handles_gmail_mime_variants() -> None:
    plain = EmailMessage()
    plain.set_content(_body())
    parsed = BytesParser(policy=policy.default).parsebytes(plain.as_bytes())
    assert "DECISION=REJECT" in extract_text_body(parsed)

    qp = EmailMessage()
    qp.set_content(_body(), cte="quoted-printable")
    parsed_qp = BytesParser(policy=policy.default).parsebytes(qp.as_bytes())
    assert "DECISION=REJECT" in extract_text_body(parsed_qp)

    b64 = EmailMessage()
    b64.set_content(_body(), cte="base64")
    parsed_b64 = BytesParser(policy=policy.default).parsebytes(b64.as_bytes())
    assert "DECISION=REJECT" in extract_text_body(parsed_b64)

    multi = EmailMessage()
    multi.set_content(_body())
    multi.add_alternative("<p>html</p>", subtype="html")
    parsed_multi = BytesParser(policy=policy.default).parsebytes(multi.as_bytes())
    assert "DECISION=REJECT" in extract_text_body(parsed_multi)

    html_only = EmailMessage()
    html_only.set_content("<p>DECISION=REJECT</p>", subtype="html")
    parsed_html = BytesParser(policy=policy.default).parsebytes(html_only.as_bytes())
    with pytest.raises(TradeCompletionRejected) as html_error:
        extract_text_body(parsed_html)
    assert html_error.value.code == "MIME_PARSING_REJECTION"


def test_simplified_future_reply_binds_stored_correlation() -> None:
    enable_offline_simplified_reply()
    parsed = parse_simplified_operator_reply(
        "ENTRY_LIMIT=10.00\nSTOP_LOSS=9.00\nTARGET_1=12.00\nQUANTITY=1\nDECISION=APPROVE\n",
        from_header=f"Operator <{RECIPIENT}>",
        authenticated_sender=RECIPIENT,
        receiver_auth_ok=True,
        authorized_senders=frozenset({SENDER, RECIPIENT}),
        message_id="<reply@example.invalid>",
        request_id=REQUEST,
        source_instruction_id="lane3a_commissioning_test",
        source_content_digest="c" * 64,
        completion_revision=1,
        symbol="COMMISSIONINGTEST",
        side="BUY",
        valid_until="2027-01-02T06:18:51+00:00",
        nonce="nonce-reply",
        approval_token="token-reply",
        campaign_id="LANE3A_COMMISSIONING",
    )
    assert parsed.request_id == REQUEST
    assert parsed.decision == "APPROVE"
    assert parsed.nonce == "nonce-reply"


def test_simplified_reject_does_not_require_invented_economics() -> None:
    enable_offline_simplified_reply()
    parsed = parse_simplified_operator_reply(
        "DECISION=REJECT\n",
        from_header=f"Operator <{RECIPIENT}>",
        authenticated_sender=RECIPIENT,
        receiver_auth_ok=True,
        authorized_senders=frozenset({SENDER, RECIPIENT}),
        message_id="<reply@example.invalid>",
        request_id=REQUEST,
        source_instruction_id="lane3a_commissioning_test",
        source_content_digest="c" * 64,
        completion_revision=1,
        symbol="COMMISSIONINGTEST",
        side="BUY",
        valid_until="2027-01-02T06:18:51+00:00",
        nonce="nonce-reply",
        approval_token="token-reply",
        campaign_id="LANE3A_COMMISSIONING",
        stored_entry_limit="1.00",
        stored_stop_loss="0.50",
        stored_target_1="2.00",
        stored_quantity="1",
    )
    assert parsed.decision == "REJECT"
    assert parsed.entry_limit == "1.00"
    assert parsed.quantity == "1"


def test_same_fetch_accepts_corrected_reply_after_placeholder() -> None:
    port = MockGmailApiPort()
    port.deliver(
        ProviderMessage(
            "in-1",
            "thread-1",
            ("INBOX",),
            _reply(in_reply_to=REWRITTEN, body=_body(NONCE="<copy from email>"), multipart=True),
        )
    )
    port.deliver(
        ProviderMessage(
            "in-2",
            "thread-1",
            ("INBOX",),
            _reply(in_reply_to=REWRITTEN, body=_body(), multipart=True, quoted=True),
        )
    )
    intake = _intake(port)
    replies = intake.fetch(OUTGOING, REQUEST)
    assert len(replies) == 1
    assert intake.last_classifications["in-1"] == "PLACEHOLDER_VALUES"
    assert "in-2" in intake.checkpoint.consumed_reply_ids
    assert "in-1" not in intake.checkpoint.consumed_reply_ids
    assert port.send_calls == 0
