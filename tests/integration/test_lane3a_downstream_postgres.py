"""Disposable PostgreSQL Lane 3A downstream admission. Not operational."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from email.message import EmailMessage

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine.url import make_url
from sqlalchemy.pool import NullPool

from swingtrade.lane3a.durability import admit_completed_instruction, reconstruct_request
from swingtrade.lane3a.gate import disable_offline_test_workflow
from swingtrade.lane3a.production_path import (
    accept_authenticated_reply,
    intake_authenticated_instruction,
    send_bounded_request,
)
from swingtrade.lane4a.admission import OperationalGrant
from swingtrade.lane4a.install import (
    apply_canonical_and_lane4a,
    apply_lane4a_schema,
    assert_disposable_client_url,
)
from swingtrade.lane4a.store import load_economics
from swingtrade.lane4a.types import CONTRACT_VERSION
from tests.integration.lane4a_postgres_support import truncate_lane4a
from tests.unit.lane3a_support import SENDER, approval_body, context
from tests.unit.test_lane3a_uso_incomplete import AUTH, FINGERPRINT, RECEIVED

URL_ENV = "LANE4A_DISPOSABLE_POSTGRES_URL"
BINDING = "ab" * 32
ACCOUNT = "cd" * 32
CAMPAIGN = "campaign_paper_001"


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
        else:
            apply_lane4a_schema(connection)
    yield engine
    engine.dispose()


@pytest.fixture(autouse=True)
def _isolate(pg_engine):
    disable_offline_test_workflow()
    truncate_lane4a(pg_engine)
    yield
    disable_offline_test_workflow()


def _mime() -> bytes:
    message = EmailMessage()
    message["Message-ID"] = "<aapl-down@example.invalid>"
    message["From"] = "Desk <research@statsedge.example>"
    message["Subject"] = "AAPL incomplete"
    message["Authentication-Results"] = AUTH
    message.set_content(
        "Here's my exact buy in $AAPL. Buy $10.00.\n"
        "Stop and target are withheld pending member details.\n"
    )
    return message.as_bytes()


def _grant() -> OperationalGrant:
    return OperationalGrant(
        campaign_id=CAMPAIGN,
        campaign_binding=BINDING,
        account_namespace="account_synthetic",
        account_binding=ACCOUNT,
        environment="alpaca_paper",
        host="paper-api.alpaca.markets",
        session_id="session_paper_001",
        daily_risk_id="risk_paper_000001",
    )


def test_conditional_rules_survive_restart_and_v5_protection_is_unsupported(pg_engine) -> None:
    ctx = context(campaign_id=CAMPAIGN)
    intake = intake_authenticated_instruction(
        _mime(),
        ctx,
        source_instruction_id="aapl_down",
        source_fingerprint=FINGERPRINT,
        source_received_at=RECEIVED,
        sender="lane3a-sender@example.invalid",
        engine=pg_engine,
    )
    assert intake.prepared is not None
    send_bounded_request(intake.prepared, ctx, engine=pg_engine)
    body = approval_body(
        intake.prepared,
        SYMBOL="AAPL",
        SIDE="BUY",
        ENTRY_LIMIT="10.00",
        SOURCE_CONTENT_DIGEST=intake.idea.source_content_digest,
        SOURCE_INSTRUCTION_ID="aapl_down",
        VALID_UNTIL="2026-12-28T20:00:00+00:00",
        HOLDING_PERIOD="3",
        HOLDING_UNIT="TRADING_SESSION",
        CONDITION="POSITION_STILL_OPEN",
        CLOSE_BY_DATE="2026-12-31",
        CAMPAIGN_ID=CAMPAIGN,
    )
    result = accept_authenticated_reply(
        intake.prepared,
        ctx,
        raw_body=body,
        from_header="Operator <operator@example.invalid>",
        authenticated_sender=SENDER,
        receiver_auth_ok=True,
        message_id="<aapl-down-approve@example.invalid>",
        account_id="acct_offline",
        engine=pg_engine,
    )
    assert result.instruction is not None
    restarted = reconstruct_request(pg_engine, intake.prepared.record.request_id)
    with pg_engine.connect() as connection:
        economics = load_economics(
            connection, intake.prepared.record.request_id, restarted.completion_revision
        )
    assert economics is not None
    rules = economics["canonical_economics"]["time_rules"]
    kinds = {item["kind"] for item in rules}
    assert "EXIT_AFTER_MAX_HOLDING" in kinds
    assert "EVALUATE_CONDITION_AT" in kinds
    recorded = datetime.fromtimestamp(ctx.now, tz=UTC)
    if CONTRACT_VERSION == "lane4a.trade_completion.5":
        with pytest.raises(Exception) as caught:
            admit_completed_instruction(
                pg_engine,
                intake.prepared.record.request_id,
                grant=_grant(),
                recorded_at=recorded,
                event_id="event_aapl_down",
                max_notional="500",
                authorization_ref="auth_aapl_down",
            )
        assert "PROTECTION_UNSUPPORTED" in str(caught.value) or getattr(
            caught.value, "code", ""
        ) == "PROTECTION_UNSUPPORTED"
        assert result.handoff is not None
        assert result.handoff.durable_admission_id == ""
        assert result.handoff.lane2a_refusal == "DURABLE_ADMISSION_REQUIRED"
    else:
        admitted = admit_completed_instruction(
            pg_engine,
            intake.prepared.record.request_id,
            grant=_grant(),
            recorded_at=recorded,
            event_id="event_aapl_down",
            max_notional="500",
            authorization_ref="auth_aapl_down",
        )
        admission = getattr(admitted, "admission", admitted)
        assert admission.handoff_id
        assert admission.intent_id
        assert admission.client_order_id
        assert admission.authorizes_submission is False
        from swingtrade.lane3a.lane2a_handoff import publish_completed_instruction_handoff

        published = publish_completed_instruction_handoff(
            result.instruction,
            account_id=ACCOUNT,
            approval_receipt_digest=result.instruction.source_content_digest,
            admission=admission,
            now=recorded,
        )
        assert published.durable_admission_id == admission.handoff_id
        assert published.outbox_delivery_id == admission.intent_id
        assert published.broker_idempotency_identity == admission.client_order_id
        assert published.broker_authorization is False
        assert published.lane2a_structure_valid is True
        from swingtrade.lane2a.contract import validate_structure
        from swingtrade.lane2a.errors import Lane2ARejected
        from swingtrade.lane2a.lifecycle import consume_approved_trade
        from swingtrade.lane3a.lane2a_handoff import _as_lane2a_handoff

        handoff = _as_lane2a_handoff(
            result.instruction,
            account_id=ACCOUNT,
            approval_receipt_digest=result.instruction.source_content_digest,
            durable_admission_id=admission.handoff_id,
            outbox_delivery_id=admission.intent_id,
            broker_idempotency_identity=admission.client_order_id,
        )
        validate_structure(handoff)
        from dataclasses import replace

        with pytest.raises(Lane2ARejected) as wrong_account:
            validate_structure(replace(handoff, account_id=""))
        assert str(wrong_account.value) == "CAMPAIGN_IDENTITY_REQUIRED"
        with pytest.raises(Lane2ARejected) as wrong_campaign:
            validate_structure(replace(handoff, campaign_id=""))
        assert str(wrong_campaign.value) == "CAMPAIGN_IDENTITY_REQUIRED"
        with pytest.raises(Lane2ARejected) as altered_stop:
            validate_structure(
                replace(handoff, stop_loss_price=handoff.entry_limit_price)
            )
        assert str(altered_stop.value) == "STOP_NOT_PROTECTIVE"
        with pytest.raises(Lane2ARejected) as altered_target:
            validate_structure(
                replace(
                    handoff,
                    take_profit_targets=(
                        replace(
                            handoff.take_profit_targets[0],
                            price=handoff.entry_limit_price,
                        ),
                    ),
                )
            )
        assert str(altered_target.value) in {
            "TARGET_NOT_PROFITABLE",
            "TARGET_REQUIRED",
        }
        try:
            consume_approved_trade(handoff, now=recorded)
            raise AssertionError("protected consume must fail closed")
        except Lane2ARejected as rejected:
            assert str(rejected) in {
                "PROTECTIVE_EXIT_UNAUTHORIZED",
                "ENTRY_NOT_ELIGIBLE",
                "EXIT_NOT_ELIGIBLE",
                "TIMED_EXIT_UNAUTHORIZED",
            }
        try:
            consume_approved_trade(handoff, now=recorded)
            raise AssertionError("duplicate consume must fail closed")
        except Lane2ARejected as duplicate:
            assert str(duplicate) in {
                "PROTECTIVE_EXIT_UNAUTHORIZED",
                "ENTRY_NOT_ELIGIBLE",
                "EXIT_NOT_ELIGIBLE",
                "TIMED_EXIT_UNAUTHORIZED",
            }
