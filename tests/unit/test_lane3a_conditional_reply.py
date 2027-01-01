"""Conditional economics, quoted Gmail replies, and USO completion cases."""

from __future__ import annotations

import pytest

from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.gate import disable_offline_test_workflow
from swingtrade.lane3a.production_path import (
    accept_authenticated_reply,
    intake_authenticated_instruction,
    send_bounded_request,
)
from swingtrade.lane3a.reply import parse_operator_reply
from tests.unit.lane3a_support import SENDER, approval_body, context
from tests.unit.test_lane3a_production_path import AAPL_INCOMPLETE, _mime
from tests.unit.test_lane3a_uso_incomplete import FINGERPRINT, RECEIVED, SUBJECT, USO_PREVIEW


def setup_function() -> None:
    disable_offline_test_workflow()


def _ready_aapl():
    ctx = context()
    raw = _mime("AAPL incomplete", AAPL_INCOMPLETE, "<aapl-cond@example.invalid>")
    intake = intake_authenticated_instruction(
        raw,
        ctx,
        source_instruction_id="aapl_cond",
        source_fingerprint=FINGERPRINT,
        source_received_at=RECEIVED,
        sender="lane3a-sender@example.invalid",
    )
    assert intake.prepared is not None
    send_bounded_request(intake.prepared, ctx)
    return ctx, intake


def test_gmail_quoted_history_does_not_block_authored_approval() -> None:
    ctx, intake = _ready_aapl()
    assert intake.prepared is not None
    authored = approval_body(
        intake.prepared,
        SOURCE_CONTENT_DIGEST=intake.idea.source_content_digest,
        SOURCE_INSTRUCTION_ID=intake.idea.source_instruction_id,
        SYMBOL=intake.idea.instrument.value or "AAPL",
        SIDE=intake.idea.side.value or "BUY",
        ENTRY_LIMIT=intake.idea.entry.value or "10.00",
        VALID_UNTIL="2026-12-28T20:00:00+00:00",
    )
    quoted = (
        authored
        + "\nOn Mon, Dec 28, 2026 at 1:00 PM Operator wrote:\n"
        + "> PAPER_ONLY=True\n> REQUEST_ID=old\n"
    )
    parsed = parse_operator_reply(
        quoted,
        from_header="Operator <operator@example.invalid>",
        authenticated_sender=SENDER,
        receiver_auth_ok=True,
        authorized_senders=frozenset({SENDER}),
        message_id="<quoted-ok@example.invalid>",
    )
    assert parsed.decision == "APPROVE"
    result = accept_authenticated_reply(
        intake.prepared,
        ctx,
        raw_body=quoted,
        from_header="Operator <operator@example.invalid>",
        authenticated_sender=SENDER,
        receiver_auth_ok=True,
        message_id="<quoted-ok@example.invalid>",
        account_id="acct_offline",
    )
    assert result.decision == "APPROVE"
    assert result.instruction is not None
    assert result.executable is False


def test_supported_holding_and_condition_are_collected() -> None:
    ctx, intake = _ready_aapl()
    assert intake.prepared is not None
    body = approval_body(
        intake.prepared,
        SOURCE_CONTENT_DIGEST=intake.idea.source_content_digest,
        SOURCE_INSTRUCTION_ID=intake.idea.source_instruction_id,
        SYMBOL=intake.idea.instrument.value or "AAPL",
        SIDE=intake.idea.side.value or "BUY",
        ENTRY_LIMIT=intake.idea.entry.value or "10.00",
        VALID_UNTIL="2026-12-31T20:00:00+00:00",
        HOLDING_PERIOD="5",
        HOLDING_UNIT="TRADING_SESSION",
        CONDITION="TARGET_NOT_REACHED",
        CLOSE_BY_DATE="2026-12-31",
        STOP_TRIGGER="LAST",
    )
    result = accept_authenticated_reply(
        intake.prepared,
        ctx,
        raw_body=body,
        from_header="Operator <operator@example.invalid>",
        authenticated_sender=SENDER,
        receiver_auth_ok=True,
        message_id="<cond-ok@example.invalid>",
        account_id="acct_offline",
    )
    assert result.instruction is not None
    kinds = {rule.kind.value for rule in result.instruction.time_rules}
    assert "EXIT_AFTER_MAX_HOLDING" in kinds
    assert "EVALUATE_CONDITION_AT" in kinds
    assert result.instruction.stop_trigger_type == "LAST"
    holding = next(
        rule
        for rule in result.instruction.time_rules
        if rule.kind.value == "EXIT_AFTER_MAX_HOLDING"
    )
    assert holding.session_date == "2027-01-05"
    assert result.executable is False


