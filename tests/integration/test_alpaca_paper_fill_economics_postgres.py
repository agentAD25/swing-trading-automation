"""Disposable PostgreSQL fill-economics production-path checks."""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import (
    IntegratedPaperLedger,
    SessionFacts,
    approved_test_order,
    identities,
    reconcile_acknowledged_fill,
    run_lifecycle,
)
from swingtrade.execution_ledger_paper_economics import recover_terminal_economics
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
    reason="NOT_RUN: disposable PostgreSQL fill economics requires an explicit grant.",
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

    def __init__(self, broker_order_id: str) -> None:
        self.broker_order_id = broker_order_id

    def exchange(self, request: dict[str, str]) -> dict[str, object]:
        return {
            "status": "accepted",
            "client_order_id": request["client_order_id"],
            "symbol": "AAPL",
            "id": self.broker_order_id,
            "filled_qty": "0",
        }


class _ImmediateFill:
    synthetic_boundary = True

    def __init__(self, broker_order_id: str, average: str | None) -> None:
        self.broker_order_id = broker_order_id
        self.average = average

    def exchange(self, request: dict[str, str]) -> dict[str, object]:
        body: dict[str, object] = {
            "status": "filled",
            "client_order_id": request["client_order_id"],
            "symbol": "AAPL",
            "id": self.broker_order_id,
            "filled_qty": "1",
        }
        if self.average is not None:
            body["filled_avg_price"] = self.average
        return body


def _session() -> SessionFacts:
    return SessionFacts(
        attested=True,
        windows_identity_ok=True,
        signed_campaign_ok=True,
        started_at=_NOW,
        runtime_role_certified=True,
    )


def _observation(
    broker_id: str,
    broker_order_id: str,
    *,
    filled_qty: str,
    status: str,
    average: str | None,
    observed_at: datetime,
    side: str = "buy",
) -> SimpleNamespace:
    return SimpleNamespace(
        client_order_id=broker_id,
        broker_order_id=broker_order_id,
        status=status,
        symbol="AAPL",
        side=side,
        qty=Decimal("1"),
        filled_qty=Decimal(filled_qty),
        filled_avg_price=None if average is None else Decimal(average),
        observed_at=observed_at,
    )


def test_disposable_postgres_partial_then_terminal_fill_economics() -> None:
    engine = _engine()
    campaign = "econ" + uuid4().hex[:12]
    account = "acct" + uuid4().hex[:12]
    instruction = "direct_aapl_econ_pg_" + uuid4().hex[:8]
    broker_order_id = "paperecon" + uuid4().hex[:8]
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
        first = run_lifecycle(
            order,
            _session(),
            _observed(account_id=account, observed_at=_NOW),
            ledger,
            now=_NOW,
            open_writer=open_conn,
            open_reader=open_conn,
            commit=commit,
            close=close,
            synthetic=_Ack(broker_order_id),
        )
        assert first.reason == "ACKNOWLEDGED"
        partial = reconcile_acknowledged_fill(
            order,
            ledger,
            now=_NOW + timedelta(seconds=1),
            open_writer=open_conn,
            open_reader=open_conn,
            commit=commit,
            close=close,
            observe_order=lambda _client: _observation(
                broker_id,
                broker_order_id,
                filled_qty="0.4",
                status="partially_filled",
                average="338.00",
                observed_at=_NOW + timedelta(seconds=1),
            ),
            digest=first.digest,
        )
        assert partial.reason == "RECONCILE_REQUIRED"
        reader = open_conn()
        try:
            recovered = recover_terminal_economics(reader, intent.intent_id, str(first.digest))
        finally:
            close(reader)
        assert recovered.cumulative_fill_quantity == "0.4"
        assert recovered.filled_avg_price == "338"
        replay = reconcile_acknowledged_fill(
            order,
            ledger,
            now=_NOW + timedelta(seconds=1),
            open_writer=open_conn,
            open_reader=open_conn,
            commit=commit,
            close=close,
            observe_order=lambda _client: _observation(
                broker_id,
                broker_order_id,
                filled_qty="0.4",
                status="partially_filled",
                average="338.00",
                observed_at=_NOW + timedelta(seconds=1),
            ),
            digest=first.digest,
        )
        assert replay.reason == "RECONCILE_REQUIRED"
        filled = reconcile_acknowledged_fill(
            order,
            ledger,
            now=_NOW + timedelta(seconds=2),
            open_writer=open_conn,
            open_reader=open_conn,
            commit=commit,
            close=close,
            observe_order=lambda _client: _observation(
                broker_id,
                broker_order_id,
                filled_qty="1",
                status="filled",
                average="338.10",
                observed_at=_NOW + timedelta(seconds=2),
            ),
            digest=first.digest,
        )
        assert filled.reason == "FILL"
        assert filled.submit_calls == 0
        reader = open_conn()
        try:
            terminal = recover_terminal_economics(reader, intent.intent_id, str(first.digest))
        finally:
            close(reader)
        assert terminal.cumulative_fill_quantity == "1"
        assert terminal.filled_avg_price == "338.1"
        assert terminal.authorizes_submission is False
        restart = reconcile_acknowledged_fill(
            order,
            ledger,
            now=_NOW + timedelta(seconds=3),
            open_writer=open_conn,
            open_reader=open_conn,
            commit=commit,
            close=close,
            observe_order=lambda _client: _observation(
                broker_id,
                broker_order_id,
                filled_qty="1",
                status="filled",
                average="338.10",
                observed_at=_NOW + timedelta(seconds=3),
            ),
            digest=first.digest,
        )
        assert restart.reason == "FILL"
    finally:
        _cleanup(engine, created, [])
        engine.dispose()


