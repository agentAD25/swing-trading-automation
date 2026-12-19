"""Database-backed Alpaca PAPER lifecycle. Submission stays closed.

The caller owns each connection and commit. This module consumes the
integrated PAPER writer. It does not call ``record_dry_run_intent``, open a
broker socket, or treat a research candidate as an executable order.
``submit_paper_order`` remains the production stop.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Protocol

from swingtrade.alpaca_paper_attempt import submit_paper_order
from swingtrade.alpaca_paper_campaign import LIVE_HOST, MAX_SESSION_HOURS, PAPER_HOST
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_observations import FRESHNESS
from swingtrade.alpaca_paper_order_sim import (
    MAX_NEW_CAMPAIGN,
    MAX_NEW_PER_DAY,
    MAX_NOTIONAL,
    MAX_OPEN,
    MAX_POSITION,
    MAX_QTY,
    SYMBOL,
    broker_client_order_id,
)
from swingtrade.execution_ledger import LedgerConflict, LedgerRejected, LedgerUnavailable
from swingtrade.execution_ledger_paper import (
    AUTHORIZED_ENVIRONMENT,
    PaperAdmission,
    PaperIntent,
    claim_paper_attempt,
    confirm_paper_intent,
    paper_counters,
    record_paper_intent,
    record_paper_outcome,
    record_paper_submission,
)

RUNTIME_ROLE_CERTIFIED = False
APPLICATION_DATABASE = "swingtrade_receipt_dev"
TEST_DATABASE = "swingtrade_receipt_test"


class PaperLedger(Protocol):
    """The accepted PAPER writer surface. A DRY_RUN writer is not accepted."""

    def record_intent(
        self, connection: object, intent: PaperIntent, *, event_id: str
    ) -> PaperAdmission: ...

    def confirm(self, connection: object, intent_id: str, digest: str) -> PaperAdmission: ...

    def claim_attempt(
        self, connection: object, intent_id: str, *, event_id: str
    ) -> PaperAdmission: ...

    def record_submission(
        self, connection: object, intent_id: str, *, event_id: str
    ) -> PaperAdmission: ...

    def record_outcome(
        self,
        connection: object,
        intent_id: str,
        outcome: str,
        *,
        event_id: str,
        fill_quantity: Decimal | None = None,
    ) -> PaperAdmission: ...

    def counters(
        self, connection: object, campaign_id: str, session_id: str, daily_risk_id: str
    ) -> dict[str, int]: ...


class IntegratedPaperLedger:
    """Production adapter. Every call goes to ``execution_ledger_paper``."""

    def record_intent(
        self, connection: object, intent: PaperIntent, *, event_id: str
    ) -> PaperAdmission:
        return record_paper_intent(connection, intent, event_id=event_id)

    def confirm(self, connection: object, intent_id: str, digest: str) -> PaperAdmission:
        return confirm_paper_intent(connection, intent_id, digest)

    def claim_attempt(
        self, connection: object, intent_id: str, *, event_id: str
    ) -> PaperAdmission:
        return claim_paper_attempt(connection, intent_id, event_id=event_id)

    def record_submission(
        self, connection: object, intent_id: str, *, event_id: str
    ) -> PaperAdmission:
        return record_paper_submission(connection, intent_id, event_id=event_id)

    def record_outcome(
        self,
        connection: object,
        intent_id: str,
        outcome: str,
        *,
        event_id: str,
        fill_quantity: Decimal | None = None,
    ) -> PaperAdmission:
        return record_paper_outcome(
            connection,
            intent_id,
            outcome,
            event_id=event_id,
            fill_quantity=fill_quantity,
        )

    def counters(
        self, connection: object, campaign_id: str, session_id: str, daily_risk_id: str
    ) -> dict[str, int]:
        return paper_counters(connection, campaign_id, session_id, daily_risk_id)


@dataclass(frozen=True)
class ApprovedOrder:
    """Operator-approved AAPL terms. The limit price has no default."""

    symbol: str
    side: str
    quantity: Decimal
    limit_price: Decimal
    order_type: str
    time_in_force: str
    campaign_id: str
    account_id: str
    session_id: str
    host: str
    track: str = "DIRECT_AAPL"
    provenance_id: str = "direct_aapl"


@dataclass(frozen=True)
class ObservationSet:
    """Fresh broker facts supplied by the caller. This module does not fetch."""

    account_id: str
    clock_open: bool
    asset_tradable: bool
    position: Decimal
    open_orders: int
    day_count: int
    campaign_count: int
    observed_at: datetime


@dataclass(frozen=True)
class SessionFacts:
    attested: bool
    windows_identity_ok: bool
    signed_campaign_ok: bool
    started_at: datetime
    runtime_role_certified: bool


@dataclass(frozen=True)
class LifecycleResult:
    reason: str
    intent_id: str | None
    digest: str | None
    broker_client_order_id: str | None
    outcome: str
    submit_calls: int
    resubmit_permitted: bool

    @property
    def submit_permitted(self) -> bool:
        return False


def consume_research_candidate(record: Mapping[str, object]) -> None:
    """A Lane 3 research record is never an executable order."""

    classify_statsedge_handoff(record)
    raise GrantError("RESEARCH_CANDIDATE_NOT_EXECUTABLE")


def classify_statsedge_handoff(record: Mapping[str, object]) -> dict[str, object]:
    """Classify one retained StatsEdge record. Missing terms are not invented."""

    symbols = record.get("mentioned_symbols")
    symbol_list = list(symbols) if isinstance(symbols, (list, tuple)) else []
    reasons: list[str] = []
    if record.get("economic_dispatch") is not False or record.get("order_intent") != "NONE":
        reasons.append("RESEARCH_CANDIDATE_REJECTED")
    if record.get("completeness") != "COMPLETE":
        reasons.append("INSTRUCTION_INCOMPLETE")
    if record.get("handoff") is not True:
        reasons.append("HANDOFF_ABSENT")
    if len(symbol_list) != 1:
        reasons.append("SYMBOL_AMBIGUOUS")
    symbol = symbol_list[0] if len(symbol_list) == 1 else None
    if symbol is not None and symbol != SYMBOL:
        reasons.append("CAMPAIGN_SYMBOL_UNAUTHORIZED")
    if record.get("article_access") == "PAYWALL_OR_PREVIEW":
        reasons.append("SOURCE_INCOMPLETE")
    eligible = (
        not reasons
        and symbol == SYMBOL
        and record.get("completeness") == "COMPLETE"
        and record.get("handoff") is True
    )
    return {
        "record_id": record.get("record_id"),
        "received_date": record.get("received_date"),
        "mentioned_symbols": symbol_list,
        "eligible_for_paper_campaign": eligible,
        "historical_replay": True,
        "reasons": reasons or ["RESEARCH_CANDIDATE_NOT_EXECUTABLE"],
        "required_terms": [
            "authenticated_complete_instruction",
            "single_symbol",
            "side",
            "limit_price",
            "quantity",
            "campaign_symbol_authority",
        ],
    }


def statsedge_approved_order(
    record: Mapping[str, object],
    *,
    limit_price: Decimal | None,
    campaign_id: str,
    account_id: str,
    session_id: str,
) -> ApprovedOrder:
    """Admit a StatsEdge instruction only after the handoff is eligible."""

    decision = classify_statsedge_handoff(record)
    reasons = decision["reasons"]
    if isinstance(reasons, list) and "CAMPAIGN_SYMBOL_UNAUTHORIZED" in reasons:
        raise GrantError("CAMPAIGN_EXTENSION_REQUIRED")
    if decision["eligible_for_paper_campaign"] is not True:
        raise GrantError("STATSEDGE_NOT_ELIGIBLE")
    if limit_price is None:
        raise GrantError("LIMIT_PRICE_REQUIRED")
    record_id = record.get("record_id")
    if type(record_id) is not str or record_id == "":
        raise GrantError("PROVENANCE_REJECTED")
    order = ApprovedOrder(
        symbol=SYMBOL,
        side="BUY",
        quantity=MAX_QTY,
        limit_price=limit_price,
        order_type="LIMIT",
        time_in_force="DAY",
        campaign_id=campaign_id,
        account_id=account_id,
        session_id=session_id,
        host=PAPER_HOST,
        track="STATSEDGE",
        provenance_id=record_id[:32].lower(),
    )
    _require_terms(order)
    return order


def campaign_extension_proposal(symbol: str) -> dict[str, object]:
    """Propose a bounded extension. This does not authorize another symbol."""

    if symbol == SYMBOL:
        return {"required": False, "symbol": symbol, "authorized": False}
    return {
        "required": True,
        "symbol": symbol,
        "authorized": False,
        "current_campaign_symbol": SYMBOL,
        "proposal": (
            "A separate Operator campaign decision is required before any "
            f"PAPER order in {symbol}. The accepted campaign remains AAPL-only."
        ),
    }


def approved_test_order(
    *,
    limit_price: Decimal | None,
    campaign_id: str,
    account_id: str,
    session_id: str,
    symbol: str = SYMBOL,
    side: str = "BUY",
    quantity: Decimal = MAX_QTY,
    order_type: str = "LIMIT",
    time_in_force: str = "DAY",
    host: str = PAPER_HOST,
) -> ApprovedOrder:
    """Build the Monday AAPL fallback. The Operator must supply the price."""

    if limit_price is None:
        raise GrantError("LIMIT_PRICE_REQUIRED")
    order = ApprovedOrder(
        symbol=symbol,
        side=side,
        quantity=quantity,
        limit_price=limit_price,
        order_type=order_type,
        time_in_force=time_in_force,
        campaign_id=campaign_id,
        account_id=account_id,
        session_id=session_id,
        host=host,
    )
    _require_terms(order)
    return order


def economic_identity(order: ApprovedOrder) -> str:
    """Stable economic digest. A retry must reuse this identity."""

    _require_terms(order)
    payload = "|".join(
        (
            AUTHORIZED_ENVIRONMENT,
            order.track,
            order.provenance_id,
            order.campaign_id,
            order.account_id,
            order.symbol,
            order.side,
            format(order.quantity, "f"),
            format(order.limit_price, "f"),
            order.order_type,
            order.time_in_force,
        )
    )
    return hashlib.sha256(payload.encode("ascii")).hexdigest()


def identities(order: ApprovedOrder) -> tuple[PaperIntent, str, str]:
    """Return the PAPER intent, writer client id, and Alpaca client-order id."""

    digest = economic_identity(order)
    intent_id = _token("intent", digest)
    writer_client = _token("client", digest)
    broker_id = broker_client_order_id(digest)
    intent = PaperIntent(
        intent_id=intent_id,
        decision_id=_token("decision", digest),
        instrument_id=_token("instr", digest),
        symbol=order.symbol,
        side=order.side,
        quantity=order.quantity,
        limit_price=order.limit_price,
        client_order_id=writer_client,
        campaign_id=_token("campaign", order.campaign_id),
        campaign_binding=hashlib.sha256(order.campaign_id.encode()).hexdigest(),
        account_namespace=_token("account", order.account_id),
        account_binding=hashlib.sha256(order.account_id.encode()).hexdigest(),
        session_id=_token("session", order.session_id),
        daily_risk_id=_token("risk", digest),
        correlation_id=_token("corr", digest),
        environment=AUTHORIZED_ENVIRONMENT,
    )
    return intent, digest, broker_id


def require_prerequisites(
    order: ApprovedOrder,
    session: SessionFacts,
    observed: ObservationSet,
    *,
    now: datetime,
) -> None:
    """Refuse stale, mismatched, or over-limit facts before any persist."""

    _require_terms(order)
    if order.host == LIVE_HOST or order.host != PAPER_HOST:
        raise GrantError("LIVE_HOST_DENIED" if order.host == LIVE_HOST else "HOST_DENIED")
    if not session.signed_campaign_ok:
        raise GrantError("SIGNED_AUTHORIZATION_ABSENT")
    if not session.windows_identity_ok:
        raise GrantError("WINDOWS_IDENTITY_MISMATCH")
    if not session.attested:
        raise GrantError("SESSION_UNATTESTED")
    if now - session.started_at > timedelta(hours=MAX_SESSION_HOURS):
        raise GrantError("SESSION_EXPIRED")
    if not session.runtime_role_certified:
        raise GrantError("RUNTIME_ROLE_UNCERTIFIED")
    if observed.account_id != order.account_id:
        raise GrantError("ACCOUNT_MISMATCH")
    if now - observed.observed_at > FRESHNESS or observed.observed_at > now + FRESHNESS:
        raise GrantError("OBSERVATION_STALE")
    if not observed.clock_open or not observed.asset_tradable:
        raise GrantError("MARKET_NOT_TRADABLE")
    if observed.open_orders >= MAX_OPEN:
        raise GrantError("OPEN_ORDER_LIMIT")
    if observed.day_count >= MAX_NEW_PER_DAY or observed.campaign_count >= MAX_NEW_CAMPAIGN:
        raise GrantError("RISK_LIMIT_EXHAUSTED")
    if observed.position + order.quantity > MAX_POSITION:
        raise GrantError("POSITION_LIMIT")
    if order.quantity * order.limit_price > MAX_NOTIONAL:
        raise GrantError("NOTIONAL_LIMIT")


def operational_order_gate() -> None:
    """Production dispatch stays closed. Arguments cannot open it."""

    submit_paper_order()


def rehearse_broker_outcome(
    transport: Callable[[dict[str, str]], Mapping[str, object]],
    *,
    broker_client_order_id: str,
    prior_outcome: str | None = None,
) -> LifecycleResult:
    """One offline fixture exchange. An ambiguous result is not retried."""

    if prior_outcome in {"UNKNOWN", "ACKNOWLEDGED", "FILL", "REJECTED"}:
        return LifecycleResult(
            "AMBIGUOUS_RESULT_NO_RESUBMIT",
            None,
            None,
            broker_client_order_id,
            prior_outcome,
            0,
            False,
        )
    try:
        response = transport({"client_order_id": broker_client_order_id})
    except TimeoutError:
        return LifecycleResult(
            "BROKER_OUTCOME_UNKNOWN",
            None,
            None,
            broker_client_order_id,
            "UNKNOWN",
            1,
            False,
        )
    outcome, _fill = _classify(response)
    return LifecycleResult(
        outcome,
        None,
        None,
        broker_client_order_id,
        outcome,
        1,
        False,
    )


def run_lifecycle(
    order: ApprovedOrder,
    session: SessionFacts,
    observed: ObservationSet,
    ledger: PaperLedger,
    *,
    now: datetime,
    open_writer: Callable[[], object],
    open_reader: Callable[[], object],
    commit: Callable[[object], None],
    transport: Callable[[dict[str, str]], Mapping[str, object]] | None = None,
    prior_outcome: str | None = None,
) -> LifecycleResult:
    """Persist, confirm, and stop before any broker POST while the gate is closed."""

    intent, digest, broker_id = identities(order)
    if prior_outcome in {"UNKNOWN", "ACKNOWLEDGED", "FILL", "REJECTED"}:
        return LifecycleResult(
            "AMBIGUOUS_RESULT_NO_RESUBMIT",
            intent.intent_id,
            digest,
            broker_id,
            prior_outcome,
            0,
            False,
        )
    require_prerequisites(order, session, observed, now=now)
    writer = open_writer()
    try:
        admission = ledger.record_intent(
            writer, intent, event_id=_token("admit", digest)
        )
        commit(writer)
    except LedgerConflict:
        raise GrantError("ECONOMIC_IDENTITY_CONFLICT") from None
    except (LedgerRejected, LedgerUnavailable):
        raise GrantError("INTENT_PERSIST_FAILED") from None
    if admission.authorizes_submission:
        raise GrantError("WRITER_AUTHORIZATION_REJECTED")
    reader = open_reader()
    try:
        confirmed = ledger.confirm(reader, intent.intent_id, digest)
    except (LedgerConflict, LedgerRejected, LedgerUnavailable):
        raise GrantError("COMMIT_UNCONFIRMED") from None
    if confirmed.intent_id != intent.intent_id:
        raise GrantError("COMMIT_UNCONFIRMED")
    if not admission.inserted:
        return LifecycleResult(
            "ECONOMIC_REPLAY",
            intent.intent_id,
            digest,
            broker_id,
            confirmed.outcome,
            0,
            False,
        )
    attempt_writer = open_writer()
    claimed = ledger.claim_attempt(
        attempt_writer, intent.intent_id, event_id=_token("claim", digest)
    )
    commit(attempt_writer)
    if not claimed.inserted:
        raise GrantError("EXCLUSIVE_ATTEMPT_COLLISION")
    confirm_reader = open_reader()
    ledger.confirm(confirm_reader, intent.intent_id, digest)
    try:
        operational_order_gate()
    except GrantError as error:
        return LifecycleResult(
            error.reason,
            intent.intent_id,
            digest,
            broker_id,
            "NONE",
            0,
            False,
        )
    if transport is None:
        raise GrantError("TRANSPORT_ABSENT")
    submission = open_writer()
    ledger.record_submission(
        submission, intent.intent_id, event_id=_token("submit", digest)
    )
    commit(submission)
    calls = 0
    try:
        calls = 1
        response = transport(
            {
                "client_order_id": broker_id,
                "symbol": order.symbol,
                "qty": "1",
                "side": "buy",
                "type": "limit",
                "time_in_force": "day",
                "limit_price": format(order.limit_price, "f"),
            }
        )
    except TimeoutError:
        _record(ledger, open_writer, commit, intent.intent_id, digest, "UNKNOWN")
        return LifecycleResult(
            "BROKER_OUTCOME_UNKNOWN",
            intent.intent_id,
            digest,
            broker_id,
            "UNKNOWN",
            calls,
            False,
        )
    outcome, fill = _classify(response)
    _record(ledger, open_writer, commit, intent.intent_id, digest, outcome, fill)
    return LifecycleResult(
        outcome,
        intent.intent_id,
        digest,
        broker_id,
        outcome,
        calls,
        False,
    )


def _record(
    ledger: PaperLedger,
    open_writer: Callable[[], object],
    commit: Callable[[object], None],
    intent_id: str,
    digest: str,
    outcome: str,
    fill: Decimal | None = None,
) -> None:
    writer = open_writer()
    stored = outcome if outcome in {"UNKNOWN", "ACKNOWLEDGED", "FILL"} else "UNKNOWN"
    ledger.record_outcome(
        writer,
        intent_id,
        stored,
        event_id=_token("out", digest),
        fill_quantity=fill if stored == "FILL" else None,
    )
    commit(writer)


def _classify(response: Mapping[str, object]) -> tuple[str, Decimal | None]:
    status = response.get("status")
    filled = response.get("filled_qty")
    if status in {"rejected", "canceled"}:
        return "REJECTED", None
    if status == "filled" or filled in {"1", 1, Decimal("1")}:
        return "FILL", Decimal("1")
    if status == "partially_filled":
        quantity = Decimal(str(filled)) if filled is not None else Decimal("0")
        if quantity <= 0:
            return "UNKNOWN", None
        return "FILL", quantity
    if status in {"accepted", "new", "pending_new"}:
        return "ACKNOWLEDGED", None
    return "UNKNOWN", None


def _require_terms(order: ApprovedOrder) -> None:
    if order.track not in {"DIRECT_AAPL", "STATSEDGE"}:
        raise GrantError("TRACK_REJECTED")
    if order.track == "DIRECT_AAPL" and order.provenance_id != "direct_aapl":
        raise GrantError("PROVENANCE_REJECTED")
    if order.track == "STATSEDGE" and (
        order.provenance_id in {"", "direct_aapl"}
        or not order.provenance_id.isalnum()
        or order.provenance_id != order.provenance_id.lower()
    ):
        raise GrantError("PROVENANCE_REJECTED")
    if order.symbol != SYMBOL:
        raise GrantError("UNSUPPORTED_SYMBOL")
    if order.side != "BUY":
        raise GrantError("SHORT_SALE_DENIED")
    if order.quantity != MAX_QTY:
        raise GrantError("QUANTITY_REJECTED")
    if order.order_type != "LIMIT" or order.time_in_force != "DAY":
        raise GrantError("ORDER_TYPE_REJECTED")
    if order.limit_price <= 0 or order.limit_price > MAX_NOTIONAL:
        raise GrantError("LIMIT_PRICE_REJECTED")
    if order.host != PAPER_HOST:
        raise GrantError("LIVE_HOST_DENIED" if order.host == LIVE_HOST else "HOST_DENIED")


def _token(prefix: str, material: str) -> str:
    digest = hashlib.sha256(f"{prefix}:{material}".encode()).hexdigest()
    return f"{prefix[0]}{digest[:20]}"