def test_session_close_stop_is_not_rewritten_as_intraday() -> None:
    ctx, intake = _ready_aapl()
    assert intake.prepared is not None
    body = approval_body(
        intake.prepared,
        SOURCE_CONTENT_DIGEST=intake.idea.source_content_digest,
        SOURCE_INSTRUCTION_ID=intake.idea.source_instruction_id,
        SYMBOL=intake.idea.instrument.value or "AAPL",
        SIDE=intake.idea.side.value or "BUY",
        ENTRY_LIMIT=intake.idea.entry.value or "10.00",
        VALID_UNTIL="2026-12-28T20:00:00+00:00",
        STOP_TRIGGER="CLOSE",
    )
    result = accept_authenticated_reply(
        intake.prepared,
        ctx,
        raw_body=body,
        from_header="Operator <operator@example.invalid>",
        authenticated_sender=SENDER,
        receiver_auth_ok=True,
        message_id="<close-stop@example.invalid>",
        account_id="acct_offline",
    )
    assert result.instruction is not None
    assert result.instruction.stop_trigger_type == "CLOSE"
    assert result.handoff is not None
    assert result.handoff.lane2a_structure_valid is False
    assert result.executable is False


def test_unsupported_indicator_condition_stays_rejected() -> None:
    _ctx, intake = _ready_aapl()
    assert intake.prepared is not None
    body = approval_body(intake.prepared) + "CONDITION=close_if_rsi\n"
    with pytest.raises(TradeCompletionRejected) as caught:
        parse_operator_reply(
            body,
            from_header="Operator <operator@example.invalid>",
            authenticated_sender=SENDER,
            receiver_auth_ok=True,
            authorized_senders=frozenset({SENDER}),
            message_id="<rsi@example.invalid>",
        )
    assert caught.value.code == "UNAPPROVED_CONDITIONAL_EXIT"


def test_uso_request_lists_missing_economics_and_complete_reply_stays_nonexecutable() -> None:
    ctx = context()
    raw = _mime(SUBJECT, USO_PREVIEW, "<uso-complete@example.invalid>")
    intake = intake_authenticated_instruction(
        raw,
        ctx,
        source_instruction_id="uso_complete",
        source_fingerprint=FINGERPRINT,
        source_received_at=RECEIVED,
        sender="lane3a-sender@example.invalid",
    )
    assert intake.prepared is not None
    body_text = intake.prepared.email.body
    assert "USO" in body_text
    assert "MISSING_FIELDS=" in body_text
    assert "holding_period" in body_text
    assert "136.02" not in body_text
    send_bounded_request(intake.prepared, ctx)
    reply = approval_body(
        intake.prepared,
        SYMBOL="USO",
        SIDE="BUY",
        ENTRY_LIMIT="70.00",
        STOP_LOSS="66.00",
        TARGET_1="74.00",
        QUANTITY="1",
        SOURCE_CONTENT_DIGEST=intake.idea.source_content_digest,
        SOURCE_INSTRUCTION_ID="uso_complete",
        VALID_UNTIL="2026-12-28T20:00:00+00:00",
        HOLDING_PERIOD="10",
        HOLDING_UNIT="TRADING_SESSION",
    )
    result = accept_authenticated_reply(
        intake.prepared,
        ctx,
        raw_body=reply,
        from_header="Operator <operator@example.invalid>",
        authenticated_sender=SENDER,
        receiver_auth_ok=True,
        message_id="<uso-complete-reply@example.invalid>",
        account_id="acct_offline",
    )
    assert result.decision == "APPROVE"
    assert result.instruction is not None
    assert result.instruction.instrument == "USO"
    assert result.executable is False
    assert result.broker_authorization is False
    assert result.handoff is not None
    assert result.handoff.lane2a_structure_valid is False


