"""Economic authorization for Lane 2A. Engineering support is not a grant."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from swingtrade.alpaca_paper_campaign import PAPER_HOST
from swingtrade.alpaca_paper_order_sim import MAX_NOTIONAL, MAX_QTY, SYMBOL
from swingtrade.lane2a.contract import ApprovedTradeHandoff
from swingtrade.lane2a.errors import Lane2ARejected

# Public JSON on canonical main: expires_at=1799080931 (2027-01-04T16:42:11Z).
CURRENT_ECONOMIC_ADMISSION_EXPIRES_AT = datetime.fromtimestamp(1799080931, tz=UTC)
CURRENT_CAMPAIGN_EXPIRES_AT = datetime(2027, 1, 4, 16, 42, 11, tzinfo=UTC)


@dataclass(frozen=True)
class EconomicGrant:
    """One effective economic grant. Synthetic grants are not operational."""

    grant_id: str
    host: str
    instrument: str
    entry_side: str
    quantity: Decimal
    order_type: str
    time_in_force: str
    max_notional: Decimal
    allow_sell_entry: bool
    allow_close_exit: bool
    allow_stop: bool
    allow_target: bool
    allow_bracket: bool
    allow_multi_target: bool
    allow_timed_exit: bool
    expires_at: datetime
    operational: bool


CURRENT_PRODUCTION_GRANT = EconomicGrant(
    grant_id="CURRENT_AAPL_BUY_1_LIMIT_DAY",
    host=PAPER_HOST,
    instrument=SYMBOL,
    entry_side="BUY",
    quantity=MAX_QTY,
    order_type="LIMIT",
    time_in_force="DAY",
    max_notional=MAX_NOTIONAL,
    allow_sell_entry=False,
    allow_close_exit=False,
    allow_stop=False,
    allow_target=False,
    allow_bracket=False,
    allow_multi_target=False,
    allow_timed_exit=False,
    expires_at=CURRENT_ECONOMIC_ADMISSION_EXPIRES_AT,
    operational=True,
)


def require_grant(
    handoff: ApprovedTradeHandoff, grant: EconomicGrant, *, now: datetime
) -> None:
    """Refuse economics that lack an effective grant. LIVE stays denied."""

    if handoff.host != PAPER_HOST or grant.host != PAPER_HOST:
        reason = "LIVE_HOST_DENIED" if handoff.host != PAPER_HOST else "HOST_DENIED"
        raise Lane2ARejected(reason)
    if now >= grant.expires_at:
        raise Lane2ARejected("AUTHORIZATION_EXPIRED")
    if handoff.instrument != grant.instrument:
        raise Lane2ARejected("CAMPAIGN_EXTENSION_REQUIRED")
    if handoff.side == "SELL" and not grant.allow_sell_entry:
        raise Lane2ARejected("SELL_ENTRY_DENIED")
    if handoff.side != grant.entry_side and not (
        handoff.side == "SELL" and grant.allow_sell_entry
    ):
        raise Lane2ARejected("SIDE_REJECTED")
    if handoff.quantity != grant.quantity:
        raise Lane2ARejected("QUANTITY_REJECTED")
    if handoff.entry_order_type != grant.order_type:
        raise Lane2ARejected("ORDER_TYPE_REJECTED")
    if handoff.time_in_force != grant.time_in_force:
        raise Lane2ARejected("TIME_IN_FORCE_REJECTED")
    if handoff.entry_limit_price > grant.max_notional:
        raise Lane2ARejected("NOTIONAL_LIMIT")
    if handoff.quantity * handoff.entry_limit_price > grant.max_notional:
        raise Lane2ARejected("MAX_NOTIONAL_EXCEEDED")
    if handoff.stop_loss_price is not None and not grant.allow_stop:
        raise Lane2ARejected("PROTECTIVE_EXIT_UNAUTHORIZED")
    if handoff.take_profit_targets and not grant.allow_target:
        raise Lane2ARejected("PROTECTIVE_EXIT_UNAUTHORIZED")
    if len(handoff.take_profit_targets) > 1 and not grant.allow_multi_target:
        raise Lane2ARejected("MULTI_TARGET_UNAUTHORIZED")
    if handoff.time_rules and not grant.allow_timed_exit:
        raise Lane2ARejected("TIMED_EXIT_UNAUTHORIZED")
    if handoff.protection_requested() and grant.operational:
        raise Lane2ARejected("PROTECTIVE_EXIT_UNAUTHORIZED")
