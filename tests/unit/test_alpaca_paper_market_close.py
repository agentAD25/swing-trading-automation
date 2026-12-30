"""Attended MARKET close-only SELL checks. No broker POST and no LIVE."""

from __future__ import annotations

from decimal import Decimal

import pytest

from swingtrade.alpaca_paper_close_only import (
    refuse_unattended_market,
    refuse_unattended_sell,
)
from swingtrade.alpaca_paper_dispatch import (
    PAPER_ORDER_URL,
    SyntheticPaperTransport,
    build_paper_order_request,
)
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import (
    approved_test_order,
    economic_identity,
    identities,
)
from tests.unit.test_alpaca_paper_close_only_sell import _CLOSE, _PARENT, _close_order, _context
from tests.unit.test_alpaca_paper_lifecycle import (
    _NOW,
    MemoryLedger,
    _observed,
    _order,
    _run,
)


def _market_close(**overrides: object):
    values: dict[str, object] = {
        "limit_price": None,
        "campaign_id": "camp",
        "account_id": "acct",
        "session_id": "sess",
        "instruction_id": _CLOSE,
        "side": "SELL",
        "order_type": "MARKET",
    }
    values.update(overrides)
    return approved_test_order(**values)  # type: ignore[arg-type]


def test_market_sell_payload_has_no_limit_price() -> None:
    order = _market_close()
    body = build_paper_order_request(
        order,
        broker_client_order_id=identities(order, observed_at=_NOW)[2],
    )
    assert body["type"] == "market"
    assert body["side"] == "sell"
    assert body["qty"] == "1"
    assert body["time_in_force"] == "day"
    assert body["extended_hours"] is False
    assert "limit_price" not in body


def test_market_and_limit_economic_identity_differ() -> None:
    market = economic_identity(_market_close())
    limit = economic_identity(_close_order())
    assert market != limit


def test_market_buy_is_denied() -> None:
    with pytest.raises(GrantError) as caught:
        approved_test_order(
            limit_price=None,
            campaign_id="camp",
            account_id="acct",
            session_id="sess",
            instruction_id="direct_aapl_market_buy",
            side="BUY",
            order_type="MARKET",
        )
    assert caught.value.reason == "MARKET_BUY_DENIED"


def test_market_close_does_not_invent_a_limit_price() -> None:
    with pytest.raises(GrantError) as caught:
        approved_test_order(
            limit_price=Decimal("10"),
            campaign_id="camp",
            account_id="acct",
            session_id="sess",
            instruction_id=_CLOSE,
            side="SELL",
            order_type="MARKET",
        )
    assert caught.value.reason == "LIMIT_PRICE_REJECTED"


def test_attended_market_close_submits_once() -> None:
    ledger = MemoryLedger()
    parent, _links = _run(ledger, order=_order(instruction_id=_PARENT))
    assert parent.reason == "ACKNOWLEDGED"
    result, _close_links = _run(
        ledger,
        order=_market_close(),
        observed=_observed(position=Decimal("1")),
        close_context=_context(),
    )
    assert result.reason == "ACKNOWLEDGED"
    assert result.submit_calls == 1
    replay, _replay_links = _run(
        ledger,
        order=_market_close(),
        observed=_observed(position=Decimal("1")),
        close_context=_context(),
    )
    assert replay.submit_calls == 0


def test_market_close_without_inventory_is_denied() -> None:
    with pytest.raises(GrantError) as caught:
        _run(
            MemoryLedger(),
            order=_market_close(),
            observed=_observed(position=Decimal("0")),
            close_context=_context(),
        )
    assert caught.value.reason == "ZERO_AVAILABLE_LONG"


def test_market_close_with_open_order_is_denied() -> None:
    with pytest.raises(GrantError) as caught:
        _run(
            MemoryLedger(),
            order=_market_close(),
            observed=_observed(position=Decimal("1"), open_orders=1),
            close_context=_context(),
        )
    assert caught.value.reason in {"PENDING_CLOSE", "OPEN_ORDER_LIMIT"}


def test_closed_market_denies_market_close() -> None:
    with pytest.raises(GrantError) as caught:
        _run(
            MemoryLedger(),
            order=_market_close(),
            observed=_observed(position=Decimal("1"), clock_open=False),
            close_context=_context(),
        )
    assert caught.value.reason == "MARKET_NOT_TRADABLE"


