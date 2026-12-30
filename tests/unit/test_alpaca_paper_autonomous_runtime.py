"""Autonomous PAPER fill persistence, native serialization, and scheduled recovery.

No broker POST, no LIVE, and no operational PostgreSQL.
"""

from __future__ import annotations

import inspect
from decimal import Decimal
from types import SimpleNamespace

import pytest

from swingtrade.alpaca_paper_acceptance_cli import main as cli_main
from swingtrade.alpaca_paper_broker_serialize import (
    LANE2A_PROTECTIVE_ROUTES_ENABLED,
    classify_session_eligibility,
    describe_child_stop_protection,
    inspect_child_orders,
    recover_order_class,
    serialize_bracket,
    serialize_oco,
    serialize_oto,
    serialize_simple_limit_day,
)
from swingtrade.alpaca_paper_dispatch import build_paper_order_request
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import identities, invoke_operational_lifecycle
from swingtrade.alpaca_paper_production_runtime import (
    LANE2A_PROTECTIVE_ROUTES_ENABLED as RUNTIME_PROTECTIVE_FLAG,
)
from swingtrade.alpaca_paper_production_runtime import (
    PRODUCTION_ACTIVATION,
    consume_published_lane2a_handoff,
    dispatch_production,
    main,
    run_scheduled_cycle,
)
from swingtrade.alpaca_paper_release_consume import MemoryReleaseStore
from tests.unit.lane2a_support import NOW, production_handoff, protected_handoff
from tests.unit.test_alpaca_paper_lifecycle import (
    _NOW,
    Connections,
    MemoryLedger,
    _observed,
    _order,
    _run,
    _session,
)
from tests.unit.test_alpaca_paper_public_cli_e2e import _bind_positive_path

_CLIENT = "lane2autonomous0001"


def _filled(
    broker_id: str,
    *,
    filled_qty: str = "1",
    status: str = "filled",
    broker_order_id: str = "paper-auto-1",
) -> SimpleNamespace:
    return SimpleNamespace(
        client_order_id=broker_id,
        broker_order_id=broker_order_id,
        status=status,
        symbol="AAPL",
        side="buy",
        qty=Decimal("1"),
        filled_qty=Decimal(filled_qty),
        filled_avg_price=Decimal("341.25") if filled_qty != "0" else None,
    )


def test_attended_ack_without_observer_reproduces_fill_pending() -> None:
    ledger = MemoryLedger()
    result, _links = _run(ledger, order=_order(instruction_id="direct_aapl_auto_01"))
    assert result.reason == "ACKNOWLEDGED"
    assert result.submit_calls == 1
    intent, _identity, _broker = identities(
        _order(instruction_id="direct_aapl_auto_01"), observed_at=_NOW
    )
    assert ledger.rows[intent.intent_id]["outcome"] == "ACKNOWLEDGED"


def test_immediate_fill_persists_without_second_submit() -> None:
    ledger = MemoryLedger()
    order = _order(instruction_id="direct_aapl_auto_02")
    first, links = _run(ledger, order=order)
    assert first.reason == "ACKNOWLEDGED"
    intent, _identity, broker_id = identities(order, observed_at=_NOW)
    digest = str(ledger.rows[intent.intent_id]["digest"])
    lookups = {"n": 0}

    def observe(_client: str) -> SimpleNamespace:
        lookups["n"] += 1
        return _filled(broker_id, broker_order_id="paper-unit-1")

    replay = invoke_operational_lifecycle(
        order,
        _session(),
        _observed(),
        ledger,
        now=_NOW,
        open_writer=links.open,
        open_reader=links.open,
        commit=links.commit,
        close=links.close,
        synthetic=type("S", (), {"synthetic_boundary": True})(),
        observe_order=observe,
        prior_digest=digest,
    )
    assert replay.submit_calls == 0
    filled = invoke_operational_lifecycle(
        order,
        _session(),
        _observed(),
        ledger,
        now=_NOW,
        open_writer=links.open,
        open_reader=links.open,
        commit=links.commit,
        close=links.close,
        observe_order=observe,
    )
    # Durable ACK replay stays closed to a second POST. Fill persist is GET-only.
    from swingtrade.alpaca_paper_lifecycle import reconcile_acknowledged_fill

    persisted = reconcile_acknowledged_fill(
        order,
        ledger,
        now=_NOW,
        open_writer=links.open,
        open_reader=links.open,
        commit=links.commit,
        close=links.close,
        observe_order=observe,
        digest=digest,
    )
    assert persisted.reason == "FILL"
    assert persisted.submit_calls == 0
    assert ledger.rows[intent.intent_id]["outcome"] == "FILL"
    assert lookups["n"] >= 1
    terminal = reconcile_acknowledged_fill(
        order,
        ledger,
        now=_NOW,
        open_writer=links.open,
        open_reader=links.open,
        commit=links.commit,
        close=links.close,
        observe_order=lambda _client: (_ for _ in ()).throw(AssertionError("NO_SECOND_LOOKUP")),
        digest=digest,
    )
    assert terminal.reason == "FILL"
    assert terminal.submit_calls == 0
    del filled


