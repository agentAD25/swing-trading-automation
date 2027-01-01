"""Disposable PostgreSQL Lane 3A production-path durability. Not operational."""

from __future__ import annotations

import os
from email.message import EmailMessage

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine.url import make_url
from sqlalchemy.pool import NullPool

from swingtrade.lane3a.durability import reconstruct_request
from swingtrade.lane3a.gate import disable_offline_test_workflow
from swingtrade.lane3a.production_path import (
    accept_authenticated_reply,
    intake_authenticated_instruction,
    send_bounded_request,
)
from swingtrade.lane4a.install import apply_canonical_and_lane4a, assert_disposable_client_url
from swingtrade.lane4a.types import ApprovalState
from tests.integration.lane4a_postgres_support import truncate_lane4a
from tests.unit.lane3a_support import SENDER, approval_body, context
from tests.unit.test_lane3a_uso_incomplete import AUTH, FINGERPRINT, RECEIVED, SUBJECT, USO_PREVIEW

URL_ENV = "LANE4A_DISPOSABLE_POSTGRES_URL"


def _engine():
    raw = os.getenv(URL_ENV, "")
    if raw == "":
        pytest.skip("Lane 4A disposable PostgreSQL URL is unset; real execution is NOT_RUN")
    parsed = make_url(raw)
    if parsed.host != "127.0.0.1" or parsed.port in {5432, 5433, 55433}:
        raise AssertionError("disposable target refused")
    if parsed.database in {"swingtrade_receipt_dev", "swingtrade_receipt_test", "postgres"}:
        raise AssertionError("operational database refused")
    assert_disposable_client_url(raw)
    return create_engine(raw, poolclass=NullPool, future=True)


@pytest.fixture(scope="module")
def pg_engine():
    engine = _engine()
    with engine.begin() as connection:
        exists = connection.execute(
            text("SELECT to_regclass('public.lane4a_approval_requests')")
        ).scalar()
        if exists is None:
            apply_canonical_and_lane4a(connection)
    yield engine
    engine.dispose()


@pytest.fixture(autouse=True)
def _isolate(pg_engine):
    disable_offline_test_workflow()
    truncate_lane4a(pg_engine)
    yield
    disable_offline_test_workflow()


def _mime(subject: str, body: str, message_id: str) -> bytes:
    message = EmailMessage()
    message["Message-ID"] = message_id
    message["From"] = "Desk <research@statsedge.example>"
    message["Subject"] = subject
    message["Authentication-Results"] = AUTH
    message.set_content(body)
    return message.as_bytes()


def test_uso_request_reply_restart_and_reject_are_durable(pg_engine) -> None:
    ctx = context()
    raw = _mime(SUBJECT, USO_PREVIEW, "<uso-pg@example.invalid>")
    intake = intake_authenticated_instruction(
        raw,
        ctx,
        source_instruction_id="uso_pg",
        source_fingerprint=FINGERPRINT,
        source_received_at=RECEIVED,
        sender="lane3a-sender@example.invalid",
        engine=pg_engine,
    )
    assert intake.prepared is not None
    assert intake.durable is not None
    after_request = reconstruct_request(pg_engine, intake.prepared.record.request_id)
    assert after_request.source_instruction_id == "uso_pg"
    send_bounded_request(intake.prepared, ctx, engine=pg_engine)
    after_send = reconstruct_request(pg_engine, intake.prepared.record.request_id)
    assert after_send.source_instruction_id == "uso_pg"
    duplicate = intake_authenticated_instruction(
        raw,
        ctx,
        source_instruction_id="uso_pg",
        source_fingerprint=FINGERPRINT,
        source_received_at=RECEIVED,
        sender="lane3a-sender@example.invalid",
        engine=pg_engine,
    )
    assert duplicate.prepared is not None
    assert duplicate.prepared.record.request_id == intake.prepared.record.request_id
    body = approval_body(
        intake.prepared,
        SYMBOL="USO",
        SIDE="BUY",
        DECISION="REJECT",
        SOURCE_CONTENT_DIGEST=intake.idea.source_content_digest,
        SOURCE_INSTRUCTION_ID="uso_pg",
        VALID_UNTIL="2026-12-28T20:00:00+00:00",
    )
    result = accept_authenticated_reply(
        intake.prepared,
        ctx,
        raw_body=body,
        from_header="Operator <operator@example.invalid>",
        authenticated_sender=SENDER,
        receiver_auth_ok=True,
        message_id="<uso-pg-reject@example.invalid>",
        account_id="acct_offline",
        engine=pg_engine,
    )
    assert result.decision == "REJECT"
    assert result.instruction is None
    restarted = reconstruct_request(pg_engine, intake.prepared.record.request_id)
    assert restarted.approval_state is ApprovalState.APPROVAL_REJECTED
    assert restarted.source_instruction_id == "uso_pg"


def test_approve_restart_preserves_durable_approval(pg_engine) -> None:
    ctx = context()
    raw = _mime(
        "AAPL incomplete",
        "Here's my exact buy in $AAPL. Buy $10.00.\n"
        "Stop and target are withheld pending member details.\n",
        "<aapl-pg@example.invalid>",
    )
    intake = intake_authenticated_instruction(
        raw,
        ctx,
        source_instruction_id="aapl_pg",
        source_fingerprint=FINGERPRINT,
        source_received_at=RECEIVED,
        sender="lane3a-sender@example.invalid",
        engine=pg_engine,
    )
    assert intake.prepared is not None
    send_bounded_request(intake.prepared, ctx, engine=pg_engine)
    body = approval_body(
        intake.prepared,
        SYMBOL=intake.idea.instrument.value or "AAPL",
        SIDE=intake.idea.side.value or "BUY",
        ENTRY_LIMIT=intake.idea.entry.value or "10.00",
        SOURCE_CONTENT_DIGEST=intake.idea.source_content_digest,
        SOURCE_INSTRUCTION_ID="aapl_pg",
        VALID_UNTIL="2026-12-28T20:00:00+00:00",
    )
    result = accept_authenticated_reply(
        intake.prepared,
        ctx,
        raw_body=body,
        from_header="Operator <operator@example.invalid>",
        authenticated_sender=SENDER,
        receiver_auth_ok=True,
        message_id="<aapl-pg-approve@example.invalid>",
        account_id="acct_offline",
        engine=pg_engine,
    )
    assert result.decision == "APPROVE"
    assert result.instruction is not None
    assert result.handoff is not None
    assert result.broker_authorization is False
    restarted = reconstruct_request(pg_engine, intake.prepared.record.request_id)
    assert restarted.approval_state is ApprovalState.APPROVAL_ACCEPTED
    assert restarted.attended_confirmed is True
    assert restarted.source_content_digest == intake.idea.source_content_digest
