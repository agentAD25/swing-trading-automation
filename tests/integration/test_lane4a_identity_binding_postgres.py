"""Disposable PostgreSQL identity binding against the certified Lane 2 producer."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import text

from swingtrade.execution_ledger_paper import PaperIntent, record_paper_intent
from swingtrade.lane4a.accounting import FillEvent
from swingtrade.lane4a.admission import admit_handoff, evaluate_eligibility, load_existing_admission
from swingtrade.lane4a.consumer import (
    admit_protected_developmental_handoff,
    persist_fill_event,
    persist_pre_dispatch,
    persist_unknown,
    read_position_accounting,
    reconstruct_fresh_process_lifecycle_view,
    require_existing_admission,
)
from swingtrade.lane4a.digest import canonical_token
from swingtrade.lane4a.errors import TradeCompletionDurabilityRejected
from swingtrade.lane4a.handoff import claim_handoff, recover_handoff
from swingtrade.lane4a.identity import (
    AUTHORITATIVE_BROKER,
    HISTORICAL_WRITER_TOKEN,
    writer_client_order_id,
)
from swingtrade.lane4a.store import load_request
from swingtrade.lane4a.types import CONTRACT_VERSION
from tests.integration.lane4a_postgres_support import engine, prepare, truncate_lane4a
from tests.integration.test_lane4a_postgres import _open_approved
from tests.unit.lane4a_support import ACCOUNT, NOW, grant

LANE2_PRODUCER = Path(r"D:\SwingTrade\lane2-dc776a96-readonly")
LANE2_COMMIT = "dc776a96eb5ea22fd259819e4d9abd606f89989b"
LANE2_TREE = "f79e323cbd9c8ac7a9d41cd3b87fe4830b5f0b0e"
ROOT = Path(__file__).resolve().parents[2]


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


def _producer_sha() -> tuple[str, str]:
    commit = subprocess.check_output(
        ["git", "-C", str(LANE2_PRODUCER), "rev-parse", "HEAD"],
        text=True,
    ).strip()
    tree = subprocess.check_output(
        ["git", "-C", str(LANE2_PRODUCER), "rev-parse", "HEAD^{tree}"],
        text=True,
    ).strip()
    return commit, tree


def _run_certified_producer(client_order_id: str) -> dict[str, object]:
    commit, tree = _producer_sha()
    assert commit == LANE2_COMMIT
    assert tree == LANE2_TREE
    script = r"""
import json
import sys
from datetime import UTC, datetime
from decimal import Decimal

from swingtrade.alpaca_paper_broker_read import BrokerReadError
from swingtrade.alpaca_paper_broker_serialize import serialize_simple_limit_day
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_observations import parse_individual_order
from swingtrade.alpaca_paper_order_sim import broker_client_order_id

client_order_id = sys.argv[1]
result = {"client_order_id": client_order_id}
try:
    body = serialize_simple_limit_day(
        symbol="AAPL",
        quantity=Decimal("1"),
        side="BUY",
        limit_price=Decimal("190.50"),
        client_order_id=client_order_id,
    )
    result["serialize"] = "ACCEPTED"
    result["serialized_client_order_id"] = body["client_order_id"]
except GrantError as exc:
    result["serialize"] = str(exc)
observed = datetime(2026, 12, 24, 15, 0, tzinfo=UTC)
payload = {
    "id": "broker0001",
    "client_order_id": client_order_id,
    "symbol": "AAPL",
    "side": "buy",
    "type": "limit",
    "time_in_force": "day",
    "qty": "1",
    "filled_qty": "0",
    "status": "accepted",
    "created_at": "2026-12-24T14:30:00Z",
    "updated_at": "2026-12-24T14:31:00Z",
}
try:
    parsed = parse_individual_order(
        payload,
        route="order_client",
        lookup_identity=client_order_id,
        observed_at=observed,
        session_id="session_paper_001",
        campaign_id="campaign_paper_001",
        account_id="account_synthetic",
    )
    result["parse"] = "ACCEPTED"
    result["parsed_client_order_id"] = parsed.client_order_id
except BrokerReadError as exc:
    result["parse"] = str(exc)
