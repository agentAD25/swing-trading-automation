"""Email round-trip binding, confirmation, transport, and restart gaps."""

from __future__ import annotations

from dataclasses import replace
from email.message import EmailMessage
from pathlib import Path

import pytest

from swingtrade.lane3a.auth import OFFLINE_SYNTHETIC_INTAKE
from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.gate import disable_offline_test_workflow, enable_offline_test_workflow
from swingtrade.lane3a.projection import project_executable_instruction
from swingtrade.lane3a.store import FileApprovalStore, InMemoryApprovalStore
from swingtrade.lane3a.transport import (
    FailClosedGmailTransport,
    InboundReply,
    MockReplyInbox,
)
from swingtrade.lane3a.workflow import (
    confirm_attended,
    consume_once,
    detect_and_prepare,
    ingest_correlated_reply,
    ingest_reply,
    publish_handoff,
    send_approval,
)
from tests.unit.lane3a_support import (
    SENDER,
    approval_body,
    confirm_instruction,
    context,
    observation,
)


def setup_function() -> None:
    disable_offline_test_workflow()


def _approved():
    ctx = context()
    prepared = detect_and_prepare(observation(), ctx)
    send_approval(prepared, ctx)
    record, instruction = ingest_reply(
        prepared,
        ctx,
        raw_body=approval_body(prepared),
        from_header="Operator <operator@example.invalid>",
        authenticated_sender=SENDER,
        receiver_auth_ok=True,
        message_id="<gap@example.invalid>",
        source_digest=prepared.idea.source_content_digest,
    )
    return ctx, prepared, record, instruction


def test_reply_digest_mismatch_and_missing_stop_fail_closed() -> None:
    ctx = context()
    prepared = detect_and_prepare(observation(), ctx)
    send_approval(prepared, ctx)
    with pytest.raises(TradeCompletionRejected) as digest:
        ingest_reply(
            prepared,
            ctx,
            raw_body=approval_body(prepared, SOURCE_CONTENT_DIGEST="c" * 64),
            from_header="Operator <operator@example.invalid>",
            authenticated_sender=SENDER,
            receiver_auth_ok=True,
            message_id="<digest-reply@example.invalid>",
            source_digest=prepared.idea.source_content_digest,
        )
    assert digest.value.code == "CHANGED_SOURCE_DIGEST"
    ctx = context()
    prepared = detect_and_prepare(observation(), ctx)
    send_approval(prepared, ctx)
    with pytest.raises(TradeCompletionRejected) as missing:
        ingest_reply(
            prepared,
            ctx,
            raw_body=approval_body(prepared, STOP_LOSS=""),
            from_header="Operator <operator@example.invalid>",
            authenticated_sender=SENDER,
            receiver_auth_ok=True,
            message_id="<nostop@example.invalid>",
            source_digest=prepared.idea.source_content_digest,
        )
    assert missing.value.code == "MISSING_REQUIRED_FIELDS"


def test_email_nonce_alone_cannot_publish_or_consume() -> None:
    ctx, prepared, _, instruction = _approved()
    assert instruction is not None
    with pytest.raises(TradeCompletionRejected) as publish:
        publish_handoff(instruction, ctx, prepared.record.request_id)
    assert publish.value.code == "ATTENDED_CONFIRMATION_REQUIRED"
    confirm_instruction(prepared, ctx, instruction)
    packet = publish_handoff(instruction, ctx, prepared.record.request_id)
    assert "executable=True" in packet
    ctx.synthetic_authorization = False
    denied = publish_handoff(instruction, ctx, prepared.record.request_id)
    assert "executable=False" in denied


def test_mutated_instruction_cannot_use_prior_confirmation() -> None:
    ctx, prepared, _, instruction = _approved()
    assert instruction is not None
    confirm_instruction(prepared, ctx, instruction)
    mutated = replace(instruction, entry_limit_price=instruction.entry_limit_price + 1)
    with pytest.raises(TradeCompletionRejected) as changed:
        publish_handoff(mutated, ctx, prepared.record.request_id)
    assert changed.value.code == "ECONOMICS_REVISION_REQUIRED"
    for field, value in (
        ("instrument", "MSFT"),
        ("side", "SELL"),
        ("host", "api.alpaca.markets"),
        ("campaign_id", "OTHER"),
        ("stop_trigger_type", "BID"),
    ):
        mutated = replace(instruction, **{field: value})
        with pytest.raises(TradeCompletionRejected) as rejected:
            publish_handoff(mutated, ctx, prepared.record.request_id)
        assert rejected.value.code == "ECONOMICS_REVISION_REQUIRED"
    later = replace(
        instruction,
        entry_valid_until=instruction.entry_valid_until.replace(day=29),
    )
    with pytest.raises(TradeCompletionRejected) as validity:
        consume_once(
            later,
            ctx,
            prepared.record.request_id,
            campaign_id="camp",
            account_id="acct",
            session_id="sess",
        )
    assert validity.value.code == "ECONOMICS_REVISION_REQUIRED"


