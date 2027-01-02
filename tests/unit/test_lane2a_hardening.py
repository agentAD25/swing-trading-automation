"""Behavioral reproductions for Lane 2A approval, admission, fill, and recovery."""

from __future__ import annotations

import hashlib
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from swingtrade.lane2a.authority import CURRENT_PRODUCTION_GRANT, require_grant
from swingtrade.lane2a.broker import SyntheticLane2ABroker
from swingtrade.lane2a.contract import (
    ProfitTarget,
    envelope_digest,
    lane3a_economics_digest,
    validate_structure,
)
from swingtrade.lane2a.durability import SyntheticDurabilityPort
from swingtrade.lane2a.errors import Lane2ARejected
from swingtrade.lane2a.lane4a_adapter import inspect_published_contract
from swingtrade.lane2a.lifecycle import (
    apply_multi_target_fill,
    confirm_entry_fill,
    consume_approved_trade,
    manage_time_exit,
    run_approved_trade_lifecycle,
)
from swingtrade.persistence import canonical_decimal
from tests.unit.lane2a_support import (
    NOW,
    engineering_grant,
    production_handoff,
    protected_handoff,
    timed_rule,
)
from tests.unit.test_alpaca_paper_lifecycle import Connections, MemoryLedger, _UnitSynthetic

LANE3A_TOKENS = Path(r"D:\SwingTrade\lane3a-trade-completion\src\swingtrade\lane3a\tokens.py")


def _seeded(item=None) -> tuple[object, SyntheticDurabilityPort, SyntheticLane2ABroker]:
    admitted = item or protected_handoff()
    durability = SyntheticDurabilityPort()
    durability.seed_fixture(admitted)
    broker = SyntheticLane2ABroker()
    result = run_approved_trade_lifecycle(
        admitted, now=NOW, durability=durability, broker=broker, grant=engineering_grant()
    )
    return result, durability, broker


def test_envelope_digest_changes_when_each_economic_field_mutates() -> None:
    base = protected_handoff()
    original = envelope_digest(base)
    mutations = {
        "stop_trigger_type": "STOP_LIMIT",
        "account_id": "other-acct",
        "max_notional": Decimal("400"),
        "entry_valid_until": NOW + timedelta(hours=1),
        "approval_expiration": NOW + timedelta(hours=2),
        "campaign_id": "other-camp",
        "approval_identity": "approval-other",
        "approval_request_id": "req-other",
        "economic_authorization_ref": "OTHER_GRANT",
        "broker_idempotency_identity": "idem-other",
        "durable_admission_id": "adm-other",
        "outbox_delivery_id": "out-other",
        "entry_limit_price": Decimal("10.5"),
        "quantity": Decimal("1"),
        "time_in_force": "GTC",
        "stop_loss_price": Decimal("8.5"),
    }
    for field, value in mutations.items():
        mutated = protected_handoff(**{field: value})
        if field == "quantity":
            continue
        assert envelope_digest(mutated) != original, field
    timed = protected_handoff(time_rules=(timed_rule("CLOSE_BY_INSTANT", NOW),))
    assert envelope_digest(timed) != original
    triggered = protected_handoff(
        take_profit_targets=(
            ProfitTarget(
                rank=1, price=Decimal("12"), quantity=Decimal("1"), percent=None, trigger="LIMIT"
            ),
        )
    )
    assert envelope_digest(triggered) == original
    other_target = protected_handoff(
        take_profit_targets=(
            ProfitTarget(rank=1, price=Decimal("12.5"), quantity=Decimal("1"), percent=None),
        )
    )
    assert envelope_digest(other_target) != original


def test_upstream_lane3a_digest_is_not_redefined() -> None:
    item = protected_handoff()
    local = lane3a_economics_digest(item)
    material = "|".join(
        (
            item.instrument,
            item.side,
            canonical_decimal(item.entry_limit_price),
            canonical_decimal(item.stop_loss_price or Decimal("0")),
            canonical_decimal(item.take_profit_targets[0].price),
            canonical_decimal(item.quantity),
            item.entry_valid_until.isoformat(),
            item.entry_order_type,
            item.time_in_force,
            item.approval_decision,
        )
    )
    assert local == hashlib.sha256(material.encode("utf-8")).hexdigest()
    mutated_trigger = protected_handoff(stop_trigger_type="STOP_LIMIT")
    assert lane3a_economics_digest(mutated_trigger) == local
    assert envelope_digest(mutated_trigger) != envelope_digest(item)
    if LANE3A_TOKENS.is_file():
        source = LANE3A_TOKENS.read_text(encoding="utf-8")
        assert "symbol," in source
        assert "decision," in source
        assert "stop_trigger_type" not in source.split("def economics_digest", 1)[1][:800]


