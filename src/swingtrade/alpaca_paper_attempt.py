"""Lane 2 caller for the M4B.2 correlation contract. This module does not send.

The sequence persists a DRY_RUN intent, admits one broker identity, claims one
exclusive attempt, and records ``SUBMISSION_ATTEMPTED`` before any broker send.
That record is not permission to send. A committed reconciliation still returns
``PRE_DISPATCH_AUTHORIZATION_REQUIRED``. No method in this module opens a
socket or submits, cancels, or replaces an order.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal, InvalidOperation

import psycopg
from sqlalchemy.exc import SQLAlchemyError

from swingtrade.alpaca_paper_campaign import (
    ACCOUNT_GET_CEILING,
    BROKER_GET_CEILING,
    classify_route,
    require_attended_session,
)
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_observations import FRESHNESS, IndividualOrderObservation
from swingtrade.alpaca_paper_order_sim import (
    MAX_CANCEL_PER_DAY,
    MAX_NEW_CAMPAIGN,
    MAX_NEW_PER_DAY,
    MAX_NOTIONAL,
    MAX_OPEN,
    MAX_QTY,
    MAX_REPLACE_PER_DAY,
    SYMBOL,
    broker_client_order_id,
)
from swingtrade.domain import ExecutionMode, OrderIntent, Side
from swingtrade.execution_ledger import (
    LedgerConflict,
    LedgerRejected,
    LedgerUnavailable,
    record_dry_run_intent,
)
from swingtrade.execution_ledger_correlation import (
    ACK_ACKNOWLEDGED,
    ACK_AMBIGUOUS,
    ACK_REJECTED,
    BINDING_COMPLETE,
    EXCLUSIVE_ACQUIRED,
    EXCLUSIVE_NOT_FRESH,
    ISOLATION_CONTRACT,
    CorrelationRecord,
    RecoveryState,
    admit_correlation,
    advance_correlation,
    campaign_admission_count,
    claim_exclusive_attempt,
    reconcile_correlation,
    record_provider_outcome,
    record_submission_attempted,
)
from swingtrade.persistence import canonical_decimal

PRE_DISPATCH_AUTHORIZATION_REQUIRED = "PRE_DISPATCH_AUTHORIZATION_REQUIRED"
PROVIDER_NAMESPACE = "alpaca_paper"
UNPERSISTED_OWNERSHIP = (
    "signed_campaign_id",
    "verified_alpaca_account_id",
    "verified_alpaca_account_uuid",
    "attended_session_id",
    "observation_timestamp",
    "fresh_position",
    "fresh_open_orders",
    "historical_campaign_fill",
)
LOCAL_LEDGER_LABELS = ("environment", "account_namespace", "campaign")
_DB_ERRORS = (LedgerUnavailable, SQLAlchemyError, psycopg.Error)
_LABEL = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
_STEM = re.compile(r"^[a-z][a-z0-9_]{0,20}$")
_AMBIGUOUS = frozenset({"sim", "live", "live_shadow", "paper", "production"})
_TRANSPORT_HOLD = frozenset({"TIMEOUT", "HTTP_429", "HTTP_5XX"})
_STATUS_RANK = {
    "submission_unknown": 0,
    "pending_new": 1,
    "new": 2,
    "partially_filled": 3,
    "pending_cancel": 3,
    "filled": 4,
    "canceled": 4,
    "expired": 4,
    "rejected": 4,
}
_PROVIDER_STATUS = {
    "new": ("MATCHING_OPEN_ORDER", ACK_ACKNOWLEDGED),
    "pending_new": ("MATCHING_PENDING_ORDER", ACK_ACKNOWLEDGED),
    "partially_filled": ("PARTIAL_FILL", ACK_ACKNOWLEDGED),
    "filled": ("COMPLETE_FILL", ACK_ACKNOWLEDGED),
    "canceled": ("CANCELED_ORDER", ACK_ACKNOWLEDGED),
    "expired": ("EXPIRED_ORDER", ACK_ACKNOWLEDGED),
    "pending_cancel": ("CANCEL_PENDING", ACK_ACKNOWLEDGED),
    "rejected": ("REJECTED_ORDER", ACK_REJECTED),
    "submission_unknown": ("UNKNOWN_SUBMISSION", ACK_AMBIGUOUS),
}
IntentWriter = Callable[..., object]


class AttemptDecision:
    """One offline attempt or outcome. Permission flags stay closed."""

    __slots__ = (
        "exclusive_attempt",
        "missing_ownership",
        "reason",
        "reconcile_required",
        "recovery_state",
        "restart_class",
    )

    def __init__(
        self,
        reason: str,
        *,
        recovery_state: str | None = None,
        restart_class: str | None = None,
        exclusive_attempt: str | None = None,
        reconcile_required: bool = True,
    ) -> None:
        self.reason = reason
        self.recovery_state = recovery_state
        self.restart_class = restart_class
        self.exclusive_attempt = exclusive_attempt
        self.reconcile_required = reconcile_required
        self.missing_ownership = UNPERSISTED_OWNERSHIP

    @property
    def position_flat(self) -> bool:
        return False

    @property
    def campaign_owned(self) -> bool:
        return False

    @property
    def historical_fill_confirmed(self) -> bool:
        return False

    @property
    def connect_allowed(self) -> bool:
        return False

    @property
    def network_permitted(self) -> bool:
        return False

    @property
    def submit_permitted(self) -> bool:
        return False

    @property
    def cancel_permitted(self) -> bool:
        return False

    @property
    def replace_permitted(self) -> bool:
        return False

    @property
    def resubmit_permitted(self) -> bool:
        return False

    @property
    def safe_to_retry(self) -> bool:
        return False

    @property
    def durable_order_permitted(self) -> bool:
        return False

    @property
    def dispatch_permitted(self) -> bool:
        return False

    @property
    def labels_prove_broker_ownership(self) -> bool:
        """Local ledger labels are not a signed campaign or an Alpaca account UUID."""
        return False

    def __repr__(self) -> str:
        return "AttemptDecision()"


class ExpectedCommitIdentity:
    """The exact row a separate connection must reread. Labels are not ownership."""

    __slots__ = (
        "account_namespace",
        "broker_client_order_id",
        "campaign",
        "client_order_identity",
        "dispatch_key",
        "environment",
        "intent_id",
        "provider_namespace",
        "recovery_state",
        "restart_class",
    )

    def __init__(
        self,
        *,
        intent_id: str,
        dispatch_key: str,
        client_order_identity: str,
        broker_client_order_id: str,
        provider_namespace: str,
        environment: str,
        account_namespace: str,
        campaign: str,
        recovery_state: str,
        restart_class: str,
    ) -> None:
        self.intent_id = intent_id
        self.dispatch_key = dispatch_key
        self.client_order_identity = client_order_identity
        self.broker_client_order_id = broker_client_order_id
        self.provider_namespace = provider_namespace
        self.environment = environment
        self.account_namespace = account_namespace
        self.campaign = campaign
        self.recovery_state = recovery_state
        self.restart_class = restart_class


def submit_paper_order() -> None:
    """Order entry stays closed. Arguments cannot select a host or a transport."""
    raise GrantError("ORDER_DURABILITY_UNAVAILABLE")


def mutation_refusal(method: str, url: str) -> str:
    """Classify one mutation URL. The result is never permission to send."""
    try:
        classify_route(method, url)
    except GrantError as error:
        return error.reason
    return "ROUTE_DENIED"


def build_unsent_request(
    intent: OrderIntent,
    *,
    notional: Decimal,
    limit_price: Decimal,
    open_count: int,
    day_count: int,
    campaign_count: int,
    position: Decimal,
    session_attested: bool,
    market_open: bool,
) -> dict[str, str]:
    """Build one synthetic body. Caller counts are not fresh broker inventory.

    The body is unsendable. Integer counts do not prove account ownership.
    """
    if type(intent) is not OrderIntent:
        raise GrantError("INTENT_REJECTED")
    if intent.mode is not ExecutionMode.DRY_RUN:
        raise GrantError("MODE_REJECTED")
    if not session_attested:
        raise GrantError("SESSION_UNATTESTED")
    if market_open is not True:
        raise GrantError("MARKET_CLOSED" if market_open is False else "CLOCK_UNCONFIRMED")
    if intent.instrument_id != SYMBOL:
        raise GrantError("SYMBOL_REJECTED")
    if intent.quantity != MAX_QTY:
        raise GrantError("QUANTITY_REJECTED")
    if (
        type(notional) is not Decimal
        or not notional.is_finite()
        or not 0 < notional <= MAX_NOTIONAL
    ):
        raise GrantError("NOTIONAL_REJECTED")
    if (
        type(limit_price) is not Decimal
        or not limit_price.is_finite()
        or not 0 < limit_price <= MAX_NOTIONAL
    ):
        raise GrantError("LIMIT_REJECTED")
    if (
        type(open_count) is not int
        or isinstance(open_count, bool)
        or not 0 <= open_count < MAX_OPEN
    ):
        raise GrantError("OPEN_ORDER_REJECTED")
    if (
        type(day_count) is not int
        or isinstance(day_count, bool)
        or not 0 <= day_count < MAX_NEW_PER_DAY
    ):
        raise GrantError("DAY_COUNT_REJECTED")
    if (
        type(campaign_count) is not int
        or isinstance(campaign_count, bool)
        or not 0 <= campaign_count < MAX_NEW_CAMPAIGN
    ):
        raise GrantError("CAMPAIGN_COUNT_REJECTED")
    if type(position) is not Decimal or not position.is_finite() or position != 0:
        raise GrantError("POSITION_REJECTED")
    if intent.side is not Side.BUY:
        raise GrantError("HISTORICAL_FILL_UNCONFIRMED")
    return {
        "client_order_id": broker_client_order_id(intent.idempotency_key),
        "extended_hours": "false",
        "inventory_verified": "false",
        "limit_price": format(limit_price, "f"),
        "open_orders_verified": "false",
        "qty": "1",
        "sendable": "false",
        "side": "buy",
        "symbol": SYMBOL,
        "time_in_force": "day",
        "type": "limit",
    }


def classify_synthetic_response(
    body: object,
    *,
    transport_reason: str | None = None,
) -> AttemptDecision:
    """Classify one injected broker result. Malformed quantities are not zero."""
    if transport_reason in _TRANSPORT_HOLD:
        return _decision(transport_reason)
    if transport_reason is not None:
        return _decision("TRANSPORT_EXCEPTION")
    if not isinstance(body, dict):
        return _decision("MALFORMED_BODY")
    status = body.get("status")
    if type(status) is not str or status not in _PROVIDER_STATUS:
        return _decision("PROVIDER_STATUS_UNSUPPORTED")
    filled = _filled(body)
    if filled is None:
        return _decision("MALFORMED_BODY")
    authorized = _authorized(body)
    if authorized is None or filled > authorized:
        return _decision("MALFORMED_BODY")
    if status == "partially_filled" and not 0 < filled < authorized:
        return _decision("MALFORMED_BODY")
    if status == "filled" and filled != authorized:
        return _decision("MALFORMED_BODY")
    if status in {"new", "pending_new", "pending_cancel"} and filled != 0:
        return _decision("MALFORMED_BODY")
    reason, _acknowledgement = _PROVIDER_STATUS[status]
    if status == "canceled" and filled > 0:
        reason = "CANCELED_PARTIAL_FILL"
    return _decision(reason)


def stage_unsent_attempt(
    connection: object,
    intent: OrderIntent,
    *,
    environment: str,
    account_namespace: str,
    campaign: str,
    broker_key: str,
    event_stem: str,
    now: datetime | None,
    session_started: datetime | None,
    notional: Decimal | None,
    limit_price: Decimal | None,
    day_count: int | None,
    open_order_count: int | None,
    position_qty: Decimal | None,
    cancel_count: int | None,
    replace_count: int | None,
    broker_gets_spent: int | None,
    account_gets_spent: int | None,
    persist_intent: IntentWriter | None = None,
) -> AttemptDecision:
    """Validate, persist, admit, claim, and record one unsent attempt.

    The caller transaction stays open. A missing counter is a blocker and is
    not treated as zero. ``SUBMISSION_ATTEMPTED`` does not authorize a send.
    """
    blocked = _preflight(
        intent,
        environment=environment,
        account_namespace=account_namespace,
        campaign=campaign,
        event_stem=event_stem,
        now=now,
        session_started=session_started,
        notional=notional,
        limit_price=limit_price,
        day_count=day_count,
        open_order_count=open_order_count,
        position_qty=position_qty,
        cancel_count=cancel_count,
        replace_count=replace_count,
        broker_gets_spent=broker_gets_spent,
        account_gets_spent=account_gets_spent,
    )
    if blocked is not None:
        return blocked
    try:
        alpaca_id = broker_client_order_id(broker_key)
    except GrantError as error:
        return _decision(error.reason)
    if alpaca_id == intent.idempotency_key or alpaca_id.startswith("coi1"):
        return _decision("BROKER_IDENTITY_REJECTED")
    assert now is not None
    try:
        count = campaign_admission_count(
            connection,
            environment=environment,
            account_namespace=account_namespace,
            campaign=campaign,
        )
    except _DB_ERRORS:
        return _decision("DATABASE_UNAVAILABLE")
    except (LedgerRejected, LedgerConflict):
        return _decision("LEDGER_REJECTED")
    if count >= MAX_NEW_CAMPAIGN:
        return _decision("CAMPAIGN_COUNT_REJECTED")
    writer = record_dry_run_intent if persist_intent is None else persist_intent
    boundary = _CallerBoundary(connection)
    if not boundary.open():
        return _decision(boundary.reason or "TRANSACTION_BOUNDARY_UNAVAILABLE")
    try:
        decision = _write_unsent_attempt(
            connection,
            intent,
            writer=writer,
            now=now,
            environment=environment,
            account_namespace=account_namespace,
            campaign=campaign,
            event_stem=event_stem,
            alpaca_id=alpaca_id,
        )
    except _DB_ERRORS:
        return boundary.fail(_decision("DATABASE_UNAVAILABLE"))
    except LedgerConflict:
        return boundary.fail(_decision("CORRELATION_CONFLICT"))
    except (LedgerRejected, GrantError):
        return boundary.fail(_decision("LEDGER_REJECTED"))
    if decision.reason != "STAGED_UNSENT":
        return boundary.fail(decision)
    failed = boundary.commit()
    if failed is not None:
        return failed
    return decision


def finish_unsent_attempt(
    connection: object,
    reopen: Callable[[], object],
    expected: ExpectedCommitIdentity,
) -> AttemptDecision:
    """Commit the caller-owned writer, then reread that exact identity.

    The caller owns the writer connection and closes it. This function owns the
    reader returned by ``reopen`` and closes it on success, failure, and
    exception. A refused stage has already rolled its own savepoint back, so
    this commit cannot publish that refused write. A committed row for a
    different identity is not confirmation. Local campaign and account labels
    are not a signed campaign id or an Alpaca account UUID.
    """
    if type(expected) is not ExpectedCommitIdentity or not _expected_shape(expected):
        problem = _rollback_writer(connection)
        return problem or _decision("COMMIT_IDENTITY_REJECTED")
    commit = getattr(connection, "commit", None)
    if not callable(commit):
        problem = _rollback_writer(connection)
        return problem or _decision("COMMIT_UNCONFIRMED")
    try:
        commit()
    except Exception:
        problem = _rollback_writer(connection)
        return problem or _decision("COMMIT_ACK_UNKNOWN")
    reader: object | None = None
    stored: CorrelationRecord | None = None
    read_error: AttemptDecision | None = None
    try:
        reader = reopen()
        try:
            stored = reconcile_correlation(reader, expected.intent_id)
        except _DB_ERRORS:
            read_error = _decision("DATABASE_UNAVAILABLE")
        except Exception:
            read_error = _decision("COMMIT_ACK_UNKNOWN")
    except Exception:
        read_error = _decision("COMMIT_ACK_UNKNOWN")
    finally:
        close_error = _close_reader(reader)
    if close_error is not None:
        return close_error
    if read_error is not None:
        return read_error
    if stored is None:
        return _decision("COMMIT_NOT_DURABLE")
    if not _same_identity(stored, expected):
        return _decision(
            "COMMIT_IDENTITY_MISMATCH",
            recovery_state=stored.recovery_state,
            restart_class=stored.restart_class,
            exclusive_attempt=stored.exclusive_attempt,
        )
    return _decision(
        PRE_DISPATCH_AUTHORIZATION_REQUIRED,
        recovery_state=stored.recovery_state,
        restart_class=stored.restart_class,
        exclusive_attempt=stored.exclusive_attempt,
    )


def record_observed_outcome(
    connection: object,
    intent_id: str,
    observation: IndividualOrderObservation | None,
    *,
    event_id: str,
    transport_reason: str | None = None,
    bound_session_id: str | None = None,
    bound_campaign_id: str | None = None,
    bound_account_id: str | None = None,
) -> AttemptDecision:
    """Store one typed observation through the M4B.2 outcome function.

    A timeout, HTTP 429, or HTTP 5xx is not recorded as a rejection. A copied
    session match does not make the fill campaign-owned.
    """
    if transport_reason in _TRANSPORT_HOLD:
        return _decision(transport_reason)
    if observation is None:
        return _decision("ORDER_NOT_FOUND")
    if type(observation) is not IndividualOrderObservation:
        return _decision("MALFORMED_BODY")
    try:
        current = reconcile_correlation(connection, intent_id)
    except _DB_ERRORS:
        return _decision("DATABASE_UNAVAILABLE")
    except (LedgerRejected, LedgerConflict):
        return _decision("LEDGER_REJECTED")
    refused = _observation_refusal(
        current,
        observation,
        intent_id=intent_id,
        bound_session_id=bound_session_id,
        bound_campaign_id=bound_campaign_id,
        bound_account_id=bound_account_id,
    )
    if refused is not None:
        return refused
    assert current is not None
    mapped = _PROVIDER_STATUS[observation.status]
    reason, acknowledgement = mapped
    if observation.status == "canceled" and observation.filled_qty > 0:
        reason = "CANCELED_PARTIAL_FILL"
    try:
        quantity = canonical_decimal(observation.filled_qty)
    except (ValueError, ArithmeticError):
        return _decision("MALFORMED_BODY")
    rejection = "broker_rejected" if acknowledgement == ACK_REJECTED else None
    boundary = _CallerBoundary(connection)
    if not boundary.open():
        return _decision(boundary.reason or "TRANSACTION_BOUNDARY_UNAVAILABLE")
    try:
        stored = record_provider_outcome(
            connection,
            intent_id,
            broker_order_id=observation.broker_order_id,
            broker_status=observation.status,
            filled_qty=quantity,
            acknowledgement=acknowledgement,
            event_id=event_id,
            rejection_classification=rejection,
        )
    except _DB_ERRORS:
        return boundary.fail(_decision("DATABASE_UNAVAILABLE"))
    except LedgerConflict:
        return boundary.fail(_decision("CORRELATION_CONFLICT"))
    except LedgerRejected:
        return boundary.fail(_decision("LEDGER_REJECTED"))
    if stored.authorizes_submission or stored.may_resubmit:
        return boundary.fail(_decision("DISPATCH_REFUSED"))
    failed = boundary.commit()
    if failed is not None:
        return failed
    return _staged(stored.recovery_state, stored.restart_class, stored.exclusive_attempt, reason)


def _write_unsent_attempt(
    connection: object,
    intent: OrderIntent,
    *,
    writer: IntentWriter,
    now: datetime,
    environment: str,
    account_namespace: str,
    campaign: str,
    event_stem: str,
    alpaca_id: str,
) -> AttemptDecision:
    """Write one attempt inside the caller savepoint. Replay does not advance."""
    writer(
        connection,
        intent,
        now,
        event_id=_event(event_stem, "intent"),
        correlation_id=_event(event_stem, "corr"),
    )
    admit_correlation(
        connection,
        intent,
        environment=environment,
        account_namespace=account_namespace,
        campaign=campaign,
        event_id=_event(event_stem, "admit"),
        broker_client_order_id=alpaca_id,
        provider_namespace=PROVIDER_NAMESPACE,
    )
    current = reconcile_correlation(connection, intent.intent_id)
    if current is None or current.binding_sufficiency != BINDING_COMPLETE:
        return _decision("BINDING_INCOMPLETE")
    if (
        current.broker_client_order_id != alpaca_id
        or current.provider_namespace != PROVIDER_NAMESPACE
        or current.intent_id != intent.intent_id
    ):
        return _decision("CORRELATION_CONFLICT")
    if current.recovery_state == RecoveryState.CLAIMED.value:
        claimed = claim_exclusive_attempt(
            connection, intent.intent_id, event_id=_event(event_stem, "claim")
        )
        return _staged(
            claimed.recovery_state,
            claimed.restart_class,
            claimed.exclusive_attempt,
            "EXCLUSIVE_ATTEMPT_REJECTED",
        )
    if current.recovery_state not in {
        RecoveryState.DRY_RUN_ADMITTED.value,
        RecoveryState.ELIGIBLE_UNCLAIMED.value,
    }:
        return _staged(
            current.recovery_state,
            current.restart_class,
            current.exclusive_attempt,
            current.restart_class,
        )
    if current.recovery_state == RecoveryState.DRY_RUN_ADMITTED.value:
        advance_correlation(
            connection,
            intent.intent_id,
            RecoveryState.ELIGIBLE_UNCLAIMED,
            event_id=_event(event_stem, "elig"),
        )
    claimed = claim_exclusive_attempt(
        connection, intent.intent_id, event_id=_event(event_stem, "claim")
    )
    if claimed.exclusive_attempt != EXCLUSIVE_ACQUIRED:
        return _staged(
            claimed.recovery_state,
            claimed.restart_class,
            claimed.exclusive_attempt,
            "EXCLUSIVE_ATTEMPT_REJECTED",
        )
    attempted = record_submission_attempted(
        connection, intent.intent_id, event_id=_event(event_stem, "send")
    )
    if attempted.authorizes_submission or attempted.recovery_state != (
        RecoveryState.SUBMISSION_ATTEMPTED.value
    ):
        return _decision("DISPATCH_REFUSED")
    return _staged(attempted.recovery_state, attempted.restart_class, EXCLUSIVE_NOT_FRESH)


def _observation_refusal(
    current: CorrelationRecord | None,
    observation: IndividualOrderObservation,
    *,
    intent_id: str,
    bound_session_id: str | None,
    bound_campaign_id: str | None,
    bound_account_id: str | None,
) -> AttemptDecision | None:
    """Refuse before a provider write. A copied label does not repair identity."""
    if current is None or current.binding_sufficiency != BINDING_COMPLETE:
        return _decision("BINDING_INCOMPLETE")
    if current.intent_id != intent_id:
        return _decision("CORRELATION_CONFLICT")
    if observation.client_order_id != current.broker_client_order_id:
        return _decision("CLIENT_ORDER_MISMATCH")
    if current.provider_namespace != PROVIDER_NAMESPACE:
        return _decision("PROVIDER_NAMESPACE_MISMATCH")
    if observation.status not in _PROVIDER_STATUS:
        return _decision("PROVIDER_STATUS_UNSUPPORTED")
    if observation.symbol != current.instrument_id:
        return _decision("UNEXPECTED_SYMBOL")
    if observation.side is None or current.side is None:
        return _decision("UNEXPECTED_SIDE")
    if observation.side.lower() != current.side.lower():
        return _decision("UNEXPECTED_SIDE")
    if current.authorized_quantity is None:
        return _decision("QUANTITY_REJECTED")
    authorized = Decimal(current.authorized_quantity)
    if observation.qty != authorized or observation.filled_qty > authorized:
        return _decision("QUANTITY_REJECTED")
    if not observation.filled_qty.is_finite() or observation.filled_qty < 0:
        return _decision("MALFORMED_BODY")
    if current.filled_qty is not None and observation.filled_qty < Decimal(current.filled_qty):
        return _decision("CONFLICTING_QUANTITY")
    if current.broker_status is not None:
        prior = _STATUS_RANK.get(current.broker_status)
        observed = _STATUS_RANK.get(observation.status)
        if prior is not None and observed is not None and observed < prior:
            return _decision("STATUS_REGRESSION")
    if (
        current.broker_order_id is not None
        and current.broker_order_id != observation.broker_order_id
    ):
        return _decision("BROKER_ORDER_MISMATCH")
    if bound_campaign_id != current.campaign or observation.campaign_id != current.campaign:
        return _decision("CAMPAIGN_IDENTITY_MISMATCH")
    if (
        bound_account_id != current.account_namespace
        or observation.account_id != current.account_namespace
    ):
        return _decision("ACCOUNT_MISMATCH")
    started = _session_start(observation.session_id)
    if started is None or observation.session_id != bound_session_id:
        return _decision("SESSION_MISMATCH")
    try:
        require_attended_session(started, observation.observed_at)
    except GrantError as error:
        return _decision(error.reason)
    updated = observation.provider_updated_at
    if (
        updated is None
        or updated > observation.observed_at
        or observation.observed_at - updated > FRESHNESS
    ):
        return _decision("STALE_OBSERVATION")
    return None


def _preflight(
    intent: OrderIntent,
    *,
    environment: str,
    account_namespace: str,
    campaign: str,
    event_stem: str,
    now: datetime | None,
    session_started: datetime | None,
    notional: Decimal | None,
    limit_price: Decimal | None,
    day_count: int | None,
    open_order_count: int | None,
    position_qty: Decimal | None,
    cancel_count: int | None,
    replace_count: int | None,
    broker_gets_spent: int | None,
    account_gets_spent: int | None,
) -> AttemptDecision | None:
    if type(intent) is not OrderIntent:
        return _decision("INTENT_REJECTED")
    if intent.mode is not ExecutionMode.DRY_RUN:
        return _decision("MODE_REJECTED")
    if intent.instrument_id != SYMBOL:
        return _decision("SYMBOL_REJECTED")
    if intent.quantity != MAX_QTY:
        return _decision("QUANTITY_REJECTED")
    if intent.side is Side.SELL:
        return _decision("HISTORICAL_FILL_UNCONFIRMED")
    if intent.side is not Side.BUY:
        return _decision("SIDE_REJECTED")
    for label in (environment, account_namespace, campaign):
        if not _label(label):
            return _decision("ENVIRONMENT_REJECTED")
    if _STEM.fullmatch(event_stem) is None:
        return _decision("LEDGER_REJECTED")
    if now is None or session_started is None:
        return _decision("SESSION_UNVERIFIED")
    try:
        require_attended_session(session_started, now)
    except GrantError as error:
        return _decision(error.reason)
    unavailable = _unavailable(
        notional=notional,
        limit_price=limit_price,
        day_count=day_count,
        open_order_count=open_order_count,
        position_qty=position_qty,
        cancel_count=cancel_count,
        replace_count=replace_count,
        broker_gets_spent=broker_gets_spent,
        account_gets_spent=account_gets_spent,
    )
    if unavailable is not None:
        return unavailable
    assert notional is not None and limit_price is not None
    assert day_count is not None and open_order_count is not None
    assert position_qty is not None and cancel_count is not None
    assert replace_count is not None
    assert broker_gets_spent is not None and account_gets_spent is not None
    if (
        type(notional) is not Decimal
        or not notional.is_finite()
        or not 0 < notional <= MAX_NOTIONAL
    ):
        return _decision("NOTIONAL_REJECTED")
    if (
        type(limit_price) is not Decimal
        or not limit_price.is_finite()
        or not 0 < limit_price <= MAX_NOTIONAL
    ):
        return _decision("LIMIT_REJECTED")
    if day_count >= MAX_NEW_PER_DAY:
        return _decision("DAY_COUNT_REJECTED")
    if open_order_count >= MAX_OPEN:
        return _decision("OPEN_ORDER_REJECTED")
    if position_qty != 0:
        return _decision("POSITION_REJECTED")
    if cancel_count >= MAX_CANCEL_PER_DAY:
        return _decision("CANCEL_COUNT_REJECTED")
    if replace_count >= MAX_REPLACE_PER_DAY:
        return _decision("REPLACE_COUNT_REJECTED")
    if broker_gets_spent >= BROKER_GET_CEILING:
        return _decision("BROKER_BUDGET_EXHAUSTED")
    if account_gets_spent >= ACCOUNT_GET_CEILING:
        return _decision("ACCOUNT_BUDGET_EXHAUSTED")
    return None


def _unavailable(
    *,
    notional: Decimal | None,
    limit_price: Decimal | None,
    day_count: int | None,
    open_order_count: int | None,
    position_qty: Decimal | None,
    cancel_count: int | None,
    replace_count: int | None,
    broker_gets_spent: int | None,
    account_gets_spent: int | None,
) -> AttemptDecision | None:
    if notional is None:
        return _decision("NOTIONAL_UNAVAILABLE")
    if limit_price is None:
        return _decision("LIMIT_UNAVAILABLE")
    if not _count(day_count):
        return _decision("DAY_COUNT_UNAVAILABLE" if day_count is None else "DAY_COUNT_REJECTED")
    if not _count(open_order_count):
        return _decision(
            "OPEN_ORDERS_UNAVAILABLE" if open_order_count is None else "OPEN_ORDER_REJECTED"
        )
    if type(position_qty) is not Decimal or not position_qty.is_finite() or position_qty < 0:
        return _decision(
            "POSITION_UNAVAILABLE" if position_qty is None else "POSITION_REJECTED"
        )
    if not _count(cancel_count):
        return _decision(
            "CANCEL_COUNT_UNAVAILABLE" if cancel_count is None else "CANCEL_COUNT_REJECTED"
        )
    if not _count(replace_count):
        return _decision(
            "REPLACE_COUNT_UNAVAILABLE" if replace_count is None else "REPLACE_COUNT_REJECTED"
        )
    if not _count(broker_gets_spent):
        return _decision(
            "BROKER_BUDGET_UNAVAILABLE"
            if broker_gets_spent is None
            else "BROKER_BUDGET_EXHAUSTED"
        )
    if not _count(account_gets_spent):
        return _decision(
            "ACCOUNT_BUDGET_UNAVAILABLE"
            if account_gets_spent is None
            else "ACCOUNT_BUDGET_EXHAUSTED"
        )
    return None


def _count(value: int | None) -> bool:
    return type(value) is int and not isinstance(value, bool) and value >= 0


def _label(value: object) -> bool:
    return (
        type(value) is str
        and value not in _AMBIGUOUS
        and not value.startswith("live")
        and _LABEL.fullmatch(value) is not None
    )


def _event(stem: str, suffix: str) -> str:
    return f"{stem}_{suffix}"


def _filled(body: dict[str, object]) -> Decimal | None:
    """Parse one quantity. Missing or non-finite input is not zero."""
    if "filled_qty" not in body:
        return None
    raw = body.get("filled_qty")
    if type(raw) is not str or raw == "":
        return None
    try:
        number = Decimal(raw)
    except (InvalidOperation, ValueError):
        return None
    if not number.is_finite() or number < 0:
        return None
    return number


def _authorized(body: dict[str, object]) -> Decimal | None:
    raw = body.get("qty")
    if raw is None:
        return MAX_QTY
    if type(raw) is not str or raw == "":
        return None
    try:
        number = Decimal(raw)
    except (InvalidOperation, ValueError):
        return None
    if not number.is_finite() or number <= 0 or number > MAX_QTY:
        return None
    return number


def _expected_shape(expected: ExpectedCommitIdentity) -> bool:
    values = (
        expected.intent_id,
        expected.dispatch_key,
        expected.client_order_identity,
        expected.broker_client_order_id,
        expected.provider_namespace,
        expected.environment,
        expected.account_namespace,
        expected.campaign,
        expected.recovery_state,
        expected.restart_class,
    )
    if any(type(value) is not str or value == "" for value in values):
        return False
    return (
        expected.client_order_identity.startswith("coi1:")
        and expected.broker_client_order_id.startswith("lane2")
        and expected.provider_namespace == PROVIDER_NAMESPACE
        and expected.recovery_state == RecoveryState.SUBMISSION_ATTEMPTED.value
        and expected.restart_class == "RECONCILE_BEFORE_ANY_SEND"
    )


def _same_identity(stored: CorrelationRecord, expected: ExpectedCommitIdentity) -> bool:
    return (
        stored.intent_id == expected.intent_id
        and stored.dispatch_key == expected.dispatch_key
        and stored.client_order_identity == expected.client_order_identity
        and stored.broker_client_order_id == expected.broker_client_order_id
        and stored.provider_namespace == expected.provider_namespace
        and stored.environment == expected.environment
        and stored.account_namespace == expected.account_namespace
        and stored.campaign == expected.campaign
        and stored.recovery_state == expected.recovery_state
        and stored.restart_class == expected.restart_class
        and stored.authorizes_submission is False
        and stored.dispatch_eligible is False
    )


def _rollback_writer(connection: object) -> AttemptDecision | None:
    """Roll back the caller-owned writer after a refused commit. Do not close it."""
    rollback = getattr(connection, "rollback", None)
    if not callable(rollback):
        return _decision("WRITER_ROLLBACK_UNAVAILABLE")
    try:
        rollback()
    except Exception:
        return _decision("WRITER_ROLLBACK_FAILED")
    return None


def _close_reader(reader: object | None) -> AttemptDecision | None:
    if reader is None:
        return None
    close = getattr(reader, "close", None)
    if not callable(close):
        return None
    try:
        close()
    except Exception:
        return _decision("READER_CLOSE_FAILED")
    return None


class _CallerBoundary:
    """One savepoint around adapter writes. A refusal rolls it back."""

    def __init__(self, connection: object) -> None:
        self.connection = connection
        self.savepoint: object | None = None
        self.reason = "TRANSACTION_BOUNDARY_UNAVAILABLE"

    def open(self) -> bool:
        begin = getattr(self.connection, "begin_nested", None)
        if not callable(begin):
            return False
        try:
            savepoint = begin()
        except _DB_ERRORS:
            self.reason = "DATABASE_UNAVAILABLE"
            return False
        if not callable(getattr(savepoint, "commit", None)) or not callable(
            getattr(savepoint, "rollback", None)
        ):
            return False
        self.savepoint = savepoint
        return True

    def fail(self, decision: AttemptDecision) -> AttemptDecision:
        problem = self.rollback()
        return problem if problem is not None else decision

    def rollback(self) -> AttemptDecision | None:
        savepoint = self.savepoint
        self.savepoint = None
        if savepoint is None:
            return _decision(self.reason)
        rollback = getattr(savepoint, "rollback", None)
        if not callable(rollback):
            return _decision("TRANSACTION_BOUNDARY_UNAVAILABLE")
        try:
            rollback()
        except _DB_ERRORS:
            return _decision("DATABASE_UNAVAILABLE")
        return None

    def commit(self) -> AttemptDecision | None:
        savepoint = self.savepoint
        self.savepoint = None
        if savepoint is None:
            return _decision(self.reason)
        commit = getattr(savepoint, "commit", None)
        if not callable(commit):
            return _decision("TRANSACTION_BOUNDARY_UNAVAILABLE")
        try:
            commit()
        except _DB_ERRORS:
            rollback = getattr(savepoint, "rollback", None)
            if callable(rollback):
                try:
                    rollback()
                except _DB_ERRORS:
                    return _decision("DATABASE_UNAVAILABLE")
            return _decision("DATABASE_UNAVAILABLE")
        return None


def _session_start(session_id: str) -> datetime | None:
    if type(session_id) is not str or not session_id.endswith("Z"):
        return None
    try:
        parsed = datetime.fromisoformat(session_id[:-1] + "+00:00")
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed


def _decision(
    reason: str,
    *,
    recovery_state: str | None = None,
    restart_class: str | None = None,
    exclusive_attempt: str | None = None,
) -> AttemptDecision:
    return AttemptDecision(
        reason,
        recovery_state=recovery_state,
        restart_class=restart_class,
        exclusive_attempt=exclusive_attempt,
    )


def _staged(
    recovery_state: str | None,
    restart_class: str | None,
    exclusive_attempt: str | None,
    reason: str = "STAGED_UNSENT",
) -> AttemptDecision:
    return _decision(
        reason,
        recovery_state=recovery_state,
        restart_class=restart_class,
        exclusive_attempt=exclusive_attempt,
    )


def isolation_contract() -> str:
    """The caller must open the transaction at this isolation. This does not connect."""
    return ISOLATION_CONTRACT
