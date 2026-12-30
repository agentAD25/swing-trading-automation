"""Disposable PostgreSQL addendum acceptance for Lane 2A consumer needs.

Uses the real Lane 4A persistence implementation. Does not populate Lane 2A
private caches and does not substitute a synthetic durability port.
"""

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

from swingtrade.execution_ledger import LedgerRejected
from swingtrade.execution_ledger_paper import PaperIntent
from swingtrade.execution_ledger_paper_close import (
    CLOSE_CAPACITY_POLICY_ACCEPTED,
    VerifiedCloseRequest,
    close_capacity_policy_accepted,
    record_verified_close_intent,
)
from swingtrade.lane4a.accounting import ExitObservation, FillEvent, NativeOcoEvidence
from swingtrade.lane4a.consumer import (
    admit_protected_developmental_handoff,
    bind_exit_order,
    claim_exclusive_attempt,
    confirm_broker_ledger_terminal_agreement,
    inspect_admission_capacity,
    persist_broker_position_observation,
    persist_exit_observation,
    persist_fill_event,
    persist_native_oco_evidence,
    persist_parent_broker_identity,
    persist_pre_dispatch,
    persist_protection_event,
    read_observed_fill_economics,
    read_per_order_accounting,
    reconstruct_fresh_process_lifecycle_view,
    release_exit,
    require_existing_admission,
    reserve_exit_quantity,
)
from swingtrade.lane4a.errors import TradeCompletionDurabilityRejected
from swingtrade.lane4a.handoff import claim_reconciliation
from tests.integration.lane4a_postgres_support import engine, prepare, truncate_lane4a
from tests.integration.test_lane4a_postgres import _open_approved
from tests.unit.lane4a_support import ACCOUNT, NOW, grant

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


def _ready(connection, suffix: str, owner: str = "worker_a"):
    request, frozen = _open_approved(connection, suffix, protected=True)
    view = admit_protected_developmental_handoff(
        connection,
        request,
        grant=grant(daily_risk_id=f"risk_{suffix}"),
        recorded_at=NOW,
        event_id=f"event_{suffix}",
        max_notional="190.50",
        authorization_ref=f"auth_{suffix}",
    )
    claim = claim_exclusive_attempt(
        connection, view.admission.handoff_id, lease_owner=owner, now=NOW
    )
    persist_pre_dispatch(
        connection,
        view.admission.handoff_id,
        lease_owner=owner,
        claim_generation=claim.claim_generation,
        now=NOW,
    )
    return request, frozen, view, claim


def _ack(connection, view, claim, order_id: str, owner: str = "worker_a"):
    from swingtrade.lane4a.broker import record_broker_observation

    record_broker_observation(
        connection,
        view.admission.handoff_id,
        event_id=f"event_ack_{order_id[-8:]}",
        broker_status="accepted",
        broker_order_id=order_id,
        fill_quantity="0",
        observed_at="2026-12-24T15:00:00Z",
        outcome="ACKNOWLEDGED",
        lease_owner=owner,
        claim_generation=claim.claim_generation,
        now=NOW,
    )
    persist_parent_broker_identity(
        connection,
        view.admission.handoff_id,
        broker_order_id=order_id,
        recorded_at=NOW,
    )


def _fill(
    connection,
    view,
    claim,
    *,
    fill_id: str,
    qty: str,
    role: str = "ENTRY",
    order_id: str,
    reservation_id: str | None = None,
    client_order_id: str | None = None,
    price: str | None = None,
    owner: str = "worker_a",
):
    return persist_fill_event(
        connection,
        view.admission.handoff_id,
        FillEvent(
            broker_fill_id=fill_id,
            broker_order_id=order_id,
            client_order_id=client_order_id or view.admission.client_order_id,
            role=role,
            cumulative_qty=Decimal(qty),
            observed_at=NOW,
            account_binding=ACCOUNT,
            reservation_id=reservation_id,
            fill_price=None if price is None else Decimal(price),
        ),
        lease_owner=owner,
        claim_generation=claim.claim_generation,
        now=NOW,
    )


