"""Offline PAPER lifecycle checks. No broker socket and no PostgreSQL."""

from __future__ import annotations

import ast
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import (
    APPLICATION_DATABASE,
    RUNTIME_ROLE_CERTIFIED,
    TEST_DATABASE,
    ApprovedOrder,
    IntegratedPaperLedger,
    ObservationSet,
    SessionFacts,
    approved_test_order,
    campaign_extension_proposal,
    classify_statsedge_handoff,
    consume_research_candidate,
    economic_identity,
    identities,
    operational_order_gate,
    rehearse_broker_outcome,
    require_prerequisites,
    run_lifecycle,
    statsedge_approved_order,
)
from swingtrade.alpaca_paper_order_sim import broker_client_order_id
from swingtrade.execution_ledger import LedgerConflict
from swingtrade.execution_ledger_paper import PaperAdmission, PaperIntent

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "src" / "swingtrade" / "alpaca_paper_lifecycle.py"
_NOW = datetime(2026, 12, 21, 15, 0, tzinfo=UTC)
_PRICE = Decimal("10")


class MemoryLedger:
    """In-memory stand-in for the PAPER writer contract. Not a second store."""

    def __init__(self) -> None:
        self.rows: dict[str, dict[str, object]] = {}
        self.clients: dict[str, str] = {}
        self.commits = 0

    def record_intent(
        self, connection: object, intent: PaperIntent, *, event_id: str
    ) -> PaperAdmission:
        del connection, event_id
        existing = self.rows.get(intent.intent_id)
        if existing is not None:
            if existing["digest"] != _digest(intent):
                raise LedgerConflict()
            return _admission(intent, str(existing["digest"]), inserted=False)
        owner = self.clients.get(intent.client_order_id)
        if owner is not None and owner != intent.intent_id:
            raise LedgerConflict()
        digest = _digest(intent)
        self.rows[intent.intent_id] = {
            "digest": digest,
            "attempt": "ADMITTED",
            "outcome": "NONE",
            "client": intent.client_order_id,
        }
        self.clients[intent.client_order_id] = intent.intent_id
        return _admission(intent, digest, inserted=True)

    def confirm(self, connection: object, intent_id: str, digest: str) -> PaperAdmission:
        del connection
        row = self.rows.get(intent_id)
        if row is None or row["digest"] != digest:
            raise LedgerConflict()
        intent = PaperIntent(
            intent_id=intent_id,
            decision_id="decision_placeholder",
            instrument_id="instr_placeholder",
            symbol="AAPL",
            side="BUY",
            quantity=Decimal("1"),
            limit_price=_PRICE,
            client_order_id=str(row["client"]),
            campaign_id="campaign_placeholder",
            campaign_binding="ab" * 32,
            account_namespace="account_placeholder",
            account_binding="cd" * 32,
            session_id="session_placeholder",
            daily_risk_id="risk_placeholder",
            correlation_id="corr_placeholder",
            environment="alpaca_paper",
        )
        return _admission(
            intent,
            digest,
            inserted=False,
            outcome=str(row["outcome"]),
            attempt=str(row["attempt"]),
        )

    def claim_attempt(
        self, connection: object, intent_id: str, *, event_id: str
    ) -> PaperAdmission:
        del connection, event_id
        row = self.rows[intent_id]
        inserted = row["attempt"] != "EXCLUSIVE"
        row["attempt"] = "EXCLUSIVE"
        current = self.confirm(object(), intent_id, str(row["digest"]))
        return replace(current, inserted=inserted, attempt_state="EXCLUSIVE")

    def record_submission(
        self, connection: object, intent_id: str, *, event_id: str
    ) -> PaperAdmission:
        del event_id
        row = self.rows[intent_id]
        return self.confirm(connection, intent_id, str(row["digest"]))

    def record_outcome(
        self,
        connection: object,
        intent_id: str,
        outcome: str,
        *,
        event_id: str,
        fill_quantity: Decimal | None = None,
    ) -> PaperAdmission:
        del connection, event_id, fill_quantity
        row = self.rows[intent_id]
        row["outcome"] = outcome
        return self.confirm(object(), intent_id, str(row["digest"]))

    def counters(
        self, connection: object, campaign_id: str, session_id: str, daily_risk_id: str
    ) -> dict[str, int]:
        del connection, campaign_id, session_id, daily_risk_id
        return {"admissions": len(self.rows), "exclusive_attempts": 0, "submissions": 0, "fills": 0}


