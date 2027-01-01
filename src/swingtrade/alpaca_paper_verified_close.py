"""Verified-close runtime wiring against Lane 4 reservation interfaces.

The route stays default-denied until accepted policy and certified source
exist. Caller coverage flags, cancellation assertions, and observation
identifiers are not proof. This module does not submit an order.
"""

from __future__ import annotations

from decimal import Decimal

from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.execution_ledger import LedgerConflict, LedgerRejected, LedgerUnavailable
from swingtrade.execution_ledger_paper import PaperAdmission, PaperIntent
from swingtrade.execution_ledger_paper_close import (
    CONTRACT_VERSION,
    CloseCapacityView,
    CloseReservation,
    VerifiedCloseRequest,
    close_capacity_policy_accepted,
    record_close_reservation,
    record_verified_close_intent,
    recover_close_capacity,
    release_close_reservation,
    require_close_capacity_reconciled,
)

CLOSE_CAPACITY_CONTRACT = CONTRACT_VERSION
VERIFIED_CLOSE_RUNTIME_ENABLED = False
_CLOSE_AUTHORIZATIONS = frozenset(
    {
        "OPERATOR_LANE2_ATTENDED_CLOSE_ONLY_SELL_AUTHORIZED",
        "OPERATOR_LANE2_UNATTENDED_CLOSE_ONLY_SELL_AUTHORIZED",
        "DISPOSABLE_TEST_CLOSE_AUTHORIZATION",
    }
)


def verified_close_runtime_enabled() -> bool:
    """Verified-close runtime stays closed until policy and source are certified."""

    return VERIFIED_CLOSE_RUNTIME_ENABLED is True and close_capacity_policy_accepted()


def require_verified_close_runtime() -> None:
    if not verified_close_runtime_enabled():
        raise GrantError("VERIFIED_CLOSE_RUNTIME_DENIED")


def admit_verified_close(
    connection: object,
    request: VerifiedCloseRequest,
    *,
    event_id: str,
    nested_broker_observation: object | None = None,
) -> PaperAdmission:
    """Admit one verified close through the Lane 4 writer. Default denied."""

    require_verified_close_runtime()
    _refuse_untrusted_coverage(request, nested_broker_observation)
    from swingtrade.alpaca_paper_close_only import require_authenticated_remaining_close

    try:
        view = require_close_capacity_reconciled(
            connection, request.parent_intent_id, request.parent_digest
        )
    except LedgerRejected:
        raise GrantError("VERIFIED_CLOSE_RUNTIME_DENIED") from None
    except LedgerConflict:
        raise GrantError("VERIFIED_CLOSE_CONFLICT") from None
    except LedgerUnavailable:
        raise GrantError("VERIFIED_CLOSE_UNAVAILABLE") from None
    from swingtrade.alpaca_paper_close_capacity_producer import (
        durable_protected_remaining_close,
    )

    remaining = durable_protected_remaining_close(
        connection, request.parent_intent_id, request.parent_digest
    )
    require_authenticated_remaining_close(
        sale_quantity=request.intent.quantity,
        observed_position=request.open_position_quantity,
        cumulative_remaining=remaining,
        reservation_remaining=Decimal(view.remaining_close_quantity),
        unresolved_quantity=Decimal(view.unresolved_quantity),
        outstanding_unknown=Decimal(view.unresolved_quantity) > 0,
    )
    try:
        admission = record_verified_close_intent(connection, request, event_id=event_id)
    except LedgerRejected:
        raise GrantError("VERIFIED_CLOSE_RUNTIME_DENIED") from None
    except LedgerConflict:
        raise GrantError("VERIFIED_CLOSE_CONFLICT") from None
    except LedgerUnavailable:
        raise GrantError("VERIFIED_CLOSE_UNAVAILABLE") from None
    if admission.authorizes_submission:
        raise GrantError("WRITER_AUTHORIZATION_REJECTED")
    return admission


def reserve_verified_close(
    connection: object,
    reservation: CloseReservation,
    *,
    nested_broker_observation: object | None = None,
) -> CloseReservation:
    """Reserve close quantity. Caller coverage_verified is not proof."""

    require_verified_close_runtime()
    if reservation.coverage_verified and nested_broker_observation is None:
        raise GrantError("COVERAGE_PROOF_REQUIRED")
    if reservation.coverage_verified:
        _require_nested_coverage(nested_broker_observation, reservation.coverage_group)
    try:
        return record_close_reservation(connection, reservation)
    except LedgerRejected:
        raise GrantError("VERIFIED_CLOSE_RUNTIME_DENIED") from None
    except LedgerConflict:
        raise GrantError("VERIFIED_CLOSE_CONFLICT") from None
    except LedgerUnavailable:
        raise GrantError("VERIFIED_CLOSE_UNAVAILABLE") from None