def test_uso_partial_and_expired_replies_fail_closed() -> None:
    ctx = context()
    raw = _mime(SUBJECT, USO_PREVIEW, "<uso-partial@example.invalid>")
    intake = intake_authenticated_instruction(
        raw,
        ctx,
        source_instruction_id="uso_partial",
        source_fingerprint=FINGERPRINT,
        source_received_at=RECEIVED,
        sender="lane3a-sender@example.invalid",
    )
    assert intake.prepared is not None
    send_bounded_request(intake.prepared, ctx)
    partial = approval_body(
        intake.prepared,
        SYMBOL="USO",
        SIDE="BUY",
        ENTRY_LIMIT="",
        SOURCE_CONTENT_DIGEST=intake.idea.source_content_digest,
        SOURCE_INSTRUCTION_ID="uso_partial",
        VALID_UNTIL="2026-12-28T20:00:00+00:00",
    )
    with pytest.raises(TradeCompletionRejected) as missing:
        accept_authenticated_reply(
            intake.prepared,
            ctx,
            raw_body=partial,
            from_header="Operator <operator@example.invalid>",
            authenticated_sender=SENDER,
            receiver_auth_ok=True,
            message_id="<uso-partial-reply@example.invalid>",
            account_id="acct_offline",
        )
    assert missing.value.code == "MISSING_REQUIRED_FIELDS"

    expired_ctx = context()
    expired_raw = _mime(SUBJECT, USO_PREVIEW, "<uso-exp@example.invalid>")
    expired_intake = intake_authenticated_instruction(
        expired_raw,
        expired_ctx,
        source_instruction_id="uso_exp",
        source_fingerprint=FINGERPRINT,
        source_received_at=RECEIVED,
        sender="lane3a-sender@example.invalid",
    )
    assert expired_intake.prepared is not None
    send_bounded_request(expired_intake.prepared, expired_ctx)
    expired_ctx.now = expired_ctx.expires_at
    with pytest.raises(TradeCompletionRejected) as expired:
        accept_authenticated_reply(
            expired_intake.prepared,
            expired_ctx,
            raw_body=approval_body(
                expired_intake.prepared,
                SYMBOL="USO",
                SIDE="BUY",
                SOURCE_CONTENT_DIGEST=expired_intake.idea.source_content_digest,
                SOURCE_INSTRUCTION_ID="uso_exp",
                VALID_UNTIL="2026-12-28T20:00:00+00:00",
            ),
            from_header="Operator <operator@example.invalid>",
            authenticated_sender=SENDER,
            receiver_auth_ok=True,
            message_id="<uso-exp-reply@example.invalid>",
            account_id="acct_offline",
        )
    assert expired.value.code == "APPROVAL_EXPIRED"


def test_calendar_day_holding_rolls_weekend_to_next_session() -> None:
    ctx, intake = _ready_aapl()
    assert intake.prepared is not None
    body = approval_body(
        intake.prepared,
        SOURCE_CONTENT_DIGEST=intake.idea.source_content_digest,
        SOURCE_INSTRUCTION_ID=intake.idea.source_instruction_id,
        SYMBOL=intake.idea.instrument.value or "AAPL",
        SIDE=intake.idea.side.value or "BUY",
        ENTRY_LIMIT=intake.idea.entry.value or "10.00",
        VALID_UNTIL="2026-12-31T20:00:00+00:00",
        HOLDING_PERIOD="5",
        HOLDING_UNIT="CALENDAR_DAY",
    )
    result = accept_authenticated_reply(
        intake.prepared,
        ctx,
        raw_body=body,
        from_header="Operator <operator@example.invalid>",
        authenticated_sender=SENDER,
        receiver_auth_ok=True,
        message_id="<cal-hold@example.invalid>",
        account_id="acct_offline",
    )
    assert result.instruction is not None
    holding = next(
        rule
        for rule in result.instruction.time_rules
        if rule.kind.value == "EXIT_AFTER_MAX_HOLDING"
    )
    assert holding.session_date == "2027-01-04"


