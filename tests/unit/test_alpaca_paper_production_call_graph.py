"""Production PAPER call-graph checks. Isolated transport only. No network."""

from __future__ import annotations

import ast
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from swingtrade.alpaca_paper_acceptance_cli import classify_operational_sitting
from swingtrade.alpaca_paper_attempt import submit_paper_order
from swingtrade.alpaca_paper_campaign import classify_route
from swingtrade.alpaca_paper_dispatch import (
    PAPER_ORDER_URL,
    SyntheticPaperTransport,
    dispatch_paper_order,
    paper_https_order_transport,
)
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import (
    ObservationSet,
    SessionFacts,
    approved_test_order,
    identities,
    invoke_operational_lifecycle,
    operational_order_gate,
    run_lifecycle,
)
from swingtrade.alpaca_paper_order_sim import submit_campaign_order
from swingtrade.alpaca_paper_release_consume import MemoryReleaseStore
from tests.unit.test_alpaca_paper_lifecycle import Connections, MemoryLedger

_NOW = datetime(2026, 12, 21, 15, 0, tzinfo=UTC)
_SRC = Path(__file__).resolve().parents[2] / "src" / "swingtrade"


def _order():
    return approved_test_order(
        limit_price=Decimal("10"),
        campaign_id="camp",
        account_id="acct",
        session_id="sess",
    )


def _session() -> SessionFacts:
    return SessionFacts(
        attested=True,
        windows_identity_ok=True,
        signed_campaign_ok=True,
        started_at=_NOW - timedelta(minutes=10),
        runtime_role_certified=True,
    )


def _observed() -> ObservationSet:
    return ObservationSet(
        account_id="acct",
        clock_open=True,
        asset_tradable=True,
        position=Decimal("0"),
        open_orders=0,
        day_count=0,
        campaign_count=0,
        observed_at=_NOW,
    )


def test_public_submission_entries_remain_closed() -> None:
    order = _order()
    broker_id = identities(order, observed_at=_NOW)[2]
    closed = (
        (operational_order_gate, {"ORDER_DURABILITY_UNAVAILABLE"}),
        (submit_paper_order, {"ORDER_DURABILITY_UNAVAILABLE"}),
        (
            submit_campaign_order,
            {
                "ORDER_DURABILITY_UNAVAILABLE",
                "SESSION_EXPIRED",
                "CAMPAIGN_UNVERIFIED",
                "CAMPAIGN_ANCHOR_ABSENT",
                "SIGNED_AUTHORIZATION_ABSENT",
                "RUNTIME_PLATFORM_DENIED",
            },
        ),
        (
            lambda: dispatch_paper_order(order, broker_client_order_id=broker_id),
            {"ORDER_DURABILITY_UNAVAILABLE"},
        ),
        (
            lambda: paper_https_order_transport("POST", PAPER_ORDER_URL, b"{}"),
            {"ORDER_DURABILITY_UNAVAILABLE"},
        ),
        (lambda: classify_route("POST", PAPER_ORDER_URL), {"ORDER_DURABILITY_UNAVAILABLE"}),
    )
    for action, allowed in closed:
        with pytest.raises(GrantError) as caught:
            action()
        assert caught.value.reason in allowed