def test_expired_approval_cannot_confirm_publish_or_consume() -> None:
    ctx, prepared, _, instruction = _approved()
    assert instruction is not None
    ctx.now = ctx.expires_at
    with pytest.raises(TradeCompletionRejected) as confirm:
        confirm_instruction(prepared, ctx, instruction)
    assert confirm.value.code == "APPROVAL_EXPIRED"
    ctx, prepared, _, instruction = _approved()
    assert instruction is not None
    confirm_instruction(prepared, ctx, instruction)
    ctx.now = ctx.expires_at
    with pytest.raises(TradeCompletionRejected) as publish:
        publish_handoff(instruction, ctx, prepared.record.request_id)
    assert publish.value.code == "APPROVAL_EXPIRED"
    with pytest.raises(TradeCompletionRejected) as consume:
        consume_once(
            instruction,
            ctx,
            prepared.record.request_id,
            campaign_id="camp",
            account_id="acct",
            session_id="sess",
        )
    assert consume.value.code == "APPROVAL_EXPIRED"


def test_blank_sender_is_not_filled_from_from_header() -> None:
    ctx = context()
    prepared = detect_and_prepare(observation(), ctx)
    send_approval(prepared, ctx)
    message = EmailMessage()
    message["From"] = "Operator <operator@example.invalid>"
    message.set_content(approval_body(prepared))
    with pytest.raises(TradeCompletionRejected) as blank:
        ingest_reply(
            prepared,
            ctx,
            raw_body=approval_body(prepared),
            from_header="Operator <operator@example.invalid>",
            authenticated_sender="",
            receiver_auth_ok=True,
            message_id="<blank@example.invalid>",
            source_digest=prepared.idea.source_content_digest,
            mime_raw=message.as_bytes(),
            intake_attestation=OFFLINE_SYNTHETIC_INTAKE,
        )
    assert blank.value.code == "SENDER_UNAUTHENTICATED"


def test_changed_economics_require_new_confirmation() -> None:
    ctx, prepared, record, instruction = _approved()
    assert instruction is not None
    confirm_instruction(prepared, ctx, instruction)
    with pytest.raises(TradeCompletionRejected) as changed:
        confirm_attended(
            prepared.record.request_id,
            ctx,
            approved_economics_digest="d" * 64,
            supplied_confirmation_token="0" * 64,
        )
    assert changed.value.code == "ECONOMICS_REVISION_REQUIRED"
    del record


def test_mime_from_header_is_not_trusted_without_intake() -> None:
    ctx = context()
    prepared = detect_and_prepare(observation(), ctx)
    send_approval(prepared, ctx)
    message = EmailMessage()
    message["From"] = "Operator <operator@example.invalid>"
    message["To"] = "approval-replies@example.invalid"
    message.set_content(approval_body(prepared))
    raw = message.as_bytes()
    with pytest.raises(TradeCompletionRejected) as untrusted:
        ingest_reply(
            prepared,
            ctx,
            raw_body=approval_body(prepared),
            from_header="Operator <operator@example.invalid>",
            authenticated_sender=SENDER,
            receiver_auth_ok=True,
            message_id="<mime@example.invalid>",
            source_digest=prepared.idea.source_content_digest,
            mime_raw=raw,
        )
    assert untrusted.value.code == "TRUSTED_RECEIVER_UNAVAILABLE"
    record, instruction = ingest_reply(
        prepared,
        ctx,
        raw_body=approval_body(prepared),
        from_header="Spoofed <attacker@example.invalid>",
        authenticated_sender=SENDER,
        receiver_auth_ok=True,
        message_id="<mime-ok@example.invalid>",
        source_digest=prepared.idea.source_content_digest,
        mime_raw=raw,
        intake_attestation=OFFLINE_SYNTHETIC_INTAKE,
    )
    assert record.decision == "APPROVE"
    assert instruction is not None


def test_unapproved_conditional_exit_and_unsupported_order_type() -> None:
    ctx = context()
    prepared = detect_and_prepare(observation(), ctx)
    send_approval(prepared, ctx)
    with pytest.raises(TradeCompletionRejected) as conditional:
        ingest_reply(
            prepared,
            ctx,
            raw_body=approval_body(prepared) + "CONDITION=close_if_rsi\n",
            from_header="Operator <operator@example.invalid>",
            authenticated_sender=SENDER,
            receiver_auth_ok=True,
            message_id="<cond@example.invalid>",
            source_digest=prepared.idea.source_content_digest,
        )
    assert conditional.value.code == "UNAPPROVED_CONDITIONAL_EXIT"
    ctx = context()
    prepared = detect_and_prepare(observation(), ctx)
    send_approval(prepared, ctx)
    _, instruction = ingest_reply(
        prepared,
        ctx,
        raw_body=approval_body(prepared, ORDER_TYPE="MARKET"),
        from_header="Operator <operator@example.invalid>",
        authenticated_sender=SENDER,
        receiver_auth_ok=True,
        message_id="<mkt@example.invalid>",
        source_digest=prepared.idea.source_content_digest,
    )
    assert instruction is not None
    with pytest.raises(TradeCompletionRejected) as order:
        project_executable_instruction(instruction)
    assert order.value.code == "ORDER_TYPE_REJECTED"


