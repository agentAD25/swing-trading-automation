"""Combined Lane 2A production-path acceptance on disposable PostgreSQL.

Uses the certified Lane 2 dispatcher and native bracket serializer, the
actual authenticated receipt producer, Lane 4 close-capacity.7, and Lane 4A
v8 durability. Only external provider transport is isolated. This is not
PAPER acceptance and does not authorize submission.
"""

from __future__ import annotations

import importlib
import os
import sys
from decimal import Decimal
from pathlib import Path

import pytest

from swingtrade.lane2a.autonomous import (
    production_autonomous_route_enabled,
    reconcile_protective_exits,
    run_autonomous_protected_lifecycle,
)
from swingtrade.lane2a.broker import SyntheticLane2ABroker
from swingtrade.lane2a.close_capacity import (
    _bind_module,
    close_capacity_module,
    producer_module,
)
from swingtrade.lane2a.lane4a_consumer import Lane4ADurabilityAdapter
from swingtrade.lane2a.lifecycle import confirm_entry_fill, trigger_protective_leg
from swingtrade.lane2a.serializer import serialize_entry
from tests.integration.lane2a_v5_support import (
    NOW,
    binding,
    bound_handoff,
    engine,
    prepare,
    stored_admission,
    truncate_lane4a,
)
from tests.unit.lane2a_support import engineering_grant

LANE2_ROOT = Path(
    os.environ.get("LANE2_SOURCE_ROOT", r"D:\SwingTrade\lane2-63d0f19-readonly")
)


@pytest.fixture(scope="module")
def pg_engine():
    eng = engine()
    prepare(eng)
    yield eng
    eng.dispose()


@pytest.fixture(autouse=True)
def _isolate_rows(pg_engine):
    original_lifecycle = sys.modules.get("swingtrade.alpaca_paper_lifecycle")
    original_dispatch = sys.modules.get("swingtrade.alpaca_paper_dispatch")
    truncate_lane4a(pg_engine)
    yield
    if original_lifecycle is not None:
        sys.modules["swingtrade.alpaca_paper_lifecycle"] = original_lifecycle
    if original_dispatch is not None:
        sys.modules["swingtrade.alpaca_paper_dispatch"] = original_dispatch


def _adapter(pg_engine) -> Lane4ADurabilityAdapter:
    return Lane4ADurabilityAdapter(
        pg_engine,
        binding=binding(),
        lease_owner="lane2a-consumer",
        now=lambda: NOW,
    )


def _grant(**overrides: object):
    values: dict[str, object] = {
        "grant_id": "CURRENT_AAPL_BUY_1_LIMIT_DAY",
        "max_notional": Decimal("500"),
    }
    values.update(overrides)
    return engineering_grant(**values)


def _bind_certified_lane2_dispatch() -> tuple[object, object, object]:
    producer_module()
    src = LANE2_ROOT / "src" / "swingtrade"
    lifecycle = _bind_module(
        "swingtrade.alpaca_paper_lifecycle",
        str(src / "alpaca_paper_lifecycle.py"),
    )
    dispatch = _bind_module(
        "swingtrade.alpaca_paper_dispatch",
        str(src / "alpaca_paper_dispatch.py"),
    )
    serialize = importlib.import_module("swingtrade.alpaca_paper_broker_serialize")
    return lifecycle, dispatch, serialize


def _statsedge_order(lifecycle: object, handoff, *, protected: bool):
    values: dict[str, object] = {
        "symbol": "AAPL",
        "side": "BUY",
        "quantity": Decimal("1"),
        "limit_price": Decimal("190.50"),
        "order_type": "LIMIT",
        "time_in_force": "DAY",
        "campaign_id": handoff.campaign_id,
        "account_id": handoff.account_id,
        "session_id": binding().session_id,
        "host": "paper-api.alpaca.markets",
        "track": "STATSEDGE",
        "provenance_id": handoff.source_content_digest,
        "instruction_id": handoff.source_instruction_id,
    }
    if protected:
        values["stop_price"] = Decimal("180.00")
        values["take_profit_limit"] = Decimal("200.00")
    return lifecycle.ApprovedOrder(**values)


