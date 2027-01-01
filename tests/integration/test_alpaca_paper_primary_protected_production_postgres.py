"""Primary protected production path on disposable PostgreSQL.

Operational PostgreSQL is refused. Only HTTPS and protected OS boundaries
are replaced. The production dispatcher and lifecycle stay real.
"""

from __future__ import annotations

import json
import os
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest

from swingtrade.alpaca_paper_close_only import require_authenticated_remaining_close
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import consume_executable_statsedge, identities
from swingtrade.alpaca_paper_observations import parse_individual_order
from swingtrade.alpaca_paper_production_runtime import (
    discover_unattended_statsedge_instruction,
    dispatch_production,
    reconcile_published_acknowledged_fill,
)
from swingtrade.alpaca_paper_statsedge_consumer import instruction_from_forward_handoff
from swingtrade.execution_ledger_paper_close import _latest_child, _latest_nested
from tests.integration.test_alpaca_paper_mixed_history_postgres import (
    DISPOSABLE_ENV,
    DISPOSABLE_PORT,
    DISPOSABLE_SID,
    OPERATIONAL_SID,
    _cleanup,
    _engine,
    _open,
)
from tests.unit.test_alpaca_paper_lifecycle import _NOW
from tests.unit.test_alpaca_paper_statsedge_unattended_production import (
    _packet,
    _write_grant,
)
from tests.unit.test_alpaca_paper_unattended_runtime import _policy

pytestmark = pytest.mark.skipif(
    os.environ.get(DISPOSABLE_ENV) != "1",
    reason="NOT_RUN: disposable PostgreSQL primary protected path requires an explicit grant.",
)


