"""Synthetic Lane 2A fixtures. These are not operational grants."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from swingtrade.alpaca_paper_campaign import PAPER_HOST
from swingtrade.alpaca_paper_lifecycle import ObservationSet, SessionFacts
from swingtrade.lane2a.authority import EconomicGrant
from swingtrade.lane2a.contract import (
    ApprovedTradeHandoff,
    ProfitTarget,
    TimeRule,
    lane3a_economics_digest,
)
from swingtrade.lane2a.errors import Lane2ARejected

NOW = datetime(2026, 12, 21, 15, 0, tzinfo=UTC)
DIGEST = "a" * 64
FINGERPRINT = "b" * 64
RECEIPT = "c" * 64


def engineering_grant(**overrides: object) -> EconomicGrant:
    values: dict[str, object] = {
        "grant_id": "SYNTHETIC_ENGINEERING_NOT_OPERATIONAL",
        "host": PAPER_HOST,
        "instrument": "AAPL",
        "entry_side": "BUY",
        "quantity": Decimal("1"),
        "order_type": "LIMIT",
        "time_in_force": "DAY",
        "max_notional": Decimal("500"),
        "allow_sell_entry": False,
        "allow_close_exit": True,
        "allow_stop": True,
        "allow_target": True,
        "allow_bracket": True,
        "allow_multi_target": False,
        "allow_timed_exit": True,
        "expires_at": datetime(2027, 1, 4, 16, 42, 11, tzinfo=UTC),
        "operational": False,
    }
    values.update(overrides)
    return EconomicGrant(**values)  # type: ignore[arg-type]


def handoff(**overrides: object) -> ApprovedTradeHandoff:
    values: dict[str, object] = {
        "schema_version": "lane2a.approved_trade.1",
        "source_instruction_id": "lane2a_aapl_01",
        "source_content_digest": DIGEST,
        "source_fingerprint": FINGERPRINT,
        "completion_revision": 1,
        "approval_request_id": "req-1",
        "approval_identity": "approval-1",
        "approval_receipt_digest": RECEIPT,
        "approval_expiration": NOW + timedelta(hours=4),
        "campaign_id": "camp",
        "account_id": "acct",
        "durable_admission_id": "adm-1",
        "outbox_delivery_id": "out-1",
        "instrument": "AAPL",
        "side": "BUY",
        "quantity": Decimal("1"),
        "entry_order_type": "LIMIT",
        "entry_limit_price": Decimal("10"),
        "time_in_force": "DAY",
        "entry_valid_until": NOW + timedelta(hours=3),
        "max_notional": Decimal("500"),
        "stop_loss_price": None,
        "stop_trigger_type": None,
        "take_profit_targets": (),
        "time_rules": (),
        "host": PAPER_HOST,
        "economic_authorization_ref": "SYNTHETIC_ENGINEERING_NOT_OPERATIONAL",
        "broker_idempotency_identity": "idem-1",
        "entry_eligible": True,
        "exit_eligible": True,
        "attended_confirmation": True,
        "durable_approval": True,
        "authenticated": True,
        "gmail_callback": False,
        "instruction_status": "APPROVED_DURABLY_ADMITTED",
    }
    values.update(overrides)
    item = ApprovedTradeHandoff(**values)  # type: ignore[arg-type]
    if not item.upstream_approval_digest:
        try:
            item = replace(item, upstream_approval_digest=lane3a_economics_digest(item))
        except Lane2ARejected:
            return item
    return item


def production_handoff(**overrides: object) -> ApprovedTradeHandoff:
    values: dict[str, object] = {
        "economic_authorization_ref": "CURRENT_AAPL_BUY_1_LIMIT_DAY",
    }
    values.update(overrides)
    return handoff(**values)


def protected_handoff(**overrides: object) -> ApprovedTradeHandoff:
    values: dict[str, object] = {
        "stop_loss_price": Decimal("9"),
        "stop_trigger_type": "STOP",
        "take_profit_targets": (
            ProfitTarget(rank=1, price=Decimal("12"), quantity=Decimal("1"), percent=None),
        ),
        "source_instruction_id": "lane2a_protected_01",
        "durable_admission_id": "adm-p1",
        "outbox_delivery_id": "out-p1",
        "broker_idempotency_identity": "idem-p1",
        "approval_identity": "approval-p1",
    }
    values.update(overrides)
    return handoff(**values)


def session() -> SessionFacts:
    return SessionFacts(
        attested=True,
        windows_identity_ok=True,
        signed_campaign_ok=True,
        started_at=NOW - timedelta(minutes=10),
        runtime_role_certified=True,
    )


def observed() -> ObservationSet:
    return ObservationSet(
        account_id="acct",
        clock_open=True,
        asset_tradable=True,
        position=Decimal("0"),
        open_orders=0,
        day_count=0,
        campaign_count=0,
        observed_at=NOW,
    )


def timed_rule(kind: str, instant: datetime | None = None, **kwargs: object) -> TimeRule:
    return TimeRule(
        kind=kind,
        instant=instant,
        session_date=(
            kwargs.get("session_date")
            if isinstance(kwargs.get("session_date"), str)
            else None
        ),
        condition=(
            kwargs.get("condition") if isinstance(kwargs.get("condition"), str) else None
        ),
    )
