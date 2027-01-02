"""Primary protected production-path checks. Isolated transport only."""

from __future__ import annotations

import json
import os
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from swingtrade.alpaca_paper_broker_identity import (
    IDENTITY_CONTRACT,
    lane2_broker_client_order_id,
    require_lane2_broker_client_order_id,
    writer_token_is_not_broker_id,
)
from swingtrade.alpaca_paper_broker_serialize import LANE2A_PROTECTIVE_ROUTES_ENABLED
from swingtrade.alpaca_paper_close_only import require_authenticated_remaining_close
from swingtrade.alpaca_paper_dispatch import build_paper_order_request
from swingtrade.alpaca_paper_fill_economics import realized_protected_paper_pnl
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import (
    approved_test_order,
    consume_executable_statsedge,
    economic_identity,
    identities,
)
from swingtrade.alpaca_paper_production_runtime import (
    PRODUCTION_ACTIVATION,
    discover_unattended_statsedge_instruction,
    dispatch_production,
    run_scheduled_cycle,
)
from swingtrade.alpaca_paper_release_consume import MemoryReleaseStore
from swingtrade.alpaca_paper_statsedge_consumer import instruction_from_forward_handoff
from swingtrade.alpaca_paper_verified_close import VERIFIED_CLOSE_RUNTIME_ENABLED
from swingtrade.execution_ledger_paper_close import CLOSE_CAPACITY_POLICY_ACCEPTED
from swingtrade.lane3a.projection import lane2_supports_protection
from swingtrade.lane4a.digest import canonical_token
from tests.unit.test_alpaca_paper_lifecycle import _NOW, Connections, MemoryLedger
from tests.unit.test_alpaca_paper_statsedge_unattended_production import (
    _NOW as _STATSEDGE_NOW,
)
from tests.unit.test_alpaca_paper_statsedge_unattended_production import (
    _bind_statsedge,
    _packet,
)
from tests.unit.test_alpaca_paper_unattended_runtime import _policy

_SRC = Path(__file__).resolve().parents[2] / "src" / "swingtrade"


@pytest.fixture(autouse=True)
def _restore_unattended_runtime_flag() -> object:
    previous = os.environ.get("LANE2_UNATTENDED_RUNTIME")
    yield
    if previous is None:
        os.environ.pop("LANE2_UNATTENDED_RUNTIME", None)
    else:
        os.environ["LANE2_UNATTENDED_RUNTIME"] = previous


def _enable_isolated_protection(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_broker_serialize.LANE2A_PROTECTIVE_ROUTES_ENABLED",
        True,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.LANE2A_PROTECTIVE_ROUTES_ENABLED",
        True,
    )


def _protected_order():
    return approved_test_order(
        limit_price=Decimal("10"),
        campaign_id="camp",
        account_id="acct",
        session_id="sess",
        instruction_id="direct_aapl_protected_01",
        stop_price=Decimal("9"),
        take_profit_limit=Decimal("12"),
    )


def test_source_protective_and_activation_gates_stay_disabled() -> None:
    assert LANE2A_PROTECTIVE_ROUTES_ENABLED is False
    assert PRODUCTION_ACTIVATION is False
    assert VERIFIED_CLOSE_RUNTIME_ENABLED is False
    assert CLOSE_CAPACITY_POLICY_ACCEPTED is False
    runtime = (_SRC / "alpaca_paper_production_runtime.py").read_text(encoding="utf-8")
    serialize = (_SRC / "alpaca_paper_broker_serialize.py").read_text(encoding="utf-8")
    dispatch = (_SRC / "alpaca_paper_dispatch.py").read_text(encoding="utf-8")
    assert "PRODUCTION_ACTIVATION = False" in runtime
    assert "LANE2A_PROTECTIVE_ROUTES_ENABLED = False" in serialize
    assert "serialize_bracket(" in dispatch
    assert "serialize_simple_limit_day(" in dispatch