def _legs(*, stop_status: str = "new", target_status: str = "held") -> list[dict[str, str]]:
    return [
        {
            "id": "brkstop001",
            "client_order_id": "lane2childstop0001",
            "symbol": "AAPL",
            "side": "sell",
            "type": "stop",
            "qty": "1",
            "filled_qty": "0",
            "status": stop_status,
        },
        {
            "id": "brktgt0001",
            "client_order_id": "lane2childtgt00001",
            "symbol": "AAPL",
            "side": "sell",
            "type": "limit",
            "qty": "1",
            "filled_qty": "0",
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
    legs: list[dict[str, str]] | None = None,
):
    observed_at = _NOW + timedelta(seconds=2)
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
        "order_class": "bracket",
        "created_at": "2026-12-21T14:59:00Z",
        "updated_at": observed_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    if Decimal(filled_qty) > 0:
        body["filled_at"] = observed_at.strftime("%Y-%m-%dT%H:%M:%SZ")
        body["filled_avg_price"] = "10.00"
    if legs is not None:
        body["legs"] = legs
    return parse_individual_order(
        body,
        route="order_client",
        lookup_identity=client_order_id,
        observed_at=observed_at,
        session_id=_NOW.strftime("%Y-%m-%dT%H:%M:%SZ"),
        campaign_id=campaign_id,
        account_id=account_id,
    )


def _bind_disposable(
    monkeypatch: pytest.MonkeyPatch,
    engine: object,
    *,
    campaign: str,
    account: str,
    instruction_id: str,
    track: str,
) -> list[dict[str, object]]:
    from swingtrade.alpaca_paper_lifecycle import ObservationSet

    captured: list[dict[str, object]] = []
    grant = type(
        "G",
        (),
        {"grant_id": campaign, "account_id": account, "generation": 1},
    )()

    def open_prod() -> object:
        return _open(engine)

    def commit_prod(connection: object) -> None:
        connection.commit()  # type: ignore[attr-defined]

    def close_prod(connection: object) -> None:
        connection.close()  # type: ignore[attr-defined]

    def isolated(method: str, url: str, payload: bytes) -> dict[str, object]:
        assert method == "POST"
        assert url == "https://paper-api.alpaca.markets/v2/orders"
        body = json.loads(payload.decode("utf-8"))
        broker_order_id = "paperpg" + uuid4().hex[:8]
        captured.append({"_broker_order_id": broker_order_id, **body})
        return {
            "status": "accepted",
            "client_order_id": body["client_order_id"],
            "symbol": "AAPL",
            "id": broker_order_id,
            "filled_qty": "0",
        }

    observed = ObservationSet(
        account_id=account,
        clock_open=True,
        asset_tradable=True,
        position=Decimal("0"),
        open_orders=0,
        day_count=0,
        campaign_count=0,
        observed_at=_NOW,
    )
    identity = {"commit": "a" * 40, "tree": "b" * 40, "status": "VERIFIED"}
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_broker_serialize.LANE2A_PROTECTIVE_ROUTES_ENABLED",
        True,
    )
    monkeypatch.setattr(
        "swingtrade.execution_ledger_paper_close.CLOSE_CAPACITY_POLICY_ACCEPTED",
        True,
    )
    for target in (
        "swingtrade.alpaca_paper_lifecycle.authorize_campaign",
        "swingtrade.alpaca_paper_campaign.authorize_campaign",
        "swingtrade.alpaca_paper_acceptance_cli.authorize_campaign",
    ):
        monkeypatch.setattr(target, lambda: grant)
    for target in (
        "swingtrade.alpaca_paper_lifecycle.operational_order_gate",
        "swingtrade.alpaca_paper_dispatch.operational_order_gate",
        "swingtrade.alpaca_paper_production_runtime.operational_order_gate",
        "swingtrade.alpaca_paper_acceptance_cli.operational_order_gate",
    ):
        monkeypatch.setattr(target, lambda: None)
    for target in (
        "swingtrade.alpaca_paper_lifecycle.application_role_certified",
        "swingtrade.alpaca_paper_dispatch.application_role_certified",
        "swingtrade.alpaca_paper_acceptance_cli.application_role_certified",
    ):
        monkeypatch.setattr(target, lambda: True)
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.campaign_atomic_ceiling_certified",
        lambda: True,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.release_replay_certified", lambda: True
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.require_accepted_writer", lambda: None
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.require_certified_campaign_admission",
        lambda: None,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_campaign._session_start",
        lambda _root: _NOW - timedelta(minutes=10),
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_campaign.publication_root", lambda: Path(".")
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_m13_acceptance.checkout_identity", lambda: identity
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_operational_observations.collect_operational_observations",
        lambda **_kwargs: observed,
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
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_operational_release.verify_signed_operational_release",
        lambda *args, **kwargs: "OPERATIONAL_RELEASE_VERIFIED",
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_operational_release.load_published_release",
        lambda: (
            {
                "instruction_id": instruction_id,
                "track": track,
                "commit": "a" * 40,
                "tree": "b" * 40,
                "side": "BUY",
                "symbol": "AAPL",
                "quantity": "1",
                "limit_price": "10",
                "order_type": "LIMIT",
            },
            "a" * 64,
        ),
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_dispatch.paper_https_order_transport",
        isolated,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_one_time_enrollment.broker_targets_present",
        lambda: True,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.load_standing_authorization",
        lambda now=None: _policy(account_id=account),
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.evaluate_premarket_readiness",
        lambda **_kwargs: {"status": "READY"},
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.load_runtime_delegated_signer",
        lambda: b"delegated",
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.production_activation_effective",
        lambda: True,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_campaign.renew_unattended_session",
        lambda: "SESSION_ALREADY_CURRENT",
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_production_runtime.inspect_durable_consume_classes",
        lambda: [],
    )
    return captured


def test_disposable_engine_refuses_operational_cluster() -> None:
    engine = _engine()
    try:
        with engine.connect() as connection:
            from sqlalchemy import text

            port = int(connection.execute(text("SELECT inet_server_port()")).scalar())
            sid = str(
                connection.execute(
                    text("SELECT system_identifier FROM pg_control_system()")
                ).scalar()
            )
        assert port == DISPOSABLE_PORT
        assert sid == DISPOSABLE_SID
        assert sid != OPERATIONAL_SID
    finally:
        engine.dispose()


