"""Campaign continuation before expiration. Counters and identity stay intact.

A replacement campaign identity is not created to evade limits. LIVE is denied.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from swingtrade.alpaca_paper_grant import GrantError, split_bundle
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


def installed_campaign_expiry() -> datetime | None:
    """Return the installed campaign expiry, or None when unpublished."""

    try:
        from swingtrade.alpaca_paper_campaign import publication_root

        path = publication_root() / "campaign.bundle"
        if path.is_symlink() or not path.is_file():
            return None
        payload, _signature = split_bundle(path.read_bytes())
        parsed = json.loads(payload.decode("utf-8"))
    except (GrantError, OSError, UnicodeError, json.JSONDecodeError, ValueError):
        return None
    if type(parsed) is not dict:
        return None
    value = parsed.get("expires_at")
    if type(value) is not str:
        return None
    try:
        moment = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return None
    return moment.replace(tzinfo=UTC)


def require_continuation_before_expiry(
    *,
    now: datetime | None = None,
    expires_at: datetime | None = None,
) -> str:
    """Classify whether continuation must be prepared before campaign expiry."""

    current = datetime.now(UTC) if now is None else now
    effective = expires_at
    if effective is None:
        installed = installed_campaign_expiry()
        effective = CURRENT_EXPIRES_AT if installed is None else installed
    if current >= effective:
        return "CAMPAIGN_EXPIRED"
    if effective - current <= timedelta(hours=8):
        return "CAMPAIGN_CONTINUATION_REQUIRED"
    return "CAMPAIGN_CURRENT"
