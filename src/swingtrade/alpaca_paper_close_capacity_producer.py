"""Authenticated Lane 2 producer for Lane 4 close-capacity v5 receipts.

Receipts are persisted only after an authenticated broker parse. Entering
the Lane 4 producer context, constructing a dataclass, or supplying a
caller mapping is not authentication. This module does not submit, cancel,
reserve, release, or authorize LIVE.
"""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from swingtrade.alpaca_paper_broker_identity import (
    lane2_broker_client_order_id,
    require_lane2_broker_client_order_id,
    writer_token_is_not_broker_id,
)
from swingtrade.alpaca_paper_broker_serialize import inspect_child_orders
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_observations import IndividualOrderObservation, nested_payload
from swingtrade.execution_ledger import LedgerConflict, LedgerRejected, LedgerUnavailable
from swingtrade.execution_ledger_paper import (
    AUTHORIZED_ENVIRONMENT,
    PaperIntent,
    _find_intent,
    confirm_paper_intent,
)
from swingtrade.execution_ledger_paper_close import (
    CONTRACT_VERSION,
    BrokerChildTerminalObservation,
    ChildBrokerObservation,
    NestedBrokerObservation,
    _latest_child,
    _latest_nested,
    authenticated_close_capacity_producer,
    close_capacity_policy_accepted,
    record_broker_child_terminal_observation,
    record_child_broker_observation,
    record_nested_broker_observation,
    recover_close_capacity,
    require_close_capacity_reconciled,
)

PRODUCER_CONTRACT = "lane2.close_capacity.v5.producer.1"
CLOSE_CAPACITY_CONTRACT = CONTRACT_VERSION
_TOKEN = re.compile(r"^[a-z][a-z0-9_]{7,63}$")
_CHILD_STATUSES = frozenset(
    {
        "new",
        "accepted",
        "pending_new",
        "partially_filled",
        "filled",
        "rejected",
        "canceled",
        "expired",
        "unknown",
    }
)
_TERMINAL = frozenset({"filled", "canceled", "expired", "rejected"})
_UNKNOWN_STATUSES = frozenset(
    {
        "held",
        "pending_cancel",
        "pending_replace",
        "done_for_day",
        "stopped",
        "suspended",
        "calculated",
        "accepted_for_bidding",
        "submission_unknown",
    }
)


