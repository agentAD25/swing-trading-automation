"""Disposable PostgreSQL Lane 4A durability tests. Operational DBs are refused."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from swingtrade.lane4a.admission import admit_handoff, evaluate_eligibility
from swingtrade.lane4a.broker import (
    protection_is_active,
    reconcile_handoff,
    record_broker_observation,
    record_protection_acceptance,
    record_time_exit_due,
)
from swingtrade.lane4a.errors import (
    TradeCompletionDurabilityConflict,
    TradeCompletionDurabilityRejected,
    TradeCompletionDurabilityUnavailable,
)
from swingtrade.lane4a.handoff import (
    claim_handoff,
    consume_handoff,
    note_submission,
    record_unknown_broker_outcome,
    recover_handoff,
)
from swingtrade.lane4a.install import grant_application_role
from swingtrade.lane4a.schema import ProfitTarget
from swingtrade.lane4a.store import (
    accept_approval,
    authenticate_reply,
    bind_economics,
    expire_approval,
    load_request,
    prepare_request,
    record_idea,
    record_reply,
    record_send_intent,
    record_send_outcome,
    revoke_approval,
    supersede_economics,
)
from swingtrade.lane4a.types import FieldProvenance, ProtectionStatus
from tests.integration.lane4a_postgres_support import engine, prepare, truncate_lane4a
from tests.unit.lane4a_support import DIGEST_A, EXPIRES, FINGERPRINT, NOW, grant, revision


@pytest.fixture(scope="module")
def pg_engine():
    eng = engine()
    prepare(eng)
    yield eng
    eng.dispose()


@pytest.fixture(autouse=True)
def _isolate_rows(pg_engine):
    truncate_lane4a(pg_engine)
    yield


def _ids(suffix: str) -> tuple[str, str]:
    return f"idea_{suffix}", f"apr_{suffix}"


def _open_approved(connection, suffix: str, **revision_overrides: object):
    idea, request = _ids(suffix)
    record_idea(
        connection,
        source_instruction_id=idea,
        source_content_digest=DIGEST_A,
        source_fingerprint=FINGERPRINT,
        recorded_at=NOW,
    )
    prepare_request(
        connection,
        approval_request_id=request,
        source_instruction_id=idea,
        source_content_digest=DIGEST_A,
        campaign_id="campaign_paper_001",
        completion_revision=1,
        expires_at=EXPIRES,
    )
    outgoing = f"out_{suffix}"
    record_send_intent(
        connection, request, outgoing_message_id=outgoing, recorded_at=NOW
    )
    record_send_outcome(
        connection,
        request,
        outgoing_message_id=outgoing,
        outcome="SENT",
        recorded_at=NOW,
    )
    record_reply(
        connection,
        request,
        reply_id=f"reply_{suffix}",
        source_content_digest=DIGEST_A,
        recorded_at=NOW,
    )
    authenticate_reply(
        connection, request, reply_id=f"reply_{suffix}", recorded_at=NOW
    )
    frozen = revision(
        source_instruction_id=idea,
        approval_request_id=request,
        **revision_overrides,
    )
    bind_economics(connection, frozen, recorded_at=NOW)
    accept_approval(
        connection, request, economics_digest=frozen.economics_digest, recorded_at=NOW
    )
    return request, frozen


def test_clean_migration_creates_canonical_and_lane4a_tables(pg_engine) -> None:
    with pg_engine.connect() as connection:
        for table in (
            "instruction_receipts",
            "order_intents",
            "outbox_items",
            "lane4a_approval_requests",
            "lane4a_execution_handoffs",
        ):
            found = connection.execute(text(f"SELECT to_regclass('public.{table}')")).scalar()
            assert found == table


def test_valid_admission_writes_outbox_and_does_not_authorize_submission(pg_engine) -> None:
    with pg_engine.begin() as connection:
        request, _frozen = _open_approved(connection, "valid001")
        code = evaluate_eligibility(
            connection, request, grant=grant(), recorded_at=NOW
        )
        assert code == "ELIGIBLE"
        result = admit_handoff(
            connection,
            request,
            grant=grant(),
            recorded_at=NOW,
            event_id="event_valid_001",
        )
        assert result.authorizes_submission is False
        assert result.protection_status == ProtectionStatus.INTENDED.value
        outbox = connection.execute(
            text("SELECT state FROM outbox_items WHERE intent_id = :id"),
            {"id": result.intent_id},
        ).scalar()
        assert outbox == "CREATED"
        assert protection_is_active(connection, result.handoff_id) is False


def test_duplicate_reply_and_duplicate_email_request_replay(pg_engine) -> None:
    with pg_engine.begin() as connection:
        request, _frozen = _open_approved(connection, "dupl0001")
        replay = record_reply(
            connection,
            request,
            reply_id="reply_dupl0001",
            source_content_digest=DIGEST_A,
            recorded_at=NOW,
        )
        assert replay.approval_request_id == request
        again = record_send_intent(
            connection, request, outgoing_message_id="out_dupl0001", recorded_at=NOW
        )
        assert again.approval_request_id == request
        count = connection.execute(
            text("SELECT count(*) FROM lane4a_replies WHERE reply_id = 'reply_dupl0001'")
        ).scalar()
        assert count == 1


def test_changed_economics_requires_new_revision(pg_engine) -> None:
    with pg_engine.begin() as connection:
        request, frozen = _open_approved(connection, "econ0001")
        changed = revision(
            source_instruction_id="idea_econ0001",
            approval_request_id=request,
            entry_limit_price=Decimal("191.00"),
        )
        supersede_economics(
            connection, request, new_revision=changed, recorded_at=NOW
        )
        loaded = load_request(connection, request)
        assert loaded is not None
        assert loaded.revoked is True
        with pytest.raises(TradeCompletionDurabilityRejected) as caught:
            admit_handoff(
                connection,
                request,
                grant=grant(),
                recorded_at=NOW,
                event_id="event_econ_001",
            )
        assert caught.value.code == "APPROVAL_REVOKED"
        assert frozen.economics_digest != changed.economics_digest


def test_expired_and_revoked_approvals_fail_closed(pg_engine) -> None:
    with pg_engine.begin() as connection:
        request, _frozen = _open_approved(connection, "expr0001")
        expire_approval(connection, request, recorded_at=EXPIRES)
        with pytest.raises(TradeCompletionDurabilityRejected) as expired:
            admit_handoff(
                connection,
                request,
                grant=grant(),
                recorded_at=EXPIRES + timedelta(minutes=1),
                event_id="event_expr_001",
            )
        assert expired.value.code == "APPROVAL_EXPIRED"
    with pg_engine.begin() as connection:
        request, _frozen = _open_approved(connection, "revk0001")
        revoke_approval(connection, request, recorded_at=NOW)
        with pytest.raises(TradeCompletionDurabilityRejected) as revoked:
            admit_handoff(
                connection,
                request,
                grant=grant(),
                recorded_at=NOW,
                event_id="event_revk_001",
            )
        assert revoked.value.code == "APPROVAL_REVOKED"


def test_two_approval_consumers_and_two_admissions(pg_engine) -> None:
    with pg_engine.begin() as connection:
        request, _frozen = _open_approved(connection, "conc0001")
        evaluate_eligibility(connection, request, grant=grant(), recorded_at=NOW)
    first = pg_engine.connect()
    second = pg_engine.connect()
    tx1 = first.begin()
    tx2 = second.begin()
    try:
        admit_handoff(
            first, request, grant=grant(), recorded_at=NOW, event_id="event_conc_001"
        )
        second.execute(text("SET LOCAL lock_timeout = '1000ms'"))
        with pytest.raises(
            (
                TradeCompletionDurabilityConflict,
                TradeCompletionDurabilityRejected,
                TradeCompletionDurabilityUnavailable,
            )
        ):
            admit_handoff(
                second,
                request,
                grant=grant(),
                recorded_at=NOW,
                event_id="event_conc_002",
            )
        tx1.commit()
        tx2.rollback()
    finally:
        first.close()
        second.close()
    with pg_engine.begin() as connection:
        count = connection.execute(
            text(
                "SELECT count(*) FROM lane4a_execution_handoffs "
                "WHERE approval_receipt_id IS NOT NULL AND intent_id LIKE 'intent_%'"
            )
        ).scalar()
        assert count >= 1
        loaded = load_request(connection, request)
        assert loaded is not None
        assert loaded.approval_state.value == "HANDOFF_ADMITTED"


def test_outbox_claim_replay_unknown_and_restart(pg_engine) -> None:
    with pg_engine.begin() as connection:
        request, _frozen = _open_approved(connection, "clm00001")
        admitted = admit_handoff(
            connection,
            request,
            grant=grant(),
            recorded_at=NOW,
            event_id="event_clm_001",
        )
        claim = claim_handoff(
            connection, admitted.handoff_id, lease_owner="consumer_a", now=NOW
        )
        assert claim.consumed is False
        note_submission(connection, admitted.handoff_id, lease_owner="consumer_a")
        unknown = record_unknown_broker_outcome(
            connection, admitted.handoff_id, lease_owner="consumer_a"
        )
        assert unknown.broker_state == "UNKNOWN"
        with pytest.raises(TradeCompletionDurabilityRejected) as caught:
            consume_handoff(
                connection,
                admitted.handoff_id,
                lease_owner="consumer_a",
                approval_request_id=request,
            )
        assert caught.value.code == "UNKNOWN_REQUIRES_RECONCILIATION"
    with pg_engine.begin() as connection:
        recovered = recover_handoff(connection, admitted.handoff_id)
        assert recovered["broker_state"] == "UNKNOWN"
        assert recovered["may_resubmit"] is False
        replay = claim_handoff(
            connection,
            admitted.handoff_id,
            lease_owner="consumer_b",
            now=NOW + timedelta(minutes=2),
        )
        assert replay.claim_generation >= 2


def test_partial_fill_protection_and_time_exit(pg_engine) -> None:
    with pg_engine.begin() as connection:
        request, _frozen = _open_approved(connection, "fill0001")
        admitted = admit_handoff(
            connection,
            request,
            grant=grant(),
            recorded_at=NOW,
            event_id="event_fill_001",
        )
        claim_handoff(
            connection, admitted.handoff_id, lease_owner="consumer_fill", now=NOW
        )
        note_submission(connection, admitted.handoff_id, lease_owner="consumer_fill")
        record_broker_observation(
            connection,
            admitted.handoff_id,
            event_id="event_fill_ack",
            broker_status="accepted",
            broker_order_id="brokerorder1",
            fill_quantity="0",
            observed_at="2026-12-24T15:00:00Z",
            outcome="ACKNOWLEDGED",
        )
        record_broker_observation(
            connection,
            admitted.handoff_id,
            event_id="event_fill_part",
            broker_status="partially_filled",
            broker_order_id="brokerorder1",
            fill_quantity="0.4",
            observed_at="2026-12-24T15:01:00Z",
            outcome="FILL",
        )
        record_broker_observation(
            connection,
            admitted.handoff_id,
            event_id="event_fill_full",
            broker_status="filled",
            broker_order_id="brokerorder1",
            fill_quantity="1",
            observed_at="2026-12-24T15:02:00Z",
            outcome="FILL",
        )
        assert protection_is_active(connection, admitted.handoff_id) is False
        record_protection_acceptance(
            connection,
            admitted.handoff_id,
            role="STOP",
            broker_order_id="stoporder01",
            broker_status="accepted",
        )
        record_protection_acceptance(
            connection,
            admitted.handoff_id,
            role="TARGET_1",
            broker_order_id="tgtorder001",
            broker_status="accepted",
        )
        assert protection_is_active(connection, admitted.handoff_id) is True
        record_time_exit_due(connection, admitted.handoff_id, recorded_at=NOW)
        recon = reconcile_handoff(
            connection, admitted.handoff_id, outcome="TERMINAL", recorded_at=NOW
        )
        again = reconcile_handoff(
            connection, admitted.handoff_id, outcome="TERMINAL", recorded_at=NOW
        )
        assert recon == again


def test_missing_grant_live_and_unsupported_envelope(pg_engine) -> None:
    with pg_engine.begin() as connection:
        request, _frozen = _open_approved(connection, "deny0001")
        with pytest.raises(TradeCompletionDurabilityRejected) as missing:
            admit_handoff(
                connection,
                request,
                grant=None,
                recorded_at=NOW,
                event_id="event_deny_001",
            )
        assert missing.value.code == "OPERATIONAL_GRANT_ABSENT"
        with pytest.raises(TradeCompletionDurabilityRejected) as live:
            admit_handoff(
                connection,
                request,
                grant=grant(host="api.alpaca.markets", environment="live"),
                recorded_at=NOW,
                event_id="event_deny_002",
            )
        assert live.value.code == "LIVE_DESTINATION_DENIED"
    with pg_engine.begin() as connection:
        request, _frozen = _open_approved(
            connection,
            "sell0001",
            side="SELL",
            stop_loss_price=Decimal("195.00"),
            targets=(
                ProfitTarget(
                    price=Decimal("180.00"),
                    quantity=Decimal("1"),
                    percent=None,
                    provenance=FieldProvenance.OPERATOR_SUPPLIED,
                ),
            ),
        )
        code = evaluate_eligibility(
            connection, request, grant=grant(), recorded_at=NOW
        )
        assert code == "CAMPAIGN_ENVELOPE_UNSUPPORTED"


def test_rollback_and_unique_indexes(pg_engine) -> None:
    connection = pg_engine.connect()
    tx = connection.begin()
    request, _frozen = _open_approved(connection, "roll0001")
    tx.rollback()
    connection.close()
    with pg_engine.begin() as reader:
        assert load_request(reader, request) is None
        idea, req = _ids("uniq0001")
        record_idea(
            reader,
            source_instruction_id=idea,
            source_content_digest=DIGEST_A,
            source_fingerprint=FINGERPRINT,
            recorded_at=NOW,
        )
        prepare_request(
            reader,
            approval_request_id=req,
            source_instruction_id=idea,
            source_content_digest=DIGEST_A,
            campaign_id="campaign_paper_001",
            completion_revision=1,
            expires_at=EXPIRES,
        )
        with pytest.raises(TradeCompletionDurabilityConflict):
            prepare_request(
                reader,
                approval_request_id="apr_uniq0002",
                source_instruction_id=idea,
                source_content_digest=DIGEST_A,
                campaign_id="campaign_paper_001",
                completion_revision=1,
                expires_at=EXPIRES,
            )


def test_application_role_cannot_delete(pg_engine) -> None:
    with pg_engine.begin() as connection:
        exists = connection.execute(
            text("SELECT 1 FROM pg_roles WHERE rolname = 'lane4a_app'")
        ).scalar()
        if exists is None:
            connection.execute(
                text("CREATE ROLE lane4a_app LOGIN PASSWORD 'lane4a_disposable_only'")
            )
        grant_application_role(connection, "lane4a_app")
        connection.execute(text("SET ROLE lane4a_app"))
        nested = connection.begin_nested()
        with pytest.raises(SQLAlchemyError):
            connection.execute(text("DELETE FROM lane4a_approval_requests"))
        nested.rollback()
        connection.execute(text("RESET ROLE"))


def test_multi_target_fixture_persists_intended_not_accepted(pg_engine) -> None:
    with pg_engine.begin() as connection:
        request, _frozen = _open_approved(
            connection,
            "mult0001",
            targets=(
                ProfitTarget(
                    price=Decimal("196.00"),
                    quantity=Decimal("0.5"),
                    percent=None,
                    provenance=FieldProvenance.OPERATOR_SUPPLIED,
                ),
                ProfitTarget(
                    price=Decimal("200.00"),
                    quantity=Decimal("0.5"),
                    percent=None,
                    provenance=FieldProvenance.OPERATOR_SUPPLIED,
                ),
            ),
        )
        admitted = admit_handoff(
            connection,
            request,
            grant=grant(),
            recorded_at=NOW,
            event_id="event_mult_001",
        )
        rows = connection.execute(
            text(
                "SELECT role, protection_status FROM lane4a_broker_orders "
                "WHERE handoff_id = :id AND role LIKE 'TARGET_%' ORDER BY role"
            ),
            {"id": admitted.handoff_id},
        ).all()
        assert len(rows) == 2
        assert all(row[1] == "INTENDED" for row in rows)
        assert protection_is_active(connection, admitted.handoff_id) is False


def test_email_request_does_not_consume_campaign_allowance(pg_engine) -> None:
    with pg_engine.begin() as connection:
        before = connection.execute(text("SELECT count(*) FROM order_intents")).scalar()
        idea, request = _ids("mail0001")
        record_idea(
            connection,
            source_instruction_id=idea,
            source_content_digest=DIGEST_A,
            source_fingerprint=FINGERPRINT,
            recorded_at=NOW,
        )
        prepare_request(
            connection,
            approval_request_id=request,
            source_instruction_id=idea,
            source_content_digest=DIGEST_A,
            campaign_id="campaign_paper_001",
            completion_revision=1,
            expires_at=EXPIRES,
        )
        after = connection.execute(text("SELECT count(*) FROM order_intents")).scalar()
        assert after == before