def test_unattended_market_and_sell_remain_denied() -> None:
    with pytest.raises(GrantError) as market:
        refuse_unattended_market("MARKET")
    assert market.value.reason == "UNATTENDED_MARKET_DENIED"
    with pytest.raises(GrantError) as sell:
        refuse_unattended_sell("SELL")
    assert sell.value.reason == "UNATTENDED_SELL_DENIED"


def test_synthetic_transport_accepts_paper_host_and_denies_live_lookalike() -> None:
    transport = SyntheticPaperTransport(
        lambda request: {
            "status": "accepted",
            "client_order_id": request["client_order_id"],
            "symbol": "AAPL",
            "id": "paper-1",
            "filled_qty": "0",
        }
    )
    order = _market_close()
    body = build_paper_order_request(
        order,
        broker_client_order_id=identities(order, observed_at=_NOW)[2],
    )
    import json

    payload = json.dumps(body).encode("utf-8")
    accepted = transport("POST", PAPER_ORDER_URL, payload)
    assert accepted["status"] == "accepted"
    with pytest.raises(GrantError) as live:
        transport("POST", "https://api.alpaca.markets/v2/orders", payload)
    assert live.value.reason == "LIVE_HOST_DENIED"
    with pytest.raises(GrantError) as lookalike:
        transport("POST", "https://paper-api.alpaca.markets.example/v2/orders", payload)
    assert lookalike.value.reason == "ROUTE_DENIED"


def test_limit_close_behavior_is_preserved() -> None:
    body = build_paper_order_request(
        _close_order(),
        broker_client_order_id=identities(_close_order(), observed_at=_NOW)[2],
    )
    assert body["type"] == "limit"
    assert body["limit_price"] == "10"


def test_unknown_market_close_does_not_resubmit() -> None:
    result, _links = _run(
        MemoryLedger(),
        order=_market_close(),
        observed=_observed(position=Decimal("1")),
        close_context=_context(),
        prior_outcome="UNKNOWN",
    )
    assert result.reason == "AMBIGUOUS_RESULT_NO_RESUBMIT"
    assert result.submit_calls == 0


def _bind_cli_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    identity = {"commit": "a" * 40, "tree": "b" * 40, "status": "VERIFIED"}
    grant = type("G", (), {"grant_id": "camp", "account_id": "acct"})()
    for target in (
        "swingtrade.alpaca_paper_acceptance_cli.checkout_identity",
        "swingtrade.alpaca_paper_m13_acceptance.checkout_identity",
        "swingtrade.alpaca_paper_evidence.checkout_identity",
        "swingtrade.alpaca_paper_operational_release.checkout_identity",
    ):
        monkeypatch.setattr(target, lambda: identity)
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_acceptance_cli.authorize_campaign", lambda: grant
    )


def test_unauthorized_market_cli_is_denied(monkeypatch: pytest.MonkeyPatch) -> None:
    from swingtrade.alpaca_paper_acceptance_cli import classify_operational_sitting

    _bind_cli_identity(monkeypatch)
    monkeypatch.setenv("LANE2_TRACK", "A")
    monkeypatch.setenv("LANE2_INSTRUCTION_ID", "direct_aapl_replacement_01")
    monkeypatch.setenv("LANE2_ORDER_TYPE", "MARKET")
    monkeypatch.delenv("LANE2_LIMIT_PRICE", raising=False)
    monkeypatch.setenv("LANE2_CAMPAIGN_ID", "camp")
    monkeypatch.setenv("LANE2_ACCOUNT_ID", "acct")
    started = (_NOW).strftime("%Y-%m-%dT%H:%M:%SZ")
    monkeypatch.setenv("LANE2_SESSION_ID", started)
    monkeypatch.setenv("LANE2_OBSERVED_AT", started)
    code, lines = classify_operational_sitting(
        now=_NOW, synthetic=type("S", (), {"synthetic_boundary": True})()
    )
    text = "\n".join(lines)
    assert code != 0
    assert "MARKET_BUY_DENIED" in text
    assert "SUBMIT_CALLS=0" in text