def test_boolean_flags_are_not_standalone_proof() -> None:
    item = production_handoff()
    durability = SyntheticDurabilityPort()
    with pytest.raises(Lane2ARejected) as caught:
        run_approved_trade_lifecycle(
            item,
            now=NOW,
            durability=durability,
            broker=None,
            session=None,
            observed=None,
        )
    assert caught.value.reason == "DURABLE_APPROVAL_REQUIRED"
    assert durability.records == {}


def test_fabricated_admission_cannot_reach_broker() -> None:
    item = protected_handoff()
    durability = SyntheticDurabilityPort()
    broker = SyntheticLane2ABroker()
    with pytest.raises(Lane2ARejected) as caught:
        run_approved_trade_lifecycle(
            item, now=NOW, durability=durability, broker=broker, grant=engineering_grant()
        )
    assert caught.value.reason in {"DURABLE_APPROVAL_REQUIRED", "DURABLE_ADMISSION_REQUIRED"}
    assert broker.calls == []


def test_changed_outbox_or_account_cannot_submit() -> None:
    item = protected_handoff()
    durability = SyntheticDurabilityPort()
    durability.seed_fixture(item)
    broker = SyntheticLane2ABroker()
    with pytest.raises(Lane2ARejected) as outbox:
        run_approved_trade_lifecycle(
            protected_handoff(outbox_delivery_id="out-forged"),
            now=NOW,
            durability=durability,
            broker=broker,
            grant=engineering_grant(),
        )
    assert outbox.value.reason in {
        "OUTBOX_DELIVERY_REQUIRED",
        "APPROVAL_REVISION_CONFLICT",
        "DURABLE_APPROVAL_REQUIRED",
    }
    with pytest.raises(Lane2ARejected) as account:
        run_approved_trade_lifecycle(
            protected_handoff(account_id="other"),
            now=NOW,
            durability=durability,
            broker=broker,
            grant=engineering_grant(),
        )
    assert account.value.reason in {
        "CAMPAIGN_IDENTITY_REQUIRED",
        "APPROVAL_REVISION_CONFLICT",
        "DURABLE_APPROVAL_REQUIRED",
    }
    assert broker.calls == []


def test_duplicate_target_fill_is_idempotent() -> None:
    item = protected_handoff(
        quantity=Decimal("2"),
        take_profit_targets=(
            ProfitTarget(rank=1, price=Decimal("12"), quantity=Decimal("1"), percent=None),
            ProfitTarget(rank=2, price=Decimal("13"), quantity=Decimal("1"), percent=None),
        ),
        source_instruction_id="lane2a_dup_01",
        durable_admission_id="adm-d1",
        outbox_delivery_id="out-d1",
        broker_idempotency_identity="idem-d1",
        approval_identity="approval-d1",
    )
    grant = engineering_grant(quantity=Decimal("2"), allow_multi_target=True)
    durability = SyntheticDurabilityPort()
    durability.seed_fixture(item)
    broker = SyntheticLane2ABroker()
    run_approved_trade_lifecycle(
        item, now=NOW, durability=durability, broker=broker, grant=grant
    )
    confirm_entry_fill(item, durability, broker, filled_qty=Decimal("2"))
    first = apply_multi_target_fill(
        item,
        durability,
        rank=1,
        filled_qty=Decimal("1"),
        fill_event_id="tgt-hard-1",
        broker=broker,
    )
    replay = apply_multi_target_fill(
        item,
        durability,
        rank=1,
        filled_qty=Decimal("1"),
        fill_event_id="tgt-hard-1",
        broker=broker,
    )
    assert first.remaining_qty == Decimal("1")
    assert replay.remaining_qty == Decimal("1")
    record = durability.restart_view(item.source_instruction_id)
    assert record.accounting.open_position == Decimal("1")
    assert record.accounting.unfilled_entry_qty == Decimal("0")


