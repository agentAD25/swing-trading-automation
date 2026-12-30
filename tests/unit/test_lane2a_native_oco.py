"""Native OCO observation checks. Caller coverage groups are not proof."""

from __future__ import annotations

import pytest

from swingtrade.lane2a.errors import Lane2ARejected
from swingtrade.lane2a.native_oco import (
    BrokerNativeOcoObservation,
    observation_from_broker_payload,
    originate_native_oco_evidence,
    require_verified_broker_native_oco,
)

ACCOUNT = "cd" * 32


def _observation(**overrides: object) -> BrokerNativeOcoObservation:
    values: dict[str, object] = {
        "order_class": "bracket",
        "coverage_group": "parent-1",
        "account_binding": ACCOUNT,
        "reservation_id_a": "res-stop",
        "reservation_id_b": "res-tgt",
        "client_order_id_a": "client-stop",
        "client_order_id_b": "client-tgt",
        "broker_order_id_a": "broker-stop",
        "broker_order_id_b": "broker-tgt",
        "synthetic_boundary": True,
        "genuine_broker_native_oco": False,
    }
    values.update(overrides)
    return BrokerNativeOcoObservation(**values)  # type: ignore[arg-type]


def test_originate_native_oco_is_unsupported_in_isolated_scope() -> None:
    with pytest.raises(Lane2ARejected) as caught:
        originate_native_oco_evidence()
    assert caught.value.reason == "BROKER_NATIVE_OCO_UNSUPPORTED"


def test_caller_group_without_observation_is_rejected() -> None:
    with pytest.raises(Lane2ARejected) as caught:
        require_verified_broker_native_oco(
            None,
            account_binding=ACCOUNT,
            coverage_group="caller-group",
            reservation_id_a="res-stop",
            reservation_id_b="res-tgt",
            client_order_id_a="client-stop",
            client_order_id_b="client-tgt",
            broker_order_id_a="broker-stop",
            broker_order_id_b="broker-tgt",
        )
    assert caught.value.reason == "BROKER_NATIVE_OCO_UNSUPPORTED"


def test_simple_order_payload_is_not_native_oco() -> None:
    with pytest.raises(Lane2ARejected) as caught:
        observation_from_broker_payload(
            {"order_class": "simple", "id": "parent-1", "legs": []},
            account_binding=ACCOUNT,
            reservation_id_stop="res-stop",
            reservation_id_target="res-tgt",
            synthetic_boundary=True,
        )
    assert caught.value.reason == "BROKER_NATIVE_OCO_UNSUPPORTED"


def test_nested_bracket_payload_normalizes_distinct_identities() -> None:
    observation = observation_from_broker_payload(
        {
            "id": "parent-1",
            "order_class": "bracket",
            "legs": [
                {
                    "leg": "stop_loss",
                    "id": "broker-stop",
                    "client_order_id": "client-stop",
                },
                {
                    "leg": "take_profit",
                    "id": "broker-tgt",
                    "client_order_id": "client-tgt",
                },
            ],
        },
        account_binding=ACCOUNT,
        reservation_id_stop="res-stop",
        reservation_id_target="res-tgt",
        synthetic_boundary=True,
    )
    verified = require_verified_broker_native_oco(
        observation,
        account_binding=ACCOUNT,
        coverage_group="parent-1",
        reservation_id_a="res-stop",
        reservation_id_b="res-tgt",
        client_order_id_a="client-stop",
        client_order_id_b="client-tgt",
        broker_order_id_a="broker-stop",
        broker_order_id_b="broker-tgt",
    )
    assert verified.genuine_broker_native_oco is False
    assert verified.synthetic_boundary is True


def test_synthetic_observation_cannot_claim_genuine_native_oco() -> None:
    with pytest.raises(Lane2ARejected) as caught:
        require_verified_broker_native_oco(
            _observation(genuine_broker_native_oco=True),
            account_binding=ACCOUNT,
            coverage_group="parent-1",
            reservation_id_a="res-stop",
            reservation_id_b="res-tgt",
            client_order_id_a="client-stop",
            client_order_id_b="client-tgt",
            broker_order_id_a="broker-stop",
            broker_order_id_b="broker-tgt",
        )
    assert caught.value.reason == "SYNTHETIC_BOUNDARY_REQUIRED"