def test_uso_amendment_conflict_duplicate_and_unsupported_fail_closed() -> None:
    ctx = context()
    amendment = _mime(
        SUBJECT,
        USO_PREVIEW + "This amendment replaces the prior incomplete plan.\n",
        "<uso-amend@example.invalid>",
    )
    amended = intake_authenticated_instruction(
        amendment,
        ctx,
        source_instruction_id="uso_amend",
        source_fingerprint=FINGERPRINT,
        source_received_at=RECEIVED,
        sender="lane3a-sender@example.invalid",
    )
    assert amended.prepared is None
    assert amended.idea.classification == "REJECTED_AMENDMENT_OR_CANCEL"

    raw = _mime(SUBJECT, USO_PREVIEW, "<uso-matrix@example.invalid>")
    intake = intake_authenticated_instruction(
        raw,
        ctx,
        source_instruction_id="uso_matrix",
        source_fingerprint=FINGERPRINT,
        source_received_at=RECEIVED,
        sender="lane3a-sender@example.invalid",
    )
    assert intake.prepared is not None
    request = intake.prepared.email.body
    assert "quantity" in request
    assert "entry_limit_price" in request
    assert "stop_loss_price" in request
    assert "take_profit_targets" in request
    assert "holding_period" in request
    assert "conditional_exit" in request
    send_bounded_request(intake.prepared, ctx)
    complete = approval_body(
        intake.prepared,
        SYMBOL="USO",
        SIDE="BUY",
        ENTRY_LIMIT="70.00",
        STOP_LOSS="66.00",
        TARGET_1="74.00",
        QUANTITY="1",
        SOURCE_CONTENT_DIGEST=intake.idea.source_content_digest,
        SOURCE_INSTRUCTION_ID="uso_matrix",
        VALID_UNTIL="2026-12-28T20:00:00+00:00",
    )
    with pytest.raises(TradeCompletionRejected) as conflict:
        accept_authenticated_reply(
            intake.prepared,
            ctx,
            raw_body=complete + "DECISION=REJECT\n",
            from_header="Operator <operator@example.invalid>",
            authenticated_sender=SENDER,
            receiver_auth_ok=True,
            message_id="<uso-conflict@example.invalid>",
            account_id="acct_offline",
        )
    assert conflict.value.code == "CONTRADICTORY_INSTRUCTIONS"

    with pytest.raises(TradeCompletionRejected) as unsupported:
        accept_authenticated_reply(
            intake.prepared,
            ctx,
            raw_body=complete + "CONDITION=close_if_rsi\n",
            from_header="Operator <operator@example.invalid>",
            authenticated_sender=SENDER,
            receiver_auth_ok=True,
            message_id="<uso-rsi@example.invalid>",
            account_id="acct_offline",
        )
    assert unsupported.value.code == "UNAPPROVED_CONDITIONAL_EXIT"

    with pytest.raises(TradeCompletionRejected) as revision:
        accept_authenticated_reply(
            intake.prepared,
            ctx,
            raw_body=approval_body(
                intake.prepared,
                SYMBOL="USO",
                SIDE="BUY",
                ENTRY_LIMIT="70.00",
                STOP_LOSS="66.00",
                TARGET_1="74.00",
                QUANTITY="1",
                COMPLETION_REVISION="2",
                SOURCE_CONTENT_DIGEST=intake.idea.source_content_digest,
                SOURCE_INSTRUCTION_ID="uso_matrix",
                VALID_UNTIL="2026-12-28T20:00:00+00:00",
            ),
            from_header="Operator <operator@example.invalid>",
            authenticated_sender=SENDER,
            receiver_auth_ok=True,
            message_id="<uso-rev@example.invalid>",
            account_id="acct_offline",
        )
    assert revision.value.code == "REVISION_CONFLICT"

    first = accept_authenticated_reply(
        intake.prepared,
        ctx,
        raw_body=complete,
        from_header="Operator <operator@example.invalid>",
        authenticated_sender=SENDER,
        receiver_auth_ok=True,
        message_id="<uso-dup@example.invalid>",
        account_id="acct_offline",
    )
    assert first.decision == "APPROVE"
    assert first.executable is False
    replay = accept_authenticated_reply(
        intake.prepared,
        ctx,
        raw_body=complete,
        from_header="Operator <operator@example.invalid>",
        authenticated_sender=SENDER,
        receiver_auth_ok=True,
        message_id="<uso-dup@example.invalid>",
        account_id="acct_offline",
    )
    assert replay.instruction is None
    duplicate = intake_authenticated_instruction(
        raw,
        ctx,
        source_instruction_id="uso_matrix",
        source_fingerprint=FINGERPRINT,
        source_received_at=RECEIVED,
        sender="lane3a-sender@example.invalid",
    )
    assert duplicate.prepared is not None
    assert duplicate.prepared.record.request_id == intake.prepared.record.request_id