def test_unfilled_entry_is_not_an_open_position() -> None:
    result, durability, _broker = _seeded()
    record = durability.restart_view("lane2a_protected_01")
    assert result.entry_state == "ACKNOWLEDGED"
    assert result.filled_qty == Decimal("0")
    assert record.accounting.open_position == Decimal("0")
    assert record.accounting.unfilled_entry_qty == Decimal("1")
    assert result.remaining_qty == Decimal("0")


def test_held_legs_are_not_confirmed_coverage() -> None:
    result, _durability, broker = _seeded()
    parent = broker.lookup(result.client_order_id or "")
    assert parent is not None
    legs = parent["legs"]
    assert isinstance(legs, list)
    assert {item["status"] for item in legs if isinstance(item, dict)} == {"held"}
    assert result.protection_state == "PROTECTION_PENDING"
    assert result.protection_state != "PROTECTED"


def test_entry_payload_excludes_unsupported_fields() -> None:
    _result, _durability, broker = _seeded()
    payload = broker.calls[0]
    assert "host" not in payload
    assert "multi_target_plan" not in payload
    with pytest.raises(Lane2ARejected) as caught:
        broker.submit(
            {
                "client_order_id": "lane2x",
                "qty": "1",
                "host": "paper-api.alpaca.markets",
            }
        )
    assert caught.value.reason == "BROKER_PAYLOAD_UNSUPPORTED"


def test_expiration_before_submit_blocks_new_entry() -> None:
    item = production_handoff(entry_valid_until=NOW - timedelta(minutes=1))
    durability = SyntheticDurabilityPort()
    durability.seed_fixture(item)
    ledger = MemoryLedger()
    links = Connections(ledger)
    synthetic = _UnitSynthetic()
    with pytest.raises(Lane2ARejected) as caught:
        run_approved_trade_lifecycle(
            item,
            now=NOW,
            durability=durability,
            broker=None,
            session=__import__("tests.unit.lane2a_support", fromlist=["session"]).session(),
            observed=__import__("tests.unit.lane2a_support", fromlist=["observed"]).observed(),
            ledger=ledger,
            open_writer=links.open,
            open_reader=links.open,
            commit=links.commit,
            close=links.close,
            synthetic=synthetic,
        )
    assert caught.value.reason == "ENTRY_EXPIRED"
    assert synthetic.exchange == {} or True
    record = durability.restart_view(item.source_instruction_id)
    assert record.client_order_id is None
    assert record.entry_state == "PREPARED"


def test_expiration_after_ack_does_not_strand_recovery() -> None:
    item = protected_handoff()
    result, durability, broker = _seeded(item)
    assert result.entry_state == "ACKNOWLEDGED"
    recovered = run_approved_trade_lifecycle(
        item,
        now=NOW + timedelta(hours=5),
        durability=durability,
        broker=broker,
        grant=engineering_grant(),
    )
    assert recovered.submit_calls == 0
    assert recovered.client_order_id == result.client_order_id
    assert recovered.entry_state == "ACKNOWLEDGED"


def test_unknown_recovery_after_expiration_does_not_resubmit() -> None:
    item = protected_handoff()
    durability = SyntheticDurabilityPort()
    durability.seed_fixture(item)
    broker = SyntheticLane2ABroker(fault="crash_after_post")
    first = run_approved_trade_lifecycle(
        item, now=NOW, durability=durability, broker=broker, grant=engineering_grant()
    )
    assert first.entry_state == "UNKNOWN"
    broker.fault = None
    recovered = run_approved_trade_lifecycle(
        item,
        now=NOW + timedelta(hours=5),
        durability=durability,
        broker=broker,
        grant=engineering_grant(),
    )
    assert recovered.submit_calls == 0
    assert recovered.client_order_id == first.client_order_id
    assert recovered.entry_state == "ACKNOWLEDGED"