def test_fail_closed_gmail_transport_and_correlated_mock_reply() -> None:
    enable_offline_test_workflow()
    transport = FailClosedGmailTransport()
    ctx = context(transport=transport)
    prepared = detect_and_prepare(observation(), ctx)
    with pytest.raises(TradeCompletionRejected) as send:
        send_approval(prepared, ctx)
    assert send.value.code == "GMAIL_SEND_UNAUTHORIZED"
    assert transport.network_calls == 0
    ctx = context()
    prepared = detect_and_prepare(observation(), ctx)
    send_approval(prepared, ctx)
    inbox = MockReplyInbox()
    inbox.deliver(
        InboundReply(
            message_id="<corr@example.invalid>",
            in_reply_to=prepared.email.outgoing_message_id,
            from_header="Operator <operator@example.invalid>",
            body=approval_body(prepared),
        )
    )
    record, instruction = ingest_correlated_reply(
        prepared,
        ctx,
        inbox,
        authenticated_sender=SENDER,
        receiver_auth_ok=True,
        source_digest=prepared.idea.source_content_digest,
    )
    assert record.decision == "APPROVE"
    assert instruction is not None
    inbox.deliver(
        InboundReply(
            message_id="<corr-2@example.invalid>",
            in_reply_to=prepared.email.outgoing_message_id,
            from_header="Operator <operator@example.invalid>",
            body=approval_body(prepared),
        )
    )
    with pytest.raises(TradeCompletionRejected) as parallel:
        ingest_correlated_reply(
            prepared,
            ctx,
            inbox,
            authenticated_sender=SENDER,
            receiver_auth_ok=True,
            source_digest=prepared.idea.source_content_digest,
        )
    assert parallel.value.code == "PARALLEL_REPLY_CONFLICT"


def test_file_store_restart_and_missing_lane4_durability(tmp_path: Path) -> None:
    path = tmp_path / "approvals.json"
    store = FileApprovalStore(path)
    ctx = context(store=store)
    prepared = detect_and_prepare(observation(), ctx)
    send_approval(prepared, ctx)
    _, instruction = ingest_reply(
        prepared,
        ctx,
        raw_body=approval_body(prepared),
        from_header="Operator <operator@example.invalid>",
        authenticated_sender=SENDER,
        receiver_auth_ok=True,
        message_id="<file@example.invalid>",
        source_digest=prepared.idea.source_content_digest,
    )
    assert instruction is not None
    confirm_instruction(prepared, ctx, instruction)
    restarted = FileApprovalStore(path)
    recovered = restarted.get(prepared.record.request_id)
    assert recovered is not None
    assert recovered.decision == "APPROVE"
    assert recovered.attended_confirmed is True
    replay_ctx = context(store=restarted)
    replay, second = ingest_reply(
        prepared,
        replay_ctx,
        raw_body=approval_body(prepared),
        from_header="Operator <operator@example.invalid>",
        authenticated_sender=SENDER,
        receiver_auth_ok=True,
        message_id="<file@example.invalid>",
        source_digest=prepared.idea.source_content_digest,
    )
    assert replay.decision == "APPROVE"
    assert second is None
    blocked = context(store=InMemoryApprovalStore(), require_lane4_durability=True)
    prepared = detect_and_prepare(observation(), blocked)
    send_approval(prepared, blocked)
    _, instruction = ingest_reply(
        prepared,
        blocked,
        raw_body=approval_body(prepared),
        from_header="Operator <operator@example.invalid>",
        authenticated_sender=SENDER,
        receiver_auth_ok=True,
        message_id="<lane4@example.invalid>",
        source_digest=prepared.idea.source_content_digest,
    )
    assert instruction is not None
    confirm_instruction(prepared, blocked, instruction)
    with pytest.raises(TradeCompletionRejected) as durability:
        publish_handoff(instruction, blocked, prepared.record.request_id)
    assert durability.value.code == "LANE4_DURABILITY_REQUIRED"
    consume_ctx = context(require_lane4_durability=True)
    with pytest.raises(TradeCompletionRejected) as consume:
        consume_once(
            instruction,
            consume_ctx,
            prepared.record.request_id,
            campaign_id="camp",
            account_id="acct",
            session_id="sess",
        )
    assert consume.value.code in {
        "REQUEST_ABSENT",
        "LANE4_DURABILITY_REQUIRED",
        "OPERATOR_APPROVAL_REQUIRED",
    }