def test_identity_helper_preserves_lane2_broker_id() -> None:
    order = approved_test_order(
        limit_price=Decimal("10"),
        campaign_id="camp",
        account_id="acct",
        session_id="sess",
    )
    intent, identity, broker_id = identities(order, observed_at=_NOW)
    assert IDENTITY_CONTRACT == "lane2.broker_client_order_id.1"
    assert broker_id == lane2_broker_client_order_id(identity)
    assert broker_id.startswith("lane2")
    writer_token_is_not_broker_id(intent.client_order_id, broker_id)
    with pytest.raises(GrantError) as caught:
        require_lane2_broker_client_order_id("client_" + ("a" * 24))
    assert caught.value.reason == "CLIENT_ORDER_ID_REJECTED"


def test_complete_protection_is_refused_while_routes_disabled() -> None:
    with pytest.raises(GrantError) as caught:
        _protected_order()
    assert caught.value.reason == "PROTECTIVE_ROUTES_DISABLED"


def test_incomplete_protection_is_ineligible(monkeypatch: pytest.MonkeyPatch) -> None:
    _enable_isolated_protection(monkeypatch)
    with pytest.raises(GrantError) as caught:
        approved_test_order(
            limit_price=Decimal("10"),
            campaign_id="camp",
            account_id="acct",
            session_id="sess",
            stop_price=Decimal("9"),
        )
    assert caught.value.reason == "PROTECTION_INCOMPLETE"


def test_authenticated_packet_retains_stop_and_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_statsedge_consumer.economic_admission_accepted",
        lambda: True,
    )
    loaded = instruction_from_forward_handoff(
        _packet(stop_loss="9", targets="12")
    )
    assert loaded.stop_price == Decimal("9")
    assert loaded.take_profit_limit == Decimal("12")
    with pytest.raises(GrantError) as caught:
        consume_executable_statsedge(
            loaded,
            campaign_id="camp",
            account_id="acct",
            session_id="sess",
        )
    assert caught.value.reason == "PROTECTIVE_ROUTES_DISABLED"


def test_multiple_targets_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_statsedge_consumer.economic_admission_accepted",
        lambda: True,
    )
    with pytest.raises(GrantError) as caught:
        instruction_from_forward_handoff(_packet(stop_loss="9", targets="12,13"))
    assert caught.value.reason == "MULTIPLE_TARGETS_UNSUPPORTED"


