"""Bounded attended close-only SELL checks. No broker POST and no LIVE."""

from __future__ import annotations

import json
import threading
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from swingtrade.alpaca_paper_acceptance_cli import classify_operational_sitting, main
from swingtrade.alpaca_paper_close_only import (
    AMENDMENT_DECISION,
    ATTENDED_CLOSE_DECISION,
    CloseContext,
    load_attended_close_grant,
    load_close_only_envelope,
    refuse_unattended_sell,
    require_close_inventory,
)
from swingtrade.alpaca_paper_dispatch import build_paper_order_request
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import (
    approved_test_order,
    identities,
    reconcile_acknowledged_fill,
    require_prerequisites,
)
from swingtrade.alpaca_paper_production_runtime import dispatch_production
from swingtrade.alpaca_paper_release_consume import MemoryReleaseStore
from swingtrade.alpaca_paper_standing_authorization import instruction_authorized
from swingtrade.alpaca_paper_unattended_runtime import (
    issue_operational_release,
    process_instruction,
)
from tests.unit.test_alpaca_paper_lifecycle import (
    _NOW,
    Connections,
    MemoryLedger,
    _observed,
    _order,
    _run,
    _session,
)
from tests.unit.test_alpaca_paper_public_cli_e2e import _NOW as _CLI_NOW
from tests.unit.test_alpaca_paper_public_cli_e2e import _bind_positive_path
from tests.unit.test_alpaca_paper_unattended_runtime import _instruction, _policy

_PARENT = "direct_aapl_replacement_01"
_CLOSE = "direct_aapl_close_01"


def _close_order(**overrides: object):
    values: dict[str, object] = {
        "limit_price": Decimal("10"),
        "campaign_id": "camp",
        "account_id": "acct",
        "session_id": "sess",
        "instruction_id": _CLOSE,
        "side": "SELL",
    }
    values.update(overrides)
    return approved_test_order(**values)  # type: ignore[arg-type]


def _context(**overrides: object) -> CloseContext:
    values: dict[str, object] = {
        "parent_instruction_id": _PARENT,
        "parent_outcome": "FILL",
        "parent_fill_qty": Decimal("1"),
        "prior_close_outcomes": (),
        "prior_close_fill_qty": Decimal("0"),
        "amendment_ok": True,
        "attended_grant_ok": True,
        "attended": True,
        "account_id": "acct",
        "campaign_id": "camp",
        "instruction_id": _CLOSE,
    }
    values.update(overrides)
    return CloseContext(**values)  # type: ignore[arg-type]


def _envelope(**overrides: object) -> dict[str, object]:
    values: dict[str, object] = {
        "decision": AMENDMENT_DECISION,
        "close_only_sell": True,
        "allow_short": False,
        "unattended_sell": False,
        "max_sell_qty": "1",
        "host": "paper-api.alpaca.markets",
        "instrument": "AAPL",
        "live": "DENIED",
        "revoked": False,
        "expires_at": "2027-01-04T16:42:11Z",
    }
    values.update(overrides)
    return values


def _grant(**overrides: object) -> dict[str, object]:
    values: dict[str, object] = {
        "decision": ATTENDED_CLOSE_DECISION,
        "instruction_id": _CLOSE,
        "parent_instruction_id": _PARENT,
        "account_id": "acct",
        "campaign_id": "camp",
        "host": "paper-api.alpaca.markets",
        "live": "DENIED",
        "revoked": False,
        "expires_at": "2027-01-04T16:42:11Z",
    }
    values.update(overrides)
    return values


def test_valid_synthetic_campaign_owned_long_close() -> None:
    ledger = MemoryLedger()
    parent, _links = _run(ledger, order=_order(instruction_id=_PARENT))
    assert parent.reason == "ACKNOWLEDGED"
    result, _close_links = _run(
        ledger,
        order=_close_order(),
        observed=_observed(position=Decimal("1")),
        close_context=_context(),
    )
    assert result.reason == "ACKNOWLEDGED"
    assert result.submit_calls == 1
    body = build_paper_order_request(
        _close_order(),
        broker_client_order_id=identities(_close_order(), observed_at=_NOW)[2],
    )
    assert body["side"] == "sell"