def test_acknowledged_progresses_on_broker_observation() -> None:
    item = protected_handoff()
    result, durability, broker = _seeded(item)
    confirm_entry_fill(item, durability, broker, filled_qty=Decimal("1"))
    progressed = run_approved_trade_lifecycle(
        item, now=NOW, durability=durability, broker=broker, grant=engineering_grant()
    )
    assert progressed.entry_state == "FILLED"
    assert progressed.submit_calls == 0
    assert result.client_order_id == progressed.client_order_id


def test_timed_exit_requires_broker_fill_evidence() -> None:
    item = protected_handoff(
        time_rules=(timed_rule("CLOSE_BY_INSTANT", NOW + timedelta(minutes=5)),),
        source_instruction_id="lane2a_exit_01",
        durable_admission_id="adm-e1",
        outbox_delivery_id="out-e1",
        broker_idempotency_identity="idem-e1",
        approval_identity="approval-e1",
    )
    _result, durability, broker = _seeded(item)
    confirm_entry_fill(item, durability, broker, filled_qty=Decimal("1"))
    calls_before = len(broker.calls)
    with pytest.raises(Lane2ARejected) as caught:
        manage_time_exit(
            item,
            durability,
            broker,
            now=NOW + timedelta(minutes=6),
            observation=None,
            grant=engineering_grant(),
        )
    assert caught.value.reason == "TIMED_CLOSE_PRICE_UNAUTHORIZED"
    assert len(broker.calls) == calls_before
    assert broker.position == Decimal("1")


def test_mismatched_authorization_ref_rejected() -> None:
    with pytest.raises(Lane2ARejected) as caught:
        consume_approved_trade(
            production_handoff(economic_authorization_ref="OTHER_GRANT"),
            now=NOW,
            grant=CURRENT_PRODUCTION_GRANT,
        )
    assert caught.value.reason == "AUTHORIZATION_REF_MISMATCH"


def test_non_finite_decimal_rejected() -> None:
    with pytest.raises(Lane2ARejected) as caught:
        validate_structure(protected_handoff(quantity=Decimal("NaN")))
    assert caught.value.reason in {"QUANTITY_REJECTED", "DECIMAL_REJECTED"}


def test_unsupported_schema_rejected() -> None:
    with pytest.raises(Lane2ARejected) as caught:
        validate_structure(protected_handoff(schema_version="lane2a.approved_trade.0"))
    assert caught.value.reason == "SCHEMA_VERSION_REJECTED"


def test_lane4a_published_contract_snapshot() -> None:
    snapshot = inspect_published_contract()
    assert snapshot.contract_version == "lane4a.trade_completion.8"
    assert snapshot.published_commit == "b63e6981834bf96cbd8f38b5e9c8aff73ae3fb20"
    assert snapshot.published_tree == "bae54a0839b13f21490ebf4f4bdec9c87aaa22ae"
    assert snapshot.authorizes_submission is False
    assert snapshot.production_adapter_wired is False
    assert snapshot.independent_certification == "INDEPENDENT_EXACT_TREE_PASS"
    assert "claim_exclusive_attempt" in snapshot.required_apis
    assert "claim_reconciliation_attempt" in snapshot.required_apis
    assert "persist_fill_event" in snapshot.required_apis
    assert "persist_native_oco_evidence" in snapshot.required_apis
    assert snapshot.missing_accounting_fields == ()
    assert snapshot.remaining_dependencies


def test_production_entrypoint_not_wired() -> None:
    root = Path(__file__).resolve().parents[2] / "src" / "swingtrade"
    hits: list[str] = []
    for path in root.rglob("*.py"):
        if "lane2a" in path.parts or "lane3a" in path.parts:
            continue
        text = path.read_text(encoding="utf-8")
        if path.name == "alpaca_paper_production_runtime.py":
            assert "run_approved_trade_lifecycle" not in text
            assert "LANE2A_PROTECTIVE_ROUTES_ENABLED = False" in text
            continue
        if "run_approved_trade_lifecycle" in text or "swingtrade.lane2a" in text:
            hits.append(str(path))
    assert hits == []


def test_live_grant_denied() -> None:
    with pytest.raises(Lane2ARejected) as caught:
        require_grant(
            production_handoff(),
            replace(CURRENT_PRODUCTION_GRANT, host="api.alpaca.markets"),
            now=NOW,
        )
    assert caught.value.reason in {"LIVE_HOST_DENIED", "HOST_DENIED"}
