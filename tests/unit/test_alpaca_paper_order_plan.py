"""Offline M12 order-plan checks. No broker request and no database connection."""

from __future__ import annotations

import ast
import os
import subprocess
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy.exc import SQLAlchemyError

from swingtrade.alpaca_paper_attempt import finish_unsent_attempt
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_order_plan import (
    BROKER_BODY_FIELDS,
    INTERNAL_FIELDS,
    LIVE_READ,
    PAPER_CONTRACT_DELTA,
    PERSISTED_CORRELATION_FIELDS,
    PROMOTION_PREREQUISITES,
    PROPOSED_ENVIRONMENT,
    READ_BLOCKERS,
    broker_order_lookup_url,
    build_paper_order_plan,
    classify_economic_identity,
    classify_injected_outcome,
    client_order_lookup_url,
    monday_stage,
    paper_read_report,
    prepare_submission,
)
from swingtrade.domain import ExecutionMode
from swingtrade.execution_ledger import LedgerRejected, LedgerUnavailable
from swingtrade.execution_ledger_correlation import campaign_admission_count
from tests.unit.test_alpaca_paper_attempt import _closed, _expected, _stage
from tests.unit.test_execution_ledger_correlation import Connection, Published

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "src" / "swingtrade" / "alpaca_paper_order_plan.py"
SCRIPT = ROOT / "scripts" / "m12_paper_order_acceptance.ps1"


class _Transport:
    def __init__(self) -> None:
        self.calls = 0

    def exchange(self, body: object) -> object:
        self.calls += 1
        return body


def test_plan_uses_the_operator_limit_and_only_broker_fields() -> None:
    plan = build_paper_order_plan(broker_key="order0001", limit_price=Decimal("180"))
    assert plan.broker_body["limit_price"] == "180"
    assert plan.broker_body["symbol"] == "AAPL"
    assert plan.broker_body["qty"] == "1"
    assert plan.broker_body["side"] == "buy"
    assert plan.broker_body["type"] == "limit"
    assert plan.broker_body["time_in_force"] == "day"
    assert plan.broker_body["extended_hours"] is False
    assert plan.broker_body["client_order_id"] == "lane2order0001"
    assert set(plan.broker_body) == BROKER_BODY_FIELDS
    assert INTERNAL_FIELDS.isdisjoint(plan.broker_body)
    assert plan.broker_client_order_id != plan.dispatch_key
    assert ":" in plan.dispatch_key
    assert plan.intent.mode is ExecutionMode.DRY_RUN
    assert plan.claimed_execution == "ALPACA_PAPER"
    assert plan.persistence_mode == "PAPER_WRITER"
    assert plan.sendable is False
    assert plan.authorizes_submission is False
    again = build_paper_order_plan(broker_key="order0001", limit_price=Decimal("180"))
    assert again.dispatch_key == plan.dispatch_key
    other = build_paper_order_plan(broker_key="order0001", limit_price=Decimal("181"))
    assert other.broker_body["limit_price"] == "181"
    assert "180" not in SOURCE.read_text(encoding="utf-8")


def test_same_client_id_with_different_economics_conflicts() -> None:
    first = build_paper_order_plan(broker_key="order0001", limit_price=Decimal("180"))
    same = build_paper_order_plan(broker_key="order0001", limit_price=Decimal("180"))
    changed = build_paper_order_plan(broker_key="order0001", limit_price=Decimal("181"))
    other = build_paper_order_plan(broker_key="order0002", limit_price=Decimal("180"))
    original = first.broker_client_order_id
    assert classify_economic_identity(first, same) == "IDEMPOTENT"
    assert first.dispatch_key == first.intent.idempotency_key
    assert classify_economic_identity(first, changed) == "ECONOMIC_IDENTITY_CONFLICT"
    assert changed.broker_client_order_id == original
    assert classify_economic_identity(first, other) == "DISTINCT_IDENTITY"
    assert first.broker_client_order_id == original
    transport = _Transport()
    with pytest.raises(GrantError) as refused:
        prepare_submission(changed, transport)
    assert refused.value.reason == "ORDER_DURABILITY_UNAVAILABLE"
    assert transport.calls == 0
    assert changed.broker_client_order_id == original


def test_invalid_limits_and_keys_are_rejected() -> None:
    with pytest.raises(GrantError) as expensive:
        build_paper_order_plan(broker_key="order0001", limit_price=Decimal("501"))
    assert expensive.value.reason == "LIMIT_REJECTED"
    with pytest.raises(GrantError):
        build_paper_order_plan(broker_key="order0001", limit_price=Decimal("NaN"))
    with pytest.raises(GrantError) as rejected:
        build_paper_order_plan(broker_key="has colon", limit_price=Decimal("10"))
    assert rejected.value.reason == "CLIENT_ORDER_ID_REJECTED"


