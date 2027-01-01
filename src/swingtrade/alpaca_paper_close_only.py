"""Bounded attended close-only SELL authority. LIVE remains denied.

Standing ``directions`` membership is never sufficient. Unattended SELL
stays denied. This module does not submit an order or read credentials.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from swingtrade.alpaca_paper_grant import GrantError, program_data_directory
from swingtrade.alpaca_paper_order_sim import MAX_QTY, SYMBOL

AMENDMENT_DECISION = "OPERATOR_LANE2_STANDING_CLOSE_ONLY_SELL_AMENDMENT_AUTHORIZED"
ATTENDED_CLOSE_DECISION = "OPERATOR_LANE2_ATTENDED_CLOSE_ONLY_SELL_AUTHORIZED"
UNATTENDED_CLOSE_DECISION = "OPERATOR_LANE2_UNATTENDED_CLOSE_ONLY_SELL_AUTHORIZED"
ENVELOPE_NAME = "close-only-sell.json"
ATTENDED_GRANT_NAME = "attended-close-only-sell.json"
_ENVELOPE_REQUIRED = (
    "decision",
    "close_only_sell",
    "allow_short",
    "unattended_sell",
    "max_sell_qty",
    "host",
    "instrument",
    "live",
    "revoked",
    "expires_at",
)
_GRANT_REQUIRED = (
    "decision",
    "instruction_id",
    "parent_instruction_id",
    "account_id",
    "campaign_id",
    "host",
    "live",
    "revoked",
    "expires_at",
)
_UNRESOLVED = frozenset({"UNKNOWN", "ACKNOWLEDGED", "ADMITTED", "SUBMISSION_NOTED"})


@dataclass(frozen=True)
class CloseContext:
    """Durable campaign-owned inventory and attended close authority."""

    parent_instruction_id: str
    parent_outcome: str
    parent_fill_qty: Decimal
    prior_close_outcomes: tuple[str, ...]
    prior_close_fill_qty: Decimal
    amendment_ok: bool
    attended_grant_ok: bool
    attended: bool
    account_id: str
    campaign_id: str
    instruction_id: str


def close_only_envelope_path() -> Path:
    """Sibling close-only envelope beside standing authorization.json."""

    root = program_data_directory() / "swing-trading" / "lane2-paper-standing"
    return root / ENVELOPE_NAME


def attended_close_grant_path() -> Path:
    """Separate attended close-order grant. Not standing directions."""

    root = program_data_directory() / "swing-trading" / "lane2-paper-standing"
    return root / ATTENDED_GRANT_NAME


def load_close_only_envelope(
    path: Path | None = None,
    *,
    now: datetime | None = None,
) -> dict[str, object]:
    """Load the sibling close-only envelope or fail closed."""

    parsed = _load_json(
        close_only_envelope_path() if path is None else path,
        absent="CLOSE_ONLY_AMENDMENT_ABSENT",
        malformed="CLOSE_ONLY_AMENDMENT_MALFORMED",
    )
    for name in _ENVELOPE_REQUIRED:
        if name not in parsed:
            raise GrantError("CLOSE_ONLY_AMENDMENT_INCOMPLETE")
    if parsed.get("decision") != AMENDMENT_DECISION:
        raise GrantError("CLOSE_ONLY_AMENDMENT_DENIED")
    if parsed.get("close_only_sell") is not True:
        raise GrantError("CLOSE_ONLY_AMENDMENT_DENIED")
    if parsed.get("allow_short") is not False:
        raise GrantError("SHORT_SALE_DENIED")
    if parsed.get("unattended_sell") is not False:
        raise GrantError("UNATTENDED_SELL_DENIED")
    if parsed.get("host") != "paper-api.alpaca.markets":
        raise GrantError("HOST_DENIED")
    if parsed.get("instrument") != SYMBOL:
        raise GrantError("UNSUPPORTED_SYMBOL")
    if parsed.get("live") != "DENIED":
        raise GrantError("LIVE_DENIED")
    if parsed.get("revoked") is not False:
        raise GrantError("CLOSE_ONLY_AMENDMENT_REVOKED")
    _require_unexpired(parsed.get("expires_at"), now, "CLOSE_ONLY_AMENDMENT_EXPIRED")
    try:
        max_sell = Decimal(str(parsed.get("max_sell_qty")))
    except (InvalidOperation, ValueError):
        raise GrantError("QUANTITY_REJECTED") from None
    if max_sell <= 0 or max_sell > MAX_QTY:
        raise GrantError("QUANTITY_REJECTED")
    return parsed


def load_attended_close_grant(
    path: Path | None = None,
    *,
    now: datetime | None = None,
) -> dict[str, object]:
    """Load the separate attended close-order grant or fail closed."""

    parsed = _load_json(
        attended_close_grant_path() if path is None else path,
        absent="ATTENDED_CLOSE_GRANT_ABSENT",
        malformed="ATTENDED_CLOSE_GRANT_MALFORMED",
    )
    for name in _GRANT_REQUIRED:
        if name not in parsed:
            raise GrantError("ATTENDED_CLOSE_GRANT_INCOMPLETE")
    if parsed.get("decision") != ATTENDED_CLOSE_DECISION:
        raise GrantError("ATTENDED_CLOSE_GRANT_DENIED")
    if parsed.get("host") != "paper-api.alpaca.markets":
        raise GrantError("HOST_DENIED")
    if parsed.get("live") != "DENIED":
        raise GrantError("LIVE_DENIED")
    if parsed.get("revoked") is not False:
        raise GrantError("ATTENDED_CLOSE_GRANT_REVOKED")
    _require_unexpired(parsed.get("expires_at"), now, "ATTENDED_CLOSE_GRANT_EXPIRED")
    if str(parsed.get("instruction_id") or "") == "":
        raise GrantError("ATTENDED_CLOSE_GRANT_INCOMPLETE")
    if str(parsed.get("parent_instruction_id") or "") in {"", "direct_aapl_test_a"}:
        raise GrantError("HISTORICAL_TEST_A_QUARANTINED")
    return parsed


def require_attended_close_authority(
    *,
    attended: bool,
    instruction_id: str,
    parent_instruction_id: str,
    account_id: str,
    campaign_id: str,
    now: datetime,
    synthetic: object | None = None,
    close_context: CloseContext | None = None,
    order_type: str = "LIMIT",
) -> None:
    """Refuse SELL unless attended close-only authority is actually bound."""

    if not attended:
        raise GrantError("UNATTENDED_SELL_DENIED")
    if instruction_id in {"", "direct_aapl_test_a"}:
        raise GrantError("HISTORICAL_TEST_A_QUARANTINED")
    if parent_instruction_id in {"", "direct_aapl_test_a"}:
        raise GrantError("HISTORICAL_TEST_A_QUARANTINED")
    if instruction_id == parent_instruction_id:
        raise GrantError("CLOSE_INSTRUCTION_REQUIRED")
    if synthetic is not None:
        if close_context is None:
            raise GrantError("CLOSE_CONTEXT_REQUIRED")
        if not close_context.attended:
            raise GrantError("UNATTENDED_SELL_DENIED")
        if not close_context.amendment_ok:
            raise GrantError("CLOSE_ONLY_AMENDMENT_DENIED")
        if not close_context.attended_grant_ok:
            raise GrantError("ATTENDED_CLOSE_GRANT_DENIED")
        if close_context.instruction_id != instruction_id:
            raise GrantError("RELEASE_INSTRUCTION_MISMATCH")
        if close_context.parent_instruction_id != parent_instruction_id:
            raise GrantError("PARENT_INSTRUCTION_MISMATCH")
        if close_context.account_id != account_id:
            raise GrantError("ACCOUNT_MISMATCH")
        if close_context.campaign_id != campaign_id:
            raise GrantError("RELEASE_CAMPAIGN_MISMATCH")
        return
    envelope = load_close_only_envelope(now=now)
    grant = load_attended_close_grant(now=now)
    if grant.get("instruction_id") != instruction_id:
        raise GrantError("RELEASE_INSTRUCTION_MISMATCH")
    if grant.get("parent_instruction_id") != parent_instruction_id:
        raise GrantError("PARENT_INSTRUCTION_MISMATCH")
    if grant.get("account_id") != account_id:
        raise GrantError("ACCOUNT_MISMATCH")
    if grant.get("campaign_id") != campaign_id:
        raise GrantError("RELEASE_CAMPAIGN_MISMATCH")
    grant_type = str(grant.get("order_type") or "LIMIT")
    if grant_type not in {"LIMIT", "MARKET"}:
        raise GrantError("ORDER_TYPE_REJECTED")
    if grant_type != order_type:
        raise GrantError("ORDER_TYPE_REJECTED")
    if order_type == "MARKET" and envelope.get("attended_market_close") is not True:
        raise GrantError("MARKET_CLOSE_AMENDMENT_DENIED")


def require_close_inventory(
    *,
    sale_quantity: Decimal,
    observed_position: Decimal,
    open_orders: int,
    context: CloseContext,
) -> None:
    """Refuse a close that is not a confirmed campaign-owned long reduction."""

    if context.parent_outcome != "FILL" or context.parent_fill_qty <= 0:
        raise GrantError("PARENT_FILL_REQUIRED")
    remaining = context.parent_fill_qty - context.prior_close_fill_qty
    if remaining <= 0:
        raise GrantError("ZERO_CAMPAIGN_LONG")
    if observed_position <= 0:
        raise GrantError("ZERO_AVAILABLE_LONG")
    if sale_quantity > observed_position:
        raise GrantError("OVERSELL_DENIED")
    if sale_quantity > remaining:
        raise GrantError("OVERSELL_DENIED")
    if sale_quantity > MAX_QTY:
        raise GrantError("QUANTITY_REJECTED")
    if open_orders > 0:
        raise GrantError("PENDING_CLOSE")
    for outcome in context.prior_close_outcomes:
        if outcome in _UNRESOLVED:
            raise GrantError("PENDING_CLOSE")
    require_authenticated_remaining_close(
        sale_quantity=sale_quantity,
        observed_position=observed_position,
        cumulative_remaining=remaining,
    )


def require_authenticated_remaining_close(
    *,
    sale_quantity: Decimal,
    observed_position: Decimal,
    cumulative_remaining: Decimal,
    reservation_remaining: Decimal | None = None,
    unresolved_quantity: Decimal = Decimal("0"),
    outstanding_unknown: bool = False,
) -> Decimal:
    """Authorize a close from broker position and cumulative fills only.

    Remaining reservation capacity is not remaining broker position.
    """

    del reservation_remaining
    if outstanding_unknown or unresolved_quantity > 0:
        raise GrantError("PENDING_CLOSE")
    if observed_position <= 0:
        raise GrantError("ZERO_AVAILABLE_LONG")
    if cumulative_remaining <= 0:
        raise GrantError("ZERO_CAMPAIGN_LONG")
    authoritative = (
        observed_position
        if observed_position < cumulative_remaining
        else cumulative_remaining
    )
    if sale_quantity > authoritative:
        raise GrantError("OVERSELL_DENIED")
    return authoritative


def remaining_campaign_long(context: CloseContext) -> Decimal:
    """Return durable campaign-created long after earlier closes."""

    remaining = context.parent_fill_qty - context.prior_close_fill_qty
    return remaining if remaining > 0 else Decimal("0")


def recover_close_context(
    *,
    ledger: object,
    reader: object,
    parent_order: object,
    close_order: object,
    prior_close_orders: tuple[object, ...],
    attended: bool,
    amendment_ok: bool,
    attended_grant_ok: bool,
    prior_instruction_ids: tuple[str, ...] = (),
) -> CloseContext:
    """Recover durable parent FILL and prior close outcomes from the writer."""

    from swingtrade.alpaca_paper_historical_recovery import (
        list_campaign_sell_recoveries,
        recover_historical_instruction,
        unresolved_outcome,
    )
    from swingtrade.alpaca_paper_lifecycle import ApprovedOrder

    if type(parent_order) is not ApprovedOrder or type(close_order) is not ApprovedOrder:
        raise GrantError("CLOSE_CONTEXT_REQUIRED")
    parent = recover_historical_instruction(
        ledger=ledger,
        connection=reader,
        instruction_id=parent_order.instruction_id,
        campaign_id=parent_order.campaign_id,
        account_id=parent_order.account_id,
        track=parent_order.track,
        provenance_id=parent_order.provenance_id,
        session_id=parent_order.session_id,
    )
    if parent.intent.side != "BUY":
        raise GrantError("PARENT_FILL_REQUIRED")
    recovered = parent.recovered
    parent_outcome = str(getattr(recovered, "outcome", "NONE"))
    parent_fill = _qty(getattr(recovered, "fill_quantity", ""))
    supplied_ids: list[str] = []
    for prior in prior_close_orders:
        if type(prior) is not ApprovedOrder:
            raise GrantError("CLOSE_CONTEXT_REQUIRED")
        supplied_ids.append(prior.instruction_id)
    for prior_id in prior_instruction_ids:
        if prior_id:
            supplied_ids.append(prior_id)
    recovered_sells = {
        item.instruction_id: item
        for item in list_campaign_sell_recoveries(
            ledger=ledger,
            connection=reader,
            campaign_id=close_order.campaign_id,
            account_id=close_order.account_id,
            exclude_instruction_id=close_order.instruction_id,
        )
    }
    for supplied in supplied_ids:
        if supplied in {"", "direct_aapl_test_a"}:
            raise GrantError("HISTORICAL_TEST_A_QUARANTINED")
        if supplied not in recovered_sells:
            recovered_sells[supplied] = recover_historical_instruction(
                ledger=ledger,
                connection=reader,
                instruction_id=supplied,
                campaign_id=close_order.campaign_id,
                account_id=close_order.account_id,
                track="DIRECT_AAPL",
                provenance_id="direct_aapl",
                session_id=close_order.session_id,
            )
            if recovered_sells[supplied].intent.side != "SELL":
                raise GrantError("PRIOR_CLOSE_UNRECOVERABLE")
    prior_outcomes: list[str] = []
    prior_fill = Decimal("0")
    for item in recovered_sells.values():
        outcome = str(getattr(item.recovered, "outcome", "NONE"))
        prior_outcomes.append(outcome)
        filled = _qty(getattr(item.recovered, "fill_quantity", ""))
        if outcome == "FILL" or filled > 0:
            prior_fill += filled
        if unresolved_outcome(item.recovered):
            attempt = str(getattr(item.recovered, "attempt_state", "") or "")
            if attempt in {"EXCLUSIVE", "SUBMISSION_NOTED"} and attempt not in prior_outcomes:
                prior_outcomes.append(attempt)
    return CloseContext(
        parent_instruction_id=parent_order.instruction_id,
        parent_outcome=parent_outcome,
        parent_fill_qty=parent_fill,
        prior_close_outcomes=tuple(prior_outcomes),
        prior_close_fill_qty=prior_fill,
        amendment_ok=amendment_ok,
        attended_grant_ok=attended_grant_ok,
        attended=attended,
        account_id=close_order.account_id,
        campaign_id=close_order.campaign_id,
        instruction_id=close_order.instruction_id,
    )


def _qty(value: object) -> Decimal:
    try:
        parsed = Decimal(str(value or "0"))
    except (InvalidOperation, ValueError):
        return Decimal("0")
    return parsed if parsed.is_finite() else Decimal("0")


def refuse_unattended_sell(side: str) -> None:
    """Unattended SELL stays inaccessible even if standing directions list SELL."""

    if side.upper() == "SELL":
        raise GrantError("UNATTENDED_SELL_DENIED")


def refuse_unattended_market(order_type: str) -> None:
    """Unattended MARKET execution stays denied."""

    if order_type.upper() == "MARKET":
        raise GrantError("UNATTENDED_MARKET_DENIED")


def _load_json(path: Path, *, absent: str, malformed: str) -> dict[str, object]:
    if not path.is_file():
        raise GrantError(absent)
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise GrantError(malformed) from None
    if type(parsed) is not dict:
        raise GrantError(malformed)
    return parsed


def _require_unexpired(value: object, now: datetime | None, reason: str) -> None:
    try:
        parsed = datetime.strptime(str(value), "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        raise GrantError(reason) from None
    expires = parsed.replace(tzinfo=UTC)
    current = datetime.now(UTC) if now is None else now
    if current >= expires:
        raise GrantError(reason)