def test_isolated_bracket_serialization_uses_authenticated_economics(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _enable_isolated_protection(monkeypatch)
    order = _protected_order()
    broker_id = identities(order, observed_at=_NOW)[2]
    body = build_paper_order_request(order, broker_client_order_id=broker_id)
    assert body["order_class"] == "bracket"
    assert body["limit_price"] == "10"
    assert body["take_profit"] == {"limit_price": "12"}
    assert body["stop_loss"] == {"stop_price": "9"}
    assert str(body["client_order_id"]).startswith("lane2")
    unprotected = approved_test_order(
        limit_price=Decimal("10"),
        campaign_id="camp",
        account_id="acct",
        session_id="sess",
    )
    simple = build_paper_order_request(
        unprotected,
        broker_client_order_id=identities(unprotected, observed_at=_NOW)[2],
    )
    assert "order_class" not in simple
    assert simple["type"] == "limit"


def test_remaining_reservation_is_not_broker_position() -> None:
    with pytest.raises(GrantError) as closed:
        require_authenticated_remaining_close(
            sale_quantity=Decimal("1"),
            observed_position=Decimal("0"),
            cumulative_remaining=Decimal("0"),
            reservation_remaining=Decimal("1"),
        )
    assert closed.value.reason == "ZERO_AVAILABLE_LONG"
    remaining = require_authenticated_remaining_close(
        sale_quantity=Decimal("0.4"),
        observed_position=Decimal("0.4"),
        cumulative_remaining=Decimal("0.4"),
        reservation_remaining=Decimal("1"),
    )
    assert remaining == Decimal("0.4")
    with pytest.raises(GrantError) as oversell:
        require_authenticated_remaining_close(
            sale_quantity=Decimal("1"),
            observed_position=Decimal("0.4"),
            cumulative_remaining=Decimal("0.4"),
            reservation_remaining=Decimal("1"),
        )
    assert oversell.value.reason == "OVERSELL_DENIED"
    with pytest.raises(GrantError) as unknown:
        require_authenticated_remaining_close(
            sale_quantity=Decimal("1"),
            observed_position=Decimal("1"),
            cumulative_remaining=Decimal("1"),
            outstanding_unknown=True,
        )
    assert unknown.value.reason == "PENDING_CLOSE"


def _bind_aapl_production(
    monkeypatch: pytest.MonkeyPatch,
    *,
    ledger: MemoryLedger,
    store: MemoryReleaseStore,
    links: Connections,
) -> list[dict[str, object]]:
    from tests.unit.test_alpaca_paper_public_cli_e2e import _bind_positive_path

    _bind_positive_path(monkeypatch, ledger=ledger, store=store, links=links)
    captured: list[dict[str, object]] = []

    def isolated(method: str, url: str, payload: bytes) -> dict[str, object]:
        assert method == "POST"
        assert url == "https://paper-api.alpaca.markets/v2/orders"
        body = json.loads(payload.decode("utf-8"))
        captured.append(body)
        return {
            "status": "accepted",
            "client_order_id": body["client_order_id"],
            "symbol": "AAPL",
            "id": "paper-prot-1",
            "filled_qty": "0",
        }

    monkeypatch.setattr(
        "swingtrade.alpaca_paper_dispatch.paper_https_order_transport",
        isolated,
    )
    identity = {"commit": "a" * 40, "tree": "b" * 40, "status": "VERIFIED"}
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_m13_acceptance.checkout_identity", lambda: identity
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.operational_order_gate",
        lambda: None,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.load_standing_authorization",
        lambda now=None: _policy(),
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.evaluate_premarket_readiness",
        lambda **_kwargs: {"status": "READY"},
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.load_runtime_delegated_signer",
        lambda: b"delegated",
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.production_activation_effective",
        lambda: True,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_campaign._session_start",
        lambda _root: _STATSEDGE_NOW - timedelta(minutes=10),
    )
    from swingtrade.alpaca_paper_lifecycle import ObservationSet

    monkeypatch.setattr(
        "swingtrade.alpaca_paper_operational_observations.collect_operational_observations",
        lambda **_kwargs: ObservationSet(
            account_id="acct",
            clock_open=True,
            asset_tradable=True,
            position=Decimal("0"),
            open_orders=0,
            day_count=0,
            campaign_count=0,
            observed_at=_STATSEDGE_NOW,
        ),
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_campaign.renew_unattended_session",
        lambda: "SESSION_ALREADY_CURRENT",
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.inspect_durable_consume_classes",
        lambda: [],
    )
    from tests.unit.test_alpaca_paper_public_cli_e2e import _Grant

    monkeypatch.setattr(
        "swingtrade.alpaca_paper_campaign.authorize_campaign", lambda: _Grant()
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.authorize_campaign", lambda: _Grant()
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.IntegratedPaperLedger", lambda: ledger
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_operational_release.load_published_release",
        lambda: (
            {
                "instruction_id": "direct_aapl_protected_01",
                "track": "DIRECT_AAPL",
                "commit": "a" * 40,
                "tree": "b" * 40,
                "side": "BUY",
            },
            "a" * 64,
        ),
    )
    return captured


def test_aapl_protected_dispatch_serializes_native_bracket(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _enable_isolated_protection(monkeypatch)
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)
    calls = _bind_aapl_production(
        monkeypatch, ledger=ledger, store=store, links=links
    )
    result = dispatch_production(
        {
            "symbol": "AAPL",
            "side": "BUY",
            "source": "DIRECT_AAPL",
            "quantity": "1",
            "limit_price": "10",
            "stop_loss": "9",
            "take_profit": "12",
            "host": "paper-api.alpaca.markets",
            "instruction_id": "direct_aapl_protected_01",
            "activate_only": "False",
        },
        now=_STATSEDGE_NOW,
    )
    assert result["status"] == "SUBMITTED", result
    assert result["submit_calls"] == 1
    assert result["live"] == "DENIED"
    assert len(calls) == 1
    assert calls[0]["order_class"] == "bracket"
    assert calls[0]["take_profit"] == {"limit_price": "12"}
    assert calls[0]["stop_loss"] == {"stop_price": "9"}


