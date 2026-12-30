"""Completion schema, Decimal identity, and market-calendar rules."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from swingtrade.lane3a.calendar_rules import session_close_instant
from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.schema import ProfitTarget, TimeRule, complete_instruction
from swingtrade.lane3a.types import LIVE_HOST, FieldProvenance, ProvenancedValue, TimeRuleKind
from tests.unit.lane3a_support import DIGEST, FINGERPRINT, RECEIVED

ENTRY = ProvenancedValue("10", FieldProvenance.STATSEDGE_SOURCE)
STOP = ProvenancedValue("9", FieldProvenance.OPERATOR_SUPPLIED)
QTY = ProvenancedValue("1", FieldProvenance.OPERATOR_SUPPLIED)
SIDE = ProvenancedValue("BUY", FieldProvenance.STATSEDGE_SOURCE)
SYMBOL = ProvenancedValue("AAPL", FieldProvenance.STATSEDGE_SOURCE)
LIMIT = ProvenancedValue("LIMIT", FieldProvenance.OPERATOR_SUPPLIED)
DAY = ProvenancedValue("DAY", FieldProvenance.OPERATOR_SUPPLIED)
VALID = datetime(2026, 12, 23, 20, 0, tzinfo=UTC)


def _complete(**overrides: object):
    payload = {
        "source_instruction_id": "statsedge_idea_01",
        "source_content_digest": DIGEST,
        "source_fingerprint": FINGERPRINT,
        "source_received_at": RECEIVED,
        "source_signal_at": RECEIVED,
        "approval_request_id": "apr_01",
        "completion_revision": 1,
        "instrument": SYMBOL,
        "side": SIDE,
        "quantity": QTY,
        "entry_order_type": LIMIT,
        "entry_limit_price": ENTRY,
        "time_in_force": DAY,
        "entry_valid_until": VALID,
        "max_notional": Decimal("500"),
        "stop_loss_price": STOP,
        "stop_trigger_type": "LAST",
        "targets": (
            ProfitTarget(Decimal("12"), Decimal("1"), None, FieldProvenance.OPERATOR_SUPPLIED),
        ),
        "time_rules": (),
        "economic_authorization_ref": "SYNTHETIC",
        "approval_identity": "apr_01",
        "approval_expiration": VALID,
        "campaign_id": "LANE3A_OFFLINE_CAMPAIGN",
    }
    payload.update(overrides)
    return complete_instruction(**payload)  # type: ignore[arg-type]


def test_complete_instruction_is_paper_only_and_not_executable() -> None:
    instruction = _complete()
    assert instruction.environment == "PAPER"
    assert instruction.instruction_status == "APPROVED_NOT_EXECUTABLE"
    assert instruction.schema_version == "lane3a.completion.1"
    assert instruction.target_quantities() == (Decimal("1"),)


def test_multi_target_allocation_cannot_exceed_position() -> None:
    instruction = _complete(
        targets=(
            ProfitTarget(Decimal("12"), Decimal("0.5"), None, FieldProvenance.OPERATOR_SUPPLIED),
            ProfitTarget(Decimal("13"), Decimal("0.5"), None, FieldProvenance.OPERATOR_SUPPLIED),
        )
    )
    assert instruction.target_quantities() == (Decimal("0.5"), Decimal("0.5"))
    with pytest.raises(TradeCompletionRejected) as caught:
        _complete(
            targets=(
                ProfitTarget(
                    Decimal("12"), Decimal("0.6"), None, FieldProvenance.OPERATOR_SUPPLIED
                ),
                ProfitTarget(
                    Decimal("13"), Decimal("0.6"), None, FieldProvenance.OPERATOR_SUPPLIED
                ),
            )
        )
    assert caught.value.code == "TARGET_ALLOCATION_EXCEEDS_POSITION"


def test_live_host_is_rejected() -> None:
    with pytest.raises(TradeCompletionRejected) as caught:
        _complete(host=LIVE_HOST)
    assert caught.value.code == "LIVE_HOST_DENIED"


def test_weekend_holiday_and_naive_timestamps_fail_closed() -> None:
    with pytest.raises(TradeCompletionRejected) as weekend:
        _complete(entry_valid_until=datetime(2026, 12, 26, 20, 0, tzinfo=UTC))
    assert weekend.value.code == "INVALID_MARKET_DATE"
    with pytest.raises(TradeCompletionRejected) as holiday:
        _complete(entry_valid_until=datetime(2026, 12, 25, 20, 0, tzinfo=UTC))
    assert holiday.value.code == "INVALID_MARKET_DATE"
    with pytest.raises(TradeCompletionRejected) as naive:
        _complete(entry_valid_until=datetime(2026, 12, 23, 20, 0))
    assert naive.value.code == "NAIVE_TIMESTAMP_REJECTED"


def test_early_close_and_dst_session_end() -> None:
    early = session_close_instant("2026-12-24")
    assert early.hour == 13
    dst = session_close_instant("2026-03-09")
    assert dst.hour == 16
    assert dst.utcoffset() is not None
    assert dst.utcoffset().total_seconds() == -4 * 3600
    winter = session_close_instant("2026-12-23")
    assert winter.utcoffset() is not None
    assert winter.utcoffset().total_seconds() == -5 * 3600
    rule = TimeRule(
        TimeRuleKind.CLOSE_AT_SESSION_END,
        None,
        "2026-12-24",
        None,
        FieldProvenance.OPERATOR_SUPPLIED,
    )
    instruction = _complete(time_rules=(rule,))
    assert instruction.time_rules[0].kind is TimeRuleKind.CLOSE_AT_SESSION_END


def test_float_prices_are_rejected() -> None:
    from swingtrade.lane3a.decimals import parse_decimal

    with pytest.raises(TradeCompletionRejected):
        parse_decimal(10.5, field="price")