def test_cli_source_invokes_operational_lifecycle() -> None:
    source = (_SRC / "alpaca_paper_acceptance_cli.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    called = {
        node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    assert "invoke_operational_lifecycle" in called
    lifecycle = (_SRC / "alpaca_paper_lifecycle.py").read_text(encoding="utf-8")
    assert "def invoke_operational_lifecycle(" in lifecycle
    assert "return run_lifecycle(" in lifecycle


def test_lifecycle_source_calls_dispatch_paper_order() -> None:
    source = (_SRC / "alpaca_paper_lifecycle.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    called = {
        node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    imported = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module == "swingtrade.alpaca_paper_dispatch"
        for alias in node.names
    }
    assert "dispatch_paper_order" in called or "dispatch_paper_order" in imported
    dispatch = (_SRC / "alpaca_paper_dispatch.py").read_text(encoding="utf-8")
    assert "operational_order_gate()" in dispatch
    assert "classify_route(" in dispatch
    assert "paper_https_order_transport" in dispatch


def test_production_lifecycle_requires_signed_campaign(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ledger = MemoryLedger()
    links = Connections(ledger)

    def expired() -> None:
        raise GrantError("SESSION_EXPIRED")

    monkeypatch.setattr("swingtrade.alpaca_paper_lifecycle.authorize_campaign", expired)
    with pytest.raises(GrantError) as caught:
        run_lifecycle(
            _order(),
            _session(),
            _observed(),
            ledger,
            now=_NOW,
            open_writer=links.open,
            open_reader=links.open,
            commit=links.commit,
            close=links.close,
        )
    assert caught.value.reason == "SESSION_EXPIRED"
    assert ledger.rows == {}


def test_production_lifecycle_stops_before_provider_transport(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.authorize_campaign", lambda: None
    )
    ledger = MemoryLedger()
    links = Connections(ledger)
    calls: list[tuple[str, str, bytes]] = []

    def isolated(method: str, url: str, payload: bytes) -> dict[str, object]:
        calls.append((method, url, payload))
        return {"status": "accepted", "client_order_id": "unused", "id": "paper-x"}

    result = run_lifecycle(
        _order(),
        _session(),
        _observed(),
        ledger,
        now=_NOW,
        open_writer=links.open,
        open_reader=links.open,
        commit=links.commit,
        close=links.close,
        provider_transport=isolated,
    )
    intent = identities(_order(), observed_at=_NOW)[0]
    assert result.reason == "ORDER_DURABILITY_UNAVAILABLE"
    assert result.submit_calls == 0
    assert calls == []
    assert ledger.rows[intent.intent_id]["attempt"] == "EXCLUSIVE"


def test_uncertified_campaign_blocks_transport_after_durability_opens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.authorize_campaign", lambda: None
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.operational_order_gate", lambda: None
    )
    ledger = MemoryLedger()
    links = Connections(ledger)
    calls: list[tuple[str, str, bytes]] = []

    def isolated(method: str, url: str, payload: bytes) -> dict[str, object]:
        calls.append((method, url, payload))
        return {"status": "accepted", "client_order_id": "unused", "id": "paper-x"}

    with pytest.raises(GrantError) as caught:
        run_lifecycle(
            _order(),
            _session(),
            _observed(),
            ledger,
            now=_NOW,
            open_writer=links.open,
            open_reader=links.open,
            commit=links.commit,
            close=links.close,
            provider_transport=isolated,
        )
    assert caught.value.reason == "CAMPAIGN_ADMISSION_UNCERTIFIED"
    assert calls == []
    assert ledger.rows == {}


def test_unverified_release_does_not_admit_consume_or_claim(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.authorize_campaign", lambda: None
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.operational_order_gate", lambda: None
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.campaign_atomic_ceiling_certified",
        lambda: True,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_operational_release.verify_signed_operational_release",
        lambda *args, **kwargs: "OPERATIONAL_RELEASE_UNVERIFIED",
    )
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)
    calls: list[tuple[str, str, bytes]] = []

    def isolated(method: str, url: str, payload: bytes) -> dict[str, object]:
        calls.append((method, url, payload))
        return {"status": "accepted", "client_order_id": "unused", "id": "paper-x"}

    with pytest.raises(GrantError) as caught:
        invoke_operational_lifecycle(
            _order(),
            _session(),
            _observed(),
            ledger,
            now=_NOW,
            open_writer=links.open,
            open_reader=links.open,
            commit=links.commit,
            close=links.close,
            provider_transport=isolated,
            release_id="a" * 64,
            release_store=store,
        )
    assert caught.value.reason == "OPERATIONAL_RELEASE_UNVERIFIED"
    assert calls == []
    assert ledger.rows == {}
    assert store.rows == {}


def test_isolated_production_graph_reaches_transport_only_after_submission(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)
    seen: list[str] = []

    def open_gate() -> None:
        return None

    def allow_route(method: str, url: str) -> str:
        assert method == "POST"
        assert url == PAPER_ORDER_URL
        return "ORDER"

    def isolated(method: str, url: str, payload: bytes) -> dict[str, object]:
        intent = identities(_order(), observed_at=_NOW)[0]
        seen.append(str(ledger.rows[intent.intent_id]["attempt"]))
        body = payload.decode("utf-8")
        assert "lane2" in body
        return {
            "status": "accepted",
            "client_order_id": identities(_order(), observed_at=_NOW)[2],
            "symbol": "AAPL",
            "id": "paper-iso-1",
            "filled_qty": "0",
        }

    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.authorize_campaign", lambda: None
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.operational_order_gate", open_gate
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_dispatch.operational_order_gate", open_gate
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_dispatch.application_role_certified", lambda: True
    )
    monkeypatch.setattr("swingtrade.alpaca_paper_dispatch.classify_route", allow_route)
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.campaign_atomic_ceiling_certified",
        lambda: True,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_operational_release.verify_signed_operational_release",
        lambda *args, **kwargs: "OPERATIONAL_RELEASE_VERIFIED",
    )
    result = invoke_operational_lifecycle(
        _order(),
        _session(),
        _observed(),
        ledger,
        now=_NOW,
        open_writer=links.open,
        open_reader=links.open,
        commit=links.commit,
        close=links.close,
        provider_transport=isolated,
        release_id="a" * 64,
        release_store=store,
    )
    assert result.reason == "ACKNOWLEDGED"
    assert result.submit_calls == 1
    assert seen == ["SUBMISSION_NOTED"]
    replay = invoke_operational_lifecycle(
        _order(),
        _session(),
        _observed(),
        ledger,
        now=_NOW,
        open_writer=links.open,
        open_reader=links.open,
        commit=links.commit,
        close=links.close,
        provider_transport=isolated,
        release_id="a" * 64,
        release_store=store,
    )
    assert replay.submit_calls == 0
    assert seen == ["SUBMISSION_NOTED"]


