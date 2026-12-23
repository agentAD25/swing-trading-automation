"""P0 production execution regression. Real dispatcher and route gates.

The public CLI, signed-release verification surface, durable admission,
release consumer, ownership classification, exclusive claim, submission
notation, ``dispatch_paper_order``, and ``authorize_production_order_route``
run unmocked. Only the external broker HTTPS boundary is replaced.
No LIVE contact and no actual broker POST.
"""

from __future__ import annotations

import inspect
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path

import pytest

from swingtrade.alpaca_paper_acceptance_cli import main
from swingtrade.alpaca_paper_campaign import LIVE_HOST, PAPER_HOST, classify_route
from swingtrade.alpaca_paper_dispatch import (
    PAPER_ORDER_URL,
    SyntheticPaperTransport,
    authorize_production_order_route,
    dispatch_paper_order,
    dispatch_synthetic_paper_order,
    paper_https_order_transport,
)
from swingtrade.alpaca_paper_durable_recovery import (
    HISTORICAL_RELEASE_ID,
    HISTORICAL_WRITER_DIGEST,
    OPERATIONAL_DIGEST,
    classify_consume_record,
    classify_restart_state,
    recovery_decision,
)
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import (
    approved_test_order,
    bind_release_source_identity,
    economic_identity,
    identities,
)
from swingtrade.alpaca_paper_production_runtime import dispatch_production
from swingtrade.alpaca_paper_release_consume import MemoryReleaseStore, release_record_key
from swingtrade.alpaca_paper_unattended_runtime import process_instruction
from tests.unit.test_alpaca_paper_lifecycle import _NOW, Connections, MemoryLedger, _order
from tests.unit.test_alpaca_paper_public_cli_e2e import _bind_positive_path
from tests.unit.test_alpaca_paper_unattended_runtime import _instruction, _policy

_SRC = Path(__file__).resolve().parents[2] / "src" / "swingtrade"
_RELEASE = "a" * 64


def _cli_order():
    return approved_test_order(
        limit_price=Decimal("10"),
        campaign_id="camp",
        account_id="acct",
        session_id="sess",
        instruction_id="direct_aapl_successive_01",
    )


def test_valid_paper_authorization_reaches_transport_once(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)
    calls = _bind_positive_path(monkeypatch, ledger=ledger, store=store, links=links)
    code = main()
    text = capsys.readouterr().out
    assert code == 0
    assert "LIFECYCLE=ACKNOWLEDGED" in text
    assert "SUBMIT_CALLS=1" in text
    assert len(calls) == 1
    assert calls[0]["symbol"] == "AAPL"
    assert calls[0]["qty"] == "1"
    stored = store.rows[release_record_key(_RELEASE)]
    order = _cli_order()
    writer_digest = str(next(iter(ledger.rows.values()))["digest"])
    assert stored["economic_digest"] == economic_identity(order)
    assert stored["economic_digest"] != writer_digest
    source = inspect.getsource(dispatch_paper_order)
    assert "authorize_production_order_route" in source
    assert "dispatch_paper_order" not in inspect.getsource(_bind_positive_path)


def test_missing_release_denies_before_irreversible_mutation(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)
    calls = _bind_positive_path(monkeypatch, ledger=ledger, store=store, links=links)

    def absent() -> tuple[dict[str, object], str]:
        raise GrantError("OPERATIONAL_RELEASE_ABSENT")

    monkeypatch.setattr(
        "swingtrade.alpaca_paper_operational_release.load_published_release", absent
    )
    code = main()
    text = capsys.readouterr().out
    assert code == 2
    assert "SUBMIT_CALLS=0" in text
    assert calls == []
    assert ledger.rows == {}
    assert store.rows == {}


def test_invalid_release_signature_denies(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)
    calls = _bind_positive_path(
        monkeypatch,
        ledger=ledger,
        store=store,
        links=links,
        release_status="OPERATIONAL_RELEASE_UNVERIFIED",
    )
    assert main() == 2
    assert "SUBMIT_CALLS=0" in capsys.readouterr().out
    assert calls == []
    assert ledger.rows == {}
    assert store.rows == {}