def _admission(
    intent: PaperIntent,
    digest: str,
    *,
    inserted: bool,
    outcome: str = "NONE",
    attempt: str = "ADMITTED",
) -> PaperAdmission:
    return PaperAdmission(
        intent_id=intent.intent_id,
        idempotency_key=intent.intent_id,
        client_order_id=intent.client_order_id,
        digest=digest,
        inserted=inserted,
        attempt_state=attempt,
        outcome=outcome,
        admissions=1,
        exclusive_attempts=0,
        authorizes_submission=False,
    )


def _digest(intent: PaperIntent) -> str:
    return economic_identity(
        ApprovedOrder(
            symbol=intent.symbol,
            side=intent.side,
            quantity=intent.quantity,
            limit_price=intent.limit_price or Decimal("0"),
            order_type="LIMIT",
            time_in_force="DAY",
            campaign_id="camp",
            account_id="acct",
            session_id="sess",
            host="paper-api.alpaca.markets",
            track="DIRECT_AAPL",
            provenance_id="direct_aapl",
        )
    )


def _order(price: Decimal = _PRICE) -> ApprovedOrder:
    return approved_test_order(
        limit_price=price,
        campaign_id="camp",
        account_id="acct",
        session_id="sess",
    )


def _session(**overrides: object) -> SessionFacts:
    values: dict[str, object] = {
        "attested": True,
        "windows_identity_ok": True,
        "signed_campaign_ok": True,
        "started_at": _NOW - timedelta(minutes=10),
        "runtime_role_certified": True,
    }
    values.update(overrides)
    return SessionFacts(**values)  # type: ignore[arg-type]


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


class Connections:
    def __init__(self, ledger: MemoryLedger) -> None:
        self.ledger = ledger
        self.opens = 0

    def open(self) -> object:
        self.opens += 1
        return object()

    def commit(self, connection: object) -> None:
        del connection
        self.ledger.commits += 1


def test_missing_price_is_rejected() -> None:
    with pytest.raises(GrantError) as caught:
        approved_test_order(
            limit_price=None, campaign_id="camp", account_id="acct", session_id="sess"
        )
    assert caught.value.reason == "LIMIT_PRICE_REQUIRED"


def test_research_candidate_is_not_executable() -> None:
    with pytest.raises(GrantError) as caught:
        consume_research_candidate(
            {
                "economic_dispatch": False,
                "order_intent": "NONE",
                "mentioned_symbols": ["AAPL"],
            }
        )
    assert caught.value.reason == "RESEARCH_CANDIDATE_NOT_EXECUTABLE"


def test_unsupported_symbol_and_live_host_are_rejected() -> None:
    with pytest.raises(GrantError) as symbol:
        approved_test_order(
            limit_price=_PRICE,
            campaign_id="camp",
            account_id="acct",
            session_id="sess",
            symbol="MSFT",
        )
    assert symbol.value.reason == "UNSUPPORTED_SYMBOL"
    with pytest.raises(GrantError) as host:
        approved_test_order(
            limit_price=_PRICE,
            campaign_id="camp",
            account_id="acct",
            session_id="sess",
            host="api.alpaca.markets",
        )
    assert host.value.reason == "LIVE_HOST_DENIED"


def test_identities_are_stable_and_distinct() -> None:
    order = _order()
    first = identities(order)
    second = identities(order)
    assert first == second
    intent, digest, broker_id = first
    assert intent.environment == "alpaca_paper"
    assert broker_id == broker_client_order_id(digest)
    assert broker_id != intent.client_order_id
    assert economic_identity(order) == economic_identity(_order())
    assert economic_identity(order) != economic_identity(_order(Decimal("11")))


def test_lifecycle_persists_confirms_and_stops_before_submit() -> None:
    ledger = MemoryLedger()
    links = Connections(ledger)
    calls = {"n": 0}

    def transport(request: dict[str, str]) -> dict[str, object]:
        del request
        calls["n"] += 1
        return {"status": "accepted"}

    result = run_lifecycle(
        _order(),
        _session(),
        _observed(),
        ledger,
        now=_NOW,
        open_writer=links.open,
        open_reader=links.open,
        commit=links.commit,
        transport=transport,
    )
    assert result.reason == "ORDER_DURABILITY_UNAVAILABLE"
    assert result.submit_calls == 0
    assert result.resubmit_permitted is False
    assert result.submit_permitted is False
    assert calls["n"] == 0
    assert ledger.commits >= 2
    assert links.opens >= 3
    assert RUNTIME_ROLE_CERTIFIED is False
    assert APPLICATION_DATABASE != TEST_DATABASE


