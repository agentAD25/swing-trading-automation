"""Post-acknowledgment fill reconciliation. No broker POST and no LIVE."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest

from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import (
    identities,
    reconcile_acknowledged_fill,
    require_prerequisites,
)
from swingtrade.alpaca_paper_observations import parse_individual_order
from tests.unit.test_alpaca_paper_lifecycle import (
    _NOW,
    Connections,
    MemoryLedger,
    _observed,
    _order,
    _run,
    _session,
)


def _filled(broker_id: str, *, broker_order_id: str = "paper-unit-1") -> SimpleNamespace:
    return SimpleNamespace(
        client_order_id=broker_id,
        broker_order_id=broker_order_id,
        status="filled",
        symbol="AAPL",
        side="buy",
        qty=Decimal("1"),
        filled_qty=Decimal("1"),
        filled_avg_price=Decimal("341.25"),
    )


def test_acknowledged_fill_persists_without_resubmit() -> None:
    ledger = MemoryLedger()
    first, _links = _run(ledger, order=_order(instruction_id="direct_aapl_replacement_01"))
    assert first.reason == "ACKNOWLEDGED"
    assert first.submit_calls == 1
    intent, _identity, broker_id = identities(
        _order(instruction_id="direct_aapl_replacement_01"), observed_at=_NOW
    )
    digest = str(ledger.rows[intent.intent_id]["digest"])
    links = Connections(ledger)
    admissions_before = len(ledger.rows)
    result = reconcile_acknowledged_fill(
        _order(instruction_id="direct_aapl_replacement_01"),
        ledger,
        now=_NOW,
        open_writer=links.open,
        open_reader=links.open,
        commit=links.commit,
        close=links.close,
        observe_order=lambda _client: _filled(broker_id),
        digest=digest,
    )
    assert result.reason == "FILL"
    assert result.submit_calls == 0
    assert result.outcome == "FILL"
    assert ledger.rows[intent.intent_id]["outcome"] == "FILL"
    assert ledger.rows[intent.intent_id]["fill"] == Decimal("1")
    assert len(ledger.rows) == admissions_before
    replay = reconcile_acknowledged_fill(
        _order(instruction_id="direct_aapl_replacement_01"),
        ledger,
        now=_NOW,
        open_writer=links.open,
        open_reader=links.open,
        commit=links.commit,
        close=links.close,
        observe_order=lambda _client: (_ for _ in ()).throw(AssertionError("NO_SECOND_LOOKUP")),
        digest=digest,
    )
    assert replay.reason == "FILL"
    assert replay.submit_calls == 0
    assert ledger.rows[intent.intent_id]["outcome"] == "FILL"


def test_open_order_stays_reconcile_required() -> None:
    ledger = MemoryLedger()
    _run(ledger, order=_order(instruction_id="direct_aapl_replacement_01"))
    intent, _identity, broker_id = identities(
        _order(instruction_id="direct_aapl_replacement_01"), observed_at=_NOW
    )
    digest = str(ledger.rows[intent.intent_id]["digest"])
    links = Connections(ledger)
    pending = SimpleNamespace(
        client_order_id=broker_id,
        broker_order_id="paper-unit-1",
        status="pending_new",
        symbol="AAPL",
        side="buy",
        qty=Decimal("1"),
        filled_qty=Decimal("0"),
        filled_avg_price=None,
    )
    result = reconcile_acknowledged_fill(
        _order(instruction_id="direct_aapl_replacement_01"),
        ledger,
        now=_NOW,
        open_writer=links.open,
        open_reader=links.open,
        commit=links.commit,
        close=links.close,
        observe_order=lambda _client: pending,
        digest=digest,
    )
    assert result.reason == "RECONCILE_REQUIRED"
    assert result.submit_calls == 0
    assert ledger.rows[intent.intent_id]["outcome"] == "ACKNOWLEDGED"


def test_fill_identity_mismatch_fails_closed() -> None:
    ledger = MemoryLedger()
    _run(ledger, order=_order(instruction_id="direct_aapl_replacement_01"))
    intent, _identity, broker_id = identities(
        _order(instruction_id="direct_aapl_replacement_01"), observed_at=_NOW
    )
    digest = str(ledger.rows[intent.intent_id]["digest"])
    links = Connections(ledger)
    foreign = _filled(broker_id, broker_order_id="other-broker")
    with pytest.raises(GrantError) as caught:
        reconcile_acknowledged_fill(
            _order(instruction_id="direct_aapl_replacement_01"),
            ledger,
            now=_NOW,
            open_writer=links.open,
            open_reader=links.open,
            commit=links.commit,
            close=links.close,
            observe_order=lambda _client: foreign,
            digest=digest,
        )
    assert caught.value.reason == "BROKER_IDENTITY_CONFLICT"
    assert ledger.rows[intent.intent_id]["outcome"] == "ACKNOWLEDGED"


def test_position_limit_blocks_additional_buy() -> None:
    with pytest.raises(GrantError) as caught:
        require_prerequisites(
            _order(instruction_id="statsedge_instruction_01"),
            _session(),
            _observed(position=Decimal("1")),
            now=_NOW,
        )
    assert caught.value.reason == "POSITION_LIMIT"


def test_individual_order_retains_filled_avg_price() -> None:
    observation = parse_individual_order(
        {
            "id": "broker0001",
            "client_order_id": "lane2order0001",
            "symbol": "AAPL",
            "side": "buy",
            "type": "limit",
            "time_in_force": "day",
            "qty": "1",
            "filled_qty": "1",
            "filled_avg_price": "341.25",
            "status": "filled",
            "created_at": "2026-12-23T14:32:00Z",
            "updated_at": "2026-12-23T14:32:59Z",
            "filled_at": "2026-12-23T14:32:59Z",
        },
        route="order_client",
        lookup_identity="lane2order0001",
        observed_at=datetime(2026, 12, 23, 14, 33, tzinfo=UTC),
        session_id="2026-12-23T13:00:04Z",
        campaign_id="paper-campaign-1",
        account_id="accountlabel",
    )
    assert observation.filled_avg_price == Decimal("341.25")
    assert observation.status == "filled"