def test_cli_invokes_lifecycle_and_stays_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_acceptance_cli.checkout_identity",
        lambda: {"commit": "a" * 40, "tree": "b" * 40, "status": "VERIFIED"},
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_m13_acceptance.checkout_identity",
        lambda: {"commit": "a" * 40, "tree": "b" * 40, "status": "VERIFIED"},
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_acceptance_cli.authorize_campaign", lambda: None
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.authorize_campaign", lambda: None
    )
    monkeypatch.setenv("LANE2_TRACK", "A")
    monkeypatch.setenv("LANE2_INSTRUCTION_ID", "direct_aapl_test_a")
    monkeypatch.setenv("LANE2_LIMIT_PRICE", "10")
    monkeypatch.setenv("LANE2_SESSION_ID", "2026-12-21T14:50:00Z")
    monkeypatch.setenv("LANE2_OBSERVED_AT", "2026-12-21T15:00:00Z")
    monkeypatch.setenv("LANE2_POSTGRES_EVIDENCE", "NOT_RUN")
    monkeypatch.setenv("LANE2_APPLICATION_ROLE_EVIDENCE", "NOT_RUN")
    monkeypatch.setenv("LANE2_OPERATIONAL_RELEASE", "DENIED")
    monkeypatch.setenv("LANE2_DATABASE", "swingtrade_receipt_dev")
    monkeypatch.setenv("LANE2_CAMPAIGN_ID", "camp")
    monkeypatch.setenv("LANE2_EXPECTED_CAMPAIGN_ID", "camp")
    monkeypatch.setenv("LANE2_ACCOUNT_ID", "acct")
    monkeypatch.setenv("LANE2_EXPECTED_ACCOUNT_ID", "acct")
    monkeypatch.setenv("LANE2_CLOCK_OPEN", "true")
    monkeypatch.setenv("LANE2_ASSET_TRADABLE", "true")
    monkeypatch.setenv("LANE2_POSITION", "0")
    monkeypatch.setenv("LANE2_OPEN_ORDERS", "0")
    monkeypatch.setenv("LANE2_DAY_COUNT", "0")
    monkeypatch.setenv("LANE2_CAMPAIGN_COUNT", "0")
    code, lines = classify_operational_sitting(now=_NOW)
    text = "\n".join(lines)
    assert code == 2
    assert "SUBMIT_CALLS=0" in text
    assert "ORDER_DURABILITY_UNAVAILABLE" in text
    assert "TWO_TRACK_DENIED ORDER_DURABILITY_UNAVAILABLE" in text


def test_cli_refuses_fabricated_observations(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_acceptance_cli.checkout_identity",
        lambda: {"commit": "a" * 40, "tree": "b" * 40, "status": "VERIFIED"},
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_acceptance_cli.authorize_campaign", lambda: None
    )
    monkeypatch.setenv("LANE2_TRACK", "A")
    monkeypatch.setenv("LANE2_INSTRUCTION_ID", "direct_aapl_test_a")
    monkeypatch.setenv("LANE2_LIMIT_PRICE", "10")
    monkeypatch.setenv("LANE2_SESSION_ID", "2026-12-21T14:50:00Z")
    monkeypatch.setenv("LANE2_OBSERVED_AT", "2026-12-21T15:00:00Z")
    monkeypatch.setenv("LANE2_POSTGRES_EVIDENCE", "NOT_RUN")
    monkeypatch.setenv("LANE2_APPLICATION_ROLE_EVIDENCE", "NOT_RUN")
    monkeypatch.setenv("LANE2_OPERATIONAL_RELEASE", "DENIED")
    monkeypatch.setenv("LANE2_CAMPAIGN_ID", "camp")
    monkeypatch.setenv("LANE2_ACCOUNT_ID", "acct")
    code, lines = classify_operational_sitting(now=_NOW)
    text = "\n".join(lines)
    assert code == 2
    assert "SUBMIT_CALLS=0" in text
    assert "ORDER_DURABILITY_UNAVAILABLE" in text


def test_production_entry_refuses_synthetic_transport() -> None:
    transport = SyntheticPaperTransport(lambda request: {"status": "accepted"})
    with pytest.raises(GrantError) as caught:
        dispatch_paper_order(
            _order(),
            broker_client_order_id=identities(_order(), observed_at=_NOW)[2],
            transport=transport,  # type: ignore[arg-type]
        )
    assert caught.value.reason == "ORDER_DURABILITY_UNAVAILABLE"
    assert transport.calls == []