def test_production_dispatch_and_protective_routes_remain_default_denied(
    pg_engine,
) -> None:
    lifecycle, dispatch, serialize = _bind_certified_lane2_dispatch()
    grant = importlib.import_module("swingtrade.alpaca_paper_grant")
    handoff = bound_handoff(pg_engine, "c2apdn01", protected=True)
    admission = stored_admission(pg_engine, handoff.approval_request_id)
    assert admission is not None
    identity_order = _statsedge_order(lifecycle, handoff, protected=False)
    _intent, _identity, broker_id = lifecycle.identities(identity_order, observed_at=NOW)
    assert broker_id == admission["client_order_id"]
    order = _statsedge_order(lifecycle, handoff, protected=True)
    assert serialize.LANE2A_PROTECTIVE_ROUTES_ENABLED is False
    with pytest.raises(grant.GrantError) as denied:
        dispatch.build_paper_order_request(
            order, broker_client_order_id=admission["client_order_id"]
        )
    assert denied.value.reason == "PROTECTIVE_ROUTES_DISABLED"
    with pytest.raises(grant.GrantError):
        dispatch.dispatch_paper_order(
            order, broker_client_order_id=admission["client_order_id"]
        )
    assert production_autonomous_route_enabled() is False
    close = close_capacity_module()
    assert close.CLOSE_CAPACITY_POLICY_ACCEPTED is False


def test_isolated_native_bracket_dispatch_consumes_producer_and_closes(
    pg_engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    lifecycle, dispatch, serialize = _bind_certified_lane2_dispatch()
    close = close_capacity_module()
    monkeypatch.setattr(close, "CLOSE_CAPACITY_POLICY_ACCEPTED", True)
    monkeypatch.setattr(serialize, "LANE2A_PROTECTIVE_ROUTES_ENABLED", True)
    handoff = bound_handoff(pg_engine, "c2apth01", protected=True)
    adapter = _adapter(pg_engine)
    admission = stored_admission(pg_engine, handoff.approval_request_id)
    assert admission is not None
    stored = admission["client_order_id"]
    identity_order = _statsedge_order(lifecycle, handoff, protected=False)
    _intent, _identity, broker_id = lifecycle.identities(identity_order, observed_at=NOW)
    order = _statsedge_order(lifecycle, handoff, protected=True)
    assert broker_id == stored
    payload = dispatch.build_paper_order_request(order, broker_client_order_id=stored)
    native = serialize.serialize_bracket(
        symbol="AAPL",
        quantity=Decimal("1"),
        side="BUY",
        client_order_id=stored,
        take_profit_limit=Decimal("200.00"),
        stop_price=Decimal("180.00"),
        limit_price=Decimal("190.50"),
    )
    assert payload["order_class"] == "bracket"
    assert payload == native
    preview = serialize_entry(handoff, stored, "BRACKET")
    assert preview["order_class"] == "bracket"
    assert preview["extended_hours"] is False
    broker = SyntheticLane2ABroker()
    entered = run_autonomous_protected_lifecycle(
        handoff,
        now=NOW,
        durability=adapter,
        broker=broker,
        grant=_grant(),
    )
    assert entered.entry_state == "ACKNOWLEDGED"
    assert entered.filled_qty == Decimal("0")
    assert len(broker.calls) == 1
    submitted = broker.calls[0]
    assert submitted["client_order_id"] == stored
    assert submitted["order_class"] == "bracket"
    assert submitted["extended_hours"] is False
    assert submitted["take_profit"] == native["take_profit"]
    assert submitted["stop_loss"] == native["stop_loss"]
    confirm_entry_fill(handoff, adapter, broker, filled_qty=Decimal("1"))
    recovered = adapter.recover_close_capacity_view(handoff.source_instruction_id)
    assert recovered.reserved_quantity == "1"
    identity, nested, children = _nested(pg_engine, adapter, handoff.source_instruction_id)
    assert nested is not None
    assert nested["order_class"] == "bracket"
    assert nested["coverage_group"] == ""
    assert len(children) == 2
    trigger_protective_leg(handoff, adapter, broker, leg="take_profit")
    closed = reconcile_protective_exits(handoff, adapter, broker)
    assert closed.reason == "CLOSED"
    assert all(call.get("side") != "sell" for call in broker.calls)
    reserved = adapter.recover_close_capacity_view(
        handoff.source_instruction_id
    ).reserved_quantity
    assert reserved == "0"
    reconstructed = adapter.reconstruct_after_restart(handoff.source_instruction_id)
    assert reconstructed["client_order_id"] == stored
    assert reconstructed["may_resubmit"] is False
    assert reconstructed["authorizes_submission"] is False
    economics = reconstructed["fill_economics"]
    assert economics["prices_complete"] is True
    assert economics["realized_paper_pnl"] is not None
    fresh = _adapter(pg_engine)
    replay = fresh.recover_durable(handoff.source_instruction_id)
    assert replay.closed is True
    assert identity["client_order_id"] == stored


def _nested(pg_engine, adapter, instruction_id: str):
    close = close_capacity_module()
    with pg_engine.begin() as connection:
        identity = adapter._close_parent_identity(connection, instruction_id)
        nested = close._latest_nested(connection, identity["intent_id"], "")
        children = []
        if nested is not None:
            for child_id in nested.get("child_broker_order_ids", []):
                children.append(
                    close._latest_child(connection, identity["intent_id"], str(child_id))
                )
        return identity, nested, children
