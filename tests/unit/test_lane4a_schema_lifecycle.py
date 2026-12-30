"""Offline Lane 4A schema and lifecycle checks. No database socket."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from swingtrade.lane4a.digest import economics_digest
from swingtrade.lane4a.errors import TradeCompletionDurabilityRejected
from swingtrade.lane4a.lifecycle import (
    transition_approval,
    transition_broker,
    transition_email,
)
from swingtrade.lane4a.schema import ProfitTarget, freeze_revision
from swingtrade.lane4a.types import (
    AUTHORIZES_SUBMISSION,
    CONTRACT_VERSION,
    ApprovalState,
    BrokerExecutionState,
    EmailDeliveryState,
    FieldProvenance,
)
from tests.unit.lane4a_support import EXPIRES, NOW, protected_revision, revision

ROOT = Path(__file__).resolve().parents[2]


def test_contract_version_and_submission_flag() -> None:
    assert CONTRACT_VERSION == "lane4a.trade_completion.6"
    assert AUTHORIZES_SUBMISSION is False


def test_missing_stop_is_not_defaulted() -> None:
    frozen = revision()
    assert frozen.stop_loss_price is None
    with pytest.raises(TradeCompletionDurabilityRejected) as caught:
        protected_revision(stop_loss_price=None)
    assert caught.value.code == "STOP_LOSS_PRICE_UNRESOLVED"


def test_live_host_is_denied() -> None:
    with pytest.raises(TradeCompletionDurabilityRejected) as caught:
        revision(host="api.alpaca.markets")
    assert caught.value.code == "LIVE_HOST_DENIED"


def test_economics_digest_matches_lane3a_material() -> None:
    frozen = protected_revision()
    expected = economics_digest(
        symbol="AAPL",
        side="BUY",
        entry_limit="190.5",
        stop_loss="185",
        targets=("198",),
        quantity="1",
        valid_until=EXPIRES.isoformat(),
        order_type="LIMIT",
        time_in_force="DAY",
        decision="APPROVE",
    )
    assert frozen.economics_digest == expected


def test_changed_limit_changes_digest() -> None:
    first = revision()
    second = revision(entry_limit_price=Decimal("191.00"))
    assert first.economics_digest != second.economics_digest


def test_approval_email_and_broker_states_are_separate() -> None:
    approval = transition_approval(
        ApprovalState.IDEA_RECORDED, ApprovalState.COMPLETION_PENDING, reason="detected"
    )
    email = transition_email(
        EmailDeliveryState.NONE, EmailDeliveryState.INTENT_RECORDED, reason="intent"
    )
    broker = transition_broker(
        BrokerExecutionState.NONE, BrokerExecutionState.ADMITTED, reason="admit"
    )
    assert approval is ApprovalState.COMPLETION_PENDING
    assert email is EmailDeliveryState.INTENT_RECORDED
    assert broker is BrokerExecutionState.ADMITTED


def test_illegal_transition_fails_closed() -> None:
    with pytest.raises(TradeCompletionDurabilityRejected) as caught:
        transition_approval(
            ApprovalState.APPROVAL_EXPIRED, ApprovalState.APPROVAL_ACCEPTED, reason="late"
        )
    assert caught.value.code == "ILLEGAL_TRANSITION"


def test_unknown_broker_does_not_return_to_admitted() -> None:
    with pytest.raises(TradeCompletionDurabilityRejected):
        transition_broker(
            BrokerExecutionState.UNKNOWN, BrokerExecutionState.ADMITTED, reason="retry"
        )


def test_timezone_naive_instant_rejected() -> None:
    with pytest.raises(TradeCompletionDurabilityRejected) as caught:
        revision(entry_valid_until=NOW.replace(tzinfo=None))
    assert caught.value.code == "TIMEZONE_REQUIRED"


def test_schema_sql_is_additive_and_not_an_alembic_revision() -> None:
    versions = list((ROOT / "migrations" / "versions").glob("*.py"))
    names = {path.name for path in versions}
    assert "0005_trade_completion_approval.py" not in names
    sql = (ROOT / "src" / "swingtrade" / "lane4a" / "schema.sql").read_text(encoding="utf-8")
    assert "lane4a_approval_requests" in sql
    assert "lane4a_broker_order_accounting" in sql
    assert "lane4a_exit_observations" in sql
    assert "lane4a_accounting_discrepancies" in sql
    assert "lane4a_native_oco_evidence" in sql
    assert "lane4a_protected_lifecycles" in sql
    assert "lane4a_fill_economics" in sql
    assert "lane4a_broker_position_observations" in sql
    assert "DROP TABLE" not in sql
    assert "instruction_receipts" not in sql


def test_multi_target_requires_allocation() -> None:
    with pytest.raises(TradeCompletionDurabilityRejected) as caught:
        freeze_revision(
            source_instruction_id="idea_aapl_0001",
            source_content_digest="aa" * 32,
            source_fingerprint="cc" * 32,
            approval_request_id="apr_lane4a_0001",
            completion_revision=1,
            instrument="AAPL",
            side="BUY",
            quantity=Decimal("1"),
            entry_order_type="LIMIT",
            entry_limit_price=Decimal("190.50"),
            time_in_force="DAY",
            entry_valid_until=EXPIRES,
            stop_loss_price=Decimal("185.00"),
            stop_trigger_type="STOP",
            targets=(
                ProfitTarget(
                    price=Decimal("198.00"),
                    quantity=None,
                    percent=None,
                    provenance=FieldProvenance.OPERATOR_SUPPLIED,
                ),
            ),
            time_rules=(),
            campaign_id="campaign_paper_001",
            approval_identity="attended_confirm_0001",
            approval_expiration=EXPIRES,
            timezone="America/New_York",
            calendar="XNYS",
            field_provenance=(),
        )
    assert caught.value.code == "TARGET_ALLOCATION_MISSING"


def test_expired_window_is_in_the_past_relative_to_late_reply() -> None:
    frozen = revision()
    assert frozen.approval_expiration == EXPIRES
    assert EXPIRES - timedelta(hours=4) == NOW
