"""Primary protected production path on disposable PostgreSQL.

Operational PostgreSQL is refused. Only HTTPS and protected OS boundaries
are replaced. The production dispatcher and lifecycle stay real.
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest

from swingtrade.alpaca_paper_broker_serialize import (
    describe_child_stop_protection,
    inspect_child_orders,
)
from swingtrade.alpaca_paper_close_capacity_producer import (
    durable_native_exit_quantity,
    durable_protected_remaining_close,
    nested_protective_evidence_complete,
)
from swingtrade.alpaca_paper_close_only import require_authenticated_remaining_close
from swingtrade.alpaca_paper_fill_economics import (
    realized_protected_paper_pnl,
    recover_authenticated_terminal_economics,
)
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import (
    approved_test_order,
    consume_executable_statsedge,
    economic_identity,
    identities,
)
from swingtrade.alpaca_paper_observations import nested_payload, parse_individual_order
from swingtrade.alpaca_paper_order_sim import MAX_NEW_CAMPAIGN, MAX_NEW_PER_DAY
from swingtrade.alpaca_paper_production_runtime import (
    discover_unattended_statsedge_instruction,
    dispatch_production,
    reconcile_published_acknowledged_fill,
)
from swingtrade.alpaca_paper_statsedge_consumer import instruction_from_forward_handoff
from swingtrade.alpaca_paper_verified_close import require_verified_close_runtime
from swingtrade.execution_ledger_paper_close import (
    _latest_child,
    _latest_nested,
    recover_close_capacity,
)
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


@pytest.fixture(autouse=True)
def _restore_unattended_runtime_flag() -> object:
    previous = os.environ.get("LANE2_UNATTENDED_RUNTIME")
    yield
    if previous is None:
        os.environ.pop("LANE2_UNATTENDED_RUNTIME", None)
    else:
        os.environ["LANE2_UNATTENDED_RUNTIME"] = previous


def _legs(
    *,
    stop_status: str = "new",
    target_status: str = "held",
    stop_fill: str = "0",
    target_fill: str = "0",
    stop_qty: str = "1",
    target_qty: str = "1",
    stop_avg: str | None = None,
    target_avg: str | None = None,
) -> list[dict[str, str]]:
    stop = {
        "id": "brkstop001",
        "client_order_id": "lane2childstop0001",
        "symbol": "AAPL",
        "side": "sell",
        "type": "stop",
        "qty": stop_qty,
        "filled_qty": stop_fill,
        "status": stop_status,
    }
    target = {
        "id": "brktgt0001",
        "client_order_id": "lane2childtgt00001",
        "symbol": "AAPL",
        "side": "sell",
        "type": "limit",
        "qty": target_qty,
        "filled_qty": target_fill,
        "status": target_status,
    }
    if stop_avg is not None:
        stop["filled_avg_price"] = stop_avg
    if target_avg is not None:
        target["filled_avg_price"] = target_avg
    return [stop, target]


def _observation(
    *,
    client_order_id: str,
    broker_order_id: str,
    campaign_id: str,
    account_id: str,
    filled_qty: str,
    status: str,
    legs: list[dict[str, str]] | None = None,
    seconds: int = 2,
    average: str | None = "10.00",
    order_class: str = "bracket",
):
    observed_at = _NOW + timedelta(seconds=seconds)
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
        "created_at": "2026-12-21T14:59:00Z",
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
    economic_digest: str = "",
    release_holder: dict[str, str] | None = None,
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
    def published() -> tuple[dict[str, str], str]:
        current_id = (
            instruction_id
            if release_holder is None
            else release_holder.get("instruction_id", instruction_id)
        )
        current_digest = (
            economic_digest
            if release_holder is None
            else release_holder.get("economic_digest", economic_digest)
        )
        return (
            {
                "instruction_id": current_id,
                "track": track,
                "commit": "a" * 40,
                "tree": "b" * 40,
                "side": "BUY",
                "symbol": "AAPL",
                "quantity": "1",
                "limit_price": "10",
                "order_type": "LIMIT",
                "economic_digest": current_digest,
            },
            hashlib.sha256(current_id.encode("utf-8")).hexdigest(),
        )

    monkeypatch.setattr(
        "swingtrade.alpaca_paper_operational_release.load_published_release",
        published,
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


def _aapl_instruction(instruction: str) -> dict[str, str]:
    return {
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
    }


def _aapl_order(campaign: str, account: str, instruction: str):
    return approved_test_order(
        limit_price=Decimal("10"),
        campaign_id=campaign,
        account_id=account,
        session_id=(_NOW - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        instruction_id=instruction,
        stop_price=Decimal("9"),
        take_profit_limit=Decimal("12"),
    )


def _reconcile(
    *,
    broker_id: str,
    broker_order_id: str,
    campaign: str,
    account: str,
    filled_qty: str,
    status: str,
    legs: list[dict[str, str]] | None = None,
    seconds: int = 2,
    average: str | None = "10.00",
):
    return reconcile_published_acknowledged_fill(
        now=_NOW + timedelta(seconds=seconds),
        observe_order=lambda _client: _observation(
            client_order_id=broker_id,
            broker_order_id=broker_order_id,
            campaign_id=campaign,
            account_id=account,
            filled_qty=filled_qty,
            status=status,
            legs=legs,
            seconds=seconds,
            average=average,
        ),
    )


def _protection_label(observation: object, *, parent_filled: bool) -> str:
    children = inspect_child_orders(
        nested_payload(observation),  # type: ignore[arg-type]
        parent_filled=parent_filled,
    )
    return describe_child_stop_protection(children, parent_filled=parent_filled)


def test_aapl_ack_is_not_a_fill_and_held_child_is_not_live(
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
        result = dispatch_production(_aapl_instruction(instruction), now=_NOW)
        assert result["status"] == "SUBMITTED"
        assert captured[0]["order_class"] == "bracket"
        assert captured[0]["stop_loss"] == {"stop_price": "9"}
        assert captured[0]["take_profit"] == {"limit_price": "12"}
        order = _aapl_order(campaign, account, instruction)
        intent, _identity, broker_id = identities(order, observed_at=_NOW)
        created.append(intent.intent_id)
        broker_order_id = str(captured[0]["_broker_order_id"])
        ack = _reconcile(
            broker_id=broker_id,
            broker_order_id=broker_order_id,
            campaign=campaign,
            account=account,
            filled_qty="0",
            status="accepted",
        )
        assert ack is not None
        assert ack["reason"] != "FILL"
        assert ack["submit_calls"] == 0
        reader = _open(engine)
        try:
            stop = _latest_child(reader, intent.intent_id, "brkstop001")
        finally:
            reader.close()  # type: ignore[attr-defined]
        assert stop is None
        held = _observation(
            client_order_id=broker_id,
            broker_order_id=broker_order_id,
            campaign_id=campaign,
            account_id=account,
            filled_qty="1",
            status="filled",
            legs=_legs(stop_status="held", target_status="held"),
        )
        assert _protection_label(held, parent_filled=True) == "PROTECTION_GAP"
        fill = _reconcile(
            broker_id=broker_id,
            broker_order_id=broker_order_id,
            campaign=campaign,
            account=account,
            filled_qty="1",
            status="filled",
            legs=_legs(stop_status="held", target_status="held"),
            seconds=3,
        )
        assert fill is not None
        assert fill["reason"] == "FILL"
        live = _observation(
            client_order_id=broker_id,
            broker_order_id=broker_order_id,
            campaign_id=campaign,
            account_id=account,
            filled_qty="1",
            status="filled",
            legs=_legs(stop_status="new", target_status="held"),
            seconds=4,
        )
        assert _protection_label(live, parent_filled=True) == "PROTECTED"
    finally:
        _cleanup(engine, created, [])
        engine.dispose()


def test_aapl_partial_parent_fill_does_not_bind_children(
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
        dispatch_production(_aapl_instruction(instruction), now=_NOW)
        order = _aapl_order(campaign, account, instruction)
        intent, _identity, broker_id = identities(order, observed_at=_NOW)
        created.append(intent.intent_id)
        partial = _reconcile(
            broker_id=broker_id,
            broker_order_id=str(captured[0]["_broker_order_id"]),
            campaign=campaign,
            account=account,
            filled_qty="0.4",
            status="partially_filled",
            legs=_legs(),
        )
        assert partial is not None
        assert partial["reason"] != "FILL"
        reader = _open(engine)
        try:
            stop = _latest_child(reader, intent.intent_id, "brkstop001")
        finally:
            reader.close()  # type: ignore[attr-defined]
        assert stop is None
        replay = dispatch_production(_aapl_instruction(instruction), now=_NOW)
        assert replay["submit_calls"] == 0
    finally:
        _cleanup(engine, created, [])
        engine.dispose()


def _terminal_exit_case(
    monkeypatch: pytest.MonkeyPatch,
    *,
    prefix: str,
    stop_fill: bool,
    statsedge: bool = False,
    tmp_path: Path | None = None,
) -> None:
    engine = _engine()
    campaign = prefix + uuid4().hex[:12]
    account = "acct" + uuid4().hex[:12]
    instruction = (
        "statsedge_instruction_01" if statsedge else "direct_aapl_prot_" + uuid4().hex[:8]
    )
    holder = {"instruction_id": instruction, "economic_digest": ""}
    captured = _bind_disposable(
        monkeypatch,
        engine,
        campaign=campaign,
        account=account,
        instruction_id=instruction,
        track="STATSEDGE" if statsedge else "DIRECT_AAPL",
        release_holder=holder,
    )
    created: list[str] = []
    discovered: dict[str, str] | None = None
    try:
        if statsedge:
            assert tmp_path is not None
            path = tmp_path / "authentic-forward-handoff.txt"
            path.write_text(_packet(stop_loss="9", targets="12"), encoding="utf-8")
            _write_grant(tmp_path)
            monkeypatch.setenv("LANE2_STATSEDGE_HANDOFF_PATH", str(path))
            monkeypatch.setattr(
                "swingtrade.alpaca_paper_statsedge_consumer.economic_admission_accepted",
                lambda: True,
            )
            discovered = discover_unattended_statsedge_instruction()
            assert discovered is not None
            loaded = instruction_from_forward_handoff(_packet(stop_loss="9", targets="12"))
            order = consume_executable_statsedge(
                loaded,
                campaign_id=campaign,
                account_id=account,
                session_id=(_NOW - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            )
            holder["economic_digest"] = economic_identity(order)
            result = dispatch_production(discovered, now=_NOW)
        else:
            order = _aapl_order(campaign, account, instruction)
            holder["economic_digest"] = economic_identity(order)
            result = dispatch_production(_aapl_instruction(instruction), now=_NOW)
        assert result["status"] == "SUBMITTED"
        assert captured[0]["order_class"] == "bracket"
        intent, _identity, broker_id = identities(order, observed_at=_NOW)
        created.append(intent.intent_id)
        broker_order_id = str(captured[0]["_broker_order_id"])
        fill = _reconcile(
            broker_id=broker_id,
            broker_order_id=broker_order_id,
            campaign=campaign,
            account=account,
            filled_qty="1",
            status="filled",
            legs=_legs(stop_status="new", target_status="new"),
        )
        assert fill is not None
        assert fill["reason"] == "FILL"
        incomplete = reconcile_published_acknowledged_fill(
            now=_NOW + timedelta(seconds=2),
            observe_order=lambda _client: (_ for _ in ()).throw(
                GrantError("RECONCILE_REQUIRED")
            ),
        )
        assert incomplete is not None
        assert incomplete["reason"] == "RECONCILE_REQUIRED"
        assert incomplete["submit_calls"] == 0
        if stop_fill:
            legs = _legs(
                stop_status="filled",
                stop_fill="1",
                stop_avg="9.00",
                target_status="canceled",
            )
            filled_id = "brkstop001"
            sibling_id = "brktgt0001"
            exit_avg = "9.00"
        else:
            legs = _legs(
                stop_status="canceled",
                target_status="filled",
                target_fill="1",
                target_avg="12.00",
            )
            filled_id = "brktgt0001"
            sibling_id = "brkstop001"
            exit_avg = "12.00"
        done = _reconcile(
            broker_id=broker_id,
            broker_order_id=broker_order_id,
            campaign=campaign,
            account=account,
            filled_qty="1",
            status="filled",
            legs=legs,
            seconds=3,
        )
        assert done is not None
        assert done["reason"] == "FILL"
        assert done["submit_calls"] == 0
        reader = _open(engine)
        try:
            filled_child = _latest_child(reader, intent.intent_id, filled_id)
            sibling = _latest_child(reader, intent.intent_id, sibling_id)
            from swingtrade.alpaca_paper_lifecycle import accepted_writer_digest

            digest = accepted_writer_digest(intent)
            economics = recover_authenticated_terminal_economics(
                reader, intent_id=intent.intent_id, digest=digest
            )
            capacity = recover_close_capacity(reader, intent.intent_id, digest)
            remaining = durable_protected_remaining_close(
                reader, intent.intent_id, digest
            )
            native_exit = durable_native_exit_quantity(reader, intent.intent_id)
            complete = nested_protective_evidence_complete(
                reader, intent.intent_id, digest
            )
        finally:
            reader.close()  # type: ignore[attr-defined]
        assert filled_child is not None and filled_child["broker_status"] == "filled"
        assert filled_child["fill_quantity"] == "1"
        assert sibling is not None and sibling["broker_status"] == "canceled"
        assert economics is not None
        assert economics.filled_avg_price == "10"
        assert economics.cumulative_fill_quantity == "1"
        assert capacity.parent_filled_quantity == "1"
        assert native_exit == Decimal("1")
        assert remaining == Decimal("0")
        assert complete is True
        broker_position = Decimal("0")
        assert broker_position == remaining
        pnl = realized_protected_paper_pnl(
            entry_avg=economics.filled_avg_price,
            exit_avg=exit_avg,
            exit_qty="1",
        )
        assert pnl == ("-1" if stop_fill else "2")
        missing = realized_protected_paper_pnl(
            entry_avg=economics.filled_avg_price,
            exit_avg="",
            exit_qty="1",
        )
        assert missing == ""
        with pytest.raises(GrantError) as closed:
            require_authenticated_remaining_close(
                sale_quantity=Decimal("1"),
                observed_position=Decimal("0"),
                cumulative_remaining=remaining,
            )
        assert closed.value.reason == "ZERO_AVAILABLE_LONG"
        restart = _reconcile(
            broker_id=broker_id,
            broker_order_id=broker_order_id,
            campaign=campaign,
            account=account,
            filled_qty="1",
            status="filled",
            legs=legs,
            seconds=4,
        )
        assert restart is not None
        assert restart["submit_calls"] == 0
        terminal_replay = reconcile_published_acknowledged_fill(
            now=_NOW + timedelta(seconds=5),
            observe_order=lambda _client: (_ for _ in ()).throw(
                AssertionError("NO_LOOKUP")
            ),
        )
        assert terminal_replay is not None
        assert terminal_replay["reason"] == "FILL"
        assert terminal_replay["submit_calls"] == 0
        replay = dispatch_production(
            discovered if discovered is not None else _aapl_instruction(instruction),
            now=_NOW,
        )
        assert replay["submit_calls"] == 0
        sell = dispatch_production(
            {
                "symbol": "AAPL",
                "side": "SELL",
                "source": "DIRECT_AAPL",
                "quantity": "1",
                "limit_price": "10",
                "host": "paper-api.alpaca.markets",
                "instruction_id": instruction + "_sell",
                "activate_only": "False",
            },
            now=_NOW,
        )
        assert sell["submit_calls"] == 0
        assert sell["status"] == "BLOCKED"
        assert sell["reason"] == "DIRECTION_DENIED"
        with pytest.raises(GrantError) as denied:
            require_verified_close_runtime()
        assert denied.value.reason == "VERIFIED_CLOSE_RUNTIME_DENIED"
    finally:
        _cleanup(engine, created, [])
        engine.dispose()


def test_aapl_stop_fill_cancels_sibling_and_agrees_terminal_flat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _terminal_exit_case(monkeypatch, prefix="pgsf", stop_fill=True)


def test_aapl_target_fill_cancels_sibling_and_agrees_terminal_flat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _terminal_exit_case(monkeypatch, prefix="pgtf", stop_fill=False)


def test_statsedge_stop_fill_cancels_sibling_and_agrees_terminal_flat(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _terminal_exit_case(
        monkeypatch, prefix="pgss", stop_fill=True, statsedge=True, tmp_path=tmp_path
    )


def test_statsedge_target_fill_cancels_sibling_and_agrees_terminal_flat(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _terminal_exit_case(
        monkeypatch, prefix="pgst", stop_fill=False, statsedge=True, tmp_path=tmp_path
    )


def test_aapl_partial_exit_late_fill_and_unknown_preserve_capacity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _engine()
    campaign = "pgpx" + uuid4().hex[:12]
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
        dispatch_production(_aapl_instruction(instruction), now=_NOW)
        order = _aapl_order(campaign, account, instruction)
        intent, _identity, broker_id = identities(order, observed_at=_NOW)
        created.append(intent.intent_id)
        broker_order_id = str(captured[0]["_broker_order_id"])
        unknown = reconcile_published_acknowledged_fill(
            now=_NOW + timedelta(seconds=2),
            observe_order=lambda _client: (_ for _ in ()).throw(
                GrantError("RECONCILE_REQUIRED")
            ),
        )
        assert unknown is not None
        assert unknown["reason"] == "RECONCILE_REQUIRED"
        assert unknown["submit_calls"] == 0
        replay_unknown = dispatch_production(_aapl_instruction(instruction), now=_NOW)
        assert replay_unknown["submit_calls"] == 0
        fill = _reconcile(
            broker_id=broker_id,
            broker_order_id=broker_order_id,
            campaign=campaign,
            account=account,
            filled_qty="1",
            status="filled",
            legs=_legs(stop_status="new", target_status="new"),
        )
        assert fill is not None and fill["reason"] == "FILL"
        partial = _reconcile(
            broker_id=broker_id,
            broker_order_id=broker_order_id,
            campaign=campaign,
            account=account,
            filled_qty="1",
            status="filled",
            legs=_legs(
                stop_status="partially_filled",
                stop_fill="0.4",
                target_status="new",
                target_qty="0.6",
            ),
            seconds=3,
        )
        assert partial is not None
        assert partial["submit_calls"] == 0
        reader = _open(engine)
        try:
            stop = _latest_child(reader, intent.intent_id, "brkstop001")
            target = _latest_child(reader, intent.intent_id, "brktgt0001")
            from swingtrade.alpaca_paper_lifecycle import accepted_writer_digest

            digest = accepted_writer_digest(intent)
            remaining = durable_protected_remaining_close(
                reader, intent.intent_id, digest
            )
        finally:
            reader.close()  # type: ignore[attr-defined]
        assert stop is not None and stop["fill_quantity"] == "0.4"
        assert target is not None and target["quantity"] == "0.6"
        assert remaining == Decimal("0.6")
        replay = dispatch_production(_aapl_instruction(instruction), now=_NOW)
        assert replay["submit_calls"] == 0
        late = _reconcile(
            broker_id=broker_id,
            broker_order_id=broker_order_id,
            campaign=campaign,
            account=account,
            filled_qty="1",
            status="filled",
            legs=_legs(
                stop_status="filled",
                stop_fill="1",
                target_status="canceled",
            ),
            seconds=5,
        )
        assert late is not None
        assert late["submit_calls"] == 0
    finally:
        _cleanup(engine, created, [])
        engine.dispose()


def test_protected_daily_new_exposure_limit_is_atomic(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _engine()
    campaign = "pgdl" + uuid4().hex[:12]
    account = "acct" + uuid4().hex[:12]
    holder = {"instruction_id": "", "economic_digest": ""}
    first = "direct_aapl_prot_" + uuid4().hex[:8]
    holder["instruction_id"] = first
    _bind_disposable(
        monkeypatch,
        engine,
        campaign=campaign,
        account=account,
        instruction_id=first,
        track="DIRECT_AAPL",
        release_holder=holder,
    )
    created: list[str] = []
    try:
        assert MAX_NEW_PER_DAY == 3
        assert MAX_NEW_CAMPAIGN == 8
        for index in range(3):
            instruction = first if index == 0 else "direct_aapl_prot_" + uuid4().hex[:8]
            holder["instruction_id"] = instruction
            order = _aapl_order(campaign, account, instruction)
            holder["economic_digest"] = economic_identity(order)
            intent, _identity, _broker = identities(order, observed_at=_NOW)
            created.append(intent.intent_id)
            result = dispatch_production(_aapl_instruction(instruction), now=_NOW)
            assert result["status"] == "SUBMITTED", result
        blocked_id = "direct_aapl_prot_" + uuid4().hex[:8]
        holder["instruction_id"] = blocked_id
        blocked = dispatch_production(_aapl_instruction(blocked_id), now=_NOW)
        assert blocked["status"] == "BLOCKED"
        assert blocked["reason"] == "RISK_LIMIT_EXHAUSTED"
        assert blocked["submit_calls"] == 0
    finally:
        _cleanup(engine, created, [])
        engine.dispose()


def test_protected_campaign_new_exposure_limit_is_honored(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _engine()
    campaign = "pgcp" + uuid4().hex[:12]
    account = "acct" + uuid4().hex[:12]
    instruction = "direct_aapl_prot_" + uuid4().hex[:8]
    _bind_disposable(
        monkeypatch,
        engine,
        campaign=campaign,
        account=account,
        instruction_id=instruction,
        track="DIRECT_AAPL",
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_acceptance_cli.production_admission_counts",
        lambda _order, _now: (0, MAX_NEW_CAMPAIGN),
    )
    try:
        blocked = dispatch_production(_aapl_instruction(instruction), now=_NOW)
        assert blocked["status"] == "BLOCKED"
        assert blocked["reason"] == "RISK_LIMIT_EXHAUSTED"
        assert blocked["submit_calls"] == 0
    finally:
        engine.dispose()


def test_statsedge_ack_is_not_a_fill(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    engine = _engine()
    campaign = "pgsa" + uuid4().hex[:12]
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
        loaded = instruction_from_forward_handoff(_packet(stop_loss="9", targets="12"))
        order = consume_executable_statsedge(
            loaded,
            campaign_id=campaign,
            account_id=account,
            session_id=(_NOW - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
        intent, _identity, broker_id = identities(order, observed_at=_NOW)
        created.append(intent.intent_id)
        ack = _reconcile(
            broker_id=broker_id,
            broker_order_id=str(captured[0]["_broker_order_id"]),
            campaign=campaign,
            account=account,
            filled_qty="0",
            status="accepted",
        )
        assert ack is not None
        assert ack["reason"] != "FILL"
        assert ack["submit_calls"] == 0
        reader = _open(engine)
        try:
            stop = _latest_child(reader, intent.intent_id, "brkstop001")
        finally:
            reader.close()  # type: ignore[attr-defined]
        assert stop is None
    finally:
        _cleanup(engine, created, [])
        engine.dispose()


def test_unprotected_limit_is_not_classified_as_protected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _engine()
    campaign = "pguu" + uuid4().hex[:12]
    account = "acct" + uuid4().hex[:12]
    instruction = "direct_aapl_unprot_" + uuid4().hex[:8]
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
                "host": "paper-api.alpaca.markets",
                "instruction_id": instruction,
                "activate_only": "False",
            },
            now=_NOW,
        )
        assert result["status"] == "SUBMITTED"
        assert captured[0].get("order_class") in {None, "simple", ""}
        assert "stop_loss" not in captured[0]
        assert "take_profit" not in captured[0]
        order = approved_test_order(
            limit_price=Decimal("10"),
            campaign_id=campaign,
            account_id=account,
            session_id=(_NOW - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            instruction_id=instruction,
        )
        intent, _identity, _broker = identities(order, observed_at=_NOW)
        created.append(intent.intent_id)
    finally:
        _cleanup(engine, created, [])
        engine.dispose()
