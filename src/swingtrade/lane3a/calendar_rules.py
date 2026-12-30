"""Timezone-aware market-calendar checks for Lane 3A time rules.

Holiday and early-close tables are reused from the existing PAPER calendar.
This module does not contact a broker and does not invent prices.
"""

from __future__ import annotations

from datetime import date, datetime, time

from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_market_calendar import (
    EARLY_CLOSE,
    EARLY_CLOSES,
    EASTERN,
    HOLIDAYS,
    REGULAR_CLOSE,
    eastern_moment,
    is_holiday,
)
from swingtrade.lane3a.errors import TradeCompletionRejected


def require_aware(moment: datetime) -> datetime:
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise TradeCompletionRejected("NAIVE_TIMESTAMP_REJECTED")
    return moment


def require_trading_instant(moment: datetime) -> datetime:
    """Refuse weekends, holidays, and naive timestamps. Early closes remain valid."""

    aware = require_aware(moment)
    try:
        local = eastern_moment(aware)
    except GrantError as error:
        raise TradeCompletionRejected("NAIVE_TIMESTAMP_REJECTED") from error
    if local.weekday() >= 5 or local.date() in HOLIDAYS:
        raise TradeCompletionRejected("INVALID_MARKET_DATE")
    return aware


def session_close_instant(session_date: str) -> datetime:
    """Return the timezone-aware session close, honoring early closes and DST."""

    try:
        day = date.fromisoformat(session_date)
    except ValueError as error:
        raise TradeCompletionRejected("INVALID_MARKET_DATE") from error
    noon = datetime.combine(day, time(12, 0), tzinfo=EASTERN)
    if is_holiday(noon):
        raise TradeCompletionRejected("INVALID_MARKET_DATE")
    close_time = EARLY_CLOSE if day in EARLY_CLOSES else REGULAR_CLOSE
    return datetime.combine(day, close_time, tzinfo=EASTERN)
