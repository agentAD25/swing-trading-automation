"""Trusted PAPER operational-release consumer. A release ID string is not authority.

This module reuses the existing campaign trust root, published campaign
bundles, and attended-session checks. It does not create a signer, accept an
environment indicator as a release, or authorize LIVE.
"""

from __future__ import annotations

from datetime import datetime

from swingtrade.alpaca_paper_campaign import (
    PAPER_HOST,
    authorize_campaign,
    require_same_account,
)
from swingtrade.alpaca_paper_evidence import (
    classify_final_writer_evidence,
    classify_release_consume_evidence,
    classify_runtime_evidence,
)
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import (
    ACCEPTED_WRITER_BLOB,
    APPLICATION_DATABASE,
    ApprovedOrder,
    ObservationSet,
    SessionFacts,
    application_role_certified,
    bind_release_source_identity,
    campaign_atomic_ceiling_certified,
    operational_order_gate,
    release_replay_certified,
    require_accepted_writer,
    require_prerequisites,
)
from swingtrade.alpaca_paper_m13_acceptance import checkout_identity
from swingtrade.alpaca_paper_order_sim import MAX_NOTIONAL, MAX_QTY, SYMBOL

AUTHORIZED_POST = "POST https://paper-api.alpaca.markets/v2/orders"
RELEASE_DECISION = "OPERATOR_LANE2_PAPER_ORDER_RELEASE_AUTHORIZED"


def prepare_paper_order_release_binding() -> dict[str, object]:
    """Return the unsigned release binding. This is not a signature."""

    identity = checkout_identity()
    return {
        "decision": RELEASE_DECISION,
        "commit": identity["commit"],
        "tree": identity["tree"],
        "writer_blob": ACCEPTED_WRITER_BLOB
        if identity["status"] == "VERIFIED"
        else "",
        "authorized_operation": AUTHORIZED_POST,
        "symbol": SYMBOL,
        "side": "BUY",
        "quantity": str(MAX_QTY),
        "order_type": "LIMIT",
        "time_in_force": "DAY",
        "max_notional": str(MAX_NOTIONAL),
        "limit_price": None,
        "signature": None,
        "final_writer_evidence": classify_final_writer_evidence(),
        "release_consume_evidence": classify_release_consume_evidence(),
        "runtime_app_role_evidence": classify_runtime_evidence(),
        "application_role_certified": application_role_certified(),
        "campaign_atomic_ceiling_certified": campaign_atomic_ceiling_certified(),
        "release_replay_certified": release_replay_certified(),
        "checkout_status": identity["status"],
    }


def verify_trusted_operational_release(
    order: ApprovedOrder,
    session: SessionFacts,
    observed: ObservationSet,
    *,
    now: datetime,
    release_id: str,
    authorized_operation: str = AUTHORIZED_POST,
) -> str:
    """Verify campaign, source, economics, and evidence. Never authorize POST alone."""

    identity = checkout_identity()
    bound = bind_release_source_identity(identity["commit"], identity["tree"])
    if bound != "SOURCE_IDENTITY_BOUND":
        return bound
    if release_id == "":
        return "OPERATIONAL_RELEASE_ABSENT"
    if authorized_operation != AUTHORIZED_POST:
        return "ROUTE_DENIED"
    if order.host != PAPER_HOST:
        return "HOST_DENIED"
    if order.symbol != SYMBOL or order.quantity != MAX_QTY:
        return "ECONOMIC_BOUNDARY_REJECTED"
    if order.time_in_force != "DAY":
        return "ECONOMIC_BOUNDARY_REJECTED"
    if order.order_type == "LIMIT":
        if order.limit_price is None or order.limit_price > MAX_NOTIONAL:
            return "ECONOMIC_BOUNDARY_REJECTED"
    elif order.order_type == "MARKET":
        if order.side != "SELL" or order.limit_price is not None:
            return "ECONOMIC_BOUNDARY_REJECTED"
    else:
        return "ECONOMIC_BOUNDARY_REJECTED"
    try:
        require_accepted_writer()
        require_prerequisites(order, session, observed, now=now)
        grant = authorize_campaign()
        require_same_account(grant.account_id, order.account_id)
    except GrantError as error:
        return error.reason
    if classify_final_writer_evidence() != "EVIDENCE_BOUND":
        return "POSTGRES_EVIDENCE_REQUIRED"
    if classify_release_consume_evidence() != "EVIDENCE_BOUND":
        return "OPERATIONAL_RELEASE_REPLAY_UNCERTIFIED"
    if classify_runtime_evidence() != "EVIDENCE_BOUND":
        return "RUNTIME_ROLE_UNCERTIFIED"
    if not application_role_certified():
        return "RUNTIME_ROLE_UNCERTIFIED"
    if not campaign_atomic_ceiling_certified():
        return "CAMPAIGN_ADMISSION_UNCERTIFIED"
    if not release_replay_certified():
        return "OPERATIONAL_RELEASE_REPLAY_UNCERTIFIED"
    if APPLICATION_DATABASE != "swingtrade_receipt_dev":
        return "OTHER_DATABASE_EVIDENCE"
    try:
        operational_order_gate()
    except GrantError as error:
        return error.reason
    from swingtrade.alpaca_paper_operational_release import verify_signed_operational_release

    return verify_signed_operational_release(
        order,
        session,
        observed,
        now=now,
        release_id=release_id,
    )