def test_plan_is_not_persisted_as_dry_run(monkeypatch: pytest.MonkeyPatch) -> None:
    plan = build_paper_order_plan(broker_key="order0001", limit_price=Decimal("10"))
    with pytest.raises(GrantError) as refused:
        plan.persist(object())
    assert refused.value.reason == "PAPER_PERSISTENCE_CONTEXT_REQUIRED"
    source = SOURCE.read_text(encoding="utf-8")
    assert "record_dry_run_intent(" not in source
    assert "urllib" not in source
    assert "inventory_known=True" not in source
    tree = ast.parse(source)
    functions = [node.name for node in tree.body if isinstance(node, ast.FunctionDef)]
    assert "submit_paper_order" not in functions
    assert "IntegratedPaperLedger" in source
    assert "campaign_ceiling=MAX_NEW_CAMPAIGN" in source
    assert "admission_ceiling=MAX_NEW_PER_DAY" in source
    assert "record_dry_run_intent(" not in source


def test_persist_admits_paper_intent_without_authorizing_submission() -> None:
    from datetime import UTC, datetime

    from swingtrade.execution_ledger_paper import confirm_paper_intent
    from tests.unit.test_alpaca_paper_final_writer_compat import Connection, Published

    plan = build_paper_order_plan(broker_key="order0001", limit_price=Decimal("10"))
    published = Published()
    writer = Connection(published)
    admission = plan.persist(
        writer,
        campaign_id="camp",
        account_id="acct",
        session_id="sess",
        event_id="event_plan_00001",
        observed_at=datetime(2026, 12, 21, 15, 0, tzinfo=UTC),
    )
    writer.commit()
    confirmed = confirm_paper_intent(
        Connection(published), admission.intent_id, admission.digest
    )
    assert admission.authorizes_submission is False
    assert confirmed.digest == admission.digest
    assert confirmed.client_order_id != plan.broker_client_order_id
    assert plan.authorizes_submission is False


def test_paper_label_is_rejected_and_the_proposed_token_is_not_a_writer() -> None:
    with pytest.raises(LedgerRejected):
        campaign_admission_count(
            object(),
            environment="paper",
            account_namespace="acct_a",
            campaign="campaign_a",
        )
    with pytest.raises(LedgerUnavailable):
        campaign_admission_count(
            object(),
            environment=PROPOSED_ENVIRONMENT,
            account_namespace="acct_a",
            campaign="campaign_a",
        )
    assert "add_a_writer_other_than_record_dry_run_intent" in PAPER_CONTRACT_DELTA
    assert "signed_campaign_id" not in PERSISTED_CORRELATION_FIELDS
    assert "broker_client_order_id" in PERSISTED_CORRELATION_FIELDS
    assert "order_durability_available" in PROMOTION_PREREQUISITES


def test_prepare_submission_does_not_touch_the_fake_transport() -> None:
    plan = build_paper_order_plan(broker_key="order0001", limit_price=Decimal("10"))
    transport = _Transport()
    with pytest.raises(GrantError) as blocked:
        prepare_submission(plan, transport)
    assert blocked.value.reason == "ORDER_DURABILITY_UNAVAILABLE"
    assert transport.calls == 0
    with pytest.raises(GrantError):
        prepare_submission(object(), transport)  # type: ignore[arg-type]
    assert transport.calls == 0


def test_injected_outcomes_do_not_authorize_another_post() -> None:
    assert classify_injected_outcome({"status": "new"}, transport_reason="TIMEOUT") == "TIMEOUT"
    assert classify_injected_outcome({"status": "new"}, transport_reason="HTTP_429") == "HTTP_429"
    assert classify_injected_outcome({"status": "new"}, transport_reason="HTTP_5XX") == "HTTP_5XX"
    assert (
        classify_injected_outcome({"status": "canceled", "filled_qty": "0.4"})
        == "CANCELED_PARTIAL_FILL"
    )
    assert (
        classify_injected_outcome({"status": "submission_unknown", "filled_qty": "0"})
        == "UNKNOWN_SUBMISSION"
    )
    assert classify_injected_outcome({"status": "filled", "filled_qty": "1"}) == "COMPLETE_FILL"
    lookup = client_order_lookup_url("lane2order0001")
    assert lookup.startswith("https://paper-api.alpaca.markets/v2/orders:by_client_order_id?")
    assert "https://api.alpaca.markets" not in lookup
    by_id = broker_order_lookup_url("brk0001")
    assert by_id == "https://paper-api.alpaca.markets/v2/orders/brk0001"
    with pytest.raises(GrantError):
        client_order_lookup_url("coi1:secret")
    with pytest.raises(GrantError):
        broker_order_lookup_url("https://api.alpaca.markets/v2/orders/x")


