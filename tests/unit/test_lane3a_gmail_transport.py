"""Gmail send and reply-intake call chain up to the mocked provider boundary."""

from __future__ import annotations

from email.message import EmailMessage

import pytest

from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.gate import disable_offline_test_workflow, enable_offline_test_workflow
from swingtrade.lane3a.gmail_api import FailClosedLiveGmailPort, MockGmailApiPort, ProviderMessage
from swingtrade.lane3a.gmail_grant import (
    READONLY_SCOPE,
    REPLY_SELECTOR,
    SEND_SCOPE,
    STATSEDGE_SELECTOR,
    CapabilityGrant,
    SourceIdentity,
)
from swingtrade.lane3a.gmail_intake import GmailReplyIntake
from swingtrade.lane3a.gmail_mime import build_request_mime
from swingtrade.lane3a.gmail_send import GmailSendAdapter
from swingtrade.lane3a.transport import FailClosedGmailTransport
from swingtrade.lane3a.types import SendOutcome
from swingtrade.lane3a.workflow import (
    consume_once,
    detect_and_prepare,
    ingest_reply,
    send_approval,
)
from tests.unit.lane3a_support import (
    CAMPAIGN,
    EXPIRES,
    NOW,
    SENDER,
    approval_body,
    confirm_instruction,
    context,
    observation,
)

SOURCE = SourceIdentity("commit-offline", "tree-offline")
RECIPIENT = "operator-approval@example.invalid"
REPLY_TO = "approval-replies@example.invalid"


def setup_function() -> None:
    disable_offline_test_workflow()


def _grant(capability: str, scope: str, selector: str = "", budget: int = 1) -> CapabilityGrant:
    return CapabilityGrant(
        capability=capability,
        scope=scope,
        selector=selector,
        custody_target="swing-trading/lane3a/gmail/dev/refresh-token",
        authorized_commit=SOURCE.commit,
        authorized_tree=SOURCE.tree,
        campaign_id=CAMPAIGN,
        expires_at=EXPIRES,
        revoked=False,
        budget_limit=budget,
    )


def _sender(
    port: MockGmailApiPort | FailClosedLiveGmailPort, **overrides: object
) -> GmailSendAdapter:
    payload: dict[str, object] = {
        "port": port,
        "grant": _grant("GMAIL_SEND", SEND_SCOPE),
        "source": SOURCE,
        "sender": SENDER,
        "campaign_id": CAMPAIGN,
        "now": NOW,
        "allow_synthetic": True,
    }
    payload.update(overrides)
    return GmailSendAdapter(**payload)  # type: ignore[arg-type]


def _intake(port: MockGmailApiPort, **overrides: object) -> GmailReplyIntake:
    payload: dict[str, object] = {
        "port": port,
        "grant": _grant("GMAIL_REPLY_INTAKE", READONLY_SCOPE, REPLY_SELECTOR, 2),
        "source": SOURCE,
        "campaign_id": CAMPAIGN,
        "authorized_senders": frozenset({SENDER}),
        "now": NOW,
    }
    payload.update(overrides)
    return GmailReplyIntake(**payload)  # type: ignore[arg-type]


def _reply_mime(prepared: object, *, sender: str = SENDER, quoted: bool = False) -> bytes:
    body = approval_body(prepared)
    if quoted:
        body = "> " + body.replace("\n", "\n> ")
    message = EmailMessage()
    message["From"] = sender
    message["To"] = REPLY_TO
    message["Subject"] = "Re: approval"
    message["Message-ID"] = "<reply-1@example.invalid>"
    message["In-Reply-To"] = f"<{prepared.email.outgoing_message_id}@lane3a.invalid>"  # type: ignore[attr-defined]
    message.set_content(body)
    return message.as_bytes()


