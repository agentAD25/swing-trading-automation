"""Disposable PostgreSQL authenticated close-capacity producer checks."""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from swingtrade.alpaca_paper_close_capacity_producer import persist_authenticated_broker_receipts
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import (
    IntegratedPaperLedger,
    SessionFacts,
    approved_test_order,
    identities,
    reconcile_acknowledged_fill,
    run_lifecycle,
)
from swingtrade.alpaca_paper_observations import parse_individual_order
from swingtrade.execution_ledger_paper_close import (
    _latest_child,
    _latest_nested,
    recover_close_capacity,
    require_close_capacity_reconciled,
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
    reason="NOT_RUN: disposable PostgreSQL close-capacity producer requires an explicit grant.",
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


def _session() -> SessionFacts:
    return SessionFacts(
        attested=True,
        windows_identity_ok=True,
        signed_campaign_ok=True,
        started_at=_NOW,
        runtime_role_certified=True,
    )


def _legs(
    *,
    stop_status: str = "new",
    stop_fill: str = "0",
    target_status: str = "held",
    target_fill: str = "0",
    stop_id: str = "brkstop001",
    target_id: str = "brktgt0001",
    stop_qty: str = "1",
    target_qty: str = "1",
) -> list[dict[str, str]]:
    return [
        {
            "id": stop_id,
            "client_order_id": "lane2childstop0001",
            "symbol": "AAPL",
            "side": "sell",
            "type": "stop",
            "qty": stop_qty,
            "filled_qty": stop_fill,
            "status": stop_status,
        },
        {
            "id": target_id,
            "client_order_id": "lane2childtgt00001",
            "symbol": "AAPL",
            "side": "sell",
            "type": "limit",
            "qty": target_qty,
            "filled_qty": target_fill,
            "status": target_status,
        },
    ]


def _observation(
    *,
    client_order_id: str,
    broker_order_id: str,
    campaign_id: str,
    account_id: str,
    filled_qty: str,
    status: str,
    observed_at: datetime,
    average: str | None = "338.10",
    order_class: str = "bracket",
    legs: list[dict[str, str]] | None = None,
    account_override: str | None = None,
    campaign_override: str | None = None,
):
    body: dict[str, object] = {
        "id": broker_order_id,
        "client_order_id": client_order_id,
        "symbol": "AAPL",
        "side": "buy",
        "type": "limit",
        "time_in_force": "day",
        "qty": "1",
        "filled_qty": filled_qty,
        "status": status,
        "order_class": order_class,
        "created_at": "2026-12-30T14:59:00Z",
        "updated_at": observed_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    if Decimal(filled_qty) > 0:
        body["filled_at"] = observed_at.strftime("%Y-%m-%dT%H:%M:%SZ")
        if average is not None:
            body["filled_avg_price"] = average
    if legs is not None:
        body["legs"] = legs
    return parse_individual_order(
        body,
        route="order_client",
        lookup_identity=client_order_id,
        observed_at=observed_at,
        session_id="sess-20261230",
        campaign_id=campaign_override or campaign_id,
        account_id=account_override or account_id,
    )


def _admit_ack(engine, order, broker_order_id: str):
    ledger = IntegratedPaperLedger()

    def open_conn() -> object:
        return _open(engine)

    def commit(connection: object) -> None:
        connection.commit()  # type: ignore[attr-defined]

    def close(connection: object) -> None:
        connection.close()  # type: ignore[attr-defined]

    first = run_lifecycle(
        order,
        _session(),
        _observed(account_id=order.account_id, observed_at=_NOW),
        ledger,
        now=_NOW,
        open_writer=open_conn,
        open_reader=open_conn,
        commit=commit,
        close=close,
        synthetic=_Ack(broker_order_id),
    )
    assert first.reason == "ACKNOWLEDGED"
    return ledger, first, open_conn, commit, close


def test_authenticated_parent_ack_does_not_infer_fill(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "swingtrade.execution_ledger_paper_close.CLOSE_CAPACITY_POLICY_ACCEPTED", True
    )
    engine = _engine()
    campaign = "rcp" + uuid4().hex[:12]
    account = "acct" + uuid4().hex[:12]
    broker_order_id = "paperack" + uuid4().hex[:8]
    order = approved_test_order(
        limit_price=Decimal("338"),
        campaign_id=campaign,
        account_id=account,
        session_id="sess-20261230",
        instruction_id="direct_aapl_rcp_ack_" + uuid4().hex[:8],
    )
    intent, _identity, _broker_id = identities(order, observed_at=_NOW)
    created = [intent.intent_id]
    try:
        _admit_ack(engine, order, broker_order_id)
        reader = _open(engine)
        try:
            assert _latest_child(reader, intent.intent_id, "brkstop001") is None
        finally:
            reader.close()  # type: ignore[attr-defined]
    finally:
        _cleanup(engine, created, [])
        engine.dispose()


def test_partial_parent_fill_does_not_bind_children(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "swingtrade.execution_ledger_paper_close.CLOSE_CAPACITY_POLICY_ACCEPTED", True
    )
    engine = _engine()
    campaign = "rcp" + uuid4().hex[:12]
    account = "acct" + uuid4().hex[:12]
    broker_order_id = "paperprt" + uuid4().hex[:8]
    order = approved_test_order(
        limit_price=Decimal("338"),
        campaign_id=campaign,
        account_id=account,
        session_id="sess-20261230",
        instruction_id="direct_aapl_rcp_prt_" + uuid4().hex[:8],
    )
    intent, _identity, broker_id = identities(order, observed_at=_NOW)
    created = [intent.intent_id]
    try:
        ledger, first, open_conn, commit, close = _admit_ack(engine, order, broker_order_id)
        partial = reconcile_acknowledged_fill(
            order,
            ledger,
            now=_NOW + timedelta(seconds=1),
            open_writer=open_conn,
            open_reader=open_conn,
            commit=commit,
            close=close,
            observe_order=lambda _client: _observation(
                client_order_id=broker_id,
                broker_order_id=broker_order_id,
                campaign_id=campaign,
                account_id=account,
                filled_qty="0.4",
                status="partially_filled",
                observed_at=_NOW + timedelta(seconds=1),
                legs=_legs(),
            ),
            digest=first.digest,
        )
        assert partial.reason == "RECONCILE_REQUIRED"
        reader = open_conn()
        try:
            assert _latest_child(reader, intent.intent_id, "brkstop001") is None
            economics = recover_terminal_economics(reader, intent.intent_id, str(first.digest))
        finally:
            close(reader)
        assert economics.cumulative_fill_quantity == "0.4"
    finally:
        _cleanup(engine, created, [])
        engine.dispose()


def _fill_with_legs(engine, monkeypatch, **leg_overrides):
    monkeypatch.setattr(
        "swingtrade.execution_ledger_paper_close.CLOSE_CAPACITY_POLICY_ACCEPTED", True
    )
    campaign = "rcp" + uuid4().hex[:12]
    account = "acct" + uuid4().hex[:12]
    broker_order_id = "paperfil" + uuid4().hex[:8]
    order = approved_test_order(
        limit_price=Decimal("338"),
        campaign_id=campaign,
        account_id=account,
        session_id="sess-20261230",
        instruction_id="direct_aapl_rcp_fil_" + uuid4().hex[:8],
    )
    intent, _identity, broker_id = identities(order, observed_at=_NOW)
    ledger, first, open_conn, commit, close = _admit_ack(engine, order, broker_order_id)
    filled = reconcile_acknowledged_fill(
        order,
        ledger,
        now=_NOW + timedelta(seconds=2),
        open_writer=open_conn,
        open_reader=open_conn,
        commit=commit,
        close=close,
        observe_order=lambda _client: _observation(
            client_order_id=broker_id,
            broker_order_id=broker_order_id,
            campaign_id=campaign,
            account_id=account,
            filled_qty="1",
            status="filled",
            observed_at=_NOW + timedelta(seconds=2),
            legs=_legs(**leg_overrides),
        ),
        digest=first.digest,
    )
    return (
        order,
        intent,
        broker_id,
        broker_order_id,
        campaign,
        account,
        ledger,
        first,
        filled,
        open_conn,
        commit,
        close,
    )


def test_complete_parent_fill_persists_nested_children(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = _engine()
    created: list[str] = []
    try:
        (
            _order,
            intent,
            _broker_id,
            broker_order_id,
            _campaign,
            _account,
            _ledger,
            first,
            filled,
            open_conn,
            _commit,
            close,
        ) = _fill_with_legs(engine, monkeypatch)
        created.append(intent.intent_id)
        assert filled.reason == "FILL"
        assert filled.submit_calls == 0
        reader = open_conn()
        try:
            stop = _latest_child(reader, intent.intent_id, "brkstop001")
            target = _latest_child(reader, intent.intent_id, "brktgt0001")
            nested = _latest_nested(reader, intent.intent_id, "")
            economics = recover_terminal_economics(reader, intent.intent_id, str(first.digest))
        finally:
            close(reader)
        assert stop is not None and target is not None
        assert nested is not None
        assert nested["order_class"] == "bracket"
        assert nested["parent_broker_order_id"] == broker_order_id
        assert economics.cumulative_fill_quantity == "1"
        assert economics.filled_avg_price == "338.1"
    finally:
        _cleanup(engine, created, [])
        engine.dispose()


def test_native_oco_identity_and_coverage(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = _engine()
    created: list[str] = []
    try:
        monkeypatch.setattr(
            "swingtrade.execution_ledger_paper_close.CLOSE_CAPACITY_POLICY_ACCEPTED", True
        )
        campaign = "rcp" + uuid4().hex[:12]
        account = "acct" + uuid4().hex[:12]
        broker_order_id = "paperoco" + uuid4().hex[:8]
        order = approved_test_order(
            limit_price=Decimal("338"),
            campaign_id=campaign,
            account_id=account,
            session_id="sess-20261230",
            instruction_id="direct_aapl_rcp_oco_" + uuid4().hex[:8],
        )
        intent, _identity, broker_id = identities(order, observed_at=_NOW)
        created.append(intent.intent_id)
        ledger, first, open_conn, commit, close = _admit_ack(engine, order, broker_order_id)
        filled = reconcile_acknowledged_fill(
            order,
            ledger,
            now=_NOW + timedelta(seconds=2),
            open_writer=open_conn,
            open_reader=open_conn,
            commit=commit,
            close=close,
            observe_order=lambda _client: _observation(
                client_order_id=broker_id,
                broker_order_id=broker_order_id,
                campaign_id=campaign,
                account_id=account,
                filled_qty="1",
                status="filled",
                observed_at=_NOW + timedelta(seconds=2),
                legs=_legs(target_status="new"),
                order_class="oco",
            ),
            digest=first.digest,
        )
        assert filled.reason == "FILL"
        reader = open_conn()
        try:
            nested = _latest_nested(reader, intent.intent_id, broker_order_id)
        finally:
            close(reader)
        assert nested is not None
        assert nested["order_class"] == "oco"
        assert nested["coverage_group"] == broker_order_id
        assert nested["child_broker_order_ids"] == ["brkstop001", "brktgt0001"]
    finally:
        _cleanup(engine, created, [])
        engine.dispose()


def test_partial_child_fill_stop_target_and_sibling_cancel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _engine()
    created: list[str] = []
    try:
        (
            order,
            intent,
            broker_id,
            broker_order_id,
            campaign,
            account,
            ledger,
            first,
            filled,
            open_conn,
            commit,
            close,
        ) = _fill_with_legs(engine, monkeypatch, stop_status="partially_filled", stop_fill="0.4")
        created.append(intent.intent_id)
        assert filled.reason == "FILL"
        reader = open_conn()
        try:
            partial = _latest_child(reader, intent.intent_id, "brkstop001")
        finally:
            close(reader)
        assert partial is not None
        assert partial["fill_quantity"] == "0.4"
        stop_filled = reconcile_acknowledged_fill(
            order,
            ledger,
            now=_NOW + timedelta(seconds=3),
            open_writer=open_conn,
            open_reader=open_conn,
            commit=commit,
            close=close,
            observe_order=lambda _client: _observation(
                client_order_id=broker_id,
                broker_order_id=broker_order_id,
                campaign_id=campaign,
                account_id=account,
                filled_qty="1",
                status="filled",
                observed_at=_NOW + timedelta(seconds=3),
                legs=_legs(stop_status="filled", stop_fill="1", target_status="canceled"),
            ),
            digest=first.digest,
        )
        assert stop_filled.reason == "FILL"
        assert stop_filled.submit_calls == 0
        reader = open_conn()
        try:
            stop = _latest_child(reader, intent.intent_id, "brkstop001")
            target = _latest_child(reader, intent.intent_id, "brktgt0001")
        finally:
            close(reader)
        assert stop is not None and stop["broker_status"] == "filled"
        assert target is not None and target["broker_status"] == "canceled"
    finally:
        _cleanup(engine, created, [])
        engine.dispose()


def test_target_fulfillment(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = _engine()
    created: list[str] = []
    try:
        (
            order,
            intent,
            broker_id,
            broker_order_id,
            campaign,
            account,
            ledger,
            first,
            filled,
            open_conn,
            commit,
            close,
        ) = _fill_with_legs(engine, monkeypatch)
        created.append(intent.intent_id)
        assert filled.reason == "FILL"
        done = reconcile_acknowledged_fill(
            order,
            ledger,
            now=_NOW + timedelta(seconds=3),
            open_writer=open_conn,
            open_reader=open_conn,
            commit=commit,
            close=close,
            observe_order=lambda _client: _observation(
                client_order_id=broker_id,
                broker_order_id=broker_order_id,
                campaign_id=campaign,
                account_id=account,
                filled_qty="1",
                status="filled",
                observed_at=_NOW + timedelta(seconds=3),
                legs=_legs(stop_status="canceled", target_status="filled", target_fill="1"),
            ),
            digest=first.digest,
        )
        assert done.reason == "FILL"
        reader = open_conn()
        try:
            target = _latest_child(reader, intent.intent_id, "brktgt0001")
            stop = _latest_child(reader, intent.intent_id, "brkstop001")
        finally:
            close(reader)
        assert target is not None and target["broker_status"] == "filled"
        assert stop is not None and stop["broker_status"] == "canceled"
    finally:
        _cleanup(engine, created, [])
        engine.dispose()


def test_cancellation_request_is_not_confirmation(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = _engine()
    created: list[str] = []
    try:
        (
            order,
            intent,
            broker_id,
            broker_order_id,
            campaign,
            account,
            ledger,
            first,
            filled,
            open_conn,
            commit,
            close,
        ) = _fill_with_legs(engine, monkeypatch)
        created.append(intent.intent_id)
        assert filled.reason == "FILL"
        reconcile_acknowledged_fill(
            order,
            ledger,
            now=_NOW + timedelta(seconds=3),
            open_writer=open_conn,
            open_reader=open_conn,
            commit=commit,
            close=close,
            observe_order=lambda _client: _observation(
                client_order_id=broker_id,
                broker_order_id=broker_order_id,
                campaign_id=campaign,
                account_id=account,
                filled_qty="1",
                status="filled",
                observed_at=_NOW + timedelta(seconds=3),
                legs=_legs(stop_status="pending_cancel", target_status="new"),
            ),
            digest=first.digest,
        )
        reader = open_conn()
        try:
            stop = _latest_child(reader, intent.intent_id, "brkstop001")
        finally:
            close(reader)
        assert stop is not None
        assert stop["broker_status"] == "unknown"
        assert stop["broker_status"] != "canceled"
    finally:
        _cleanup(engine, created, [])
        engine.dispose()


def test_late_fill_after_cancellation_freezes(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = _engine()
    created: list[str] = []
    try:
        (
            order,
            intent,
            broker_id,
            broker_order_id,
            campaign,
            account,
            ledger,
            first,
            filled,
            open_conn,
            commit,
            close,
        ) = _fill_with_legs(engine, monkeypatch, stop_status="canceled")
        created.append(intent.intent_id)
        assert filled.reason == "FILL"
        with pytest.raises(GrantError) as caught:
            reconcile_acknowledged_fill(
                order,
                ledger,
                now=_NOW + timedelta(seconds=3),
                open_writer=open_conn,
                open_reader=open_conn,
                commit=commit,
                close=close,
                observe_order=lambda _client: _observation(
                    client_order_id=broker_id,
                    broker_order_id=broker_order_id,
                    campaign_id=campaign,
                    account_id=account,
                    filled_qty="1",
                    status="filled",
                    observed_at=_NOW + timedelta(seconds=3),
                    legs=_legs(stop_status="filled", stop_fill="1", target_status="canceled"),
                ),
                digest=first.digest,
            )
        assert caught.value.reason == "CLOSE_CAPACITY_CONFLICT"
        reader = open_conn()
        try:
            stop = _latest_child(reader, intent.intent_id, "brkstop001")
        finally:
            close(reader)
        assert stop is not None
        assert Decimal(str(stop["fill_quantity"])) == Decimal("1")
        reader = open_conn()
        try:
            freeze = reader.execute(  # type: ignore[attr-defined]
                text(
                    "SELECT COUNT(*) FROM idempotency_records "
                    "WHERE key LIKE :prefix"
                ),
                {"prefix": f"v1:paper_cfrz:{intent.intent_id}:%"},
            ).scalar()
            view = require_close_capacity_reconciled(
                reader, intent.intent_id, str(first.digest)
            )
        finally:
            close(reader)
        assert freeze == 1
        assert view.authorizes_submission is False
    finally:
        _cleanup(engine, created, [])
        engine.dispose()


def test_reduced_sibling_quantity_after_authenticated_fill(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _engine()
    created: list[str] = []
    try:
        (
            order,
            intent,
            broker_id,
            broker_order_id,
            campaign,
            account,
            ledger,
            first,
            filled,
            open_conn,
            commit,
            close,
        ) = _fill_with_legs(engine, monkeypatch)
        created.append(intent.intent_id)
        assert filled.reason == "FILL"
        reduced = reconcile_acknowledged_fill(
            order,
            ledger,
            now=_NOW + timedelta(seconds=3),
            open_writer=open_conn,
            open_reader=open_conn,
            commit=commit,
            close=close,
            observe_order=lambda _client: _observation(
                client_order_id=broker_id,
                broker_order_id=broker_order_id,
                campaign_id=campaign,
                account_id=account,
                filled_qty="1",
                status="filled",
                observed_at=_NOW + timedelta(seconds=3),
                legs=_legs(
                    stop_status="new",
                    stop_qty="0.6",
                    target_status="partially_filled",
                    target_fill="0.4",
                    target_qty="1",
                ),
            ),
            digest=first.digest,
        )
        assert reduced.reason == "FILL"
        assert reduced.submit_calls == 0
        reader = open_conn()
        try:
            stop = _latest_child(reader, intent.intent_id, "brkstop001")
            target = _latest_child(reader, intent.intent_id, "brktgt0001")
        finally:
            close(reader)
        assert stop is not None and stop["quantity"] == "0.6"
        assert target is not None and target["fill_quantity"] == "0.4"
    finally:
        _cleanup(engine, created, [])
        engine.dispose()


def test_pool_exhaustion_late_fill_freeze_survives_rollback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sqlalchemy.pool import QueuePool

    engine = _engine()
    created: list[str] = []
    pooled = None
    try:
        (
            order,
            intent,
            broker_id,
            broker_order_id,
            campaign,
            account,
            _ledger,
            first,
            filled,
            open_conn,
            _commit,
            close,
        ) = _fill_with_legs(engine, monkeypatch, stop_status="canceled")
        created.append(intent.intent_id)
        assert filled.reason == "FILL"
        pooled = create_engine(
            "postgresql+psycopg://postgres@127.0.0.1:55433/swingtrade_receipt_test",
            poolclass=QueuePool,
            pool_size=1,
            max_overflow=0,
            pool_timeout=2,
        )
        writer = pooled.connect()
        try:
            writer.begin()
            with pytest.raises(GrantError) as caught:
                persist_authenticated_broker_receipts(
                    writer,
                    order=order,
                    intent=intent,
                    digest=str(first.digest),
                    observation=_observation(
                        client_order_id=broker_id,
                        broker_order_id=broker_order_id,
                        campaign_id=campaign,
                        account_id=account,
                        filled_qty="1",
                        status="filled",
                        observed_at=_NOW + timedelta(seconds=3),
                        legs=_legs(
                            stop_status="filled",
                            stop_fill="1",
                            target_status="canceled",
                        ),
                    ),
                    broker_client_order_id=broker_id,
                )
            assert caught.value.reason == "CLOSE_CAPACITY_CONFLICT"
            writer.rollback()
        finally:
            writer.close()
        reader = open_conn()
        try:
            freeze = reader.execute(  # type: ignore[attr-defined]
                text(
                    "SELECT COUNT(*) FROM idempotency_records "
                    "WHERE key LIKE :prefix"
                ),
                {"prefix": f"v1:paper_cfrz:{intent.intent_id}:%"},
            ).scalar()
            recovered = recover_close_capacity(
                reader, intent.intent_id, str(first.digest)
            )
        finally:
            close(reader)
        assert freeze == 1
        assert recovered.authorizes_submission is False
    finally:
        if pooled is not None:
            pooled.dispose()
        _cleanup(engine, created, [])
        engine.dispose()


def test_duplicate_observations_are_idempotent(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = _engine()
    created: list[str] = []
    try:
        (
            order,
            intent,
            broker_id,
            broker_order_id,
            campaign,
            account,
            ledger,
            first,
            filled,
            open_conn,
            commit,
            close,
        ) = _fill_with_legs(engine, monkeypatch)
        created.append(intent.intent_id)
        replay = reconcile_acknowledged_fill(
            order,
            ledger,
            now=_NOW + timedelta(seconds=2),
            open_writer=open_conn,
            open_reader=open_conn,
            commit=commit,
            close=close,
            observe_order=lambda _client: _observation(
                client_order_id=broker_id,
                broker_order_id=broker_order_id,
                campaign_id=campaign,
                account_id=account,
                filled_qty="1",
                status="filled",
                observed_at=_NOW + timedelta(seconds=2),
                legs=_legs(),
            ),
            digest=first.digest,
        )
        assert replay.reason == "FILL"
        assert replay.submit_calls == 0
        reader = open_conn()
        try:
            stop = _latest_child(reader, intent.intent_id, "brkstop001")
        finally:
            close(reader)
        assert stop is not None
    finally:
        _cleanup(engine, created, [])
        engine.dispose()


def test_conflicting_child_identities_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = _engine()
    created: list[str] = []
    try:
        (
            order,
            intent,
            broker_id,
            broker_order_id,
            campaign,
            account,
            ledger,
            first,
            filled,
            open_conn,
            commit,
            close,
        ) = _fill_with_legs(engine, monkeypatch)
        created.append(intent.intent_id)
        with pytest.raises(GrantError) as caught:
            reconcile_acknowledged_fill(
                order,
                ledger,
                now=_NOW + timedelta(seconds=3),
                open_writer=open_conn,
                open_reader=open_conn,
                commit=commit,
                close=close,
                observe_order=lambda _client: _observation(
                    client_order_id=broker_id,
                    broker_order_id=broker_order_id,
                    campaign_id=campaign,
                    account_id=account,
                    filled_qty="1",
                    status="filled",
                    observed_at=_NOW + timedelta(seconds=3),
                    legs=_legs(stop_id="brkstop999"),
                ),
                digest=first.digest,
            )
        assert caught.value.reason == "CLOSE_CAPACITY_CONFLICT"
    finally:
        _cleanup(engine, created, [])
        engine.dispose()


def test_forged_caller_receipts_are_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "swingtrade.execution_ledger_paper_close.CLOSE_CAPACITY_POLICY_ACCEPTED", True
    )
    engine = _engine()
    campaign = "rcp" + uuid4().hex[:12]
    account = "acct" + uuid4().hex[:12]
    broker_order_id = "paperfrg" + uuid4().hex[:8]
    order = approved_test_order(
        limit_price=Decimal("338"),
        campaign_id=campaign,
        account_id=account,
        session_id="sess-20261230",
        instruction_id="direct_aapl_rcp_frg_" + uuid4().hex[:8],
    )
    intent, _identity, broker_id = identities(order, observed_at=_NOW)
    created = [intent.intent_id]
    try:
        ledger, first, open_conn, commit, close = _admit_ack(engine, order, broker_order_id)
        filled = reconcile_acknowledged_fill(
            order,
            ledger,
            now=_NOW + timedelta(seconds=2),
            open_writer=open_conn,
            open_reader=open_conn,
            commit=commit,
            close=close,
            observe_order=lambda _client: _observation(
                client_order_id=broker_id,
                broker_order_id=broker_order_id,
                campaign_id=campaign,
                account_id=account,
                filled_qty="1",
                status="filled",
                observed_at=_NOW + timedelta(seconds=2),
            ),
            digest=first.digest,
        )
        assert filled.reason == "FILL"
        writer = open_conn()
        try:
            with pytest.raises(GrantError) as caught:
                persist_authenticated_broker_receipts(
                    writer,
                    order=order,
                    intent=intent,
                    digest=str(first.digest),
                    observation={
                        "id": broker_order_id,
                        "client_order_id": broker_id,
                        "status": "filled",
                        "legs": _legs(),
                    },
                    broker_client_order_id=broker_id,
                )
            assert caught.value.reason == "BROKER_EVIDENCE_REQUIRED"
        finally:
            close(writer)
        reader = open_conn()
        try:
            assert _latest_child(reader, intent.intent_id, "brkstop001") is None
        finally:
            close(reader)
    finally:
        _cleanup(engine, created, [])
        engine.dispose()


def test_cross_campaign_evidence_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "swingtrade.execution_ledger_paper_close.CLOSE_CAPACITY_POLICY_ACCEPTED", True
    )
    engine = _engine()
    campaign = "rcp" + uuid4().hex[:12]
    account = "acct" + uuid4().hex[:12]
    broker_order_id = "papercmp" + uuid4().hex[:8]
    order = approved_test_order(
        limit_price=Decimal("338"),
        campaign_id=campaign,
        account_id=account,
        session_id="sess-20261230",
        instruction_id="direct_aapl_rcp_cmp_" + uuid4().hex[:8],
    )
    intent, _identity, broker_id = identities(order, observed_at=_NOW)
    created = [intent.intent_id]
    try:
        ledger, first, open_conn, commit, close = _admit_ack(engine, order, broker_order_id)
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
                    client_order_id=broker_id,
                    broker_order_id=broker_order_id,
                    campaign_id=campaign,
                    account_id=account,
                    filled_qty="1",
                    status="filled",
                    observed_at=_NOW + timedelta(seconds=2),
                    legs=_legs(),
                    campaign_override="other-campaign",
                ),
                digest=first.digest,
            )
        assert caught.value.reason == "BROKER_IDENTITY_CONFLICT"
    finally:
        _cleanup(engine, created, [])
        engine.dispose()


def test_unknown_provider_response_does_not_resubmit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "swingtrade.execution_ledger_paper_close.CLOSE_CAPACITY_POLICY_ACCEPTED", True
    )
    engine = _engine()
    campaign = "rcp" + uuid4().hex[:12]
    account = "acct" + uuid4().hex[:12]
    broker_order_id = "paperunk" + uuid4().hex[:8]
    order = approved_test_order(
        limit_price=Decimal("338"),
        campaign_id=campaign,
        account_id=account,
        session_id="sess-20261230",
        instruction_id="direct_aapl_rcp_unk_" + uuid4().hex[:8],
    )
    intent, _identity, _broker_id = identities(order, observed_at=_NOW)
    created = [intent.intent_id]
    try:
        ledger, first, open_conn, commit, close = _admit_ack(engine, order, broker_order_id)
        unknown = reconcile_acknowledged_fill(
            order,
            ledger,
            now=_NOW + timedelta(seconds=1),
            open_writer=open_conn,
            open_reader=open_conn,
            commit=commit,
            close=close,
            observe_order=lambda _client: (_ for _ in ()).throw(GrantError("ORDER_UNCONFIRMED")),
            digest=first.digest,
        )
        assert unknown.reason == "RECONCILE_REQUIRED"
        assert unknown.submit_calls == 0
    finally:
        _cleanup(engine, created, [])
        engine.dispose()


def test_fresh_process_reconstruction_and_rollback(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = _engine()
    created: list[str] = []
    try:
        (
            order,
            intent,
            broker_id,
            broker_order_id,
            campaign,
            account,
            ledger,
            first,
            filled,
            open_conn,
            commit,
            close,
        ) = _fill_with_legs(engine, monkeypatch)
        created.append(intent.intent_id)
        writer = open_conn()
        try:
            persist_authenticated_broker_receipts(
                writer,
                order=order,
                intent=intent,
                digest=str(first.digest),
                observation=_observation(
                    client_order_id=broker_id,
                    broker_order_id=broker_order_id,
                    campaign_id=campaign,
                    account_id=account,
                    filled_qty="1",
                    status="filled",
                    observed_at=_NOW + timedelta(seconds=4),
                    legs=_legs(stop_status="new", target_status="new"),
                ),
                broker_client_order_id=broker_id,
            )
            writer.rollback()  # type: ignore[attr-defined]
        finally:
            close(writer)
        reader = open_conn()
        try:
            stop = _latest_child(reader, intent.intent_id, "brkstop001")
            economics = recover_terminal_economics(reader, intent.intent_id, str(first.digest))
        finally:
            close(reader)
        assert stop is not None
        assert stop["observed_at"] == "2026-12-30T15:00:02Z"
        assert economics.cumulative_fill_quantity == "1"
        replay = reconcile_acknowledged_fill(
            order,
            ledger,
            now=_NOW + timedelta(seconds=5),
            open_writer=open_conn,
            open_reader=open_conn,
            commit=commit,
            close=close,
            observe_order=lambda _client: _observation(
                client_order_id=broker_id,
                broker_order_id=broker_order_id,
                campaign_id=campaign,
                account_id=account,
                filled_qty="1",
                status="filled",
                observed_at=_NOW + timedelta(seconds=2),
                legs=_legs(),
            ),
            digest=first.digest,
        )
        assert replay.reason == "FILL"
        assert replay.submit_calls == 0
    finally:
        _cleanup(engine, created, [])
        engine.dispose()


def test_scheduled_published_reconcile_persists_nested_receipts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "swingtrade.execution_ledger_paper_close.CLOSE_CAPACITY_POLICY_ACCEPTED", True
    )
    engine = _engine()
    campaign = "rcp" + uuid4().hex[:12]
    account = "acct" + uuid4().hex[:12]
    instruction = "direct_aapl_rcp_sch_" + uuid4().hex[:8]
    broker_order_id = "papersch" + uuid4().hex[:8]
    order = approved_test_order(
        limit_price=Decimal("338"),
        campaign_id=campaign,
        account_id=account,
        session_id="sess-20261230",
        instruction_id=instruction,
    )
    intent, _identity, broker_id = identities(order, observed_at=_NOW)
    created = [intent.intent_id]
    try:
        _admit_ack(engine, order, broker_order_id)
        grant = type("G", (), {"grant_id": campaign, "account_id": account})()

        def open_prod() -> object:
            return _open(engine)

        def commit_prod(connection: object) -> None:
            connection.commit()  # type: ignore[attr-defined]

        def close_prod(connection: object) -> None:
            connection.close()  # type: ignore[attr-defined]

        monkeypatch.setattr(
            "swingtrade.alpaca_paper_operational_release.load_published_release",
            lambda: (
                {
                    "instruction_id": instruction,
                    "order_type": "LIMIT",
                    "limit_price": "338",
                    "quantity": "1",
                    "side": "BUY",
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
            open_prod,
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_acceptance_cli.production_commit",
            commit_prod,
        )
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_acceptance_cli.production_close",
            close_prod,
        )
        from swingtrade.alpaca_paper_production_runtime import (
            reconcile_published_acknowledged_fill,
        )

        result = reconcile_published_acknowledged_fill(
            now=_NOW + timedelta(seconds=2),
            observe_order=lambda _client: _observation(
                client_order_id=broker_id,
                broker_order_id=broker_order_id,
                campaign_id=campaign,
                account_id=account,
                filled_qty="1",
                status="filled",
                observed_at=_NOW + timedelta(seconds=2),
                legs=_legs(target_status="new"),
            ),
        )
        assert result is not None
        assert result["reason"] == "FILL"
        assert result["submit_calls"] == 0
        assert result["live"] == "DENIED"
        reader = open_prod()
        try:
            stop = _latest_child(reader, intent.intent_id, "brkstop001")
            nested = _latest_nested(reader, intent.intent_id, "")
        finally:
            close_prod(reader)
        assert stop is not None
        assert nested is not None
    finally:
        _cleanup(engine, created, [])
        engine.dispose()


def test_policy_denied_receipts_preserve_parent_fill() -> None:
    engine = _engine()
    campaign = "rcp" + uuid4().hex[:12]
    account = "acct" + uuid4().hex[:12]
    broker_order_id = "paperden" + uuid4().hex[:8]
    order = approved_test_order(
        limit_price=Decimal("338"),
        campaign_id=campaign,
        account_id=account,
        session_id="sess-20261230",
        instruction_id="direct_aapl_rcp_den_" + uuid4().hex[:8],
    )
    intent, _identity, broker_id = identities(order, observed_at=_NOW)
    created = [intent.intent_id]
    try:
        ledger, first, open_conn, commit, close = _admit_ack(engine, order, broker_order_id)
        filled = reconcile_acknowledged_fill(
            order,
            ledger,
            now=_NOW + timedelta(seconds=2),
            open_writer=open_conn,
            open_reader=open_conn,
            commit=commit,
            close=close,
            observe_order=lambda _client: _observation(
                client_order_id=broker_id,
                broker_order_id=broker_order_id,
                campaign_id=campaign,
                account_id=account,
                filled_qty="1",
                status="filled",
                observed_at=_NOW + timedelta(seconds=2),
                legs=_legs(),
            ),
            digest=first.digest,
        )
        assert filled.reason == "FILL"
        reader = open_conn()
        try:
            assert _latest_child(reader, intent.intent_id, "brkstop001") is None
            economics = recover_terminal_economics(reader, intent.intent_id, str(first.digest))
        finally:
            close(reader)
        assert economics.cumulative_fill_quantity == "1"
    finally:
        _cleanup(engine, created, [])
        engine.dispose()
