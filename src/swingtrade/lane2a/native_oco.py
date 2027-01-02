"""Broker-native OCO observation checks for the Lane 2A v5 consumer.

A caller-supplied coverage group is not native OCO proof. Genuine Alpaca
OCO or bracket identity must come from a nested broker observation with
distinct client and broker order identities. Isolated DRY_RUN cannot
originate that observation from the live Alpaca API.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from swingtrade.lane2a.errors import Lane2ARejected

NATIVE_ORDER_CLASSES = frozenset({"oco", "bracket"})
STOP_LEGS = frozenset({"stop_loss", "stop"})
TARGET_LEGS = frozenset({"take_profit", "limit", "target"})


@dataclass(frozen=True)
class BrokerNativeOcoObservation:
    """Normalized nested OCO or bracket observation. Not an operational grant."""

    order_class: str
    coverage_group: str
    account_binding: str
    reservation_id_a: str
    reservation_id_b: str
    client_order_id_a: str
    client_order_id_b: str
    broker_order_id_a: str
    broker_order_id_b: str
    synthetic_boundary: bool
    genuine_broker_native_oco: bool


def originate_native_oco_evidence() -> BrokerNativeOcoObservation:
    """Isolated Lane 2A cannot observe live Alpaca native OCO."""

    raise Lane2ARejected("BROKER_NATIVE_OCO_UNSUPPORTED")


def require_verified_broker_native_oco(
    observation: BrokerNativeOcoObservation | None,
    *,
    account_binding: str,
    coverage_group: str,
    reservation_id_a: str,
    reservation_id_b: str,
    client_order_id_a: str,
    client_order_id_b: str,
    broker_order_id_a: str,
    broker_order_id_b: str,
) -> BrokerNativeOcoObservation:
    """Accept native OCO only from a matching nested broker observation."""

    if observation is None:
        raise Lane2ARejected("BROKER_NATIVE_OCO_UNSUPPORTED")
    if observation.order_class not in NATIVE_ORDER_CLASSES:
        raise Lane2ARejected("BROKER_NATIVE_OCO_UNSUPPORTED")
    if observation.account_binding != account_binding:
        raise Lane2ARejected("ACCOUNT_BINDING_MISMATCH")
    if observation.coverage_group != coverage_group or coverage_group.strip() == "":
        raise Lane2ARejected("NATIVE_OCO_EVIDENCE_REQUIRED")
    expected = {
        reservation_id_a: (client_order_id_a, broker_order_id_a),
        reservation_id_b: (client_order_id_b, broker_order_id_b),
    }
    observed = {
        observation.reservation_id_a: (
            observation.client_order_id_a,
            observation.broker_order_id_a,
        ),
        observation.reservation_id_b: (
            observation.client_order_id_b,
            observation.broker_order_id_b,
        ),
    }
    if expected != observed:
        raise Lane2ARejected("NATIVE_OCO_EVIDENCE_REQUIRED")
    identities = (
        reservation_id_a,
        reservation_id_b,
        client_order_id_a,
        client_order_id_b,
        broker_order_id_a,
        broker_order_id_b,
    )
    if any(item.strip() == "" for item in identities):
        raise Lane2ARejected("NATIVE_OCO_EVIDENCE_REQUIRED")
    if reservation_id_a == reservation_id_b:
        raise Lane2ARejected("NATIVE_OCO_EVIDENCE_REQUIRED")
    if client_order_id_a == client_order_id_b or broker_order_id_a == broker_order_id_b:
        raise Lane2ARejected("NATIVE_OCO_EVIDENCE_REQUIRED")
    if observation.genuine_broker_native_oco and observation.synthetic_boundary:
        raise Lane2ARejected("SYNTHETIC_BOUNDARY_REQUIRED")
    return observation


def observation_from_broker_payload(
    payload: Mapping[str, object],
    *,
    account_binding: str,
    reservation_id_stop: str,
    reservation_id_target: str,
    synthetic_boundary: bool,
) -> BrokerNativeOcoObservation:
    """Normalize a nested OCO or bracket payload. Caller groups are ignored."""

    order_class = str(payload.get("order_class") or "").lower()
    if order_class not in NATIVE_ORDER_CLASSES:
        raise Lane2ARejected("BROKER_NATIVE_OCO_UNSUPPORTED")
    legs = normalize_protection_legs(payload)
    stop = _leg(legs, STOP_LEGS)
    target = _leg(legs, TARGET_LEGS)
    if stop is None or target is None:
        raise Lane2ARejected("BROKER_NATIVE_OCO_UNSUPPORTED")
    coverage_group = str(
        payload.get("oco_group_id") or payload.get("group_id") or payload.get("id") or ""
    )
    if coverage_group.strip() == "":
        raise Lane2ARejected("NATIVE_OCO_EVIDENCE_REQUIRED")
    return BrokerNativeOcoObservation(
        order_class=order_class,
        coverage_group=coverage_group,
        account_binding=account_binding,
        reservation_id_a=reservation_id_stop,
        reservation_id_b=reservation_id_target,
        client_order_id_a=str(stop.get("client_order_id") or ""),
        client_order_id_b=str(target.get("client_order_id") or ""),
        broker_order_id_a=str(stop.get("id") or ""),
        broker_order_id_b=str(target.get("id") or ""),
        synthetic_boundary=synthetic_boundary,
        genuine_broker_native_oco=not synthetic_boundary,
    )


def normalize_protection_legs(payload: Mapping[str, object]) -> list[Mapping[str, object]]:
    """Normalize bracket legs or Alpaca nested OCO parent/child representation."""

    raw_legs = payload.get("legs")
    legs: list[Mapping[str, object]] = []
    if isinstance(raw_legs, list):
        for item in raw_legs:
            if isinstance(item, dict):
                legs.append(item)
    named_stop = _leg(legs, STOP_LEGS)
    named_target = _leg(legs, TARGET_LEGS)
    if named_stop is not None and named_target is not None:
        return legs
    order_class = str(payload.get("order_class") or "").lower()
    role = str(payload.get("order_group_role") or payload.get("leg") or "").lower()
    parent_is_target = order_class == "oco" and (
        role in {"", "take_profit"} or str(payload.get("type") or "").lower() == "limit"
    )
    if parent_is_target and named_stop is not None and named_target is None:
        parent_target = {
            "leg": "take_profit",
            "id": payload.get("id"),
            "client_order_id": payload.get("client_order_id"),
            "status": payload.get("status"),
            "filled_qty": payload.get("filled_qty", "0"),
            "qty": payload.get("qty"),
            "limit_price": payload.get("limit_price"),
        }
        return [parent_target, named_stop]
    return legs


def _leg(
    legs: list[object] | list[Mapping[str, object]], names: frozenset[str]
) -> Mapping[str, object] | None:
    for item in legs:
        if not isinstance(item, dict):
            continue
        role = str(item.get("leg") or item.get("order_group_role") or "")
        if role in names:
            return item
        order_type = str(item.get("type") or "").lower()
        if role == "" and names is STOP_LEGS and order_type in {"stop", "stop_limit"}:
            return item
    return None