def test_no_parent_buy_fill_is_refused() -> None:
    with pytest.raises(GrantError) as caught:
        _run(
            MemoryLedger(),
            order=_close_order(),
            observed=_observed(position=Decimal("1")),
            close_context=_context(parent_outcome="ACKNOWLEDGED", parent_fill_qty=Decimal("0")),
        )
    assert caught.value.reason == "PARENT_FILL_REQUIRED"


def test_broker_position_without_campaign_ownership_is_refused() -> None:
    with pytest.raises(GrantError) as caught:
        require_close_inventory(
            sale_quantity=Decimal("1"),
            observed_position=Decimal("1"),
            open_orders=0,
            context=_context(parent_outcome="NONE", parent_fill_qty=Decimal("0")),
        )
    assert caught.value.reason == "PARENT_FILL_REQUIRED"


def test_zero_available_long_is_refused() -> None:
    with pytest.raises(GrantError) as caught:
        require_prerequisites(
            _close_order(),
            _session(),
            _observed(position=Decimal("0")),
            now=_NOW,
        )
    assert caught.value.reason == "ZERO_AVAILABLE_LONG"


def test_oversell_and_partial_oversell_are_refused() -> None:
    with pytest.raises(GrantError) as caught:
        require_close_inventory(
            sale_quantity=Decimal("1"),
            observed_position=Decimal("0.5"),
            open_orders=0,
            context=_context(),
        )
    assert caught.value.reason == "OVERSELL_DENIED"
    with pytest.raises(GrantError) as partial:
        require_close_inventory(
            sale_quantity=Decimal("1"),
            observed_position=Decimal("1"),
            open_orders=0,
            context=_context(parent_fill_qty=Decimal("0.5")),
        )
    assert partial.value.reason == "OVERSELL_DENIED"


def test_pending_close_order_is_refused() -> None:
    with pytest.raises(GrantError) as caught:
        _run(
            MemoryLedger(),
            order=_close_order(),
            observed=_observed(position=Decimal("1"), open_orders=1),
            close_context=_context(),
        )
    assert caught.value.reason in {"PENDING_CLOSE", "OPEN_ORDER_LIMIT"}


def test_duplicate_closing_id_does_not_sell_twice() -> None:
    ledger = MemoryLedger()
    first, _links = _run(
        ledger,
        order=_close_order(),
        observed=_observed(position=Decimal("1")),
        close_context=_context(),
    )
    assert first.submit_calls == 1
    replay, _replay_links = _run(
        ledger,
        order=_close_order(),
        observed=_observed(position=Decimal("1")),
        close_context=_context(),
    )
    assert replay.reason == "ECONOMIC_REPLAY"
    assert replay.submit_calls == 0


def test_different_close_identity_cannot_reuse_remaining_inventory() -> None:
    with pytest.raises(GrantError) as caught:
        require_close_inventory(
            sale_quantity=Decimal("1"),
            observed_position=Decimal("1"),
            open_orders=0,
            context=_context(
                instruction_id="direct_aapl_close_02",
                prior_close_outcomes=("ACKNOWLEDGED",),
            ),
        )
    assert caught.value.reason == "PENDING_CLOSE"


def test_concurrent_close_attempts_admit_once() -> None:
    ledger = MemoryLedger()
    results: list[str] = []

    def worker() -> None:
        try:
            result, _links = _run(
                ledger,
                order=_close_order(),
                observed=_observed(position=Decimal("1")),
                close_context=_context(),
            )
            results.append(result.reason)
        except GrantError as error:
            results.append(error.reason)

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results.count("ACKNOWLEDGED") == 1
    assert sum(1 for row in ledger.rows.values() if row["outcome"] == "ACKNOWLEDGED") == 1


def test_restart_after_uncertain_broker_outcome_does_not_resubmit() -> None:
    result, _links = _run(
        MemoryLedger(),
        order=_close_order(),
        observed=_observed(position=Decimal("1")),
        close_context=_context(),
        prior_outcome="UNKNOWN",
    )
    assert result.reason == "AMBIGUOUS_RESULT_NO_RESUBMIT"
    assert result.submit_calls == 0


def test_stale_observations_are_refused() -> None:
    with pytest.raises(GrantError) as caught:
        require_prerequisites(
            _close_order(),
            _session(),
            _observed(position=Decimal("1"), observed_at=_NOW - timedelta(minutes=10)),
            now=_NOW,
        )
    assert caught.value.reason == "OBSERVATION_STALE"


