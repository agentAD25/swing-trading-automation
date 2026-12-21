"""One unsent AAPL PAPER order plan. This module does not submit it.

The broker body contains only Alpaca order fields. Internal flags stay on the
plan object. ``ORDER_DURABILITY_UNAVAILABLE`` remains unconditional. Persistence
uses the PAPER writer and is not submission authority. A PAPER plan is not
stored through the DRY_RUN intent writer.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from decimal import Decimal

from swingtrade.alpaca_paper_attempt import (
    classify_synthetic_response,
    mutation_refusal,
    submit_paper_order,
)
from swingtrade.alpaca_paper_campaign import (
    LIVE_HOST,
    PAPER_HOST,
    classify_route,
    read_budget_allowed,
)
from swingtrade.alpaca_paper_custody import PAPER_KEY_ID_TARGET, PAPER_SECRET_TARGET
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_order_sim import (
    MAX_NEW_CAMPAIGN,
    MAX_NEW_PER_DAY,
    MAX_NOTIONAL,
    SYMBOL,
    broker_client_order_id,
)
from swingtrade.domain import ExecutionMode, OrderIntent, Side
from swingtrade.persistence import canonical_dispatch_key

BROKER_BODY_FIELDS = frozenset(
    {
        "client_order_id",
        "extended_hours",
        "limit_price",
        "qty",
        "side",
        "symbol",
        "time_in_force",
        "type",
    }
)
INTERNAL_FIELDS = frozenset({"inventory_verified", "open_orders_verified", "sendable"})
READ_PATHS = (
    "/v2/account",
    "/v2/clock",
    "/v2/assets/AAPL",
    "/v2/orders",
    "/v2/positions",
)
READ_BLOCKERS = (
    "SIGNED_OPERATIONAL_ACTIVATION_NOT_EXERCISED",
    "ATTENDED_SESSION_NOT_BOUND",
    "WINDOWS_EXECUTION_IDENTITY_NOT_CHECKED",
    "READ_BUDGET_LEDGER_NOT_PERSISTENT",
    "VERIFIED_ACCOUNT_OBSERVATION_ABSENT",
)
PROMOTION_PREREQUISITES = (
    "independent_exact_tree_for_the_promoted_commit",
    "signed_operational_campaign_activation",
    "verified_alpaca_paper_account_binding",
    "attended_current_session",
    "fresh_clock_account_position_and_open_order_reads",
    "lane4_paper_intent_writer",
    "durable_commit_confirmation_on_a_second_connection",
    "persistent_order_and_risk_counters",
    "pre_dispatch_grant",
    "order_durability_available",
)
PERSISTED_CORRELATION_FIELDS = (
    "intent_id",
    "decision_id",
    "dispatch_key",
    "client_order_identity",
    "environment",
    "account_namespace",
    "campaign",
    "broker_client_order_id",
    "provider_namespace",
    "recovery_state",
    "restart_class",
    "exclusive_attempt",
    "broker_order_id",
    "broker_status",
    "filled_qty",
    "acknowledgement_evidence",
    "authorized_quantity",
    "instrument_id",
    "side",
)
PAPER_CONTRACT_DELTA = (
    "add_an_intent_mode_other_than_dry_run",
    "add_a_writer_other_than_record_dry_run_intent",
    "reject_environment_paper_and_dry_run_for_that_mode",
    "accept_environment_token_alpaca_paper_without_storing_mode_dry_run",
    "store_signed_campaign_id",
    "store_verified_alpaca_account_id",
    "store_persistent_order_and_risk_counters",
    "reconcile_an_unknown_commit_on_a_new_connection_before_any_resubmit",
)
PROPOSED_ENVIRONMENT = "alpaca_paper"
LIVE_READ = "NOT_RUN"


class PaperOrderPlan:
    """Economic plan plus an Alpaca body. Permission flags stay closed."""

    __slots__ = (
        "broker_body",
        "broker_client_order_id",
        "broker_key",
        "dispatch_key",
        "intent",
        "limit_price",
    )

    def __init__(
        self,
        intent: OrderIntent,
        *,
        broker_key: str,
        broker_client_order_id: str,
        broker_body: dict[str, object],
        limit_price: Decimal,
    ) -> None:
        self.intent = intent
        self.broker_key = broker_key
        self.broker_client_order_id = broker_client_order_id
        self.broker_body = broker_body
        self.limit_price = limit_price
        self.dispatch_key = intent.idempotency_key

    @property
    def claimed_execution(self) -> str:
        return "ALPACA_PAPER"

    @property
    def persistence_mode(self) -> str:
        return "PAPER_WRITER"

    @property
    def sendable(self) -> bool:
        return False

    @property
    def authorizes_submission(self) -> bool:
        return False

    @property
    def connect_allowed(self) -> bool:
        return False

    @property
    def submit_permitted(self) -> bool:
        return False

    def persist(
        self,
        connection: object,
        *,
        campaign_id: str = "",
        account_id: str = "",
        session_id: str = "",
        event_id: str = "",
        observed_at: object | None = None,
    ) -> object:
        """Admit one PAPER intent. A successful insert is not submission authority."""

        from swingtrade.alpaca_paper_lifecycle import (
            IntegratedPaperLedger,
            approved_test_order,
            identities,
        )

        if campaign_id == "" or account_id == "" or session_id == "" or event_id == "":
            raise GrantError("PAPER_PERSISTENCE_CONTEXT_REQUIRED")
        if observed_at is not None and type(observed_at) is not datetime:
            raise GrantError("OBSERVATION_STALE")
        order = approved_test_order(
            limit_price=self.limit_price,
            campaign_id=campaign_id,
            account_id=account_id,
            session_id=session_id,
        )
        intent, _identity, broker_id = identities(
            order, observed_at=observed_at if type(observed_at) is datetime else None
        )
        if (
            intent.client_order_id == self.broker_client_order_id
            or intent.client_order_id == broker_id
            or not self.broker_client_order_id.startswith("lane2")
        ):
            raise GrantError("CLIENT_ORDER_ID_REJECTED")
        admission = IntegratedPaperLedger().record_intent(
            connection,
            intent,
            event_id=event_id,
            admission_ceiling=MAX_NEW_PER_DAY,
            campaign_ceiling=MAX_NEW_CAMPAIGN,
        )
        if admission.authorizes_submission:
            raise GrantError("WRITER_AUTHORIZATION_REJECTED")
        return admission

    def __repr__(self) -> str:
        return "PaperOrderPlan()"


def build_paper_order_plan(*, broker_key: str, limit_price: Decimal) -> PaperOrderPlan:
    """Build one AAPL limit plan. The caller supplies the limit; no price is invented."""

    if type(limit_price) is not Decimal or not limit_price.is_finite():
        raise GrantError("LIMIT_REJECTED")
    if not 0 < limit_price <= MAX_NOTIONAL:
        raise GrantError("LIMIT_REJECTED")
    client_order_id = broker_client_order_id(broker_key)
    candidate = OrderIntent(
        intent_id="m12" + broker_key,
        run_id="run_m12",
        decision_id="d" + broker_key,
        instrument_id=SYMBOL,
        side=Side.BUY,
        quantity=Decimal("1"),
        mode=ExecutionMode.DRY_RUN,
        idempotency_key="",
    )
    intent = replace(candidate, idempotency_key=canonical_dispatch_key(candidate))
    if intent.mode is not ExecutionMode.DRY_RUN:
        raise GrantError("MODE_REJECTED")
    body: dict[str, object] = {
        "client_order_id": client_order_id,
        "extended_hours": False,
        "limit_price": format(limit_price, "f"),
        "qty": "1",
        "side": "buy",
        "symbol": SYMBOL,
        "time_in_force": "day",
        "type": "limit",
    }
    if set(body) != BROKER_BODY_FIELDS or INTERNAL_FIELDS & set(body):
        raise GrantError("BROKER_BODY_REJECTED")
    return PaperOrderPlan(
        intent,
        broker_key=broker_key,
        broker_client_order_id=client_order_id,
        broker_body=body,
        limit_price=limit_price,
    )


def classify_economic_identity(current: PaperOrderPlan, proposed: PaperOrderPlan) -> str:
    """Classify two plans that may share one Alpaca client-order id.

    A matching id with different economics fails closed. This does not mint a
    replacement id and it does not submit either plan.
    """

    current_key = _bound_dispatch_key(current)
    proposed_key = _bound_dispatch_key(proposed)
    if current.broker_client_order_id != proposed.broker_client_order_id:
        return "DISTINCT_IDENTITY"
    if current_key == proposed_key and _broker_economics(current) == _broker_economics(proposed):
        return "IDEMPOTENT"
    return "ECONOMIC_IDENTITY_CONFLICT"


def _bound_dispatch_key(plan: PaperOrderPlan) -> str:
    if type(plan) is not PaperOrderPlan:
        raise GrantError("INTENT_REJECTED")
    expected = canonical_dispatch_key(plan.intent)
    if expected != plan.dispatch_key or expected != plan.intent.idempotency_key:
        raise GrantError("DISPATCH_KEY_MISMATCH")
    return expected


def _broker_economics(plan: PaperOrderPlan) -> tuple[tuple[str, str], ...]:
    body = plan.broker_body
    if set(body) != BROKER_BODY_FIELDS or INTERNAL_FIELDS & set(body):
        raise GrantError("BROKER_BODY_REJECTED")
    encoded: list[tuple[str, str]] = []
    for key in sorted(BROKER_BODY_FIELDS):
        value = body[key]
        if type(value) is bool:
            encoded.append((key, "true" if value else "false"))
        elif type(value) is not str or value == "":
            raise GrantError("BROKER_BODY_REJECTED")
        else:
            encoded.append((key, value))
    return tuple(encoded)


def prepare_submission(plan: PaperOrderPlan, transport: object) -> None:
    """Refuse the broker POST before the transport is touched."""

    if type(plan) is not PaperOrderPlan:
        raise GrantError("INTENT_REJECTED")
    del transport
    submit_paper_order()


def classify_injected_outcome(
    body: object,
    *,
    transport_reason: str | None = None,
) -> str:
    """Classify one already-injected result. This does not open a network connection."""

    decision = classify_synthetic_response(body, transport_reason=transport_reason)
    if decision.resubmit_permitted or decision.submit_permitted:
        raise GrantError("DISPATCH_REFUSED")
    return decision.reason


def client_order_lookup_url(client_order_id: str) -> str:
    """Format the existing client-order lookup. The result is not a request."""

    if type(client_order_id) is not str or not client_order_id.startswith("lane2"):
        raise GrantError("CLIENT_ORDER_ID_REJECTED")
    url = f"https://{PAPER_HOST}/v2/orders:by_client_order_id?client_order_id={client_order_id}"
    if classify_route("GET", url) != "READ":
        raise GrantError("ROUTE_DENIED")
    return url


def broker_order_lookup_url(broker_order_id: str) -> str:
    """Format one order-id lookup on the paper host. This does not fetch it."""

    if (
        type(broker_order_id) is not str
        or broker_order_id == ""
        or not broker_order_id.isascii()
        or any(not (char.isalnum() or char in {"-", "_"}) for char in broker_order_id)
    ):
        raise GrantError("ORDER_ID_REJECTED")
    url = f"https://{PAPER_HOST}/v2/orders/{broker_order_id}"
    if classify_route("GET", url) != "READ":
        raise GrantError("ROUTE_DENIED")
    return url


def paper_read_report() -> dict[str, object]:
    """Check the existing read routes without a broker request."""

    routes = tuple(classify_route("GET", f"https://{PAPER_HOST}{path}") for path in READ_PATHS)
    read_budget_allowed("account", 0)
    read_budget_allowed("broker", 0)
    return {
        "api_key_is_authorization": False,
        "blockers": READ_BLOCKERS,
        "credential_targets": (PAPER_KEY_ID_TARGET, PAPER_SECRET_TARGET),
        "host": PAPER_HOST,
        "live_host": mutation_refusal("GET", f"https://{LIVE_HOST}/v2/account"),
        "live_read": LIVE_READ,
        "post_order": mutation_refusal("POST", f"https://{PAPER_HOST}/v2/orders"),
        "routes": routes,
    }


def monday_stage(stage: str) -> str:
    """Return the unattended result for one Monday stage. No stage performs I/O."""

    if stage == "A":
        return "M12_STAGE_A_NOT_RUN"
    if stage == "B":
        return "M12_STAGE_B_NOT_RUN"
    if stage == "C":
        return "M12_STAGE_C_NOT_RUN"
    if stage == "D":
        return "M12_STAGE_D_NOT_RUN"
    if stage == "E":
        return "M12_STAGE_E_BLOCKED"
    if stage == "F":
        return "M12_STAGE_F_BLOCKED"
    raise GrantError("STAGE_DENIED")
