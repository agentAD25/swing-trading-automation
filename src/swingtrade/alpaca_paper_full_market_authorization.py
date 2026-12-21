"""Market-calendar-aware standing PAPER authorization.

Authority never exceeds the signed standing policy. Session renewal does
not require routine operator intervention while that policy remains effective.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_market_calendar import (
    classify_market_window,
    order_entry_allowed,
    runtime_available,
)
from swingtrade.alpaca_paper_standing_authorization import load_standing_authorization


def require_runtime_window(
    policy: dict[str, object],
    *,
    now: datetime | None = None,
) -> str:
    """Refuse runtime activity outside standing policy and the market calendar."""

    current = datetime.now(UTC) if now is None else now
    if policy.get("revoked") is not False or policy.get("emergency_disable") is not False:
        raise GrantError("STANDING_AUTHORIZATION_REVOKED")
    expires = _moment(str(policy.get("expires_at")))
    if expires is None or current >= expires:
        raise GrantError("STANDING_AUTHORIZATION_EXPIRED")
    window = classify_market_window(current)
    if window == "HOLIDAY":
        raise GrantError("MARKET_HOLIDAY")
    if not runtime_available(current):
        raise GrantError("RUNTIME_WINDOW_CLOSED")
    return window


def require_order_entry_window(
    policy: dict[str, object],
    *,
    now: datetime | None = None,
) -> None:
    """Refuse order entry outside the regular or early-close session."""

    current = datetime.now(UTC) if now is None else now
    require_runtime_window(policy, now=current)
    if not order_entry_allowed(current):
        raise GrantError("ORDER_ENTRY_WINDOW_CLOSED")


def renew_standing_session(
    policy: dict[str, object],
    *,
    now: datetime | None = None,
    session_started_at: datetime | None = None,
) -> dict[str, str]:
    """Renew a short-lived runtime session under effective standing authority."""

    current = datetime.now(UTC) if now is None else now
    window = require_runtime_window(policy, now=current)
    hours = policy.get("session_hours")
    if type(hours) is not int or hours < 1:
        raise GrantError("STANDING_AUTHORIZATION_INCOMPLETE")
    started = current if session_started_at is None else session_started_at
    if started.tzinfo is None:
        raise GrantError("SESSION_UNATTESTED")
    if current - started <= timedelta(hours=hours) and session_started_at is not None:
        return {
            "status": "SESSION_CURRENT",
            "window": window,
            "session_started_at": started.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
    renewed = current.astimezone(UTC).replace(microsecond=0)
    return {
        "status": "RUNTIME_SESSION_RENEWED",
        "window": window,
        "session_started_at": renewed.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def load_effective_standing_policy(
    path: object | None = None,
    *,
    now: datetime | None = None,
) -> dict[str, object]:
    """Load standing policy and confirm the current runtime window."""

    policy = load_standing_authorization(path, now=now)  # type: ignore[arg-type]
    require_runtime_window(policy, now=now)
    return policy


def _moment(value: str) -> datetime | None:
    try:
        parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC)
