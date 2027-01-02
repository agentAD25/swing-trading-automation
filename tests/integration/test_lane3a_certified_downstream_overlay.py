"""Isolated overlay against certified Lane 4A v8 and Lane 2A. Not operational."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from email.message import EmailMessage

import pytest

if os.getenv("LANE3A_CERTIFIED_OVERLAY", "") == "1":
    from tests.integration.lane3a_certified_overlay import install_certified_overlay

    install_certified_overlay()

from sqlalchemy import create_engine, text
from sqlalchemy.engine.url import make_url
from sqlalchemy.pool import NullPool

from swingtrade.lane3a.durability import admit_completed_instruction
from swingtrade.lane3a.gate import disable_offline_test_workflow
from swingtrade.lane3a.lane2a_handoff import publish_completed_instruction_handoff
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
from swingtrade.lane4a.types import CONTRACT_VERSION
from tests.integration.lane4a_postgres_support import truncate_lane4a
from tests.integration.test_lane3a_downstream_postgres import ACCOUNT, CAMPAIGN, _grant
from tests.unit.lane3a_support import SENDER, approval_body, context
from tests.unit.test_lane3a_uso_incomplete import AUTH, FINGERPRINT, RECEIVED

pytestmark = pytest.mark.skipif(
    os.getenv("LANE3A_CERTIFIED_OVERLAY", "") != "1",
    reason="certified downstream overlay is NOT_RUN",
)


def _engine():
    raw = os.getenv("LANE4A_DISPOSABLE_POSTGRES_URL", "")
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
    message["Message-ID"] = "<aapl-overlay@example.invalid>"
    message["From"] = "Desk <research@statsedge.example>"
    message["Subject"] = "AAPL incomplete"
    message["Authentication-Results"] = AUTH
    message.set_content(
        "Here's my exact buy in $AAPL. Buy $10.00.\n"
        "Stop and target are withheld pending member details.\n"
    )
    return message.as_bytes()


def test_certified_overlay_publisher_does_not_invent_identities(pg_engine) -> None:
    disable_offline_test_workflow()
    assert CONTRACT_VERSION.startswith("lane4a.trade_completion.")
    ctx = context(campaign_id=CAMPAIGN)
    intake = intake_authenticated_instruction(
        _mime(),
        ctx,
        source_instruction_id="aapl_overlay",
        source_fingerprint=FINGERPRINT,
        source_received_at=RECEIVED,
        sender="lane3a-sender@example.invalid",
        engine=pg_engine,
    )
    assert intake.prepared is not None
    send_bounded_request(intake.prepared, ctx, engine=pg_engine)
    result = accept_authenticated_reply(
        intake.prepared,
        ctx,
        raw_body=approval_body(
            intake.prepared,
            SYMBOL="AAPL",
            SIDE="BUY",
            ENTRY_LIMIT="10.00",
            SOURCE_CONTENT_DIGEST=intake.idea.source_content_digest,
            SOURCE_INSTRUCTION_ID="aapl_overlay",
            VALID_UNTIL="2026-12-28T20:00:00+00:00",
            CAMPAIGN_ID=CAMPAIGN,
        ),
        from_header="Operator <operator@example.invalid>",
        authenticated_sender=SENDER,
        receiver_auth_ok=True,
        message_id="<aapl-overlay-approve@example.invalid>",
        account_id="acct_offline",
        engine=pg_engine,
    )
    assert result.instruction is not None
    recorded = datetime.fromtimestamp(ctx.now, tz=UTC)
    grant: OperationalGrant = _grant()
    try:
        admitted = admit_completed_instruction(
            pg_engine,
            intake.prepared.record.request_id,
            grant=grant,
            recorded_at=recorded,
            event_id="event_aapl_overlay",
            max_notional="500",
            authorization_ref="auth_aapl_overlay",
        )
    except Exception as error:
        published = publish_completed_instruction_handoff(
            result.instruction,
            account_id=ACCOUNT,
            approval_receipt_digest=result.instruction.source_content_digest,
            admission=None,
            now=recorded,
        )
        assert published.durable_admission_id == ""
        assert published.broker_authorization is False
        assert "PROTECTION_UNSUPPORTED" in str(error) or getattr(error, "code", "") in {
            "PROTECTION_UNSUPPORTED",
            "DURABLE_ADMISSION_REQUIRED",
        }
        return
    admission = getattr(admitted, "admission", admitted)
    published = publish_completed_instruction_handoff(
        result.instruction,
        account_id=ACCOUNT,
        approval_receipt_digest=result.instruction.source_content_digest,
        admission=admission,
        now=recorded,
    )
    assert published.durable_admission_id == admission.handoff_id
    assert published.broker_authorization is False
    assert published.live_denied is True