def test_live_ports_fail_closed_without_grants() -> None:
    enable_offline_test_workflow()
    live = FailClosedLiveGmailPort()
    with pytest.raises(TradeCompletionRejected) as send:
        live.send_raw(b"raw")
    assert send.value.code == "GMAIL_SEND_UNAUTHORIZED"
    with pytest.raises(TradeCompletionRejected) as intake:
        live.list_messages(REPLY_SELECTOR)
    assert intake.value.code == "GMAIL_REPLY_INTAKE_UNAUTHORIZED"
    assert live.network_calls == 0
    closed = FailClosedGmailTransport()
    ctx = context(transport=closed)
    prepared = detect_and_prepare(observation(), ctx)
    with pytest.raises(TradeCompletionRejected) as denied:
        send_approval(prepared, ctx)
    assert denied.value.code == "GMAIL_SEND_UNAUTHORIZED"


def test_provider_transport_simulation_end_to_end() -> None:
    port = MockGmailApiPort()
    adapter = _sender(port)
    ctx = context(transport=adapter)
    prepared = detect_and_prepare(observation(), ctx)
    sent = send_approval(prepared, ctx)
    assert sent.send_outcome == SendOutcome.SENT.value
    assert port.send_calls == 1
    raw = build_request_mime(prepared.email, sender=SENDER, allow_synthetic=True)
    port.deliver(
        ProviderMessage("out-1", "thread-1", ("SENT",), raw),
    )
    port.deliver(
        ProviderMessage("in-1", "thread-1", ("INBOX",), _reply_mime(prepared)),
    )
    replies = _intake(port).fetch(prepared.email.outgoing_message_id, prepared.record.request_id)
    assert len(replies) == 1
    record, instruction = ingest_reply(
        prepared,
        ctx,
        raw_body=replies[0].body,
        from_header=replies[0].from_header,
        authenticated_sender=SENDER,
        receiver_auth_ok=True,
        message_id=replies[0].message_id,
        source_digest=prepared.idea.source_content_digest,
        mime_raw=replies[0].mime_raw,
        intake_attestation="OFFLINE_SYNTHETIC_INTAKE",
    )
    assert instruction is not None
    confirm_instruction(prepared, ctx, instruction)
    replay, second = ingest_reply(
        prepared,
        ctx,
        raw_body=replies[0].body,
        from_header=replies[0].from_header,
        authenticated_sender=SENDER,
        receiver_auth_ok=True,
        message_id=replies[0].message_id,
        source_digest=prepared.idea.source_content_digest,
    )
    assert replay.decision == "APPROVE"
    assert second is None
    with pytest.raises(TradeCompletionRejected) as broker:
        consume_once(
            instruction,
            context(require_lane4_durability=True),
            prepared.record.request_id,
            campaign_id="camp",
            account_id="acct",
            session_id="sess",
        )
    assert broker.value.code in {"REQUEST_ABSENT", "LANE4_DURABILITY_REQUIRED"}
    assert record.decision == "APPROVE"


def test_send_reject_unknown_timeout_duplicate_and_budget() -> None:
    port = MockGmailApiPort()
    port.reject_next = True
    adapter = _sender(port)
    ctx = context(transport=adapter)
    prepared = detect_and_prepare(observation(), ctx)
    with pytest.raises(TradeCompletionRejected) as rejected:
        send_approval(prepared, ctx)
    assert rejected.value.code == "PROVIDER_SEND_REJECTED"
    port = MockGmailApiPort()
    port.timeout_next = True
    adapter = _sender(port)
    ctx = context(transport=adapter)
    prepared = detect_and_prepare(observation(), ctx)
    unknown = send_approval(prepared, ctx)
    assert unknown.state.value == "SEND_UNKNOWN"
    with pytest.raises(TradeCompletionRejected) as retry:
        send_approval(prepared, ctx)
    assert retry.value.code == "SEND_UNKNOWN_REQUIRES_RECONCILIATION"
    with pytest.raises(TradeCompletionRejected) as unresolved:
        adapter.reconcile(prepared.email.outgoing_message_id)
    assert unresolved.value.code == "SEND_UNKNOWN_REQUIRES_RECONCILIATION"
    port = MockGmailApiPort()
    adapter = _sender(port)
    ctx = context(transport=adapter)
    prepared = detect_and_prepare(observation(), ctx)
    first = adapter.send(prepared.email)
    second = adapter.send(prepared.email)
    assert first.outcome is SendOutcome.SENT
    assert second.reason == "IDEMPOTENT_REPLAY"
    assert port.send_calls == 1