def _protect(connection, view, claim, suffix: str):
    stop_res = f"resv_stop_{suffix}"
    tgt_res = f"resv_tgt_{suffix}"
    stop_cli = f"clistop_{suffix}"
    tgt_cli = f"clitgt_{suffix}"
    stop_brk = f"brkstop_{suffix}"
    tgt_brk = f"brktgt_{suffix}"
    group = f"oco_{suffix}"
    reserve_exit_quantity(
        connection,
        view.admission.handoff_id,
        reservation_id=stop_res,
        exit_kind="STOP",
        quantity=Decimal("1"),
        coverage_group=group,
        account_binding=ACCOUNT,
        client_order_id=stop_cli,
        lease_owner="worker_a",
        claim_generation=claim.claim_generation,
        recorded_at=NOW,
        now=NOW,
    )
    persist_native_oco_evidence(
        connection,
        NativeOcoEvidence(
            evidence_id=group,
            handoff_id=view.admission.handoff_id,
            coverage_group=group,
            account_binding=ACCOUNT,
            reservation_id_a=stop_res,
            reservation_id_b=tgt_res,
            client_order_id_a=stop_cli,
            client_order_id_b=tgt_cli,
            broker_order_id_a=stop_brk,
            broker_order_id_b=tgt_brk,
            observed_at=NOW,
        ),
        lease_owner="worker_a",
        claim_generation=claim.claim_generation,
        now=NOW,
    )
    reserve_exit_quantity(
        connection,
        view.admission.handoff_id,
        reservation_id=tgt_res,
        exit_kind="TARGET",
        quantity=Decimal("1"),
        coverage_group=group,
        account_binding=ACCOUNT,
        client_order_id=tgt_cli,
        lease_owner="worker_a",
        claim_generation=claim.claim_generation,
        recorded_at=NOW,
        now=NOW,
    )
    bind_exit_order(
        connection,
        stop_res,
        broker_order_id=stop_brk,
        client_order_id=stop_cli,
        account_binding=ACCOUNT,
        lease_owner="worker_a",
        claim_generation=claim.claim_generation,
        now=NOW,
    )
    bind_exit_order(
        connection,
        tgt_res,
        broker_order_id=tgt_brk,
        client_order_id=tgt_cli,
        account_binding=ACCOUNT,
        lease_owner="worker_a",
        claim_generation=claim.claim_generation,
        now=NOW,
    )
    return {
        "stop_res": stop_res,
        "tgt_res": tgt_res,
        "stop_cli": stop_cli,
        "tgt_cli": tgt_cli,
        "stop_brk": stop_brk,
        "tgt_brk": tgt_brk,
        "group": group,
    }