def persist_authenticated_broker_receipts(
    connection: object,
    *,
    order: object,
    intent: PaperIntent,
    digest: str,
    observation: object,
    broker_client_order_id: str,
    reservation_ids: dict[str, str] | None = None,
) -> tuple[ChildBrokerObservation, ...]:
    """Persist nested child receipts from one authenticated parent observation."""

    parsed = _require_authenticated_observation(
        observation,
        order=order,
        intent=intent,
        broker_client_order_id=broker_client_order_id,
        connection=connection,
        digest=digest,
    )
    if not _writer_connection(connection):
        return ()
    if parsed.side not in {None, "buy", "BUY"} or intent.side != "BUY":
        return ()
    if parsed.status != "filled" or parsed.filled_qty != parsed.qty:
        return ()
    if not parsed.nested_legs:
        return ()
    recovered = _recover_parent(connection, intent.intent_id, digest)
    if str(getattr(recovered, "outcome", "")) != "FILL":
        return ()
    stored_broker = str(getattr(recovered, "broker_order_id", "") or "")
    if stored_broker == "" or stored_broker != parsed.broker_order_id:
        raise GrantError("BROKER_IDENTITY_CONFLICT")
    parent_observed = str(getattr(recovered, "observed_at", "") or "")
    observed_at = _stamp(parsed.observed_at)
    if parent_observed == "":
        parent_observed = observed_at
    if observed_at < parent_observed:
        raise GrantError("BROKER_IDENTITY_CONFLICT")
    children = inspect_child_orders(
        nested_payload(parsed),
        parent_filled=True,
    )
    if len(children) != len(parsed.nested_legs):
        raise GrantError("BROKER_IDENTITY_CONFLICT")
    receipts: list[ChildBrokerObservation] = []
    if not close_capacity_policy_accepted():
        return ()
    try:
        with authenticated_close_capacity_producer():
            pairs = list(zip(parsed.nested_legs, children, strict=True))
            persist_order = sorted(
                pairs,
                key=lambda pair: pair[0].filled_qty,
                reverse=True,
            )
            stored_by_id: dict[str, ChildBrokerObservation] = {}
            for leg, child in persist_order:
                if child.broker_order_id != leg.broker_order_id:
                    raise GrantError("BROKER_IDENTITY_CONFLICT")
                if child.client_order_id != leg.client_order_id:
                    raise GrantError("BROKER_IDENTITY_CONFLICT")
                if child.quantity is not None and child.quantity != leg.qty:
                    raise GrantError("BROKER_IDENTITY_CONFLICT")
                if child.fill_quantity is not None and child.fill_quantity != leg.filled_qty:
                    raise GrantError("BROKER_IDENTITY_CONFLICT")
                receipt = _child_receipt(
                    order=order,
                    intent=intent,
                    digest=digest,
                    parent=parsed,
                    leg=leg,
                    observed_at=observed_at,
                )
                stored = record_child_broker_observation(connection, receipt)
                stored_by_id[leg.broker_order_id] = stored
                reservation_id = None if reservation_ids is None else reservation_ids.get(
                    leg.broker_order_id
                )
                if reservation_id and stored.broker_status in _TERMINAL:
                    record_broker_child_terminal_observation(
                        connection,
                        _terminal_receipt(
                            intent=intent,
                            digest=digest,
                            parent=parsed,
                            child=stored,
                            reservation_id=reservation_id,
                        ),
                    )
            receipts = [stored_by_id[leg.broker_order_id] for leg, _child in pairs]
            nested = _nested_receipt(
                order=order,
                intent=intent,
                digest=digest,
                parent=parsed,
                receipts=tuple(receipts),
                observed_at=observed_at,
                parent_observed_at=parent_observed,
            )
            if nested is not None:
                record_nested_broker_observation(connection, nested)
            require_close_capacity_reconciled(connection, intent.intent_id, digest)
    except LedgerConflict:
        raise GrantError("CLOSE_CAPACITY_CONFLICT") from None
    except LedgerRejected:
        raise GrantError("CLOSE_CAPACITY_DENIED") from None
    except LedgerUnavailable:
        try:
            require_close_capacity_reconciled(connection, intent.intent_id, digest)
        except (LedgerConflict, LedgerRejected, LedgerUnavailable):
            pass
        raise GrantError("CLOSE_CAPACITY_UNAVAILABLE") from None
    return tuple(receipts)


def durable_client_token(broker_client_order_id: str) -> str:
    """Bind one authenticated broker client id to the Lane 4 token shape."""

    if _TOKEN.fullmatch(broker_client_order_id):
        return broker_client_order_id
    digest = hashlib.sha256(f"lane4.client|{broker_client_order_id}".encode()).hexdigest()
    return f"c{digest[:20]}"


def durable_observation_id(*parts: str) -> str:
    digest = hashlib.sha256("|".join(parts).encode()).hexdigest()
    return f"o{digest[:20]}"


