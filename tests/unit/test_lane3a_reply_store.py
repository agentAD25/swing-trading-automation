"""Reply authentication, persistence idempotency, and crash cases."""

from __future__ import annotations

import threading

import pytest

from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.gate import disable_offline_test_workflow
from swingtrade.lane3a.reply import parse_operator_reply
from swingtrade.lane3a.store import InMemoryApprovalStore
from swingtrade.lane3a.transport import MockEmailTransport
from swingtrade.lane3a.types import ApprovalState, SendOutcome
from swingtrade.lane3a.workflow import (
    consume_once,
    detect_and_prepare,
    ingest_reply,
    publish_handoff,
    reconcile_unknown_send,
    revoke,
    send_approval,
)
from tests.unit.lane3a_support import SENDER, approval_body, context, observation


def setup_function() -> None:
    disable_offline_test_workflow()


def _ready():
    ctx = context()
    prepared = detect_and_prepare(observation(), ctx)
    send_approval(prepared, ctx)
    return ctx, prepared


def test_valid_reply_and_duplicate_are_idempotent() -> None:
    ctx, prepared = _ready()
    body = approval_body(prepared)
    record, instruction = ingest_reply(
        prepared,
        ctx,
        raw_body=body,
        from_header="Operator <operator@example.invalid>",
        authenticated_sender=SENDER,
        receiver_auth_ok=True,
        message_id="<reply-1@example.invalid>",
        source_digest=prepared.idea.source_content_digest,
    )
    assert record.state is ApprovalState.APPROVED
    assert instruction is not None
    replay, second = ingest_reply(
        prepared,
        ctx,
        raw_body=body,
        from_header="Operator <operator@example.invalid>",
        authenticated_sender=SENDER,
        receiver_auth_ok=True,
        message_id="<reply-1@example.invalid>",
        source_digest=prepared.idea.source_content_digest,
    )
    assert replay.state is ApprovalState.APPROVED
    assert second is None


def test_invalid_token_spoof_and_quoted_history_are_rejected() -> None:
    ctx, prepared = _ready()
    with pytest.raises(TradeCompletionRejected) as token:
        ingest_reply(
            prepared,
            ctx,
            raw_body=approval_body(prepared, APPROVAL_TOKEN="0" * 64),
            from_header="Operator <operator@example.invalid>",
            authenticated_sender=SENDER,
            receiver_auth_ok=True,
            message_id="<reply-token@example.invalid>",
            source_digest=prepared.idea.source_content_digest,
        )
    assert token.value.code == "APPROVAL_TOKEN_INVALID"
    ctx, prepared = _ready()
    with pytest.raises(TradeCompletionRejected) as spoof:
        ingest_reply(
            prepared,
            ctx,
            raw_body=approval_body(prepared),
            from_header="Operator <attacker@example.invalid>",
            authenticated_sender="attacker@example.invalid",
            receiver_auth_ok=True,
            message_id="<reply-spoof@example.invalid>",
            source_digest=prepared.idea.source_content_digest,
        )
    assert spoof.value.code == "SENDER_SPOOFED"
    ctx, prepared = _ready()
    with pytest.raises(TradeCompletionRejected) as mutated:
        ingest_reply(
            prepared,
            ctx,
            raw_body=approval_body(prepared, SYMBOL="MSFT"),
            from_header="Operator <operator@example.invalid>",
            authenticated_sender=SENDER,
            receiver_auth_ok=True,
            message_id="<mut@example.invalid>",
            source_digest=prepared.idea.source_content_digest,
        )
    assert mutated.value.code == "SYMBOL_MUTATED"
    with pytest.raises(TradeCompletionRejected) as oversized:
        parse_operator_reply(
            "X" * 20000,
            from_header="Operator <operator@example.invalid>",
            authenticated_sender=SENDER,
            receiver_auth_ok=True,
            authorized_senders=frozenset({SENDER}),
            message_id="<big@example.invalid>",
        )
    assert oversized.value.code == "OVERSIZED_REPLY"
    with pytest.raises(TradeCompletionRejected) as attached:
        parse_operator_reply(
            approval_body(prepared),
            from_header="Operator <operator@example.invalid>",
            authenticated_sender=SENDER,
            receiver_auth_ok=True,
            authorized_senders=frozenset({SENDER}),
            message_id="<att@example.invalid>",
            attachments=("note.txt",),
        )
    assert attached.value.code == "UNTRUSTED_ATTACHMENT"
    quoted = "Thanks\n\nOn Tue wrote:\n> DECISION=APPROVE\n> REQUEST_ID=old\n"
    with pytest.raises(TradeCompletionRejected) as quoted_caught:
        parse_operator_reply(
            quoted,
            from_header="Operator <operator@example.invalid>",
            authenticated_sender=SENDER,
            receiver_auth_ok=True,
            authorized_senders=frozenset({SENDER}),
            message_id="<quoted@example.invalid>",
        )
    assert quoted_caught.value.code in {
        "QUOTED_APPROVAL_IGNORED",
        "MALFORMED_REPLY",
        "AMBIGUOUS_REPLY_BOUNDARY",
    }


