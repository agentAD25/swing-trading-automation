"""Disposable PostgreSQL close-capacity and fill-price checks.

A skip is NOT_RUN. This module never connects to ports 5432 or 5433.
"""

from __future__ import annotations

import json
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.pool import NullPool

from swingtrade.execution_ledger import LedgerConflict, LedgerRejected
from swingtrade.execution_ledger_paper import record_paper_intent, record_paper_outcome
from swingtrade.execution_ledger_paper_close import (
    CloseReservation,
    record_close_reservation,
    record_verified_close_intent,
    recover_close_capacity,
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
    parsed = make_url(os.environ[URL_ENV])
    if parsed.host != "127.0.0.1" or parsed.port in {5432, 5433}:
        raise RuntimeError("DISPOSABLE_TARGET_REFUSED")
    if parsed.database in {"swingtrade_receipt_dev", "swingtrade_receipt_test"}:
        raise RuntimeError("OPERATIONAL_DATABASE_REFUSED")
    created = create_engine(parsed, poolclass=NullPool)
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
        record_close_reservation(
            connection,
            CloseReservation(
                reservation_id=_token("reserve", "stop01"),
                parent_intent_id=parent.intent_id,
                quantity=Decimal("1"),
                coverage_group=_token("ocogrp", "001"),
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
                coverage_group=_token("ocogrp", "001"),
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
        admitted = record_verified_close_intent(
            connection,
            _request(
                parent,
                digest,
                close,
                parent_broker_order_id="brk030xxxx",
                broker_identity="brk030xxxx",
                filled_quantity=Decimal("1"),
                reserved_close_quantity=Decimal("1"),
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


def test_populated_revision_0004_upgrade_preserves_canonical_rows() -> None:
    raw = os.getenv("LANE4A_DISPOSABLE_POSTGRES_URL", "")
    if raw == "":
        pytest.skip("Lane 4A disposable PostgreSQL URL is unset; upgrade path is NOT_RUN")
    parsed = make_url(raw)
    if parsed.host != "127.0.0.1" or parsed.port in {5432, 5433, 55433}:
        raise RuntimeError("DISPOSABLE_TARGET_REFUSED")
    created = create_engine(parsed, poolclass=NullPool)
    try:
        with created.connect() as connection:
            connection.begin()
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
