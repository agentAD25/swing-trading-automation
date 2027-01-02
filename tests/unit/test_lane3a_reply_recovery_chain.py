"""Synthetic recovery chain for the existing commissioning request."""

from __future__ import annotations

from email.message import EmailMessage

import pytest

from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.gate import disable_offline_test_workflow, enable_offline_test_workflow
from swingtrade.lane3a.gmail_api import MockGmailApiPort, ProviderMessage
from swingtrade.lane3a.gmail_grant import DISCOVERY_QUERY, CapabilityGrant, SourceIdentity
from swingtrade.lane3a.gmail_intake import GmailReplyIntake, ReplyCheckpoint
from swingtrade.lane3a.reply import parse_operator_reply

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
        "ENTRY_LIMIT": "10.00",
        "STOP_LOSS": "9.00",
        "TARGET_1": "12.00",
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
    sender: str = RECIPIENT,
    multipart: bool = True,
    quoted_printable: bool = False,
    message_id: str = "<reply-corrected@mail.gmail.invalid>",
) -> bytes:
    message = EmailMessage()
    message["From"] = f"Operator <{sender}>"
    message["To"] = f"Intake <{SENDER}>"
    message["Subject"] = "Re: TRADE APPROVAL REQUIRED"
    message["Message-ID"] = message_id
    message["In-Reply-To"] = in_reply_to
    message["References"] = in_reply_to
    text = body + "\nOn Friday someone wrote:\n> REQUEST_ID=quoted\n"
    if quoted_printable:
        message.set_content(text, cte="quoted-printable")
    else:
        message.set_content(text)
    if multipart:
        message.add_alternative("<p>html alternative</p>", subtype="html")
    return message.as_bytes()


def _intake(
    port: MockGmailApiPort,
    checkpoint: ReplyCheckpoint | None = None,
    *,
    now: int = 1_700_000_000,
) -> GmailReplyIntake:
    return GmailReplyIntake(
        port=port,
        grant=_grant(),
        source=SOURCE,
        campaign_id="LANE3A_COMMISSIONING",
        authorized_senders=frozenset({SENDER, RECIPIENT}),
        now=now,
        checkpoint=checkpoint or ReplyCheckpoint(),
        delivered_rfc_message_id=REWRITTEN,
    )


def test_malformed_placeholder_remains_rejected() -> None:
    port = MockGmailApiPort()
    port.deliver(
        ProviderMessage(
            "in-malformed",
            "thread-1",
            ("INBOX",),
            _reply(
                in_reply_to=REWRITTEN,
                body=_body(
                    SOURCE_CONTENT_DIGEST="<copy from email>",
                    NONCE="<copy from email>",
                    APPROVAL_TOKEN="<copy from email>",
                ),
                message_id="<reply-malformed@mail.gmail.invalid>",
            ),
        )
    )
    intake = _intake(port)
    with pytest.raises(TradeCompletionRejected) as error:
        intake.fetch(OUTGOING, REQUEST)
    assert error.value.code == "PLACEHOLDER_VALUES"
    assert "in-malformed" not in intake.checkpoint.consumed_reply_ids


def test_corrected_reply_has_distinct_identity_and_correlates() -> None:
    port = MockGmailApiPort()
    checkpoint = ReplyCheckpoint(
        seen_provider_ids={"in-malformed"},
        ignored_classifications={"in-malformed": "PLACEHOLDER_VALUES"},
        lists_used=2,
        gets_used=3,
        delivered_rfc_message_id=REWRITTEN,
    )
    port.deliver(
        ProviderMessage(
            "in-malformed",
            "thread-1",
            ("INBOX",),
            _reply(
                in_reply_to=REWRITTEN,
                body=_body(NONCE="<copy from email>"),
                message_id="<reply-malformed@mail.gmail.invalid>",
            ),
        )
    )
    port.deliver(
        ProviderMessage(
            "in-corrected",
            "thread-1",
            ("INBOX",),
            _reply(in_reply_to=REWRITTEN, body=_body(), quoted_printable=True),
        )
    )
    intake = _intake(port, checkpoint)
    with pytest.raises(TradeCompletionRejected) as error:
        intake.reprocess_seen(OUTGOING, REQUEST)
    assert error.value.code == "PLACEHOLDER_VALUES"
    checkpoint.lists_used = 1
    replies = intake.fetch(OUTGOING, REQUEST)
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
    assert "in-corrected" in intake.checkpoint.consumed_reply_ids
    assert "in-malformed" not in intake.checkpoint.consumed_reply_ids
    assert port.send_calls == 0


def test_unauthorized_sender_is_rejected() -> None:
    port = MockGmailApiPort()
    port.deliver(
        ProviderMessage(
            "in-spoof",
            "thread-1",
            ("INBOX",),
            _reply(in_reply_to=REWRITTEN, body=_body(), sender="attacker@example.invalid"),
        )
    )
    with pytest.raises(TradeCompletionRejected) as error:
        _intake(port).fetch(OUTGOING, REQUEST)
    assert error.value.code == "SENDER_SPOOFED"


def test_replay_after_acceptance_needs_no_list() -> None:
    port = MockGmailApiPort()
    port.deliver(
        ProviderMessage(
            "in-corrected",
            "thread-1",
            ("INBOX",),
            _reply(in_reply_to=REWRITTEN, body=_body()),
        )
    )
    intake = _intake(port)
    first = intake.fetch(OUTGOING, REQUEST)
    lists_after_first = port.list_calls
    second = intake.fetch(OUTGOING, REQUEST)
    assert len(first) == 1
    assert second == ()
    assert port.list_calls == lists_after_first + 1
    replay = intake.reprocess_seen(OUTGOING, REQUEST)
    assert replay == ()
    assert port.list_calls == lists_after_first + 1


def test_expired_grant_cannot_revive_request() -> None:
    port = MockGmailApiPort()
    port.deliver(
        ProviderMessage(
            "in-corrected",
            "thread-1",
            ("INBOX",),
            _reply(in_reply_to=REWRITTEN, body=_body()),
        )
    )
    with pytest.raises(TradeCompletionRejected) as error:
        _intake(port, now=2_000_000_001).fetch(OUTGOING, REQUEST)
    assert error.value.code in {"GRANT_EXPIRED", "APPROVAL_EXPIRED", "CAPABILITY_DENIED"}


def test_restart_preserves_consumed_recovery_state() -> None:
    checkpoint = ReplyCheckpoint(
        seen_provider_ids={"in-malformed", "in-corrected"},
        consumed_reply_ids={"in-corrected"},
        ignored_classifications={"in-malformed": "PLACEHOLDER_VALUES"},
        lists_used=2,
        gets_used=4,
        delivered_rfc_message_id=REWRITTEN,
    )
    restored = ReplyCheckpoint(
        seen_provider_ids=set(checkpoint.seen_provider_ids),
        consumed_reply_ids=set(checkpoint.consumed_reply_ids),
        ignored_classifications=dict(checkpoint.ignored_classifications),
        lists_used=checkpoint.lists_used,
        gets_used=checkpoint.gets_used,
        delivered_rfc_message_id=checkpoint.delivered_rfc_message_id,
    )
    assert "in-corrected" in restored.consumed_reply_ids
    assert restored.ignored_classifications["in-malformed"] == "PLACEHOLDER_VALUES"
    assert restored.lists_used == 2