def test_forwarded_expired_and_stale_campaign_fail_closed() -> None:
    ctx, prepared = _ready()
    with pytest.raises(TradeCompletionRejected) as forwarded:
        parse_operator_reply(
            "----- Forwarded message -----\n" + approval_body(prepared),
            from_header="Operator <operator@example.invalid>",
            authenticated_sender=SENDER,
            receiver_auth_ok=True,
            authorized_senders=frozenset({SENDER}),
            message_id="<fwd@example.invalid>",
        )
    assert forwarded.value.code == "FORWARDED_APPROVAL"
    ctx.now = ctx.expires_at
    with pytest.raises(TradeCompletionRejected) as expired:
        ingest_reply(
            prepared,
            ctx,
            raw_body=approval_body(prepared),
            from_header="Operator <operator@example.invalid>",
            authenticated_sender=SENDER,
            receiver_auth_ok=True,
            message_id="<late@example.invalid>",
            source_digest=prepared.idea.source_content_digest,
        )
    assert expired.value.code == "APPROVAL_EXPIRED"
    ctx, prepared = _ready()
    with pytest.raises(TradeCompletionRejected) as campaign:
        ingest_reply(
            prepared,
            ctx,
            raw_body=approval_body(prepared, CAMPAIGN_ID="OTHER"),
            from_header="Operator <operator@example.invalid>",
            authenticated_sender=SENDER,
            receiver_auth_ok=True,
            message_id="<camp@example.invalid>",
            source_digest=prepared.idea.source_content_digest,
        )
    assert campaign.value.code == "STALE_CAMPAIGN"


def test_changed_digest_revocation_and_conflict() -> None:
    ctx, prepared = _ready()
    with pytest.raises(TradeCompletionRejected) as digest:
        ingest_reply(
            prepared,
            ctx,
            raw_body=approval_body(prepared),
            from_header="Operator <operator@example.invalid>",
            authenticated_sender=SENDER,
            receiver_auth_ok=True,
            message_id="<digest@example.invalid>",
            source_digest="c" * 64,
        )
    assert digest.value.code == "CHANGED_SOURCE_DIGEST"
    ctx, prepared = _ready()
    ingest_reply(
        prepared,
        ctx,
        raw_body=approval_body(prepared),
        from_header="Operator <operator@example.invalid>",
        authenticated_sender=SENDER,
        receiver_auth_ok=True,
        message_id="<ok@example.invalid>",
        source_digest=prepared.idea.source_content_digest,
    )
    revoke(prepared.record.request_id, ctx)
    with pytest.raises(TradeCompletionRejected) as revoked:
        ingest_reply(
            prepared,
            ctx,
            raw_body=approval_body(prepared),
            from_header="Operator <operator@example.invalid>",
            authenticated_sender=SENDER,
            receiver_auth_ok=True,
            message_id="<after-revoke@example.invalid>",
            source_digest=prepared.idea.source_content_digest,
        )
    assert revoked.value.code == "APPROVAL_REVOKED"


def test_unknown_send_is_not_retried_until_reconciled() -> None:
    transport = MockEmailTransport()
    transport.unknown_next = True
    ctx = context(transport=transport)
    prepared = detect_and_prepare(observation(), ctx)
    record = send_approval(prepared, ctx)
    assert record.state is ApprovalState.SEND_UNKNOWN
    with pytest.raises(TradeCompletionRejected) as retry:
        send_approval(prepared, ctx)
    assert retry.value.code == "SEND_UNKNOWN_REQUIRES_RECONCILIATION"
    reconciled = reconcile_unknown_send(prepared.record.request_id, ctx, transport)
    assert reconciled.state is ApprovalState.AWAITING_OPERATOR_REPLY
    assert reconciled.send_outcome == SendOutcome.SENT.value


