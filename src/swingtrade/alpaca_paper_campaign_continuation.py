"""Campaign continuation before expiration. Counters and identity stay intact.

A replacement campaign identity is not created to evade limits. LIVE is denied.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_market_calendar import EASTERN, is_holiday

CAMPAIGN_ID = "paper-campaign-1"
CURRENT_EXPIRES_AT = datetime(2026, 12, 21, 21, 33, 36, tzinfo=UTC)
MAX_CONTINUATION = timedelta(days=14)


def continuation_window(
    *,
    now: datetime | None = None,
    campaign_id: str = CAMPAIGN_ID,
    daily_count: int = 0,
    campaign_count: int = 0,
) -> dict[str, object]:
    """Return one continuation proposal that preserves identity and counters."""

    current = datetime.now(UTC) if now is None else now
    if campaign_id != CAMPAIGN_ID:
        raise GrantError("CAMPAIGN_IDENTITY_REPLACEMENT_DENIED")
    if daily_count < 0 or campaign_count < 0:
        raise GrantError("CAMPAIGN_ACCOUNTING_REJECTED")
    local = current.astimezone(EASTERN)
    start = current.replace(microsecond=0)
    expires = start + MAX_CONTINUATION
    return {
        "campaign_id": CAMPAIGN_ID,
        "continuation_of": CAMPAIGN_ID,
        "activated_at": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "expires_at": expires.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "preserved_daily_count": daily_count,
        "preserved_campaign_count": campaign_count,
        "max_new_per_day": 3,
        "max_new_campaign": 8,
        "holiday": is_holiday(local),
        "live": "DENIED",
        "identity_replacement": False,
    }


def require_continuation_before_expiry(
    *,
    now: datetime | None = None,
    expires_at: datetime = CURRENT_EXPIRES_AT,
) -> str:
    """Classify whether continuation must be prepared before campaign expiry."""

    current = datetime.now(UTC) if now is None else now
    if current >= expires_at:
        return "CAMPAIGN_EXPIRED"
    if expires_at - current <= timedelta(hours=8):
        return "CAMPAIGN_CONTINUATION_REQUIRED"
    return "CAMPAIGN_CURRENT"
