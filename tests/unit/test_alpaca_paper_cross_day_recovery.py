"""Cross-day historical identity recovery. No broker POST and no LIVE."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from swingtrade.alpaca_paper_acceptance_cli import classify_operational_sitting, main
from swingtrade.alpaca_paper_close_only import recover_close_context, require_close_inventory
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_historical_recovery import (
    recover_historical_instruction,
)
from swingtrade.alpaca_paper_lifecycle import (
    ApprovedOrder,
    approved_test_order,
    identities,
    reconcile_acknowledged_fill,
)
from swingtrade.alpaca_paper_production_runtime import (
    CYCLE_ACTIVATE_ONLY,
    classify_scheduled_cycle_outcome,
    run_scheduled_cycle,
)
from swingtrade.alpaca_paper_release_consume import MemoryReleaseStore
from tests.unit.test_alpaca_paper_close_only_sell import _envelope, _grant
from tests.unit.test_alpaca_paper_lifecycle import (
    Connections,
    MemoryLedger,
    _observed,
    _run,
    _session,
)
from tests.unit.test_alpaca_paper_public_cli_e2e import _NOW as _CLI_NOW
from tests.unit.test_alpaca_paper_public_cli_e2e import _bind_positive_path
from tests.unit.test_alpaca_paper_public_cli_e2e import _observed as _cli_observed

_PARENT = "direct_aapl_replacement_01"
_CLOSE = "direct_aapl_close_01"
_PRIOR = "direct_aapl_close_00"
_DAY1 = datetime(2026, 12, 23, 15, 0, tzinfo=UTC)
_DAY2 = datetime(2026, 12, 24, 15, 0, tzinfo=UTC)
_BUY = Decimal("342")
_CLOSE_PX = Decimal("342.41")
_STATSEDGE_PROVENANCE = "ab" * 32


def _buy(**overrides: object) -> ApprovedOrder:
    values: dict[str, object] = {
        "limit_price": _BUY,
        "campaign_id": "camp",
        "account_id": "acct",
        "session_id": "sess-day1",
        "instruction_id": _PARENT,
    }
    values.update(overrides)
    return approved_test_order(**values)  # type: ignore[arg-type]


def _sell(instruction_id: str = _CLOSE, **overrides: object) -> ApprovedOrder:
    values: dict[str, object] = {
        "limit_price": _CLOSE_PX,
        "campaign_id": "camp",
        "account_id": "acct",
        "session_id": "sess-day2",
        "instruction_id": instruction_id,
        "side": "SELL",
    }
    values.update(overrides)
    return approved_test_order(**values)  # type: ignore[arg-type]


def _statsedge() -> ApprovedOrder:
    return ApprovedOrder(
        symbol="AAPL",
        side="BUY",
        quantity=Decimal("1"),
        limit_price=_BUY,
        order_type="LIMIT",
        time_in_force="DAY",
        campaign_id="camp",
        account_id="acct",
        session_id="sess-day1",
        host="paper-api.alpaca.markets",
        track="STATSEDGE",
        provenance_id=_STATSEDGE_PROVENANCE,
        instruction_id="statsedge_instruction_01",
    )


def _fill(ledger: MemoryLedger, order: ApprovedOrder, when: datetime) -> None:
    intent, _identity, broker_id = identities(order, observed_at=when)
    digest = str(ledger.rows[intent.intent_id]["digest"])
    links = Connections(ledger)
    filled = SimpleNamespace(
        client_order_id=broker_id,
        broker_order_id="paper-unit-1",
        status="filled",
        symbol="AAPL",
        side="buy" if order.side == "BUY" else "sell",
        qty=Decimal("1"),
        filled_qty=Decimal("1"),
        filled_avg_price=Decimal("341.95"),
    )
    result = reconcile_acknowledged_fill(
        order,
        ledger,
        now=when,
        open_writer=links.open,
        open_reader=links.open,
        commit=links.commit,
        close=links.close,
        observe_order=lambda _client: filled,
        digest=digest,
    )
    assert result.reason == "FILL"
    assert result.submit_calls == 0


def _admit_parent(ledger: MemoryLedger, *, when: datetime = _DAY1) -> ApprovedOrder:
    order = _buy()
    result, _links = _run(
        ledger,
        order=order,
        now=when,
        session=_session(started_at=when - timedelta(minutes=10)),
        observed=_observed(observed_at=when),
    )
    assert result.reason == "ACKNOWLEDGED"
    _fill(ledger, order, when)
    return order


def test_next_day_close_recovers_original_buy_identity() -> None:
    ledger = MemoryLedger()
    parent = _admit_parent(ledger)
    recovered = recover_historical_instruction(
        ledger=ledger,
        connection=object(),
        instruction_id=_PARENT,
        campaign_id="camp",
        account_id="acct",
    )
    original, _identity, _broker = identities(parent, observed_at=_DAY1)
    close_shaped, _cid, _cbroker = identities(
        _buy(limit_price=_CLOSE_PX), observed_at=_DAY2
    )
    assert recovered.intent.limit_price == _BUY
    assert recovered.intent.daily_risk_id == original.daily_risk_id
    assert recovered.digest == ledger.rows[original.intent_id]["digest"]
    assert recovered.digest != identities(parent, observed_at=_DAY2)[0].daily_risk_id
    assert recovered.intent.daily_risk_id != close_shaped.daily_risk_id
    context = recover_close_context(
        ledger=ledger,
        reader=object(),
        parent_order=_buy(limit_price=_CLOSE_PX, session_id="sess-day2"),
        close_order=_sell(),
        prior_close_orders=(),
        attended=True,
        amendment_ok=True,
        attended_grant_ok=True,
    )
    assert context.parent_outcome == "FILL"
    assert context.parent_fill_qty == Decimal("1")
    require_close_inventory(
        sale_quantity=Decimal("1"),
        observed_position=Decimal("1"),
        open_orders=0,
        context=context,
    )


def test_same_day_close_at_different_price_recovers_parent() -> None:
    ledger = MemoryLedger()
    _admit_parent(ledger, when=_DAY1)
    context = recover_close_context(
        ledger=ledger,
        reader=object(),
        parent_order=_buy(limit_price=_CLOSE_PX),
        close_order=_sell(session_id="sess-day1"),
        prior_close_orders=(),
        attended=True,
        amendment_ok=True,
        attended_grant_ok=True,
    )
    assert context.parent_outcome == "FILL"


def test_buy_and_close_on_different_trading_days() -> None:
    ledger = MemoryLedger()
    _admit_parent(ledger, when=_DAY1)
    close = _sell()
    context = recover_close_context(
        ledger=ledger,
        reader=object(),
        parent_order=_buy(),
        close_order=close,
        prior_close_orders=(),
        attended=True,
        amendment_ok=True,
        attended_grant_ok=True,
    )
    result, _links = _run(
        ledger,
        order=close,
        now=_DAY2,
        session=_session(started_at=_DAY2 - timedelta(minutes=10)),
        observed=_observed(position=Decimal("1"), observed_at=_DAY2),
        close_context=context,
    )
    assert result.reason == "ACKNOWLEDGED"
    close_intent, _identity, _broker = identities(close, observed_at=_DAY2)
    parent_intent, _pid, _pbroker = identities(_buy(), observed_at=_DAY1)
    assert close_intent.daily_risk_id != parent_intent.daily_risk_id
    assert close_intent.intent_id != parent_intent.intent_id


def test_historical_admission_survives_session_renewal() -> None:
    ledger = MemoryLedger()
    parent = _admit_parent(ledger)
    recovered = recover_historical_instruction(
        ledger=ledger,
        connection=object(),
        instruction_id=_PARENT,
        campaign_id="camp",
        account_id="acct",
        session_id="renewed-session",
    )
    original, _identity, _broker = identities(parent, observed_at=_DAY1)
    assert recovered.intent.session_id == original.session_id
    assert recovered.digest == ledger.rows[original.intent_id]["digest"]


def test_historical_order_survives_authorized_source_successor() -> None:
    ledger = MemoryLedger()
    _admit_parent(ledger)
    recovered = recover_historical_instruction(
        ledger=ledger,
        connection=object(),
        instruction_id=_PARENT,
        campaign_id="camp",
        account_id="acct",
    )
    assert recovered.recovered is not None
    assert str(getattr(recovered.recovered, "outcome", "")) == "FILL"


def test_later_buy_fill_persists_on_subsequent_day() -> None:
    ledger = MemoryLedger()
    order = _buy()
    result, _links = _run(
        ledger,
        order=order,
        now=_DAY1,
        session=_session(started_at=_DAY1 - timedelta(minutes=10)),
        observed=_observed(observed_at=_DAY1),
    )
    assert result.reason == "ACKNOWLEDGED"
    recovered = recover_historical_instruction(
        ledger=ledger,
        connection=object(),
        instruction_id=_PARENT,
        campaign_id="camp",
        account_id="acct",
    )
    intent, _identity, broker_id = identities(order, observed_at=_DAY1)
    links = Connections(ledger)
    filled = SimpleNamespace(
        client_order_id=broker_id,
        broker_order_id="paper-unit-1",
        status="filled",
        symbol="AAPL",
        side="buy",
        qty=Decimal("1"),
        filled_qty=Decimal("1"),
        filled_avg_price=Decimal("341.95"),
    )
    persisted = reconcile_acknowledged_fill(
        recovered.order,
        ledger,
        now=_DAY2,
        open_writer=links.open,
        open_reader=links.open,
        commit=links.commit,
        close=links.close,
        observe_order=lambda _client: filled,
        digest=recovered.digest,
    )
    assert persisted.reason == "FILL"
    assert persisted.submit_calls == 0
    assert ledger.rows[intent.intent_id]["outcome"] == "FILL"


def test_later_sell_fill_persists_on_subsequent_day() -> None:
    ledger = MemoryLedger()
    _admit_parent(ledger)
    close = _sell()
    context = recover_close_context(
        ledger=ledger,
        reader=object(),
        parent_order=_buy(),
        close_order=close,
        prior_close_orders=(),
        attended=True,
        amendment_ok=True,
        attended_grant_ok=True,
    )
    result, _links = _run(
        ledger,
        order=close,
        now=_DAY2,
        session=_session(started_at=_DAY2 - timedelta(minutes=10)),
        observed=_observed(position=Decimal("1"), observed_at=_DAY2),
        close_context=context,
    )
    assert result.reason == "ACKNOWLEDGED"
    recovered = recover_historical_instruction(
        ledger=ledger,
        connection=object(),
        instruction_id=_CLOSE,
        campaign_id="camp",
        account_id="acct",
    )
    links = Connections(ledger)
    filled = SimpleNamespace(
        client_order_id=recovered.broker_client_order_id,
        broker_order_id="paper-unit-1",
        status="filled",
        symbol="AAPL",
        side="sell",
        qty=Decimal("1"),
        filled_qty=Decimal("1"),
        filled_avg_price=Decimal("342.41"),
    )
    persisted = reconcile_acknowledged_fill(
        recovered.order,
        ledger,
        now=_DAY2 + timedelta(days=1),
        open_writer=links.open,
        open_reader=links.open,
        commit=links.commit,
        close=links.close,
        observe_order=lambda _client: filled,
        digest=recovered.digest,
    )
    assert persisted.reason == "FILL"
    assert persisted.submit_calls == 0


def test_authentic_statsedge_provenance_is_recovered() -> None:
    ledger = MemoryLedger()
    order = _statsedge()
    result, _links = _run(
        ledger,
        order=order,
        now=_DAY1,
        session=_session(started_at=_DAY1 - timedelta(minutes=10)),
        observed=_observed(observed_at=_DAY1),
    )
    assert result.reason == "ACKNOWLEDGED"
    recovered = recover_historical_instruction(
        ledger=ledger,
        connection=object(),
        instruction_id=order.instruction_id,
        campaign_id="camp",
        account_id="acct",
        track="STATSEDGE",
        provenance_id=_STATSEDGE_PROVENANCE,
    )
    assert recovered.intent.source_fingerprint == _STATSEDGE_PROVENANCE
    with pytest.raises(GrantError) as caught:
        recover_historical_instruction(
            ledger=ledger,
            connection=object(),
            instruction_id=order.instruction_id,
            campaign_id="camp",
            account_id="acct",
            track="DIRECT_AAPL",
            provenance_id="direct_aapl",
        )
    assert caught.value.reason == "HISTORICAL_IDENTITY_MISSING"


def test_wrong_historical_limit_is_rejected() -> None:
    ledger = MemoryLedger()
    _admit_parent(ledger)
    with pytest.raises(GrantError) as caught:
        recover_historical_instruction(
            ledger=ledger,
            connection=object(),
            instruction_id=_PARENT,
            campaign_id="camp",
            account_id="acct",
            expected_limit=_CLOSE_PX,
        )
    assert caught.value.reason == "HISTORICAL_LIMIT_MISMATCH"


def test_wrong_historical_day_is_rejected() -> None:
    ledger = MemoryLedger()
    parent = _admit_parent(ledger)
    wrong, _identity, _broker = identities(parent, observed_at=_DAY2)
    with pytest.raises(GrantError) as caught:
        recover_historical_instruction(
            ledger=ledger,
            connection=object(),
            instruction_id=_PARENT,
            campaign_id="camp",
            account_id="acct",
            expected_daily_risk_id=wrong.daily_risk_id,
        )
    assert caught.value.reason == "HISTORICAL_DAY_MISMATCH"


def test_wrong_digest_release_campaign_account_or_instruction_is_rejected() -> None:
    ledger = MemoryLedger()
    _admit_parent(ledger)
    with pytest.raises(GrantError) as digest:
        recover_historical_instruction(
            ledger=ledger,
            connection=object(),
            instruction_id=_PARENT,
            campaign_id="camp",
            account_id="acct",
            expected_digest="ab" * 32,
        )
    assert digest.value.reason == "HISTORICAL_DIGEST_MISMATCH"
    with pytest.raises(GrantError) as campaign:
        recover_historical_instruction(
            ledger=ledger,
            connection=object(),
            instruction_id=_PARENT,
            campaign_id="other-camp",
            account_id="acct",
        )
    assert campaign.value.reason in {
        "HISTORICAL_IDENTITY_MISSING",
        "RELEASE_CAMPAIGN_MISMATCH",
    }
    with pytest.raises(GrantError) as account:
        recover_historical_instruction(
            ledger=ledger,
            connection=object(),
            instruction_id=_PARENT,
            campaign_id="camp",
            account_id="other-acct",
        )
    assert account.value.reason in {"HISTORICAL_IDENTITY_MISSING", "ACCOUNT_MISMATCH"}
    with pytest.raises(GrantError) as instruction:
        recover_historical_instruction(
            ledger=ledger,
            connection=object(),
            instruction_id="direct_aapl_other_01",
            campaign_id="camp",
            account_id="acct",
        )
    assert instruction.value.reason == "HISTORICAL_IDENTITY_MISSING"
    with pytest.raises(GrantError) as release:
        recover_historical_instruction(
            ledger=ledger,
            connection=object(),
            instruction_id=_PARENT,
            campaign_id="camp",
            account_id="acct",
            expected_release_id="cd" * 32,
        )
    assert release.value.reason == "HISTORICAL_RELEASE_MISSING"


def test_missing_historical_identity_is_rejected() -> None:
    with pytest.raises(GrantError) as caught:
        recover_historical_instruction(
            ledger=MemoryLedger(),
            connection=object(),
            instruction_id=_PARENT,
            campaign_id="camp",
            account_id="acct",
        )
    assert caught.value.reason == "HISTORICAL_IDENTITY_MISSING"


def test_forged_parent_fill_is_rejected() -> None:
    ledger = MemoryLedger()
    order = _buy()
    result, _links = _run(
        ledger,
        order=order,
        now=_DAY1,
        session=_session(started_at=_DAY1 - timedelta(minutes=10)),
        observed=_observed(observed_at=_DAY1),
    )
    assert result.reason == "ACKNOWLEDGED"
    context = recover_close_context(
        ledger=ledger,
        reader=object(),
        parent_order=order,
        close_order=_sell(),
        prior_close_orders=(),
        attended=True,
        amendment_ok=True,
        attended_grant_ok=True,
    )
    assert context.parent_outcome == "ACKNOWLEDGED"
    with pytest.raises(GrantError) as caught:
        require_close_inventory(
            sale_quantity=Decimal("1"),
            observed_position=Decimal("1"),
            open_orders=0,
            context=context,
        )
    assert caught.value.reason == "PARENT_FILL_REQUIRED"


def test_omitted_prior_close_cannot_increase_availability() -> None:
    ledger = MemoryLedger()
    _admit_parent(ledger)
    prior = _sell(instruction_id=_PRIOR, limit_price=Decimal("341.50"))
    context = recover_close_context(
        ledger=ledger,
        reader=object(),
        parent_order=_buy(),
        close_order=prior,
        prior_close_orders=(),
        attended=True,
        amendment_ok=True,
        attended_grant_ok=True,
    )
    result, _links = _run(
        ledger,
        order=prior,
        now=_DAY1,
        session=_session(started_at=_DAY1 - timedelta(minutes=10)),
        observed=_observed(position=Decimal("1"), observed_at=_DAY1),
        close_context=context,
    )
    assert result.reason == "ACKNOWLEDGED"
    _fill(ledger, prior, _DAY1)
    omitted = recover_close_context(
        ledger=ledger,
        reader=object(),
        parent_order=_buy(),
        close_order=_sell(),
        prior_close_orders=(),
        attended=True,
        amendment_ok=True,
        attended_grant_ok=True,
    )
    assert omitted.prior_close_fill_qty == Decimal("1")
    with pytest.raises(GrantError) as caught:
        require_close_inventory(
            sale_quantity=Decimal("1"),
            observed_position=Decimal("1"),
            open_orders=0,
            context=omitted,
        )
    assert caught.value.reason == "ZERO_CAMPAIGN_LONG"


def test_unknown_prior_close_blocks_execution() -> None:
    ledger = MemoryLedger()
    _admit_parent(ledger)
    prior = _sell(instruction_id=_PRIOR, limit_price=Decimal("341.50"))
    context = recover_close_context(
        ledger=ledger,
        reader=object(),
        parent_order=_buy(),
        close_order=prior,
        prior_close_orders=(),
        attended=True,
        amendment_ok=True,
        attended_grant_ok=True,
    )
    result, _links = _run(
        ledger,
        order=prior,
        now=_DAY1,
        session=_session(started_at=_DAY1 - timedelta(minutes=10)),
        observed=_observed(position=Decimal("1"), observed_at=_DAY1),
        close_context=context,
    )
    assert result.reason == "ACKNOWLEDGED"
    blocked = recover_close_context(
        ledger=ledger,
        reader=object(),
        parent_order=_buy(),
        close_order=_sell(),
        prior_close_orders=(),
        attended=True,
        amendment_ok=True,
        attended_grant_ok=True,
    )
    with pytest.raises(GrantError) as caught:
        require_close_inventory(
            sale_quantity=Decimal("1"),
            observed_position=Decimal("1"),
            open_orders=0,
            context=blocked,
        )
    assert caught.value.reason == "PENDING_CLOSE"


def test_prior_close_with_different_price_and_date_recovers() -> None:
    ledger = MemoryLedger()
    _admit_parent(ledger)
    prior = _sell(instruction_id=_PRIOR, limit_price=Decimal("341.50"), session_id="sess-day1")
    context = recover_close_context(
        ledger=ledger,
        reader=object(),
        parent_order=_buy(),
        close_order=prior,
        prior_close_orders=(),
        attended=True,
        amendment_ok=True,
        attended_grant_ok=True,
    )
    result, _links = _run(
        ledger,
        order=prior,
        now=_DAY1,
        session=_session(started_at=_DAY1 - timedelta(minutes=10)),
        observed=_observed(position=Decimal("1"), observed_at=_DAY1),
        close_context=context,
    )
    assert result.reason == "ACKNOWLEDGED"
    recovered = recover_historical_instruction(
        ledger=ledger,
        connection=object(),
        instruction_id=_PRIOR,
        campaign_id="camp",
        account_id="acct",
    )
    assert recovered.intent.limit_price == Decimal("341.50")
    original, _identity, _broker = identities(prior, observed_at=_DAY1)
    assert recovered.intent.daily_risk_id == original.daily_risk_id


def test_concurrent_close_attempts_cannot_oversell() -> None:
    ledger = MemoryLedger()
    _admit_parent(ledger)
    first = recover_close_context(
        ledger=ledger,
        reader=object(),
        parent_order=_buy(),
        close_order=_sell(),
        prior_close_orders=(),
        attended=True,
        amendment_ok=True,
        attended_grant_ok=True,
    )
    result, _links = _run(
        ledger,
        order=_sell(),
        now=_DAY2,
        session=_session(started_at=_DAY2 - timedelta(minutes=10)),
        observed=_observed(position=Decimal("1"), observed_at=_DAY2),
        close_context=first,
    )
    assert result.reason == "ACKNOWLEDGED"
    second = recover_close_context(
        ledger=ledger,
        reader=object(),
        parent_order=_buy(),
        close_order=_sell(instruction_id="direct_aapl_close_02"),
        prior_close_orders=(),
        attended=True,
        amendment_ok=True,
        attended_grant_ok=True,
    )
    with pytest.raises(GrantError) as caught:
        require_close_inventory(
            sale_quantity=Decimal("1"),
            observed_position=Decimal("1"),
            open_orders=1,
            context=second,
        )
    assert caught.value.reason == "PENDING_CLOSE"


def test_historical_test_a_remains_quarantined() -> None:
    with pytest.raises(GrantError) as caught:
        recover_historical_instruction(
            ledger=MemoryLedger(),
            connection=object(),
            instruction_id="direct_aapl_test_a",
            campaign_id="camp",
            account_id="acct",
        )
    assert caught.value.reason == "HISTORICAL_TEST_A_QUARANTINED"


def test_duplicate_admission_and_submission_remain_protected() -> None:
    ledger = MemoryLedger()
    order = _buy()
    first, _links = _run(
        ledger,
        order=order,
        now=_DAY1,
        session=_session(started_at=_DAY1 - timedelta(minutes=10)),
        observed=_observed(observed_at=_DAY1),
    )
    assert first.reason == "ACKNOWLEDGED"
    assert first.submit_calls == 1
    second, _links = _run(
        ledger,
        order=order,
        now=_DAY1,
        session=_session(started_at=_DAY1 - timedelta(minutes=10)),
        observed=_observed(observed_at=_DAY1),
    )
    assert second.reason == "ECONOMIC_REPLAY"
    assert second.submit_calls == 0
    assert len(ledger.rows) == 1


def test_campaign_and_daily_accounting_across_trading_days() -> None:
    ledger = MemoryLedger()
    _admit_parent(ledger, when=_DAY1)
    parent_intent, _identity, _broker = identities(_buy(), observed_at=_DAY1)
    close = _sell()
    context = recover_close_context(
        ledger=ledger,
        reader=object(),
        parent_order=_buy(),
        close_order=close,
        prior_close_orders=(),
        attended=True,
        amendment_ok=True,
        attended_grant_ok=True,
    )
    result, _links = _run(
        ledger,
        order=close,
        now=_DAY2,
        session=_session(started_at=_DAY2 - timedelta(minutes=10)),
        observed=_observed(position=Decimal("1"), observed_at=_DAY2, campaign_count=1),
        close_context=context,
    )
    assert result.reason == "ACKNOWLEDGED"
    close_intent, _cid, _cbroker = identities(close, observed_at=_DAY2)
    assert ledger.rows[parent_intent.intent_id]["daily_risk_id"] != ledger.rows[
        close_intent.intent_id
    ]["daily_risk_id"]
    assert len(ledger.rows) == 2


def test_terminal_reconciliation_replay_does_not_submit() -> None:
    ledger = MemoryLedger()
    _admit_parent(ledger)
    recovered = recover_historical_instruction(
        ledger=ledger,
        connection=object(),
        instruction_id=_PARENT,
        campaign_id="camp",
        account_id="acct",
    )
    links = Connections(ledger)
    replay = reconcile_acknowledged_fill(
        recovered.order,
        ledger,
        now=_DAY2,
        open_writer=links.open,
        open_reader=links.open,
        commit=links.commit,
        close=links.close,
        observe_order=lambda _client: (_ for _ in ()).throw(AssertionError("NO_LOOKUP")),
        digest=recovered.digest,
    )
    assert replay.reason == "FILL"
    assert replay.submit_calls == 0
    assert len(ledger.rows) == 1
    parent_intent, _identity, _broker = identities(recovered.order, observed_at=_DAY1)
    assert ledger.rows[parent_intent.intent_id]["outcome"] == "FILL"


def test_terminal_close_replay_does_not_submit() -> None:
    ledger = MemoryLedger()
    _admit_parent(ledger)
    close = _sell()
    context = recover_close_context(
        ledger=ledger,
        reader=object(),
        parent_order=_buy(),
        close_order=close,
        prior_close_orders=(),
        attended=True,
        amendment_ok=True,
        attended_grant_ok=True,
    )
    result, _links = _run(
        ledger,
        order=close,
        now=_DAY2,
        session=_session(started_at=_DAY2 - timedelta(minutes=10)),
        observed=_observed(position=Decimal("1"), observed_at=_DAY2),
        close_context=context,
    )
    assert result.reason == "ACKNOWLEDGED"
    recovered = recover_historical_instruction(
        ledger=ledger,
        connection=object(),
        instruction_id=_CLOSE,
        campaign_id="camp",
        account_id="acct",
    )
    links = Connections(ledger)
    filled = SimpleNamespace(
        client_order_id=recovered.broker_client_order_id,
        broker_order_id="paper-unit-1",
        status="filled",
        symbol="AAPL",
        side="sell",
        qty=Decimal("1"),
        filled_qty=Decimal("1"),
        filled_avg_price=Decimal("342.41"),
    )
    persisted = reconcile_acknowledged_fill(
        recovered.order,
        ledger,
        now=_DAY2,
        open_writer=links.open,
        open_reader=links.open,
        commit=links.commit,
        close=links.close,
        observe_order=lambda _client: filled,
        digest=recovered.digest,
    )
    assert persisted.reason == "FILL"
    replay = reconcile_acknowledged_fill(
        recovered.order,
        ledger,
        now=_DAY2 + timedelta(days=1),
        open_writer=links.open,
        open_reader=links.open,
        commit=links.commit,
        close=links.close,
        observe_order=lambda _client: (_ for _ in ()).throw(AssertionError("NO_LOOKUP")),
        digest=recovered.digest,
    )
    assert replay.reason == "FILL"
    assert replay.submit_calls == 0
    assert len(ledger.rows) == 2


def test_unattended_sell_and_live_remain_denied() -> None:
    from swingtrade.alpaca_paper_close_only import refuse_unattended_sell
    from swingtrade.alpaca_paper_lifecycle import operational_order_gate

    with pytest.raises(GrantError) as sell:
        refuse_unattended_sell("SELL")
    assert sell.value.reason == "UNATTENDED_SELL_DENIED"
    with pytest.raises(GrantError) as live:
        approved_test_order(
            limit_price=_CLOSE_PX,
            campaign_id="camp",
            account_id="acct",
            session_id="sess",
            instruction_id=_CLOSE,
            side="SELL",
            host="api.alpaca.markets",
        )
    assert live.value.reason == "LIVE_HOST_DENIED"
    del operational_order_gate


def test_scheduler_reports_recovery_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.dispatch_production",
        lambda _instruction: {
            "status": "ACTIVATED",
            "reason": "UNATTENDED_RUNTIME_ACTIVATED",
            "submit_calls": 0,
            "live": "DENIED",
        },
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.reconcile_published_acknowledged_fill",
        lambda: (_ for _ in ()).throw(GrantError("HISTORICAL_DIGEST_MISMATCH")),
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.UnattendedCycleLock.acquire",
        lambda self: True,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.UnattendedCycleLock.release",
        lambda self: None,
    )
    code = run_scheduled_cycle()
    assert code == 1
    outcome, terminal = classify_scheduled_cycle_outcome(
        activation={
            "status": "ACTIVATED",
            "reason": "UNATTENDED_RUNTIME_ACTIVATED",
            "submit_calls": 0,
        },
        discovery_error="HISTORICAL_DIGEST_MISMATCH",
    )
    assert outcome != CYCLE_ACTIVATE_ONLY
    assert terminal["reason"] == "HISTORICAL_DIGEST_MISMATCH"
    assert terminal["submit_calls"] == 0


def test_normal_no_signal_scheduler_behavior_remains(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.dispatch_production",
        lambda _instruction: {
            "status": "ACTIVATED",
            "reason": "UNATTENDED_RUNTIME_ACTIVATED",
            "submit_calls": 0,
            "live": "DENIED",
        },
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.reconcile_published_acknowledged_fill",
        lambda: None,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.discover_unattended_statsedge_instruction",
        lambda: None,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.UnattendedCycleLock.acquire",
        lambda self: True,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.UnattendedCycleLock.release",
        lambda self: None,
    )
    assert run_scheduled_cycle() == 0
    text = capsys.readouterr().out
    assert "UNATTENDED_CYCLE_OUTCOME=ACTIVATE_ONLY_NO_SUBMISSION" in text
    assert "UNATTENDED_SUBMIT_CALLS=0" in text


def test_public_track_c_cli_recovers_parent_without_close_price(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ledger = MemoryLedger()
    _admit_parent(ledger)
    identity = {"commit": "a" * 40, "tree": "b" * 40, "status": "VERIFIED"}
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_acceptance_cli.checkout_identity", lambda: identity
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_m13_acceptance.checkout_identity", lambda: identity
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_evidence.checkout_identity", lambda: identity
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.authorize_campaign", lambda: None
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_acceptance_cli.authorize_campaign", lambda: None
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.application_role_certified", lambda: True
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_acceptance_cli.application_role_certified",
        lambda: True,
    )
    monkeypatch.setenv("LANE2_TRACK", "C")
    monkeypatch.setenv("LANE2_INSTRUCTION_ID", _CLOSE)
    monkeypatch.setenv("LANE2_PARENT_INSTRUCTION_ID", _PARENT)
    monkeypatch.setenv("LANE2_LIMIT_PRICE", "342.41")
    monkeypatch.setenv("LANE2_CAMPAIGN_ID", "camp")
    monkeypatch.setenv("LANE2_ACCOUNT_ID", "acct")
    started = (_DAY2 - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
    monkeypatch.setenv("LANE2_SESSION_ID", started)
    monkeypatch.setenv("LANE2_OBSERVED_AT", _DAY2.strftime("%Y-%m-%dT%H:%M:%SZ"))
    monkeypatch.setenv("LANE2_CLOCK_OPEN", "true")
    monkeypatch.setenv("LANE2_ASSET_TRADABLE", "true")
    monkeypatch.setenv("LANE2_OPEN_ORDERS", "0")
    monkeypatch.setenv("LANE2_DAY_COUNT", "0")
    monkeypatch.setenv("LANE2_CAMPAIGN_COUNT", "1")
    monkeypatch.setenv("LANE2_POSITION", "1")
    links = Connections(ledger)
    code, lines = classify_operational_sitting(
        now=_DAY2,
        ledger=ledger,
        open_writer=links.open,
        open_reader=links.open,
        commit=links.commit,
        close=links.close,
        synthetic=type(
            "S",
            (),
            {
                "synthetic_boundary": True,
                "exchange": lambda self, req: {
                    "status": "accepted",
                    "client_order_id": req["client_order_id"],
                    "symbol": "AAPL",
                    "id": "paper-cli-close",
                    "filled_qty": "0",
                },
            },
        )(),
        close_context=recover_close_context(
            ledger=ledger,
            reader=object(),
            parent_order=_buy(limit_price=_CLOSE_PX),
            close_order=_sell(),
            prior_close_orders=(),
            attended=True,
            amendment_ok=True,
            attended_grant_ok=True,
        ),
    )
    assert "CLOSE_ONLY_TRACK=ATTENDED" in lines, lines
    assert "LIFECYCLE_ENTRY=invoke_operational_lifecycle" in lines, lines
    assert code in {0, 1, 2}


def test_public_production_track_c_next_day_close_recovers_parent(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ledger = MemoryLedger()
    parent = _buy()
    result, _links = _run(
        ledger,
        order=parent,
        now=_DAY1,
        session=_session(started_at=_DAY1 - timedelta(minutes=10)),
        observed=_observed(observed_at=_DAY1),
    )
    assert result.reason == "ACKNOWLEDGED"
    _fill(ledger, parent, _DAY1)
    links = Connections(ledger)
    store = MemoryReleaseStore()
    calls = _bind_positive_path(
        monkeypatch,
        ledger=ledger,
        store=store,
        links=links,
        observed=_cli_observed(position=Decimal("1"), observed_at=_CLI_NOW, campaign_count=1),
        counts=(0, 1),
    )
    monkeypatch.setenv("LANE2_TRACK", "C")
    monkeypatch.setenv("LANE2_INSTRUCTION_ID", _CLOSE)
    monkeypatch.setenv("LANE2_PARENT_INSTRUCTION_ID", _PARENT)
    monkeypatch.setenv("LANE2_LIMIT_PRICE", "342.41")
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_close_only.load_close_only_envelope",
        lambda *args, **kwargs: _envelope(),
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_close_only.load_attended_close_grant",
        lambda *args, **kwargs: _grant(),
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_operational_release.load_published_release",
        lambda: ({"instruction_id": _CLOSE, "side": "SELL"}, "a" * 64),
    )
    code = main()
    text = capsys.readouterr().out
    assert "CLOSE_ONLY_TRACK=ATTENDED" in text
    assert "LIFECYCLE_ENTRY=invoke_operational_lifecycle" in text
    assert "LIFECYCLE=ACKNOWLEDGED" in text
    assert "SUBMIT_CALLS=1" in text
    assert "PARENT_FILL_REQUIRED" not in text
    assert code == 0
    assert len(calls) == 1
    assert calls[0]["side"] == "sell"
    assert calls[0]["limit_price"] == "342.41"
