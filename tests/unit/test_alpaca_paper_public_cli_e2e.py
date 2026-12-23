"""Public CLI end-to-end checks with controlled dependencies. No broker POST."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from swingtrade.alpaca_paper_acceptance_cli import classify_operational_sitting, main
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import ObservationSet, approved_test_order
from swingtrade.alpaca_paper_release_consume import MemoryReleaseStore
from tests.unit.test_alpaca_paper_lifecycle import Connections, MemoryLedger

_NOW = datetime.now(UTC).replace(microsecond=0)
_STARTED = _NOW - timedelta(minutes=10)
_RELEASE = "a" * 64


@dataclass(frozen=True)
class _Grant:
    grant_id: str = "camp"
    account_id: str = "acct"
    generation: int = 1


def _ack(request: dict[str, str]) -> dict[str, object]:
    return {
        "status": "accepted",
        "client_order_id": request["client_order_id"],
        "symbol": "AAPL",
        "id": "paper-cli-1",
        "filled_qty": "0",
    }


def _observed(**overrides: object) -> ObservationSet:
    values: dict[str, object] = {
        "account_id": "acct",
        "clock_open": True,
        "asset_tradable": True,
        "position": Decimal("0"),
        "open_orders": 0,
        "day_count": 0,
        "campaign_count": 0,
        "observed_at": _NOW,
    }
    values.update(overrides)
    return ObservationSet(**values)  # type: ignore[arg-type]


def _bind_positive_path(
    monkeypatch: pytest.MonkeyPatch,
    *,
    ledger: MemoryLedger,
    store: MemoryReleaseStore,
    links: Connections,
    observed: ObservationSet | None = None,
    counts: tuple[int, int] = (0, 0),
    release_status: str = "OPERATIONAL_RELEASE_VERIFIED",
    dispatch=None,
) -> list[dict[str, str]]:
    calls: list[dict[str, str]] = []
    identity = {"commit": "a" * 40, "tree": "b" * 40, "status": "VERIFIED"}
    facts = observed or _observed()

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
        "swingtrade.alpaca_paper_operational_release.checkout_identity",
        lambda: identity,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_acceptance_cli.authorize_campaign", lambda: _Grant()
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.authorize_campaign", lambda: _Grant()
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_operational_release.authorize_campaign",
        lambda: _Grant(),
    )
    for target in (
        "swingtrade.alpaca_paper_acceptance_cli.operational_order_gate",
        "swingtrade.alpaca_paper_lifecycle.operational_order_gate",
        "swingtrade.alpaca_paper_dispatch.operational_order_gate",
    ):
        monkeypatch.setattr(target, lambda: None)
    for target in (
        "swingtrade.alpaca_paper_acceptance_cli.application_role_certified",
        "swingtrade.alpaca_paper_lifecycle.application_role_certified",
        "swingtrade.alpaca_paper_dispatch.application_role_certified",
    ):
        monkeypatch.setattr(target, lambda: True)
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.campaign_atomic_ceiling_certified",
        lambda: True,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_acceptance_cli.campaign_atomic_ceiling_certified",
        lambda: True,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.release_replay_certified", lambda: True
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.require_accepted_writer", lambda: None
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_campaign._session_start", lambda _root: _STARTED
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_campaign.publication_root", lambda: Path(".")
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_operational_release.load_published_release",
        lambda: ({"instruction_id": "direct_aapl_successive_01"}, _RELEASE),
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_operational_observations.collect_operational_observations",
        lambda **_kwargs: facts,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_acceptance_cli.production_admission_counts",
        lambda _order, _observed_at: counts,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_acceptance_cli.IntegratedPaperLedger", lambda: ledger
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_acceptance_cli.production_open_connection",
        links.open,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_acceptance_cli.production_commit",
        lambda connection: (links.commit(connection), store.commit(connection)),
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_acceptance_cli.production_close", links.close
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_release_consume.consume_release", store.consume
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_release_consume.confirm_release", store.confirm
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_operational_release.verify_signed_operational_release",
        lambda *args, **kwargs: release_status,
    )
    def isolated_https(method: str, url: str, payload: bytes) -> dict[str, object]:
        assert method == "POST"
        assert url == "https://paper-api.alpaca.markets/v2/orders"
        body = json.loads(payload.decode("utf-8"))
        request = {str(key): str(value) for key, value in body.items()}
        calls.append(request)
        if dispatch is not None:
            return dispatch(request)
        return _ack(request)

    monkeypatch.setattr(
        "swingtrade.alpaca_paper_dispatch.paper_https_order_transport",
        isolated_https,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_one_time_enrollment.broker_targets_present",
        lambda: True,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.require_certified_campaign_admission",
        lambda: None,
    )
    monkeypatch.setenv("LANE2_TRACK", "A")
    monkeypatch.setenv("LANE2_INSTRUCTION_ID", "direct_aapl_successive_01")
    monkeypatch.setenv("LANE2_LIMIT_PRICE", "10")
    monkeypatch.setenv("LANE2_POSTGRES_EVIDENCE", "NOT_RUN")
    monkeypatch.setenv("LANE2_APPLICATION_ROLE_EVIDENCE", "NOT_RUN")
    monkeypatch.setenv("LANE2_OPERATIONAL_RELEASE", "DENIED")
    monkeypatch.delenv("LANE2_OFFLINE_MATRIX", raising=False)
    monkeypatch.delenv("LANE2_SYNTHETIC", raising=False)
    return calls


def test_public_cli_main_positive_path_dispatches_once(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)
    calls = _bind_positive_path(monkeypatch, ledger=ledger, store=store, links=links)
    code = main()
    text = capsys.readouterr().out
    assert "CALLER_EVIDENCE=OPERATIONAL_RELEASE_UNVERIFIED" in text
    assert "TWO_TRACK_DENIED OPERATIONAL_RELEASE_UNVERIFIED" not in text
    assert "RELEASE_READINESS=OPERATIONAL_RELEASE_UNVERIFIED" in text
    assert "LIFECYCLE_ENTRY=invoke_operational_lifecycle" in text
    assert "LIFECYCLE=ACKNOWLEDGED" in text
    assert "SUBMIT_CALLS=1" in text
    assert "DAY_COUNT=0" in text
    assert "CAMPAIGN_COUNT=0" in text
    assert code == 0
    assert len(calls) == 1
    replay = main()
    replay_text = capsys.readouterr().out
    assert replay == 2
    assert "SUBMIT_CALLS=0" in replay_text
    assert len(calls) == 1


def test_public_cli_invalid_release_submits_zero(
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
    code = main()
    text = capsys.readouterr().out
    assert code == 2
    assert "SUBMIT_CALLS=0" in text
    assert calls == []
    assert ledger.rows == {}
    assert store.rows == {}


def test_public_cli_expired_release_submits_zero(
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
        release_status="OPERATIONAL_RELEASE_EXPIRED",
    )
    code = main()
    text = capsys.readouterr().out
    assert code == 2
    assert "OPERATIONAL_RELEASE_EXPIRED" in text
    assert "SUBMIT_CALLS=0" in text
    assert calls == []
    assert ledger.rows == {}
    assert store.rows == {}


def test_public_cli_revoked_release_submits_zero(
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
        release_status="GRANT_REVOKED",
    )
    code = main()
    text = capsys.readouterr().out
    assert code == 2
    assert "GRANT_REVOKED" in text
    assert "SUBMIT_CALLS=0" in text
    assert calls == []
    assert ledger.rows == {}
    assert store.rows == {}


def test_public_cli_mismatched_release_submits_zero(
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
        release_status="RELEASE_ECONOMICS_MISMATCH",
    )
    code = main()
    text = capsys.readouterr().out
    assert code == 2
    assert "RELEASE_ECONOMICS_MISMATCH" in text
    assert "SUBMIT_CALLS=0" in text
    assert calls == []
    assert ledger.rows == {}
    assert store.rows == {}


def test_public_cli_missing_release_submits_zero(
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
    assert "OPERATIONAL_RELEASE_ABSENT" in text
    assert "SUBMIT_CALLS=0" in text
    assert calls == []


def test_public_cli_missing_evidence_submits_zero(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)
    calls = _bind_positive_path(monkeypatch, ledger=ledger, store=store, links=links)

    def closed() -> None:
        raise GrantError("ORDER_DURABILITY_UNAVAILABLE")

    monkeypatch.setattr(
        "swingtrade.alpaca_paper_acceptance_cli.operational_order_gate", closed
    )
    monkeypatch.setattr("swingtrade.alpaca_paper_lifecycle.operational_order_gate", closed)
    code = main()
    text = capsys.readouterr().out
    assert code == 2
    assert "SUBMIT_CALLS=0" in text
    assert calls == []


def test_public_cli_expired_session_submits_zero(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)
    calls = _bind_positive_path(monkeypatch, ledger=ledger, store=store, links=links)
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_campaign._session_start",
        lambda _root: _NOW - timedelta(hours=3),
    )
    code = main()
    text = capsys.readouterr().out
    assert code == 2
    assert "SESSION_EXPIRED" in text
    assert "SUBMIT_CALLS=0" in text
    assert calls == []


def test_public_cli_risk_denial_submits_zero(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)
    calls = _bind_positive_path(
        monkeypatch, ledger=ledger, store=store, links=links, counts=(3, 0)
    )
    code = main()
    text = capsys.readouterr().out
    assert code == 2
    assert "RISK_LIMIT_EXHAUSTED" in text
    assert "SUBMIT_CALLS=0" in text
    assert calls == []


def test_public_cli_consumed_release_replay_submits_zero(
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
    replay = main()
    text = capsys.readouterr().out
    assert replay == 2
    assert "SUBMIT_CALLS=0" in text
    assert len(calls) == 1


def test_public_cli_concurrent_duplicate_dispatches_once(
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


def test_public_cli_unknown_outcome_does_not_resubmit(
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
    first = main()
    first_text = capsys.readouterr().out
    assert first == 2
    assert "BROKER_OUTCOME_UNKNOWN" in first_text
    assert "SUBMIT_CALLS=1" in first_text
    assert "PAPER_DISPATCH_ATTEMPTED" in first_text
    second = main()
    second_text = capsys.readouterr().out
    assert second == 2
    assert "SUBMIT_CALLS=0" in second_text
    assert len(calls) == 1


def test_public_cli_live_target_denied_before_dispatch(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)
    calls = _bind_positive_path(monkeypatch, ledger=ledger, store=store, links=links)
    original = approved_test_order

    def live_order(**kwargs: object):
        order = original(**kwargs)  # type: ignore[arg-type]
        object.__setattr__(order, "host", "api.alpaca.markets")
        return order

    monkeypatch.setattr(
        "swingtrade.alpaca_paper_acceptance_cli.approved_test_order", live_order
    )
    code = main()
    text = capsys.readouterr().out
    assert code == 2
    assert "LIVE_HOST_DENIED" in text
    assert "SUBMIT_CALLS=0" in text
    assert calls == []
    assert ledger.rows == {}
    assert store.rows == {}


def test_public_cli_live_host_denied_before_dispatch() -> None:
    order = approved_test_order(
        limit_price=Decimal("10"),
        campaign_id="camp",
        account_id="acct",
        session_id="sess",
    )
    live = approved_test_order(
        limit_price=Decimal("10"),
        campaign_id="camp",
        account_id="acct",
        session_id="sess",
    )
    object.__setattr__(live, "host", "api.alpaca.markets")
    from swingtrade.alpaca_paper_lifecycle import SessionFacts, require_prerequisites

    session = SessionFacts(
        attested=True,
        windows_identity_ok=True,
        signed_campaign_ok=True,
        started_at=_STARTED,
        runtime_role_certified=True,
    )
    with pytest.raises(GrantError) as caught:
        require_prerequisites(live, session, _observed(), now=_NOW)
    assert caught.value.reason == "LIVE_HOST_DENIED"
    assert order.host == "paper-api.alpaca.markets"


def test_classify_sitting_does_not_treat_unverified_release_as_authorization(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)
    calls = _bind_positive_path(
        monkeypatch,
        ledger=ledger,
        store=store,
        links=links,
        release_status="OPERATIONAL_RELEASE_EXPIRED",
    )
    code, lines = classify_operational_sitting(now=_NOW)
    text = "\n".join(lines)
    assert code == 2
    assert "CALLER_EVIDENCE=OPERATIONAL_RELEASE_UNVERIFIED" in text
    assert "SUBMIT_CALLS=0" in text
    assert calls == []
