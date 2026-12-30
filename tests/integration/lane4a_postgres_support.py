"""Disposable Lane 4A PostgreSQL helpers. Never targets ports 5432 or 5433.

The disposable cluster must use C collation so canonical PAPER tick-key
bounds remain visible to ``record_paper_intent``.
"""

from __future__ import annotations

import os

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.engine.url import make_url
from sqlalchemy.pool import NullPool

from swingtrade.lane4a.install import (
    apply_canonical_and_lane4a,
    apply_lane4a_schema,
    assert_disposable_client_url,
)

URL_ENV = "LANE4A_DISPOSABLE_POSTGRES_URL"
FORBIDDEN_PORTS = {5432, 5433, 55433}


def disposable_url() -> str:
    raw = os.getenv(URL_ENV, "")
    if raw == "":
        pytest.skip("Lane 4A disposable PostgreSQL URL is unset; real execution is NOT_RUN")
    parsed = make_url(raw)
    if parsed.host not in {"127.0.0.1"}:
        raise AssertionError("disposable target must be loopback")
    if parsed.port in FORBIDDEN_PORTS or parsed.port is None:
        raise AssertionError("disposable target must not use operational ports")
    if parsed.database in {"swingtrade_receipt_dev", "swingtrade_receipt_test"}:
        raise AssertionError("disposable target must not use operational databases")
    assert_disposable_client_url(raw)
    return raw


def engine() -> Engine:
    return create_engine(disposable_url(), poolclass=NullPool, future=True)


def prepare(engine: Engine) -> None:
    with engine.begin() as connection:
        exists = connection.execute(
            text("SELECT to_regclass('public.lane4a_approval_requests')")
        ).scalar()
        if exists is None:
            apply_canonical_and_lane4a(connection)
        else:
            apply_lane4a_schema(connection)


def truncate_lane4a(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "TRUNCATE lane4a_broker_position_observations, lane4a_fill_economics, "
                "lane4a_closing_economics, "
                "lane4a_protection_events, lane4a_protected_lifecycles, "
                "lane4a_accounting_discrepancies, lane4a_native_oco_evidence, "
                "lane4a_exit_observations, lane4a_broker_order_accounting, "
                "lane4a_exit_arbitrations, "
                "lane4a_exit_reservations, lane4a_fill_events, lane4a_position_accounting, "
                "lane4a_protected_plans, lane4a_reconciliations, lane4a_broker_orders, "
                "lane4a_execution_handoffs, lane4a_approval_receipts, "
                "lane4a_economics_revisions, lane4a_replies, lane4a_send_attempts, "
                "lane4a_approval_requests, lane4a_trade_ideas, lane4a_audit_events, "
                "outbox_items, order_intents, idempotency_records, domain_events "
                "RESTART IDENTITY CASCADE"
            )
        )