def _require_authenticated_observation(
    observation: object,
    *,
    order: object,
    intent: PaperIntent,
    broker_client_order_id: str,
    connection: object,
    digest: str,
) -> IndividualOrderObservation:
    if type(observation) is not IndividualOrderObservation:
        raise GrantError("BROKER_EVIDENCE_REQUIRED")
    parsed = observation
    if parsed.client_order_id != broker_client_order_id:
        raise GrantError("BROKER_IDENTITY_CONFLICT")
    if parsed.account_id != getattr(order, "account_id", None) or parsed.campaign_id != getattr(
        order, "campaign_id", None
    ):
        raise GrantError("BROKER_IDENTITY_CONFLICT")
    if intent.account_binding == "" or intent.campaign_binding == "":
        raise GrantError("BROKER_IDENTITY_CONFLICT")
    from swingtrade.alpaca_paper_lifecycle import identities

    expected_intent, _identity, expected_broker = identities(
        order,  # type: ignore[arg-type]
        observed_at=parsed.observed_at,
    )
    if expected_broker != broker_client_order_id:
        raise GrantError("BROKER_IDENTITY_CONFLICT")
    if expected_intent.intent_id != intent.intent_id:
        _require_stored_admission_identity(
            connection,
            order=order,
            intent=intent,
            digest=digest,
            broker_client_order_id=broker_client_order_id,
            parsed=parsed,
            expected_broker=expected_broker,
        )
    if parsed.symbol not in {None, getattr(order, "symbol", None)}:
        raise GrantError("BROKER_IDENTITY_CONFLICT")
    if parsed.qty != getattr(order, "quantity", None):
        raise GrantError("BROKER_IDENTITY_CONFLICT")
    if intent.environment != AUTHORIZED_ENVIRONMENT:
        raise GrantError("BROKER_IDENTITY_CONFLICT")
    return parsed


def _require_stored_admission_identity(
    connection: object,
    *,
    order: object,
    intent: PaperIntent,
    digest: str,
    broker_client_order_id: str,
    parsed: IndividualOrderObservation,
    expected_broker: str,
) -> None:
    """Bind a stored PAPER admission only to the authoritative broker id.

    Combined consumption may keep a stored intent that is not
    ``identities(order).intent_id``. The broker client-order id must still
    equal ``lane2.broker_client_order_id.1`` for the supplied order. A
    ``lane2`` prefix is not sufficient.
    """

    if not _writer_connection(connection):
        raise GrantError("BROKER_IDENTITY_CONFLICT")
    try:
        from swingtrade.alpaca_paper_lifecycle import instruction_identity

        authoritative = lane2_broker_client_order_id(
            instruction_identity(order)  # type: ignore[arg-type]
        )
        require_lane2_broker_client_order_id(broker_client_order_id)
        writer_token_is_not_broker_id(intent.client_order_id, broker_client_order_id)
        if (
            broker_client_order_id != authoritative
            or expected_broker != authoritative
            or parsed.client_order_id != authoritative
        ):
            raise GrantError("BROKER_IDENTITY_CONFLICT")
        if intent.symbol != getattr(order, "symbol", None):
            raise GrantError("BROKER_IDENTITY_CONFLICT")
        if intent.side != getattr(order, "side", None):
            raise GrantError("BROKER_IDENTITY_CONFLICT")
        if intent.quantity != getattr(order, "quantity", None):
            raise GrantError("BROKER_IDENTITY_CONFLICT")
        confirmed = confirm_paper_intent(connection, intent.intent_id, digest)
        found = _find_intent(connection, intent.intent_id)
    except (GrantError, LedgerConflict, LedgerRejected, LedgerUnavailable):
        raise GrantError("BROKER_IDENTITY_CONFLICT") from None
    if found is None or confirmed.client_order_id != intent.client_order_id:
        raise GrantError("BROKER_IDENTITY_CONFLICT")
    _require_stored_paper_fields(found, intent)
    stored = _load_stored_handoff(connection, intent.intent_id)
    stored_broker = str(stored.get("client_order_id") or "")
    stored_idem = str(stored.get("broker_idempotency_identity") or stored_broker)
    if stored_broker != authoritative or stored_idem != stored_broker:
        raise GrantError("BROKER_IDENTITY_CONFLICT")
    if str(stored.get("admission_digest") or "") != digest:
        raise GrantError("BROKER_IDENTITY_CONFLICT")
    if str(stored.get("account_binding") or "") != intent.account_binding:
        raise GrantError("BROKER_IDENTITY_CONFLICT")
    if str(stored.get("campaign_binding") or "") != intent.campaign_binding:
        raise GrantError("BROKER_IDENTITY_CONFLICT")
    if str(stored.get("campaign_id") or "") != intent.campaign_id:
        raise GrantError("BROKER_IDENTITY_CONFLICT")
    if str(stored.get("account_namespace") or "") != intent.account_namespace:
        raise GrantError("BROKER_IDENTITY_CONFLICT")
    writer_token_is_not_broker_id(intent.client_order_id, stored_broker)