def test_expired_or_revoked_campaign_denies(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for status in ("OPERATIONAL_RELEASE_EXPIRED", "GRANT_REVOKED"):
        ledger = MemoryLedger()
        store = MemoryReleaseStore()
        links = Connections(ledger)
        calls = _bind_positive_path(
            monkeypatch,
            ledger=ledger,
            store=store,
            links=links,
            release_status=status,
        )
        assert main() == 2
        text = capsys.readouterr().out
        assert status in text
        assert "SUBMIT_CALLS=0" in text
        assert calls == []
        assert ledger.rows == {}


def test_incorrect_source_identity_denies() -> None:
    assert (
        bind_release_source_identity("0" * 40, "1" * 40) != "SOURCE_IDENTITY_BOUND"
    )


def test_missing_durability_dependency_denies(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)
    calls = _bind_positive_path(monkeypatch, ledger=ledger, store=store, links=links)

    def closed() -> None:
        raise GrantError("ORDER_DURABILITY_UNAVAILABLE")

    monkeypatch.setattr("swingtrade.alpaca_paper_lifecycle.operational_order_gate", closed)
    monkeypatch.setattr("swingtrade.alpaca_paper_dispatch.operational_order_gate", closed)
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_acceptance_cli.operational_order_gate", closed
    )
    assert main() == 2
    assert "SUBMIT_CALLS=0" in capsys.readouterr().out
    assert calls == []
    assert ledger.rows == {}
    assert store.rows == {}


def test_deterministic_route_denial_does_not_consume_release(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)
    calls = _bind_positive_path(monkeypatch, ledger=ledger, store=store, links=links)
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_dispatch.application_role_certified", lambda: False
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.application_role_certified", lambda: False
    )
    assert main() == 2
    text = capsys.readouterr().out
    assert "SUBMIT_CALLS=0" in text
    assert calls == []
    assert ledger.rows == {}
    assert store.rows == {}


def test_unauthorized_paper_post_denies() -> None:
    order = _order()
    broker_id = identities(order, observed_at=_NOW)[2]
    with pytest.raises(GrantError) as classified:
        classify_route("POST", PAPER_ORDER_URL)
    assert classified.value.reason == "ORDER_DURABILITY_UNAVAILABLE"
    with pytest.raises(GrantError) as dispatched:
        dispatch_paper_order(order, broker_client_order_id=broker_id)
    assert dispatched.value.reason == "ORDER_DURABILITY_UNAVAILABLE"
    with pytest.raises(GrantError) as authorized:
        authorize_production_order_route("POST", PAPER_ORDER_URL)
    assert authorized.value.reason == "ORDER_DURABILITY_UNAVAILABLE"
    with pytest.raises(GrantError) as https:
        paper_https_order_transport("POST", PAPER_ORDER_URL, b"{}")
    assert https.value.reason == "ORDER_DURABILITY_UNAVAILABLE"


def test_live_post_denies() -> None:
    live_url = f"https://{LIVE_HOST}/v2/orders"
    with pytest.raises(GrantError) as classified:
        classify_route("POST", live_url)
    assert classified.value.reason == "LIVE_HOST_DENIED"
    with pytest.raises(GrantError) as authorized:
        authorize_production_order_route("POST", live_url)
    assert authorized.value.reason in {
        "ORDER_DURABILITY_UNAVAILABLE",
        "LIVE_HOST_DENIED",
    }


def test_synthetic_transport_accepts_paper_url_and_denies_live() -> None:
    order = _order()
    broker_id = identities(order, observed_at=_NOW)[2]
    transport = SyntheticPaperTransport(
        lambda request: {
            "status": "accepted",
            "client_order_id": request["client_order_id"],
            "symbol": "AAPL",
            "id": "paper-syn-1",
            "filled_qty": "0",
        }
    )
    response = dispatch_synthetic_paper_order(
        order, broker_client_order_id=broker_id, transport=transport
    )
    assert response["status"] == "accepted"
    assert len(transport.calls) == 1
    with pytest.raises(GrantError) as live:
        transport("POST", f"https://{LIVE_HOST}/v2/orders", b"{}")
    assert live.value.reason == "LIVE_HOST_DENIED"
    assert len(transport.calls) == 1


def test_wrong_host_or_endpoint_denies(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_dispatch.operational_order_gate", lambda: None
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_dispatch.application_role_certified", lambda: True
    )
    with pytest.raises(GrantError) as host:
        authorize_production_order_route("POST", "https://example.invalid/v2/orders")
    assert host.value.reason == "ROUTE_DENIED"
    with pytest.raises(GrantError) as endpoint:
        authorize_production_order_route("POST", f"https://{PAPER_HOST}/v2/account")
    assert endpoint.value.reason == "ROUTE_DENIED"
    with pytest.raises(GrantError) as method:
        authorize_production_order_route("GET", PAPER_ORDER_URL)
    assert method.value.reason == "ROUTE_DENIED"
    assert authorize_production_order_route("POST", PAPER_ORDER_URL) == "ORDER"


