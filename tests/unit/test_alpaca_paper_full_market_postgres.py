"""Disposable PostgreSQL recovery classification. Does not use port 5433."""

from __future__ import annotations

import os

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from swingtrade.alpaca_paper_durable_recovery import classify_consume_record, recovery_decision

pytestmark = pytest.mark.skipif(
    os.environ.get("SWINGTRADE_LANE2_DISPOSABLE_POSTGRES") != "1",
    reason="NOT_RUN: disposable PostgreSQL recovery checks require an explicit grant.",
)


def test_disposable_historical_consume_records_do_not_classify_as_test_a() -> None:
    engine = create_engine(
        "postgresql+psycopg://postgres@127.0.0.1:55433/swingtrade_receipt_dev",
        poolclass=NullPool,
    )
    try:
        with engine.connect() as connection:
            port = connection.execute(text("SELECT inet_server_port()")).scalar()
            assert int(port) == 55433
            rows = connection.execute(
                text(
                    "SELECT canonical_result->>'release_id' AS release_id, "
                    "canonical_result->>'instruction_id' AS instruction_id, "
                    "canonical_result->>'campaign_id' AS campaign_id, "
                    "canonical_result->>'account_namespace' AS account_namespace, "
                    "canonical_result->>'economic_digest' AS economic_digest, "
                    "canonical_result->>'intent_id' AS intent_id, "
                    "canonical_result->>'client_order_id' AS client_order_id, "
                    "canonical_result->>'attempt_id' AS attempt_id, "
                    "canonical_result->>'operation' AS operation, "
                    "canonical_result->>'environment' AS environment "
                    "FROM idempotency_records "
                    "WHERE canonical_result->>'kind' = 'paper_release_consume'"
                )
            ).mappings().all()
            classes = [classify_consume_record(row) for row in rows]
            assert classes
            assert all(item == "A" for item in classes)
            assert recovery_decision(classes) == "DURABLE_STATE_CLEAR"
    finally:
        engine.dispose()
