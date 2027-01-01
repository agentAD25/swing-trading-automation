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

from swingtrade.execution_ledger_paper import PaperIntent, record_paper_intent, record_paper_outcome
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
    HISTORICAL_V7_BROKER,
    HISTORICAL_WRITER_TOKEN,
    original_instruction_identity,
    v7_broker_client_order_id,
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
LANE2_IDENTITY = Path(r"D:\SwingTrade\lane2-p0-identity-bind")
LANE2_IDENTITY_COMMIT = "535386e7a420d5758b02f67028e8a23ee8b659f0"
LANE2_IDENTITY_TREE = "4b6f25c602a80eda3b60b7204b828203109da60b"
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
        assert CONTRACT_VERSION == "lane4a.trade_completion.8"
        assert admitted.client_order_id.startswith("lane2")
        assert admitted.writer_client_order_id.startswith("client_")
        assert admitted.client_order_id != admitted.writer_client_order_id
        assert admitted.identity_class == AUTHORITATIVE_BROKER
        assert admitted.authorizes_submission is False
        assert admitted.original_instruction_id == "idea_idbind01"
        expected_instruction = original_instruction_identity(
            source_instruction_id="idea_idbind01",
            source_content_digest=_frozen.source_content_digest,
            campaign_id=grant().campaign_id,
            account_id=grant().account_namespace,
        )
        assert admitted.original_instruction_identity == expected_instruction
        assert admitted.client_order_id == f"lane2{expected_instruction}"
        assert admitted.broker_identity_contract == "lane2.broker_client_order_id.1"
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
        request, frozen, admitted = _admit(connection, "idbind02")
        original = admitted.client_order_id
        _record_disposable_parent_fill(connection, admitted, "event_idbind02fill")
    with pg_engine.begin() as connection:
        recovered = load_existing_admission(connection, request)
        view = require_existing_admission(connection, request, grant=grant())
        payload = _stored_bind_payload(
            connection, recovered, frozen, persist_broker_id=recovered.client_order_id
        )
    assert recovered.client_order_id == original
    assert view.admission.client_order_id == original
    producer = _run_certified_producer(original)
    assert producer["parse"] == "ACCEPTED"
    bound = _run_lane2_identity_bind(payload)
    assert bound["matches_stored"] is True
    assert bound["persist"] == "ACCEPTED"
    assert bound["broker_id"] == original


def test_duplicate_approval_cannot_create_a_second_submission_identity(pg_engine) -> None:
    with pg_engine.begin() as connection:
        request, frozen, first = _admit(connection, "idbind03")
        second = admit_handoff(
            connection, request, grant=grant(), recorded_at=NOW, event_id="event_idbind03b"
        )
        _record_disposable_parent_fill(connection, first, "event_idbind03fill")
        count = connection.execute(
            text("SELECT COUNT(*) FROM lane4a_execution_handoffs")
        ).scalar_one()
        payload = _stored_bind_payload(
            connection, second, frozen, persist_broker_id=second.client_order_id
        )
    assert second.inserted is False
    assert second.client_order_id == first.client_order_id
    assert count == 1
    bound = _run_lane2_identity_bind(payload)
    assert bound["matches_stored"] is True
    assert bound["persist"] == "ACCEPTED"
    assert bound["broker_id"] == first.client_order_id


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


def _identity_producer_sha() -> tuple[str, str]:
    commit = subprocess.check_output(
        ["git", "-C", str(LANE2_IDENTITY), "rev-parse", "HEAD"],
        text=True,
    ).strip()
    tree = subprocess.check_output(
        ["git", "-C", str(LANE2_IDENTITY), "rev-parse", "HEAD^{tree}"],
        text=True,
    ).strip()
    return commit, tree


