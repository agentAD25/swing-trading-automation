"""Economic authorization for Lane 2A. Engineering support is not a grant."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from swingtrade.alpaca_paper_campaign import PAPER_HOST
from swingtrade.alpaca_paper_order_sim import MAX_NOTIONAL, MAX_QTY, SYMBOL
from swingtrade.lane2a.contract import ApprovedTradeHandoff
from swingtrade.lane2a.errors import Lane2ARejected
from swingtrade.statsedge_economic_admission import (
    economic_admission_effective,
    evaluate_economic_admission,
)

# Snapshot labels only. Operational effectiveness is evaluated from the public
# origin/main economic-admission record, not from these constants.
CURRENT_ECONOMIC_ADMISSION_EXPIRES_AT = datetime.fromtimestamp(1799080931, tz=UTC)
CURRENT_CAMPAIGN_EXPIRES_AT = datetime(2027, 1, 4, 16, 42, 11, tzinfo=UTC)
CURRENT_GRANT_ID = "CURRENT_AAPL_BUY_1_LIMIT_DAY"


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
    campaign_id: str = ""
    account_id: str = ""


CURRENT_PRODUCTION_GRANT = EconomicGrant(
    grant_id=CURRENT_GRANT_ID,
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


def load_effective_production_grant(*, now: datetime) -> EconomicGrant:
    """Return the public AAPL PAPER grant only when the accepted evaluator agrees."""

    del now
    if not economic_admission_effective():
        raise Lane2ARejected("AUTHORIZATION_EXPIRED")
    return CURRENT_PRODUCTION_GRANT


def evaluate_public_grant_document(
    document: object,
    *,
    now: int,
    ancestor: bool,
    tree: object,
    source_blob: object,
    recorded_blob: object,
) -> bool:
    """Test seam over the accepted evaluator. Not an independent authority."""

    return evaluate_economic_admission(
        document,
        now=now,
        ancestor=ancestor,
        tree=tree,
        source_blob=source_blob,
        recorded_blob=recorded_blob,
    )


def require_grant(
    handoff: ApprovedTradeHandoff, grant: EconomicGrant, *, now: datetime
) -> None:
    """Refuse economics that lack an effective grant. LIVE stays denied."""

    if handoff.host != PAPER_HOST or grant.host != PAPER_HOST:
        reason = "LIVE_HOST_DENIED" if handoff.host != PAPER_HOST else "HOST_DENIED"
        raise Lane2ARejected(reason)
    if grant.operational:
        if grant.grant_id != CURRENT_GRANT_ID:
            raise Lane2ARejected("AUTHORIZATION_REF_MISMATCH")
        if not economic_admission_effective():
            raise Lane2ARejected("AUTHORIZATION_EXPIRED")
    if now >= grant.expires_at:
        raise Lane2ARejected("AUTHORIZATION_EXPIRED")
    if handoff.economic_authorization_ref != grant.grant_id:
        raise Lane2ARejected("AUTHORIZATION_REF_MISMATCH")
    if grant.campaign_id and handoff.campaign_id != grant.campaign_id:
        raise Lane2ARejected("CAMPAIGN_IDENTITY_REQUIRED")
    if grant.account_id and handoff.account_id != grant.account_id:
        raise Lane2ARejected("CAMPAIGN_IDENTITY_REQUIRED")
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
    if handoff.max_notional > grant.max_notional:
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


def require_recovery_observation() -> None:
    """Observation of existing exposure does not create new entry authority."""

    return None


def require_exit_grant(grant: EconomicGrant, *, timed: bool) -> None:
    if grant.operational:
        raise Lane2ARejected("PROTECTIVE_EXIT_UNAUTHORIZED")
    if not grant.allow_close_exit:
        raise Lane2ARejected("TIMED_EXIT_UNAUTHORIZED" if timed else "PROTECTIVE_EXIT_UNAUTHORIZED")
    if timed and not grant.allow_timed_exit:
        raise Lane2ARejected("TIMED_EXIT_UNAUTHORIZED")