suffix = client_order_id[5:] if client_order_id.startswith("lane2") else "rejected"
try:
    result["producer_helper"] = broker_client_order_id(suffix)
except GrantError as exc:
    result["producer_helper"] = str(exc)
print(json.dumps(result))
"""
    env = os.environ.copy()
    env["PYTHONPATH"] = str(LANE2_PRODUCER / "src")
    completed = subprocess.run(
        [sys.executable, "-c", script, client_order_id],
        check=False,
        capture_output=True,
        text=True,
        env=env,
        cwd=str(LANE2_PRODUCER),
    )
    if completed.returncode != 0:
        raise AssertionError(completed.stderr or completed.stdout)
    payload = json.loads(completed.stdout)
    assert isinstance(payload, dict)
    return payload


def _admit(connection, suffix: str):
    request, frozen = _open_approved(connection, suffix)
    admitted = admit_handoff(
        connection, request, grant=grant(), recorded_at=NOW, event_id=f"event_{suffix}"
    )
    return request, frozen, admitted


def test_new_admission_identity_is_accepted_by_certified_lane2_producer(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, _frozen, admitted = _admit(connection, "idbind01")
        assert CONTRACT_VERSION == "lane4a.trade_completion.7"
        assert admitted.client_order_id.startswith("lane2")
        assert admitted.writer_client_order_id.startswith("client_")
        assert admitted.client_order_id != admitted.writer_client_order_id
        assert admitted.identity_class == AUTHORITATIVE_BROKER
        assert admitted.authorizes_submission is False
        stored = connection.execute(
            text(
                "SELECT client_order_id, broker_idempotency_identity "
                "FROM lane4a_execution_handoffs WHERE handoff_id = :id"
            ),
            {"id": admitted.handoff_id},
        ).mappings().one()
        intent_payload = connection.execute(
            text("SELECT canonical_intent FROM order_intents WHERE intent_id = :id"),
            {"id": admitted.intent_id},
        ).scalar_one()
        if isinstance(intent_payload, str):
            intent_payload = json.loads(intent_payload)
        writer = str(intent_payload["client_order_id"])
    producer = _run_certified_producer(admitted.client_order_id)
    assert producer["serialize"] == "ACCEPTED"
    assert producer["parse"] == "ACCEPTED"
    assert producer["serialized_client_order_id"] == admitted.client_order_id
    rejected = _run_certified_producer(str(writer))
    assert rejected["serialize"] == "CLIENT_ORDER_ID_REJECTED"
    assert rejected["parse"] == "CLIENT_ORDER_ID_REJECTED"
    assert stored["client_order_id"] == admitted.client_order_id
    assert stored["broker_idempotency_identity"] == admitted.client_order_id
    assert writer == admitted.writer_client_order_id


def test_restart_reconstructs_the_same_broker_identity(pg_engine) -> None:
    with pg_engine.begin() as connection:
        request, _frozen, admitted = _admit(connection, "idbind02")
        original = admitted.client_order_id
    with pg_engine.begin() as connection:
        recovered = load_existing_admission(connection, request)
        view = require_existing_admission(connection, request, grant=grant())
    assert recovered.client_order_id == original
    assert view.admission.client_order_id == original
    producer = _run_certified_producer(original)
    assert producer["parse"] == "ACCEPTED"


def test_duplicate_approval_cannot_create_a_second_submission_identity(pg_engine) -> None:
    with pg_engine.begin() as connection:
        request, _frozen, first = _admit(connection, "idbind03")
        second = admit_handoff(
            connection, request, grant=grant(), recorded_at=NOW, event_id="event_idbind03b"
        )
        count = connection.execute(
            text("SELECT COUNT(*) FROM lane4a_execution_handoffs")
        ).scalar_one()
    assert second.inserted is False
    assert second.client_order_id == first.client_order_id
    assert count == 1


def test_historical_client_rows_remain_intact(pg_engine) -> None:
    with pg_engine.begin() as connection:
        request, frozen = _open_approved(connection, "idbind04")
        current = load_request(connection, request)
        assert current is not None and current.approval_receipt_id is not None
        evaluate_eligibility(connection, request, grant=grant(), recorded_at=NOW)
        intent_id = canonical_token("intent", current.approval_receipt_id)
        writer = writer_client_order_id(intent_id)
        recorded = record_paper_intent(
            connection,
            PaperIntent(
                intent_id=intent_id,
                decision_id=canonical_token("decision", request),
                instrument_id="instrument_equity",
                symbol="AAPL",
                side="BUY",
                quantity=Decimal("1"),
                limit_price=Decimal("190.50"),
                client_order_id=writer,
                campaign_id=grant().campaign_id,
                campaign_binding=grant().campaign_binding,
                account_namespace=grant().account_namespace,
                account_binding=grant().account_binding,
                session_id=grant().session_id,
                daily_risk_id=grant().daily_risk_id,
                correlation_id=canonical_token("corr", intent_id),
                environment=grant().environment,
                source_fingerprint=frozen.source_fingerprint,
            ),
            event_id="event_idbind04",
            admission_ceiling=3,
            campaign_ceiling=8,
        )
        handoff_id = canonical_token("hnd", current.approval_receipt_id)
        connection.execute(
            text(
                "INSERT INTO lane4a_execution_handoffs ("
                "handoff_id, approval_receipt_id, intent_id, client_order_id, campaign_id, "
                "economics_digest, admission_digest, broker_state, account_namespace, "
                "account_binding, campaign_binding, requested_entry_qty, receipt_digest, "
                "max_notional, authorization_ref, broker_idempotency_identity) VALUES ("
                ":handoff, :receipt, :intent, :client, :campaign, :econ, :digest, 'ADMITTED', "
                ":account_namespace, :account_binding, :campaign_binding, '1', :receipt_digest, "
                "'190.50', :auth_ref, :idem)"
            ),
            {
                "handoff": handoff_id,
                "receipt": current.approval_receipt_id,
                "intent": intent_id,
                "client": writer,
                "campaign": grant().campaign_id,
                "econ": frozen.economics_digest,
                "digest": recorded.digest,
                "account_namespace": grant().account_namespace,
                "account_binding": grant().account_binding,
                "campaign_binding": grant().campaign_binding,
                "receipt_digest": frozen.economics_digest,
                "auth_ref": current.approval_receipt_id,
                "idem": writer,
            },
        )
        connection.execute(
            text(
                "INSERT INTO lane4a_position_accounting ("
                "handoff_id, requested_entry_qty, cumulative_entry_fills, "
                "cumulative_exit_fills, outstanding_exit_reservations, accounting_revision) "
                "VALUES (:handoff, '1', '0', '0', '0', 1)"
            ),
            {"handoff": handoff_id},
        )
        connection.execute(
            text(
                "UPDATE lane4a_approval_requests SET approval_state = 'HANDOFF_ADMITTED', "
                "broker_state = 'ADMITTED' WHERE approval_request_id = :id"
            ),
            {"id": request},
        )
        recovered = load_existing_admission(connection, request)
        stored = connection.execute(
            text(
                "SELECT client_order_id FROM lane4a_execution_handoffs WHERE handoff_id = :id"
            ),
            {"id": handoff_id},
        ).scalar_one()
    assert stored == writer
    assert recovered.client_order_id == writer
    assert recovered.identity_class == HISTORICAL_WRITER_TOKEN
    assert recovered.client_order_id.startswith("client_")
    producer = _run_certified_producer(writer)
    assert producer["parse"] == "CLIENT_ORDER_ID_REJECTED"


def test_cross_account_campaign_and_environment_are_rejected(pg_engine) -> None:
    with pg_engine.begin() as connection:
        request, _frozen, admitted = _admit(connection, "idbind05")
        with pytest.raises(TradeCompletionDurabilityRejected) as account:
            require_existing_admission(
                connection,
                request,
                grant=grant(account_binding="11" * 32),
            )
        with pytest.raises(TradeCompletionDurabilityRejected) as campaign:
            require_existing_admission(
                connection,
                request,
                grant=grant(campaign_id="campaign_paper_999"),
            )
        with pytest.raises(TradeCompletionDurabilityRejected) as environment:
            require_existing_admission(
                connection,
                request,
                grant=grant(environment="live", host="api.alpaca.markets"),
            )
    assert account.value.code == "ACCOUNT_BINDING_MISMATCH"
    assert campaign.value.code == "CAMPAIGN_BINDING_MISMATCH"
    assert environment.value.code == "HOST_DENIED"
    assert admitted.client_order_id.startswith("lane2")


def test_entry_fill_must_match_stored_broker_identity(pg_engine) -> None:
    with pg_engine.begin() as connection:
        request, _frozen, admitted = _admit(connection, "idbind06")
        claim = claim_handoff(
            connection, admitted.handoff_id, lease_owner="worker_id", now=NOW
        )
        persist_pre_dispatch(
            connection,
            admitted.handoff_id,
            lease_owner="worker_id",
            claim_generation=claim.claim_generation,
            now=NOW,
        )
        with pytest.raises(TradeCompletionDurabilityRejected) as alias:
            persist_fill_event(
                connection,
                admitted.handoff_id,
                FillEvent(
                    broker_fill_id="fill_alias_01",
                    broker_order_id="brokerprot1",
                    client_order_id=admitted.writer_client_order_id,
                    role="ENTRY",
                    cumulative_qty=Decimal("1"),
                    observed_at=NOW,
                    account_binding=ACCOUNT,
                ),
                lease_owner="worker_id",
                claim_generation=claim.claim_generation,
                now=NOW,
            )
        persist_fill_event(
            connection,
            admitted.handoff_id,
            FillEvent(
                broker_fill_id="fill_ok_01",
                broker_order_id="brokerprot1",
                client_order_id=admitted.client_order_id,
                role="ENTRY",
                cumulative_qty=Decimal("1"),
                observed_at=NOW,
                account_binding=ACCOUNT,
            ),
            lease_owner="worker_id",
            claim_generation=claim.claim_generation,
            now=NOW,
        )
        snapshot = read_position_accounting(connection, admitted.handoff_id)
    assert alias.value.code == "BROKER_IDENTITY_CONFLICT"
    assert snapshot.cumulative_entry_fills == Decimal("1")
    recovered = None
    with pg_engine.begin() as connection:
        recovered = load_existing_admission(connection, request)
    assert recovered.client_order_id == admitted.client_order_id


def test_unknown_state_does_not_mint_a_second_identity(pg_engine) -> None:
    with pg_engine.begin() as connection:
        request, _frozen, admitted = _admit(connection, "idbind07")
        claim = claim_handoff(
            connection, admitted.handoff_id, lease_owner="worker_id", now=NOW
        )
        persist_pre_dispatch(
            connection,
            admitted.handoff_id,
            lease_owner="worker_id",
            claim_generation=claim.claim_generation,
            now=NOW,
        )
        persist_unknown(
            connection,
            admitted.handoff_id,
            lease_owner="worker_id",
            claim_generation=claim.claim_generation,
            now=NOW,
        )
        replay = admit_handoff(
            connection, request, grant=grant(), recorded_at=NOW, event_id="event_idbind07b"
        )
        recovered = recover_handoff(connection, admitted.handoff_id)
    assert replay.client_order_id == admitted.client_order_id
    assert replay.inserted is False
    assert recovered["broker_state"] == "UNKNOWN"
    assert recovered["may_resubmit"] is False


def test_protected_parent_identity_is_the_stored_broker_identity(pg_engine) -> None:
    with pg_engine.begin() as connection:
        request, _frozen = _open_approved(connection, "idbind08", protected=True)
        view = admit_protected_developmental_handoff(
            connection,
            request,
            grant=grant(),
            recorded_at=NOW,
            event_id="event_idbind08",
            max_notional="190.50",
            authorization_ref="auth_idbind08",
        )
        parent = connection.execute(
            text(
                "SELECT parent_client_order_id FROM lane4a_protected_lifecycles "
                "WHERE handoff_id = :id"
            ),
            {"id": view.admission.handoff_id},
        ).scalar_one()
        fresh = reconstruct_fresh_process_lifecycle_view(
            connection, view.admission.handoff_id, now=NOW
        )
    assert view.admission.client_order_id.startswith("lane2")
    assert parent == view.admission.client_order_id
    assert fresh.parent_client_order_id == view.admission.client_order_id
    producer = _run_certified_producer(view.admission.client_order_id)
    assert producer["serialize"] == "ACCEPTED"
    assert producer["parse"] == "ACCEPTED"


def test_historical_alias_is_not_accepted_as_entry_proof(pg_engine) -> None:
    with pg_engine.begin() as connection:
        request, frozen = _open_approved(connection, "idbind09")
        current = load_request(connection, request)
        assert current is not None and current.approval_receipt_id is not None
        evaluate_eligibility(connection, request, grant=grant(), recorded_at=NOW)
        intent_id = canonical_token("intent", current.approval_receipt_id)
        writer = writer_client_order_id(intent_id)
        recorded = record_paper_intent(
            connection,
            PaperIntent(
                intent_id=intent_id,
                decision_id=canonical_token("decision", request),
                instrument_id="instrument_equity",
                symbol="AAPL",
                side="BUY",
                quantity=Decimal("1"),
                limit_price=Decimal("190.50"),
                client_order_id=writer,
                campaign_id=grant().campaign_id,
                campaign_binding=grant().campaign_binding,
                account_namespace=grant().account_namespace,
                account_binding=grant().account_binding,
                session_id=grant().session_id,
                daily_risk_id=grant().daily_risk_id,
                correlation_id=canonical_token("corr", intent_id),
                environment=grant().environment,
                source_fingerprint=frozen.source_fingerprint,
            ),
            event_id="event_idbind09",
            admission_ceiling=3,
            campaign_ceiling=8,
        )
        handoff_id = canonical_token("hnd", current.approval_receipt_id)
        connection.execute(
            text(
                "INSERT INTO lane4a_execution_handoffs ("
                "handoff_id, approval_receipt_id, intent_id, client_order_id, campaign_id, "
                "economics_digest, admission_digest, broker_state, account_namespace, "
                "account_binding, campaign_binding, requested_entry_qty, receipt_digest, "
                "broker_idempotency_identity) VALUES ("
                ":handoff, :receipt, :intent, :client, :campaign, :econ, :digest, 'ADMITTED', "
                ":account_namespace, :account_binding, :campaign_binding, '1', :digest, :client)"
            ),
            {
                "handoff": handoff_id,
                "receipt": current.approval_receipt_id,
                "intent": intent_id,
                "client": writer,
                "campaign": grant().campaign_id,
                "econ": frozen.economics_digest,
                "digest": recorded.digest,
                "account_namespace": grant().account_namespace,
                "account_binding": grant().account_binding,
                "campaign_binding": grant().campaign_binding,
            },
        )
        connection.execute(
            text(
                "INSERT INTO lane4a_position_accounting ("
                "handoff_id, requested_entry_qty, cumulative_entry_fills, "
                "cumulative_exit_fills, outstanding_exit_reservations, accounting_revision) "
                "VALUES (:handoff, '1', '0', '0', '0', 1)"
            ),
            {"handoff": handoff_id},
        )
        connection.execute(
            text(
                "UPDATE lane4a_approval_requests SET approval_state = 'HANDOFF_ADMITTED', "
                "broker_state = 'ADMITTED' WHERE approval_request_id = :id"
            ),
            {"id": request},
        )
        claim = claim_handoff(connection, handoff_id, lease_owner="worker_id", now=NOW)
        persist_pre_dispatch(
            connection,
            handoff_id,
            lease_owner="worker_id",
            claim_generation=claim.claim_generation,
            now=NOW,
        )
        manufactured = "lane2" + ("ab" * 16)
        with pytest.raises(TradeCompletionDurabilityRejected) as alias:
            persist_fill_event(
                connection,
                handoff_id,
                FillEvent(
                    broker_fill_id="fill_hist_01",
                    broker_order_id="brokerhist1",
                    client_order_id=manufactured,
                    role="ENTRY",
                    cumulative_qty=Decimal("1"),
                    observed_at=NOW + timedelta(seconds=1),
                    account_binding=ACCOUNT,
                ),
                lease_owner="worker_id",
                claim_generation=claim.claim_generation,
                now=NOW,
            )
        stored = connection.execute(
            text(
                "SELECT client_order_id FROM lane4a_execution_handoffs WHERE handoff_id = :id"
            ),
            {"id": handoff_id},
        ).scalar_one()
    assert alias.value.code == "BROKER_IDENTITY_CONFLICT"
    assert stored == writer
