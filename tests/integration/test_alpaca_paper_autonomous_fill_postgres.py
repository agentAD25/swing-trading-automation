"""Disposable PostgreSQL fill persistence. Operational databases are refused."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from swingtrade.alpaca_paper_lifecycle import (
    IntegratedPaperLedger,
    SessionFacts,
    approved_test_order,
    identities,
    reconcile_acknowledged_fill,
    recover_committed_lifecycle,
    run_lifecycle,
)
from tests.integration.test_alpaca_paper_mixed_history_postgres import (
    DISPOSABLE_ENV,
    DISPOSABLE_PORT,
    DISPOSABLE_SID,
    OPERATIONAL_SID,
    _cleanup,
    _open,
)
from tests.unit.test_alpaca_paper_lifecycle import _observed

pytestmark = pytest.mark.skipif(
    os.environ.get(DISPOSABLE_ENV) != "1",
    reason="NOT_RUN: disposable PostgreSQL fill persistence requires an explicit grant.",
)

_NOW = datetime(2026, 12, 30, 15, 0, tzinfo=UTC)


def _engine():
    engine = create_engine(
        "postgresql+psycopg://postgres@127.0.0.1:55433/swingtrade_receipt_test",
        poolclass=NullPool,
    )
    with engine.connect() as connection:
        port = int(connection.execute(text("SELECT inet_server_port()")).scalar())
        sid = str(
            connection.execute(text("SELECT system_identifier FROM pg_control_system()")).scalar()
        )
        database = str(connection.execute(text("SELECT current_database()")).scalar())
    if port != DISPOSABLE_PORT or sid != DISPOSABLE_SID or sid == OPERATIONAL_SID:
        engine.dispose()
        raise RuntimeError("operational PostgreSQL is refused")
    if database != "swingtrade_receipt_test":
        engine.dispose()
        raise RuntimeError("unexpected database")
    return engine


class _Ack:
    synthetic_boundary = True

    def exchange(self, request: dict[str, str]) -> dict[str, object]:
        return {
            "status": "accepted",
            "client_order_id": request["client_order_id"],
            "symbol": "AAPL",
            "id": "paper-pg-auto-1",
            "filled_qty": "0",
        }


def test_disposable_postgres_ack_then_terminal_fill_without_resubmit() -> None:
    engine = _engine()
    campaign = "auto" + uuid4().hex[:12]
    account = "acct" + uuid4().hex[:12]
    instruction = "direct_aapl_auto_pg_" + uuid4().hex[:8]
    order = approved_test_order(
        limit_price=Decimal("338"),
        campaign_id=campaign,
        account_id=account,
        session_id="sess-20261230",
        instruction_id=instruction,
    )
    intent, _identity, broker_id = identities(order, observed_at=_NOW)
    created = [intent.intent_id]
    ledger = IntegratedPaperLedger()

    def open_conn() -> object:
        return _open(engine)

    def commit(connection: object) -> None:
        connection.commit()  # type: ignore[attr-defined]

    def close(connection: object) -> None:
        connection.close()  # type: ignore[attr-defined]

    try:
        session = SessionFacts(
            attested=True,
            windows_identity_ok=True,
            signed_campaign_ok=True,
            started_at=_NOW,
            runtime_role_certified=True,
        )
        first = run_lifecycle(
            order,
            session,
            _observed(account_id=account, observed_at=_NOW),
            ledger,
            now=_NOW,
            open_writer=open_conn,
            open_reader=open_conn,
            commit=commit,
            close=close,
            synthetic=_Ack(),
        )
        assert first.reason == "ACKNOWLEDGED"
        assert first.submit_calls == 1
        filled = reconcile_acknowledged_fill(
            order,
            ledger,
            now=_NOW,
            open_writer=open_conn,
            open_reader=open_conn,
            commit=commit,
            close=close,
            observe_order=lambda _client: SimpleNamespace(
                client_order_id=broker_id,
                broker_order_id="paper-pg-auto-1",
                status="filled",
                symbol="AAPL",
                side="buy",
                qty=Decimal("1"),
                filled_qty=Decimal("1"),
                filled_avg_price=Decimal("338.10"),
            ),
            digest=first.digest,
        )
        assert filled.reason == "FILL"
        assert filled.submit_calls == 0
        reader = open_conn()
        try:
            recovered = recover_committed_lifecycle(
                ledger, reader, intent.intent_id, str(first.digest)
            )
        finally:
            close(reader)
        assert str(getattr(recovered, "outcome", "")) == "FILL"
        replay = run_lifecycle(
            order,
            session,
            _observed(account_id=account, observed_at=_NOW),
            ledger,
            now=_NOW,
            open_writer=open_conn,
            open_reader=open_conn,
            commit=commit,
            close=close,
            synthetic=_Ack(),
            prior_digest=first.digest,
        )
        assert replay.submit_calls == 0
    finally:
        _cleanup(engine, created, [])
        engine.dispose()