def test_lifecycle_promotes_observed_fill_after_ack() -> None:
    ledger = MemoryLedger()
    order = _order(instruction_id="direct_aapl_auto_03")
    links = Connections(ledger)
    broker_id = identities(order, observed_at=_NOW)[2]
    result = invoke_operational_lifecycle(
        order,
        _session(),
        _observed(),
        ledger,
        now=_NOW,
        open_writer=links.open,
        open_reader=links.open,
        commit=links.commit,
        close=links.close,
        synthetic=_AckSynthetic(),
        observe_order=lambda _client: _filled(broker_id),
    )
    assert result.reason == "FILL"
    assert result.submit_calls == 1
    intent, _identity, _broker = identities(order, observed_at=_NOW)
    assert ledger.rows[intent.intent_id]["outcome"] == "FILL"


def test_delayed_and_partial_fill_stay_nonterminal() -> None:
    ledger = MemoryLedger()
    order = _order(instruction_id="direct_aapl_auto_04")
    links = Connections(ledger)
    broker_id = identities(order, observed_at=_NOW)[2]
    delayed = invoke_operational_lifecycle(
        order,
        _session(),
        _observed(),
        ledger,
        now=_NOW,
        open_writer=links.open,
        open_reader=links.open,
        commit=links.commit,
        close=links.close,
        synthetic=_AckSynthetic(),
        observe_order=lambda _client: _filled(broker_id, filled_qty="0", status="accepted"),
    )
    assert delayed.reason == "ACKNOWLEDGED"
    intent, _identity, _broker = identities(order, observed_at=_NOW)
    digest = str(ledger.rows[intent.intent_id]["digest"])
    from swingtrade.alpaca_paper_lifecycle import reconcile_acknowledged_fill

    partial = reconcile_acknowledged_fill(
        order,
        ledger,
        now=_NOW,
        open_writer=links.open,
        open_reader=links.open,
        commit=links.commit,
        close=links.close,
        observe_order=lambda _client: _filled(
            broker_id, filled_qty="0.5", status="partially_filled"
        ),
        digest=digest,
    )
    assert partial.reason == "RECONCILE_REQUIRED"
    assert ledger.rows[intent.intent_id]["outcome"] == "ACKNOWLEDGED"


def test_uncertain_commit_does_not_resubmit() -> None:
    ledger = MemoryLedger()
    order = _order(instruction_id="direct_aapl_auto_05")
    first, links = _run(ledger, order=order)
    assert first.reason == "ACKNOWLEDGED"
    intent, _identity, broker_id = identities(order, observed_at=_NOW)
    digest = str(ledger.rows[intent.intent_id]["digest"])

    def boom(_connection: object) -> None:
        raise RuntimeError("COMMIT_UNCONFIRMED")

    from swingtrade.alpaca_paper_lifecycle import reconcile_acknowledged_fill

    with pytest.raises((GrantError, RuntimeError)):
        reconcile_acknowledged_fill(
            order,
            ledger,
            now=_NOW,
            open_writer=links.open,
            open_reader=links.open,
            commit=boom,
            close=links.close,
            observe_order=lambda _client: _filled(broker_id, broker_order_id="paper-unit-1"),
            digest=digest,
        )
    replay, _links = _run(ledger, order=order)
    assert replay.submit_calls == 0