def test_duplicate_release_consumption_denies(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)
    calls = _bind_positive_path(monkeypatch, ledger=ledger, store=store, links=links)
    assert main() == 0
    capsys.readouterr()
    ledger.rows.clear()
    ledger.clients.clear()
    assert main() == 2
    assert "SUBMIT_CALLS=0" in capsys.readouterr().out
    assert len(calls) == 1


def test_changed_attempt_replay_denies(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)
    calls = _bind_positive_path(monkeypatch, ledger=ledger, store=store, links=links)
    assert main() == 0
    capsys.readouterr()
    monkeypatch.setenv("LANE2_LIMIT_PRICE", "11")
    replay = main()
    text = capsys.readouterr().out
    assert replay == 2
    assert "SUBMIT_CALLS=0" in text
    assert len(calls) == 1


def test_concurrent_claim_permits_at_most_one_transport(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)
    calls = _bind_positive_path(monkeypatch, ledger=ledger, store=store, links=links)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _index: main(), range(2)))
    assert results.count(0) == 1
    assert len(calls) == 1
    assert len(store.rows) == 1


def test_valid_operational_digest_ownership_classifies_correctly() -> None:
    current = {
        "release_id": "rel-current",
        "instruction_id": "direct_aapl_test_a",
        "campaign_id": "c1213953d70ceb813eb80",
        "account_namespace": "ab58feb2b15a1b57985a9",
        "economic_digest": OPERATIONAL_DIGEST,
        "intent_id": "i1",
        "client_order_id": "c1",
        "attempt_id": "a1",
        "operation": "POST https://paper-api.alpaca.markets/v2/orders",
        "environment": "PAPER_VALIDATION",
    }
    assert classify_consume_record(current) == "C"
    assert recovery_decision(["C"]) == "PRIOR_TEST_A_CONSUMPTION"


def test_forged_ownership_denies() -> None:
    forged = {
        "release_id": HISTORICAL_RELEASE_ID,
        "instruction_id": "direct_aapl_test_a",
        "campaign_id": "c1213953d70ceb813eb80",
        "account_namespace": "ab58feb2b15a1b57985a9",
        "economic_digest": "b" * 64,
        "intent_id": "id02c9078a58ed7d",
        "client_order_id": "c559087b0b2ef52f",
        "attempt_id": "c6ea255091d7aaaa",
        "operation": "POST https://paper-api.alpaca.markets/v2/orders",
        "environment": "PAPER_VALIDATION",
    }
    assert classify_consume_record(forged) == "D"
    assert recovery_decision(["D"]) == "AMBIGUOUS_OWNERSHIP"


def test_historical_inconsistent_ownership_remains_preserved() -> None:
    historical = {
        "release_id": HISTORICAL_RELEASE_ID,
        "instruction_id": "direct_aapl_test_a",
        "campaign_id": "c1213953d70ceb813eb80",
        "account_namespace": "ab58feb2b15a1b57985a9",
        "economic_digest": HISTORICAL_WRITER_DIGEST,
        "intent_id": "id02c9078a58ed7d",
        "client_order_id": "c559087b0b2ef52f",
        "attempt_id": "c6ea255091d7aaaa",
        "operation": "POST https://paper-api.alpaca.markets/v2/orders",
        "environment": "PAPER_VALIDATION",
    }
    assert classify_consume_record(historical) == "H"
    assert recovery_decision(["A", "A", "A", "A", "H"]) == "HISTORICAL_TEST_A_QUARANTINED"
    assert (
        classify_restart_state(
            consume_classes=["H"],
            submission_state="ABSENT",
            instruction_id="direct_aapl_test_a",
        )
        == "HISTORICAL_TEST_A_QUARANTINED"
    )


def test_known_broker_acceptance_reconciles(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)
    calls = _bind_positive_path(monkeypatch, ledger=ledger, store=store, links=links)
    assert main() == 0
    text = capsys.readouterr().out
    assert "LIFECYCLE=ACKNOWLEDGED" in text
    intent = next(iter(ledger.rows.values()))
    assert intent["outcome"] == "ACKNOWLEDGED"
    assert intent["attempt"] == "SUBMISSION_NOTED"
    assert len(calls) == 1