def test_aapl_protected_dispatch_default_denies_without_route_grant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)
    calls = _bind_aapl_production(
        monkeypatch, ledger=ledger, store=store, links=links
    )
    result = dispatch_production(
        {
            "symbol": "AAPL",
            "side": "BUY",
            "source": "DIRECT_AAPL",
            "quantity": "1",
            "limit_price": "10",
            "stop_loss": "9",
            "take_profit": "12",
            "host": "paper-api.alpaca.markets",
            "instruction_id": "direct_aapl_protected_01",
            "activate_only": "False",
        },
        now=_STATSEDGE_NOW,
    )
    assert result["status"] == "BLOCKED"
    assert result["reason"] == "PROTECTIVE_ROUTES_DISABLED"
    assert result["submit_calls"] == 0
    assert calls == []


def test_statsedge_complete_instruction_reaches_bracket_dispatch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _enable_isolated_protection(monkeypatch)
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)
    _bind_statsedge(monkeypatch, tmp_path, ledger=ledger, store=store, links=links)
    path = tmp_path / "authentic-forward-handoff.txt"
    path.write_text(_packet(stop_loss="9", targets="12"), encoding="utf-8")
    captured: list[dict[str, object]] = []

    def isolated(method: str, url: str, payload: bytes) -> dict[str, object]:
        body = json.loads(payload.decode("utf-8"))
        captured.append(body)
        return {
            "status": "accepted",
            "client_order_id": body["client_order_id"],
            "symbol": "AAPL",
            "id": "paper-se-1",
            "filled_qty": "0",
        }

    monkeypatch.setattr(
        "swingtrade.alpaca_paper_dispatch.paper_https_order_transport",
        isolated,
    )
    discovered = discover_unattended_statsedge_instruction()
    assert discovered is not None
    result = dispatch_production(discovered, now=_STATSEDGE_NOW)
    assert result["status"] == "SUBMITTED", result
    assert captured[0]["order_class"] == "bracket"
    replay = dispatch_production(discovered, now=_STATSEDGE_NOW)
    assert replay["submit_calls"] == 0
    assert len(captured) == 1


def test_scheduled_cycle_consumes_complete_statsedge_bracket(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _enable_isolated_protection(monkeypatch)
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)
    _bind_statsedge(monkeypatch, tmp_path, ledger=ledger, store=store, links=links)
    path = tmp_path / "authentic-forward-handoff.txt"
    path.write_text(_packet(stop_loss="9", targets="12"), encoding="utf-8")
    captured: list[dict[str, object]] = []

    def isolated(method: str, url: str, payload: bytes) -> dict[str, object]:
        body = json.loads(payload.decode("utf-8"))
        captured.append(body)
        return {
            "status": "accepted",
            "client_order_id": body["client_order_id"],
            "symbol": "AAPL",
            "id": "paper-cycle-1",
            "filled_qty": "0",
        }

    monkeypatch.setattr(
        "swingtrade.alpaca_paper_dispatch.paper_https_order_transport",
        isolated,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_grant.program_data_directory",
        lambda: tmp_path,
    )
    (tmp_path / "swing-trading" / "lane2-paper-standing").mkdir(parents=True)
    real_dispatch = dispatch_production

    def _dispatch(instruction: dict[str, str]) -> dict[str, object]:
        if instruction.get("activate_only") == "True":
            return {
                "status": "ACTIVATED",
                "reason": "UNATTENDED_RUNTIME_ACTIVATED",
                "submit_calls": 0,
                "live": "DENIED",
            }
        return real_dispatch(instruction, now=_STATSEDGE_NOW)

    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.dispatch_production",
        _dispatch,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.reconcile_published_acknowledged_fill",
        lambda: None,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.consume_published_lane2a_handoff",
        lambda: None,
    )
    code = run_scheduled_cycle()
    assert code == 0
    assert captured[0]["order_class"] == "bracket"


def test_live_host_remains_denied(monkeypatch: pytest.MonkeyPatch) -> None:
    result = dispatch_production(
        {
            "symbol": "AAPL",
            "side": "BUY",
            "source": "DIRECT_AAPL",
            "quantity": "1",
            "limit_price": "10",
            "host": "api.alpaca.markets",
            "instruction_id": "direct_aapl_protected_01",
        },
        policy=_policy(),
        now=_STATSEDGE_NOW,
    )
    assert result["submit_calls"] == 0
    assert result["live"] == "DENIED"


