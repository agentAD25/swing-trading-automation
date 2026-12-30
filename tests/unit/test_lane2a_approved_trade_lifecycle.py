"""Synthetic Lane 2A lifecycle tests A-Z. No broker POST and no LIVE."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from swingtrade.alpaca_paper_campaign import LIVE_HOST
from swingtrade.lane2a.authority import CURRENT_PRODUCTION_GRANT
from swingtrade.lane2a.broker import SyntheticLane2ABroker
from swingtrade.lane2a.contract import ProfitTarget
from swingtrade.lane2a.durability import SyntheticDurabilityPort
from swingtrade.lane2a.errors import Lane2ARejected
from swingtrade.lane2a.exits import MarketObservation, market_closed_at, session_close_instant
from swingtrade.lane2a.lifecycle import (
    apply_multi_target_fill,
    confirm_entry_fill,
    consume_approved_trade,
    manage_time_exit,
    run_approved_trade_lifecycle,
    trigger_protective_leg,
)
from tests.unit.lane2a_support import (
    NOW,
    engineering_grant,
    observed,
    production_handoff,
    protected_handoff,
    session,
    timed_rule,
)
from tests.unit.test_alpaca_paper_lifecycle import Connections, MemoryLedger, _UnitSynthetic

EASTERN = ZoneInfo("America/New_York")


def _ports():
    ledger = MemoryLedger()
    links = Connections(ledger)
    return ledger, links, _UnitSynthetic()


def _run_entry(item=None, **kwargs):
    ledger, links, synthetic = _ports()
    durability = SyntheticDurabilityPort()
    admitted = item or production_handoff()
    durability.seed_fixture(admitted)
    result = run_approved_trade_lifecycle(
        admitted,
        now=NOW,
        durability=durability,
        broker=None,
        session=session(),
        observed=observed(),
        ledger=ledger,
        open_writer=links.open,
        open_reader=links.open,
        commit=links.commit,
        close=links.close,
        synthetic=synthetic,
        **kwargs,
    )
    return result, durability, ledger, synthetic


def _run_protected(item=None, broker=None, grant=None, **kwargs):
    durability = SyntheticDurabilityPort()
    active_broker = broker or SyntheticLane2ABroker()
    admitted = item or protected_handoff()
    durability.seed_fixture(admitted)
    result = run_approved_trade_lifecycle(
        admitted,
        now=NOW,
        durability=durability,
        broker=active_broker,
        grant=grant or engineering_grant(),
        **kwargs,
    )
    return result, durability, active_broker


def test_a_valid_aapl_buy_limit_day() -> None:
    result, durability, ledger, synthetic = _run_entry()
    assert result.entry_state == "ACKNOWLEDGED"
    assert result.submit_calls == 1
    assert result.protection_state == "UNPROTECTED"
    assert result.resubmit_permitted is False
    assert len(ledger.rows) == 1
    assert synthetic.exchange  # certified synthetic boundary used
    record = durability.restart_view("lane2a_aapl_01")
    assert record.client_order_id is not None
    assert record.client_order_id.startswith("lane2")


def test_b_invalid_quantity_two() -> None:
    with pytest.raises(Lane2ARejected) as caught:
        consume_approved_trade(production_handoff(quantity=Decimal("2")), now=NOW)
    assert caught.value.reason == "QUANTITY_REJECTED"


def test_c_invalid_instrument() -> None:
    with pytest.raises(Lane2ARejected) as caught:
        consume_approved_trade(production_handoff(instrument="MSFT"), now=NOW)
    assert caught.value.reason == "CAMPAIGN_EXTENSION_REQUIRED"


def test_d_unauthorized_sell() -> None:
    with pytest.raises(Lane2ARejected) as caught:
        consume_approved_trade(production_handoff(side="SELL"), now=NOW)
    assert caught.value.reason == "SELL_ENTRY_DENIED"


def test_e_expired_authorization() -> None:
    with pytest.raises(Lane2ARejected) as caught:
        consume_approved_trade(
            production_handoff(approval_expiration=NOW - timedelta(minutes=1)), now=NOW
        )
    assert caught.value.reason == "AUTHORIZATION_EXPIRED"


def test_f_duplicate_instruction() -> None:
    result, durability, _ledger, _synthetic = _run_entry()
    assert result.submit_calls == 1
    replay = run_approved_trade_lifecycle(
        production_handoff(),
        now=NOW,
        durability=durability,
        broker=None,
        session=session(),
        observed=observed(),
        ledger=MemoryLedger(),
        open_writer=lambda: object(),
        open_reader=lambda: object(),
        commit=lambda _c: None,
        synthetic=_UnitSynthetic(),
    )
    assert replay.submit_calls == 0
    assert replay.resubmit_permitted is False


def test_g_changed_approval_revision() -> None:
    durability = SyntheticDurabilityPort()
    durability.seed_fixture(protected_handoff())
    with pytest.raises(Lane2ARejected) as caught:
        durability.seed_fixture(
            protected_handoff(completion_revision=2, entry_limit_price=Decimal("11"))
        )
    assert caught.value.reason == "APPROVAL_REVISION_CONFLICT"


def test_h_broker_entry_acknowledgment() -> None:
    result, _durability, broker = _run_protected()
    assert result.entry_state == "ACKNOWLEDGED"
    assert result.protection_state == "PROTECTION_PENDING"
    assert broker.calls[0]["order_class"] == "bracket"


def test_i_broker_reject() -> None:
    result, _durability, _broker = _run_protected(broker=SyntheticLane2ABroker(fault="reject"))
    assert result.entry_state == "REJECTED"
    assert result.protection_state != "PROTECTED"


def test_j_broker_unknown() -> None:
    result, durability, _broker = _run_protected(broker=SyntheticLane2ABroker(fault="unknown"))
    assert result.entry_state == "UNKNOWN"
    assert result.reason == "BROKER_OUTCOME_UNKNOWN"
    replay = run_approved_trade_lifecycle(
        protected_handoff(),
        now=NOW,
        durability=durability,
        broker=SyntheticLane2ABroker(),
        grant=engineering_grant(),
    )
    assert replay.submit_calls == 0
    assert replay.resubmit_permitted is False


def test_k_crash_immediately_after_broker_post_boundary() -> None:
    result, durability, broker = _run_protected(crash_after_post=True)
    assert result.entry_state == "UNKNOWN"
    assert broker.lookup(result.client_order_id or "") is not None
    recovered = run_approved_trade_lifecycle(
        protected_handoff(),
        now=NOW,
        durability=durability,
        broker=broker,
        grant=engineering_grant(),
    )
    assert recovered.submit_calls == 0
    assert recovered.reason == "RECONCILED"
    assert recovered.entry_state == "ACKNOWLEDGED"


def test_l_reconciliation_finds_previously_accepted_order() -> None:
    broker = SyntheticLane2ABroker(fault="crash_after_post")
    result, durability, _broker = _run_protected(broker=broker)
    broker.fault = None
    recovered = run_approved_trade_lifecycle(
        protected_handoff(),
        now=NOW,
        durability=durability,
        broker=broker,
        grant=engineering_grant(),
    )
    assert result.entry_state == "UNKNOWN"
    assert recovered.entry_state == "ACKNOWLEDGED"
    assert recovered.submit_calls == 0


def test_m_partial_entry_fill() -> None:
    result, durability, broker = _run_protected()
    filled = confirm_entry_fill(
        protected_handoff(), durability, broker, filled_qty=Decimal("0.5")
    )
    assert result.entry_state == "ACKNOWLEDGED"
    assert filled.entry_state == "PARTIALLY_FILLED"
    assert filled.protection_state == "PROTECTION_GAP"
    assert filled.protection_state != "PROTECTED"


def test_n_entry_filled_and_protective_orders_accepted() -> None:
    _result, durability, broker = _run_protected()
    filled = confirm_entry_fill(
        protected_handoff(), durability, broker, filled_qty=Decimal("1")
    )
    assert filled.entry_state == "FILLED"
    assert filled.protection_state == "PROTECTED"


def test_o_protective_stop_rejected() -> None:
    _result, durability, broker = _run_protected(broker=SyntheticLane2ABroker(fault="stop_reject"))
    filled = confirm_entry_fill(
        protected_handoff(), durability, broker, filled_qty=Decimal("1")
    )
    assert filled.entry_state == "FILLED"
    assert filled.protection_state == "PROTECTION_GAP"
    assert filled.protection_state != "PROTECTED"


def test_p_target_rejected() -> None:
    _result, durability, broker = _run_protected(
        broker=SyntheticLane2ABroker(fault="target_reject")
    )
    filled = confirm_entry_fill(
        protected_handoff(), durability, broker, filled_qty=Decimal("1")
    )
    assert filled.protection_state == "PROTECTION_GAP"


def test_q_stop_triggers_before_target() -> None:
    _result, durability, broker = _run_protected()
    confirm_entry_fill(protected_handoff(), durability, broker, filled_qty=Decimal("1"))
    closed = trigger_protective_leg(
        protected_handoff(), durability, broker, leg="stop_loss"
    )
    assert closed.protection_state == "CLOSED"
    parent = broker.lookup(closed.client_order_id or "")
    assert parent is not None
    legs = parent["legs"]
    assert isinstance(legs, list)
    statuses = {item["leg"]: item["status"] for item in legs if isinstance(item, dict)}
    assert statuses["stop_loss"] == "filled"
    assert statuses["take_profit"] == "canceled"


def test_r_target_fills_before_stop() -> None:
    _result, durability, broker = _run_protected()
    confirm_entry_fill(protected_handoff(), durability, broker, filled_qty=Decimal("1"))
    closed = trigger_protective_leg(
        protected_handoff(), durability, broker, leg="take_profit"
    )
    parent = broker.lookup(closed.client_order_id or "")
    assert parent is not None
    legs = parent["legs"]
    assert isinstance(legs, list)
    statuses = {item["leg"]: item["status"] for item in legs if isinstance(item, dict)}
    assert statuses["take_profit"] == "filled"
    assert statuses["stop_loss"] == "canceled"


def test_s_exit_orders_cancel_or_replace() -> None:
    result, durability, broker = _run_protected()
    assert result.client_order_id is not None
    replaced = broker.replace(result.client_order_id, limit_price="10.5")
    assert replaced["limit_price"] == "10.5"
    canceled = broker.cancel(result.client_order_id)
    assert canceled["status"] == "canceled"
    record = durability.restart_view("lane2a_protected_01")
    assert record.client_order_id == result.client_order_id


def test_t_multiple_targets() -> None:
    item = protected_handoff(
        quantity=Decimal("2"),
        take_profit_targets=(
            ProfitTarget(rank=1, price=Decimal("12"), quantity=Decimal("1"), percent=None),
            ProfitTarget(rank=2, price=Decimal("13"), quantity=Decimal("1"), percent=None),
        ),
        source_instruction_id="lane2a_multi_01",
        durable_admission_id="adm-m1",
        outbox_delivery_id="out-m1",
        broker_idempotency_identity="idem-m1",
        approval_identity="approval-m1",
    )
    grant = engineering_grant(quantity=Decimal("2"), allow_multi_target=True)
    result, durability, broker = _run_protected(item=item, grant=grant)
    assert result.entry_state == "ACKNOWLEDGED"
    filled = confirm_entry_fill(item, durability, broker, filled_qty=Decimal("2"))
    assert filled.filled_qty == Decimal("2")
    first = apply_multi_target_fill(
        item,
        durability,
        rank=1,
        filled_qty=Decimal("1"),
        fill_event_id="tgt-fill-1",
        broker=broker,
    )
    assert first.remaining_qty == Decimal("1")
    with pytest.raises(Lane2ARejected) as caught:
        apply_multi_target_fill(
            item,
            durability,
            rank=2,
            filled_qty=Decimal("2"),
            fill_event_id="tgt-fill-2-over",
            broker=broker,
        )
    assert caught.value.reason == "OVERFILL_DENIED"
    second = apply_multi_target_fill(
        item,
        durability,
        rank=2,
        filled_qty=Decimal("1"),
        fill_event_id="tgt-fill-2",
        broker=broker,
    )
    assert second.remaining_qty == Decimal("0")
    with pytest.raises(Lane2ARejected) as denied:
        consume_approved_trade(
            production_handoff(
                stop_loss_price=Decimal("9"),
                stop_trigger_type="STOP",
                take_profit_targets=(
                    ProfitTarget(rank=1, price=Decimal("12"), quantity=Decimal("1"), percent=None),
                    ProfitTarget(rank=2, price=Decimal("13"), quantity=Decimal("1"), percent=None),
                ),
            ),
            now=NOW,
        )
    assert denied.value.reason in {
        "MULTI_TARGET_UNAUTHORIZED",
        "PROTECTIVE_EXIT_UNAUTHORIZED",
        "TARGET_ALLOCATION_EXCEEDS_POSITION",
    }


def test_u_time_based_closure() -> None:
    item = protected_handoff(
        time_rules=(timed_rule("CLOSE_BY_INSTANT", NOW + timedelta(minutes=5)),),
        source_instruction_id="lane2a_time_01",
        durable_admission_id="adm-t1",
        outbox_delivery_id="out-t1",
        broker_idempotency_identity="idem-t1",
        approval_identity="approval-t1",
    )
    _result, durability, broker = _run_protected(item=item)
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
    replay = manage_time_exit(
        item,
        durability,
        broker,
        now=NOW + timedelta(minutes=7),
        observation=None,
        grant=engineering_grant(),
    )
    assert replay.reason == "AMBIGUOUS_RESULT_NO_RESUBMIT"
    assert replay.remaining_qty == Decimal("1")


def test_v_dst_transition() -> None:
    before = datetime(2026, 3, 8, 6, 30, tzinfo=UTC)
    after = datetime(2026, 3, 8, 7, 30, tzinfo=UTC)
    assert before.astimezone(EASTERN).dst() != after.astimezone(EASTERN).dst()
    close_at = session_close_instant("2026-03-09")
    assert close_at.tzinfo is not None
    assert close_at.hour == 16


def test_w_market_holiday_closed_session() -> None:
    holiday = datetime(2026, 12, 25, 15, 0, tzinfo=UTC)
    assert market_closed_at(holiday) is True
    early = datetime(2026, 12, 24, 18, 30, tzinfo=UTC)
    assert market_closed_at(early) is True
    item = protected_handoff(
        time_rules=(timed_rule("CLOSE_AT_SESSION_END", session_date="2026-12-24"),),
        source_instruction_id="lane2a_hol_01",
        durable_admission_id="adm-h1",
        outbox_delivery_id="out-h1",
        broker_idempotency_identity="idem-h1",
        approval_identity="approval-h1",
        approval_expiration=datetime(2026, 12, 24, 20, 0, tzinfo=UTC),
        entry_valid_until=datetime(2026, 12, 24, 17, 0, tzinfo=UTC),
    )
    now = datetime(2026, 12, 24, 15, 0, tzinfo=UTC)
    durability = SyntheticDurabilityPort()
    broker = SyntheticLane2ABroker()
    durability.seed_fixture(item)
    run_approved_trade_lifecycle(
        item, now=now, durability=durability, broker=broker, grant=engineering_grant()
    )
    confirm_entry_fill(item, durability, broker, filled_qty=Decimal("1"))
    with pytest.raises(Lane2ARejected) as caught:
        manage_time_exit(
            item,
            durability,
            broker,
            now=datetime(2026, 12, 24, 18, 5, tzinfo=UTC),
            observation=None,
            grant=engineering_grant(),
        )
    assert caught.value.reason == "TIMED_CLOSE_PRICE_UNAUTHORIZED"


def test_x_restart_during_active_exit_management() -> None:
    item = protected_handoff(
        time_rules=(timed_rule("CLOSE_BY_INSTANT", NOW - timedelta(minutes=1)),),
        source_instruction_id="lane2a_restart_01",
        durable_admission_id="adm-r1",
        outbox_delivery_id="out-r1",
        broker_idempotency_identity="idem-r1",
        approval_identity="approval-r1",
    )
    _result, durability, broker = _run_protected(item=item)
    confirm_entry_fill(item, durability, broker, filled_qty=Decimal("1"))
    restarted = durability.restart_view("lane2a_restart_01")
    assert restarted.entry_state == "FILLED"
    with pytest.raises(Lane2ARejected) as caught:
        manage_time_exit(
            item,
            durability,
            broker,
            now=NOW,
            observation=None,
            grant=engineering_grant(),
        )
    assert caught.value.reason == "TIMED_CLOSE_PRICE_UNAUTHORIZED"


def test_y_concurrent_exit_triggers() -> None:
    item = protected_handoff(
        time_rules=(timed_rule("CLOSE_BY_INSTANT", NOW + timedelta(minutes=1)),),
        source_instruction_id="lane2a_conc_01",
        durable_admission_id="adm-c1",
        outbox_delivery_id="out-c1",
        broker_idempotency_identity="idem-c1",
        approval_identity="approval-c1",
    )
    _result, durability, broker = _run_protected(item=item)
    confirm_entry_fill(item, durability, broker, filled_qty=Decimal("1"))
    first = trigger_protective_leg(item, durability, broker, leg="stop_loss")
    second = manage_time_exit(
        item,
        durability,
        broker,
        now=NOW + timedelta(minutes=2),
        observation=None,
        grant=engineering_grant(),
    )
    assert first.protection_state == "CLOSED"
    assert second.remaining_qty == 0
    assert broker.position == Decimal("0")


def test_z_live_explicitly_denied() -> None:
    with pytest.raises(Lane2ARejected) as caught:
        consume_approved_trade(production_handoff(host=LIVE_HOST), now=NOW)
    assert caught.value.reason == "LIVE_HOST_DENIED"
    broker = SyntheticLane2ABroker()
    with pytest.raises(Lane2ARejected) as broker_caught:
        broker.submit({"client_order_id": "lane2x", "qty": "1"}, host=LIVE_HOST)
    assert broker_caught.value.reason == "LIVE_HOST_DENIED"


def test_protection_failure_is_not_classified_protected() -> None:
    _result, durability, broker = _run_protected(broker=SyntheticLane2ABroker(fault="stop_reject"))
    filled = confirm_entry_fill(
        protected_handoff(), durability, broker, filled_qty=Decimal("1")
    )
    assert filled.protection_state == "PROTECTION_GAP"


def test_gmail_callback_is_not_authorization() -> None:
    with pytest.raises(Lane2ARejected) as caught:
        consume_approved_trade(production_handoff(gmail_callback=True), now=NOW)
    assert caught.value.reason == "GMAIL_CALLBACK_NOT_AUTHORIZATION"


def test_http_success_is_not_a_fill() -> None:
    result, _durability, _broker = _run_protected(
        broker=SyntheticLane2ABroker(fault="http_ok_unfilled")
    )
    assert result.entry_state == "ACKNOWLEDGED"
    assert result.filled_qty == Decimal("0")


def test_unsupported_condition_rejected() -> None:
    item = protected_handoff(
        time_rules=(
            timed_rule(
                "EVALUATE_CONDITION_AT",
                NOW + timedelta(minutes=1),
                condition="MADE_UP_SIGNAL",
            ),
        )
    )
    with pytest.raises(Lane2ARejected) as caught:
        consume_approved_trade(item, now=NOW, grant=engineering_grant())
    assert caught.value.reason == "CONDITION_UNSUPPORTED"


def test_missing_condition_data_fail_closed() -> None:
    item = protected_handoff(
        time_rules=(
            timed_rule(
                "EVALUATE_CONDITION_AT",
                NOW - timedelta(minutes=1),
                condition="POSITION_STILL_OPEN",
            ),
        ),
        source_instruction_id="lane2a_cond_01",
        durable_admission_id="adm-k1",
        outbox_delivery_id="out-k1",
        broker_idempotency_identity="idem-k1",
        approval_identity="approval-k1",
    )
    _result, durability, broker = _run_protected(item=item)
    confirm_entry_fill(item, durability, broker, filled_qty=Decimal("1"))
    with pytest.raises(Lane2ARejected) as caught:
        manage_time_exit(
            item,
            durability,
            broker,
            now=NOW,
            observation=None,
            grant=engineering_grant(),
        )
    assert caught.value.reason == "CONDITION_DATA_UNAVAILABLE"
    with pytest.raises(Lane2ARejected) as timed:
        manage_time_exit(
            item,
            durability,
            broker,
            now=NOW,
            observation=MarketObservation(last_price=Decimal("10"), observed_at=NOW),
            grant=engineering_grant(),
        )
    assert timed.value.reason == "TIMED_CLOSE_PRICE_UNAUTHORIZED"


def test_current_grant_refuses_protected_instruction() -> None:
    with pytest.raises(Lane2ARejected) as caught:
        consume_approved_trade(
            production_handoff(
                stop_loss_price=Decimal("9"),
                stop_trigger_type="STOP",
                take_profit_targets=(
                    ProfitTarget(rank=1, price=Decimal("12"), quantity=Decimal("1"), percent=None),
                ),
            ),
            now=NOW,
            grant=CURRENT_PRODUCTION_GRANT,
        )
    assert caught.value.reason == "PROTECTIVE_EXIT_UNAUTHORIZED"


def test_stale_condition_data_fail_closed() -> None:
    item = protected_handoff(
        time_rules=(
            timed_rule(
                "EVALUATE_CONDITION_AT",
                NOW - timedelta(minutes=1),
                condition="POSITION_STILL_OPEN",
            ),
        ),
        source_instruction_id="lane2a_stale_01",
        durable_admission_id="adm-s1",
        outbox_delivery_id="out-s1",
        broker_idempotency_identity="idem-s1",
        approval_identity="approval-s1",
    )
    _result, durability, broker = _run_protected(item=item)
    confirm_entry_fill(item, durability, broker, filled_qty=Decimal("1"))
    with pytest.raises(Lane2ARejected) as caught:
        manage_time_exit(
            item,
            durability,
            broker,
            now=NOW,
            observation=MarketObservation(
                last_price=Decimal("10"), observed_at=NOW, stale=True
            ),
            grant=engineering_grant(),
        )
    assert caught.value.reason == "CONDITION_DATA_UNAVAILABLE"