def release_verified_close_reservation(
    connection: object,
    reservation: CloseReservation,
    *,
    broker_status: str,
    observation_id: str,
    authenticated_observation: object | None,
) -> CloseReservation:
    """Release only from authenticated broker terminal evidence."""

    require_verified_close_runtime()
    if authenticated_observation is None:
        raise GrantError("BROKER_EVIDENCE_REQUIRED")
    observed_status = str(getattr(authenticated_observation, "status", "") or "")
    observed_id = str(getattr(authenticated_observation, "broker_order_id", "") or "")
    if observed_status != broker_status or observed_id == "":
        raise GrantError("BROKER_IDENTITY_CONFLICT")
    if observation_id == "":
        raise GrantError("BROKER_EVIDENCE_REQUIRED")
    try:
        return release_close_reservation(
            connection,
            reservation,
            broker_status=broker_status,
            observation_id=observation_id,
        )
    except LedgerRejected:
        raise GrantError("VERIFIED_CLOSE_RUNTIME_DENIED") from None
    except LedgerConflict:
        raise GrantError("VERIFIED_CLOSE_CONFLICT") from None
    except LedgerUnavailable:
        raise GrantError("VERIFIED_CLOSE_UNAVAILABLE") from None


def recover_verified_close_capacity(
    connection: object,
    parent_intent_id: str,
    parent_digest: str,
) -> CloseCapacityView:
    """Read durable close capacity. Recovery never authorizes submission."""

    try:
        view = recover_close_capacity(connection, parent_intent_id, parent_digest)
    except LedgerConflict:
        raise GrantError("VERIFIED_CLOSE_CONFLICT") from None
    except (LedgerRejected, LedgerUnavailable):
        raise GrantError("VERIFIED_CLOSE_UNAVAILABLE") from None
    if view.authorizes_submission:
        raise GrantError("WRITER_AUTHORIZATION_REJECTED")
    return view


def build_verified_close_request(
    *,
    intent: PaperIntent,
    parent_intent_id: str,
    parent_digest: str,
    parent_broker_order_id: str,
    filled_quantity: Decimal,
    open_position_quantity: Decimal,
    reserved_close_quantity: Decimal,
    unresolved_exit_quantity: Decimal,
    broker_identity: str,
    source_authorization: str,
    nested_broker_observation: object | None = None,
    outstanding_broker_child_ids: tuple[str, ...] = (),
) -> VerifiedCloseRequest:
    """Build a close request from durable and authenticated broker facts."""

    if source_authorization not in _CLOSE_AUTHORIZATIONS:
        raise GrantError("CLOSE_AUTHORIZATION_REJECTED")
    coverage_group = ""
    coverage_verified = False
    children = outstanding_broker_child_ids
    if nested_broker_observation is not None:
        coverage_group, coverage_verified, children = _nested_coverage(
            nested_broker_observation,
            fallback_children=outstanding_broker_child_ids,
        )
    return VerifiedCloseRequest(
        intent=intent,
        parent_intent_id=parent_intent_id,
        parent_digest=parent_digest,
        parent_broker_order_id=parent_broker_order_id,
        filled_quantity=filled_quantity,
        open_position_quantity=open_position_quantity,
        reserved_close_quantity=reserved_close_quantity,
        unresolved_exit_quantity=unresolved_exit_quantity,
        broker_identity=broker_identity,
        source_authorization=source_authorization,
        coverage_group=coverage_group,
        coverage_verified=coverage_verified,
        outstanding_broker_child_ids=children,
    )


def _refuse_untrusted_coverage(
    request: VerifiedCloseRequest,
    nested_broker_observation: object | None,
) -> None:
    if request.coverage_verified and nested_broker_observation is None:
        raise GrantError("COVERAGE_PROOF_REQUIRED")
    if request.coverage_verified:
        _require_nested_coverage(nested_broker_observation, request.coverage_group)


def _require_nested_coverage(observation: object | None, coverage_group: str) -> None:
    group, verified, _children = _nested_coverage(observation, fallback_children=())
    if not verified or group == "" or (coverage_group and group != coverage_group):
        raise GrantError("COVERAGE_PROOF_REQUIRED")


def _nested_coverage(
    observation: object | None,
    *,
    fallback_children: tuple[str, ...],
) -> tuple[str, bool, tuple[str, ...]]:
    if observation is None:
        return "", False, fallback_children
    legs = getattr(observation, "legs", None)
    if legs is None and isinstance(observation, dict):
        legs = observation.get("legs")
    order_class = str(
        getattr(observation, "order_class", None)
        or (observation.get("order_class") if isinstance(observation, dict) else "")
        or ""
    )
    if order_class not in {"bracket", "oco", "oto"} or not isinstance(legs, list) or not legs:
        return "", False, fallback_children
    children: list[str] = []
    parent_id = str(
        getattr(observation, "broker_order_id", None)
        or getattr(observation, "id", None)
        or (observation.get("id") if isinstance(observation, dict) else "")
        or ""
    )
    for item in legs:
        if not isinstance(item, dict):
            continue
        child_id = str(item.get("id") or "")
        if child_id:
            children.append(child_id)
    if parent_id == "" or len(children) < 1:
        return "", False, fallback_children
    return parent_id, True, tuple(children)