def test_missing_activation_refuses_protected_sitting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_runtime_custody.custody_available",
        lambda _target: False,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_premarket_readiness.custody_available",
        lambda _target: False,
    )
    result = dispatch_production(
        {
            "symbol": "AAPL",
            "side": "BUY",
            "source": "DIRECT_AAPL",
            "quantity": "1",
            "limit_price": "10",
            "stop_loss": "9",
            "take_profit": "12",
            "host": "paper-api.alpaca.markets",
            "instruction_id": "direct_aapl_protected_01",
        },
        policy=_policy(),
        now=_STATSEDGE_NOW,
    )
    assert result["status"] == "BLOCKED"
    assert result["submit_calls"] == 0
    assert result["reason"] in {
        "UNATTENDED_RUNTIME_NOT_ACTIVATED",
        "RUNTIME_ROLE_UNCERTIFIED",
        "ORDER_DURABILITY_UNAVAILABLE",
        "STANDING_AUTHORIZATION_ABSENT",
        "PREMARKET_READINESS_BLOCKED",
    }


def test_unattended_sitting_source_keeps_real_dispatcher() -> None:
    source = (_SRC / "alpaca_paper_production_runtime.py").read_text(encoding="utf-8")
    assert "invoke_operational_lifecycle(" in source
    assert "dispatch_paper_order" not in source or "invoke_operational_lifecycle(" in source
    sitting = (_SRC / "alpaca_paper_lifecycle.py").read_text(encoding="utf-8")
    assert "dispatch_paper_order(" in sitting


def test_protected_economics_change_signed_release_digest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _enable_isolated_protection(monkeypatch)
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_statsedge_consumer.economic_admission_accepted",
        lambda: True,
    )
    unprotected = approved_test_order(
        limit_price=Decimal("10"),
        campaign_id="camp",
        account_id="acct",
        session_id="sess",
        instruction_id="direct_aapl_protected_01",
    )
    protected = _protected_order()
    assert economic_identity(protected) != economic_identity(unprotected)
    packet = instruction_from_forward_handoff(_packet(stop_loss="9", targets="12"))
    consumed = consume_executable_statsedge(
        packet,
        campaign_id="camp",
        account_id="acct",
        session_id="sess",
    )
    assert consumed.stop_price == Decimal("9")
    assert consumed.take_profit_limit == Decimal("12")
    assert economic_identity(consumed) != economic_identity(
        consume_executable_statsedge(
            instruction_from_forward_handoff(_packet()),
            campaign_id="camp",
            account_id="acct",
            session_id="sess",
        )
    )


def test_unprotected_instruction_serializes_simple_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    order = approved_test_order(
        limit_price=Decimal("10"),
        campaign_id="camp",
        account_id="acct",
        session_id="sess",
        instruction_id="direct_aapl_unprotected_01",
    )
    _intent, _identity, broker_id = identities(order, observed_at=_STATSEDGE_NOW)
    body = build_paper_order_request(order, broker_client_order_id=broker_id)
    assert body.get("order_class") in {None, "simple", ""}
    assert "stop_loss" not in body
    assert "take_profit" not in body


def test_time_exit_requires_separate_grant(monkeypatch: pytest.MonkeyPatch) -> None:
    _enable_isolated_protection(monkeypatch)
    with pytest.raises(GrantError) as caught:
        approved_test_order(
            limit_price=Decimal("10"),
            campaign_id="camp",
            account_id="acct",
            session_id="sess",
            instruction_id="direct_aapl_protected_01",
            stop_price=Decimal("9"),
            take_profit_limit=Decimal("12"),
            time_exit="2026-12-28T20:00:00Z",
        )
    assert caught.value.reason == "TIME_EXIT_REQUIRES_SEPARATE_GRANT"


def test_missing_exit_price_keeps_pnl_unknown() -> None:
    assert realized_protected_paper_pnl(entry_avg="10", exit_avg="", exit_qty="1") == ""
    assert realized_protected_paper_pnl(entry_avg="10", exit_avg="12", exit_qty="1") == "2"