def test_read_report_stays_not_run_and_refuses_live_and_post() -> None:
    report = paper_read_report()
    assert report["live_read"] == LIVE_READ == "NOT_RUN"
    assert report["api_key_is_authorization"] is False
    assert report["host"] == "paper-api.alpaca.markets"
    assert report["routes"] == ("READ", "READ", "READ", "READ", "READ")
    assert report["post_order"] == "ORDER_DURABILITY_UNAVAILABLE"
    assert report["live_host"] == "LIVE_HOST_DENIED"
    assert report["credential_targets"] == (
        "swing-trading/lane2/alpaca/paper/key-id",
        "swing-trading/lane2/alpaca/paper/secret",
    )
    assert "SIGNED_OPERATIONAL_ACTIVATION_NOT_EXERCISED" in READ_BLOCKERS
    assert report["blockers"] == READ_BLOCKERS


def test_monday_stages_do_not_enable_submission() -> None:
    assert monday_stage("A") == "M12_STAGE_A_NOT_RUN"
    assert monday_stage("B") == "M12_STAGE_B_NOT_RUN"
    assert monday_stage("C") == "M12_STAGE_C_NOT_RUN"
    assert monday_stage("D") == "M12_STAGE_D_NOT_RUN"
    assert monday_stage("E") == "M12_STAGE_E_BLOCKED"
    assert monday_stage("F") == "M12_STAGE_F_BLOCKED"
    with pytest.raises(GrantError) as denied:
        monday_stage("LIVE")
    assert denied.value.reason == "STAGE_DENIED"
    script = SCRIPT.read_text(encoding="utf-8")
    assert "ORDER_DURABILITY_UNAVAILABLE" in script
    assert "Invoke-WebRequest" not in script
    assert "5432" not in script
    env = os.environ.copy()
    completed = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(SCRIPT),
            "-Stage",
            "E",
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        check=False,
    )
    blob = completed.stdout
    if blob.startswith(b"\xff\xfe") or b"\x00" in blob[:24]:
        text = blob.decode("utf-16", errors="replace")
    else:
        text = blob.decode("utf-8", errors="replace")
    assert completed.returncode == 1
    assert "M12_STAGE_E_BLOCKED" in text
    assert "ORDER_DURABILITY_UNAVAILABLE" in text


def test_commit_failure_and_lost_ack_are_reconciled_separately() -> None:
    class FailedBeforePersistence(Connection):
        def commit(self) -> None:
            raise RuntimeError("before")

    failed_published = Published()
    failed = FailedBeforePersistence(failed_published)
    assert _stage(failed).reason == "STAGED_UNSENT"
    hidden = finish_unsent_attempt(failed, lambda: Connection(failed_published), _expected())
    assert hidden.reason == "COMMIT_ACK_UNKNOWN"
    _closed(hidden)
    assert reconcile_is_absent(failed_published)

    class LostAck(Connection):
        def commit(self) -> None:
            super().commit()
            raise RuntimeError("ack")

    def reopen() -> Connection:
        raise AssertionError("reader")

    lost_published = Published()
    lost = LostAck(lost_published)
    assert _stage(lost).reason == "STAGED_UNSENT"
    unknown = finish_unsent_attempt(lost, reopen, _expected())
    assert unknown.reason == "COMMIT_ACK_UNKNOWN"
    _closed(unknown)
    from swingtrade.execution_ledger_correlation import reconcile_correlation

    stored = reconcile_correlation(Connection(lost_published), "intent0001")
    assert stored is not None
    assert stored.authorizes_submission is False
    assert stored.may_resubmit is False

    published = Published()
    writer = Connection(published)
    assert _stage(writer).reason == "STAGED_UNSENT"

    def fail_read() -> Connection:
        raise SQLAlchemyError("reread")

    missed = finish_unsent_attempt(writer, fail_read, _expected())
    assert missed.reason == "COMMIT_ACK_UNKNOWN"
    present = reconcile_correlation(Connection(published), "intent0001")
    assert present is not None
    assert present.recovery_state == "SUBMISSION_ATTEMPTED"
    assert missed.submit_permitted is False


def reconcile_is_absent(published: Published) -> bool:
    from swingtrade.execution_ledger_correlation import reconcile_correlation

    return reconcile_correlation(Connection(published), "intent0001") is None