def _run_lane2_identity_bind(payload: dict[str, object]) -> dict[str, object]:
    commit, tree = _identity_producer_sha()
    assert commit == LANE2_IDENTITY_COMMIT
    assert tree == LANE2_IDENTITY_TREE
    script = r"""
import json
import sys
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from swingtrade.alpaca_paper_broker_identity import lane2_broker_client_order_id
from swingtrade.alpaca_paper_close_capacity_producer import persist_authenticated_broker_receipts
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import ApprovedOrder, instruction_identity
from swingtrade.alpaca_paper_observations import parse_individual_order
from swingtrade.execution_ledger_paper import PaperIntent

payload = json.loads(sys.argv[1])
order = ApprovedOrder(
    symbol="AAPL",
    side="BUY",
    quantity=Decimal("1"),
    limit_price=Decimal("190.50"),
    order_type="LIMIT",
    time_in_force="DAY",
    campaign_id=payload["campaign_id"],
    account_id=payload["account_id"],
    session_id=payload["session_id"],
    host="paper-api.alpaca.markets",
    track="STATSEDGE",
    provenance_id=payload["source_content_digest"],
    instruction_id=payload["source_instruction_id"],
)
identity = instruction_identity(order)
broker_id = lane2_broker_client_order_id(identity)
result = {
    "instruction_identity": identity,
    "broker_id": broker_id,
    "matches_stored": broker_id == payload["stored_broker_id"],
}
intent = PaperIntent(
    intent_id=payload["intent_id"],
    decision_id=payload["decision_id"],
    instrument_id=payload["instrument_id"],
    symbol=payload["symbol"],
    side=payload["side"],
    quantity=Decimal(payload["quantity"]),
    limit_price=Decimal(payload["limit_price"]),
    client_order_id=payload["writer_client_order_id"],
    campaign_id=payload["campaign_id"],
    campaign_binding=payload["campaign_binding"],
    account_namespace=payload["account_namespace"],
    account_binding=payload["account_binding"],
    session_id=payload["session_id"],
    daily_risk_id=payload["daily_risk_id"],
    correlation_id=payload["correlation_id"],
    environment=payload["environment"],
    order_type="limit",
    time_in_force="day",
    source_fingerprint=payload["source_fingerprint"],
)
observed = datetime(2026, 12, 24, 15, 0, tzinfo=UTC)
body = {
    "id": "brokerbind1",
    "client_order_id": payload["persist_broker_id"],
    "symbol": "AAPL",
    "side": "buy",
    "type": "limit",
    "time_in_force": "day",
    "qty": "1",
    "filled_qty": "1",
    "status": "filled",
    "order_class": "bracket",
    "created_at": "2026-12-24T14:59:00Z",
    "updated_at": "2026-12-24T15:00:00Z",
    "filled_at": "2026-12-24T15:00:00Z",
    "filled_avg_price": "190.50",
    "legs": [
        {
            "id": "brkstop001",
            "client_order_id": "lane2childstop0001",
            "symbol": "AAPL",
            "side": "sell",
            "type": "stop",
            "qty": "1",
            "filled_qty": "0",
            "status": "new",
        },
        {
            "id": "brktgt0001",
            "client_order_id": "lane2childtgt00001",
            "symbol": "AAPL",
            "side": "sell",
            "type": "limit",
            "qty": "1",
            "filled_qty": "0",
            "status": "held",
        },
    ],
}
try:
    observation = parse_individual_order(
        body,
        route="order_client",
        lookup_identity=payload["persist_broker_id"],
        observed_at=observed,
        session_id=payload["session_id"],
        campaign_id=payload["campaign_id"],
        account_id=payload["account_id"],
    )
    engine = create_engine(payload["url"], poolclass=NullPool, future=True)
    with engine.begin() as connection:
        persist_authenticated_broker_receipts(
            connection,
            order=order,
            intent=intent,
            digest=payload["admission_digest"],
            observation=observation,
            broker_client_order_id=payload["persist_broker_id"],
        )
        reserved = connection.execute(
            text(
                "SELECT COUNT(*) FROM idempotency_records "
                "WHERE key LIKE 'v1:paper_cres:%'"
            )
        ).scalar()
    result["persist"] = "ACCEPTED"
    result["reserved_probe"] = int(reserved or 0)
except GrantError as exc:
    result["persist"] = str(exc)
except Exception as exc:
    result["persist"] = type(exc).__name__ + ":" + str(exc)
print(json.dumps(result))
"""
    env = os.environ.copy()
    env["PYTHONPATH"] = str(LANE2_IDENTITY / "src")
    completed = subprocess.run(
        [sys.executable, "-c", script, json.dumps(payload)],
        check=False,
        capture_output=True,
        text=True,
        env=env,
        cwd=str(LANE2_IDENTITY),
    )
    if completed.returncode != 0:
        raise AssertionError(completed.stderr or completed.stdout)
    decoded = json.loads(completed.stdout)
    assert isinstance(decoded, dict)
    return decoded


def _stored_bind_payload(
    connection, admitted, frozen, *, persist_broker_id: str
) -> dict[str, object]:
    intent_payload = connection.execute(
        text("SELECT canonical_intent FROM order_intents WHERE intent_id = :id"),
        {"id": admitted.intent_id},
    ).scalar_one()
    if isinstance(intent_payload, str):
        intent_payload = json.loads(intent_payload)
    digest = connection.execute(
        text(
            "SELECT admission_digest FROM lane4a_execution_handoffs WHERE handoff_id = :id"
        ),
        {"id": admitted.handoff_id},
    ).scalar_one()
    return {
        "url": __import__("os").environ["LANE4A_DISPOSABLE_POSTGRES_URL"],
        "source_instruction_id": admitted.original_instruction_id,
        "source_content_digest": frozen.source_content_digest,
        "campaign_id": grant().campaign_id,
        "account_id": grant().account_namespace,
        "session_id": grant().session_id,
        "stored_broker_id": admitted.client_order_id,
        "persist_broker_id": persist_broker_id,
        "intent_id": admitted.intent_id,
        "decision_id": str(intent_payload["decision_id"]),
        "instrument_id": str(intent_payload["instrument_id"]),
        "symbol": str(intent_payload["symbol"]),
        "side": str(intent_payload["side"]),
        "quantity": str(intent_payload["quantity"]),
        "limit_price": str(intent_payload["limit_price"]),
        "writer_client_order_id": str(intent_payload["client_order_id"]),
        "campaign_binding": str(intent_payload["campaign_binding"]),
        "account_namespace": str(intent_payload["account_namespace"]),
        "account_binding": str(intent_payload["account_binding"]),
        "daily_risk_id": str(intent_payload["daily_risk_id"]),
        "correlation_id": str(intent_payload["correlation_id"]),
        "environment": str(intent_payload["environment"]),
        "source_fingerprint": str(intent_payload["source_fingerprint"]),
        "admission_digest": str(digest),
    }


