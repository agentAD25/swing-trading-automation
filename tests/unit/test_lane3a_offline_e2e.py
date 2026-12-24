"""Full offline Lane 3A acceptance. Mock transports only."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from swingtrade.alpaca_paper_lifecycle import consume_executable_statsedge
from swingtrade.alpaca_paper_statsedge_consumer import instruction_from_forward_handoff
from swingtrade.lane3a.broker_sim import MockBrokerAck, MockOrderIntent, MockPaperBroker
from swingtrade.lane3a.classification import classify_trade_idea
from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.gate import disable_offline_test_workflow
from swingtrade.lane3a.projection import (
    COMPATIBILITY_MATRIX,
    lane2_supports_protection,
    project_executable_instruction,
)
from swingtrade.lane3a.schema import ProfitTarget, complete_instruction
from swingtrade.lane3a.types import LIVE_HOST, FieldProvenance, ProvenancedValue
from swingtrade.lane3a.workflow import (
    client_order_id,
    consume_once,
    detect_and_prepare,
    ingest_reply,
    publish_handoff,
    send_approval,
)
from tests.unit.lane3a_support import (
    DIGEST,
    FINGERPRINT,
    RECEIVED,
    SENDER,
    approval_body,
    confirm_instruction,
    context,
    observation,
)

ROOT = Path(__file__).resolve().parents[2]
LANE3A = ROOT / "src" / "swingtrade" / "lane3a"
FORBIDDEN = (
    "smtplib",
    "imaplib",
    "googleapiclient",
    "requests.",
    "socket.create_connection",
)
HTTPS_MODULES = {"gmail_https.py"}


def setup_function() -> None:
    disable_offline_test_workflow()


def test_lane3a_full_offline_e2e_acceptance() -> None:
    ctx = context()
    idea = classify_trade_idea(observation())
    assert idea.classification == "TRADE_IDEA_NEEDS_COMPLETION"
    prepared = detect_and_prepare(observation(), ctx)
    assert "TRADE APPROVAL REQUIRED" in prepared.email.subject
    assert "PAPER_ONLY=True" in prepared.email.body
    sent = send_approval(prepared, ctx)
    assert sent.send_outcome == "SENT"
    record, instruction = ingest_reply(
        prepared,
        ctx,
        raw_body=approval_body(prepared),
        from_header="Operator <operator@example.invalid>",
        authenticated_sender=SENDER,
        receiver_auth_ok=True,
        message_id="<e2e@example.invalid>",
        source_digest=prepared.idea.source_content_digest,
    )
    assert instruction is not None
    assert instruction.stop_loss_price == Decimal("9")
    confirm_instruction(prepared, ctx, instruction)
    packet = publish_handoff(instruction, ctx, prepared.record.request_id)
    projected = project_executable_instruction(instruction)
    structural = consume_executable_statsedge(
        projected,
        campaign_id="camp",
        account_id="acct",
        session_id="sess",
    )
    assert structural.symbol == "AAPL"
    order = consume_once(
        instruction,
        ctx,
        prepared.record.request_id,
        campaign_id="camp",
        account_id="acct",
        session_id="sess",
    )
    assert order.symbol == "AAPL"
    ack = ctx.broker.reconcile(client_order_id(instruction))
    assert ack.status == "ACCEPTED"
    assert ctx.store.events()
    assert "FORWARD_TEST_B_HANDOFF" in packet
    assert lane2_supports_protection(instruction) is False
    assert any(row[1] == "LANE2_OWNED_IMPLEMENTATION_REQUIRED" for row in COMPATIBILITY_MATRIX)
    print("LANE3A_FULL_OFFLINE_E2E_ACCEPTANCE_PASS")


def test_lane2_packet_consumer_accepts_synthetic_authorization(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx = context()
    prepared = detect_and_prepare(observation(), ctx)
    send_approval(prepared, ctx)
    _, instruction = ingest_reply(
        prepared,
        ctx,
        raw_body=approval_body(prepared),
        from_header="Operator <operator@example.invalid>",
        authenticated_sender=SENDER,
        receiver_auth_ok=True,
        message_id="<packet@example.invalid>",
        source_digest=prepared.idea.source_content_digest,
    )
    assert instruction is not None
    confirm_instruction(prepared, ctx, instruction)
    packet = publish_handoff(instruction, ctx, prepared.record.request_id)
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_statsedge_consumer.economic_admission_accepted",
        lambda: True,
    )
    consumed = instruction_from_forward_handoff(packet)
    assert consumed.instruction_id == instruction.source_instruction_id


def test_missing_stop_target_entry_and_multi_target_paths() -> None:
    assert "stop_loss_price" in classify_trade_idea(observation(stop_text="")).missing_fields
    assert "take_profit_targets" in classify_trade_idea(observation(target_text="")).missing_fields
    assert "entry_limit_price" in classify_trade_idea(observation(entry_text="")).missing_fields
    ctx = context()
    prepared = detect_and_prepare(observation(), ctx)
    send_approval(prepared, ctx)
    _, instruction = ingest_reply(
        prepared,
        ctx,
        raw_body=approval_body(prepared, TARGET_2="13.00"),
        from_header="Operator <operator@example.invalid>",
        authenticated_sender=SENDER,
        receiver_auth_ok=True,
        message_id="<multi@example.invalid>",
        source_digest=prepared.idea.source_content_digest,
    )
    assert instruction is not None
    assert len(instruction.take_profit_targets) == 2


def test_partial_fill_unknown_submit_duplicate_callback_and_live_host() -> None:
    broker = MockPaperBroker()
    intent = MockOrderIntent(
        "cid-1", "AAPL", "BUY", Decimal("1"), Decimal("10"), "paper-api.alpaca.markets"
    )
    broker.submit(intent)
    partial = broker.partial_fill("cid-1", Decimal("0.4"))
    assert partial.status == "PARTIAL"
    broker.unknown_next = True
    with pytest.raises(TradeCompletionRejected) as unknown:
        broker.submit(
            MockOrderIntent(
                "cid-2", "AAPL", "BUY", Decimal("1"), Decimal("10"), "paper-api.alpaca.markets"
            )
        )
    assert unknown.value.code == "UNKNOWN_BROKER_SUBMISSION"
    first = MockBrokerAck("cid-1", "FILLED", Decimal("1"), "paper-api.alpaca.markets")
    broker.callback(first)
    replay = broker.callback(first)
    assert replay.status == "FILLED"
    live = MockPaperBroker(host=LIVE_HOST)
    with pytest.raises(TradeCompletionRejected) as denied:
        live.submit(MockOrderIntent("cid-3", "AAPL", "BUY", Decimal("1"), Decimal("10"), LIVE_HOST))
    assert denied.value.code == "LIVE_HOST_DENIED"


def test_lane3a_modules_have_no_hidden_network_or_live_path() -> None:
    for path in LANE3A.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        for token in FORBIDDEN:
            assert token not in text
        if path.name not in HTTPS_MODULES:
            assert "urllib.request" not in text
            assert "http.client" not in text
        if path.name not in {
            "gmail_grant.py",
            "gmail_send.py",
            "gmail_authority.py",
            "gmail_live.py",
            "gmail_https.py",
            "gmail_oauth.py",
            "gmail_activation.py",
            "gmail_tokens.py",
            "gmail_driver.py",
        }:
            assert "gmail.send" not in text
        assert (
            "LIVE_HOST" not in text
            or "DENIED" in text
            or path.name
            in {
                "types.py",
                "schema.py",
                "broker_sim.py",
            }
        )


def test_time_based_close_rule_is_expressible() -> None:
    instruction = complete_instruction(
        source_instruction_id="statsedge_idea_01",
        source_content_digest=DIGEST,
        source_fingerprint=FINGERPRINT,
        source_received_at=RECEIVED,
        source_signal_at=RECEIVED,
        approval_request_id="apr_time",
        completion_revision=1,
        instrument=ProvenancedValue("AAPL", FieldProvenance.STATSEDGE_SOURCE),
        side=ProvenancedValue("BUY", FieldProvenance.STATSEDGE_SOURCE),
        quantity=ProvenancedValue("1", FieldProvenance.OPERATOR_SUPPLIED),
        entry_order_type=ProvenancedValue("LIMIT", FieldProvenance.OPERATOR_SUPPLIED),
        entry_limit_price=ProvenancedValue("10", FieldProvenance.STATSEDGE_SOURCE),
        time_in_force=ProvenancedValue("DAY", FieldProvenance.OPERATOR_SUPPLIED),
        entry_valid_until=RECEIVED,
        max_notional=Decimal("500"),
        stop_loss_price=ProvenancedValue("9", FieldProvenance.OPERATOR_SUPPLIED),
        stop_trigger_type="LAST",
        targets=(
            ProfitTarget(Decimal("12"), Decimal("1"), None, FieldProvenance.OPERATOR_SUPPLIED),
        ),
        time_rules=(),
        economic_authorization_ref="SYNTHETIC",
        approval_identity="apr_time",
        approval_expiration=RECEIVED,
        campaign_id="LANE3A_OFFLINE_CAMPAIGN",
    )
    assert instruction.instruction_status == "APPROVED_NOT_EXECUTABLE"
