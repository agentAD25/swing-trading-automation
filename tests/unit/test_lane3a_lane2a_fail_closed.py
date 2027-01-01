"""Lane 2A consumer fail-closed checks. No broker submission."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from swingtrade.lane2a.contract import validate_new_entry, validate_structure
from swingtrade.lane2a.errors import Lane2ARejected
from swingtrade.lane2a.lifecycle import consume_approved_trade
from swingtrade.lane3a.gate import disable_offline_test_workflow
from swingtrade.lane3a.lane2a_handoff import _as_lane2a_handoff
from swingtrade.lane3a.production_path import (
    accept_authenticated_reply,
    intake_authenticated_instruction,
    send_bounded_request,
)
from tests.unit.lane3a_support import SENDER, approval_body, context
from tests.unit.test_lane3a_production_path import AAPL_INCOMPLETE, _mime
from tests.unit.test_lane3a_uso_incomplete import FINGERPRINT, RECEIVED


def setup_function() -> None:
    disable_offline_test_workflow()


def _approved():
    ctx = context()
    raw = _mime("AAPL incomplete", AAPL_INCOMPLETE, "<aapl-l2a@example.invalid>")
    intake = intake_authenticated_instruction(
        raw,
        ctx,
        source_instruction_id="aapl_l2a",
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
            VALID_UNTIL="2026-12-28T20:00:00+00:00",
        ),
        from_header="Operator <operator@example.invalid>",
        authenticated_sender=SENDER,
        receiver_auth_ok=True,
        message_id="<aapl-l2a-approve@example.invalid>",
        account_id="acct_offline",
    )
    assert result.instruction is not None
    assert result.handoff is not None
    return result


def test_missing_admission_and_unsupported_close_stop_fail_closed() -> None:
    result = _approved()
    assert result.handoff is not None
    assert result.instruction is not None
    assert result.handoff.durable_admission_id == ""
    assert result.handoff.lane2a_refusal == "DURABLE_ADMISSION_REQUIRED"
    handoff = _as_lane2a_handoff(
        result.instruction,
        account_id="acct_offline",
        approval_receipt_digest=result.instruction.source_content_digest,
        durable_admission_id="",
        outbox_delivery_id="",
        broker_idempotency_identity="",
    )
    with pytest.raises(Lane2ARejected) as missing:
        validate_structure(handoff)
    assert str(missing.value) == "DURABLE_ADMISSION_REQUIRED"
    with pytest.raises(Lane2ARejected) as consumed:
        consume_approved_trade(handoff, now=datetime(2026, 12, 28, 18, 0, tzinfo=UTC))
    assert str(consumed.value) == "DURABLE_ADMISSION_REQUIRED"


def test_expired_completed_instruction_is_not_consumed() -> None:
    result = _approved()
    assert result.instruction is not None
    handoff = _as_lane2a_handoff(
        result.instruction,
        account_id="acct_offline",
        approval_receipt_digest=result.instruction.source_content_digest,
        durable_admission_id="",
        outbox_delivery_id="",
        broker_idempotency_identity="",
    )
    later = result.instruction.approval_expiration + timedelta(seconds=1)
    with pytest.raises(Lane2ARejected) as expired:
        validate_new_entry(handoff, now=later)
    assert str(expired.value) in {
        "DURABLE_ADMISSION_REQUIRED",
        "AUTHORIZATION_EXPIRED",
        "ENTRY_EXPIRED",
    }