def test_grant_scope_expiry_revoke_source_and_selector_fail_closed() -> None:
    port = MockGmailApiPort()
    ctx = context()
    prepared = detect_and_prepare(observation(), ctx)
    adapter = _sender(port, grant=None)
    with pytest.raises(TradeCompletionRejected) as missing:
        adapter.send(prepared.email)
    assert missing.value.code == "GMAIL_SEND_UNAUTHORIZED"
    adapter = _sender(port, grant=_grant("GMAIL_SEND", READONLY_SCOPE))
    with pytest.raises(TradeCompletionRejected) as scope:
        adapter.send(prepared.email)
    assert scope.value.code == "OAUTH_SCOPE_REJECTED"
    expired = _grant("GMAIL_SEND", SEND_SCOPE)
    adapter = _sender(port, grant=expired, now=EXPIRES)
    with pytest.raises(TradeCompletionRejected) as late:
        adapter.send(prepared.email)
    assert late.value.code == "GRANT_EXPIRED"
    revoked = CapabilityGrant(**{**expired.__dict__, "revoked": True, "expires_at": EXPIRES})
    adapter = _sender(port, grant=revoked)
    with pytest.raises(TradeCompletionRejected) as revoked_caught:
        adapter.send(prepared.email)
    assert revoked_caught.value.code == "GRANT_REVOKED"
    adapter = _sender(port, source=SourceIdentity("other", "tree-offline"))
    with pytest.raises(TradeCompletionRejected) as source:
        adapter.send(prepared.email)
    assert source.value.code == "SOURCE_IDENTITY_MISMATCH"
    intake = _intake(
        port, grant=_grant("GMAIL_REPLY_INTAKE", READONLY_SCOPE, STATSEDGE_SELECTOR, 2)
    )
    with pytest.raises(TradeCompletionRejected) as selector:
        intake.fetch(prepared.email.outgoing_message_id, prepared.record.request_id)
    assert selector.value.code in {"SELECTOR_REJECTED", "STATSEDGE_SELECTOR_REUSE_DENIED"}