def test_native_payloads_match_alpaca_syntax() -> None:
    limit = serialize_simple_limit_day(
        symbol="AAPL",
        quantity=Decimal("1"),
        side="BUY",
        limit_price=Decimal("338"),
        client_order_id=_CLIENT,
    )
    assert limit["type"] == "limit"
    assert limit["time_in_force"] == "day"
    assert limit["extended_hours"] is False
    assert "notional" not in limit
    bracket = serialize_bracket(
        symbol="AAPL",
        quantity=Decimal("1"),
        side="BUY",
        client_order_id=_CLIENT,
        take_profit_limit=Decimal("350"),
        stop_price=Decimal("330"),
        limit_price=Decimal("338"),
    )
    assert bracket["order_class"] == "bracket"
    assert bracket["take_profit"] == {"limit_price": "350"}
    assert bracket["stop_loss"] == {"stop_price": "330"}
    assert bracket["extended_hours"] is False
    oto = serialize_oto(
        symbol="AAPL",
        quantity=Decimal("1"),
        side="BUY",
        client_order_id=_CLIENT,
        limit_price=Decimal("338"),
        stop_price=Decimal("330"),
    )
    assert oto["order_class"] == "oto"
    assert "take_profit" not in oto
    oco = serialize_oco(
        symbol="AAPL",
        quantity=Decimal("1"),
        side="SELL",
        client_order_id=_CLIENT,
        take_profit_limit=Decimal("350"),
        stop_price=Decimal("330"),
    )
    assert oco["order_class"] == "oco"
    assert oco["type"] == "limit"
    assert recover_order_class(bracket) == "bracket"
    assert recover_order_class({"order_class": ""}) == "simple"
    production = build_paper_order_request(
        _order(),
        broker_client_order_id=identities(_order(), observed_at=_NOW)[2],
    )
    assert production["type"] == "limit"
    assert "order_class" not in production
    assert "notional" not in production


def test_premarket_queue_is_not_extended_hours_execution() -> None:
    queued = classify_session_eligibility(
        order_type="limit",
        time_in_force="day",
        extended_hours=False,
        session="premarket",
    )
    assert queued.queued_regular_session is True
    assert queued.extended_hours_execution is False
    eligible = classify_session_eligibility(
        order_type="limit",
        time_in_force="day",
        extended_hours=True,
        session="premarket",
    )
    assert eligible.extended_hours_execution is True
    with pytest.raises(GrantError) as caught:
        classify_session_eligibility(
            order_type="limit",
            time_in_force="day",
            extended_hours=True,
            order_class="bracket",
            session="premarket",
        )
    assert caught.value.reason == "EXTENDED_HOURS_UNSUPPORTED"


def test_unactivated_child_stop_is_not_live_protection() -> None:
    payload = {
        "order_class": "bracket",
        "status": "accepted",
        "legs": [
            {
                "id": "child-stop",
                "client_order_id": "lane2childstop0001",
                "type": "stop",
                "status": "held",
            },
            {
                "id": "child-target",
                "client_order_id": "lane2childtgt0001",
                "type": "limit",
                "status": "held",
            },
        ],
    }
    children = inspect_child_orders(payload, parent_filled=False)
    assert all(child.live_protection is False for child in children)
    assert describe_child_stop_protection(children, parent_filled=False) == "PROTECTION_PENDING"
    live = inspect_child_orders(
        {
            "legs": [
                {
                    "id": "child-stop",
                    "client_order_id": "lane2childstop0001",
                    "type": "stop",
                    "status": "new",
                }
            ]
        },
        parent_filled=True,
    )
    assert describe_child_stop_protection(live, parent_filled=True) == "PROTECTED"


def test_protective_flags_remain_disabled() -> None:
    assert LANE2A_PROTECTIVE_ROUTES_ENABLED is False
    assert RUNTIME_PROTECTIVE_FLAG is False
    assert PRODUCTION_ACTIVATION is False
    blocked = consume_published_lane2a_handoff(protected_handoff(), now=NOW)
    assert blocked is not None
    assert blocked["status"] == "BLOCKED"
    assert blocked["submit_calls"] == 0
    assert blocked["live"] == "DENIED"


def test_source_grant_mismatch_and_live_denial() -> None:
    mismatch = consume_published_lane2a_handoff(
        production_handoff(economic_authorization_ref="OTHER_GRANT"),
        now=NOW,
    )
    assert mismatch is not None
    assert mismatch["status"] == "BLOCKED"
    live = dispatch_production(
        {
            "symbol": "AAPL",
            "side": "BUY",
            "source": "DIRECT_AAPL",
            "quantity": "1",
            "limit_price": "338",
            "host": "api.alpaca.markets",
            "instruction_id": "unattended_activate_only",
            "activate_only": "True",
            "live_endpoint": "True",
        }
    )
    assert live["status"] == "BLOCKED"
    assert live["reason"] == "LIVE_DENIED"
    assert live["submit_calls"] == 0


