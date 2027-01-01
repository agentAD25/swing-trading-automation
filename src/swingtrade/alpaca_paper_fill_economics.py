"""Lane 2 invocation of durable fill-price economics. Never submits.

Authenticated broker observations supply cumulative quantity and average
price. Missing averages stay unknown. Caller observation identifiers are
not proof. This module does not invent prices or open a broker socket.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.execution_ledger import LedgerConflict, LedgerRejected, LedgerUnavailable
from swingtrade.execution_ledger_paper import PaperIntent
from swingtrade.execution_ledger_paper_economics import (
    CONTRACT_VERSION,
    FillPriceApplyResult,
    FillPriceObservation,
    TerminalEconomics,
    record_fill_price_observation,
    recover_terminal_economics,
)
from swingtrade.persistence import canonical_decimal

ECONOMICS_CONTRACT = CONTRACT_VERSION


def persist_authenticated_fill_economics(
    connection: object,
    *,
    order: object,
    intent: PaperIntent,
    digest: str,
    observation: object,
    broker_client_order_id: str,
    observed_at: datetime | None = None,
) -> FillPriceApplyResult | None:
    """Persist one identity-bound broker fill observation when the writer can."""

    if not _writer_connection(connection):
        return None
    payload = observation_from_authenticated_broker(
        order=order,
        intent=intent,
        digest=digest,
        observation=observation,
        broker_client_order_id=broker_client_order_id,
        observed_at=observed_at,
    )
    if payload is None:
        return None
    try:
        return record_fill_price_observation(connection, payload)
    except LedgerConflict:
        raise GrantError("FILL_ECONOMICS_CONFLICT") from None
    except (LedgerRejected, LedgerUnavailable):
        raise GrantError("FILL_ECONOMICS_UNAVAILABLE") from None


def realized_protected_paper_pnl(
    *,
    entry_avg: object,
    exit_avg: object,
    exit_qty: object,
) -> str:
    """Compute PAPER P&L only from known authenticated prices. Never invents."""

    if entry_avg in {None, ""} or exit_avg in {None, ""} or exit_qty in {None, ""}:
        return ""
    try:
        entry = Decimal(str(entry_avg))
        exit_price = Decimal(str(exit_avg))
        quantity = Decimal(str(exit_qty))
    except (InvalidOperation, ValueError):
        raise GrantError("FILL_ECONOMICS_REJECTED") from None
    if entry <= 0 or exit_price <= 0 or quantity <= 0:
        return ""
    return canonical_decimal((exit_price - entry) * quantity)


def recover_authenticated_terminal_economics(
    connection: object,
    *,
    intent_id: str,
    digest: str,
) -> TerminalEconomics | None:
    """Reconstruct durable fill economics after restart. This does not write."""

    if not _writer_connection(connection):
        return None
    try:
        recovered = recover_terminal_economics(connection, intent_id, digest)
    except LedgerConflict:
        raise GrantError("FILL_ECONOMICS_CONFLICT") from None
    except (LedgerRejected, LedgerUnavailable):
        raise GrantError("FILL_ECONOMICS_UNAVAILABLE") from None
    if recovered.authorizes_submission:
        raise GrantError("WRITER_AUTHORIZATION_REJECTED")
    return recovered


def observation_from_authenticated_broker(
    *,
    order: object,
    intent: PaperIntent,
    digest: str,
    observation: object,
    broker_client_order_id: str,
    observed_at: datetime | None = None,
) -> FillPriceObservation | None:
    """Bind stored intent identity to one authenticated broker observation."""

    facts = _facts(observation)
    client_order_id = str(facts.get("client_order_id") or "")
    if client_order_id not in {"", broker_client_order_id}:
        raise GrantError("BROKER_IDENTITY_CONFLICT")
    symbol = facts.get("symbol")
    side = facts.get("side")
    qty = facts.get("qty")
    order_symbol = getattr(order, "symbol", None)
    order_side = str(getattr(order, "side", ""))
    order_quantity = getattr(order, "quantity", None)
    if order_side != intent.side:
        raise GrantError("BROKER_IDENTITY_CONFLICT")
    if symbol not in {None, order_symbol}:
        raise GrantError("BROKER_IDENTITY_CONFLICT")
    expected_sides = {None, "sell", "SELL"} if order_side == "SELL" else {None, "buy", "BUY"}
    if side not in expected_sides:
        raise GrantError("BROKER_IDENTITY_CONFLICT")
    if qty is not None and order_quantity is not None and Decimal(str(qty)) != order_quantity:
        raise GrantError("BROKER_IDENTITY_CONFLICT")
    broker_order_id = str(facts.get("broker_order_id") or facts.get("id") or "")
    status = str(facts.get("status") or facts.get("broker_status") or "")
    filled_qty = _optional_decimal(facts.get("filled_qty", facts.get("cumulative_fill_quantity")))
    if broker_order_id == "" or status == "" or filled_qty is None or filled_qty == 0:
        return None
    average = _optional_decimal(facts.get("filled_avg_price"))
    stamp = _observed_stamp(facts.get("observed_at"), observed_at)
    return FillPriceObservation(
        intent_id=intent.intent_id,
        digest=digest,
        broker_order_id=broker_order_id,
        client_order_id=intent.client_order_id,
        role="EXIT" if intent.side == "SELL" else "ENTRY",
        side=intent.side,
        quantity=intent.quantity,
        order_type=intent.order_type,
        cumulative_fill_quantity=filled_qty,
        filled_avg_price=average,
        observed_at=stamp,
        broker_status=status,
        account_binding=intent.account_binding,
        observation_kind="CUMULATIVE_AVERAGE",
        provenance="BROKER_OBSERVATION",
        individual_fill_price=None,
    )


def _facts(observation: object) -> dict[str, Any]:
    if isinstance(observation, Mapping):
        return {str(key): value for key, value in observation.items()}
    names = (
        "client_order_id",
        "broker_order_id",
        "id",
        "status",
        "broker_status",
        "symbol",
        "side",
        "qty",
        "filled_qty",
        "filled_avg_price",
        "observed_at",
        "cumulative_fill_quantity",
    )
    return {name: getattr(observation, name, None) for name in names}


def _optional_decimal(value: object) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise GrantError("FILL_ECONOMICS_REJECTED") from None
    if parsed < 0:
        raise GrantError("FILL_ECONOMICS_REJECTED")
    return parsed


def _observed_stamp(raw: object, fallback: datetime | None) -> str:
    if isinstance(raw, datetime):
        moment = raw.astimezone(UTC) if raw.tzinfo is not None else raw.replace(tzinfo=UTC)
        return moment.strftime("%Y-%m-%dT%H:%M:%SZ")
    if type(raw) is str and raw.endswith("Z") and len(raw) == 20:
        return raw
    current = datetime.now(UTC) if fallback is None else fallback
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)
    return current.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _writer_connection(connection: object) -> bool:
    probe = getattr(connection, "in_transaction", None)
    nested = getattr(connection, "begin_nested", None)
    return callable(probe) and probe() is True and callable(nested)