def test_cases_01_to_07_admission_ack_protection_and_oco(pg_engine) -> None:
    with pg_engine.begin() as connection:
        request, frozen, view, claim = _ready(connection, "addm0001")
        assert view.admission.inserted is True
        existing = require_existing_admission(
            connection, request, grant=grant(daily_risk_id="risk_addm0001")
        )
        assert existing.admission.inserted is False
        assert existing.admission.handoff_id == view.admission.handoff_id
        count = connection.execute(
            text("SELECT COUNT(*) FROM lane4a_execution_handoffs")
        ).scalar()
        assert count == 1
        _ack(connection, view, claim, "brkentry01")
        reconstructed = reconstruct_fresh_process_lifecycle_view(
            connection, view.admission.handoff_id, now=NOW
        )
        assert reconstructed.instruction_id.endswith("addm0001") or reconstructed.instruction_id
        assert reconstructed.approval_receipt_id
        assert reconstructed.receipt_digest == frozen.economics_digest
        assert reconstructed.economics_digest == frozen.economics_digest
        assert reconstructed.completion_revision == 1
        assert reconstructed.handoff_id == view.admission.handoff_id
        assert reconstructed.intent_id == view.admission.intent_id
        assert reconstructed.account_binding == ACCOUNT
        assert reconstructed.parent_broker_order_id == "brkentry01"
        assert reconstructed.cumulative_entry_fills == "0"
        assert reconstructed.unfilled_entry_qty == "1"
        assert reconstructed.lease_restored is False
        assert reconstructed.authorizes_submission is False
        assert reconstructed.may_resubmit is False
        _fill(
            connection,
            view,
            claim,
            fill_id="fillpart001",
            qty="0.4",
            order_id="brkentry01",
            price="190.50",
        )
        persist_protection_event(
            connection,
            view.admission.handoff_id,
            kind="BROKER_ACCEPTED",
            payload={"pending": True},
            recorded_at=NOW,
        )
        partial = reconstruct_fresh_process_lifecycle_view(
            connection, view.admission.handoff_id, now=NOW
        )
        assert partial.cumulative_entry_fills == "0.4"
        assert partial.active_protection is False
        _fill(
            connection,
            view,
            claim,
            fill_id="fillfull001",
            qty="1",
            order_id="brkentry01",
            price="190.50",
        )
        ids = _protect(connection, view, claim, "0001")
        persist_protection_event(
            connection,
            view.admission.handoff_id,
            kind="ACTIVATED",
            payload={"source": "broker"},
            recorded_at=NOW + timedelta(seconds=1),
        )
        bound = reconstruct_fresh_process_lifecycle_view(
            connection, view.admission.handoff_id, now=NOW
        )
        assert bound.cumulative_entry_fills == "1"
        assert bound.native_oco
        assert {row["broker_order_id"] for row in bound.reservations} >= {
            ids["stop_brk"],
            ids["tgt_brk"],
        }
        children = {row["role"] for row in bound.children}
        assert "STOP" in children
        economics = read_observed_fill_economics(connection, view.admission.handoff_id)
        assert economics["entry_average_price"] == "190.5"
        assert economics["execution_economics_contract"] == "lane4.execution_economics.2"
        capacity = inspect_admission_capacity(
            connection,
            campaign_id="campaign_paper_001",
            account_namespace="account_synthetic",
            daily_risk_id="risk_addm0001",
            parent_intent_id=view.admission.intent_id,
            parent_digest=reconstructed.admission_digest,
        )
        assert capacity.close_capacity_contract == "lane4.close_capacity.2"
        assert capacity.policy_accepted is False
        assert capacity.option_a_issued is False