def test_emergency_disable_refuses_protected_sitting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _enable_isolated_protection(monkeypatch)
    result = dispatch_production(
        {
            "symbol": "AAPL",
            "side": "BUY",
            "source": "DIRECT_AAPL",
            "quantity": "1",
            "limit_price": "10",
            "stop_loss": "9",
            "take_profit": "12",
            "host": "paper-api.alpaca.markets",
            "instruction_id": "direct_aapl_protected_01",
        },
        policy=_policy(emergency_disable=True),
        now=_STATSEDGE_NOW,
    )
    assert result["status"] == "BLOCKED"
    assert result["reason"] in {"EMERGENCY_DISABLE", "STANDING_AUTHORIZATION_REVOKED"}
    assert result["submit_calls"] == 0


def test_closed_policy_refuses_protected_sitting() -> None:
    result = dispatch_production(
        {
            "symbol": "AAPL",
            "side": "BUY",
            "source": "DIRECT_AAPL",
            "quantity": "1",
            "limit_price": "10",
            "stop_loss": "9",
            "take_profit": "12",
            "host": "paper-api.alpaca.markets",
            "instruction_id": "direct_aapl_protected_01",
        },
        policy=_policy(revoked=True),
        now=_STATSEDGE_NOW,
    )
    assert result["status"] == "BLOCKED"
    assert result["reason"] == "STANDING_AUTHORIZATION_REVOKED"
    assert result["submit_calls"] == 0


def test_stale_source_refuses_protected_sitting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _enable_isolated_protection(monkeypatch)
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)
    _bind_aapl_production(monkeypatch, ledger=ledger, store=store, links=links)
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_m13_acceptance.checkout_identity",
        lambda: {"commit": "a" * 40, "tree": "b" * 40, "status": "UNVERIFIED"},
    )
    result = dispatch_production(
        {
            "symbol": "AAPL",
            "side": "BUY",
            "source": "DIRECT_AAPL",
            "quantity": "1",
            "limit_price": "10",
            "stop_loss": "9",
            "take_profit": "12",
            "host": "paper-api.alpaca.markets",
            "instruction_id": "direct_aapl_protected_01",
            "activate_only": "False",
        },
        now=_STATSEDGE_NOW,
    )
    assert result["status"] == "BLOCKED"
    assert result["reason"] == "CHECKOUT_UNVERIFIED"
    assert result["submit_calls"] == 0


def test_missing_grant_refuses_protected_sitting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _enable_isolated_protection(monkeypatch)
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)
    _bind_aapl_production(monkeypatch, ledger=ledger, store=store, links=links)

    def missing() -> object:
        raise GrantError("CAMPAIGN_GRANT_ABSENT")

    monkeypatch.setattr("swingtrade.alpaca_paper_campaign.authorize_campaign", missing)
    result = dispatch_production(
        {
            "symbol": "AAPL",
            "side": "BUY",
            "source": "DIRECT_AAPL",
            "quantity": "1",
            "limit_price": "10",
            "stop_loss": "9",
            "take_profit": "12",
            "host": "paper-api.alpaca.markets",
            "instruction_id": "direct_aapl_protected_01",
            "activate_only": "False",
        },
        now=_STATSEDGE_NOW,
    )
    assert result["status"] == "BLOCKED"
    assert result["reason"] == "CAMPAIGN_GRANT_ABSENT"
    assert result["submit_calls"] == 0


def test_lane3a_projection_still_drops_protection() -> None:
    source = (_SRC / "lane3a" / "projection.py").read_text(encoding="utf-8")
    assert "stop_price=" not in source
    assert "take_profit_limit=" not in source
    assert lane2_supports_protection(None) is False  # type: ignore[arg-type]


def test_lane4a_still_mints_client_token_not_lane2_broker_id() -> None:
    minted = canonical_token("client", "intent_" + ("a" * 16))
    assert minted.startswith("client_")
    with pytest.raises(GrantError) as caught:
        require_lane2_broker_client_order_id(minted)
    assert caught.value.reason == "CLIENT_ORDER_ID_REJECTED"