def test_disposable_postgres_missing_average_stays_unknown() -> None:
    engine = _engine()
    campaign = "econ" + uuid4().hex[:12]
    account = "acct" + uuid4().hex[:12]
    instruction = "direct_aapl_econ_miss_" + uuid4().hex[:8]
    broker_order_id = "papermiss" + uuid4().hex[:8]
    order = approved_test_order(
        limit_price=Decimal("338"),
        campaign_id=campaign,
        account_id=account,
        session_id="sess-20261230",
        instruction_id=instruction,
    )
    intent, _identity, _broker_id = identities(order, observed_at=_NOW)
    created = [intent.intent_id]
    ledger = IntegratedPaperLedger()

    def open_conn() -> object:
        return _open(engine)

    def commit(connection: object) -> None:
        connection.commit()  # type: ignore[attr-defined]

    def close(connection: object) -> None:
        connection.close()  # type: ignore[attr-defined]

    try:
        first = run_lifecycle(
            order,
            _session(),
            _observed(account_id=account, observed_at=_NOW),
            ledger,
            now=_NOW,
            open_writer=open_conn,
            open_reader=open_conn,
            commit=commit,
            close=close,
            synthetic=_ImmediateFill(broker_order_id, None),
        )
        assert first.reason == "FILL"
        reader = open_conn()
        try:
            recovered = recover_terminal_economics(reader, intent.intent_id, str(first.digest))
        finally:
            close(reader)
        assert recovered.cumulative_fill_quantity == "1"
        assert recovered.filled_avg_price == ""
    finally:
        _cleanup(engine, created, [])
        engine.dispose()