def _record_disposable_parent_fill(connection, admitted, event_id: str) -> None:
    record_paper_outcome(
        connection,
        admitted.intent_id,
        "FILL",
        event_id=event_id,
        fill_quantity=Decimal("1"),
        broker_order_id="brokerbind1",
        broker_status="filled",
        observed_at="2026-12-24T15:00:00Z",
    )


def test_new_admission_matches_lane2_original_instruction_identity(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, frozen, admitted = _admit(connection, "idbind10")
        _record_disposable_parent_fill(connection, admitted, "event_idbind10fill")
        payload = _stored_bind_payload(
            connection, admitted, frozen, persist_broker_id=admitted.client_order_id
        )
    bound = _run_lane2_identity_bind(payload)
    assert bound["matches_stored"] is True
    assert bound["broker_id"] == admitted.client_order_id
    assert bound["instruction_identity"] == admitted.original_instruction_identity
    assert bound["persist"] == "ACCEPTED"
    assert bound["reserved_probe"] == 0


def test_producer_bind_rejects_v7_or_prefix_mismatch(pg_engine) -> None:
    with pg_engine.begin() as connection:
        request, frozen, admitted = _admit(connection, "idbind11")
        current = load_request(connection, request)
        assert current is not None and current.approval_receipt_id is not None
        v7_id = v7_broker_client_order_id(
            source_instruction_id=current.source_instruction_id,
            completion_revision=current.completion_revision,
            approval_receipt_id=current.approval_receipt_id,
            economics_digest=frozen.economics_digest,
            account_namespace=grant().account_namespace,
            account_binding=grant().account_binding,
            campaign_id=grant().campaign_id,
            campaign_binding=grant().campaign_binding,
            environment=grant().environment,
            intent_id=admitted.intent_id,
        )
        v7_payload = _stored_bind_payload(
            connection, admitted, frozen, persist_broker_id=v7_id
        )
        prefix_payload = _stored_bind_payload(
            connection, admitted, frozen, persist_broker_id="lane2forgedprefix0001"
        )
    v7_bound = _run_lane2_identity_bind(v7_payload)
    prefix_bound = _run_lane2_identity_bind(prefix_payload)
    assert v7_bound["matches_stored"] is True
    assert v7_bound["persist"] == "BROKER_IDENTITY_CONFLICT"
    assert prefix_bound["persist"] in {
        "BROKER_IDENTITY_CONFLICT",
        "CLIENT_ORDER_ID_REJECTED",
    }


def test_historical_v7_rows_remain_intact_and_are_not_rewritten(pg_engine) -> None:
    with pg_engine.begin() as connection:
        request, frozen = _open_approved(connection, "idbind12")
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
            event_id="event_idbind12",
            admission_ceiling=3,
            campaign_ceiling=8,
        )
        v7_id = v7_broker_client_order_id(
            source_instruction_id=current.source_instruction_id,
            completion_revision=current.completion_revision,
            approval_receipt_id=current.approval_receipt_id,
            economics_digest=frozen.economics_digest,
            account_namespace=grant().account_namespace,
            account_binding=grant().account_binding,
            campaign_id=grant().campaign_id,
            campaign_binding=grant().campaign_binding,
            environment=grant().environment,
            intent_id=intent_id,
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
                "client": v7_id,
                "campaign": grant().campaign_id,
                "econ": frozen.economics_digest,
                "digest": recorded.digest,
                "account_namespace": grant().account_namespace,
                "account_binding": grant().account_binding,
                "campaign_binding": grant().campaign_binding,
                "receipt_digest": frozen.economics_digest,
                "auth_ref": current.approval_receipt_id,
                "idem": v7_id,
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
        replay = admit_handoff(
            connection, request, grant=grant(), recorded_at=NOW, event_id="event_idbind12b"
        )
        stored = connection.execute(
            text(
                "SELECT client_order_id FROM lane4a_execution_handoffs WHERE handoff_id = :id"
            ),
            {"id": handoff_id},
        ).scalar_one()
        payload = _stored_bind_payload(
            connection, recovered, frozen, persist_broker_id=v7_id
        )
    assert stored == v7_id
    assert recovered.client_order_id == v7_id
    assert recovered.identity_class == HISTORICAL_V7_BROKER
    assert replay.client_order_id == v7_id
    assert replay.inserted is False
    assert recovered.client_order_id != f"lane2{recovered.original_instruction_identity}"
    bound = _run_lane2_identity_bind(payload)
    assert bound["matches_stored"] is False
    assert bound["persist"] == "BROKER_IDENTITY_CONFLICT"

