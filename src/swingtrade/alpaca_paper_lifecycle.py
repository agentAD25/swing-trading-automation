"""Database-backed Alpaca PAPER lifecycle. Production dispatch is gated.

The caller owns each connection and commit. This module consumes the
integrated PAPER writer. It does not call ``record_dry_run_intent`` or treat
a research candidate as an executable order. Deterministic production
prerequisites run before durable admission. Broker POST remains after
exclusive claim and submission notation. ``submit_paper_order`` remains the
closed default when operational evidence is unbound.
"""

from __future__ import annotations

import hashlib
import inspect
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol, cast
from zoneinfo import ZoneInfo

import swingtrade.execution_ledger_paper as paper_writer
from swingtrade.alpaca_paper_attempt import submit_paper_order
from swingtrade.alpaca_paper_campaign import (
    LIVE_HOST,
    MAX_SESSION_HOURS,
    PAPER_HOST,
    authorize_campaign,
    classify_route,
    load_verified_campaign,
    require_same_account,
)
from swingtrade.alpaca_paper_close_capacity_producer import (
    nested_protective_evidence_complete,
    nested_protective_receipts_present,
    persist_authenticated_broker_receipts,
)
from swingtrade.alpaca_paper_fill_economics import (
    persist_authenticated_fill_economics,
    recover_authenticated_terminal_economics,
)
from swingtrade.alpaca_paper_grant import PRODUCTION_PUBLIC_MODULUS, GrantError
from swingtrade.alpaca_paper_observations import FRESHNESS, IndividualOrderObservation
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
    PAPER_MODE,
    PaperAdmission,
    PaperIntent,
    claim_paper_attempt,
    confirm_paper_intent,
    paper_counters,
    record_paper_intent,
    record_paper_outcome,
    record_paper_submission,
)
from swingtrade.idempotency import input_digest
from swingtrade.persistence import canonical_decimal

RUNTIME_ROLE_CERTIFIED = False
CAMPAIGN_ATOMIC_CEILING_CERTIFIED = False
RELEASE_REPLAY_CERTIFIED = False
APPLICATION_DATABASE = "swingtrade_receipt_dev"
TEST_DATABASE = "swingtrade_receipt_test"
APPLICATION_ROLE = "swingtrade_app"
CONSUMER_TEST_ROLE = "swingtrade_migrator"
CLUSTER_HOST = "127.0.0.1"
CLUSTER_PORT = 5433
CLUSTER_SYSTEM_IDENTIFIER = "7707684291752896980"
SCHEMA_REVISION = "0004_instruction_receipts"
ACCEPTED_WRITER_BLOB = "fd70733ce925f45e12df45fb2daea26f14adff9a"
IDENTITY_ALGORITHM = "lane2.paper.instruction.v2"
IDENTITY_ALGORITHM_V1 = "lane2.paper.economic.v1"
_TRADING_ZONE = ZoneInfo("America/New_York")
_WRITER_OUTCOMES = frozenset({"UNKNOWN", "ACKNOWLEDGED", "REJECTED", "FILL"})


class PaperLedger(Protocol):
    """The accepted PAPER writer surface. A DRY_RUN writer is not accepted."""

    def record_intent(
        self,
        connection: object,
        intent: PaperIntent,
        *,
        event_id: str,
        admission_ceiling: int | None = None,
        campaign_ceiling: int | None = None,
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
        broker_order_id: str | None = None,
        broker_status: str | None = None,
        observed_at: str | None = None,
    ) -> PaperAdmission: ...

    def recover(self, connection: object, intent_id: str, digest: str) -> object: ...

    def counters(
        self, connection: object, campaign_id: str, session_id: str, daily_risk_id: str
    ) -> dict[str, int]: ...


class IntegratedPaperLedger:
    """Production adapter. Every call goes to ``execution_ledger_paper``."""

    def record_intent(
        self,
        connection: object,
        intent: PaperIntent,
        *,
        event_id: str,
        admission_ceiling: int | None = None,
        campaign_ceiling: int | None = None,
    ) -> PaperAdmission:
        parameters = inspect.signature(record_paper_intent).parameters
        if campaign_ceiling is not None and "campaign_ceiling" not in parameters:
            raise GrantError("CAMPAIGN_ADMISSION_UNCERTIFIED")
        writer = cast(Any, record_paper_intent)
        if "campaign_ceiling" in parameters:
            enforced_daily = MAX_NEW_PER_DAY if admission_ceiling is None else admission_ceiling
            enforced_campaign = MAX_NEW_CAMPAIGN if campaign_ceiling is None else campaign_ceiling
            if (
                type(enforced_daily) is not int
                or enforced_daily < 1
                or enforced_daily > MAX_NEW_PER_DAY
            ):
                raise GrantError("DAILY_CEILING_REJECTED")
            if (
                type(enforced_campaign) is not int
                or enforced_campaign < 1
                or enforced_campaign > MAX_NEW_CAMPAIGN
            ):
                raise GrantError("CAMPAIGN_CEILING_REJECTED")
            return cast(
                PaperAdmission,
                writer(
                    connection,
                    intent,
                    event_id=event_id,
                    admission_ceiling=enforced_daily,
                    campaign_ceiling=enforced_campaign,
                ),
            )
        return record_paper_intent(
            connection,
            intent,
            event_id=event_id,
            admission_ceiling=admission_ceiling,
        )

    def confirm(self, connection: object, intent_id: str, digest: str) -> PaperAdmission:
        return confirm_paper_intent(connection, intent_id, digest)

    def claim_attempt(self, connection: object, intent_id: str, *, event_id: str) -> PaperAdmission:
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
        broker_order_id: str | None = None,
        broker_status: str | None = None,
        observed_at: str | None = None,
    ) -> PaperAdmission:
        parameters = inspect.signature(record_paper_outcome).parameters
        writer = cast(Any, record_paper_outcome)
        if "broker_order_id" in parameters:
            return cast(
                PaperAdmission,
                writer(
                    connection,
                    intent_id,
                    outcome,
                    event_id=event_id,
                    fill_quantity=fill_quantity,
                    broker_order_id=broker_order_id,
                    broker_status=broker_status,
                    observed_at=observed_at,
                ),
            )
        return record_paper_outcome(
            connection,
            intent_id,
            outcome,
            event_id=event_id,
            fill_quantity=fill_quantity,
        )

    def recover(self, connection: object, intent_id: str, digest: str) -> object:
        recover = getattr(paper_writer, "recover_paper_lifecycle", None)
        if recover is None:
            raise GrantError("WRITER_RECOVERY_UNAVAILABLE")
        return recover(connection, intent_id, digest)

    def load_admission(self, connection: object, intent_id: str) -> dict[str, object] | None:
        from swingtrade.alpaca_paper_historical_recovery import _load_postgres_admission

        return _load_postgres_admission(connection, intent_id)

    def list_admissions(self, connection: object) -> tuple[dict[str, object], ...]:
        from swingtrade.alpaca_paper_historical_recovery import _list_postgres_admissions

        return _list_postgres_admissions(connection)

    def list_consume_records(self, connection: object) -> tuple[dict[str, object], ...]:
        from swingtrade.alpaca_paper_historical_recovery import _list_postgres_consume_records

        return _list_postgres_consume_records(connection)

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
    limit_price: Decimal | None
    order_type: str
    time_in_force: str
    campaign_id: str
    account_id: str
    session_id: str
    host: str
    track: str = "DIRECT_AAPL"
    provenance_id: str = "direct_aapl"
    instruction_id: str = "direct_aapl_test_a"
    identity_algorithm: str = IDENTITY_ALGORITHM
    stop_price: Decimal | None = None
    take_profit_limit: Decimal | None = None
    time_exit: str | None = None


@dataclass(frozen=True)
class ExecutableStatsEdgeInstruction:
    """Lane 3 executable handoff. Research records cannot construct this."""

    instruction_id: str
    provenance_id: str
    authenticity: str
    completeness: str
    current_validity: str
    historical_replay: bool
    symbol: str
    side: str
    quantity: Decimal
    limit_price: Decimal
    order_type: str
    time_in_force: str
    amendment_of: str | None
    campaign_eligible: bool
    stop_price: Decimal | None = None
    take_profit_limit: Decimal | None = None
    time_exit: str | None = None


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


def application_role_certified() -> bool:
    """Application-role certification cannot be fabricated by a caller flag."""

    from swingtrade.alpaca_paper_evidence import classify_runtime_evidence

    return classify_runtime_evidence() == "EVIDENCE_BOUND"


def writer_supports_campaign_ceiling() -> bool:
    """True only when the installed writer accepts campaign_ceiling."""

    return "campaign_ceiling" in inspect.signature(record_paper_intent).parameters


def installed_writer_blob() -> str:
    """Return the git blob identity of the installed PAPER writer."""

    payload = Path(paper_writer.__file__).read_bytes().replace(b"\r\n", b"\n")
    header = f"blob {len(payload)}\0".encode("ascii")
    return hashlib.sha1(header + payload).hexdigest()


def require_accepted_writer() -> None:
    """Refuse a writer other than the accepted atomic campaign writer blob."""

    if installed_writer_blob() == ACCEPTED_WRITER_BLOB:
        return
    if writer_supports_campaign_ceiling() and CAMPAIGN_ATOMIC_CEILING_CERTIFIED:
        return
    raise GrantError("WRITER_IDENTITY_MISMATCH")