def test_disposable_postgres_conflicting_average_freezes_later_writes() -> None:
    engine = _engine()
    campaign = "econ" + uuid4().hex[:12]
    account = "acct" + uuid4().hex[:12]
    instruction = "direct_aapl_econ_cfl_" + uuid4().hex[:8]
    broker_order_id = "paperconf" + uuid4().hex[:8]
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
        first = run_lifecycle(
            order,
            _session(),
            _observed(account_id=account, observed_at=_NOW),
            ledger,
            now=_NOW,
            open_writer=open_conn,
            open_reader=open_conn,
            commit=commit,
            close=close,
            synthetic=_Ack(broker_order_id),
        )
        partial = reconcile_acknowledged_fill(
            order,
            ledger,
            now=_NOW + timedelta(seconds=1),
            open_writer=open_conn,
            open_reader=open_conn,
            commit=commit,
            close=close,
            observe_order=lambda _client: _observation(
                broker_id,
                broker_order_id,
                filled_qty="0.4",
                status="partially_filled",
                average="338.10",
                observed_at=_NOW + timedelta(seconds=1),
            ),
            digest=first.digest,
        )
        assert partial.reason == "RECONCILE_REQUIRED"
        with pytest.raises(GrantError) as caught:
            reconcile_acknowledged_fill(
                order,
                ledger,
                now=_NOW + timedelta(seconds=2),
                open_writer=open_conn,
                open_reader=open_conn,
                commit=commit,
                close=close,
                observe_order=lambda _client: _observation(
                    broker_id,
                    broker_order_id,
                    filled_qty="0.4",
                    status="partially_filled",
                    average="339.00",
                    observed_at=_NOW + timedelta(seconds=2),
                ),
                digest=first.digest,
            )
        assert caught.value.reason == "FILL_ECONOMICS_CONFLICT"
        with pytest.raises(GrantError) as regress:
            reconcile_acknowledged_fill(
                order,
                ledger,
                now=_NOW + timedelta(seconds=3),
                open_writer=open_conn,
                open_reader=open_conn,
                commit=commit,
                close=close,
                observe_order=lambda _client: _observation(
                    broker_id,
                    broker_order_id,
                    filled_qty="0.2",
                    status="partially_filled",
                    average="338.10",
                    observed_at=_NOW + timedelta(seconds=3),
                ),
                digest=first.digest,
            )
        assert regress.value.reason == "FILL_ECONOMICS_CONFLICT"
    finally:
        _cleanup(engine, created, [])
        engine.dispose()


def test_disposable_postgres_entry_and_exit_realized_pnl() -> None:
    engine = _engine()
    campaign = "econ" + uuid4().hex[:12]
    account = "acct" + uuid4().hex[:12]
    parent_instruction = "direct_aapl_econ_ent_" + uuid4().hex[:8]
    exit_instruction = "direct_aapl_econ_ext_" + uuid4().hex[:8]
    parent_broker = "paperent" + uuid4().hex[:8]
    exit_broker = "paperext" + uuid4().hex[:8]
    parent = approved_test_order(
        limit_price=Decimal("338"),
        campaign_id=campaign,
        account_id=account,
        session_id="sess-20261230",
        instruction_id=parent_instruction,
    )
    close_order = approved_test_order(
        limit_price=Decimal("340"),
        campaign_id=campaign,
        account_id=account,
        session_id="sess-20261230",
        instruction_id=exit_instruction,
        side="SELL",
    )
    parent_intent, _pid, parent_client = identities(parent, observed_at=_NOW)
    exit_intent, _eid, exit_client = identities(close_order, observed_at=_NOW)
    created = [parent_intent.intent_id, exit_intent.intent_id]
    ledger = IntegratedPaperLedger()

    def open_conn() -> object:
        return _open(engine)

    def commit(connection: object) -> None:
        connection.commit()  # type: ignore[attr-defined]

    def close(connection: object) -> None:
        connection.close()  # type: ignore[attr-defined]

    from tests.unit.test_alpaca_paper_close_only_sell import _context

    try:
        bought = run_lifecycle(
            parent,
            _session(),
            _observed(account_id=account, observed_at=_NOW),
            ledger,
            now=_NOW,
            open_writer=open_conn,
            open_reader=open_conn,
            commit=commit,
            close=close,
            synthetic=_ImmediateFill(parent_broker, "338.00"),
        )
        assert bought.reason == "FILL"
        sold = run_lifecycle(
            close_order,
            _session(),
            _observed(account_id=account, observed_at=_NOW, position=Decimal("1")),
            ledger,
            now=_NOW,
            open_writer=open_conn,
            open_reader=open_conn,
            commit=commit,
            close=close,
            synthetic=_ImmediateFill(exit_broker, "341.00"),
            close_context=_context(
                parent_instruction_id=parent_instruction,
                instruction_id=exit_instruction,
                account_id=account,
                campaign_id=campaign,
            ),
        )
        assert sold.reason == "FILL"
        reader = open_conn()
        try:
            entry = recover_terminal_economics(reader, parent_intent.intent_id, str(bought.digest))
            exit_econ = recover_terminal_economics(reader, exit_intent.intent_id, str(sold.digest))
        finally:
            close(reader)
        assert entry.filled_avg_price == "338"
        assert exit_econ.filled_avg_price == "341"
        del parent_client, exit_client
    finally:
        _cleanup(engine, created, [])
        engine.dispose()