def test_wrong_account_or_campaign_is_refused() -> None:
    with pytest.raises(GrantError) as account:
        _run(
            MemoryLedger(),
            order=_close_order(),
            observed=_observed(position=Decimal("1"), account_id="other"),
            close_context=_context(),
        )
    assert account.value.reason == "ACCOUNT_MISMATCH"
    with pytest.raises(GrantError) as campaign:
        _run(
            MemoryLedger(),
            order=_close_order(campaign_id="other"),
            observed=_observed(position=Decimal("1")),
            close_context=_context(),
        )
    assert campaign.value.reason == "RELEASE_CAMPAIGN_MISMATCH"


def test_wrong_release_instruction_is_refused() -> None:
    with pytest.raises(GrantError) as caught:
        _run(
            MemoryLedger(),
            order=_close_order(),
            observed=_observed(position=Decimal("1")),
            close_context=_context(instruction_id="direct_aapl_close_other"),
        )
    assert caught.value.reason == "RELEASE_INSTRUCTION_MISMATCH"


def test_expired_or_revoked_authority_is_refused(tmp_path: Path) -> None:
    expired = tmp_path / "close-only-sell.json"
    expired.write_text(json.dumps(_envelope(expires_at="2020-01-01T00:00:00Z")), encoding="utf-8")
    with pytest.raises(GrantError) as caught:
        load_close_only_envelope(expired, now=_NOW)
    assert caught.value.reason == "CLOSE_ONLY_AMENDMENT_EXPIRED"
    revoked = tmp_path / "attended-close-only-sell.json"
    revoked.write_text(json.dumps(_grant(revoked=True)), encoding="utf-8")
    with pytest.raises(GrantError) as grant:
        load_attended_close_grant(revoked, now=_NOW)
    assert grant.value.reason == "ATTENDED_CLOSE_GRANT_REVOKED"


def test_unattended_sell_is_refused_even_if_directions_include_sell() -> None:
    policy = _policy(directions=["BUY", "SELL"])
    instruction_authorized(
        policy,
        symbol="AAPL",
        side="SELL",
        source="DIRECT_AAPL",
        quantity="1",
        limit_price="10",
    )
    with pytest.raises(GrantError) as caught:
        refuse_unattended_sell("SELL")
    assert caught.value.reason == "UNATTENDED_SELL_DENIED"
    blocked = process_instruction(_instruction(side="SELL"), policy=policy, now=_NOW)
    assert blocked["reason"] == "UNATTENDED_SELL_DENIED"
    assert blocked["submit_calls"] == 0
    production = dispatch_production(
        _instruction(side="SELL", instruction_id="direct_aapl_replacement_01"),
        policy=policy,
        now=_NOW,
    )
    assert production["reason"] == "UNATTENDED_SELL_DENIED"
    assert production["submit_calls"] == 0
    prepared = issue_operational_release(
        _instruction(side="SELL", instruction_id="direct_aapl_replacement_01"),
        policy=policy,
        now=_NOW,
        delegated_ready=True,
    )
    assert prepared["reason"] == "UNATTENDED_SELL_DENIED"
    assert prepared["submit_calls"] == 0
    assert prepared["status"] == "BLOCKED"


def test_historical_direct_aapl_quarantine_blocks_close() -> None:
    with pytest.raises(GrantError) as caught:
        _run(
            MemoryLedger(),
            order=_close_order(instruction_id="direct_aapl_test_a"),
            observed=_observed(position=Decimal("1")),
            close_context=_context(instruction_id="direct_aapl_test_a"),
        )
    assert caught.value.reason == "HISTORICAL_TEST_A_QUARANTINED"


def test_existing_buy_lifecycle_still_acknowledges() -> None:
    result, _links = _run(MemoryLedger())
    assert result.reason == "ACKNOWLEDGED"
    assert result.submit_calls == 1


def test_generic_sell_without_close_context_is_refused() -> None:
    with pytest.raises(GrantError) as caught:
        _run(
            MemoryLedger(),
            order=_close_order(),
            observed=_observed(position=Decimal("1")),
        )
    assert caught.value.reason == "CLOSE_CONTEXT_REQUIRED"