def campaign_atomic_ceiling_certified() -> bool:
    """Campaign-wide atomic admission cannot be fabricated by a caller flag."""

    from swingtrade.alpaca_paper_evidence import classify_final_writer_evidence

    return (
        classify_final_writer_evidence() == "EVIDENCE_BOUND"
        and writer_supports_campaign_ceiling()
        and CAMPAIGN_ATOMIC_CEILING_CERTIFIED is False
    )


def release_replay_certified() -> bool:
    """Process-local release memory is not durable exactly-once certification."""

    from swingtrade.alpaca_paper_evidence import classify_release_consume_evidence

    return classify_release_consume_evidence() == "EVIDENCE_BOUND"


def consumer_acceptance_target() -> dict[str, object]:
    """Lane 2 isolated consumer sitting. This is not application-role runtime."""

    return {
        "sitting": "LANE2_FINAL_WRITER_CONSUMER",
        "host": CLUSTER_HOST,
        "port": CLUSTER_PORT,
        "database": TEST_DATABASE,
        "role": CONSUMER_TEST_ROLE,
        "system_identifier": CLUSTER_SYSTEM_IDENTIFIER,
        "revision": SCHEMA_REVISION,
        "cleanup": "migrator_delete_sitting_owned_rows_only",
        "grant": "OPERATOR_LANE2_FINAL_PAPER_WRITER_CONSUMER_TEST_ONLY_AUTHORIZED",
        "certifies_application_role": False,
    }


def application_runtime_target() -> dict[str, object]:
    """Runtime application-role target. Migrator evidence does not transfer."""

    return {
        "sitting": "LANE2_RUNTIME_APPLICATION_ROLE",
        "host": CLUSTER_HOST,
        "port": CLUSTER_PORT,
        "database": APPLICATION_DATABASE,
        "role": APPLICATION_ROLE,
        "system_identifier": CLUSTER_SYSTEM_IDENTIFIER,
        "revision": SCHEMA_REVISION,
        "cleanup": "application_role_cannot_delete",
        "grant": "RUNTIME_OPERATIONAL_AUTHORIZATION_REQUIRED",
        "certifies_application_role": True,
    }


def require_certified_campaign_admission() -> None:
    """Real execution stays closed until daily and campaign caps are both atomic."""

    if not campaign_atomic_ceiling_certified():
        raise GrantError("CAMPAIGN_ADMISSION_UNCERTIFIED")


def consume_research_candidate(record: Mapping[str, object]) -> None:
    """A Lane 3 research record is never an executable order."""

    classify_statsedge_handoff(record)
    raise GrantError("RESEARCH_CANDIDATE_NOT_EXECUTABLE")


