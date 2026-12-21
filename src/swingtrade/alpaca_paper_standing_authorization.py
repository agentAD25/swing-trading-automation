"""Standing PAPER authorization. Unsigned or incomplete policy fails closed.

This module does not submit orders. LIVE remains denied. A development
approval is not standing economic authority.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from swingtrade.alpaca_paper_grant import GrantError, program_data_directory

STANDING_DECISION = "OPERATOR_LANE2_STANDING_PAPER_RUNTIME_AUTHORIZED"
_REQUIRED = (
    "decision",
    "environment",
    "host",
    "account_id",
    "instruments",
    "instruction_sources",
    "directions",
    "max_qty",
    "max_notional",
    "max_open",
    "max_position",
    "max_new_per_day",
    "max_new_campaign",
    "order_type",
    "time_in_force",
    "session_hours",
    "instruction_freshness_seconds",
    "expires_at",
    "revoked",
    "emergency_disable",
    "live",
)


def standing_authorization_path() -> Path:
    """Return the installed standing-authorization path."""

    root = program_data_directory() / "swing-trading" / "lane2-paper-standing"
    return root / "authorization.json"


def load_standing_authorization(
    path: Path | None = None,
    *,
    now: datetime | None = None,
) -> dict[str, object]:
    """Load one complete standing authorization or fail closed."""

    target = standing_authorization_path() if path is None else path
    if not target.is_file():
        raise GrantError("STANDING_AUTHORIZATION_ABSENT")
    try:
        parsed = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise GrantError("STANDING_AUTHORIZATION_MALFORMED") from None
    if type(parsed) is not dict:
        raise GrantError("STANDING_AUTHORIZATION_MALFORMED")
    for name in _REQUIRED:
        if name not in parsed:
            raise GrantError("STANDING_AUTHORIZATION_INCOMPLETE")
    if parsed.get("decision") != STANDING_DECISION:
        raise GrantError("STANDING_AUTHORIZATION_DENIED")
    if parsed.get("environment") != "PAPER_VALIDATION":
        raise GrantError("STANDING_AUTHORIZATION_DENIED")
    if parsed.get("host") != "paper-api.alpaca.markets":
        raise GrantError("HOST_DENIED")
    if parsed.get("live") != "DENIED":
        raise GrantError("LIVE_DENIED")
    if parsed.get("revoked") is not False:
        raise GrantError("STANDING_AUTHORIZATION_REVOKED")
    if parsed.get("emergency_disable") is not False:
        raise GrantError("EMERGENCY_DISABLE")
    expires = _moment(str(parsed.get("expires_at")))
    current = datetime.now(UTC) if now is None else now
    if expires is None or current >= expires:
        raise GrantError("STANDING_AUTHORIZATION_EXPIRED")
    instruments = parsed.get("instruments")
    sources = parsed.get("instruction_sources")
    directions = parsed.get("directions")
    if type(instruments) is not list or instruments == [] or "*" in instruments:
        raise GrantError("UNRESTRICTED_INSTRUMENTS_DENIED")
    if type(sources) is not list or sources == []:
        raise GrantError("INSTRUCTION_SOURCE_DENIED")
    if type(directions) is not list or directions == []:
        raise GrantError("DIRECTION_DENIED")
    if parsed.get("order_type") != "LIMIT" or parsed.get("time_in_force") != "DAY":
        raise GrantError("ECONOMIC_BOUNDARY_REJECTED")
    return parsed


def instruction_authorized(
    policy: dict[str, object],
    *,
    symbol: str,
    side: str,
    source: str,
    quantity: str,
    limit_price: str,
) -> None:
    """Refuse an instruction outside the standing policy."""

    instruments = policy.get("instruments")
    sources = policy.get("instruction_sources")
    directions = policy.get("directions")
    if type(instruments) is not list or symbol not in instruments:
        raise GrantError("CAMPAIGN_EXTENSION_REQUIRED")
    if type(sources) is not list or source not in sources:
        raise GrantError("INSTRUCTION_SOURCE_DENIED")
    if type(directions) is not list or side not in directions:
        raise GrantError("DIRECTION_DENIED")
    if quantity != str(policy.get("max_qty")):
        raise GrantError("QUANTITY_REJECTED")
    try:
        notional = float(quantity) * float(limit_price)
        ceiling = float(str(policy.get("max_notional")))
    except (TypeError, ValueError):
        raise GrantError("NOTIONAL_LIMIT") from None
    if notional > ceiling:
        raise GrantError("NOTIONAL_LIMIT")


def _moment(value: str) -> datetime | None:
    try:
        parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC)