def test_aapl_protected_production_dispatch_persists_ack_and_children(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _engine()
    campaign = "pga" + uuid4().hex[:12]
    account = "acct" + uuid4().hex[:12]
    instruction = "direct_aapl_prot_" + uuid4().hex[:8]
    captured = _bind_disposable(
        monkeypatch,
        engine,
        campaign=campaign,
        account=account,
        instruction_id=instruction,
        track="DIRECT_AAPL",
    )
    created: list[str] = []
    try:
        result = dispatch_production(
            {
                "symbol": "AAPL",
                "side": "BUY",
                "source": "DIRECT_AAPL",
                "quantity": "1",
                "limit_price": "10",
                "stop_loss": "9",
                "take_profit": "12",
                "host": "paper-api.alpaca.markets",
                "instruction_id": instruction,
                "activate_only": "False",
            },
            now=_NOW,
        )
        assert result["status"] == "SUBMITTED"
        assert result["submit_calls"] == 1
        assert captured[0]["order_class"] == "bracket"
        from swingtrade.alpaca_paper_lifecycle import approved_test_order

        order = approved_test_order(
            limit_price=Decimal("10"),
            campaign_id=campaign,
            account_id=account,
            session_id=(_NOW - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            instruction_id=instruction,
            stop_price=Decimal("9"),
            take_profit_limit=Decimal("12"),
        )
        intent, _identity, broker_id = identities(order, observed_at=_NOW)
        created.append(intent.intent_id)
        fill = reconcile_published_acknowledged_fill(
            now=_NOW + timedelta(seconds=2),
            observe_order=lambda _client: _observation(
                client_order_id=broker_id,
                broker_order_id=str(captured[0]["_broker_order_id"]),
                campaign_id=campaign,
                account_id=account,
                filled_qty="1",
                status="filled",
                legs=_legs(),
            ),
        )
        assert fill is not None
        assert fill["reason"] == "FILL"
        assert fill["submit_calls"] == 0
        reader = _open(engine)
        try:
            stop = _latest_child(reader, intent.intent_id, "brkstop001")
            nested = _latest_nested(reader, intent.intent_id, "")
        finally:
            reader.close()  # type: ignore[attr-defined]
        assert stop is not None
        assert nested is not None
        assert nested["order_class"] == "bracket"
        replay = dispatch_production(
            {
                "symbol": "AAPL",
                "side": "BUY",
                "source": "DIRECT_AAPL",
                "quantity": "1",
                "limit_price": "10",
                "stop_loss": "9",
                "take_profit": "12",
                "host": "paper-api.alpaca.markets",
                "instruction_id": instruction,
                "activate_only": "False",
            },
            now=_NOW,
        )
        assert replay["submit_calls"] == 0
        with pytest.raises(GrantError) as closed:
            require_authenticated_remaining_close(
                sale_quantity=Decimal("1"),
                observed_position=Decimal("0"),
                cumulative_remaining=Decimal("0"),
                reservation_remaining=Decimal("1"),
            )
        assert closed.value.reason == "ZERO_AVAILABLE_LONG"
    finally:
        _cleanup(engine, created, [])
        engine.dispose()


def test_statsedge_protected_production_dispatch_on_disposable_postgres(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    engine = _engine()
    campaign = "pgs" + uuid4().hex[:12]
    account = "acct" + uuid4().hex[:12]
    instruction = "statsedge_instruction_01"
    captured = _bind_disposable(
        monkeypatch,
        engine,
        campaign=campaign,
        account=account,
        instruction_id=instruction,
        track="STATSEDGE",
    )
    path = tmp_path / "authentic-forward-handoff.txt"
    path.write_text(_packet(stop_loss="9", targets="12"), encoding="utf-8")
    _write_grant(tmp_path)
    monkeypatch.setenv("LANE2_STATSEDGE_HANDOFF_PATH", str(path))
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_statsedge_consumer.economic_admission_accepted",
        lambda: True,
    )
    created: list[str] = []
    try:
        discovered = discover_unattended_statsedge_instruction()
        assert discovered is not None
        result = dispatch_production(discovered, now=_NOW)
        assert result["status"] == "SUBMITTED"
        assert captured[0]["order_class"] == "bracket"
        replay = dispatch_production(discovered, now=_NOW)
        assert replay["submit_calls"] == 0
        loaded = instruction_from_forward_handoff(_packet(stop_loss="9", targets="12"))
        order = consume_executable_statsedge(
            loaded,
            campaign_id=campaign,
            account_id=account,
            session_id=(_NOW - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
        intent, _identity, broker_id = identities(order, observed_at=_NOW)
        created.append(intent.intent_id)
        fill = reconcile_published_acknowledged_fill(
            now=_NOW + timedelta(seconds=2),
            observe_order=lambda _client: _observation(
                client_order_id=broker_id,
                broker_order_id=str(captured[0]["_broker_order_id"]),
                campaign_id=campaign,
                account_id=account,
                filled_qty="1",
                status="filled",
                legs=_legs(),
            ),
        )
        assert fill is not None
        assert fill["reason"] == "FILL"
        reader = _open(engine)
        try:
            stop = _latest_child(reader, intent.intent_id, "brkstop001")
            nested = _latest_nested(reader, intent.intent_id, "")
        finally:
            reader.close()  # type: ignore[attr-defined]
        assert stop is not None
        assert nested is not None
    finally:
        _cleanup(engine, created, [])
        engine.dispose()