def test_disposable_postgres_realized_pnl_requires_parent_binding(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _engine()
    campaign = "econ" + uuid4().hex[:12]
    account = "acct" + uuid4().hex[:12]
    parent_instruction = "direct_aapl_econ_pnl_p_" + uuid4().hex[:8]
    exit_instruction = "direct_aapl_econ_pnl_x_" + uuid4().hex[:8]
    parent = approved_test_order(
        limit_price=Decimal("338"),
        campaign_id=campaign,
        account_id=account,
        session_id="sess-20261230",
        instruction_id=parent_instruction,
    )
    close_order = approved_test_order(
        limit_price=Decimal("340"),
        campaign_id=campaign,
        account_id=account,
        session_id="sess-20261230",
        instruction_id=exit_instruction,
        side="SELL",
    )
    parent_intent, _pid, parent_client = identities(parent, observed_at=_NOW)
    exit_intent, _eid, exit_client = identities(close_order, observed_at=_NOW)
    created = [parent_intent.intent_id, exit_intent.intent_id]
    ledger = IntegratedPaperLedger()

    def open_conn() -> object:
        return _open(engine)

    def commit(connection: object) -> None:
        connection.commit()  # type: ignore[attr-defined]

    def close(connection: object) -> None:
        connection.close()  # type: ignore[attr-defined]

    from swingtrade.alpaca_paper_fill_economics import persist_authenticated_fill_economics
    from swingtrade.execution_ledger_paper import record_paper_outcome
    from swingtrade.execution_ledger_paper_close import record_verified_close_intent
    from tests.unit.test_paper_close_capacity_economics import _request

    monkeypatch.setattr(
        "swingtrade.execution_ledger_paper_close.CLOSE_CAPACITY_POLICY_ACCEPTED",
        True,
    )
    try:
        writer = open_conn()
        try:
            admitted = ledger.record_intent(
                writer,
                parent_intent,
                event_id="event_pnl_parent",
                admission_ceiling=3,
                campaign_ceiling=8,
            )
            record_paper_outcome(
                writer,
                parent_intent.intent_id,
                "FILL",
                event_id="event_pnl_parent_fill",
                fill_quantity=Decimal("1"),
                broker_order_id="brkparentpnl1",
                broker_status="filled",
                observed_at="2026-12-30T15:00:00Z",
            )
            persist_authenticated_fill_economics(
                writer,
                order=parent,
                intent=parent_intent,
                digest=admitted.digest,
                observation=_observation(
                    parent_client,
                    "brkparentpnl1",
                    filled_qty="1",
                    status="filled",
                    average="338.00",
                    observed_at=_NOW,
                ),
                broker_client_order_id=parent_client,
                observed_at=_NOW,
            )
            close_admission = record_verified_close_intent(
                writer,
                _request(
                    parent_intent,
                    admitted.digest,
                    exit_intent,
                    parent_broker_order_id="brkparentpnl1",
                    filled_quantity=Decimal("1"),
                    broker_identity="brkparentpnl1",
                ),
                event_id="event_pnl_close",
            )
            persist_authenticated_fill_economics(
                writer,
                order=close_order,
                intent=exit_intent,
                digest=close_admission.digest,
                observation=_observation(
                    exit_client,
                    "brkexitpnl01",
                    filled_qty="1",
                    status="filled",
                    average="341.00",
                    observed_at=_NOW,
                    side="sell",
                ),
                broker_client_order_id=exit_client,
                observed_at=_NOW,
            )
            commit(writer)
        finally:
            close(writer)
        reader = open_conn()
        try:
            recovered = recover_terminal_economics(
                reader, exit_intent.intent_id, close_admission.digest
            )
        finally:
            close(reader)
        assert recovered.filled_avg_price == "341"
        assert recovered.realized_pnl == "3"
    finally:
        _cleanup(engine, created, [])
        engine.dispose()