def test_scheduled_cycle_does_not_resubmit_after_fill(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.UnattendedCycleLock",
        lambda: SimpleNamespace(acquire=lambda: None, release=lambda: None),
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.dispatch_production",
        lambda instruction: {
            "status": "ACTIVATED",
            "reason": "UNATTENDED_RUNTIME_ACTIVATED",
            "submit_calls": 0,
            "live": "DENIED",
        }
        if instruction.get("activate_only") == "True"
        else (_ for _ in ()).throw(AssertionError("NO_SECOND_ORDER")),
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.reconcile_published_acknowledged_fill",
        lambda: {
            "status": "FILL",
            "reason": "FILL",
            "instruction_id": "statsedge_instruction_01",
            "submit_calls": 0,
            "live": "DENIED",
        },
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.discover_unattended_statsedge_instruction",
        lambda: {
            "symbol": "AAPL",
            "side": "BUY",
            "source": "STATSEDGE",
            "quantity": "1",
            "limit_price": "10",
            "host": "paper-api.alpaca.markets",
            "instruction_id": "statsedge_instruction_01",
            "activate_only": "False",
        },
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.consume_published_lane2a_handoff",
        lambda: None,
    )
    assert run_scheduled_cycle() == 0
    source = inspect.getsource(main)
    assert "run_scheduled_cycle" in source
    del tmp_path


def test_duplicate_scheduled_cycle_and_entrypoint() -> None:
    source = inspect.getsource(run_scheduled_cycle)
    assert "reconcile_published_acknowledged_fill" in source
    assert "consume_published_lane2a_handoff" in source
    module = inspect.getsource(inspect.getmodule(main))
    assert "UnattendedCycleLock" in module
    assert PRODUCTION_ACTIVATION is False


class _AckSynthetic:
    synthetic_boundary = True

    def exchange(self, request: dict[str, str]) -> dict[str, object]:
        return {
            "status": "accepted",
            "client_order_id": request["client_order_id"],
            "symbol": "AAPL",
            "id": "paper-auto-1",
            "filled_qty": "0",
        }


def test_public_cli_persists_broker_observed_fill(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)
    calls = _bind_positive_path(monkeypatch, ledger=ledger, store=store, links=links)

    def _filled_get(client_order_id: str) -> SimpleNamespace:
        return SimpleNamespace(
            client_order_id=client_order_id,
            broker_order_id="paper-cli-1",
            status="filled",
            symbol="AAPL",
            side="buy",
            qty=Decimal("1"),
            filled_qty=Decimal("1"),
            filled_avg_price=Decimal("10"),
        )

    monkeypatch.setattr(
        "swingtrade.alpaca_paper_broker_read.observe_client_order",
        _filled_get,
    )
    code = cli_main()
    text = capsys.readouterr().out
    assert code == 0
    assert "LIFECYCLE=FILL" in text
    assert "SUBMIT_CALLS=1" in text
    assert len(calls) == 1
    stored = next(iter(ledger.rows.values()))
    assert stored["outcome"] == "FILL"


def test_unknown_and_missing_protection_fail_closed() -> None:
    children = inspect_child_orders({"legs": []}, parent_filled=True)
    assert describe_child_stop_protection(children, parent_filled=True) == "PROTECTION_GAP"
    live = dispatch_production(
        {
            "symbol": "AAPL",
            "side": "BUY",
            "source": "DIRECT_AAPL",
            "quantity": "1",
            "limit_price": "338",
            "host": "paper-api.alpaca.markets",
            "instruction_id": "direct_aapl_unknown_01",
            "activate_only": "False",
        }
    )
    assert live["submit_calls"] == 0
    assert live["live"] == "DENIED"


def test_crash_after_ack_recovers_fill_on_restart() -> None:
    ledger = MemoryLedger()
    order = _order(instruction_id="direct_aapl_auto_06")
    first, links = _run(ledger, order=order)
    assert first.reason == "ACKNOWLEDGED"
    intent, _identity, broker_id = identities(order, observed_at=_NOW)
    digest = str(ledger.rows[intent.intent_id]["digest"])
    from swingtrade.alpaca_paper_lifecycle import reconcile_acknowledged_fill

    recovered = reconcile_acknowledged_fill(
        order,
        ledger,
        now=_NOW,
        open_writer=links.open,
        open_reader=links.open,
        commit=links.commit,
        close=links.close,
        observe_order=lambda _client: _filled(broker_id, broker_order_id="paper-unit-1"),
        digest=digest,
    )
    assert recovered.reason == "FILL"
    restart, _links = _run(ledger, order=order)
    assert restart.submit_calls == 0