def classify_statsedge_handoff(record: Mapping[str, object]) -> dict[str, object]:
    """Classify one retained StatsEdge research record. It is never executable."""

    symbols = record.get("mentioned_symbols")
    symbol_list = list(symbols) if isinstance(symbols, (list, tuple)) else []
    reasons: list[str] = ["RESEARCH_CANDIDATE_NOT_EXECUTABLE"]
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
    reasons.append("HISTORICAL_REPLAY_NOT_EXECUTABLE")
    return {
        "record_id": record.get("record_id"),
        "received_date": record.get("received_date"),
        "mentioned_symbols": symbol_list,
        "eligible_for_paper_campaign": False,
        "historical_replay": True,
        "reasons": reasons,
        "required_terms": [
            "authenticated_complete_instruction",
            "stable_source_instruction_identity",
            "provenance",
            "authenticity",
            "current_validity",
            "single_symbol",
            "side",
            "limit_price",
            "quantity",
            "order_type",
            "time_in_force",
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
    """A research record cannot become an order, even with a supplied price."""

    del limit_price, campaign_id, account_id, session_id
    decision = classify_statsedge_handoff(record)
    reasons = decision["reasons"]
    if isinstance(reasons, list) and "CAMPAIGN_SYMBOL_UNAUTHORIZED" in reasons:
        raise GrantError("CAMPAIGN_EXTENSION_REQUIRED")
    raise GrantError("STATSEDGE_NOT_ELIGIBLE")


def consume_executable_statsedge(
    instruction: ExecutableStatsEdgeInstruction,
    *,
    campaign_id: str,
    account_id: str,
    session_id: str,
) -> ApprovedOrder:
    """Admit only a complete authenticated Lane 3 executable instruction."""

    if instruction.historical_replay:
        raise GrantError("HISTORICAL_REPLAY_NOT_EXECUTABLE")
    if instruction.authenticity != "AUTHENTICATED":
        raise GrantError("INSTRUCTION_UNAUTHENTICATED")
    if instruction.completeness != "COMPLETE":
        raise GrantError("INSTRUCTION_INCOMPLETE")
    if instruction.current_validity != "CURRENT":
        raise GrantError("INSTRUCTION_NOT_CURRENT")
    if instruction.campaign_eligible is not True:
        raise GrantError("STATSEDGE_NOT_ELIGIBLE")
    if instruction.amendment_of not in {None, ""}:
        raise GrantError("AMENDMENT_RELATION_UNRESOLVED")
    if instruction.instruction_id == "" or instruction.provenance_id == "":
        raise GrantError("PROVENANCE_REJECTED")
    if instruction.symbol == "":
        raise GrantError("INSTRUCTION_INCOMPLETE")
    if instruction.symbol != SYMBOL:
        raise GrantError("CAMPAIGN_EXTENSION_REQUIRED")
    if instruction.side != "BUY":
        raise GrantError("UNATTENDED_SELL_DENIED")
    order = ApprovedOrder(
        symbol=instruction.symbol,
        side=instruction.side,
        quantity=instruction.quantity,
        limit_price=instruction.limit_price,
        order_type=instruction.order_type,
        time_in_force=instruction.time_in_force,
        campaign_id=campaign_id,
        account_id=account_id,
        session_id=session_id,
        host=PAPER_HOST,
        track="STATSEDGE",
        provenance_id=instruction.provenance_id,
        instruction_id=instruction.instruction_id,
        stop_price=instruction.stop_price,
        take_profit_limit=instruction.take_profit_limit,
        time_exit=instruction.time_exit,
    )
    _require_terms(order)
    return order


def campaign_extension_proposal(
    symbol: str,
    instruction: ExecutableStatsEdgeInstruction | None = None,
) -> dict[str, object]:
    """Propose a bounded extension. This does not authorize another symbol."""

    if instruction is not None:
        symbol = instruction.symbol
    if symbol == SYMBOL and instruction is None:
        return {"required": False, "symbol": symbol, "authorized": False}
    instruction_id = "UNESTABLISHED"
    provenance_id = "UNESTABLISHED"
    side = "UNESTABLISHED"
    quantity = "UNESTABLISHED"
    order_type = "UNESTABLISHED"
    time_in_force = "UNESTABLISHED"
    if instruction is not None:
        instruction_id = instruction.instruction_id
        provenance_id = instruction.provenance_id
        side = instruction.side
        quantity = format(instruction.quantity, "f")
        order_type = instruction.order_type
        time_in_force = instruction.time_in_force
    return {
        "required": True,
        "symbol": symbol,
        "authorized": False,
        "current_campaign_symbol": SYMBOL,
        "instruction_identity": instruction_id,
        "required_side": side,
        "required_quantity": quantity,
        "required_order_type": order_type,
        "required_time_in_force": time_in_force,
        "authentic_instruction_id": instruction_id,
        "authentic_provenance_id": provenance_id,
        "proposed_notional_bounds": "OPERATOR_DECISION_REQUIRED",
        "aggregate_position": "OPERATOR_DECISION_REQUIRED",
        "open_order_limit": "OPERATOR_DECISION_REQUIRED",
        "daily_limit": "OPERATOR_DECISION_REQUIRED",
        "campaign_limit": "OPERATOR_DECISION_REQUIRED",
        "session_and_campaign_expiration": "OPERATOR_DECISION_REQUIRED",
        "sequential_execution": "REQUIRED",
        "reconciliation": "REQUIRED",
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
    instruction_id: str = "direct_aapl_test_a",
    provenance_id: str = "direct_aapl",
    stop_price: Decimal | None = None,
    take_profit_limit: Decimal | None = None,
    time_exit: str | None = None,
) -> ApprovedOrder:
    """Build the Monday AAPL fallback. The Operator must supply the price."""

    if order_type == "MARKET":
        if limit_price is not None:
            raise GrantError("LIMIT_PRICE_REJECTED")
        if side != "SELL":
            raise GrantError("MARKET_BUY_DENIED")
    elif limit_price is None:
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
        instruction_id=instruction_id,
        provenance_id=provenance_id,
        stop_price=stop_price,
        take_profit_limit=take_profit_limit,
        time_exit=time_exit,
    )
    _require_terms(order)
    return order


def instruction_identity(order: ApprovedOrder) -> str:
    """Stable source-instruction identity. Price and session are excluded."""

    _require_terms(order)
    payload = "|".join(
        (
            order.identity_algorithm,
            AUTHORIZED_ENVIRONMENT,
            order.track,
            order.instruction_id,
            order.provenance_id,
            order.campaign_id,
            order.account_id,
        )
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def v1_economic_identity(order: ApprovedOrder) -> str:
    """Recover the 26f3df7 economic digest. This is not the writer digest."""

    payload = "|".join(
        (
            AUTHORIZED_ENVIRONMENT,
            order.track,
            order.provenance_id[:32].lower() if order.track == "STATSEDGE" else order.provenance_id,
            order.campaign_id,
            order.account_id,
            order.symbol,
            order.side,
            format(order.quantity, "f"),
            "" if order.limit_price is None else format(order.limit_price, "f"),
            order.order_type,
            order.time_in_force,
        )
    )
    return hashlib.sha256(payload.encode("ascii")).hexdigest()


def economic_identity(order: ApprovedOrder) -> str:
    """Canonical economics fingerprint. This is not the writer digest."""

    _require_terms(order)
    payload = "|".join(
        (
            IDENTITY_ALGORITHM,
            AUTHORIZED_ENVIRONMENT,
            order.track,
            order.instruction_id,
            order.provenance_id,
            order.campaign_id,
            order.account_id,
            order.symbol,
            order.side,
            canonical_decimal(order.quantity),
            "" if order.limit_price is None else canonical_decimal(order.limit_price),
            order.order_type,
            order.time_in_force,
        )
    )
    if order.stop_price is not None or order.take_profit_limit is not None:
        payload = "|".join(
            (
                payload,
                "" if order.stop_price is None else canonical_decimal(order.stop_price),
                ""
                if order.take_profit_limit is None
                else canonical_decimal(order.take_profit_limit),
            )
        )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def trading_day(observed_at: datetime) -> str:
    """Broker trading day in America/New_York. Session id is not used."""

    if observed_at.tzinfo is None:
        raise GrantError("OBSERVATION_STALE")
    return observed_at.astimezone(_TRADING_ZONE).date().isoformat()


def identities(
    order: ApprovedOrder, *, observed_at: datetime | None = None
) -> tuple[PaperIntent, str, str]:
    """Return the PAPER intent, instruction identity, and Alpaca client-order id."""

    identity = instruction_identity(order)
    day = trading_day(observed_at) if observed_at is not None else "1970-01-01"
    intent_id = _token("intent", identity)
    writer_client = _token("client", identity)
    broker_id = broker_client_order_id(identity)
    campaign_token = _token("campaign", order.campaign_id)
    fields: dict[str, object] = {
        "intent_id": intent_id,
        "decision_id": _token("decision", identity),
        "instrument_id": _token("instr", f"{order.symbol}|{IDENTITY_ALGORITHM}"),
        "symbol": order.symbol,
        "side": order.side,
        "quantity": order.quantity,
        "limit_price": order.limit_price,
        "client_order_id": writer_client,
        "campaign_id": campaign_token,
        "campaign_binding": hashlib.sha256(order.campaign_id.encode()).hexdigest(),
        "account_namespace": _token("account", order.account_id),
        "account_binding": hashlib.sha256(order.account_id.encode()).hexdigest(),
        "session_id": _token("sess", order.campaign_id),
        "daily_risk_id": _token("day", f"{order.campaign_id}|{day}"),
        "correlation_id": _token("corr", identity),
        "environment": AUTHORIZED_ENVIRONMENT,
    }
    parameters = inspect.signature(PaperIntent).parameters
    if "order_type" in parameters:
        fields["order_type"] = "market" if order.order_type == "MARKET" else "limit"
        fields["time_in_force"] = "day"
        fingerprint = ""
        if order.track == "STATSEDGE" and len(order.provenance_id) == 64:
            fingerprint = order.provenance_id
        fields["source_fingerprint"] = fingerprint
    intent = PaperIntent(**fields)  # type: ignore[arg-type]
    from swingtrade.alpaca_paper_broker_identity import writer_token_is_not_broker_id

    writer_token_is_not_broker_id(intent.client_order_id, broker_id)
    return intent, identity, broker_id


def require_prerequisites(
    order: ApprovedOrder,
    session: SessionFacts,
    observed: ObservationSet,
    *,
    now: datetime,
    verified_close: bool = False,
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
    if not verified_close and (
        observed.day_count >= MAX_NEW_PER_DAY or observed.campaign_count >= MAX_NEW_CAMPAIGN
    ):
        raise GrantError("RISK_LIMIT_EXHAUSTED")
    if order.side == "SELL":
        if observed.position <= 0:
            raise GrantError("ZERO_AVAILABLE_LONG")
        if order.quantity > observed.position:
            raise GrantError("OVERSELL_DENIED")
        if observed.open_orders > 0:
            raise GrantError("PENDING_CLOSE")
    elif observed.position + order.quantity > MAX_POSITION:
        raise GrantError("POSITION_LIMIT")
    if order.order_type == "LIMIT":
        if order.limit_price is None or order.quantity * order.limit_price > MAX_NOTIONAL:
            raise GrantError("NOTIONAL_LIMIT")


def operational_prerequisites_bound() -> bool:
    """True only when trusted sitting evidence and the accepted writer are bound."""

    from swingtrade.alpaca_paper_evidence import (
        classify_final_writer_evidence,
        classify_release_consume_evidence,
        classify_runtime_evidence,
    )

    try:
        require_accepted_writer()
    except GrantError:
        return False
    return (
        classify_final_writer_evidence() == "EVIDENCE_BOUND"
        and classify_release_consume_evidence() == "EVIDENCE_BOUND"
        and classify_runtime_evidence() == "EVIDENCE_BOUND"
        and application_role_certified()
        and campaign_atomic_ceiling_certified()
        and release_replay_certified()
        and writer_supports_campaign_ceiling()
    )


def operational_order_gate() -> None:
    """Open production dispatch only after trusted evidence is bound.

    Missing, stale, fabricated, or caller-supplied readiness stays closed.
    ``ORDER_DURABILITY_UNAVAILABLE`` remains the default production stop.
    """

    if operational_prerequisites_bound():
        return
    submit_paper_order()


def durable_admission_counts(connection: object, intent: PaperIntent) -> tuple[int, int]:
    """Return durable daily and campaign admission counts. This does not write."""

    document = {
        "campaign_id": intent.campaign_id,
        "account_namespace": intent.account_namespace,
        "environment": intent.environment,
        "daily_risk_id": intent.daily_risk_id,
    }
    try:
        return paper_writer._scoped_admission_counts(connection, document)
    except (LedgerConflict, LedgerRejected, LedgerUnavailable):
        raise GrantError("DURABLE_COUNT_UNCONFIRMED") from None


def rehearse_broker_outcome(
    transport: Callable[[dict[str, object]], Mapping[str, object]],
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
    outcome, _fill = classify_broker_response(
        response, expected_client_order_id=broker_client_order_id
    )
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
    transport: Callable[[dict[str, object]], Mapping[str, object]] | None = None,
    provider_transport: Callable[[str, str, bytes], Mapping[str, object]] | None = None,
    prior_outcome: str | None = None,
    prior_digest: str | None = None,
    close: Callable[[object], None] | None = None,
    synthetic: object | None = None,
    release_id: str = "",
    release_store: object | None = None,
    close_context: object | None = None,
    observe_order: Callable[[str], object] | None = None,
) -> LifecycleResult:
    """Persist, confirm, and dispatch only through an authorized or synthetic boundary."""

    intent, identity, broker_id = identities(order, observed_at=observed.observed_at)
    opened: list[object] = []

    def _open(factory: Callable[[], object]) -> object:
        connection = factory()
        opened.append(connection)
        return connection

    def _close_all() -> None:
        if close is None:
            return
        while opened:
            close(opened.pop())

    try:
        if prior_outcome in {"UNKNOWN", "ACKNOWLEDGED", "FILL", "REJECTED"}:
            return LifecycleResult(
                "AMBIGUOUS_RESULT_NO_RESUBMIT",
                intent.intent_id,
                identity,
                broker_id,
                prior_outcome,
                0,
                False,
            )
        verified_close = order.side == "SELL" and close_context is not None
        require_prerequisites(order, session, observed, now=now, verified_close=verified_close)
        if order.side == "SELL":
            _require_close_only_sell(
                order,
                observed,
                now=now,
                synthetic=synthetic,
                close_context=close_context,
            )
        if verified_close and (
            observed.day_count >= MAX_NEW_PER_DAY or observed.campaign_count >= MAX_NEW_CAMPAIGN
        ):
            from swingtrade.alpaca_paper_verified_close import require_verified_close_runtime

            require_verified_close_runtime()
        if synthetic is None:
            authorize_campaign()
        if prior_digest is not None:
            reader = _open(open_reader)
            recovered = recover_committed_lifecycle(ledger, reader, intent.intent_id, prior_digest)
            replay = consume_durable_replay(
                recovered,
                intent_id=intent.intent_id,
                digest=prior_digest,
                writer_client_order_id=intent.client_order_id,
            )
            outcome = str(getattr(recovered, "outcome", "NONE"))
            if replay == "DURABLE_REPLAY_CLEAR":
                reason = "ECONOMIC_REPLAY"
            elif replay == "EXCLUSIVE_ATTEMPT_COLLISION":
                reason = "ECONOMIC_REPLAY"
            else:
                reason = replay
            return LifecycleResult(
                reason,
                intent.intent_id,
                prior_digest,
                broker_id,
                outcome if outcome != "NONE" else "NONE",
                0,
                False,
            )
        if synthetic is None:
            try:
                operational_order_gate()
            except GrantError as error:
                return LifecycleResult(
                    error.reason,
                    intent.intent_id,
                    identity,
                    broker_id,
                    "NONE",
                    0,
                    False,
                )
            require_verified_operational_release(
                order,
                session,
                observed,
                now=now,
                release_id=release_id,
            )
            from swingtrade.alpaca_paper_dispatch import require_production_dispatch_ready

            try:
                require_production_dispatch_ready(
                    credentials_required=provider_transport is None
                )
            except GrantError as error:
                return LifecycleResult(
                    error.reason,
                    intent.intent_id,
                    identity,
                    broker_id,
                    "NONE",
                    0,
                    False,
                )
        writer = _open(open_writer)
        try:
            require_accepted_writer()
            admission = ledger.record_intent(
                writer,
                intent,
                event_id=_token("admit", identity),
                admission_ceiling=MAX_NEW_PER_DAY,
                campaign_ceiling=MAX_NEW_CAMPAIGN,
            )
            _commit(commit, writer)
        except GrantError:
            raise
        except LedgerConflict:
            raise GrantError("ECONOMIC_IDENTITY_CONFLICT") from None
        except (LedgerRejected, LedgerUnavailable):
            raise GrantError("INTENT_PERSIST_FAILED") from None
        if admission.authorizes_submission:
            raise GrantError("WRITER_AUTHORIZATION_REJECTED")
        writer_digest = admission.digest
        reader = _open(open_reader)
        confirmed = _confirm_identity(ledger, reader, intent, writer_digest)
        recovered = recover_committed_lifecycle(ledger, reader, intent.intent_id, writer_digest)
        counts = ledger.counters(
            reader, intent.campaign_id, intent.session_id, intent.daily_risk_id
        )
        if not verified_close and counts["admissions"] > MAX_NEW_PER_DAY:
            raise GrantError("RISK_LIMIT_EXHAUSTED")
        if not admission.inserted:
            return LifecycleResult(
                "ECONOMIC_REPLAY",
                intent.intent_id,
                writer_digest,
                broker_id,
                str(getattr(recovered, "outcome", confirmed.outcome)),
                0,
                False,
            )
        recovered_state = getattr(recovered, "attempt_state", None)
        if recovered_state == "EXCLUSIVE":
            raise GrantError("EXCLUSIVE_ATTEMPT_COLLISION")
        if recovered_state != "ADMITTED":
            raise GrantError("COMMIT_UNCONFIRMED")
        if release_id:
            consumed = _consume_bound_release(
                order,
                intent,
                identity,
                writer_digest,
                release_id=release_id,
                release_store=release_store,
                open_writer=lambda: _open(open_writer),
                open_reader=lambda: _open(open_reader),
                commit=commit,
            )
            if consumed != "RELEASE_CONSUMED":
                return LifecycleResult(
                    consumed,
                    intent.intent_id,
                    writer_digest,
                    broker_id,
                    "NONE",
                    0,
                    False,
                )
        attempt_writer = _open(open_writer)
        claimed = ledger.claim_attempt(
            attempt_writer, intent.intent_id, event_id=_token("claim", identity)
        )
        _commit(commit, attempt_writer)
        if not claimed.inserted:
            raise GrantError("EXCLUSIVE_ATTEMPT_COLLISION")
        claim_reader = _open(open_reader)
        _confirm_identity(ledger, claim_reader, intent, writer_digest)
        _confirm_attempt(ledger, claim_reader, intent.intent_id, writer_digest, "EXCLUSIVE")
        claim_counts = ledger.counters(
            claim_reader, intent.campaign_id, intent.session_id, intent.daily_risk_id
        )
        if claim_counts["exclusive_attempts"] < 1:
            raise GrantError("COMMIT_UNCONFIRMED")
        modeled_synthetic = False
        try:
            operational_order_gate()
        except GrantError as error:
            if synthetic is None:
                return LifecycleResult(
                    error.reason,
                    intent.intent_id,
                    writer_digest,
                    broker_id,
                    "NONE",
                    0,
                    False,
                )
            if getattr(synthetic, "synthetic_boundary", False) is not True:
                raise GrantError("SYNTHETIC_BOUNDARY_REQUIRED") from None
            modeled_synthetic = True
            exchange = getattr(synthetic, "exchange", None)
            if not callable(exchange):
                raise GrantError("SYNTHETIC_BOUNDARY_REQUIRED") from None
            transport = exchange
        if modeled_synthetic and transport is None:
            raise GrantError("TRANSPORT_ABSENT")
        if not modeled_synthetic:
            authorize_campaign()
            require_verified_operational_release(
                order,
                session,
                observed,
                now=now,
                release_id=release_id,
            )
            from swingtrade.alpaca_paper_dispatch import require_production_dispatch_ready

            require_production_dispatch_ready(
                credentials_required=provider_transport is None
            )
        submission = _open(open_writer)
        ledger.record_submission(submission, intent.intent_id, event_id=_token("submit", identity))
        _commit(commit, submission)
        submission_reader = _open(open_reader)
        _confirm_identity(ledger, submission_reader, intent, writer_digest)
        _confirm_attempt(
            ledger, submission_reader, intent.intent_id, writer_digest, "SUBMISSION_NOTED"
        )
        submission_counts = ledger.counters(
            submission_reader,
            intent.campaign_id,
            intent.session_id,
            intent.daily_risk_id,
        )
        if submission_counts["submissions"] < 1:
            raise GrantError("COMMIT_UNCONFIRMED")
        calls = 0
        try:
            calls = 1
            if modeled_synthetic:
                if transport is None:
                    raise GrantError("TRANSPORT_ABSENT")
                modeled: dict[str, object] = {
                    "client_order_id": broker_id,
                    "symbol": order.symbol,
                    "qty": canonical_decimal(order.quantity),
                    "side": "sell" if order.side == "SELL" else "buy",
                    "type": "market" if order.order_type == "MARKET" else "limit",
                    "time_in_force": "day",
                }
                if order.order_type != "MARKET":
                    if order.limit_price is None:
                        raise GrantError("LIMIT_PRICE_REQUIRED")
                    modeled["limit_price"] = canonical_decimal(order.limit_price)
                else:
                    modeled["extended_hours"] = False
                response = transport(modeled)
            else:
                from swingtrade.alpaca_paper_dispatch import dispatch_paper_order

                response = dispatch_paper_order(
                    order,
                    broker_client_order_id=broker_id,
                    transport=provider_transport,
                )
        except TimeoutError:
            _record(
                ledger,
                lambda: _open(open_writer),
                commit,
                intent.intent_id,
                identity,
                "UNKNOWN",
            )
            return LifecycleResult(
                "BROKER_OUTCOME_UNKNOWN",
                intent.intent_id,
                writer_digest,
                broker_id,
                "UNKNOWN",
                calls,
                False,
            )
        outcome, fill = classify_broker_response(
            response,
            expected_client_order_id=broker_id,
            expected_symbol=order.symbol,
            expected_quantity=order.quantity,
        )
        if outcome == "REJECTED":
            persisted = _persist_outcome(
                ledger,
                lambda: _open(open_writer),
                commit,
                intent.intent_id,
                identity,
                "REJECTED",
                broker_order_id=_optional_text(response.get("id")),
                broker_status=_optional_text(response.get("status")),
            )
            return LifecycleResult(
                "REJECTED" if persisted else "BROKER_REJECTED_UNPERSISTABLE",
                intent.intent_id,
                writer_digest,
                broker_id,
                "REJECTED",
                calls,
                False,
            )
        if outcome not in _WRITER_OUTCOMES:
            _record(
                ledger,
                lambda: _open(open_writer),
                commit,
                intent.intent_id,
                identity,
                "UNKNOWN",
            )
            return LifecycleResult(
                "BROKER_OUTCOME_UNKNOWN",
                intent.intent_id,
                writer_digest,
                broker_id,
                "UNKNOWN",
                calls,
                False,
            )
        if outcome in {"FILL", "ACKNOWLEDGED"}:
            economics_source: object = response
            if outcome == "FILL" and observe_order is not None:
                economics_source = observe_order(broker_id)
            _persist_observed_fill_economics(
                order,
                intent,
                writer_digest,
                economics_source,
                broker_id,
                open_writer=lambda: _open(open_writer),
                commit=commit,
                observed_at=observed.observed_at,
            )
        _record(
            ledger,
            lambda: _open(open_writer),
            commit,
            intent.intent_id,
            identity,
            outcome,
            fill,
            broker_order_id=_optional_text(response.get("id")),
            broker_status=_optional_text(response.get("status")),
        )
        recorded = LifecycleResult(
            outcome,
            intent.intent_id,
            writer_digest,
            broker_id,
            outcome,
            calls,
            False,
        )
        if outcome == "FILL":
            recover_authenticated_terminal_economics(
                _open(open_reader), intent_id=intent.intent_id, digest=writer_digest
            )
            if observe_order is not None:
                _persist_authenticated_broker_receipts(
                    order,
                    intent,
                    writer_digest,
                    observe_order(broker_id),
                    broker_id,
                    open_writer=lambda: _open(open_writer),
                    commit=commit,
                )
        if outcome == "ACKNOWLEDGED" and observe_order is not None:
            filled_result = _persist_acknowledged_terminal_fill(
                order,
                ledger,
                now=observed.observed_at,
                open_writer=open_writer,
                open_reader=open_reader,
                commit=commit,
                close=close,
                observe_order=observe_order,
                digest=writer_digest,
                submit_calls=calls,
            )
            if filled_result is not None:
                return filled_result
        return recorded
    finally:
        _close_all()


def classify_broker_response(
    response: Mapping[str, object],
    *,
    expected_client_order_id: str,
    expected_symbol: str = SYMBOL,
    expected_quantity: Decimal = MAX_QTY,
) -> tuple[str, Decimal | None]:
    """Validate broker identity and economics. A status string is not enough."""

    observed_client = response.get("client_order_id")
    if observed_client not in {None, expected_client_order_id}:
        raise GrantError("BROKER_IDENTITY_CONFLICT")
    observed_symbol = response.get("symbol")
    if observed_symbol not in {None, expected_symbol}:
        raise GrantError("BROKER_IDENTITY_CONFLICT")
    status = response.get("status")
    filled = response.get("filled_qty")
    if status in {"rejected", "canceled"}:
        return "REJECTED", None
    if status == "filled" or filled in {"1", 1, Decimal("1")}:
        return "FILL", expected_quantity
    if status == "partially_filled":
        quantity = Decimal(str(filled)) if filled is not None else Decimal("0")
        if quantity <= 0 or quantity > expected_quantity:
            return "UNKNOWN", None
        return "FILL", quantity
    if status in {"accepted", "new", "pending_new"}:
        return "ACKNOWLEDGED", None
    return "UNKNOWN", None


def require_verified_operational_release(
    order: ApprovedOrder,
    session: SessionFacts,
    observed: ObservationSet,
    *,
    now: datetime,
    release_id: str,
) -> None:
    """Refuse production side effects until the signed release verifies.

    Caller classification ``OPERATIONAL_RELEASE_UNVERIFIED`` may enter this
    check. It is not admission, consumption, exclusive-attempt, or dispatch
    authority.
    """

    operational_order_gate()
    require_certified_campaign_admission()
    if release_id == "":
        raise GrantError("OPERATIONAL_RELEASE_ABSENT")
    from swingtrade.alpaca_paper_operational_release import (
        verify_signed_operational_release,
    )

    verified = verify_signed_operational_release(
        order,
        session,
        observed,
        now=now,
        release_id=release_id,
    )
    if verified != "OPERATIONAL_RELEASE_VERIFIED":
        raise GrantError(verified)


def invoke_operational_lifecycle(
    order: ApprovedOrder,
    session: SessionFacts,
    observed: ObservationSet,
    ledger: PaperLedger,
    *,
    now: datetime,
    open_writer: Callable[[], object],
    open_reader: Callable[[], object],
    commit: Callable[[object], None],
    close: Callable[[object], None] | None = None,
    provider_transport: Callable[[str, str, bytes], Mapping[str, object]] | None = None,
    prior_digest: str | None = None,
    synthetic: object | None = None,
    release_id: str = "",
    release_store: object | None = None,
    close_context: object | None = None,
    observe_order: Callable[[str], object] | None = None,
) -> LifecycleResult:
    """Operational CLI entry. Production callers never pass a synthetic boundary."""

    return run_lifecycle(
        order,
        session,
        observed,
        ledger,
        now=now,
        open_writer=open_writer,
        open_reader=open_reader,
        commit=commit,
        close=close,
        provider_transport=provider_transport,
        prior_digest=prior_digest,
        synthetic=synthetic,
        release_id=release_id,
        release_store=release_store,
        close_context=close_context,
        observe_order=observe_order,
    )


def _consume_bound_release(
    order: ApprovedOrder,
    intent: PaperIntent,
    identity: str,
    digest: str,
    *,
    release_id: str,
    release_store: object | None,
    open_writer: Callable[[], object],
    open_reader: Callable[[], object],
    commit: Callable[[object], None],
) -> str:
    """Consume one durable release after admission and before exclusive claim."""

    from swingtrade.alpaca_paper_release_consume import (
        ReleaseBinding,
        confirm_release,
        consume_release,
    )
    from swingtrade.execution_ledger_paper import AUTHORIZED_ENVIRONMENT

    binding = ReleaseBinding(
        release_id=release_id,
        environment=AUTHORIZED_ENVIRONMENT,
        account_namespace=intent.account_namespace,
        campaign_id=intent.campaign_id,
        instruction_id=order.instruction_id,
        economic_digest=economic_identity(order),
        intent_id=intent.intent_id,
        client_order_id=intent.client_order_id,
        attempt_id=_token("claim", identity),
        stop_loss="" if order.stop_price is None else canonical_decimal(order.stop_price),
        take_profit=(
            ""
            if order.take_profit_limit is None
            else canonical_decimal(order.take_profit_limit)
        ),
    )
    writer = open_writer()
    try:
        if release_store is not None:
            consume = getattr(release_store, "consume", None)
            if not callable(consume):
                raise GrantError("RELEASE_STORE_CONFLICT")
            consumption = consume(writer, binding)
        else:
            consumption = consume_release(writer, binding)
        if not consumption.inserted:
            rollback = getattr(release_store, "rollback", None) if release_store else None
            if callable(rollback):
                rollback(writer)
            else:
                _rollback(writer)
            return str(consumption.reason)
        if release_store is not None:
            store_commit = getattr(release_store, "commit", None)
            if callable(store_commit):
                store_commit(writer)
            else:
                _commit(commit, writer)
        else:
            _commit(commit, writer)
    except GrantError:
        raise
    except (LedgerConflict, LedgerUnavailable):
        raise GrantError("COMMIT_UNCONFIRMED") from None
    reader = open_reader()
    if release_store is not None:
        confirm = getattr(release_store, "confirm", None)
        confirmed = confirm(reader, binding) if callable(confirm) else "COMMIT_UNCONFIRMED"
    else:
        confirmed = confirm_release(reader, binding)
    if confirmed != "RELEASE_CONSUMED":
        return "COMMIT_UNCONFIRMED"
    return "RELEASE_CONSUMED"


def _rollback(connection: object) -> None:
    rollback = getattr(connection, "rollback", None)
    if callable(rollback):
        rollback()


def refuse_operational_connection() -> object:
    """Production CLI has no authorized operational database connection."""

    from swingtrade.alpaca_paper_runtime_db import open_runtime_application_connection

    return open_runtime_application_connection()


def consume_durable_replay(
    recovered: object,
    *,
    intent_id: str,
    digest: str,
    writer_client_order_id: str,
) -> str:
    """Use durable writer state as replay authority. Recovery never restores dispatch."""

    recovered_id = getattr(recovered, "intent_id", None)
    recovered_digest = getattr(recovered, "digest", None)
    recovered_client = str(getattr(recovered, "client_order_id", ""))
    if recovered_id != intent_id or recovered_digest != digest:
        return "BROKER_IDENTITY_MISMATCH"
    if recovered_client and recovered_client != writer_client_order_id:
        return "BROKER_IDENTITY_MISMATCH"
    outcome = str(getattr(recovered, "outcome", "NONE"))
    attempt = str(getattr(recovered, "attempt_state", ""))
    if getattr(recovered, "authorizes_submission", False):
        return "WRITER_AUTHORIZATION_REJECTED"
    if outcome == "REJECTED":
        return "REJECTED"
    if outcome == "FILL":
        fill = str(getattr(recovered, "fill_quantity", "") or "")
        if fill in {"", "1", "1.0"}:
            return "FILL"
        return "RECONCILE_REQUIRED"
    if outcome in {"UNKNOWN", "ACKNOWLEDGED"} or attempt == "SUBMISSION_NOTED":
        return "RECONCILE_REQUIRED"
    if attempt == "EXCLUSIVE":
        return "EXCLUSIVE_ATTEMPT_COLLISION"
    return "DURABLE_REPLAY_CLEAR"


def consume_release_against_durable_intent(
    recovered: object,
    *,
    release_id: str,
    instruction_id: str,
    digest: str,
    campaign_id: str,
    account_id: str,
    writer_client_order_id: str,
    release_instruction_id: str = "",
    release_digest: str = "",
    release_campaign_id: str = "",
    release_account_id: str = "",
) -> str:
    """Bind one release to durable writer identity. Restart never restores POST.

    The accepted writer stores intent, digest, campaign, account, attempt, and
    outcome. It does not store ``release_id``. Process-local release memory is
    therefore not durable release-consumption proof.
    """

    classified = classify_release_identity(
        release_id,
        campaign_id=campaign_id,
        account_id=account_id,
        release_campaign_id=release_campaign_id,
        release_account_id=release_account_id,
        instruction_id=instruction_id,
        release_instruction_id=release_instruction_id,
        digest=digest,
        release_digest=release_digest,
    )
    if classified not in {
        "UNTRUSTED_OPERATIONAL_ACTIVATION",
        "OPERATIONAL_RELEASE_REPLAYED",
    }:
        return classified
    recovered_id = str(getattr(recovered, "intent_id", "") or "")
    replay = consume_durable_replay(
        recovered,
        intent_id=recovered_id,
        digest=digest,
        writer_client_order_id=writer_client_order_id,
    )
    if replay != "DURABLE_REPLAY_CLEAR":
        return replay
    if not release_replay_certified():
        return "OPERATIONAL_RELEASE_REPLAY_UNCERTIFIED"
    return classified


def recover_after_restart(
    ledger: PaperLedger,
    connection: object,
    intent_id: str,
    digest: str,
) -> LifecycleResult:
    """Restart recovery. Unknown or submitted state requires reconciliation."""

    recovered = recover_committed_lifecycle(ledger, connection, intent_id, digest)
    outcome = str(getattr(recovered, "outcome", "NONE"))
    attempt = str(getattr(recovered, "attempt_state", ""))
    broker_id = str(getattr(recovered, "client_order_id", ""))
    replay = consume_durable_replay(
        recovered,
        intent_id=intent_id,
        digest=digest,
        writer_client_order_id=broker_id,
    )
    if replay in {"BROKER_IDENTITY_MISMATCH", "WRITER_AUTHORIZATION_REJECTED"}:
        return LifecycleResult(replay, intent_id, digest, broker_id, outcome, 0, False)
    restart_class = getattr(recovered, "restart_class", None)
    if restart_class == "TERMINAL":
        return LifecycleResult(
            outcome if outcome in {"FILL", "REJECTED"} else "RECONCILE_REQUIRED",
            intent_id,
            digest,
            broker_id,
            outcome,
            0,
            False,
        )
    if restart_class == "RECONCILE":
        return LifecycleResult(
            "RECONCILE_REQUIRED",
            intent_id,
            digest,
            broker_id,
            outcome if outcome != "NONE" else "UNKNOWN",
            0,
            False,
        )
    if restart_class == "LOCAL_REPLAY":
        return LifecycleResult(
            "RESTART_LOCAL",
            intent_id,
            digest,
            broker_id,
            outcome,
            0,
            False,
        )
    if outcome == "REJECTED":
        return LifecycleResult(
            "REJECTED",
            intent_id,
            digest,
            broker_id,
            outcome,
            0,
            False,
        )
    if outcome == "FILL":
        fill = str(getattr(recovered, "fill_quantity", "") or "")
        if fill in {"", "1", "1.0"}:
            return LifecycleResult(
                "FILL",
                intent_id,
                digest,
                broker_id,
                outcome,
                0,
                False,
            )
        return LifecycleResult(
            "RECONCILE_REQUIRED",
            intent_id,
            digest,
            broker_id,
            outcome,
            0,
            False,
        )
    if outcome in {"UNKNOWN", "ACKNOWLEDGED"} or attempt == "SUBMISSION_NOTED":
        return LifecycleResult(
            "RECONCILE_REQUIRED",
            intent_id,
            digest,
            broker_id,
            outcome if outcome != "NONE" else "UNKNOWN",
            0,
            False,
        )
    return LifecycleResult(
        "RESTART_ADMITTED_NO_RESUBMIT" if attempt == "EXCLUSIVE" else "RESTART_LOCAL",
        intent_id,
        digest,
        broker_id,
        outcome,
        0,
        False,
    )


def accepted_writer_digest(intent: PaperIntent) -> str:
    """Return the accepted writer digest for one PAPER intent. This does not write."""

    quantity = canonical_decimal(intent.quantity)
    limit = "" if intent.limit_price is None else canonical_decimal(intent.limit_price)
    economic = {
        "account_binding": intent.account_binding,
        "account_namespace": intent.account_namespace,
        "campaign_binding": intent.campaign_binding,
        "campaign_id": intent.campaign_id,
        "client_order_id": intent.client_order_id,
        "correlation_id": intent.correlation_id,
        "daily_risk_id": intent.daily_risk_id,
        "decision_id": intent.decision_id,
        "environment": AUTHORIZED_ENVIRONMENT,
        "instrument_id": intent.instrument_id,
        "intent_id": intent.intent_id,
        "limit_price": limit,
        "mode": PAPER_MODE,
        "order_type": intent.order_type,
        "quantity": quantity,
        "session_id": intent.session_id,
        "side": intent.side,
        "source_fingerprint": intent.source_fingerprint,
        "symbol": intent.symbol,
        "time_in_force": intent.time_in_force,
    }
    return input_digest(economic)


def _persist_acknowledged_terminal_fill(
    order: ApprovedOrder,
    ledger: PaperLedger,
    *,
    now: datetime,
    open_writer: Callable[[], object],
    open_reader: Callable[[], object],
    commit: Callable[[object], None],
    close: Callable[[object], None] | None,
    observe_order: Callable[[str], object],
    digest: str,
    submit_calls: int,
) -> LifecycleResult | None:
    """Promote a broker-observed terminal fill. Never submits another order."""

    from swingtrade.alpaca_paper_broker_read import BrokerReadError

    try:
        filled = reconcile_acknowledged_fill(
            order,
            ledger,
            now=now,
            open_writer=open_writer,
            open_reader=open_reader,
            commit=commit,
            close=close,
            observe_order=observe_order,
            digest=digest,
        )
    except GrantError as error:
        if error.reason in {
            "ORDER_UNCONFIRMED",
            "RECONCILE_REQUIRED",
            "HISTORICAL_IDENTITY_MISSING",
        }:
            return None
        raise
    except BrokerReadError:
        return None
    if filled.reason != "FILL":
        return None
    return LifecycleResult(
        "FILL",
        filled.intent_id,
        filled.digest,
        filled.broker_client_order_id,
        "FILL",
        submit_calls,
        False,
    )


def reconcile_acknowledged_fill(
    order: ApprovedOrder,
    ledger: PaperLedger,
    *,
    now: datetime,
    open_writer: Callable[[], object],
    open_reader: Callable[[], object],
    commit: Callable[[object], None],
    observe_order: Callable[[str], object],
    close: Callable[[object], None] | None = None,
    digest: str | None = None,
) -> LifecycleResult:
    """Persist a later terminal fill for an acknowledged order. Never submits."""

    intent, identity, broker_id = identities(order, observed_at=now)
    writer_digest = digest if digest is not None else accepted_writer_digest(intent)
    opened: list[object] = []

    def _open(factory: Callable[[], object]) -> object:
        connection = factory()
        opened.append(connection)
        return connection

    def _close_all() -> None:
        if close is None:
            return
        while opened:
            close(opened.pop())

    try:
        reader = _open(open_reader)
        recovered = recover_committed_lifecycle(ledger, reader, intent.intent_id, writer_digest)
        outcome = str(getattr(recovered, "outcome", "NONE"))
        fill_quantity = str(getattr(recovered, "fill_quantity", "") or "")
        stored_broker = str(getattr(recovered, "broker_order_id", "") or "")
        if outcome == "FILL" and fill_quantity in {"1", "1.0", canonical_decimal(order.quantity)}:
            recover_authenticated_terminal_economics(
                reader, intent_id=intent.intent_id, digest=writer_digest
            )
            refresh_children = not nested_protective_evidence_complete(
                reader, intent.intent_id, writer_digest
            ) and (
                protection_complete(order)
                or nested_protective_receipts_present(reader, intent.intent_id)
            )
            if refresh_children:
                try:
                    filled_observation = observe_order(broker_id)
                except GrantError as error:
                    if error.reason not in {"ORDER_UNCONFIRMED", "RECONCILE_REQUIRED"}:
                        raise
                    return LifecycleResult(
                        "RECONCILE_REQUIRED",
                        intent.intent_id,
                        writer_digest,
                        broker_id,
                        "FILL",
                        0,
                        False,
                    )
                _persist_authenticated_broker_receipts(
                    order,
                    intent,
                    writer_digest,
                    filled_observation,
                    broker_id,
                    open_writer=lambda: _open(open_writer),
                    commit=commit,
                )
            return LifecycleResult(
                "FILL",
                intent.intent_id,
                writer_digest,
                broker_id,
                "FILL",
                0,
                False,
            )
        if outcome != "ACKNOWLEDGED":
            return LifecycleResult(
                "RECONCILE_REQUIRED",
                intent.intent_id,
                writer_digest,
                broker_id,
                outcome if outcome != "NONE" else "UNKNOWN",
                0,
                False,
            )
        try:
            observed = observe_order(broker_id)
        except GrantError as error:
            if error.reason in {"ORDER_UNCONFIRMED", "RECONCILE_REQUIRED"}:
                return LifecycleResult(
                    "RECONCILE_REQUIRED",
                    intent.intent_id,
                    writer_digest,
                    broker_id,
                    "ACKNOWLEDGED",
                    0,
                    False,
                )
            raise
        client_order_id = str(getattr(observed, "client_order_id", "") or "")
        broker_order_id = str(getattr(observed, "broker_order_id", "") or "")
        status = str(getattr(observed, "status", "") or "")
        symbol = getattr(observed, "symbol", None)
        side = getattr(observed, "side", None)
        qty = getattr(observed, "qty", None)
        filled_qty = getattr(observed, "filled_qty", None)
        if client_order_id != broker_id:
            raise GrantError("BROKER_IDENTITY_CONFLICT")
        if stored_broker and broker_order_id and stored_broker != broker_order_id:
            raise GrantError("BROKER_IDENTITY_CONFLICT")
        expected_sides = {None, "sell", "SELL"} if order.side == "SELL" else {None, "buy", "BUY"}
        if symbol not in {None, order.symbol} or side not in expected_sides:
            raise GrantError("BROKER_IDENTITY_CONFLICT")
        if qty is not None and Decimal(str(qty)) != order.quantity:
            raise GrantError("BROKER_IDENTITY_CONFLICT")
        if filled_qty is not None and Decimal(str(filled_qty)) > 0:
            _persist_observed_fill_economics(
                order,
                intent,
                writer_digest,
                observed,
                broker_id,
                open_writer=lambda: _open(open_writer),
                commit=commit,
                observed_at=now,
            )
        if status != "filled" or filled_qty is None or Decimal(str(filled_qty)) != order.quantity:
            return LifecycleResult(
                "RECONCILE_REQUIRED",
                intent.intent_id,
                writer_digest,
                broker_id,
                "ACKNOWLEDGED",
                0,
                False,
            )
        _record(
            ledger,
            lambda: _open(open_writer),
            commit,
            intent.intent_id,
            identity,
            "FILL",
            order.quantity,
            broker_order_id=broker_order_id or stored_broker or None,
            broker_status="filled",
        )
        confirmed_reader = _open(open_reader)
        confirmed = recover_committed_lifecycle(
            ledger, confirmed_reader, intent.intent_id, writer_digest
        )
        if str(getattr(confirmed, "outcome", "")) != "FILL":
            raise GrantError("COMMIT_UNCONFIRMED")
        if getattr(confirmed, "authorizes_submission", False):
            raise GrantError("WRITER_AUTHORIZATION_REJECTED")
        recover_authenticated_terminal_economics(
            confirmed_reader, intent_id=intent.intent_id, digest=writer_digest
        )
        _persist_authenticated_broker_receipts(
            order,
            intent,
            writer_digest,
            observed,
            broker_id,
            open_writer=lambda: _open(open_writer),
            commit=commit,
        )
        return LifecycleResult(
            "FILL",
            intent.intent_id,
            writer_digest,
            broker_id,
            "FILL",
            0,
            False,
        )
    finally:
        _close_all()


def _persist_authenticated_broker_receipts(
    order: ApprovedOrder,
    intent: PaperIntent,
    digest: str,
    observation: object,
    broker_client_order_id: str,
    *,
    open_writer: Callable[[], object],
    commit: Callable[[object], None],
) -> None:
    """Persist nested close-capacity receipts after authenticated parse. Never submits."""

    if type(observation) is not IndividualOrderObservation:
        return
    writer = open_writer()
    persist_authenticated_broker_receipts(
        writer,
        order=order,
        intent=intent,
        digest=digest,
        observation=observation,
        broker_client_order_id=broker_client_order_id,
    )
    _commit(commit, writer)


def _persist_observed_fill_economics(
    order: ApprovedOrder,
    intent: PaperIntent,
    digest: str,
    observation: object,
    broker_client_order_id: str,
    *,
    open_writer: Callable[[], object],
    commit: Callable[[object], None],
    observed_at: datetime,
) -> None:
    """Persist authenticated fill prices after a broker observation. Never submits."""

    writer = open_writer()
    persist_authenticated_fill_economics(
        writer,
        order=order,
        intent=intent,
        digest=digest,
        observation=observation,
        broker_client_order_id=broker_client_order_id,
        observed_at=observed_at,
    )
    _commit(commit, writer)


_CONSUMED_RELEASES: set[str] = set()
_SHA40 = frozenset("0123456789abcdef")


def _sha40(value: str) -> bool:
    return len(value) == 40 and all(character in _SHA40 for character in value)


def release_replay_certified_status() -> str:
    """Durable release replay stays uncertified until a later ledger contract."""

    if release_replay_certified():
        return "OPERATIONAL_RELEASE_REPLAY_CERTIFIED"
    return "OPERATIONAL_RELEASE_REPLAY_UNCERTIFIED"


def classify_release_identity(
    release_id: str,
    *,
    campaign_id: str,
    account_id: str,
    release_campaign_id: str = "",
    release_account_id: str = "",
    instruction_id: str = "",
    release_instruction_id: str = "",
    digest: str = "",
    release_digest: str = "",
) -> str:
    """Classify one release identity. A process-local set is not durable replay."""

    if release_id == "":
        return "OPERATIONAL_RELEASE_ABSENT"
    if release_campaign_id and release_campaign_id != campaign_id:
        return "RELEASE_CAMPAIGN_MISMATCH"
    if release_account_id and release_account_id != account_id:
        return "RELEASE_ACCOUNT_MISMATCH"
    if release_id in _CONSUMED_RELEASES:
        return "OPERATIONAL_RELEASE_REPLAYED"
    if release_instruction_id and release_instruction_id != instruction_id:
        return "RELEASE_INSTRUCTION_MISMATCH"
    if release_digest and release_digest != digest:
        return "RELEASE_ECONOMICS_MISMATCH"
    _CONSUMED_RELEASES.add(release_id)
    return "UNTRUSTED_OPERATIONAL_ACTIVATION"


def classify_offline_campaign_fixture(
    campaign_blob: bytes,
    revocation_blob: bytes,
    *,
    modulus: int,
    exponent: int,
    observed_sid: str,
    now: datetime,
    account_id: str,
    campaign_path: str = "",
) -> str:
    """Classify isolated signed fixture bytes. This is not production authority."""

    if campaign_path:
        return "ARBITRARY_CAMPAIGN_PATH_REJECTED"
    if PRODUCTION_PUBLIC_MODULUS is not None and modulus == PRODUCTION_PUBLIC_MODULUS:
        return "FIXTURE_PRODUCTION_MODULUS_REJECTED"
    try:
        grant = load_verified_campaign(
            campaign_blob,
            revocation_blob,
            modulus,
            exponent,
            observed_sid=observed_sid,
            now=now,
        )
        require_same_account(grant.account_id, account_id)
    except GrantError as error:
        return error.reason
    return "OFFLINE_CAMPAIGN_FIXTURE_VERIFIED"


def bind_release_source_identity(
    source_commit: str,
    source_tree: str,
    *,
    claimed_commit: str = "",
    claimed_tree: str = "",
) -> str:
    """Bind release evidence to the verified checkout. Caller SHAs are not trust."""

    from swingtrade.alpaca_paper_m13_acceptance import checkout_identity

    identity = checkout_identity()
    if identity["status"] != "VERIFIED":
        return "CHECKOUT_UNVERIFIED"
    if not _sha40(source_commit) or not _sha40(source_tree):
        return "SOURCE_INTEGRITY_MISMATCH"
    if source_commit != identity["commit"] or source_tree != identity["tree"]:
        return "SOURCE_INTEGRITY_MISMATCH"
    if claimed_commit and claimed_commit != identity["commit"]:
        return "SOURCE_INTEGRITY_MISMATCH"
    if claimed_tree and claimed_tree != identity["tree"]:
        return "SOURCE_INTEGRITY_MISMATCH"
    return "SOURCE_IDENTITY_BOUND"


def verify_paper_release_readiness(
    order: ApprovedOrder,
    session: SessionFacts,
    observed: ObservationSet,
    *,
    now: datetime,
    source_commit: str,
    expected_commit: str,
    source_tree: str,
    expected_tree: str,
    operational_release: str = "",
    release_id: str = "",
    release_campaign_id: str = "",
    release_account_id: str = "",
    release_instruction_id: str = "",
    digest: str = "",
    release_digest: str = "",
) -> str:
    """Read-only release classification. This never authorizes a broker POST."""

    if operational_release not in {"", "DENIED"}:
        return "FABRICATED_OPERATIONAL_RELEASE"
    if release_id:
        classified = classify_release_identity(
            release_id,
            campaign_id=order.campaign_id,
            account_id=order.account_id,
            release_campaign_id=release_campaign_id,
            release_account_id=release_account_id,
            instruction_id=order.instruction_id,
            release_instruction_id=release_instruction_id,
            digest=digest,
            release_digest=release_digest,
        )
        if classified != "UNTRUSTED_OPERATIONAL_ACTIVATION":
            return classified
        return "UNTRUSTED_OPERATIONAL_ACTIVATION"
    if not _sha40(source_commit) or not _sha40(source_tree):
        return "SOURCE_INTEGRITY_MISMATCH"
    if expected_commit and source_commit != expected_commit:
        return "SOURCE_INTEGRITY_MISMATCH"
    if expected_tree and source_tree != expected_tree:
        return "SOURCE_INTEGRITY_MISMATCH"
    try:
        require_accepted_writer()
        require_prerequisites(order, session, observed, now=now)
        authorize_campaign()
    except GrantError as error:
        return error.reason
    if order.host != PAPER_HOST:
        return "LIVE_HOST_DENIED" if order.host == LIVE_HOST else "HOST_DENIED"
    try:
        classify_route("GET", f"https://{PAPER_HOST}/v2/clock")
    except GrantError as error:
        return error.reason
    if not application_role_certified():
        return "RUNTIME_ROLE_UNCERTIFIED"
    if not campaign_atomic_ceiling_certified():
        return "CAMPAIGN_ADMISSION_UNCERTIFIED"
    if not release_replay_certified():
        return "OPERATIONAL_RELEASE_REPLAY_UNCERTIFIED"
    try:
        operational_order_gate()
    except GrantError as error:
        return error.reason
    return "OPERATIONAL_RELEASE_UNVERIFIED"


def evaluate_acceptance_authority(
    *,
    postgres_evidence: str,
    application_role_evidence: str,
    operational_release: str,
    instruction_id: str,
    expected_instruction_id: str,
    session_fresh: bool,
    source_commit: str = "",
    expected_commit: str = "",
    source_tree: str = "",
    expected_tree: str = "",
    database: str = "",
    expected_database: str = APPLICATION_DATABASE,
    campaign_id: str = "",
    expected_campaign_id: str = "",
    account_id: str = "",
    expected_account_id: str = "",
    evidence_expires_at: str = "",
    now: str = "",
    release_id: str = "",
) -> str:
    """Classify runner evidence. Nonempty strings are not authorization."""

    if postgres_evidence == "":
        return "POSTGRES_EVIDENCE_REQUIRED"
    if application_role_evidence == "":
        return "APPLICATION_ROLE_EVIDENCE_REQUIRED"
    if operational_release == "":
        return "OPERATIONAL_RELEASE_REQUIRED"
    if instruction_id != expected_instruction_id:
        return "INSTRUCTION_IDENTITY_MISMATCH"
    if expected_commit and source_commit != expected_commit:
        return "OTHER_CANDIDATE_EVIDENCE"
    if expected_tree and source_tree != expected_tree:
        return "OTHER_CANDIDATE_EVIDENCE"
    if database and database != expected_database:
        return "OTHER_DATABASE_EVIDENCE"
    if expected_campaign_id and campaign_id != expected_campaign_id:
        return "OTHER_CAMPAIGN_EVIDENCE"
    if expected_account_id and account_id != expected_account_id:
        return "OTHER_ACCOUNT_EVIDENCE"
    if evidence_expires_at and now and evidence_expires_at <= now:
        return "EVIDENCE_EXPIRED"
    if not session_fresh:
        return "SESSION_EXPIRED"
    if postgres_evidence not in {"NOT_RUN"}:
        return "FABRICATED_POSTGRES_EVIDENCE"
    if application_role_evidence not in {"NOT_RUN"}:
        return "FABRICATED_APPLICATION_ROLE_EVIDENCE"
    if operational_release not in {"DENIED"}:
        return "FABRICATED_OPERATIONAL_RELEASE"
    if release_id:
        classified = classify_release_identity(
            release_id,
            campaign_id=campaign_id,
            account_id=account_id,
        )
        if classified != "UNTRUSTED_OPERATIONAL_ACTIVATION":
            return classified
        return "UNTRUSTED_OPERATIONAL_ACTIVATION"
    if not application_role_certified():
        return "RUNTIME_ROLE_UNCERTIFIED"
    try:
        operational_order_gate()
    except GrantError as error:
        return error.reason
    return "OPERATIONAL_RELEASE_UNVERIFIED"


def recover_committed_lifecycle(
    ledger: PaperLedger, connection: object, intent_id: str, digest: str
) -> object:
    """Read exact committed per-intent state. Counters are not a substitute."""

    try:
        recovered = ledger.recover(connection, intent_id, digest)
    except GrantError:
        raise
    except (LedgerConflict, LedgerRejected, LedgerUnavailable):
        raise GrantError("COMMIT_UNCONFIRMED") from None
    recovered_id = getattr(recovered, "intent_id", None)
    recovered_digest = getattr(recovered, "digest", None)
    if recovered_id != intent_id or recovered_digest != digest:
        raise GrantError("COMMIT_UNCONFIRMED")
    if getattr(recovered, "authorizes_submission", False):
        raise GrantError("WRITER_AUTHORIZATION_REJECTED")
    return recovered


def _confirm_attempt(
    ledger: PaperLedger,
    connection: object,
    intent_id: str,
    digest: str,
    expected_state: str,
) -> None:
    recovered = recover_committed_lifecycle(ledger, connection, intent_id, digest)
    state = getattr(recovered, "attempt_state", None)
    if state != expected_state:
        raise GrantError("COMMIT_UNCONFIRMED")


def _optional_text(value: object) -> str | None:
    if type(value) is str and value != "":
        return value
    return None


def _persist_outcome(
    ledger: PaperLedger,
    open_writer: Callable[[], object],
    commit: Callable[[object], None],
    intent_id: str,
    identity: str,
    outcome: str,
    fill: Decimal | None = None,
    broker_order_id: str | None = None,
    broker_status: str | None = None,
) -> bool:
    try:
        _record(
            ledger,
            open_writer,
            commit,
            intent_id,
            identity,
            outcome,
            fill,
            broker_order_id=broker_order_id,
            broker_status=broker_status,
        )
    except (GrantError, LedgerRejected, LedgerConflict):
        return False
    return True


def _confirm_identity(
    ledger: PaperLedger,
    connection: object,
    intent: PaperIntent,
    writer_digest: str,
) -> PaperAdmission:
    try:
        confirmed = ledger.confirm(connection, intent.intent_id, writer_digest)
    except (LedgerConflict, LedgerRejected, LedgerUnavailable):
        raise GrantError("COMMIT_UNCONFIRMED") from None
    if (
        confirmed.intent_id != intent.intent_id
        or confirmed.digest != writer_digest
        or confirmed.client_order_id != intent.client_order_id
    ):
        raise GrantError("COMMIT_UNCONFIRMED")
    return confirmed


def _commit(commit: Callable[[object], None], connection: object) -> None:
    try:
        commit(connection)
    except Exception:
        raise GrantError("COMMIT_UNCERTAIN") from None


def _record(
    ledger: PaperLedger,
    open_writer: Callable[[], object],
    commit: Callable[[object], None],
    intent_id: str,
    identity: str,
    outcome: str,
    fill: Decimal | None = None,
    broker_order_id: str | None = None,
    broker_status: str | None = None,
) -> None:
    if outcome not in _WRITER_OUTCOMES:
        raise GrantError("OUTCOME_CONTRACT_MISSING")
    writer = open_writer()
    material = identity if fill is None else f"{identity}|{canonical_decimal(fill)}"
    prefix = {"UNKNOWN": "unk", "ACKNOWLEDGED": "ack", "REJECTED": "rej", "FILL": "fil"}[outcome]
    ledger.record_outcome(
        writer,
        intent_id,
        outcome,
        event_id=_token(prefix, material),
        fill_quantity=fill if outcome == "FILL" else None,
        broker_order_id=broker_order_id,
        broker_status=broker_status,
    )
    _commit(commit, writer)


def _require_close_only_sell(
    order: ApprovedOrder,
    observed: ObservationSet,
    *,
    now: datetime,
    synthetic: object | None,
    close_context: object | None,
) -> None:
    """Bind attended close-only authority and campaign-owned inventory."""

    from swingtrade.alpaca_paper_close_only import (
        CloseContext,
        require_attended_close_authority,
        require_close_inventory,
    )

    if type(close_context) is not CloseContext:
        raise GrantError("CLOSE_CONTEXT_REQUIRED")
    context = close_context
    require_attended_close_authority(
        attended=context.attended,
        instruction_id=order.instruction_id,
        parent_instruction_id=context.parent_instruction_id,
        account_id=order.account_id,
        campaign_id=order.campaign_id,
        now=now,
        synthetic=synthetic,
        close_context=context,
        order_type=order.order_type,
    )
    require_close_inventory(
        sale_quantity=order.quantity,
        observed_position=observed.position,
        open_orders=observed.open_orders,
        context=context,
    )


def _require_terms(order: ApprovedOrder) -> None:
    if order.identity_algorithm != IDENTITY_ALGORITHM:
        raise GrantError("IDENTITY_ALGORITHM_REJECTED")
    if order.track not in {"DIRECT_AAPL", "STATSEDGE"}:
        raise GrantError("TRACK_REJECTED")
    if order.instruction_id == "" or order.provenance_id == "":
        raise GrantError("PROVENANCE_REJECTED")
    if order.track == "DIRECT_AAPL" and order.provenance_id != "direct_aapl":
        raise GrantError("PROVENANCE_REJECTED")
    if order.track == "STATSEDGE" and order.provenance_id == "direct_aapl":
        raise GrantError("PROVENANCE_REJECTED")
    if order.symbol != SYMBOL:
        raise GrantError("UNSUPPORTED_SYMBOL")
    if order.side not in {"BUY", "SELL"}:
        raise GrantError("SHORT_SALE_DENIED")
    if order.quantity != MAX_QTY:
        raise GrantError("QUANTITY_REJECTED")
    if order.time_in_force != "DAY":
        raise GrantError("ORDER_TYPE_REJECTED")
    if order.order_type == "LIMIT":
        if order.limit_price is None or order.limit_price <= 0 or order.limit_price > MAX_NOTIONAL:
            raise GrantError("LIMIT_PRICE_REJECTED")
    elif order.order_type == "MARKET":
        if order.side != "SELL":
            raise GrantError("MARKET_BUY_DENIED")
        if order.limit_price is not None:
            raise GrantError("LIMIT_PRICE_REJECTED")
    else:
        raise GrantError("ORDER_TYPE_REJECTED")
    if order.host != PAPER_HOST:
        raise GrantError("LIVE_HOST_DENIED" if order.host == LIVE_HOST else "HOST_DENIED")
    _require_protection_terms(order)


def protection_complete(order: ApprovedOrder) -> bool:
    """Native protected execution requires both authenticated stop and target."""

    return order.stop_price is not None and order.take_profit_limit is not None


def _require_protection_terms(order: ApprovedOrder) -> None:
    stop = order.stop_price
    target = order.take_profit_limit
    if stop is None and target is None:
        return
    if stop is None or target is None:
        raise GrantError("PROTECTION_INCOMPLETE")
    if stop <= 0 or target <= 0:
        raise GrantError("PROTECTION_INCOMPLETE")
    if order.limit_price is None:
        raise GrantError("LIMIT_PRICE_REQUIRED")
    if order.side == "BUY" and not (stop < order.limit_price < target):
        raise GrantError("BRACKET_PRICE_REJECTED")
    if order.side == "SELL" and not (target < order.limit_price < stop):
        raise GrantError("BRACKET_PRICE_REJECTED")
    if order.time_exit not in {None, ""}:
        raise GrantError("TIME_EXIT_REQUIRES_SEPARATE_GRANT")
    from swingtrade.alpaca_paper_broker_serialize import LANE2A_PROTECTIVE_ROUTES_ENABLED

    if not LANE2A_PROTECTIVE_ROUTES_ENABLED:
        raise GrantError("PROTECTIVE_ROUTES_DISABLED")


def _token(prefix: str, material: str) -> str:
    digest = hashlib.sha256(f"{prefix}:{material}".encode()).hexdigest()
    token = f"{prefix[0]}{digest[:20]}"
    if prefix[0] < "a" or prefix[0] > "z":
        raise GrantError("TOKEN_PREFIX_REJECTED")
    return token