def test_cases_08_to_10_partial_exit_accounting(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, _frozen, view, claim = _ready(connection, "exit0008")
        _ack(connection, view, claim, "brkentry08")
        _fill(connection, view, claim, fill_id="fillent008", qty="1", order_id="brkentry08")
        ids = _protect(connection, view, claim, "0008")
        _fill(
            connection,
            view,
            claim,
            fill_id="fillex008a",
            qty="0.25",
            role="EXIT",
            order_id=ids["stop_brk"],
            reservation_id=ids["stop_res"],
            client_order_id=ids["stop_cli"],
            price="185.00",
        )
        first = reconstruct_fresh_process_lifecycle_view(
            connection, view.admission.handoff_id, now=NOW
        )
        assert first.cumulative_exit_fills == "0.25"
        _fill(
            connection,
            view,
            claim,
            fill_id="fillex008b",
            qty="0.50",
            role="EXIT",
            order_id=ids["stop_brk"],
            reservation_id=ids["stop_res"],
            client_order_id=ids["stop_cli"],
            price="185.00",
        )
        second = reconstruct_fresh_process_lifecycle_view(
            connection, view.admission.handoff_id, now=NOW
        )
        assert second.cumulative_exit_fills == "0.5"
        orders = {
            row.broker_order_id: row.accepted_cumulative_qty
            for row in read_per_order_accounting(connection, view.admission.handoff_id)
            if row.role == "EXIT"
        }
        assert Decimal(orders[ids["stop_brk"]]) == Decimal("0.50")
    with pg_engine.begin() as connection:
        _request, _frozen, view, claim = _ready(connection, "exit0009")
        _ack(connection, view, claim, "brkentry09")
        _fill(connection, view, claim, fill_id="fillent009", qty="1", order_id="brkentry09")
        ids = _protect(connection, view, claim, "0009")
        _fill(
            connection,
            view,
            claim,
            fill_id="fillex009a",
            qty="0.50",
            role="EXIT",
            order_id=ids["tgt_brk"],
            reservation_id=ids["tgt_res"],
            client_order_id=ids["tgt_cli"],
            price="198.00",
        )
        _fill(
            connection,
            view,
            claim,
            fill_id="fillex009b",
            qty="1.00",
            role="EXIT",
            order_id=ids["tgt_brk"],
            reservation_id=ids["tgt_res"],
            client_order_id=ids["tgt_cli"],
            price="198.00",
        )
        done = reconstruct_fresh_process_lifecycle_view(
            connection, view.admission.handoff_id, now=NOW
        )
        assert done.cumulative_exit_fills == "1"
        orders = {
            row.broker_order_id: row.accepted_cumulative_qty
            for row in read_per_order_accounting(connection, view.admission.handoff_id)
            if row.role == "EXIT"
        }
        assert Decimal(orders[ids["tgt_brk"]]) == Decimal("1")
        assert ids["stop_brk"] not in orders or orders.get(ids["stop_brk"]) in {None, "0"}


def test_cases_11_to_14_sibling_and_missing_protection(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, _frozen, view, claim = _ready(connection, "sib00011")
        _ack(connection, view, claim, "brkentry11")
        _fill(connection, view, claim, fill_id="fillent011", qty="1", order_id="brkentry11")
        ids = _protect(connection, view, claim, "0011")
        _fill(
            connection,
            view,
            claim,
            fill_id="fillstp011",
            qty="1",
            role="EXIT",
            order_id=ids["stop_brk"],
            reservation_id=ids["stop_res"],
            client_order_id=ids["stop_cli"],
            price="185.00",
        )
        unresolved = reconstruct_fresh_process_lifecycle_view(
            connection, view.admission.handoff_id, now=NOW
        )
        states = {row["reservation_id"]: row["state"] for row in unresolved.reservations}
        assert states[ids["tgt_res"]] == "RESERVED"
        persist_exit_observation(
            connection,
            ExitObservation(
                observation_id="obs_tgt_cxl11",
                reservation_id=ids["tgt_res"],
                broker_order_id=ids["tgt_brk"],
                client_order_id=ids["tgt_cli"],
                kind="CANCELLED",
                observed_at=NOW,
                account_binding=ACCOUNT,
            ),
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            now=NOW,
        )
        release_exit(
            connection,
            ids["tgt_res"],
            account_binding=ACCOUNT,
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            reason="CANCELLED",
            now=NOW,
            observation_id="obs_tgt_cxl11",
        )
        persist_protection_event(
            connection,
            view.admission.handoff_id,
            kind="SIBLING_CANCELLED",
            payload={"reservation_id": ids["tgt_res"]},
            recorded_at=NOW,
        )
        cancelled = reconstruct_fresh_process_lifecycle_view(
            connection, view.admission.handoff_id, now=NOW
        )
        states = {row["reservation_id"]: row["state"] for row in cancelled.reservations}
        assert states[ids["tgt_res"]] != "RESERVED"
    with pg_engine.begin() as connection:
        _request, _frozen, view, claim = _ready(connection, "sib00012")
        _ack(connection, view, claim, "brkentry12")
        _fill(connection, view, claim, fill_id="fillent012", qty="1", order_id="brkentry12")
        ids = _protect(connection, view, claim, "0012")
        _fill(
            connection,
            view,
            claim,
            fill_id="filltgt012",
            qty="1",
            role="EXIT",
            order_id=ids["tgt_brk"],
            reservation_id=ids["tgt_res"],
            client_order_id=ids["tgt_cli"],
            price="198.00",
        )
        unresolved = reconstruct_fresh_process_lifecycle_view(
            connection, view.admission.handoff_id, now=NOW
        )
        states = {row["reservation_id"]: row["state"] for row in unresolved.reservations}
        assert states[ids["stop_res"]] == "RESERVED"
    with pg_engine.begin() as connection:
        _request, _frozen, view, claim = _ready(connection, "miss0014")
        _ack(connection, view, claim, "brkentry14")
        _fill(connection, view, claim, fill_id="fillent014", qty="1", order_id="brkentry14")
        persist_protection_event(
            connection,
            view.admission.handoff_id,
            kind="MISSING",
            payload={"role": "STOP"},
            recorded_at=NOW,
        )
        missing = reconstruct_fresh_process_lifecycle_view(
            connection, view.admission.handoff_id, now=NOW
        )
        assert missing.protection_state == "MISSING"
        persist_protection_event(
            connection,
            view.admission.handoff_id,
            kind="GAP",
            payload={"reason": "unexpected_sibling"},
            recorded_at=NOW + timedelta(seconds=1),
        )
        gap = reconstruct_fresh_process_lifecycle_view(
            connection, view.admission.handoff_id, now=NOW
        )
        assert gap.protection_state == "GAP"


def test_cases_15_to_19_broker_position_and_fresh_process(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, _frozen, view, claim = _ready(connection, "flat0015")
        _ack(connection, view, claim, "brkentry15")
        _fill(connection, view, claim, fill_id="fillent015", qty="1", order_id="brkentry15")
        persist_broker_position_observation(
            connection,
            view.admission.handoff_id,
            observation_id="bpos_flat_0015",
            account_binding=ACCOUNT,
            evidence_kind="PRESENT",
            broker_position_qty="0",
            observed_at=NOW,
        )
        missing_exit = reconstruct_fresh_process_lifecycle_view(
            connection, view.admission.handoff_id, now=NOW
        )
        assert missing_exit.execution_frozen is True
        assert "MISSING_EXIT_EVIDENCE" in missing_exit.discrepancy_reasons
    with pg_engine.begin() as connection:
        _request, _frozen, view, claim = _ready(connection, "nzro0016")
        _ack(connection, view, claim, "brkentry16")
        _fill(connection, view, claim, fill_id="fillent016", qty="1", order_id="brkentry16")
        ids = _protect(connection, view, claim, "0016")
        _fill(
            connection,
            view,
            claim,
            fill_id="fillstp016",
            qty="1",
            role="EXIT",
            order_id=ids["stop_brk"],
            reservation_id=ids["stop_res"],
            client_order_id=ids["stop_cli"],
        )
        persist_broker_position_observation(
            connection,
            view.admission.handoff_id,
            observation_id="bpos_nz_0016",
            account_binding=ACCOUNT,
            evidence_kind="PRESENT",
            broker_position_qty="1",
            observed_at=NOW,
        )
        disagreed = reconstruct_fresh_process_lifecycle_view(
            connection, view.admission.handoff_id, now=NOW
        )
        assert disagreed.execution_frozen is True
        assert "BROKER_LEDGER_DISAGREEMENT" in disagreed.discrepancy_reasons
    with pg_engine.begin() as connection:
        _request, _frozen, view, claim = _ready(connection, "absn0017")
        _ack(connection, view, claim, "brkentry17")
        persist_broker_position_observation(
            connection,
            view.admission.handoff_id,
            observation_id="bpos_abs_0017",
            account_binding=ACCOUNT,
            evidence_kind="MISSING",
            broker_position_qty=None,
            observed_at=NOW,
        )
        absent = reconstruct_fresh_process_lifecycle_view(
            connection, view.admission.handoff_id, now=NOW
        )
        assert absent.broker_position_evidence == "MISSING"
        assert "BROKER_POSITION_ABSENT" in absent.discrepancy_reasons
        with pytest.raises(TradeCompletionDurabilityRejected) as caught:
            confirm_broker_ledger_terminal_agreement(
                connection, view.admission.handoff_id, recorded_at=NOW
            )
        assert caught.value.code == "BROKER_POSITION_ABSENT"
    handoff_id = None
    with pg_engine.begin() as connection:
        _request, _frozen, view, claim = _ready(connection, "rstr0018")
        _ack(connection, view, claim, "brkentry18")
        _fill(connection, view, claim, fill_id="fillent018", qty="1", order_id="brkentry18")
        ids = _protect(connection, view, claim, "0018")
        _fill(
            connection,
            view,
            claim,
            fill_id="fillex018a",
            qty="0.25",
            role="EXIT",
            order_id=ids["stop_brk"],
            reservation_id=ids["stop_res"],
            client_order_id=ids["stop_cli"],
            price="185.00",
        )
        handoff_id = view.admission.handoff_id
        expired = reconstruct_fresh_process_lifecycle_view(
            connection, handoff_id, now=NOW + timedelta(seconds=31)
        )
        assert expired.lease_expired is True
        assert expired.lease_restored is False
        assert expired.require_fresh_reconciliation_claim is True
        assert expired.cumulative_exit_fills == "0.25"
    assert handoff_id is not None
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src")
    env["HANDOFF_ID"] = handoff_id
    completed = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import json, os;"
                "from sqlalchemy import create_engine;"
                "from swingtrade.lane4a.consumer import reconstruct_fresh_process_lifecycle_view;"
                "engine = create_engine(os.environ['LANE4A_DISPOSABLE_POSTGRES_URL']);"
                "conn = engine.connect();"
                "trans = conn.begin();"
                "view = reconstruct_fresh_process_lifecycle_view(conn, os.environ['HANDOFF_ID']);"
                "trans.commit();"
                "print(json.dumps({"
                "'handoff_id': view.handoff_id,"
                "'instruction_id': view.instruction_id,"
                "'cumulative_exit_fills': view.cumulative_exit_fills,"
                "'lease_restored': view.lease_restored,"
                "'require_fresh_reconciliation_claim': view.require_fresh_reconciliation_claim,"
                "'authorizes_submission': view.authorizes_submission,"
                "'may_resubmit': view.may_resubmit,"
                "'orders': [row.broker_order_id for row in view.broker_orders]"
                "}))"
            ),
        ],
        cwd=str(ROOT),
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr
    payload = json.loads(completed.stdout)
    assert payload["handoff_id"] == handoff_id
    assert payload["cumulative_exit_fills"] == "0.25"
    assert payload["lease_restored"] is False
    assert payload["require_fresh_reconciliation_claim"] is True
    assert payload["authorizes_submission"] is False
    assert payload["may_resubmit"] is False
    assert payload["orders"]
    with pg_engine.begin() as connection:
        _request, _frozen, view, claim = _ready(connection, "term0019")
        _ack(connection, view, claim, "brkentry19")
        _fill(connection, view, claim, fill_id="fillent019", qty="1", order_id="brkentry19")
        ids = _protect(connection, view, claim, "0019")
        _fill(
            connection,
            view,
            claim,
            fill_id="fillstp019",
            qty="1",
            role="EXIT",
            order_id=ids["stop_brk"],
            reservation_id=ids["stop_res"],
            client_order_id=ids["stop_cli"],
            price="185.00",
        )
        persist_exit_observation(
            connection,
            ExitObservation(
                observation_id="obs_tgt_cxl19",
                reservation_id=ids["tgt_res"],
                broker_order_id=ids["tgt_brk"],
                client_order_id=ids["tgt_cli"],
                kind="CANCELLED",
                observed_at=NOW,
                account_binding=ACCOUNT,
            ),
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            now=NOW,
        )
        release_exit(
            connection,
            ids["tgt_res"],
            account_binding=ACCOUNT,
            lease_owner="worker_a",
            claim_generation=claim.claim_generation,
            reason="CANCELLED",
            now=NOW,
            observation_id="obs_tgt_cxl19",
        )
        persist_broker_position_observation(
            connection,
            view.admission.handoff_id,
            observation_id="bpos_ok_0019",
            account_binding=ACCOUNT,
            evidence_kind="PRESENT",
            broker_position_qty="0",
            observed_at=NOW,
        )
        confirmed = confirm_broker_ledger_terminal_agreement(
            connection, view.admission.handoff_id, recorded_at=NOW + timedelta(seconds=1)
        )
        assert confirmed.position_flat_confirmed is True
        assert confirmed.open_position == "0"
        assert confirmed.broker_position_qty == "0"


def test_cases_20_to_22_freeze_uncertainty_and_capacity(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, _frozen, view, claim = _ready(connection, "both0020")
        _ack(connection, view, claim, "brkentry20")
        _fill(connection, view, claim, fill_id="fillent020", qty="1", order_id="brkentry20")
        ids = _protect(connection, view, claim, "0020")
        _fill(
            connection,
            view,
            claim,
            fill_id="fillstp020",
            qty="1",
            role="EXIT",
            order_id=ids["stop_brk"],
            reservation_id=ids["stop_res"],
            client_order_id=ids["stop_cli"],
        )
        second = _fill(
            connection,
            view,
            claim,
            fill_id="filltgt020",
            qty="1",
            role="EXIT",
            order_id=ids["tgt_brk"],
            reservation_id=ids["tgt_res"],
            client_order_id=ids["tgt_cli"],
        )
        frozen = reconstruct_fresh_process_lifecycle_view(
            connection, view.admission.handoff_id, now=NOW
        )
        assert second.frozen is True or frozen.execution_frozen is True
    with pg_engine.begin() as connection:
        request, _frozen = _open_approved(connection, "roll0021", protected=True)
    connection = pg_engine.connect()
    trans = connection.begin()
    admit_protected_developmental_handoff(
        connection,
        request,
        grant=grant(daily_risk_id="risk_roll0021"),
        recorded_at=NOW,
        event_id="event_roll0021",
    )
    trans.rollback()
    connection.close()
    with pg_engine.begin() as connection:
        with pytest.raises(TradeCompletionDurabilityRejected) as missing:
            require_existing_admission(
                connection, request, grant=grant(daily_risk_id="risk_roll0021")
            )
        assert missing.value.code == "DURABLE_ADMISSION_REQUIRED"
    with pg_engine.begin() as connection:
        for index in range(3):
            suffix = f"ceil21{index:02d}"
            request, _frozen = _open_approved(connection, suffix, protected=True)
            admit_protected_developmental_handoff(
                connection,
                request,
                grant=grant(),
                recorded_at=NOW,
                event_id=f"event_{suffix}",
            )
        capacity = inspect_admission_capacity(
            connection,
            campaign_id="campaign_paper_001",
            account_namespace="account_synthetic",
            daily_risk_id="risk_paper_000001",
        )
        assert capacity.daily_admissions == 3
        assert capacity.daily_ceiling == 3
        assert capacity.campaign_ceiling == 8
        assert capacity.option_a_issued is False
        assert capacity.policy_accepted is False
        assert close_capacity_policy_accepted() is False
        assert CLOSE_CAPACITY_POLICY_ACCEPTED is False
        request, _frozen, view, _claim = _ready(connection, "capa0022")
        recovered = reconstruct_fresh_process_lifecycle_view(
            connection, view.admission.handoff_id, now=NOW
        )
        close_intent = PaperIntent(
            intent_id="intent_close_0022",
            decision_id="decision_close_22",
            instrument_id="instrument_equity",
            symbol="AAPL",
            side="SELL",
            quantity=Decimal("1"),
            limit_price=Decimal("190.50"),
            client_order_id="client_close_0022",
            campaign_id="campaign_paper_001",
            campaign_binding=grant().campaign_binding,
            account_namespace="account_synthetic",
            account_binding=ACCOUNT,
            session_id="session_paper_001",
            daily_risk_id="risk_capa0022",
            correlation_id="corr_close_0022",
            environment="alpaca_paper",
            order_type="limit",
            time_in_force="day",
            source_fingerprint="cc" * 32,
        )
        with pytest.raises(LedgerRejected):
            record_verified_close_intent(
                connection,
                VerifiedCloseRequest(
                    intent=close_intent,
                    parent_intent_id=view.admission.intent_id,
                    parent_digest=recovered.admission_digest,
                    parent_broker_order_id="brkentry22",
                    filled_quantity=Decimal("0"),
                    open_position_quantity=Decimal("0"),
                    reserved_close_quantity=Decimal("0"),
                    unresolved_exit_quantity=Decimal("0"),
                    broker_identity="brkentry22",
                    source_authorization="DISPOSABLE_TEST_CLOSE_AUTHORIZATION",
                ),
                event_id="event_close_0022",
            )


def test_fresh_reconciliation_claim_required_after_restart(pg_engine) -> None:
    with pg_engine.begin() as connection:
        _request, _frozen, view, claim = _ready(connection, "clm00018")
        _ack(connection, view, claim, "brkentryc1")
        later = NOW + timedelta(seconds=31)
        reconstructed = reconstruct_fresh_process_lifecycle_view(
            connection, view.admission.handoff_id, now=later
        )
        assert reconstructed.lease_restored is False
        claimed = claim_reconciliation(
            connection,
            view.admission.handoff_id,
            lease_owner="worker_restart",
            now=later,
        )
        assert claimed.lease_owner == "worker_restart"
        assert claimed.authorizes_submission is False