def _require_stored_paper_fields(found: dict[str, object], intent: PaperIntent) -> None:
    expected = {
        "intent_id": intent.intent_id,
        "client_order_id": intent.client_order_id,
        "decision_id": intent.decision_id,
        "instrument_id": intent.instrument_id,
        "symbol": intent.symbol,
        "side": intent.side,
        "campaign_id": intent.campaign_id,
        "campaign_binding": intent.campaign_binding,
        "account_namespace": intent.account_namespace,
        "account_binding": intent.account_binding,
        "session_id": intent.session_id,
        "daily_risk_id": intent.daily_risk_id,
        "correlation_id": intent.correlation_id,
        "environment": intent.environment,
    }
    for field, value in expected.items():
        if str(found.get(field) or "") != str(value):
            raise GrantError("BROKER_IDENTITY_CONFLICT")
    if Decimal(str(found.get("quantity") or "0")) != intent.quantity:
        raise GrantError("BROKER_IDENTITY_CONFLICT")
    stored_limit = found.get("limit_price")
    if intent.limit_price is None:
        if stored_limit not in {None, ""}:
            raise GrantError("BROKER_IDENTITY_CONFLICT")
    elif Decimal(str(stored_limit or "0")) != intent.limit_price:
        raise GrantError("BROKER_IDENTITY_CONFLICT")


def _load_stored_handoff(connection: object, intent_id: str) -> dict[str, object]:
    execute = getattr(connection, "execute", None)
    if not callable(execute):
        raise GrantError("BROKER_IDENTITY_CONFLICT")
    try:
        result = execute(
            text(
                "SELECT intent_id, client_order_id, campaign_id, admission_digest, "
                "account_namespace, account_binding, campaign_binding, "
                "broker_idempotency_identity FROM lane4a_execution_handoffs "
                "WHERE intent_id = :intent_id"
            ),
            {"intent_id": intent_id},
        )
        row = result.mappings().first()
    except (SQLAlchemyError, AttributeError):
        raise GrantError("BROKER_IDENTITY_CONFLICT") from None
    if row is None:
        raise GrantError("BROKER_IDENTITY_CONFLICT")
    return {str(key): row[key] for key in row.keys()}


def _child_receipt(
    *,
    order: object,
    intent: PaperIntent,
    digest: str,
    parent: IndividualOrderObservation,
    leg: object,
    observed_at: str,
) -> ChildBrokerObservation:
    broker_order_id = str(getattr(leg, "broker_order_id", "") or "")
    client_order_id = str(getattr(leg, "client_order_id", "") or "")
    if broker_order_id == "" or client_order_id == "":
        raise GrantError("BROKER_EVIDENCE_REQUIRED")
    if broker_order_id == parent.broker_order_id:
        raise GrantError("BROKER_IDENTITY_CONFLICT")
    side = getattr(leg, "side", None)
    if side not in {None, "sell", "SELL"}:
        raise GrantError("BROKER_IDENTITY_CONFLICT")
    symbol = getattr(leg, "symbol", None)
    if symbol not in {None, getattr(order, "symbol", None)}:
        raise GrantError("BROKER_IDENTITY_CONFLICT")
    quantity = _decimal(getattr(leg, "qty", None))
    fill_quantity = _decimal(getattr(leg, "filled_qty", None))
    if quantity <= 0 or quantity > parent.filled_qty:
        raise GrantError("BROKER_IDENTITY_CONFLICT")
    raw_status = str(getattr(leg, "status", "") or "")
    if raw_status == "replaced":
        raise GrantError("CLOSE_CAPACITY_REPLACEMENT_UNSUPPORTED")
    status = _child_status(raw_status)
    token = durable_client_token(client_order_id)
    observation_id = durable_observation_id(
        intent.intent_id,
        broker_order_id,
        observed_at,
        status,
        format(fill_quantity, "f"),
    )
    return ChildBrokerObservation(
        observation_id=observation_id,
        parent_intent_id=intent.intent_id,
        parent_digest=digest,
        account_binding=intent.account_binding,
        environment=AUTHORIZED_ENVIRONMENT,
        symbol=str(getattr(order, "symbol", "")),
        instrument_id=intent.instrument_id,
        parent_broker_order_id=parent.broker_order_id,
        broker_order_id=broker_order_id,
        client_order_id=token,
        side="SELL",
        quantity=quantity,
        fill_quantity=fill_quantity,
        broker_status=status,
        observed_at=observed_at,
        provenance="BROKER_OBSERVATION",
    )