def test_live_host_sell_is_refused() -> None:
    with pytest.raises(GrantError) as caught:
        approved_test_order(
            limit_price=Decimal("10"),
            campaign_id="camp",
            account_id="acct",
            session_id="sess",
            instruction_id=_CLOSE,
            side="SELL",
            host="api.alpaca.markets",
        )
    assert caught.value.reason == "LIVE_HOST_DENIED"


def test_close_fill_reconciliation_submits_zero() -> None:
    ledger = MemoryLedger()
    first, _links = _run(
        ledger,
        order=_close_order(),
        observed=_observed(position=Decimal("1")),
        close_context=_context(),
    )
    assert first.reason == "ACKNOWLEDGED"
    intent, _identity, broker_id = identities(_close_order(), observed_at=_NOW)
    digest = str(ledger.rows[intent.intent_id]["digest"])
    links = Connections(ledger)
    filled = type(
        "Filled",
        (),
        {
            "client_order_id": broker_id,
            "broker_order_id": "paper-unit-1",
            "status": "filled",
            "symbol": "AAPL",
            "side": "sell",
            "qty": Decimal("1"),
            "filled_qty": Decimal("1"),
            "filled_avg_price": Decimal("341.95"),
        },
    )()
    result = reconcile_acknowledged_fill(
        _close_order(),
        ledger,
        now=_NOW,
        open_writer=links.open,
        open_reader=links.open,
        commit=links.commit,
        close=links.close,
        observe_order=lambda _client: filled,
        digest=digest,
    )
    assert result.reason == "FILL"
    assert result.submit_calls == 0


def test_public_cli_close_path_uses_existing_entrypoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LANE2_TRACK", "C")
    monkeypatch.setenv("LANE2_INSTRUCTION_ID", _CLOSE)
    monkeypatch.setenv("LANE2_PARENT_INSTRUCTION_ID", _PARENT)
    monkeypatch.setenv("LANE2_LIMIT_PRICE", "10")
    monkeypatch.setenv("LANE2_CAMPAIGN_ID", "camp")
    monkeypatch.setenv("LANE2_ACCOUNT_ID", "acct")
    started = (_NOW - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
    monkeypatch.setenv("LANE2_SESSION_ID", started)
    monkeypatch.setenv("LANE2_OBSERVED_AT", _NOW.strftime("%Y-%m-%dT%H:%M:%SZ"))
    monkeypatch.setenv("LANE2_CLOCK_OPEN", "true")
    monkeypatch.setenv("LANE2_ASSET_TRADABLE", "true")
    monkeypatch.setenv("LANE2_OPEN_ORDERS", "0")
    monkeypatch.setenv("LANE2_DAY_COUNT", "0")
    monkeypatch.setenv("LANE2_CAMPAIGN_COUNT", "0")
    monkeypatch.setenv("LANE2_POSITION", "1")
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
        "swingtrade.alpaca_paper_acceptance_cli.authorize_campaign", lambda: None
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.authorize_campaign", lambda: None
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.application_role_certified", lambda: True
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_acceptance_cli.application_role_certified",
        lambda: True,
    )
    ledger = MemoryLedger()
    links = Connections(ledger)
    code, lines = classify_operational_sitting(
        now=_NOW,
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
        close_context=_context(),
    )
    assert "CLOSE_ONLY_TRACK=ATTENDED" in lines
    assert "LIFECYCLE_ENTRY=invoke_operational_lifecycle" in lines
    assert code in {0, 1, 2}
    assert any(line.startswith("SUBMIT_CALLS=") for line in lines)