def test_market_close_cli_rejects_a_supplied_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from swingtrade.alpaca_paper_acceptance_cli import classify_operational_sitting

    _bind_cli_identity(monkeypatch)
    monkeypatch.setenv("LANE2_TRACK", "C")
    monkeypatch.setenv("LANE2_INSTRUCTION_ID", _CLOSE)
    monkeypatch.setenv("LANE2_PARENT_INSTRUCTION_ID", _PARENT)
    monkeypatch.setenv("LANE2_ORDER_TYPE", "MARKET")
    monkeypatch.setenv("LANE2_LIMIT_PRICE", "342")
    monkeypatch.setenv("LANE2_CAMPAIGN_ID", "camp")
    monkeypatch.setenv("LANE2_ACCOUNT_ID", "acct")
    started = _NOW.strftime("%Y-%m-%dT%H:%M:%SZ")
    monkeypatch.setenv("LANE2_SESSION_ID", started)
    monkeypatch.setenv("LANE2_OBSERVED_AT", started)
    code, lines = classify_operational_sitting(
        now=_NOW, synthetic=type("S", (), {"synthetic_boundary": True})()
    )
    text = "\n".join(lines)
    assert code != 0
    assert "LIMIT_PRICE_REJECTED" in text
    assert "SUBMIT_CALLS=0" in text


def test_market_fill_reconciliation_accepts_empty_release_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from swingtrade.alpaca_paper_historical_recovery import HistoricalRecovery
    from swingtrade.alpaca_paper_lifecycle import identities
    from swingtrade.alpaca_paper_production_runtime import (
        reconcile_published_acknowledged_fill,
    )

    order = _market_close()
    intent, _identity, broker_id = identities(order, observed_at=_NOW)
    recovered = type(
        "R",
        (),
        {"outcome": "ACKNOWLEDGED", "client_order_id": intent.client_order_id},
    )()
    historical = HistoricalRecovery(
        instruction_id=_CLOSE,
        campaign_id="camp",
        account_id="acct",
        track="DIRECT_AAPL",
        provenance_id="direct_aapl",
        intent=intent,
        order=order,
        digest="a" * 64,
        release_id="b" * 64,
        economic_digest="c" * 64,
        recovered=recovered,
        broker_client_order_id=broker_id,
    )
    grant = type("G", (), {"grant_id": "camp", "account_id": "acct"})()
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_operational_release.load_published_release",
        lambda: (
            {
                "instruction_id": _CLOSE,
                "order_type": "MARKET",
                "limit_price": "",
                "quantity": "1",
                "side": "SELL",
                "symbol": "AAPL",
                "track": "DIRECT_AAPL",
            },
            "b" * 64,
        ),
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_campaign.authorize_campaign", lambda: grant
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_acceptance_cli.production_open_connection",
        lambda: type("C", (), {"close": lambda self: None})(),
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_acceptance_cli.production_close", lambda _conn: None
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_historical_recovery.recover_historical_instruction",
        lambda **_kwargs: historical,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.reconcile_acknowledged_fill",
        lambda *_args, **_kwargs: type(
            "F", (), {"reason": "FILL", "intent_id": intent.intent_id, "submit_calls": 0}
        )(),
    )
    result = reconcile_published_acknowledged_fill(
        now=_NOW,
        observe_order=lambda _client: type(
            "O", (), {"filled_avg_price": Decimal("341.90")}
        )(),
    )
    assert result is not None
    assert result["reason"] == "FILL"
    assert result["submit_calls"] == 0
    assert result["instruction_id"] == _CLOSE


def test_market_release_fields_bind_empty_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    from swingtrade.alpaca_paper_operational_release import prepare_release_fields

    _bind_cli_identity(monkeypatch)
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_operational_release.require_accepted_writer",
        lambda: None,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_operational_release.classify_final_writer_evidence",
        lambda: "EVIDENCE_BOUND",
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_operational_release.classify_release_consume_evidence",
        lambda: "EVIDENCE_BOUND",
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_operational_release.classify_runtime_evidence",
        lambda: "EVIDENCE_BOUND",
    )
    with pytest.raises(Exception) as denied:
        prepare_release_fields(
            account_id="acct",
            campaign_id="camp",
            instruction_id=_CLOSE,
            economic_digest="a" * 64,
            quantity="1",
            limit_price="342",
            order_type="MARKET",
            time_in_force="DAY",
            symbol="AAPL",
            side="SELL",
            session_started_at="2026-12-30T14:50:00Z",
            expires_at="2026-12-30T16:50:00Z",
            revocation_generation=1,
            track="C",
        )
    reason = getattr(denied.value, "reason", str(denied.value))
    assert reason == "LIMIT_PRICE_REJECTED"