def test_duplicate_economic_identity_does_not_resubmit() -> None:
    ledger = MemoryLedger()
    links = Connections(ledger)
    kwargs = dict(
        order=_order(),
        session=_session(),
        observed=_observed(),
        ledger=ledger,
        now=_NOW,
        open_writer=links.open,
        open_reader=links.open,
        commit=links.commit,
    )
    first = run_lifecycle(**kwargs)  # type: ignore[arg-type]
    second = run_lifecycle(**kwargs)  # type: ignore[arg-type]
    assert first.reason == "ORDER_DURABILITY_UNAVAILABLE"
    assert second.reason == "ECONOMIC_REPLAY"
    assert second.submit_calls == 0
    assert second.broker_client_order_id == first.broker_client_order_id


def test_conflicting_economic_identity_is_rejected() -> None:
    ledger = MemoryLedger()
    links = Connections(ledger)
    run_lifecycle(
        _order(),
        _session(),
        _observed(),
        ledger,
        now=_NOW,
        open_writer=links.open,
        open_reader=links.open,
        commit=links.commit,
    )
    intent, _digest, _broker = identities(_order())
    changed = PaperIntent(
        intent_id=intent.intent_id,
        decision_id=intent.decision_id,
        instrument_id=intent.instrument_id,
        symbol=intent.symbol,
        side=intent.side,
        quantity=intent.quantity,
        limit_price=Decimal("11"),
        client_order_id=intent.client_order_id,
        campaign_id=intent.campaign_id,
        campaign_binding=intent.campaign_binding,
        account_namespace=intent.account_namespace,
        account_binding=intent.account_binding,
        session_id=intent.session_id,
        daily_risk_id=intent.daily_risk_id,
        correlation_id=intent.correlation_id,
        environment=intent.environment,
    )
    with pytest.raises(LedgerConflict):
        ledger.record_intent(object(), changed, event_id="event_conflict_01")


def test_duplicate_client_order_id_conflicts() -> None:
    ledger = MemoryLedger()
    intent, _digest, _broker = identities(_order())
    ledger.record_intent(object(), intent, event_id="event_client_0001")
    other = PaperIntent(
        intent_id="i" + "b" * 20,
        decision_id=intent.decision_id,
        instrument_id=intent.instrument_id,
        symbol=intent.symbol,
        side=intent.side,
        quantity=intent.quantity,
        limit_price=intent.limit_price,
        client_order_id=intent.client_order_id,
        campaign_id=intent.campaign_id,
        campaign_binding=intent.campaign_binding,
        account_namespace=intent.account_namespace,
        account_binding=intent.account_binding,
        session_id=intent.session_id,
        daily_risk_id=intent.daily_risk_id,
        correlation_id=intent.correlation_id,
        environment=intent.environment,
    )
    with pytest.raises(LedgerConflict):
        ledger.record_intent(object(), other, event_id="event_client_0002")


def test_missing_commit_confirmation_stops() -> None:
    ledger = MemoryLedger()
    links = Connections(ledger)

    def open_reader() -> object:
        return object()

    original = ledger.confirm

    def missing(connection: object, intent_id: str, digest: str) -> PaperAdmission:
        del connection, intent_id, digest
        raise LedgerConflict()

    ledger.confirm = missing  # type: ignore[method-assign]
    with pytest.raises(GrantError) as caught:
        run_lifecycle(
            _order(),
            _session(),
            _observed(),
            ledger,
            now=_NOW,
            open_writer=links.open,
            open_reader=open_reader,
            commit=links.commit,
        )
    assert caught.value.reason == "COMMIT_UNCONFIRMED"
    ledger.confirm = original  # type: ignore[method-assign]