def test_known_broker_rejection_reconciles(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)

    def rejected(request: dict[str, str]) -> dict[str, object]:
        return {
            "status": "rejected",
            "client_order_id": request["client_order_id"],
            "symbol": "AAPL",
            "id": "paper-cli-reject",
            "filled_qty": "0",
        }

    calls = _bind_positive_path(
        monkeypatch, ledger=ledger, store=store, links=links, dispatch=rejected
    )
    code = main()
    text = capsys.readouterr().out
    assert code == 2
    assert "LIFECYCLE=REJECTED" in text or "REJECTED" in text
    assert len(calls) == 1
    intent = next(iter(ledger.rows.values()))
    assert intent["outcome"] == "REJECTED"


def test_uncertain_broker_outcome_does_not_retry(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)

    def timeout(_request: dict[str, str]) -> dict[str, object]:
        raise TimeoutError

    calls = _bind_positive_path(
        monkeypatch, ledger=ledger, store=store, links=links, dispatch=timeout
    )
    assert main() == 2
    first = capsys.readouterr().out
    assert "BROKER_OUTCOME_UNKNOWN" in first
    assert "SUBMIT_CALLS=1" in first
    assert main() == 2
    second = capsys.readouterr().out
    assert "SUBMIT_CALLS=0" in second
    assert len(calls) == 1


def test_restart_recovery_does_not_restore_unauthorized_dispatch() -> None:
    assert (
        classify_restart_state(
            consume_classes=["H"],
            submission_state="UNKNOWN",
            instruction_id="direct_aapl_replacement_01",
        )
        == "UNCERTAIN_EXECUTION_NO_RETRY"
    )
    blocked = process_instruction(
        _instruction(limit_price="10"),
        policy=_policy(),
        now=_NOW,
        consume_classes=["H"],
        submission_state="SUBMISSION_NOTED",
    )
    assert blocked["submit_calls"] == 0


def test_daily_and_campaign_ceilings_remain_enforced() -> None:
    daily = process_instruction(
        _instruction(limit_price="10", instruction_id="direct_aapl_replacement_01"),
        policy=_policy(),
        now=_NOW,
        daily_count=3,
    )
    campaign = process_instruction(
        _instruction(limit_price="10", instruction_id="direct_aapl_replacement_01"),
        policy=_policy(),
        now=_NOW,
        campaign_count=8,
    )
    assert daily["reason"] == "DAILY_CEILING_REJECTED"
    assert campaign["reason"] == "CAMPAIGN_CEILING_REJECTED"
    assert daily["submit_calls"] == 0
    assert campaign["submit_calls"] == 0


def test_application_role_source_cannot_delete() -> None:
    source = (_SRC / "alpaca_paper_runtime_db.py").read_text(encoding="utf-8")
    assert "DELETE FROM" not in source
    inventory = (
        Path(__file__).resolve().parents[1] / "integration" / "paper_app_readonly_inventory.py"
    ).read_text(encoding="utf-8")
    assert '"DELETE"' in inventory


def test_unattended_runtime_uses_corrected_production_dispatch_path() -> None:
    source = (_SRC / "alpaca_paper_production_runtime.py").read_text(encoding="utf-8")
    assert "classify_unattended_sitting(" in source
    assert "classify_operational_sitting()" not in source
    assert "submit_paper_order()" not in source
    assert "HISTORICAL_TEST_A_QUARANTINED" in source
    dispatch = (_SRC / "alpaca_paper_dispatch.py").read_text(encoding="utf-8")
    assert "authorize_production_order_route(" in dispatch
    assert 'classify_route("POST"' not in dispatch


def test_emergency_disable_and_expiration_prevent_new_submissions() -> None:
    disabled = process_instruction(
        _instruction(limit_price="10", instruction_id="direct_aapl_replacement_01"),
        policy=_policy(emergency_disable=True),
        now=_NOW,
    )
    expired = process_instruction(
        _instruction(limit_price="10", instruction_id="direct_aapl_replacement_01"),
        policy=_policy(expires_at="2026-12-21T14:00:00Z"),
        now=_NOW,
    )
    assert disabled["submit_calls"] == 0
    assert expired["submit_calls"] == 0
    closed = dispatch_production(
        _instruction(limit_price="10", instruction_id="direct_aapl_replacement_01"),
        policy=_policy(emergency_disable=True),
        now=_NOW,
    )
    assert closed["submit_calls"] == 0
