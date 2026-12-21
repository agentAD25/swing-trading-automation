"""US equity market calendar for PAPER runtime windows.

This module does not contact a broker. Holiday and early-close tables are
explicit. Daylight-saving changes use America/New_York.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from swingtrade.alpaca_paper_grant import GrantError

EASTERN = ZoneInfo("America/New_York")
PREMARKET_START = time(8, 0)
RUNTIME_END = time(17, 0)
REGULAR_OPEN = time(9, 30)
REGULAR_CLOSE = time(16, 0)
EARLY_CLOSE = time(13, 0)
BROKER_CLOCK_SKEW = timedelta(seconds=5)

# Observed NYSE full-day holidays for 2026-2027.
HOLIDAYS = frozenset(
    {
        date(2026, 1, 1),
        date(2026, 1, 19),
        date(2026, 2, 16),
        date(2026, 4, 3),
        date(2026, 5, 25),
        date(2026, 6, 19),
        date(2026, 7, 3),
        date(2026, 9, 7),
        date(2026, 11, 26),
        date(2026, 12, 25),
        date(2027, 1, 1),
        date(2027, 1, 18),
        date(2027, 2, 15),
        date(2027, 3, 26),
        date(2027, 5, 31),
        date(2027, 6, 18),
        date(2027, 7, 5),
        date(2027, 9, 6),
        date(2027, 11, 25),
        date(2027, 12, 24),
    }
)
EARLY_CLOSES = frozenset(
    {
        date(2026, 11, 27),
        date(2026, 12, 24),
        date(2027, 11, 26),
    }
)


def eastern_moment(moment: datetime) -> datetime:
    """Return one timezone-aware instant in America/New_York."""

    if moment.tzinfo is None or moment.utcoffset() is None:
        raise GrantError("OBSERVATION_STALE")
    return moment.astimezone(EASTERN)


def session_date(moment: datetime) -> date:
    """Return the Eastern trading date for one instant."""

    return eastern_moment(moment).date()


def is_holiday(moment: datetime) -> bool:
    """Return True on a full-day equity holiday or weekend."""

    day = session_date(moment)
    return day.weekday() >= 5 or day in HOLIDAYS


def regular_close_time(moment: datetime) -> time:
    """Return the Eastern close time for the session date."""

    day = session_date(moment)
    if day in EARLY_CLOSES:
        return EARLY_CLOSE
    return REGULAR_CLOSE


def classify_market_window(moment: datetime) -> str:
    """Classify one instant against the authorized PAPER operating windows."""

    local = eastern_moment(moment)
    clock = local.time()
    if is_holiday(local):
        return "HOLIDAY"
    if clock < PREMARKET_START or clock >= RUNTIME_END:
        return "RUNTIME_CLOSED"
    if clock < REGULAR_OPEN:
        return "PREMARKET"
    if clock >= regular_close_time(local):
        return "POSTMARKET"
    return "REGULAR_ORDER_ENTRY"


def order_entry_allowed(moment: datetime) -> bool:
    """Return True only during the regular or early-close order-entry window."""

    return classify_market_window(moment) == "REGULAR_ORDER_ENTRY"


def runtime_available(moment: datetime) -> bool:
    """Return True from 08:00 through 17:00 Eastern on a trading day."""

    return classify_market_window(moment) in {
        "PREMARKET",
        "REGULAR_ORDER_ENTRY",
        "POSTMARKET",
    }


def require_broker_clock(local_now: datetime, broker_now: datetime) -> None:
    """Refuse a broker clock that disagrees beyond the allowed skew."""

    if local_now.tzinfo is None or broker_now.tzinfo is None:
        raise GrantError("BROKER_CLOCK_DISCREPANCY")
    delta = abs(local_now.astimezone(UTC) - broker_now.astimezone(UTC))
    if delta > BROKER_CLOCK_SKEW:
        raise GrantError("BROKER_CLOCK_DISCREPANCY")