def _nested_receipt(
    *,
    order: object,
    intent: PaperIntent,
    digest: str,
    parent: IndividualOrderObservation,
    receipts: tuple[ChildBrokerObservation, ...],
    observed_at: str,
    parent_observed_at: str,
) -> NestedBrokerObservation | None:
    order_class = parent.order_class or "simple"
    if order_class == "simple" or not receipts:
        return None
    if order_class not in {"bracket", "oto", "oco"}:
        raise GrantError("BROKER_IDENTITY_CONFLICT")
    child_ids = tuple(receipt.broker_order_id for receipt in receipts)
    client_ids = tuple(receipt.client_order_id for receipt in receipts)
    coverage = parent.broker_order_id if order_class == "oco" else ""
    if order_class == "oco" and len(child_ids) != 2:
        raise GrantError("BROKER_IDENTITY_CONFLICT")
    observation_id = durable_observation_id(
        intent.intent_id,
        parent.broker_order_id,
        order_class,
        observed_at,
        ",".join(child_ids),
    )
    return NestedBrokerObservation(
        observation_id=observation_id,
        parent_intent_id=intent.intent_id,
        parent_digest=digest,
        account_binding=intent.account_binding,
        environment=AUTHORIZED_ENVIRONMENT,
        symbol=str(getattr(order, "symbol", "")),
        instrument_id=intent.instrument_id,
        parent_side="BUY",
        child_side="SELL",
        quantity=parent.filled_qty,
        parent_broker_order_id=parent.broker_order_id,
        parent_broker_status="filled",
        parent_observed_at=parent_observed_at,
        order_class=order_class,
        coverage_group=coverage,
        child_broker_order_ids=child_ids,
        child_client_order_ids=client_ids,
        observed_at=observed_at,
        provenance="BROKER_OBSERVATION",
    )


def _terminal_receipt(
    *,
    intent: PaperIntent,
    digest: str,
    parent: IndividualOrderObservation,
    child: ChildBrokerObservation,
    reservation_id: str,
) -> BrokerChildTerminalObservation:
    if not _TOKEN.fullmatch(reservation_id):
        raise GrantError("BROKER_EVIDENCE_REQUIRED")
    observation_id = durable_observation_id(
        intent.intent_id,
        reservation_id,
        child.broker_order_id,
        child.broker_status,
        child.observed_at,
    )
    return BrokerChildTerminalObservation(
        observation_id=observation_id,
        parent_intent_id=intent.intent_id,
        parent_digest=digest,
        reservation_id=reservation_id,
        broker_order_id=child.broker_order_id,
        parent_broker_order_id=parent.broker_order_id,
        broker_status=child.broker_status,
        observed_at=child.observed_at,
        account_binding=intent.account_binding,
        environment=AUTHORIZED_ENVIRONMENT,
        symbol=intent.symbol,
        instrument_id=intent.instrument_id,
        side="SELL",
        quantity=child.quantity,
        provenance="BROKER_OBSERVATION",
        frozen_fill_quantity=child.fill_quantity,
    )