def test_reply_intake_rejects_self_quote_forge_wrong_mailbox_and_parallel() -> None:
    port = MockGmailApiPort()
    ctx = context()
    prepared = detect_and_prepare(observation(), ctx)
    raw = build_request_mime(prepared.email, sender=SENDER, allow_synthetic=True)
    port.deliver(ProviderMessage("sent-1", "thread-1", ("SENT",), raw))
    assert _intake(port).fetch(prepared.email.outgoing_message_id, prepared.record.request_id) == ()
    port = MockGmailApiPort()
    port.deliver(ProviderMessage("q-1", "thread-1", ("INBOX",), _reply_mime(prepared, quoted=True)))
    with pytest.raises(TradeCompletionRejected) as quoted:
        _intake(port).fetch(prepared.email.outgoing_message_id, prepared.record.request_id)
    assert quoted.value.code in {"QUOTED_APPROVAL_IGNORED", "AMBIGUOUS_REPLY_BOUNDARY"}
    authored = (
        approval_body(prepared)
        + "\nOn Mon, Dec 28, 2026 at 1:00 PM Desk wrote:\n"
        + "> DECISION=REJECT\n"
    )
    reply = EmailMessage()
    reply["From"] = SENDER
    reply["To"] = REPLY_TO
    reply["Subject"] = "Re: approval"
    reply["Message-ID"] = "<reply-quoted-ok@example.invalid>"
    reply["In-Reply-To"] = f"<{prepared.email.outgoing_message_id}@lane3a.invalid>"
    reply.set_content(authored)
    port = MockGmailApiPort()
    port.deliver(ProviderMessage("q-ok", "thread-1", ("INBOX",), reply.as_bytes()))
    accepted = _intake(port).fetch(
        prepared.email.outgoing_message_id, prepared.record.request_id
    )
    assert len(accepted) == 1
    assert "DECISION=APPROVE" in accepted[0].body
    port = MockGmailApiPort()
    port.deliver(
        ProviderMessage(
            "f-1",
            "thread-1",
            ("INBOX",),
            _reply_mime(prepared, sender="attacker@example.invalid"),
        )
    )
    with pytest.raises(TradeCompletionRejected) as forged:
        _intake(port).fetch(prepared.email.outgoing_message_id, prepared.record.request_id)
    assert forged.value.code == "SENDER_SPOOFED"
    port = MockGmailApiPort()
    bad = EmailMessage()
    bad["From"] = SENDER
    bad["To"] = ""
    bad["Message-ID"] = "<reply-bad@example.invalid>"
    bad["In-Reply-To"] = f"<{prepared.email.outgoing_message_id}@lane3a.invalid>"
    bad.set_content(approval_body(prepared))
    port.deliver(ProviderMessage("w-1", "thread-1", ("INBOX",), bad.as_bytes()))
    with pytest.raises(TradeCompletionRejected) as mailbox:
        _intake(port).fetch(prepared.email.outgoing_message_id, prepared.record.request_id)
    assert mailbox.value.code == "WRONG_MAILBOX"
    port = MockGmailApiPort()
    port.deliver(ProviderMessage("p-1", "thread-1", ("INBOX",), _reply_mime(prepared)))
    second = EmailMessage()
    second["From"] = SENDER
    second["To"] = REPLY_TO
    second["Message-ID"] = "<reply-2@example.invalid>"
    second["In-Reply-To"] = f"<{prepared.email.outgoing_message_id}@lane3a.invalid>"
    second.set_content(approval_body(prepared))
    port.deliver(ProviderMessage("p-2", "thread-1", ("INBOX",), second.as_bytes()))
    with pytest.raises(TradeCompletionRejected) as parallel:
        _intake(port).fetch(prepared.email.outgoing_message_id, prepared.record.request_id)
    assert parallel.value.code == "PARALLEL_REPLY_CONFLICT"


def test_crash_restart_placeholder_and_live_destination() -> None:
    port = MockGmailApiPort()
    port.crash_after_ack = True
    adapter = _sender(port)
    ctx = context(transport=adapter)
    prepared = detect_and_prepare(observation(), ctx)
    unknown = send_approval(prepared, ctx)
    assert unknown.send_outcome == SendOutcome.UNKNOWN.value
    port = MockGmailApiPort()
    ctx = context()
    prepared = detect_and_prepare(observation(), ctx)
    port.deliver(ProviderMessage("in-1", "thread-1", ("INBOX",), _reply_mime(prepared)))
    intake = _intake(port)
    intake.crash_before_checkpoint = True
    with pytest.raises(TradeCompletionRejected) as crash:
        intake.fetch(prepared.email.outgoing_message_id, prepared.record.request_id)
    assert crash.value.code == "CRASH_BEFORE_REPLY_CHECKPOINT"
    adapter = _sender(MockGmailApiPort(), allow_synthetic=False, sender=SENDER)
    with pytest.raises(TradeCompletionRejected) as placeholder:
        adapter.send(prepared.email)
    assert placeholder.value.code == "PLACEHOLDER_MAILBOX_DENIED"
    adapter = _sender(MockGmailApiPort(), sender="api.alpaca.markets")
    with pytest.raises(TradeCompletionRejected) as live:
        adapter.send(prepared.email)
    assert live.value.code in {"MAILBOX_IDENTITY_REJECTED", "LIVE_DESTINATION_DENIED"}
    store = ctx.store
    store.crash_before_commit = True
    with pytest.raises(TradeCompletionRejected) as before:
        detect_and_prepare(observation(source_instruction_id="idea-crash"), context(store=store))
    assert before.value.code == "PERSISTENCE_CRASH_BEFORE_COMMIT"
