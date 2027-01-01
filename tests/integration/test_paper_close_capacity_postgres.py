"""Disposable PostgreSQL close-capacity and fill-price checks.

A skip is NOT_RUN. This module never connects to ports 5432 or 5433.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.pool import NullPool

from swingtrade.execution_ledger import LedgerConflict, LedgerRejected, LedgerUnavailable
from swingtrade.execution_ledger_paper import record_paper_intent, record_paper_outcome
from swingtrade.execution_ledger_paper_close import (
    CLOSE_CAPACITY_POLICY_ACCEPTED,
    BrokerChildTerminalObservation,
    ChildBrokerObservation,
    CloseReservation,
    NestedBrokerObservation,
    record_broker_child_terminal_observation,
    record_child_broker_observation,
    record_close_reservation,
    record_nested_broker_observation,
    record_verified_close_intent,
    recover_close_capacity,
    release_close_reservation,
    require_close_capacity_reconciled,
)
from swingtrade.execution_ledger_paper_economics import (
    FillPriceObservation,
    record_fill_price_observation,
    recover_terminal_economics,
)
from swingtrade.lane4a.install import apply_canonical_revisions, upgrade_from_revision_0004
from tests.unit.test_execution_ledger_paper import ACCOUNT, BINDING, paper
from tests.unit.test_paper_close_capacity_economics import _request

GRANT = "SWINGTRADE_CLOSE_CAPACITY_DISPOSABLE_GRANT"
URL_ENV = "SWINGTRADE_CLOSE_CAPACITY_DISPOSABLE_URL"
NOT_RUN = (
    "Disposable close-capacity PostgreSQL tests are NOT_RUN until "
    "SWINGTRADE_CLOSE_CAPACITY_DISPOSABLE_GRANT=1 and "
    "SWINGTRADE_CLOSE_CAPACITY_DISPOSABLE_URL are set"
)
RUN = "c" + uuid.uuid4().hex[:10]

pytestmark = pytest.mark.skipif(
    os.getenv(GRANT) != "1" or not os.getenv(URL_ENV),
    reason=NOT_RUN,
)


def _token(prefix: str, serial: int | str) -> str:
    return f"{prefix}_{RUN}_{serial}"


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> Engine:
    monkeypatch.setattr(
        "swingtrade.execution_ledger_paper_close.CLOSE_CAPACITY_POLICY_ACCEPTED",
        True,
    )
    monkeypatch.setattr(
        "swingtrade.execution_ledger_paper_close.CLOSE_CAPACITY_DISPOSABLE_TEST_CONTEXT",
        True,
    )
    monkeypatch.setattr(
        "swingtrade.execution_ledger_paper_close.close_capacity_authenticated_producer",
        lambda: True,
    )
    parsed = make_url(os.environ[URL_ENV])
    if parsed.host != "127.0.0.1" or parsed.port in {5432, 5433}:
        raise RuntimeError("DISPOSABLE_TARGET_REFUSED")
    if parsed.database in {"swingtrade_receipt_dev", "swingtrade_receipt_test"}:
        raise RuntimeError("OPERATIONAL_DATABASE_REFUSED")
    created = create_engine(
        parsed,
        poolclass=NullPool,
        connect_args={"connect_timeout": 5},
    )
    try:
        with created.connect() as connection:
            connection.begin()
            exists = connection.execute(
                text("SELECT to_regclass('public.order_intents')")
            ).scalar()
            if exists is None:
                apply_canonical_revisions(connection)
            connection.commit()
        yield created
    finally:
        created.dispose()


def _admit_filled_parent(
    engine: Engine, serial: int, daily: str, campaign: str
) -> tuple[object, str]:
    intent = paper(
        intent_id=_token("intentp", f"{serial:03d}"),
        decision_id=_token("decisionp", f"{serial:03d}"),
        client_order_id=_token("clientp", f"{serial:03d}"),
        correlation_id=_token("corrp", f"{serial:03d}"),
        campaign_id=campaign,
        account_namespace=_token("account", "0001"),
        daily_risk_id=daily,
        session_id=_token("session", "001"),
        quantity=Decimal("1"),
        campaign_binding=BINDING,
        account_binding=ACCOUNT,
    )
    with engine.connect() as connection:
        connection.begin()
        stored = record_paper_intent(
            connection,
            intent,
            event_id=_token("eventp", f"{serial:03d}"),
            admission_ceiling=3,
            campaign_ceiling=8,
        )
        record_paper_outcome(
            connection,
            intent.intent_id,
            "FILL",
            event_id=_token("eventf", f"{serial:03d}"),
            fill_quantity=Decimal("1"),
            broker_order_id=f"brk{serial:03d}xxxx",
            broker_status="filled",
            observed_at="2026-12-30T16:00:00Z",
        )
        connection.commit()
    return intent, stored.digest


def _child_receipt(
    parent: object,
    digest: str,
    *,
    serial: int,
    broker_order_id: str,
    client_order_id: str,
    status: str = "new",
    fill: str = "0",
    observed_at: str = "2026-12-30T16:01:00Z",
    observation_id: str,
) -> ChildBrokerObservation:
    return ChildBrokerObservation(
        observation_id=observation_id,
        parent_intent_id=parent.intent_id,  # type: ignore[attr-defined]
        parent_digest=digest,
        account_binding=ACCOUNT,
        environment="alpaca_paper",
        symbol="AAPL",
        instrument_id="instrument_equity",
        parent_broker_order_id=f"brk{serial:03d}xxxx",
        broker_order_id=broker_order_id,
        client_order_id=client_order_id,
        side="SELL",
        quantity=Decimal("1"),
        fill_quantity=Decimal(fill),
        broker_status=status,
        observed_at=observed_at,
        provenance="DISPOSABLE_TEST_OBSERVATION",
    )


def test_close_at_daily_and_campaign_capacity(engine: Engine) -> None:
    daily = _token("risk", "day0001")
    campaign = _token("campaign", "day001")
    parents = [
        _admit_filled_parent(engine, serial, daily, campaign) for serial in range(1, 4)
    ]
    parent, digest = parents[0]
    close = paper(
        intent_id=_token("intentc", "001"),
        decision_id=_token("decisionc", "001"),
        client_order_id=_token("clientc", "001"),
        correlation_id=_token("corrc", "001"),
        campaign_id=campaign,
        account_namespace=_token("account", "0001"),
        daily_risk_id=daily,
        session_id=_token("session", "001"),
        side="SELL",
        quantity=Decimal("1"),
        campaign_binding=BINDING,
        account_binding=ACCOUNT,
    )
    with engine.connect() as connection:
        connection.begin()
        stored = record_verified_close_intent(
            connection,
            _request(
                parent,
                digest,
                close,
                parent_broker_order_id="brk001xxxx",
                broker_identity="brk001xxxx",
                filled_quantity=Decimal("1"),
            ),
            event_id=_token("eventc", "001"),
        )
        connection.commit()
    assert stored.inserted is True
    with engine.connect() as connection:
        connection.begin()
        replay = record_verified_close_intent(
            connection,
            _request(
                parent,
                digest,
                close,
                parent_broker_order_id="brk001xxxx",
                broker_identity="brk001xxxx",
                filled_quantity=Decimal("1"),
            ),
            event_id=_token("eventc", "001"),
        )
        view = recover_close_capacity(connection, parent.intent_id, digest)
        connection.commit()
    assert replay.inserted is False
    assert view.new_exposure_daily == 3
    extra = paper(
        intent_id=_token("intentp", "099"),
        decision_id=_token("decisionp", "099"),
        client_order_id=_token("clientp", "099"),
        correlation_id=_token("corrp", "099"),
        campaign_id=campaign,
        account_namespace=_token("account", "0001"),
        daily_risk_id=daily,
        session_id=_token("session", "001"),
        campaign_binding=BINDING,
        account_binding=ACCOUNT,
    )
    with engine.connect() as connection:
        connection.begin()
        with pytest.raises(LedgerConflict):
            record_paper_intent(
                connection,
                extra,
                event_id=_token("eventp", "099"),
                admission_ceiling=3,
                campaign_ceiling=8,
            )
        connection.rollback()


def test_campaign_capacity_close_and_counter_preservation(engine: Engine) -> None:
    campaign_parents = []
    campaign = _token("campaign", "cap008")
    for serial in range(11, 19):
        daily = _token("risk", f"day{serial:04d}")
        campaign_parents.append(_admit_filled_parent(engine, serial, daily, campaign))
    parent, digest = campaign_parents[0]
    close = paper(
        intent_id=_token("intentc", "011"),
        decision_id=_token("decisionc", "011"),
        client_order_id=_token("clientc", "011"),
        correlation_id=_token("corrc", "011"),
        campaign_id=campaign,
        account_namespace=_token("account", "0001"),
        daily_risk_id=_token("risk", "day0011"),
        session_id=_token("session", "002"),
        side="SELL",
        quantity=Decimal("1"),
        campaign_binding=BINDING,
        account_binding=ACCOUNT,
    )
    with engine.connect() as connection:
        connection.begin()
        stored = record_verified_close_intent(
            connection,
            _request(
                parent,
                digest,
                close,
                parent_broker_order_id="brk011xxxx",
                broker_identity="brk011xxxx",
                filled_quantity=Decimal("1"),
            ),
            event_id=_token("eventc", "011"),
        )
        view = recover_close_capacity(connection, parent.intent_id, digest)
        connection.commit()
    assert stored.inserted is True
    assert view.new_exposure_campaign == 8


def test_concurrent_competing_exits_and_flat_position(engine: Engine) -> None:
    daily = _token("risk", "day0200")
    campaign = _token("campaign", "race01")
    parent, digest = _admit_filled_parent(engine, 20, daily, campaign)

    def _attempt(serial: int) -> str:
        close = paper(
            intent_id=_token("intentx", f"{serial:03d}"),
            decision_id=_token("decisionx", f"{serial:03d}"),
            client_order_id=_token("clientx", f"{serial:03d}"),
            correlation_id=_token("corrx", f"{serial:03d}"),
            campaign_id=campaign,
            account_namespace=_token("account", "0001"),
            daily_risk_id=daily,
            session_id=_token("session", "001"),
            side="SELL",
            quantity=Decimal("1"),
            campaign_binding=BINDING,
            account_binding=ACCOUNT,
        )
        try:
            with engine.connect() as connection:
                connection.begin()
                record_verified_close_intent(
                    connection,
                    _request(
                        parent,
                        digest,
                        close,
                        parent_broker_order_id="brk020xxxx",
                        broker_identity="brk020xxxx",
                        filled_quantity=Decimal("1"),
                    ),
                    event_id=_token("eventx", f"{serial:03d}"),
                )
                connection.commit()
            return "ADMITTED"
        except LedgerConflict:
            return "CONFLICT"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(_attempt, (21, 22)))
    assert results.count("ADMITTED") == 1
    assert results.count("CONFLICT") == 1


def test_oco_partial_cancel_economics_restart_and_live(engine: Engine) -> None:
    daily = _token("risk", "day0300")
    campaign = _token("campaign", "oco001")
    parent, digest = _admit_filled_parent(engine, 30, daily, campaign)
    with engine.connect() as connection:
        connection.begin()
        record_child_broker_observation(
            connection,
            _child_receipt(
                parent,
                digest,
                serial=30,
                broker_order_id="brkstop030",
                client_order_id=_token("client", "stop30"),
                observation_id=_token("observe", "stp030"),
            ),
        )
        record_child_broker_observation(
            connection,
            _child_receipt(
                parent,
                digest,
                serial=30,
                broker_order_id="brktgt0030",
                client_order_id=_token("client", "tgt030"),
                observation_id=_token("observe", "tgt030"),
            ),
        )
        record_nested_broker_observation(
            connection,
            NestedBrokerObservation(
                observation_id=_token("observe", "oco001"),
                parent_intent_id=parent.intent_id,
                parent_digest=digest,
                account_binding=ACCOUNT,
                environment="alpaca_paper",
                symbol="AAPL",
                instrument_id="instrument_equity",
                parent_side="BUY",
                child_side="SELL",
                quantity=Decimal("1"),
                parent_broker_order_id="brk030xxxx",
                parent_broker_status="filled",
                parent_observed_at="2026-12-30T16:00:00Z",
                order_class="oco",
                coverage_group="brk030xxxx",
                child_broker_order_ids=("brkstop030", "brktgt0030"),
                child_client_order_ids=(_token("client", "stop30"), _token("client", "tgt030")),
                observed_at="2026-12-30T16:02:00Z",
                provenance="DISPOSABLE_TEST_OBSERVATION",
            ),
        )
        record_close_reservation(
            connection,
            CloseReservation(
                reservation_id=_token("reserve", "stop01"),
                parent_intent_id=parent.intent_id,
                quantity=Decimal("1"),
                coverage_group="brk030xxxx",
                coverage_verified=True,
                broker_order_id="brkstop030",
                account_binding=ACCOUNT,
            ),
        )
        record_close_reservation(
            connection,
            CloseReservation(
                reservation_id=_token("reserve", "tgt001"),
                parent_intent_id=parent.intent_id,
                quantity=Decimal("1"),
                coverage_group="brk030xxxx",
                coverage_verified=True,
                broker_order_id="brktgt0030",
                account_binding=ACCOUNT,
            ),
        )
        view = recover_close_capacity(connection, parent.intent_id, digest)
        record_fill_price_observation(
            connection,
            FillPriceObservation(
                intent_id=parent.intent_id,
                digest=digest,
                broker_order_id="brk030xxxx",
                client_order_id=parent.client_order_id,
                role="ENTRY",
                side="BUY",
                quantity=Decimal("1"),
                order_type="limit",
                cumulative_fill_quantity=Decimal("1"),
                filled_avg_price=Decimal("10"),
                observed_at="2026-12-30T16:00:00Z",
                broker_status="filled",
                account_binding=ACCOUNT,
            ),
        )
        connection.commit()
    assert view.reserved_quantity == "1"
    close = paper(
        intent_id=_token("intentc", "030"),
        decision_id=_token("decisionc", "030"),
        client_order_id=_token("clientc", "030"),
        correlation_id=_token("corrc", "030"),
        campaign_id=campaign,
        account_namespace=_token("account", "0001"),
        daily_risk_id=daily,
        session_id=_token("session", "001"),
        side="SELL",
        quantity=Decimal("1"),
        limit_price=None,
        order_type="market",
        campaign_binding=BINDING,
        account_binding=ACCOUNT,
    )
    with engine.connect() as connection:
        connection.begin()
        with pytest.raises(LedgerConflict):
            record_verified_close_intent(
                connection,
                _request(
                    parent,
                    digest,
                    close,
                    parent_broker_order_id="brk030xxxx",
                    broker_identity="brk030xxxx",
                    filled_quantity=Decimal("1"),
                    reserved_close_quantity=Decimal("1"),
                    outstanding_broker_child_ids=("brkstop030", "brktgt0030"),
                ),
                event_id=_token("eventc", "030"),
            )
        connection.rollback()
    close_parent, close_digest = _admit_filled_parent(engine, 31, daily, campaign)
    with engine.connect() as connection:
        connection.begin()
        admitted = record_verified_close_intent(
            connection,
            _request(
                close_parent,
                close_digest,
                close,
                parent_broker_order_id="brk031xxxx",
                broker_identity="brk031xxxx",
                filled_quantity=Decimal("1"),
            ),
            event_id=_token("eventc", "030"),
        )
        record_fill_price_observation(
            connection,
            FillPriceObservation(
                intent_id=close.intent_id,
                digest=admitted.digest,
                broker_order_id="brkcls0030",
                client_order_id=close.client_order_id,
                role="EXIT",
                side="SELL",
                quantity=Decimal("1"),
                order_type="market",
                cumulative_fill_quantity=Decimal("0.4"),
                filled_avg_price=Decimal("10.5"),
                observed_at="2026-12-30T16:10:00Z",
                broker_status="partially_filled",
                account_binding=ACCOUNT,
            ),
        )
        record_fill_price_observation(
            connection,
            FillPriceObservation(
                intent_id=close.intent_id,
                digest=admitted.digest,
                broker_order_id="brkcls0030",
                client_order_id=close.client_order_id,
                role="EXIT",
                side="SELL",
                quantity=Decimal("1"),
                order_type="market",
                cumulative_fill_quantity=Decimal("0.4"),
                filled_avg_price=Decimal("10.5"),
                observed_at="2026-12-30T16:11:00Z",
                broker_status="canceled",
                account_binding=ACCOUNT,
            ),
        )
        connection.commit()
    with engine.connect() as connection:
        connection.begin()
        recovered = recover_terminal_economics(connection, close.intent_id, admitted.digest)
        connection.commit()
    assert recovered.cumulative_fill_quantity == "0.4"
    assert recovered.broker_status == "canceled"
    live = paper(
        intent_id=_token("intentc", "live"),
        decision_id=_token("decisionc", "live"),
        client_order_id=_token("clientc", "live"),
        correlation_id=_token("corrc", "live"),
        campaign_id=campaign,
        account_namespace=_token("account", "0001"),
        daily_risk_id=daily,
        session_id=_token("session", "001"),
        side="SELL",
        environment="LIVE",
        quantity=Decimal("1"),
        campaign_binding=BINDING,
        account_binding=ACCOUNT,
    )
    with engine.connect() as connection:
        connection.begin()
        with pytest.raises(LedgerRejected):
            record_verified_close_intent(
                connection,
                _request(parent, digest, live, filled_quantity=Decimal("1")),
                event_id=_token("eventc", "live"),
            )
        connection.rollback()


def test_unverified_close_and_duplicate_or_conflicting_fills(engine: Engine) -> None:
    daily = _token("risk", "day0400")
    campaign = _token("campaign", "econ01")
    parent, digest = _admit_filled_parent(engine, 40, daily, campaign)
    close = paper(
        intent_id=_token("intentc", "040"),
        decision_id=_token("decisionc", "040"),
        client_order_id=_token("clientc", "040"),
        correlation_id=_token("corrc", "040"),
        campaign_id=campaign,
        account_namespace=_token("account", "0001"),
        daily_risk_id=daily,
        session_id=_token("session", "001"),
        side="SELL",
        quantity=Decimal("1"),
        campaign_binding=BINDING,
        account_binding=ACCOUNT,
    )
    with engine.connect() as connection:
        connection.begin()
        with pytest.raises(LedgerRejected):
            record_verified_close_intent(
                connection,
                _request(
                    parent,
                    digest,
                    close,
                    parent_broker_order_id="brk040xxxx",
                    broker_identity="brk040xxxx",
                    filled_quantity=Decimal("1"),
                    source_authorization="SELL",
                ),
                event_id=_token("eventc", "040"),
            )
        connection.rollback()
        connection.begin()
        admitted = record_verified_close_intent(
            connection,
            _request(
                parent,
                digest,
                close,
                parent_broker_order_id="brk040xxxx",
                broker_identity="brk040xxxx",
                filled_quantity=Decimal("1"),
            ),
            event_id=_token("eventc", "040"),
        )
        observation = FillPriceObservation(
            intent_id=close.intent_id,
            digest=admitted.digest,
            broker_order_id="brkcls0040",
            client_order_id=close.client_order_id,
            role="EXIT",
            side="SELL",
            quantity=Decimal("1"),
            order_type="limit",
            cumulative_fill_quantity=Decimal("1"),
            filled_avg_price=Decimal("11"),
            observed_at="2026-12-30T16:20:00Z",
            broker_status="filled",
            account_binding=ACCOUNT,
        )
        first = record_fill_price_observation(connection, observation)
        replay = record_fill_price_observation(connection, observation)
        connection.commit()
    assert first.inserted is True
    assert replay.replay is True
    conflict = FillPriceObservation(
        intent_id=close.intent_id,
        digest=admitted.digest,
        broker_order_id="brkcls0040",
        client_order_id=close.client_order_id,
        role="EXIT",
        side="SELL",
        quantity=Decimal("1"),
        order_type="limit",
        cumulative_fill_quantity=Decimal("1"),
        filled_avg_price=Decimal("12"),
        observed_at="2026-12-30T16:20:00Z",
        broker_status="filled",
        account_binding=ACCOUNT,
    )
    with engine.connect() as connection:
        connection.begin()
        with pytest.raises(LedgerConflict):
            record_fill_price_observation(connection, conflict)
        recovered = recover_terminal_economics(connection, close.intent_id, admitted.digest)
        connection.commit()
    assert recovered.conflict is True


def test_parent_proof_flat_rollback_pnl_and_policy_default(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    daily = _token("risk", "day0500")
    campaign = _token("campaign", "proof1")
    parent, digest = _admit_filled_parent(engine, 50, daily, campaign)
    close = paper(
        intent_id=_token("intentc", "050"),
        decision_id=_token("decisionc", "050"),
        client_order_id=_token("clientc", "050"),
        correlation_id=_token("corrc", "050"),
        campaign_id=campaign,
        account_namespace=_token("account", "0001"),
        daily_risk_id=daily,
        session_id=_token("session", "001"),
        side="SELL",
        quantity=Decimal("1"),
        campaign_binding=BINDING,
        account_binding=ACCOUNT,
    )
    with engine.connect() as connection:
        connection.begin()
        with pytest.raises(LedgerConflict):
            record_verified_close_intent(
                connection,
                _request(
                    parent,
                    digest,
                    close,
                    parent_intent_id=_token("intentp", "999"),
                    parent_broker_order_id="brk050xxxx",
                    broker_identity="brk050xxxx",
                    filled_quantity=Decimal("1"),
                ),
                event_id=_token("eventc", "050"),
            )
        connection.rollback()
        connection.begin()
        with pytest.raises(LedgerConflict):
            record_verified_close_intent(
                connection,
                _request(
                    parent,
                    digest,
                    paper(
                        intent_id=_token("intentc", "051"),
                        decision_id=_token("decisionc", "051"),
                        client_order_id=_token("clientc", "051"),
                        correlation_id=_token("corrc", "051"),
                        campaign_id=campaign,
                        account_namespace=_token("account", "0001"),
                        daily_risk_id=daily,
                        session_id=_token("session", "001"),
                        side="SELL",
                        quantity=Decimal("2"),
                        campaign_binding=BINDING,
                        account_binding=ACCOUNT,
                    ),
                    parent_broker_order_id="brk050xxxx",
                    broker_identity="brk050xxxx",
                    filled_quantity=Decimal("1"),
                ),
                event_id=_token("eventc", "051"),
            )
        connection.rollback()
        connection.begin()
        admitted = record_verified_close_intent(
            connection,
            _request(
                parent,
                digest,
                close,
                parent_broker_order_id="brk050xxxx",
                broker_identity="brk050xxxx",
                filled_quantity=Decimal("1"),
            ),
            event_id=_token("eventc", "050"),
        )
        connection.rollback()
        connection.begin()
        replay = record_verified_close_intent(
            connection,
            _request(
                parent,
                digest,
                close,
                parent_broker_order_id="brk050xxxx",
                broker_identity="brk050xxxx",
                filled_quantity=Decimal("1"),
            ),
            event_id=_token("eventc", "050"),
        )
        connection.commit()
    assert admitted.authorizes_submission is False
    assert replay.inserted is True
    with engine.connect() as connection:
        connection.begin()
        record_paper_outcome(
            connection,
            close.intent_id,
            "FILL",
            event_id=_token("eventcf", "050"),
            fill_quantity=Decimal("1"),
            broker_order_id="brkcls0050",
            broker_status="filled",
            observed_at="2026-12-30T16:30:00Z",
        )
        record_fill_price_observation(
            connection,
            FillPriceObservation(
                intent_id=parent.intent_id,
                digest=digest,
                broker_order_id="brk050xxxx",
                client_order_id=parent.client_order_id,
                role="ENTRY",
                side="BUY",
                quantity=Decimal("1"),
                order_type="limit",
                cumulative_fill_quantity=Decimal("1"),
                filled_avg_price=Decimal("10"),
                observed_at="2026-12-30T16:00:00Z",
                broker_status="filled",
                account_binding=ACCOUNT,
            ),
        )
        priced = record_fill_price_observation(
            connection,
            FillPriceObservation(
                intent_id=close.intent_id,
                digest=admitted.digest,
                broker_order_id="brkcls0050",
                client_order_id=close.client_order_id,
                role="EXIT",
                side="SELL",
                quantity=Decimal("1"),
                order_type="limit",
                cumulative_fill_quantity=Decimal("1"),
                filled_avg_price=Decimal("12"),
                observed_at="2026-12-30T16:30:00Z",
                broker_status="filled",
                account_binding=ACCOUNT,
            ),
        )
        view = recover_close_capacity(connection, parent.intent_id, digest)
        connection.commit()
    assert priced.realized_pnl == "2"
    assert priced.authorizes_submission is False
    with engine.connect() as connection:
        connection.begin()
        with pytest.raises(LedgerConflict):
            record_verified_close_intent(
                connection,
                _request(
                    parent,
                    digest,
                    paper(
                        intent_id=_token("intentc", "052"),
                        decision_id=_token("decisionc", "052"),
                        client_order_id=_token("clientc", "052"),
                        correlation_id=_token("corrc", "052"),
                        campaign_id=campaign,
                        account_namespace=_token("account", "0001"),
                        daily_risk_id=daily,
                        session_id=_token("session", "001"),
                        side="SELL",
                        quantity=Decimal("1"),
                        campaign_binding=BINDING,
                        account_binding=ACCOUNT,
                    ),
                    parent_broker_order_id="brk050xxxx",
                    broker_identity="brk050xxxx",
                    filled_quantity=Decimal("1"),
                    open_position_quantity=Decimal("0"),
                ),
                event_id=_token("eventc", "052"),
            )
        connection.rollback()
    monkeypatch.setattr(
        "swingtrade.execution_ledger_paper_close.CLOSE_CAPACITY_POLICY_ACCEPTED",
        False,
    )
    assert CLOSE_CAPACITY_POLICY_ACCEPTED is False
    with engine.connect() as connection:
        connection.begin()
        with pytest.raises(LedgerRejected):
            record_verified_close_intent(
                connection,
                _request(
                    parent,
                    digest,
                    close,
                    parent_broker_order_id="brk050xxxx",
                    broker_identity="brk050xxxx",
                    filled_quantity=Decimal("1"),
                ),
                event_id=_token("eventc", "053"),
            )
        connection.rollback()
    assert view.remaining_close_quantity == "0"


def test_concurrent_reservations_release_and_missing_cost(engine: Engine) -> None:
    daily = _token("risk", "day0600")
    campaign = _token("campaign", "rsrv01")
    parent, digest = _admit_filled_parent(engine, 60, daily, campaign)

    def _reserve(serial: int) -> str:
        reservation = CloseReservation(
            reservation_id=_token("reserve", f"{serial:03d}"),
            parent_intent_id=parent.intent_id,
            quantity=Decimal("1"),
            coverage_group="",
            coverage_verified=False,
            broker_order_id=f"brkrsv{serial:03d}",
            account_binding=ACCOUNT,
        )
        try:
            with engine.connect() as connection:
                connection.begin()
                record_close_reservation(connection, reservation)
                connection.commit()
            return "RESERVED"
        except LedgerConflict:
            return "CONFLICT"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(_reserve, (61, 62)))
    assert results.count("RESERVED") == 1
    winner = 61 if results[0] == "RESERVED" else 62
    reservation = CloseReservation(
        reservation_id=_token("reserve", f"{winner:03d}"),
        parent_intent_id=parent.intent_id,
        quantity=Decimal("1"),
        coverage_group="",
        coverage_verified=False,
        broker_order_id=f"brkrsv{winner:03d}",
        account_binding=ACCOUNT,
    )
    with engine.connect() as connection:
        connection.begin()
        with pytest.raises(LedgerRejected):
            release_close_reservation(
                connection,
                reservation,
                broker_status="pending_cancel",
                observation_id=_token("observe", "req001"),
            )
        connection.rollback()
        connection.begin()
        with pytest.raises(LedgerConflict):
            release_close_reservation(
                connection,
                reservation,
                broker_status="canceled",
                observation_id=_token("observe", "term01"),
            )
        connection.rollback()
        connection.begin()
        record_child_broker_observation(
            connection,
            _child_receipt(
                parent,
                digest,
                serial=60,
                broker_order_id=reservation.broker_order_id,
                client_order_id=_token("client", f"rsv{winner:03d}"),
                status="canceled",
                observed_at="2026-12-30T16:39:00Z",
                observation_id=_token("observe", "chd060"),
            ),
        )
        record_broker_child_terminal_observation(
            connection,
            BrokerChildTerminalObservation(
                observation_id=_token("observe", "term01"),
                parent_intent_id=parent.intent_id,
                parent_digest=digest,
                reservation_id=reservation.reservation_id,
                broker_order_id=reservation.broker_order_id,
                parent_broker_order_id="brk060xxxx",
                broker_status="canceled",
                observed_at="2026-12-30T16:40:00Z",
                account_binding=ACCOUNT,
                environment="alpaca_paper",
                symbol="AAPL",
                instrument_id="instrument_equity",
                side="SELL",
                quantity=Decimal("1"),
                provenance="DISPOSABLE_TEST_OBSERVATION",
            ),
        )
        release_close_reservation(
            connection,
            reservation,
            broker_status="canceled",
            observation_id=_token("observe", "term01"),
        )
        view = recover_close_capacity(connection, parent.intent_id, digest)
        recovered = recover_terminal_economics(connection, parent.intent_id, digest)
        connection.commit()
    assert view.reserved_quantity == "0"
    assert recovered.realized_pnl == ""
    assert recovered.filled_avg_price == ""


def test_forged_coverage_and_exhausted_capacity_close(engine: Engine) -> None:
    campaign = _token("campaign", "both01")
    parents = []
    for serial in range(71, 79):
        daily = _token("risk", "day0700") if serial <= 73 else _token("risk", f"day{serial:04d}")
        parents.append(_admit_filled_parent(engine, serial, daily, campaign))
    parent, digest = parents[0]
    with engine.connect() as connection:
        connection.begin()
        with pytest.raises(LedgerConflict):
            record_close_reservation(
                connection,
                CloseReservation(
                    reservation_id=_token("reserve", "forg01"),
                    parent_intent_id=parent.intent_id,
                    quantity=Decimal("1"),
                    coverage_group=_token("ocogrp", "forged"),
                    coverage_verified=True,
                    broker_order_id="brkforged1",
                    account_binding=ACCOUNT,
                ),
            )
        connection.rollback()
        connection.begin()
        stored = record_verified_close_intent(
            connection,
            _request(
                parent,
                digest,
                paper(
                    intent_id=_token("intentc", "071"),
                    decision_id=_token("decisionc", "071"),
                    client_order_id=_token("clientc", "071"),
                    correlation_id=_token("corrc", "071"),
                    campaign_id=campaign,
                    account_namespace=_token("account", "0001"),
                    daily_risk_id=_token("risk", "day0700"),
                    session_id=_token("session", "001"),
                    side="SELL",
                    quantity=Decimal("1"),
                    campaign_binding=BINDING,
                    account_binding=ACCOUNT,
                ),
                parent_broker_order_id="brk071xxxx",
                broker_identity="brk071xxxx",
                filled_quantity=Decimal("1"),
            ),
            event_id=_token("eventc", "071"),
        )
        view = recover_close_capacity(connection, parent.intent_id, digest)
        connection.commit()
    assert stored.inserted is True
    assert stored.authorizes_submission is False
    assert view.new_exposure_campaign == 8
    extra = paper(
        intent_id=_token("intentp", "079"),
        decision_id=_token("decisionp", "079"),
        client_order_id=_token("clientp", "079"),
        correlation_id=_token("corrp", "079"),
        campaign_id=campaign,
        account_namespace=_token("account", "0001"),
        daily_risk_id=_token("risk", "day0700"),
        session_id=_token("session", "001"),
        side="SELL",
        campaign_binding=BINDING,
        account_binding=ACCOUNT,
    )
    with engine.connect() as connection:
        connection.begin()
        with pytest.raises(LedgerConflict):
            record_paper_intent(
                connection,
                extra,
                event_id=_token("eventp", "079"),
                admission_ceiling=3,
                campaign_ceiling=8,
            )
        connection.rollback()


def test_forged_provenance_cannot_group_or_release(engine: Engine) -> None:
    daily = _token("risk", "day0800")
    campaign = _token("campaign", "forg02")
    parent, digest = _admit_filled_parent(engine, 80, daily, campaign)
    with engine.connect() as connection:
        connection.begin()
        with pytest.raises(LedgerConflict):
            record_nested_broker_observation(
                connection,
                NestedBrokerObservation(
                    observation_id=_token("observe", "forg80"),
                    parent_intent_id=parent.intent_id,
                    parent_digest=digest,
                    account_binding=ACCOUNT,
                    environment="alpaca_paper",
                    symbol="AAPL",
                    instrument_id="instrument_equity",
                    parent_side="BUY",
                    child_side="SELL",
                    quantity=Decimal("1"),
                    parent_broker_order_id="brk080xxxx",
                    parent_broker_status="filled",
                    parent_observed_at="2026-12-30T16:00:00Z",
                    order_class="oco",
                    coverage_group="brk080xxxx",
                    child_broker_order_ids=("brkfake080a", "brkfake080b"),
                    child_client_order_ids=(
                        _token("client", "fk80a"),
                        _token("client", "fk80b"),
                    ),
                    observed_at="2026-12-30T16:02:00Z",
                    provenance="BROKER_OBSERVATION",
                ),
            )
        connection.rollback()
        connection.begin()
        reservation = CloseReservation(
            reservation_id=_token("reserve", "forg80"),
            parent_intent_id=parent.intent_id,
            quantity=Decimal("1"),
            coverage_group="",
            coverage_verified=False,
            broker_order_id="brkfake080a",
            account_binding=ACCOUNT,
        )
        record_close_reservation(connection, reservation)
        with pytest.raises(LedgerConflict):
            record_broker_child_terminal_observation(
                connection,
                BrokerChildTerminalObservation(
                    observation_id=_token("observe", "ft80"),
                    parent_intent_id=parent.intent_id,
                    parent_digest=digest,
                    reservation_id=reservation.reservation_id,
                    broker_order_id=reservation.broker_order_id,
                    parent_broker_order_id="brk080xxxx",
                    broker_status="canceled",
                    observed_at="2026-12-30T16:40:00Z",
                    account_binding=ACCOUNT,
                    environment="alpaca_paper",
                    symbol="AAPL",
                    instrument_id="instrument_equity",
                    side="SELL",
                    quantity=Decimal("1"),
                    provenance="BROKER_OBSERVATION",
                ),
            )
        with pytest.raises(LedgerConflict):
            release_close_reservation(
                connection,
                reservation,
                broker_status="canceled",
                observation_id=_token("observe", "ft80"),
            )
        view = recover_close_capacity(connection, parent.intent_id, digest)
        connection.commit()
    assert view.reserved_quantity == "1"


def test_restart_reconstructs_reservations_and_counters(engine: Engine) -> None:
    daily = _token("risk", "day0900")
    campaign = _token("campaign", "rst001")
    parent, digest = _admit_filled_parent(engine, 90, daily, campaign)
    reservation = CloseReservation(
        reservation_id=_token("reserve", "rst090"),
        parent_intent_id=parent.intent_id,
        quantity=Decimal("1"),
        coverage_group="",
        coverage_verified=False,
        broker_order_id="brkrst090",
        account_binding=ACCOUNT,
    )
    with engine.connect() as connection:
        connection.begin()
        record_close_reservation(connection, reservation)
        connection.commit()
    with engine.connect() as connection:
        connection.begin()
        view = recover_close_capacity(connection, parent.intent_id, digest)
        connection.commit()
    assert view.reserved_quantity == "1"
    assert view.new_exposure_daily == 1
    assert view.authorizes_submission is False


def test_populated_revision_0004_upgrade_preserves_canonical_rows() -> None:
    raw = os.getenv("LANE4A_DISPOSABLE_POSTGRES_URL", "")
    if raw == "":
        pytest.skip("Lane 4A disposable PostgreSQL URL is unset; upgrade path is NOT_RUN")
    parsed = make_url(raw)
    if parsed.host != "127.0.0.1" or parsed.port in {5432, 5433, 55433}:
        raise RuntimeError("DISPOSABLE_TARGET_REFUSED")
    if parsed.database in {"swingtrade_receipt_dev", "swingtrade_receipt_test", "postgres"}:
        raise RuntimeError("OPERATIONAL_DATABASE_REFUSED")
    created = create_engine(
        parsed,
        poolclass=NullPool,
        connect_args={"connect_timeout": 5},
    )
    try:
        with created.connect() as connection:
            connection.begin()
            connection.execute(text("DROP SCHEMA public CASCADE"))
            connection.execute(text("CREATE SCHEMA public"))
            apply_canonical_revisions(connection)
            connection.execute(
                text(
                    "INSERT INTO order_intents ("
                    "idempotency_key, intent_id, input_digest, canonical_intent) "
                    "VALUES ('key_keep_0001', 'intent_keep_0001', :digest, CAST(:doc AS JSON))"
                ),
                {"digest": "bb" * 32, "doc": json.dumps({"kept": True})},
            )
            before = connection.execute(text("SELECT count(*) FROM order_intents")).scalar_one()
            upgrade_from_revision_0004(connection)
            after = connection.execute(text("SELECT count(*) FROM order_intents")).scalar_one()
            kept = connection.execute(
                text("SELECT intent_id FROM order_intents WHERE intent_id = 'intent_keep_0001'")
            ).scalar_one()
            version = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()
            lane4a = connection.execute(
                text("SELECT to_regclass('public.lane4a_fill_events')")
            ).scalar()
            connection.commit()
        assert before == 1
        assert after == before
        assert kept == "intent_keep_0001"
        assert version == "0004_instruction_receipts"
        assert lane4a == "lane4a_fill_events"
    finally:
        created.dispose()


def test_fabricated_operational_child_receipts_are_rejected(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "swingtrade.execution_ledger_paper_close.CLOSE_CAPACITY_DISPOSABLE_TEST_CONTEXT",
        False,
    )
    monkeypatch.setattr(
        "swingtrade.execution_ledger_paper_close.close_capacity_authenticated_producer",
        lambda: False,
    )
    daily = _token("risk", "day1100")
    campaign = _token("campaign", "fab01")
    parent, digest = _admit_filled_parent(engine, 110, daily, campaign)
    child = ChildBrokerObservation(
        observation_id=_token("observe", "fab110a"),
        parent_intent_id=parent.intent_id,
        parent_digest=digest,
        account_binding=ACCOUNT,
        environment="alpaca_paper",
        symbol="AAPL",
        instrument_id="instrument_equity",
        parent_broker_order_id="brk110xxxx",
        broker_order_id="brkfake110a",
        client_order_id=_token("client", "fab110a"),
        side="SELL",
        quantity=Decimal("1"),
        fill_quantity=Decimal("0"),
        broker_status="new",
        observed_at="2026-12-30T16:01:00Z",
        provenance="BROKER_OBSERVATION",
    )
    with engine.connect() as connection:
        connection.begin()
        with pytest.raises(LedgerRejected):
            record_child_broker_observation(connection, child)
        connection.rollback()
        connection.begin()
        stored = recover_close_capacity(connection, parent.intent_id, digest)
        connection.rollback()
    assert stored.reserved_quantity == "0"
    with engine.connect() as connection:
        connection.begin()
        nested = NestedBrokerObservation(
            observation_id=_token("observe", "fab110n"),
            parent_intent_id=parent.intent_id,
            parent_digest=digest,
            account_binding=ACCOUNT,
            environment="alpaca_paper",
            symbol="AAPL",
            instrument_id="instrument_equity",
            parent_side="BUY",
            child_side="SELL",
            quantity=Decimal("1"),
            parent_broker_order_id="brk110xxxx",
            parent_broker_status="filled",
            parent_observed_at="2026-12-30T16:00:00Z",
            order_class="oco",
            coverage_group="brk110xxxx",
            child_broker_order_ids=("brkfake110a", "brkfake110b"),
            child_client_order_ids=(_token("client", "fab110a"), _token("client", "fab110b")),
            observed_at="2026-12-30T16:02:00Z",
            provenance="BROKER_OBSERVATION",
        )
        with pytest.raises(LedgerRejected):
            record_nested_broker_observation(connection, nested)
        connection.rollback()


def test_late_fill_freeze_survives_outer_rollback(engine: Engine) -> None:
    daily = _token("risk", "day1200")
    campaign = _token("campaign", "frz12")
    parent, digest = _admit_filled_parent(engine, 120, daily, campaign)
    canceled = ChildBrokerObservation(
        observation_id=_token("observe", "can120"),
        parent_intent_id=parent.intent_id,
        parent_digest=digest,
        account_binding=ACCOUNT,
        environment="alpaca_paper",
        symbol="AAPL",
        instrument_id="instrument_equity",
        parent_broker_order_id="brk120xxxx",
        broker_order_id="brkchd120",
        client_order_id=_token("client", "chd120"),
        side="SELL",
        quantity=Decimal("1"),
        fill_quantity=Decimal("0"),
        broker_status="canceled",
        observed_at="2026-12-30T16:03:00Z",
        provenance="DISPOSABLE_TEST_OBSERVATION",
    )
    late = ChildBrokerObservation(
        observation_id=_token("observe", "late120"),
        parent_intent_id=parent.intent_id,
        parent_digest=digest,
        account_binding=ACCOUNT,
        environment="alpaca_paper",
        symbol="AAPL",
        instrument_id="instrument_equity",
        parent_broker_order_id="brk120xxxx",
        broker_order_id="brkchd120",
        client_order_id=_token("client", "chd120"),
        side="SELL",
        quantity=Decimal("1"),
        fill_quantity=Decimal("1"),
        broker_status="filled",
        observed_at="2026-12-30T16:06:00Z",
        provenance="DISPOSABLE_TEST_OBSERVATION",
    )
    with engine.connect() as connection:
        connection.begin()
        record_child_broker_observation(connection, canceled)
        connection.commit()
    with engine.connect() as connection:
        transaction = connection.begin()
        with pytest.raises(LedgerConflict):
            record_child_broker_observation(connection, late)
        transaction.rollback()
    try:
        with engine.begin() as connection:
            record_child_broker_observation(connection, late)
    except LedgerConflict:
        pass
    with engine.connect() as connection:
        connection.begin()
        freeze = connection.execute(
            text(
                "SELECT COUNT(*) FROM idempotency_records "
                "WHERE key LIKE :prefix"
            ),
            {"prefix": f"v1:paper_cfrz:{parent.intent_id}:%"},
        ).scalar()
        late_rows = connection.execute(
            text(
                "SELECT COUNT(*) FROM idempotency_records "
                "WHERE canonical_result->>'observation_id' = :observation_id"
            ),
            {"observation_id": late.observation_id},
        ).scalar()
        with pytest.raises(LedgerConflict):
            record_verified_close_intent(
                connection,
                _request(
                    parent,
                    digest,
                    paper(
                        intent_id=_token("intentc", "120"),
                        decision_id=_token("decisionc", "120"),
                        client_order_id=_token("clientc", "120"),
                        correlation_id=_token("corrc", "120"),
                        campaign_id=campaign,
                        account_namespace=_token("account", "0001"),
                        daily_risk_id=daily,
                        session_id=_token("session", "001"),
                        side="SELL",
                        quantity=Decimal("1"),
                        campaign_binding=BINDING,
                        account_binding=ACCOUNT,
                        limit_price=None,
                        order_type="market",
                    ),
                    parent_broker_order_id="brk120xxxx",
                    broker_identity="brk120xxxx",
                    filled_quantity=Decimal("1"),
                ),
                event_id=_token("eventc", "120"),
            )
        connection.rollback()
    assert freeze == 1
    assert late_rows == 1


def test_late_fill_freeze_survives_fresh_process(engine: Engine) -> None:
    import subprocess
    import sys

    daily = _token("risk", "day1300")
    campaign = _token("campaign", "frz13")
    parent, digest = _admit_filled_parent(engine, 130, daily, campaign)
    canceled = ChildBrokerObservation(
        observation_id=_token("observe", "can130"),
        parent_intent_id=parent.intent_id,
        parent_digest=digest,
        account_binding=ACCOUNT,
        environment="alpaca_paper",
        symbol="AAPL",
        instrument_id="instrument_equity",
        parent_broker_order_id="brk130xxxx",
        broker_order_id="brkchd130",
        client_order_id=_token("client", "chd130"),
        side="SELL",
        quantity=Decimal("1"),
        fill_quantity=Decimal("0"),
        broker_status="canceled",
        observed_at="2026-12-30T16:03:00Z",
        provenance="DISPOSABLE_TEST_OBSERVATION",
    )
    late = ChildBrokerObservation(
        observation_id=_token("observe", "late130"),
        parent_intent_id=parent.intent_id,
        parent_digest=digest,
        account_binding=ACCOUNT,
        environment="alpaca_paper",
        symbol="AAPL",
        instrument_id="instrument_equity",
        parent_broker_order_id="brk130xxxx",
        broker_order_id="brkchd130",
        client_order_id=_token("client", "chd130"),
        side="SELL",
        quantity=Decimal("1"),
        fill_quantity=Decimal("1"),
        broker_status="filled",
        observed_at="2026-12-30T16:06:00Z",
        provenance="DISPOSABLE_TEST_OBSERVATION",
    )
    with engine.connect() as connection:
        connection.begin()
        record_child_broker_observation(connection, canceled)
        connection.commit()
    try:
        with engine.begin() as connection:
            record_child_broker_observation(connection, late)
    except LedgerConflict:
        pass
    script = (
        "import os\n"
        "from sqlalchemy import create_engine, text\n"
        "from sqlalchemy.pool import NullPool\n"
        "engine = create_engine(os.environ['SWINGTRADE_CLOSE_CAPACITY_DISPOSABLE_URL'], "
        "poolclass=NullPool, connect_args={'connect_timeout': 5})\n"
        "with engine.connect() as connection:\n"
        "    connection.begin()\n"
        "    freeze = connection.execute(text("
        f"\"SELECT COUNT(*) FROM idempotency_records WHERE key LIKE "
        f"'v1:paper_cfrz:{parent.intent_id}:%'\")).scalar()\n"
        "    print(freeze)\n"
        "    connection.rollback()\n"
    )
    completed = subprocess.run(
        [sys.executable, "-c", script],
        check=True,
        capture_output=True,
        text=True,
        env=os.environ.copy(),
        timeout=20,
    )
    assert completed.stdout.strip() == "1"


def test_concurrent_close_blocked_after_late_fill_freeze(engine: Engine) -> None:
    import threading

    from swingtrade.execution_ledger_paper import _campaign_lock

    daily = _token("risk", "day1400")
    campaign = _token("campaign", "frz14")
    parent, digest = _admit_filled_parent(engine, 140, daily, campaign)
    canceled = ChildBrokerObservation(
        observation_id=_token("observe", "can140"),
        parent_intent_id=parent.intent_id,
        parent_digest=digest,
        account_binding=ACCOUNT,
        environment="alpaca_paper",
        symbol="AAPL",
        instrument_id="instrument_equity",
        parent_broker_order_id="brk140xxxx",
        broker_order_id="brkchd140",
        client_order_id=_token("client", "chd140"),
        side="SELL",
        quantity=Decimal("1"),
        fill_quantity=Decimal("0"),
        broker_status="canceled",
        observed_at="2026-12-30T16:03:00Z",
        provenance="DISPOSABLE_TEST_OBSERVATION",
    )
    late = ChildBrokerObservation(
        observation_id=_token("observe", "late140"),
        parent_intent_id=parent.intent_id,
        parent_digest=digest,
        account_binding=ACCOUNT,
        environment="alpaca_paper",
        symbol="AAPL",
        instrument_id="instrument_equity",
        parent_broker_order_id="brk140xxxx",
        broker_order_id="brkchd140",
        client_order_id=_token("client", "chd140"),
        side="SELL",
        quantity=Decimal("1"),
        fill_quantity=Decimal("1"),
        broker_status="filled",
        observed_at="2026-12-30T16:06:00Z",
        provenance="DISPOSABLE_TEST_OBSERVATION",
    )
    with engine.connect() as connection:
        connection.begin()
        record_child_broker_observation(connection, canceled)
        connection.commit()
    lock_held = threading.Event()
    proceed = threading.Event()
    result: dict[str, str] = {}

    def reconcile() -> None:
        with engine.connect() as connection:
            transaction = connection.begin()
            _campaign_lock(connection, parent)
            lock_held.set()
            proceed.wait(5)
            try:
                record_child_broker_observation(connection, late)
                result["late"] = "ACCEPTED"
                transaction.commit()
            except LedgerConflict:
                result["late"] = "CONFLICT"
                transaction.rollback()

    def closer() -> None:
        lock_held.wait(5)
        with engine.connect() as connection:
            connection.begin()
            try:
                record_verified_close_intent(
                    connection,
                    _request(
                        parent,
                        digest,
                        paper(
                            intent_id=_token("intentc", "140"),
                            decision_id=_token("decisionc", "140"),
                            client_order_id=_token("clientc", "140"),
                            correlation_id=_token("corrc", "140"),
                            campaign_id=campaign,
                            account_namespace=_token("account", "0001"),
                            daily_risk_id=daily,
                            session_id=_token("session", "001"),
                            side="SELL",
                            quantity=Decimal("1"),
                            campaign_binding=BINDING,
                            account_binding=ACCOUNT,
                            limit_price=None,
                            order_type="market",
                        ),
                        parent_broker_order_id="brk140xxxx",
                        broker_identity="brk140xxxx",
                        filled_quantity=Decimal("1"),
                    ),
                    event_id=_token("eventc", "140"),
                )
                result["close"] = "ACCEPTED"
                connection.commit()
            except (LedgerConflict, LedgerRejected) as exc:
                result["close"] = type(exc).__name__
                connection.rollback()

    worker = threading.Thread(target=reconcile)
    closer_thread = threading.Thread(target=closer)
    worker.start()
    closer_thread.start()
    lock_held.wait(5)
    proceed.set()
    worker.join(10)
    closer_thread.join(10)
    assert result["late"] == "CONFLICT"
    assert result["close"] == "LedgerConflict"


def test_pool_size_one_late_fill_freeze_survives_outer_rollback(engine: Engine) -> None:
    from sqlalchemy.pool import QueuePool

    daily = _token("risk", "day1500")
    campaign = _token("campaign", "frz15")
    parent, digest = _admit_filled_parent(engine, 150, daily, campaign)
    pooled = create_engine(
        engine.url,
        poolclass=QueuePool,
        pool_size=1,
        max_overflow=0,
        pool_timeout=2,
        connect_args={"connect_timeout": 5},
    )
    canceled = ChildBrokerObservation(
        observation_id=_token("observe", "can150"),
        parent_intent_id=parent.intent_id,
        parent_digest=digest,
        account_binding=ACCOUNT,
        environment="alpaca_paper",
        symbol="AAPL",
        instrument_id="instrument_equity",
        parent_broker_order_id="brk150xxxx",
        broker_order_id="brkchd150",
        client_order_id=_token("client", "chd150"),
        side="SELL",
        quantity=Decimal("1"),
        fill_quantity=Decimal("0"),
        broker_status="canceled",
        observed_at="2026-12-30T16:03:00Z",
        provenance="DISPOSABLE_TEST_OBSERVATION",
    )
    late = ChildBrokerObservation(
        observation_id=_token("observe", "late150"),
        parent_intent_id=parent.intent_id,
        parent_digest=digest,
        account_binding=ACCOUNT,
        environment="alpaca_paper",
        symbol="AAPL",
        instrument_id="instrument_equity",
        parent_broker_order_id="brk150xxxx",
        broker_order_id="brkchd150",
        client_order_id=_token("client", "chd150"),
        side="SELL",
        quantity=Decimal("1"),
        fill_quantity=Decimal("1"),
        broker_status="filled",
        observed_at="2026-12-30T16:06:00Z",
        provenance="DISPOSABLE_TEST_OBSERVATION",
    )
    try:
        with pooled.connect() as connection:
            connection.begin()
            record_child_broker_observation(connection, canceled)
            connection.commit()
        started = time.monotonic()
        with pooled.connect() as connection:
            transaction = connection.begin()
            with pytest.raises(LedgerConflict):
                record_child_broker_observation(connection, late)
            transaction.rollback()
        assert time.monotonic() - started < 5
        with pooled.connect() as connection:
            connection.begin()
            freeze = connection.execute(
                text(
                    "SELECT COUNT(*) FROM idempotency_records "
                    "WHERE key LIKE :prefix"
                ),
                {"prefix": f"v1:paper_cfrz:{parent.intent_id}:%"},
            ).scalar()
            connection.rollback()
        assert freeze == 1
    finally:
        pooled.dispose()


def _admit_filled_parent_qty(
    engine: Engine, serial: int, daily: str, campaign: str, quantity: str
) -> tuple[object, str]:
    intent = paper(
        intent_id=_token("intentp", f"{serial:03d}"),
        decision_id=_token("decisionp", f"{serial:03d}"),
        client_order_id=_token("clientp", f"{serial:03d}"),
        correlation_id=_token("corrp", f"{serial:03d}"),
        campaign_id=campaign,
        account_namespace=_token("account", "0001"),
        daily_risk_id=daily,
        session_id=_token("session", "001"),
        quantity=Decimal(quantity),
        campaign_binding=BINDING,
        account_binding=ACCOUNT,
    )
    with engine.connect() as connection:
        connection.begin()
        stored = record_paper_intent(
            connection,
            intent,
            event_id=_token("eventp", f"{serial:03d}"),
            admission_ceiling=3,
            campaign_ceiling=8,
        )
        record_paper_outcome(
            connection,
            intent.intent_id,
            "FILL",
            event_id=_token("eventf", f"{serial:03d}"),
            fill_quantity=Decimal(quantity),
            broker_order_id=f"brk{serial:03d}xxxx",
            broker_status="filled",
            observed_at="2026-12-30T16:00:00Z",
        )
        connection.commit()
    return intent, stored.digest


def test_adjusted_sibling_quantity_after_partial_target(engine: Engine) -> None:
    daily = _token("risk", "day1600")
    campaign = _token("campaign", "sib16")
    parent, digest = _admit_filled_parent_qty(engine, 160, daily, campaign, "2")

    def child(
        oid: str, bid: str, cid: str, qty: str, fill: str, status: str, stamp: str
    ) -> ChildBrokerObservation:
        return ChildBrokerObservation(
            observation_id=_token("observe", oid),
            parent_intent_id=parent.intent_id,  # type: ignore[attr-defined]
            parent_digest=digest,
            account_binding=ACCOUNT,
            environment="alpaca_paper",
            symbol="AAPL",
            instrument_id="instrument_equity",
            parent_broker_order_id="brk160xxxx",
            broker_order_id=bid,
            client_order_id=_token("client", cid),
            side="SELL",
            quantity=Decimal(qty),
            fill_quantity=Decimal(fill),
            broker_status=status,
            observed_at=stamp,
            provenance="DISPOSABLE_TEST_OBSERVATION",
        )

    with engine.connect() as connection:
        connection.begin()
        record_child_broker_observation(
            connection,
            child("t160", "brktgt160", "tgt160", "2", "0", "new", "2026-12-30T16:01:00Z"),
        )
        record_child_broker_observation(
            connection,
            child("s160", "brkstp160", "stp160", "2", "0", "new", "2026-12-30T16:01:00Z"),
        )
        with pytest.raises(LedgerConflict):
            record_child_broker_observation(
                connection,
                child("s159", "brkstp160", "stp160", "1", "0", "new", "2026-12-30T16:01:30Z"),
            )
        record_child_broker_observation(
            connection,
            child(
                "t161",
                "brktgt160",
                "tgt160",
                "2",
                "1",
                "partially_filled",
                "2026-12-30T16:02:00Z",
            ),
        )
        record_child_broker_observation(
            connection,
            child("s161", "brkstp160", "stp160", "1", "0", "new", "2026-12-30T16:02:30Z"),
        )
        record_child_broker_observation(
            connection,
            child("t162", "brktgt160", "tgt160", "2", "2", "filled", "2026-12-30T16:03:00Z"),
        )
        record_child_broker_observation(
            connection,
            child("s162", "brkstp160", "stp160", "1", "0", "canceled", "2026-12-30T16:03:30Z"),
        )
        connection.commit()
    with engine.connect() as connection:
        connection.begin()
        view = recover_close_capacity(
            connection,
            parent.intent_id,  # type: ignore[attr-defined]
            digest,
        )
        connection.rollback()
    assert view.remaining_close_quantity == "0"
    close = paper(
        intent_id=_token("intentc", "160"),
        decision_id=_token("decisionc", "160"),
        client_order_id=_token("clientc", "160"),
        correlation_id=_token("corrc", "160"),
        campaign_id=campaign,
        account_namespace=_token("account", "0001"),
        daily_risk_id=daily,
        session_id=_token("session", "001"),
        side="SELL",
        quantity=Decimal("2"),
        campaign_binding=BINDING,
        account_binding=ACCOUNT,
    )
    with engine.connect() as connection:
        connection.begin()
        with pytest.raises(LedgerConflict):
            record_verified_close_intent(
                connection,
                _request(
                    parent,
                    digest,
                    close,
                    parent_broker_order_id="brk160xxxx",
                    broker_identity="brk160xxxx",
                    filled_quantity=Decimal("2"),
                    open_position_quantity=Decimal("0"),
                ),
                event_id=_token("eventc", "160"),
            )
        connection.rollback()


def _late_pair(
    parent: object, digest: str, serial: int, child_id: str
) -> tuple[ChildBrokerObservation, ChildBrokerObservation]:
    canceled = ChildBrokerObservation(
        observation_id=_token("observe", f"can{serial}"),
        parent_intent_id=parent.intent_id,  # type: ignore[attr-defined]
        parent_digest=digest,
        account_binding=ACCOUNT,
        environment="alpaca_paper",
        symbol="AAPL",
        instrument_id="instrument_equity",
        parent_broker_order_id=f"brk{serial:03d}xxxx",
        broker_order_id=child_id,
        client_order_id=_token("client", f"chd{serial}"),
        side="SELL",
        quantity=Decimal("1"),
        fill_quantity=Decimal("0"),
        broker_status="canceled",
        observed_at="2026-12-30T16:03:00Z",
        provenance="DISPOSABLE_TEST_OBSERVATION",
    )
    late = ChildBrokerObservation(
        observation_id=_token("observe", f"late{serial}"),
        parent_intent_id=parent.intent_id,  # type: ignore[attr-defined]
        parent_digest=digest,
        account_binding=ACCOUNT,
        environment="alpaca_paper",
        symbol="AAPL",
        instrument_id="instrument_equity",
        parent_broker_order_id=f"brk{serial:03d}xxxx",
        broker_order_id=child_id,
        client_order_id=_token("client", f"chd{serial}"),
        side="SELL",
        quantity=Decimal("1"),
        fill_quantity=Decimal("1"),
        broker_status="filled",
        observed_at="2026-12-30T16:06:00Z",
        provenance="DISPOSABLE_TEST_OBSERVATION",
    )
    return canceled, late


def _freeze_count(engine: Engine, parent_intent_id: str) -> int:
    with engine.connect() as connection:
        connection.begin()
        count = connection.execute(
            text("SELECT COUNT(*) FROM idempotency_records WHERE key LIKE :prefix"),
            {"prefix": f"v1:paper_cfrz:{parent_intent_id}:%"},
        ).scalar()
        connection.rollback()
    return int(count or 0)


def test_persist_failure_is_not_durable_freeze_evidence(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    daily = _token("risk", "day1700")
    campaign = _token("campaign", "frz17")
    parent, digest = _admit_filled_parent(engine, 170, daily, campaign)
    canceled, late = _late_pair(parent, digest, 170, "brkchd170")
    with engine.connect() as connection:
        connection.begin()
        record_child_broker_observation(connection, canceled)
        connection.commit()

    def _fail(_engine: object) -> object:
        raise LedgerUnavailable()

    original = __import__(
        "swingtrade.execution_ledger_paper_close", fromlist=["_nullpool_durable_engine"]
    )._nullpool_durable_engine
    monkeypatch.setattr(
        "swingtrade.execution_ledger_paper_close._nullpool_durable_engine",
        _fail,
    )
    with engine.connect() as connection:
        transaction = connection.begin()
        with pytest.raises(LedgerUnavailable):
            record_child_broker_observation(connection, late)
        transaction.rollback()
    assert _freeze_count(engine, parent.intent_id) == 0  # type: ignore[attr-defined]
    with engine.connect() as connection:
        connection.begin()
        view = recover_close_capacity(
            connection,
            parent.intent_id,  # type: ignore[attr-defined]
            digest,
        )
        reconciled = require_close_capacity_reconciled(
            connection,
            parent.intent_id,  # type: ignore[attr-defined]
            digest,
        )
        connection.rollback()
    assert view.remaining_close_quantity == "1"
    assert reconciled.remaining_close_quantity == "1"
    import subprocess
    import sys

    uncertain = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import os\n"
                "from sqlalchemy import create_engine, text\n"
                "from sqlalchemy.pool import NullPool\n"
                "engine = create_engine("
                "os.environ['SWINGTRADE_CLOSE_CAPACITY_DISPOSABLE_URL'], "
                "poolclass=NullPool, connect_args={'connect_timeout': 5})\n"
                "with engine.connect() as connection:\n"
                "    connection.begin()\n"
                "    freeze = connection.execute(text("
                f"\"SELECT COUNT(*) FROM idempotency_records WHERE key LIKE "
                f"'v1:paper_cfrz:{parent.intent_id}:%'\")).scalar()\n"
                "    print(freeze)\n"
                "    connection.rollback()\n"
            ),
        ],
        check=True,
        capture_output=True,
        text=True,
        env=os.environ.copy(),
        timeout=20,
    )
    assert uncertain.stdout.strip() == "0"
    monkeypatch.setattr(
        "swingtrade.execution_ledger_paper_close._nullpool_durable_engine",
        original,
    )
    with engine.connect() as connection:
        transaction = connection.begin()
        with pytest.raises(LedgerConflict):
            record_child_broker_observation(connection, late)
        transaction.rollback()
    assert _freeze_count(engine, parent.intent_id) == 1  # type: ignore[attr-defined]
    import subprocess
    import sys

    script = (
        "import os\n"
        "from sqlalchemy import create_engine, text\n"
        "from sqlalchemy.pool import NullPool\n"
        "engine = create_engine(os.environ['SWINGTRADE_CLOSE_CAPACITY_DISPOSABLE_URL'], "
        "poolclass=NullPool, connect_args={'connect_timeout': 5})\n"
        "with engine.connect() as connection:\n"
        "    connection.begin()\n"
        "    freeze = connection.execute(text("
        f"\"SELECT COUNT(*) FROM idempotency_records WHERE key LIKE "
        f"'v1:paper_cfrz:{parent.intent_id}:%'\")).scalar()\n"
        "    print(freeze)\n"
        "    connection.rollback()\n"
    )
    completed = subprocess.run(
        [sys.executable, "-c", script],
        check=True,
        capture_output=True,
        text=True,
        env=os.environ.copy(),
        timeout=20,
    )
    assert completed.stdout.strip() == "1"


def test_simultaneous_late_fill_and_duplicate_freeze(engine: Engine) -> None:
    import threading

    daily = _token("risk", "day1800")
    campaign = _token("campaign", "frz18")
    parent, digest = _admit_filled_parent(engine, 180, daily, campaign)
    canceled, late = _late_pair(parent, digest, 180, "brkchd180")
    with engine.connect() as connection:
        connection.begin()
        record_child_broker_observation(connection, canceled)
        connection.commit()
    results: list[str] = []

    def observe() -> None:
        with engine.connect() as connection:
            transaction = connection.begin()
            try:
                record_child_broker_observation(connection, late)
                results.append("ACCEPTED")
                transaction.commit()
            except LedgerConflict:
                results.append("CONFLICT")
                transaction.rollback()
            except LedgerUnavailable:
                results.append("UNAVAILABLE")
                transaction.rollback()

    first = threading.Thread(target=observe)
    second = threading.Thread(target=observe)
    first.start()
    second.start()
    first.join(10)
    second.join(10)
    assert results.count("ACCEPTED") == 0
    assert "CONFLICT" in results
    assert _freeze_count(engine, parent.intent_id) == 1  # type: ignore[attr-defined]


def test_independent_connection_failure_before_commit(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    daily = _token("risk", "day1900")
    campaign = _token("campaign", "frz19")
    parent, digest = _admit_filled_parent(engine, 190, daily, campaign)
    canceled, late = _late_pair(parent, digest, 190, "brkchd190")
    with engine.connect() as connection:
        connection.begin()
        record_child_broker_observation(connection, canceled)
        connection.commit()

    def _boom(*_args: object, **_kwargs: object) -> None:
        raise LedgerUnavailable()

    monkeypatch.setattr(
        "swingtrade.execution_ledger_paper_close._write_late_fill_rows",
        _boom,
    )
    with engine.connect() as connection:
        transaction = connection.begin()
        with pytest.raises(LedgerUnavailable):
            record_child_broker_observation(connection, late)
        transaction.rollback()
    assert _freeze_count(engine, parent.intent_id) == 0  # type: ignore[attr-defined]


def test_lost_commit_acknowledgement_confirms_durable_freeze(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    daily = _token("risk", "day2000")
    campaign = _token("campaign", "frz20")
    parent, digest = _admit_filled_parent(engine, 200, daily, campaign)
    canceled, late = _late_pair(parent, digest, 200, "brkchd200")
    with engine.connect() as connection:
        connection.begin()
        record_child_broker_observation(connection, canceled)
        connection.commit()

    original = None

    class _Tx:
        def __init__(self, inner: object) -> None:
            self._inner = inner
            self._committed = False

        def commit(self) -> None:
            self._committed = True
            self._inner.commit()  # type: ignore[attr-defined]
            raise LedgerUnavailable()

        def rollback(self) -> None:
            if self._committed:
                return
            self._inner.rollback()  # type: ignore[attr-defined]

    class _Conn:
        def __init__(self, inner: object) -> None:
            self._inner = inner

        def begin(self) -> _Tx:
            return _Tx(self._inner.begin())  # type: ignore[attr-defined]

        def __getattr__(self, name: str) -> object:
            return getattr(self._inner, name)

    class _Connect:
        def __init__(self, inner: object) -> None:
            self._inner = inner

        def __enter__(self) -> _Conn:
            opened = self._inner.__enter__()  # type: ignore[attr-defined]
            return _Conn(opened)

        def __exit__(self, *args: object) -> object:
            return self._inner.__exit__(*args)  # type: ignore[attr-defined]

    def _wrap(engine_obj: object) -> object:
        created = original(engine_obj)  # type: ignore[misc]
        real_connect = created.connect
        created.connect = lambda: _Connect(real_connect())
        return created

    import swingtrade.execution_ledger_paper_close as close_mod

    original = close_mod._nullpool_durable_engine
    monkeypatch.setattr(close_mod, "_nullpool_durable_engine", _wrap)
    with engine.connect() as connection:
        transaction = connection.begin()
        with pytest.raises(LedgerConflict):
            record_child_broker_observation(connection, late)
        transaction.rollback()
    assert _freeze_count(engine, parent.intent_id) == 1  # type: ignore[attr-defined]


def test_replacement_child_identity_fails_closed_after_nested_proof(
    engine: Engine,
) -> None:
    daily = _token("risk", "day2100")
    campaign = _token("campaign", "rep21")
    parent, digest = _admit_filled_parent(engine, 210, daily, campaign)
    target = ChildBrokerObservation(
        observation_id=_token("observe", "t210"),
        parent_intent_id=parent.intent_id,
        parent_digest=digest,
        account_binding=ACCOUNT,
        environment="alpaca_paper",
        symbol="AAPL",
        instrument_id="instrument_equity",
        parent_broker_order_id="brk210xxxx",
        broker_order_id="brktgt210",
        client_order_id=_token("client", "tgt210"),
        side="SELL",
        quantity=Decimal("1"),
        fill_quantity=Decimal("0"),
        broker_status="new",
        observed_at="2026-12-30T16:01:00Z",
        provenance="DISPOSABLE_TEST_OBSERVATION",
    )
    stop = ChildBrokerObservation(
        observation_id=_token("observe", "s210"),
        parent_intent_id=parent.intent_id,
        parent_digest=digest,
        account_binding=ACCOUNT,
        environment="alpaca_paper",
        symbol="AAPL",
        instrument_id="instrument_equity",
        parent_broker_order_id="brk210xxxx",
        broker_order_id="brkstp210",
        client_order_id=_token("client", "stp210"),
        side="SELL",
        quantity=Decimal("1"),
        fill_quantity=Decimal("0"),
        broker_status="new",
        observed_at="2026-12-30T16:01:00Z",
        provenance="DISPOSABLE_TEST_OBSERVATION",
    )
    nested = NestedBrokerObservation(
        observation_id=_token("observe", "n210"),
        parent_intent_id=parent.intent_id,
        parent_digest=digest,
        account_binding=ACCOUNT,
        environment="alpaca_paper",
        symbol="AAPL",
        instrument_id="instrument_equity",
        parent_side="BUY",
        child_side="SELL",
        quantity=Decimal("1"),
        parent_broker_order_id="brk210xxxx",
        parent_broker_status="filled",
        parent_observed_at="2026-12-30T16:00:00Z",
        order_class="oco",
        coverage_group="brk210xxxx",
        child_broker_order_ids=("brktgt210", "brkstp210"),
        child_client_order_ids=(_token("client", "tgt210"), _token("client", "stp210")),
        observed_at="2026-12-30T16:01:30Z",
        provenance="DISPOSABLE_TEST_OBSERVATION",
    )
    replacement = ChildBrokerObservation(
        observation_id=_token("observe", "r210"),
        parent_intent_id=parent.intent_id,
        parent_digest=digest,
        account_binding=ACCOUNT,
        environment="alpaca_paper",
        symbol="AAPL",
        instrument_id="instrument_equity",
        parent_broker_order_id="brk210xxxx",
        broker_order_id="brkrepl210",
        client_order_id=_token("client", "rpl210"),
        side="SELL",
        quantity=Decimal("1"),
        fill_quantity=Decimal("0"),
        broker_status="new",
        observed_at="2026-12-30T16:02:00Z",
        provenance="DISPOSABLE_TEST_OBSERVATION",
    )
    with engine.connect() as connection:
        connection.begin()
        record_child_broker_observation(connection, target)
        record_child_broker_observation(connection, stop)
        record_nested_broker_observation(connection, nested)
        with pytest.raises(LedgerConflict):
            record_child_broker_observation(connection, replacement)
        with pytest.raises(LedgerRejected):
            record_child_broker_observation(
                connection,
                ChildBrokerObservation(
                    observation_id=_token("observe", "x210"),
                    parent_intent_id=parent.intent_id,
                    parent_digest=digest,
                    account_binding=ACCOUNT,
                    environment="alpaca_paper",
                    symbol="AAPL",
                    instrument_id="instrument_equity",
                    parent_broker_order_id="brk210xxxx",
                    broker_order_id="brkstp210",
                    client_order_id=_token("client", "stp210"),
                    side="SELL",
                    quantity=Decimal("1"),
                    fill_quantity=Decimal("0"),
                    broker_status="replaced",
                    observed_at="2026-12-30T16:02:30Z",
                    provenance="DISPOSABLE_TEST_OBSERVATION",
                ),
            )
        connection.rollback()


def _bracket_child(
    parent: object,
    digest: str,
    *,
    serial: int,
    broker_order_id: str,
    client_order_id: str,
    observation_id: str,
    quantity: str = "1",
    fill: str = "0",
    status: str = "new",
    observed_at: str = "2026-12-30T16:01:00Z",
) -> ChildBrokerObservation:
    return ChildBrokerObservation(
        observation_id=observation_id,
        parent_intent_id=parent.intent_id,  # type: ignore[attr-defined]
        parent_digest=digest,
        account_binding=ACCOUNT,
        environment="alpaca_paper",
        symbol="AAPL",
        instrument_id="instrument_equity",
        parent_broker_order_id=f"brk{serial:03d}xxxx",
        broker_order_id=broker_order_id,
        client_order_id=client_order_id,
        side="SELL",
        quantity=Decimal(quantity),
        fill_quantity=Decimal(fill),
        broker_status=status,
        observed_at=observed_at,
        provenance="DISPOSABLE_TEST_OBSERVATION",
    )


def _bracket_nested(
    parent: object,
    digest: str,
    *,
    serial: int,
    children: tuple[str, str],
    clients: tuple[str, str],
    observation_id: str,
    quantity: str = "1",
) -> NestedBrokerObservation:
    return NestedBrokerObservation(
        observation_id=observation_id,
        parent_intent_id=parent.intent_id,  # type: ignore[attr-defined]
        parent_digest=digest,
        account_binding=ACCOUNT,
        environment="alpaca_paper",
        symbol="AAPL",
        instrument_id="instrument_equity",
        parent_side="BUY",
        child_side="SELL",
        quantity=Decimal(quantity),
        parent_broker_order_id=f"brk{serial:03d}xxxx",
        parent_broker_status="filled",
        parent_observed_at="2026-12-30T16:00:00Z",
        order_class="bracket",
        coverage_group="",
        child_broker_order_ids=children,
        child_client_order_ids=clients,
        observed_at="2026-12-30T16:02:00Z",
        provenance="DISPOSABLE_TEST_OBSERVATION",
    )


def test_native_bracket_siblings_share_disposable_coverage(engine: Engine) -> None:
    daily = _token("risk", "day2200")
    campaign = _token("campaign", "brk22")
    parent, digest = _admit_filled_parent(engine, 220, daily, campaign)
    stop_id = "brkstp220"
    target_id = "brktgt220"
    stop_client = _token("client", "stp220")
    target_client = _token("client", "tgt220")
    with engine.connect() as connection:
        connection.begin()
        record_child_broker_observation(
            connection,
            _bracket_child(
                parent,
                digest,
                serial=220,
                broker_order_id=stop_id,
                client_order_id=stop_client,
                observation_id=_token("observe", "s220"),
            ),
        )
        record_child_broker_observation(
            connection,
            _bracket_child(
                parent,
                digest,
                serial=220,
                broker_order_id=target_id,
                client_order_id=target_client,
                observation_id=_token("observe", "t220"),
            ),
        )
        record_nested_broker_observation(
            connection,
            _bracket_nested(
                parent,
                digest,
                serial=220,
                children=(stop_id, target_id),
                clients=(stop_client, target_client),
                observation_id=_token("observe", "n220"),
            ),
        )
        stop = CloseReservation(
            reservation_id=_token("reserve", "s220"),
            parent_intent_id=parent.intent_id,  # type: ignore[attr-defined]
            quantity=Decimal("1"),
            coverage_group="brk220xxxx",
            coverage_verified=True,
            broker_order_id=stop_id,
            account_binding=ACCOUNT,
        )
        target = CloseReservation(
            reservation_id=_token("reserve", "t220"),
            parent_intent_id=parent.intent_id,  # type: ignore[attr-defined]
            quantity=Decimal("1"),
            coverage_group="brk220xxxx",
            coverage_verified=True,
            broker_order_id=target_id,
            account_binding=ACCOUNT,
        )
        record_close_reservation(connection, stop)
        record_close_reservation(connection, target)
        replay = record_close_reservation(connection, stop)
        view = recover_close_capacity(connection, parent.intent_id, digest)  # type: ignore[attr-defined]
        connection.commit()
    assert replay.reservation_id == stop.reservation_id
    assert view.reserved_quantity == "1"
    assert view.remaining_close_quantity == "0"


def test_missing_child_and_unknown_cancel_keep_bracket_capacity(
    engine: Engine,
) -> None:
    daily = _token("risk", "day2300")
    campaign = _token("campaign", "brk23")
    parent, digest = _admit_filled_parent(engine, 230, daily, campaign)
    stop_id = "brkstp230"
    target_id = "brktgt230"
    stop_client = _token("client", "stp230")
    target_client = _token("client", "tgt230")
    with engine.connect() as connection:
        connection.begin()
        record_child_broker_observation(
            connection,
            _bracket_child(
                parent,
                digest,
                serial=230,
                broker_order_id=stop_id,
                client_order_id=stop_client,
                observation_id=_token("observe", "s230"),
            ),
        )
        with pytest.raises(LedgerConflict):
            record_nested_broker_observation(
                connection,
                _bracket_nested(
                    parent,
                    digest,
                    serial=230,
                    children=(stop_id, target_id),
                    clients=(stop_client, target_client),
                    observation_id=_token("observe", "n230"),
                ),
            )
        connection.rollback()
    with engine.connect() as connection:
        connection.begin()
        record_child_broker_observation(
            connection,
            _bracket_child(
                parent,
                digest,
                serial=230,
                broker_order_id=stop_id,
                client_order_id=stop_client,
                observation_id=_token("observe", "s231"),
            ),
        )
        record_child_broker_observation(
            connection,
            _bracket_child(
                parent,
                digest,
                serial=230,
                broker_order_id=target_id,
                client_order_id=target_client,
                observation_id=_token("observe", "t231"),
            ),
        )
        record_nested_broker_observation(
            connection,
            _bracket_nested(
                parent,
                digest,
                serial=230,
                children=(stop_id, target_id),
                clients=(stop_client, target_client),
                observation_id=_token("observe", "n231"),
            ),
        )
        reservation = CloseReservation(
            reservation_id=_token("reserve", "s230"),
            parent_intent_id=parent.intent_id,  # type: ignore[attr-defined]
            quantity=Decimal("1"),
            coverage_group="brk230xxxx",
            coverage_verified=True,
            broker_order_id=stop_id,
            account_binding=ACCOUNT,
        )
        record_close_reservation(connection, reservation)
        record_close_reservation(
            connection,
            CloseReservation(
                reservation_id=_token("reserve", "t230"),
                parent_intent_id=parent.intent_id,  # type: ignore[attr-defined]
                quantity=Decimal("1"),
                coverage_group="brk230xxxx",
                coverage_verified=True,
                broker_order_id=target_id,
                account_binding=ACCOUNT,
            ),
        )
        record_child_broker_observation(
            connection,
            _bracket_child(
                parent,
                digest,
                serial=230,
                broker_order_id=stop_id,
                client_order_id=stop_client,
                observation_id=_token("observe", "u230"),
                status="unknown",
                observed_at="2026-12-30T16:03:00Z",
            ),
        )
        with pytest.raises(LedgerRejected):
            release_close_reservation(
                connection,
                reservation,
                broker_status="pending_cancel",
                observation_id=_token("observe", "p230"),
            )
        view = recover_close_capacity(connection, parent.intent_id, digest)  # type: ignore[attr-defined]
        connection.commit()
    assert view.reserved_quantity == "1"


def test_bracket_restart_and_concurrent_sibling_reservations(engine: Engine) -> None:
    daily = _token("risk", "day2400")
    campaign = _token("campaign", "brk24")
    parent, digest = _admit_filled_parent(engine, 240, daily, campaign)
    stop_id = "brkstp240"
    target_id = "brktgt240"
    stop_client = _token("client", "stp240")
    target_client = _token("client", "tgt240")
    with engine.connect() as connection:
        connection.begin()
        record_child_broker_observation(
            connection,
            _bracket_child(
                parent,
                digest,
                serial=240,
                broker_order_id=stop_id,
                client_order_id=stop_client,
                observation_id=_token("observe", "s240"),
            ),
        )
        record_child_broker_observation(
            connection,
            _bracket_child(
                parent,
                digest,
                serial=240,
                broker_order_id=target_id,
                client_order_id=target_client,
                observation_id=_token("observe", "t240"),
            ),
        )
        record_nested_broker_observation(
            connection,
            _bracket_nested(
                parent,
                digest,
                serial=240,
                children=(stop_id, target_id),
                clients=(stop_client, target_client),
                observation_id=_token("observe", "n240"),
            ),
        )
        connection.commit()

    def _reserve(kind: str) -> str:
        reservation = CloseReservation(
            reservation_id=_token("reserve", f"{kind}240"),
            parent_intent_id=parent.intent_id,  # type: ignore[attr-defined]
            quantity=Decimal("1"),
            coverage_group="brk240xxxx",
            coverage_verified=True,
            broker_order_id=stop_id if kind == "stp" else target_id,
            account_binding=ACCOUNT,
        )
        try:
            with engine.connect() as connection:
                connection.begin()
                record_close_reservation(connection, reservation)
                connection.commit()
            return "RESERVED"
        except LedgerConflict:
            return "CONFLICT"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(_reserve, ("stp", "tgt")))
    assert results == ["RESERVED", "RESERVED"]
    with engine.connect() as connection:
        connection.begin()
        view = recover_close_capacity(connection, parent.intent_id, digest)  # type: ignore[attr-defined]
        connection.rollback()
    assert view.reserved_quantity == "1"
    with engine.connect() as connection:
        connection.begin()
        restarted = recover_close_capacity(
            connection,
            parent.intent_id,  # type: ignore[attr-defined]
            digest,
        )
        connection.rollback()
    assert restarted.reserved_quantity == "1"
    assert restarted.authorizes_submission is False


def test_bracket_sibling_cancel_requires_terminal_evidence(engine: Engine) -> None:
    daily = _token("risk", "day2500")
    campaign = _token("campaign", "brk25")
    parent, digest = _admit_filled_parent(engine, 250, daily, campaign)
    stop_id = "brkstp250"
    target_id = "brktgt250"
    stop_client = _token("client", "stp250")
    target_client = _token("client", "tgt250")
    reservation = CloseReservation(
        reservation_id=_token("reserve", "s250"),
        parent_intent_id=parent.intent_id,  # type: ignore[attr-defined]
        quantity=Decimal("1"),
        coverage_group="brk250xxxx",
        coverage_verified=True,
        broker_order_id=stop_id,
        account_binding=ACCOUNT,
    )
    with engine.connect() as connection:
        connection.begin()
        record_child_broker_observation(
            connection,
            _bracket_child(
                parent,
                digest,
                serial=250,
                broker_order_id=stop_id,
                client_order_id=stop_client,
                observation_id=_token("observe", "s250"),
            ),
        )
        record_child_broker_observation(
            connection,
            _bracket_child(
                parent,
                digest,
                serial=250,
                broker_order_id=target_id,
                client_order_id=target_client,
                observation_id=_token("observe", "t250"),
            ),
        )
        record_nested_broker_observation(
            connection,
            _bracket_nested(
                parent,
                digest,
                serial=250,
                children=(stop_id, target_id),
                clients=(stop_client, target_client),
                observation_id=_token("observe", "n250"),
            ),
        )
        record_close_reservation(connection, reservation)
        record_close_reservation(
            connection,
            CloseReservation(
                reservation_id=_token("reserve", "t250"),
                parent_intent_id=parent.intent_id,  # type: ignore[attr-defined]
                quantity=Decimal("1"),
                coverage_group="brk250xxxx",
                coverage_verified=True,
                broker_order_id=target_id,
                account_binding=ACCOUNT,
            ),
        )
        record_child_broker_observation(
            connection,
            _bracket_child(
                parent,
                digest,
                serial=250,
                broker_order_id=target_id,
                client_order_id=target_client,
                observation_id=_token("observe", "tf250"),
                fill="1",
                status="filled",
                observed_at="2026-12-30T16:03:00Z",
            ),
        )
        record_child_broker_observation(
            connection,
            _bracket_child(
                parent,
                digest,
                serial=250,
                broker_order_id=stop_id,
                client_order_id=stop_client,
                observation_id=_token("observe", "sc250"),
                status="canceled",
                observed_at="2026-12-30T16:03:30Z",
            ),
        )
        with pytest.raises(LedgerConflict):
            release_close_reservation(
                connection,
                reservation,
                broker_status="canceled",
                observation_id=_token("observe", "rel250"),
            )
        record_broker_child_terminal_observation(
            connection,
            BrokerChildTerminalObservation(
                observation_id=_token("observe", "rel250"),
                parent_intent_id=parent.intent_id,  # type: ignore[attr-defined]
                parent_digest=digest,
                reservation_id=reservation.reservation_id,
                broker_order_id=stop_id,
                parent_broker_order_id="brk250xxxx",
                broker_status="canceled",
                observed_at="2026-12-30T16:04:00Z",
                account_binding=ACCOUNT,
                environment="alpaca_paper",
                symbol="AAPL",
                instrument_id="instrument_equity",
                side="SELL",
                quantity=Decimal("1"),
                provenance="DISPOSABLE_TEST_OBSERVATION",
            ),
        )
        release_close_reservation(
            connection,
            reservation,
            broker_status="canceled",
            observation_id=_token("observe", "rel250"),
        )
        view = recover_close_capacity(connection, parent.intent_id, digest)  # type: ignore[attr-defined]
        connection.commit()
    assert view.remaining_close_quantity == "0"
    assert view.reserved_quantity == "1"


def test_exceptional_protective_execution_fail_closed(engine: Engine) -> None:
    daily = _token("risk", "day2600")
    campaign = _token("campaign", "brk26")
    parent, digest = _admit_filled_parent(engine, 260, daily, campaign)
    stop_id = "brkstp260"
    target_id = "brktgt260"
    stop_client = _token("client", "stp260")
    target_client = _token("client", "tgt260")
    close = paper(
        intent_id=_token("intentc", "260"),
        decision_id=_token("decisionc", "260"),
        client_order_id=_token("clientc", "260"),
        correlation_id=_token("corrc", "260"),
        campaign_id=campaign,
        account_namespace=_token("account", "0001"),
        daily_risk_id=daily,
        session_id=_token("session", "001"),
        side="SELL",
        quantity=Decimal("1"),
        campaign_binding=BINDING,
        account_binding=ACCOUNT,
    )
    with engine.connect() as connection:
        connection.begin()
        record_child_broker_observation(
            connection,
            _bracket_child(
                parent,
                digest,
                serial=260,
                broker_order_id=stop_id,
                client_order_id=stop_client,
                observation_id=_token("observe", "s260"),
            ),
        )
        record_child_broker_observation(
            connection,
            _bracket_child(
                parent,
                digest,
                serial=260,
                broker_order_id=target_id,
                client_order_id=target_client,
                observation_id=_token("observe", "t260"),
            ),
        )
        record_nested_broker_observation(
            connection,
            _bracket_nested(
                parent,
                digest,
                serial=260,
                children=(stop_id, target_id),
                clients=(stop_client, target_client),
                observation_id=_token("observe", "n260"),
            ),
        )
        record_close_reservation(
            connection,
            CloseReservation(
                reservation_id=_token("reserve", "s260"),
                parent_intent_id=parent.intent_id,  # type: ignore[attr-defined]
                quantity=Decimal("1"),
                coverage_group="brk260xxxx",
                coverage_verified=True,
                broker_order_id=stop_id,
                account_binding=ACCOUNT,
            ),
        )
        record_close_reservation(
            connection,
            CloseReservation(
                reservation_id=_token("reserve", "t260"),
                parent_intent_id=parent.intent_id,  # type: ignore[attr-defined]
                quantity=Decimal("1"),
                coverage_group="brk260xxxx",
                coverage_verified=True,
                broker_order_id=target_id,
                account_binding=ACCOUNT,
            ),
        )
        with pytest.raises(LedgerConflict):
            record_verified_close_intent(
                connection,
                _request(
                    parent,
                    digest,
                    close,
                    parent_broker_order_id="brk260xxxx",
                    broker_identity="brk260xxxx",
                    filled_quantity=Decimal("1"),
                    reserved_close_quantity=Decimal("1"),
                    outstanding_broker_child_ids=(stop_id, target_id),
                ),
                event_id=_token("eventc", "260"),
            )
        record_child_broker_observation(
            connection,
            _bracket_child(
                parent,
                digest,
                serial=260,
                broker_order_id=target_id,
                client_order_id=target_client,
                observation_id=_token("observe", "tf260"),
                fill="1",
                status="filled",
                observed_at="2026-12-30T16:03:00Z",
            ),
        )
        record_child_broker_observation(
            connection,
            _bracket_child(
                parent,
                digest,
                serial=260,
                broker_order_id=stop_id,
                client_order_id=stop_client,
                observation_id=_token("observe", "sf260"),
                fill="1",
                status="filled",
                observed_at="2026-12-30T16:03:30Z",
            ),
        )
        view = recover_close_capacity(connection, parent.intent_id, digest)  # type: ignore[attr-defined]
        with pytest.raises(LedgerConflict):
            require_close_capacity_reconciled(
                connection,
                parent.intent_id,  # type: ignore[attr-defined]
                digest,
            )
        connection.commit()
    assert view.remaining_close_quantity == "0"
    with engine.connect() as connection:
        connection.begin()
        restarted = recover_close_capacity(
            connection,
            parent.intent_id,  # type: ignore[attr-defined]
            digest,
        )
        connection.rollback()
    assert restarted.remaining_close_quantity == "0"


def test_overlapping_child_and_close_fill_counted_once(engine: Engine) -> None:
    daily = _token("risk", "day2700")
    campaign = _token("campaign", "brk27")
    parent, digest = _admit_filled_parent(engine, 270, daily, campaign)
    stop_id = "brkstp270"
    target_id = "brktgt270"
    stop_client = _token("client", "stp270")
    target_client = _token("client", "tgt270")
    close = paper(
        intent_id=_token("intentc", "270"),
        decision_id=_token("decisionc", "270"),
        client_order_id=_token("clientc", "270"),
        correlation_id=_token("corrc", "270"),
        campaign_id=campaign,
        account_namespace=_token("account", "0001"),
        daily_risk_id=daily,
        session_id=_token("session", "001"),
        side="SELL",
        quantity=Decimal("1"),
        campaign_binding=BINDING,
        account_binding=ACCOUNT,
    )
    with engine.connect() as connection:
        connection.begin()
        record_child_broker_observation(
            connection,
            _bracket_child(
                parent,
                digest,
                serial=270,
                broker_order_id=stop_id,
                client_order_id=stop_client,
                observation_id=_token("observe", "s270"),
            ),
        )
        record_child_broker_observation(
            connection,
            _bracket_child(
                parent,
                digest,
                serial=270,
                broker_order_id=target_id,
                client_order_id=target_client,
                observation_id=_token("observe", "t270"),
            ),
        )
        admitted = record_verified_close_intent(
            connection,
            _request(
                parent,
                digest,
                close,
                parent_broker_order_id="brk270xxxx",
                broker_identity="brk270xxxx",
                filled_quantity=Decimal("1"),
            ),
            event_id=_token("eventc", "270"),
        )
        record_paper_outcome(
            connection,
            close.intent_id,
            "FILL",
            event_id=_token("eventx", "270"),
            fill_quantity=Decimal("1"),
            broker_order_id=target_id,
            broker_status="filled",
            observed_at="2026-12-30T16:04:00Z",
        )
        record_child_broker_observation(
            connection,
            _bracket_child(
                parent,
                digest,
                serial=270,
                broker_order_id=target_id,
                client_order_id=target_client,
                observation_id=_token("observe", "tf270"),
                fill="1",
                status="filled",
                observed_at="2026-12-30T16:04:00Z",
            ),
        )
        view = recover_close_capacity(connection, parent.intent_id, digest)  # type: ignore[attr-defined]
        reconciled = require_close_capacity_reconciled(
            connection,
            parent.intent_id,  # type: ignore[attr-defined]
            digest,
        )
        connection.commit()
    assert admitted.inserted is True
    assert view.closed_quantity == "1"
    assert view.remaining_close_quantity == "0"
    assert reconciled.remaining_close_quantity == "0"