def _recover_parent(connection: object, intent_id: str, digest: str) -> object:
    from swingtrade.execution_ledger_paper import recover_paper_lifecycle

    try:
        recovered = recover_paper_lifecycle(connection, intent_id, digest)
    except (LedgerConflict, LedgerRejected, LedgerUnavailable):
        raise GrantError("COMMIT_UNCONFIRMED") from None
    if getattr(recovered, "authorizes_submission", False):
        raise GrantError("WRITER_AUTHORIZATION_REJECTED")
    return recovered


def durable_native_exit_quantity(connection: object, parent_intent_id: str) -> Decimal:
    """Sum authenticated native child fills. Reservation remainder is not a fill."""

    nested = _latest_nested(connection, parent_intent_id, "")
    if nested is None:
        return Decimal("0")
    total = Decimal("0")
    seen: set[str] = set()
    for child_id in nested.get("child_broker_order_ids", ()):
        broker_id = str(child_id)
        if broker_id == "" or broker_id in seen:
            continue
        seen.add(broker_id)
        child = _latest_child(connection, parent_intent_id, broker_id)
        if child is None:
            continue
        total += Decimal(str(child.get("fill_quantity", "0")))
    return total


def durable_protected_remaining_close(
    connection: object,
    parent_intent_id: str,
    parent_digest: str,
) -> Decimal:
    """Remaining close quantity after native child fills and verified closes."""

    view = recover_close_capacity(connection, parent_intent_id, parent_digest)
    native = durable_native_exit_quantity(connection, parent_intent_id)
    remaining = (
        Decimal(view.parent_filled_quantity) - native - Decimal(view.closed_quantity)
    )
    if remaining < 0:
        return Decimal("0")
    return remaining


def nested_protective_receipts_present(
    connection: object,
    parent_intent_id: str,
) -> bool:
    """True when durable nested child receipts already exist for the parent."""

    if not _writer_connection(connection):
        return False
    try:
        return _latest_nested(connection, parent_intent_id, "") is not None
    except (LedgerConflict, LedgerRejected, LedgerUnavailable):
        return True


def nested_protective_evidence_complete(
    connection: object,
    parent_intent_id: str,
    parent_digest: str,
) -> bool:
    """True only when durable children are terminal and exits equal the parent fill."""

    if not _writer_connection(connection):
        return False
    try:
        view = recover_close_capacity(connection, parent_intent_id, parent_digest)
        nested = _latest_nested(connection, parent_intent_id, "")
    except (LedgerConflict, LedgerRejected, LedgerUnavailable):
        return False
    if nested is None:
        return False
    child_ids = [
        str(item) for item in nested.get("child_broker_order_ids", ()) if str(item) != ""
    ]
    if len(child_ids) != 2:
        return False
    filled_parent = Decimal(view.parent_filled_quantity)
    if filled_parent <= 0:
        return False
    exited = Decimal("0")
    for child_id in child_ids:
        child = _latest_child(connection, parent_intent_id, child_id)
        if child is None:
            return False
        if str(child.get("broker_status", "")) not in _TERMINAL:
            return False
        exited += Decimal(str(child.get("fill_quantity", "0")))
    return exited == filled_parent


def _child_status(status: str) -> str:
    if status == "replaced":
        raise GrantError("CLOSE_CAPACITY_REPLACEMENT_UNSUPPORTED")
    if status in _CHILD_STATUSES:
        return status
    if status in _UNKNOWN_STATUSES or status == "":
        return "unknown"
    return "unknown"


def _stamp(observed_at: datetime) -> str:
    moment = observed_at.astimezone(UTC) if observed_at.tzinfo is not None else observed_at.replace(
        tzinfo=UTC
    )
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _decimal(value: object) -> Decimal:
    if value is None or value == "":
        raise GrantError("BROKER_EVIDENCE_REQUIRED")
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise GrantError("BROKER_EVIDENCE_REQUIRED") from None
    if parsed < 0:
        raise GrantError("BROKER_EVIDENCE_REQUIRED")
    return parsed


def _writer_connection(connection: object) -> bool:
    probe = getattr(connection, "in_transaction", None)
    nested = getattr(connection, "begin_nested", None)
    return callable(probe) and probe() is True and callable(nested)