def test_exclusive_attempt_collision_stops() -> None:
    ledger = MemoryLedger()
    links = Connections(ledger)
    intent, digest, _broker = identities(_order())
    ledger.record_intent(object(), intent, event_id="event_claim_0001")
    ledger.rows[intent.intent_id]["attempt"] = "EXCLUSIVE"

    def replay_insert(
        connection: object, stored: PaperIntent, *, event_id: str
    ) -> PaperAdmission:
        del connection, event_id
        return _admission(stored, digest, inserted=True)

    ledger.record_intent = replay_insert  # type: ignore[method-assign]
    with pytest.raises(GrantError) as caught:
        run_lifecycle(
            _order(),
            _session(),
            _observed(),
            ledger,
            now=_NOW,
            open_writer=links.open,
            open_reader=links.open,
            commit=links.commit,
        )
    assert caught.value.reason == "EXCLUSIVE_ATTEMPT_COLLISION"


def test_commit_timeout_does_not_submit() -> None:
    ledger = MemoryLedger()
    links = Connections(ledger)

    def boom(connection: object) -> None:
        del connection
        raise TimeoutError

    with pytest.raises(TimeoutError):
        run_lifecycle(
            _order(),
            _session(),
            _observed(),
            ledger,
            now=_NOW,
            open_writer=links.open,
            open_reader=links.open,
            commit=boom,
        )


@pytest.mark.parametrize(
    ("session", "observed", "reason"),
    [
        (_session(runtime_role_certified=False), _observed(), "RUNTIME_ROLE_UNCERTIFIED"),
        (_session(signed_campaign_ok=False), _observed(), "SIGNED_AUTHORIZATION_ABSENT"),
        (_session(attested=False), _observed(), "SESSION_UNATTESTED"),
        (
            _session(started_at=_NOW - timedelta(hours=3)),
            _observed(),
            "SESSION_EXPIRED",
        ),
        (_session(), _observed(account_id="other"), "ACCOUNT_MISMATCH"),
        (
            _session(),
            _observed(observed_at=_NOW - timedelta(minutes=5)),
            "OBSERVATION_STALE",
        ),
        (_session(), _observed(day_count=3), "RISK_LIMIT_EXHAUSTED"),
        (_session(), _observed(campaign_count=8), "RISK_LIMIT_EXHAUSTED"),
        (_session(), _observed(open_orders=1), "OPEN_ORDER_LIMIT"),
    ],
)
def test_prerequisite_refusals(
    session: SessionFacts, observed: ObservationSet, reason: str
) -> None:
    with pytest.raises(GrantError) as caught:
        require_prerequisites(_order(), session, observed, now=_NOW)
    assert caught.value.reason == reason


def test_prior_unknown_outcome_never_resubmits() -> None:
    ledger = MemoryLedger()
    links = Connections(ledger)
    calls = {"n": 0}

    def transport(request: dict[str, str]) -> dict[str, object]:
        del request
        calls["n"] += 1
        raise TimeoutError

    result = run_lifecycle(
        _order(),
        _session(),
        _observed(),
        ledger,
        now=_NOW,
        open_writer=links.open,
        open_reader=links.open,
        commit=links.commit,
        transport=transport,
        prior_outcome="UNKNOWN",
    )
    assert result.reason == "AMBIGUOUS_RESULT_NO_RESUBMIT"
    assert result.submit_calls == 0
    assert calls["n"] == 0
    assert result.broker_client_order_id == identities(_order())[2]


def test_broker_timeout_rejection_and_partial_fill_do_not_resubmit() -> None:
    broker_id = identities(_order())[2]

    def timeout(request: dict[str, str]) -> dict[str, object]:
        del request
        raise TimeoutError

    unknown = rehearse_broker_outcome(timeout, broker_client_order_id=broker_id)
    assert unknown.outcome == "UNKNOWN"
    assert unknown.submit_calls == 1
    retry = rehearse_broker_outcome(
        timeout, broker_client_order_id=broker_id, prior_outcome="UNKNOWN"
    )
    assert retry.reason == "AMBIGUOUS_RESULT_NO_RESUBMIT"
    assert retry.submit_calls == 0
    assert retry.broker_client_order_id == broker_id

    rejected = rehearse_broker_outcome(
        lambda request: {"status": "rejected", "client_order_id": request["client_order_id"]},
        broker_client_order_id=broker_id,
    )
    assert rejected.outcome == "REJECTED"
    partial = rehearse_broker_outcome(
        lambda request: {
            "status": "partially_filled",
            "filled_qty": "0.5",
            "client_order_id": request["client_order_id"],
        },
        broker_client_order_id=broker_id,
    )
    assert partial.outcome == "FILL"
    assert partial.resubmit_permitted is False