def test_crash_partial_commit_and_restart_replay() -> None:
    store = InMemoryApprovalStore()
    store.crash_before_commit = True
    ctx = context(store=store)
    with pytest.raises(TradeCompletionRejected) as crash:
        detect_and_prepare(observation(), ctx)
    assert crash.value.code == "PERSISTENCE_CRASH_BEFORE_COMMIT"
    store = InMemoryApprovalStore()
    store.partial_commit = True
    ctx = context(store=store)
    with pytest.raises(TradeCompletionRejected) as partial:
        detect_and_prepare(observation(), ctx)
    assert partial.value.code == "PARTIAL_PERSISTENCE_FAILURE"
    ctx, prepared = _ready()
    ingest_reply(
        prepared,
        ctx,
        raw_body=approval_body(prepared),
        from_header="Operator <operator@example.invalid>",
        authenticated_sender=SENDER,
        receiver_auth_ok=True,
        message_id="<restart@example.invalid>",
        source_digest=prepared.idea.source_content_digest,
    )
    replay, instruction = ingest_reply(
        prepared,
        ctx,
        raw_body=approval_body(prepared),
        from_header="Operator <operator@example.invalid>",
        authenticated_sender=SENDER,
        receiver_auth_ok=True,
        message_id="<restart@example.invalid>",
        source_digest=prepared.idea.source_content_digest,
    )
    assert replay.decision == "APPROVE"
    assert instruction is None
    assert ctx.store.durable is False
    crashed = InMemoryApprovalStore()
    crashed.crash_after_approval = True
    ctx = context(store=crashed)
    prepared = detect_and_prepare(observation(), ctx)
    send_approval(prepared, ctx)
    with pytest.raises(TradeCompletionRejected) as after:
        ingest_reply(
            prepared,
            ctx,
            raw_body=approval_body(prepared),
            from_header="Operator <operator@example.invalid>",
            authenticated_sender=SENDER,
            receiver_auth_ok=True,
            message_id="<crash-after@example.invalid>",
            source_digest=prepared.idea.source_content_digest,
        )
    assert after.value.code == "CRASH_AFTER_APPROVAL"
    recovered = ctx.store.get(prepared.record.request_id)
    assert recovered is not None
    assert recovered.state is ApprovalState.APPROVED


def test_concurrent_approvals_do_not_both_win() -> None:
    ctx, prepared = _ready()
    results: list[str] = []

    def worker(message_id: str) -> None:
        try:
            ingest_reply(
                prepared,
                ctx,
                raw_body=approval_body(prepared),
                from_header="Operator <operator@example.invalid>",
                authenticated_sender=SENDER,
                receiver_auth_ok=True,
                message_id=message_id,
                source_digest=prepared.idea.source_content_digest,
            )
            results.append("WIN")
        except TradeCompletionRejected:
            results.append("LOSE")

    first = threading.Thread(target=worker, args=("<c1@example.invalid>",))
    second = threading.Thread(target=worker, args=("<c2@example.invalid>",))
    first.start()
    second.start()
    first.join()
    second.join()
    assert results.count("WIN") == 1
    assert results.count("LOSE") == 1


def test_unapproved_handoff_and_duplicate_idea_are_refused() -> None:
    ctx = context()
    prepared = detect_and_prepare(observation(), ctx)
    send_approval(prepared, ctx)
    with pytest.raises(TradeCompletionRejected) as publish:
        publish_handoff(
            None,  # type: ignore[arg-type]
            ctx,
            prepared.record.request_id,
        )
    assert publish.value.code == "OPERATOR_APPROVAL_REQUIRED"
    duplicate = detect_and_prepare(observation(), ctx)
    assert duplicate.record.request_id == prepared.record.request_id
    ctx = context()
    prepared = detect_and_prepare(observation(target_text="$12"), ctx)
    send_approval(prepared, ctx)
    record, instruction = ingest_reply(
        prepared,
        ctx,
        raw_body=approval_body(prepared, TARGET_1="12", TARGET_2="13.00"),
        from_header="Operator <operator@example.invalid>",
        authenticated_sender=SENDER,
        receiver_auth_ok=True,
        message_id="<prov@example.invalid>",
        source_digest=prepared.idea.source_content_digest,
    )
    assert instruction is not None
    assert instruction.take_profit_targets[0].provenance.value == "STATSEDGE_SOURCE"
    assert instruction.take_profit_targets[1].provenance.value == "OPERATOR_SUPPLIED"
    snapshot = ctx.store.snapshot()
    restored = InMemoryApprovalStore()
    restored.restore(snapshot)
    replay_ctx = context(store=restored)
    replay, second = ingest_reply(
        prepared,
        replay_ctx,
        raw_body=approval_body(prepared, TARGET_1="12", TARGET_2="13.00"),
        from_header="Operator <operator@example.invalid>",
        authenticated_sender=SENDER,
        receiver_auth_ok=True,
        message_id="<prov@example.invalid>",
        source_digest=prepared.idea.source_content_digest,
    )
    assert replay.decision == "APPROVE"
    assert second is None
    disable_offline_test_workflow()
    with pytest.raises(TradeCompletionRejected) as gated:
        consume_once(
            instruction,
            replay_ctx,
            prepared.record.request_id,
            campaign_id="camp",
            account_id="acct",
            session_id="sess",
        )
    assert gated.value.code == "TRADE_COMPLETION_EMAIL_WORKFLOW_DISABLED"
    del record


def test_workflow_disabled_without_offline_override() -> None:
    disable_offline_test_workflow()
    ctx = context()
    disable_offline_test_workflow()
    with pytest.raises(TradeCompletionRejected) as caught:
        detect_and_prepare(observation(), ctx)
    assert caught.value.code == "TRADE_COMPLETION_EMAIL_WORKFLOW_DISABLED"
