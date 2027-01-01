"""Authenticated close-capacity producer checks. No broker socket."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest

from swingtrade.alpaca_paper_broker_read import BrokerReadError, broker_read_url
from swingtrade.alpaca_paper_broker_serialize import inspect_child_orders
from swingtrade.alpaca_paper_campaign import classify_route
from swingtrade.alpaca_paper_close_capacity_producer import (
    durable_client_token,
    persist_authenticated_broker_receipts,
)
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import approved_test_order, identities
from swingtrade.alpaca_paper_observations import nested_payload, parse_individual_order
from swingtrade.alpaca_paper_verified_close import VERIFIED_CLOSE_RUNTIME_ENABLED
from swingtrade.execution_ledger import LedgerRejected
from swingtrade.execution_ledger_paper_close import (
    CLOSE_CAPACITY_POLICY_ACCEPTED,
    ChildBrokerObservation,
    authenticated_close_capacity_producer,
    record_child_broker_observation,
)

_NOW = datetime(2026, 12, 30, 15, 0, tzinfo=UTC)


def _order():
    return approved_test_order(
        limit_price=Decimal("338"),
        campaign_id="camp-producer",
        account_id="acct-producer",
        session_id="sess-20261230",
        instruction_id="direct_aapl_producer_unit",
    )


def _parent_body(client_order_id: str, **overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "id": "brkparent001",
        "client_order_id": client_order_id,
        "symbol": "AAPL",
        "side": "buy",
        "type": "limit",
        "time_in_force": "day",
        "qty": "1",
        "filled_qty": "1",
        "status": "filled",
        "order_class": "bracket",
        "created_at": "2026-12-30T14:59:00Z",
        "updated_at": "2026-12-30T15:00:00Z",
        "filled_at": "2026-12-30T15:00:00Z",
        "filled_avg_price": "338.10",
        "legs": [
            {
                "id": "brkstop001",
                "client_order_id": "lane2childstop0001",
                "symbol": "AAPL",
                "side": "sell",
                "type": "stop",
                "qty": "1",
                "filled_qty": "0",
                "status": "new",
            },
            {
                "id": "brktgt0001",
                "client_order_id": "lane2childtgt00001",
                "symbol": "AAPL",
                "side": "sell",
                "type": "limit",
                "qty": "1",
                "filled_qty": "0",
                "status": "held",
            },
        ],
    }
    body.update(overrides)
    return body


def _parse(body: dict[str, object], client_order_id: str):
    return parse_individual_order(
        body,
        route="order_client",
        lookup_identity=client_order_id,
        observed_at=_NOW,
        session_id="sess-20261230",
        campaign_id="camp-producer",
        account_id="acct-producer",
    )


def test_parse_retains_authenticated_nested_legs() -> None:
    order = _order()
    _intent, _identity, broker_id = identities(order, observed_at=_NOW)
    observation = _parse(_parent_body(broker_id), broker_id)
    assert observation.order_class == "bracket"
    assert len(observation.nested_legs) == 2
    children = inspect_child_orders(nested_payload(observation), parent_filled=True)
    assert {child.broker_order_id for child in children} == {"brkstop001", "brktgt0001"}
    assert all(child.live_protection is False or child.status == "new" for child in children)
    assert all(child.quantity == Decimal("1") for child in children)
    assert all(child.fill_quantity == Decimal("0") for child in children)


def test_nested_order_lookup_is_allowlisted_and_other_queries_denied() -> None:
    url = broker_read_url("order_id", order_id="brkparent001")
    assert url.endswith("/v2/orders/brkparent001?nested=true")
    assert classify_route("GET", url) == "READ"
    with pytest.raises(Exception) as denied:
        classify_route("GET", "https://paper-api.alpaca.markets/v2/orders/brkparent001?nested=false")
    assert denied.value.reason == "ROUTE_DENIED"


def test_lane2_client_ids_bind_to_lane4_tokens() -> None:
    token = durable_client_token("lane2" + ("a" * 64))
    assert token.startswith("c")
    assert len(token) == 21
    assert durable_client_token("client_stop_001") == "client_stop_001"


def test_forged_mapping_and_namespace_are_not_authenticated() -> None:
    order = _order()
    intent, _identity, broker_id = identities(order, observed_at=_NOW)
    with pytest.raises(GrantError) as mapped:
        persist_authenticated_broker_receipts(
            object(),
            order=order,
            intent=intent,
            digest="a" * 64,
            observation=_parent_body(broker_id),
            broker_client_order_id=broker_id,
        )
    assert mapped.value.reason == "BROKER_EVIDENCE_REQUIRED"
    with pytest.raises(GrantError) as forged:
        persist_authenticated_broker_receipts(
            object(),
            order=order,
            intent=intent,
            digest="a" * 64,
            observation=SimpleNamespace(
                client_order_id=broker_id,
                broker_order_id="brkparent001",
                status="filled",
            ),
            broker_client_order_id=broker_id,
        )
    assert forged.value.reason == "BROKER_EVIDENCE_REQUIRED"


def test_producer_context_alone_cannot_persist_operational_receipt() -> None:
    observation = ChildBrokerObservation(
        observation_id="observe_chd_001",
        parent_intent_id="intent_parent_001",
        parent_digest="a" * 64,
        account_binding="b" * 64,
        environment="alpaca_paper",
        symbol="AAPL",
        instrument_id="instrument_equity",
        parent_broker_order_id="brkparent001",
        broker_order_id="brkstop001",
        client_order_id="client_stop_001",
        side="SELL",
        quantity=Decimal("1"),
        fill_quantity=Decimal("0"),
        broker_status="new",
        observed_at="2026-12-30T15:00:00Z",
        provenance="BROKER_OBSERVATION",
    )
    with authenticated_close_capacity_producer():
        with pytest.raises(LedgerRejected):
            record_child_broker_observation(object(), observation)


def test_stored_lane4a_identity_without_durable_proof_is_rejected() -> None:
    from dataclasses import replace

    order = _order()
    intent, _identity, _primary_broker = identities(order, observed_at=_NOW)
    stored_intent = replace(
        intent,
        intent_id="intent_6eaba3745d438859e5a635d6",
        client_order_id="client_50c3a714a14702b428e50201",
    )
    stored_broker = "lane2c3dd0d81ff68f038babe766a77746937"
    observation = _parse(_parent_body(stored_broker), stored_broker)
    with pytest.raises(GrantError) as caught:
        persist_authenticated_broker_receipts(
            object(),
            order=order,
            intent=stored_intent,
            digest="a" * 64,
            observation=observation,
            broker_client_order_id=stored_broker,
        )
    assert caught.value.reason == "BROKER_IDENTITY_CONFLICT"


def test_lane4a_prefix_identity_is_not_the_authoritative_broker_id() -> None:
    from swingtrade.alpaca_paper_broker_identity import lane2_broker_client_order_id

    order = _order()
    intent, identity, broker_id = identities(order, observed_at=_NOW)
    lane4a_shaped = "lane2" + ("ab" * 16)
    assert broker_id == lane2_broker_client_order_id(identity)
    assert lane4a_shaped != broker_id
    assert lane4a_shaped.startswith("lane2")
    observation = _parse(_parent_body(lane4a_shaped), lane4a_shaped)
    with pytest.raises(GrantError) as caught:
        persist_authenticated_broker_receipts(
            object(),
            order=order,
            intent=intent,
            digest="a" * 64,
            observation=observation,
            broker_client_order_id=lane4a_shaped,
        )
    assert caught.value.reason == "BROKER_IDENTITY_CONFLICT"


def test_historical_writer_token_is_not_a_broker_identity() -> None:
    order = _order()
    intent, _identity, _broker_id = identities(order, observed_at=_NOW)
    historical = "client_50c3a714a14702b428e50201"
    with pytest.raises(Exception) as caught:
        _parse(_parent_body(historical), historical)
    assert getattr(caught.value, "reason", "") == "CLIENT_ORDER_ID_REJECTED"
    assert intent.client_order_id != historical


def test_cross_account_observation_is_rejected() -> None:
    order = _order()
    intent, _identity, broker_id = identities(order, observed_at=_NOW)
    observation = parse_individual_order(
        _parent_body(broker_id),
        route="order_client",
        lookup_identity=broker_id,
        observed_at=_NOW,
        session_id="sess-20261230",
        campaign_id="camp-producer",
        account_id="acct-other",
    )
    with pytest.raises(GrantError) as caught:
        persist_authenticated_broker_receipts(
            object(),
            order=order,
            intent=intent,
            digest="a" * 64,
            observation=observation,
            broker_client_order_id=broker_id,
        )
    assert caught.value.reason == "BROKER_IDENTITY_CONFLICT"


def test_missing_child_client_id_fails_closed() -> None:
    order = _order()
    _intent, _identity, broker_id = identities(order, observed_at=_NOW)
    body = _parent_body(broker_id)
    legs = list(body["legs"])  # type: ignore[arg-type]
    legs[0] = dict(legs[0])
    legs[0]["client_order_id"] = ""
    body["legs"] = legs
    with pytest.raises(BrokerReadError) as caught:
        _parse(body, broker_id)
    assert caught.value.reason == "CLIENT_ORDER_ID_REJECTED"


def test_replaced_child_status_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    from swingtrade import alpaca_paper_close_capacity_producer as producer

    order = _order()
    intent, _identity, broker_id = identities(order, observed_at=_NOW)
    body = _parent_body(broker_id)
    legs = list(body["legs"])  # type: ignore[arg-type]
    legs[0] = dict(legs[0])
    legs[0]["status"] = "replaced"
    body["legs"] = legs
    observation = _parse(body, broker_id)
    monkeypatch.setattr(producer, "_writer_connection", lambda _connection: True)
    monkeypatch.setattr(
        producer,
        "_recover_parent",
        lambda *_args, **_kwargs: SimpleNamespace(
            outcome="FILL",
            broker_order_id="brkparent001",
            observed_at="2026-12-30T15:00:00Z",
            authorizes_submission=False,
        ),
    )
    monkeypatch.setattr(producer, "close_capacity_policy_accepted", lambda: True)
    with pytest.raises(GrantError) as caught:
        persist_authenticated_broker_receipts(
            object(),
            order=order,
            intent=intent,
            digest="a" * 64,
            observation=observation,
            broker_client_order_id=broker_id,
        )
    assert caught.value.reason == "CLOSE_CAPACITY_REPLACEMENT_UNSUPPORTED"


def test_policy_and_verified_close_remain_denied() -> None:
    assert CLOSE_CAPACITY_POLICY_ACCEPTED is False
    assert VERIFIED_CLOSE_RUNTIME_ENABLED is False


def test_live_admission_and_missing_authority_remain_denied() -> None:
    from swingtrade.alpaca_paper_campaign import classify_route
    from swingtrade.alpaca_paper_lifecycle import RUNTIME_ROLE_CERTIFIED, require_prerequisites
    from swingtrade.alpaca_paper_production_runtime import PRODUCTION_ACTIVATION
    from tests.unit.test_alpaca_paper_lifecycle import _NOW as lifecycle_now
    from tests.unit.test_alpaca_paper_lifecycle import _observed, _order, _session

    with pytest.raises(Exception) as live:
        classify_route("GET", "https://api.alpaca.markets/v2/clock")
    assert live.value.reason == "LIVE_HOST_DENIED"
    with pytest.raises(GrantError) as ceiling:
        require_prerequisites(_order(), _session(), _observed(day_count=3), now=lifecycle_now)
    assert ceiling.value.reason == "RISK_LIMIT_EXHAUSTED"
    with pytest.raises(GrantError) as role:
        require_prerequisites(
            _order(), _session(runtime_role_certified=False), _observed(), now=lifecycle_now
        )
    assert role.value.reason == "RUNTIME_ROLE_UNCERTIFIED"
    assert RUNTIME_ROLE_CERTIFIED is False
    assert PRODUCTION_ACTIVATION is False