def test_operational_gate_stays_closed() -> None:
    with pytest.raises(GrantError) as caught:
        operational_order_gate()
    assert caught.value.reason == "ORDER_DURABILITY_UNAVAILABLE"


def test_lifecycle_module_uses_paper_writer_only() -> None:
    source = SOURCE.read_text(encoding="utf-8")
    tree = ast.parse(source)
    called = {
        node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    assert "record_dry_run_intent" not in called
    assert "record_paper_intent" in called
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module is not None:
            imported.add(node.module)
    assert "swingtrade.execution_ledger_paper" in imported
    assert "swingtrade.execution_ledger" in imported
    adapter = IntegratedPaperLedger()
    assert adapter.record_intent.__func__ is IntegratedPaperLedger.record_intent


def test_direct_and_statsedge_identities_differ_and_replay() -> None:
    direct = _order()
    stats = ApprovedOrder(
        symbol="AAPL",
        side="BUY",
        quantity=Decimal("1"),
        limit_price=_PRICE,
        order_type="LIMIT",
        time_in_force="DAY",
        campaign_id="camp",
        account_id="acct",
        session_id="sess",
        host="paper-api.alpaca.markets",
        track="STATSEDGE",
        provenance_id="abc123def456",
    )
    assert economic_identity(direct) != economic_identity(stats)
    assert identities(direct)[2] != identities(stats)[2]
    assert economic_identity(direct) == economic_identity(_order())


def test_retained_statsedge_records_are_not_executable() -> None:
    payload = json.loads(
        (ROOT / "tests" / "fixtures" / "statsedge_retained_handoff.json").read_text(
            encoding="utf-8"
        )
    )
    assert payload["live_gmail_read"] == "NOT_RUN"
    for record in payload["records"]:
        decision = classify_statsedge_handoff(record)
        assert decision["eligible_for_paper_campaign"] is False
        assert decision["historical_replay"] is True
        with pytest.raises(GrantError) as caught:
            statsedge_approved_order(
                record,
                limit_price=_PRICE,
                campaign_id="camp",
                account_id="acct",
                session_id="sess",
            )
        assert caught.value.reason in {
            "CAMPAIGN_EXTENSION_REQUIRED",
            "STATSEDGE_NOT_ELIGIBLE",
        }
        symbols = record["mentioned_symbols"]
        if symbols != ["AAPL"]:
            proposal = campaign_extension_proposal(str(symbols[0]))
            assert proposal["authorized"] is False
            assert proposal["required"] is True


def test_second_sequential_order_obeys_position_and_open_limits() -> None:
    with pytest.raises(GrantError) as filled:
        require_prerequisites(
            _order(),
            _session(),
            _observed(position=Decimal("1"), campaign_count=1, day_count=1),
            now=_NOW,
        )
    assert filled.value.reason == "POSITION_LIMIT"
    with pytest.raises(GrantError) as opened:
        require_prerequisites(
            _order(),
            _session(),
            _observed(open_orders=1, campaign_count=1, day_count=1),
            now=_NOW,
        )
    assert opened.value.reason == "OPEN_ORDER_LIMIT"


def test_two_tracks_do_not_share_writer_identity() -> None:
    ledger = MemoryLedger()
    direct, direct_digest, _broker = identities(_order())
    other = ApprovedOrder(
        symbol="AAPL",
        side="BUY",
        quantity=Decimal("1"),
        limit_price=_PRICE,
        order_type="LIMIT",
        time_in_force="DAY",
        campaign_id="camp",
        account_id="acct",
        session_id="sess",
        host="paper-api.alpaca.markets",
        track="STATSEDGE",
        provenance_id="abc123def456",
    )
    stats, stats_digest, _stats_broker = identities(other)
    ledger.record_intent(object(), direct, event_id="event_direct_0001")
    ledger.record_intent(object(), stats, event_id="event_stats_00001")
    assert direct.intent_id != stats.intent_id
    assert direct.client_order_id != stats.client_order_id
    assert direct_digest != stats_digest
    stored_direct = str(ledger.rows[direct.intent_id]["digest"])
    stored_stats = str(ledger.rows[stats.intent_id]["digest"])
    assert ledger.confirm(object(), direct.intent_id, stored_direct).intent_id == direct.intent_id
    assert ledger.confirm(object(), stats.intent_id, stored_stats).intent_id == stats.intent_id