def test_public_production_close_call_chain_replaces_only_network(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ledger = MemoryLedger()
    parent, _links = _run(ledger, order=_order(instruction_id=_PARENT))
    assert parent.reason == "ACKNOWLEDGED"
    intent, _identity, broker_id = identities(
        _order(instruction_id=_PARENT), observed_at=_NOW
    )
    digest = str(ledger.rows[intent.intent_id]["digest"])
    links = Connections(ledger)
    filled = type(
        "Filled",
        (),
        {
            "client_order_id": broker_id,
            "broker_order_id": "paper-unit-1",
            "status": "filled",
            "symbol": "AAPL",
            "side": "buy",
            "qty": Decimal("1"),
            "filled_qty": Decimal("1"),
            "filled_avg_price": Decimal("341.95"),
        },
    )()
    reconciled = reconcile_acknowledged_fill(
        _order(instruction_id=_PARENT),
        ledger,
        now=_NOW,
        open_writer=links.open,
        open_reader=links.open,
        commit=links.commit,
        close=links.close,
        observe_order=lambda _client: filled,
        digest=digest,
    )
    assert reconciled.reason == "FILL"
    assert reconciled.submit_calls == 0
    store = MemoryReleaseStore()
    calls = _bind_positive_path(
        monkeypatch,
        ledger=ledger,
        store=store,
        links=links,
        observed=_observed(position=Decimal("1"), observed_at=_CLI_NOW),
    )
    monkeypatch.setenv("LANE2_TRACK", "C")
    monkeypatch.setenv("LANE2_INSTRUCTION_ID", _CLOSE)
    monkeypatch.setenv("LANE2_PARENT_INSTRUCTION_ID", _PARENT)
    monkeypatch.setenv("LANE2_LIMIT_PRICE", "10")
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
    assert code == 0
    assert len(calls) == 1
    assert calls[0]["side"] == "sell"


def test_daily_and_campaign_limits_still_apply_to_close() -> None:
    with pytest.raises(GrantError) as day:
        require_prerequisites(
            _close_order(),
            _session(),
            _observed(position=Decimal("1"), day_count=3),
            now=_NOW,
        )
    assert day.value.reason == "RISK_LIMIT_EXHAUSTED"
    with pytest.raises(GrantError) as campaign:
        require_prerequisites(
            _close_order(),
            _session(),
            _observed(position=Decimal("1"), campaign_count=8),
            now=_NOW,
        )
    assert campaign.value.reason == "RISK_LIMIT_EXHAUSTED"


def test_consumed_capacity_is_not_reset_after_close() -> None:
    ledger = MemoryLedger()
    _run(ledger, order=_order(instruction_id=_PARENT))
    _run(
        ledger,
        order=_close_order(),
        observed=_observed(position=Decimal("1")),
        close_context=_context(),
    )
    assert len(ledger.rows) == 2


def test_unattended_close_context_is_refused() -> None:
    with pytest.raises(GrantError) as caught:
        _run(
            MemoryLedger(),
            order=_close_order(),
            observed=_observed(position=Decimal("1")),
            close_context=_context(attended=False),
        )
    assert caught.value.reason == "UNATTENDED_SELL_DENIED"


def test_short_or_unknown_side_remains_denied() -> None:
    with pytest.raises(GrantError) as caught:
        approved_test_order(
            limit_price=Decimal("10"),
            campaign_id="camp",
            account_id="acct",
            session_id="sess",
            instruction_id=_CLOSE,
            side="SHORT",
        )
    assert caught.value.reason == "SHORT_SALE_DENIED"


def test_envelope_rejects_short_and_unattended_flags(tmp_path: Path) -> None:
    short = tmp_path / "short.json"
    short.write_text(json.dumps(_envelope(allow_short=True)), encoding="utf-8")
    with pytest.raises(GrantError) as caught:
        load_close_only_envelope(short, now=_NOW)
    assert caught.value.reason == "SHORT_SALE_DENIED"
    unattended = tmp_path / "unattended.json"
    unattended.write_text(json.dumps(_envelope(unattended_sell=True)), encoding="utf-8")
    with pytest.raises(GrantError) as denied:
        load_close_only_envelope(unattended, now=_NOW)
    assert denied.value.reason == "UNATTENDED_SELL_DENIED"


def test_partial_prior_close_reduces_remaining_long() -> None:
    require_close_inventory(
        sale_quantity=Decimal("1"),
        observed_position=Decimal("1"),
        open_orders=0,
        context=_context(prior_close_fill_qty=Decimal("0")),
    )
    with pytest.raises(GrantError) as caught:
        require_close_inventory(
            sale_quantity=Decimal("1"),
            observed_position=Decimal("1"),
            open_orders=0,
            context=_context(prior_close_fill_qty=Decimal("1")),
        )
    assert caught.value.reason == "ZERO_CAMPAIGN_LONG"


def test_amendment_denied_context_cannot_close() -> None:
    with pytest.raises(GrantError) as caught:
        _run(
            MemoryLedger(),
            order=_close_order(),
            observed=_observed(position=Decimal("1")),
            close_context=_context(amendment_ok=False),
        )
    assert caught.value.reason == "CLOSE_ONLY_AMENDMENT_DENIED"
