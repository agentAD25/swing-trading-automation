"""Offline PAPER lifecycle checks. No broker socket and no PostgreSQL."""

from __future__ import annotations

import ast
import json
import threading
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from swingtrade.alpaca_paper_dispatch import (
    PAPER_ORDER_URL,
    build_paper_order_request,
    dispatch_paper_order,
    reconcile_paper_order,
    rehearse_fixture_exchange,
    validate_paper_order_response,
)
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import (
    APPLICATION_DATABASE,
    IDENTITY_ALGORITHM,
    RUNTIME_ROLE_CERTIFIED,
    TEST_DATABASE,
    ApprovedOrder,
    ExecutableStatsEdgeInstruction,
    IntegratedPaperLedger,
    ObservationSet,
    SessionFacts,
    application_role_certified,
    approved_test_order,
    campaign_extension_proposal,
    classify_statsedge_handoff,
    consume_executable_statsedge,
    consume_research_candidate,
    economic_identity,
    identities,
    instruction_identity,
    operational_order_gate,
    recover_committed_lifecycle,
    rehearse_broker_outcome,
    require_prerequisites,
    run_lifecycle,
    statsedge_approved_order,
    v1_economic_identity,
)
from swingtrade.alpaca_paper_order_sim import MAX_NEW_PER_DAY, broker_client_order_id
from swingtrade.execution_ledger import LedgerConflict
from swingtrade.execution_ledger_paper import PaperAdmission, PaperIntent

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "src" / "swingtrade" / "alpaca_paper_lifecycle.py"
_NOW = datetime(2026, 12, 21, 15, 0, tzinfo=UTC)
_PRICE = Decimal("10")


@pytest.fixture(autouse=True)
def _offline_signed_campaign(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.authorize_campaign", lambda: None
    )


class MemoryLedger:
    """In-memory stand-in for the PAPER writer contract. Not a second store."""

    def __init__(self, campaign_ceiling: int | None = None) -> None:
        self.rows: dict[str, dict[str, object]] = {}
        self.clients: dict[str, str] = {}
        self.commits = 0
        self.closed = 0
        self.campaign_ceiling = campaign_ceiling
        self._lock = threading.Lock()

    def record_intent(
        self,
        connection: object,
        intent: PaperIntent,
        *,
        event_id: str,
        admission_ceiling: int | None = None,
        campaign_ceiling: int | None = None,
    ) -> PaperAdmission:
        del connection, event_id
        with self._lock:
            if campaign_ceiling is not None:
                self.campaign_ceiling = campaign_ceiling
            return self._record_intent_locked(intent, admission_ceiling)

    def _record_intent_locked(
        self, intent: PaperIntent, admission_ceiling: int | None
    ) -> PaperAdmission:
        existing = self.rows.get(intent.intent_id)
        digest = _writer_digest(intent)
        if existing is not None:
            if existing["digest"] != digest:
                raise LedgerConflict()
            return _admission(intent, str(existing["digest"]), inserted=False)
        owner = self.clients.get(intent.client_order_id)
        if owner is not None and owner != intent.intent_id:
            raise LedgerConflict()
        scoped = [
            row
            for row in self.rows.values()
            if row["campaign_id"] == intent.campaign_id
            and row["session_id"] == intent.session_id
            and row["daily_risk_id"] == intent.daily_risk_id
        ]
        campaign_rows = [
            row
            for row in self.rows.values()
            if row["campaign_id"] == intent.campaign_id
            and row["account_namespace"] == intent.account_namespace
        ]
        if admission_ceiling is not None and len(scoped) >= admission_ceiling:
            raise LedgerConflict()
        if self.campaign_ceiling is not None and len(campaign_rows) >= self.campaign_ceiling:
            raise LedgerConflict()
        from swingtrade.alpaca_paper_historical_recovery import admission_document_from_intent

        self.rows[intent.intent_id] = {
            "digest": digest,
            "attempt": "ADMITTED",
            "outcome": "NONE",
            "client": intent.client_order_id,
            "campaign_id": intent.campaign_id,
            "account_namespace": intent.account_namespace,
            "session_id": intent.session_id,
            "daily_risk_id": intent.daily_risk_id,
            "fill": None,
            "broker_order_id": "",
            "broker_status": "",
            "admission": admission_document_from_intent(intent, digest),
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
            campaign_id=str(row["campaign_id"]),
            campaign_binding="ab" * 32,
            account_namespace="account_placeholder",
            account_binding="cd" * 32,
            session_id=str(row["session_id"]),
            daily_risk_id=str(row["daily_risk_id"]),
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
        row["attempt"] = "SUBMISSION_NOTED"
        return self.confirm(connection, intent_id, str(row["digest"]))

    def record_outcome(
        self,
        connection: object,
        intent_id: str,
        outcome: str,
        *,
        event_id: str,
        fill_quantity: Decimal | None = None,
        broker_order_id: str | None = None,
        broker_status: str | None = None,
        observed_at: str | None = None,
    ) -> PaperAdmission:
        del connection, event_id, observed_at
        if outcome not in {"UNKNOWN", "ACKNOWLEDGED", "REJECTED", "FILL"}:
            raise LedgerConflict()
        row = self.rows[intent_id]
        if outcome == "FILL" and row["fill"] is not None and fill_quantity is not None:
            if fill_quantity < row["fill"]:  # type: ignore[operator]
                raise LedgerConflict()
        if (
            broker_order_id
            and row.get("broker_order_id")
            and row.get("broker_order_id") != broker_order_id
        ):
            raise LedgerConflict()
        row["outcome"] = outcome
        row["fill"] = fill_quantity if outcome == "FILL" else row["fill"]
        if broker_order_id:
            row["broker_order_id"] = broker_order_id
        if broker_status:
            row["broker_status"] = broker_status
        return self.confirm(object(), intent_id, str(row["digest"]))

    def recover(self, connection: object, intent_id: str, digest: str) -> object:
        confirmed = self.confirm(connection, intent_id, digest)
        row = self.rows[intent_id]
        return type(
            "Recovered",
            (),
            {
                "intent_id": confirmed.intent_id,
                "digest": confirmed.digest,
                "client_order_id": confirmed.client_order_id,
                "attempt_state": str(row["attempt"]),
                "outcome": str(row["outcome"]),
                "fill_quantity": "" if row["fill"] is None else str(row["fill"]),
                "broker_order_id": str(row.get("broker_order_id", "")),
                "broker_status": str(row.get("broker_status", "")),
                "authorizes_submission": False,
            },
        )()

    def load_admission(self, connection: object, intent_id: str) -> dict[str, object] | None:
        del connection
        row = self.rows.get(intent_id)
        if row is None:
            return None
        stored = row.get("admission")
        return stored if isinstance(stored, dict) else None

    def list_admissions(self, connection: object) -> tuple[dict[str, object], ...]:
        del connection
        documents: list[dict[str, object]] = []
        for row in self.rows.values():
            stored = row.get("admission")
            if isinstance(stored, dict):
                documents.append(stored)
        return tuple(documents)

    def counters(
        self, connection: object, campaign_id: str, session_id: str, daily_risk_id: str
    ) -> dict[str, int]:
        del connection
        scoped = [
            row
            for row in self.rows.values()
            if row["campaign_id"] == campaign_id
            and row["session_id"] == session_id
            and row["daily_risk_id"] == daily_risk_id
        ]
        return {
            "admissions": len(scoped),
            "exclusive_attempts": sum(1 for row in scoped if row["attempt"] != "ADMITTED"),
            "submissions": sum(1 for row in scoped if row["attempt"] == "SUBMISSION_NOTED"),
            "fills": sum(1 for row in scoped if row["outcome"] == "FILL"),
        }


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


def _writer_digest(intent: PaperIntent) -> str:
    from swingtrade.alpaca_paper_lifecycle import accepted_writer_digest

    return accepted_writer_digest(intent)


def _order(price: Decimal = _PRICE, instruction_id: str = "direct_aapl_test_a") -> ApprovedOrder:
    return approved_test_order(
        limit_price=price,
        campaign_id="camp",
        account_id="acct",
        session_id="sess",
        instruction_id=instruction_id,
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

    def close(self, connection: object) -> None:
        del connection
        self.ledger.closed += 1


class _UnitSynthetic:
    synthetic_boundary = True

    def exchange(self, request: dict[str, str]) -> dict[str, object]:
        return {
            "status": "accepted",
            "client_order_id": request["client_order_id"],
            "symbol": "AAPL",
            "id": "paper-unit-1",
            "filled_qty": "0",
        }


def _run(ledger: MemoryLedger, order: ApprovedOrder | None = None, **overrides: object):
    links = Connections(ledger)
    values: dict[str, object] = {
        "order": order or _order(),
        "session": _session(),
        "observed": _observed(),
        "ledger": ledger,
        "now": _NOW,
        "open_writer": links.open,
        "open_reader": links.open,
        "commit": links.commit,
        "close": links.close,
        "synthetic": _UnitSynthetic(),
    }
    values.update(overrides)
    return run_lifecycle(**values), links  # type: ignore[arg-type]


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
    first = identities(order, observed_at=_NOW)
    second = identities(order, observed_at=_NOW)
    assert first == second
    intent, identity, broker_id = first
    assert intent.environment == "alpaca_paper"
    assert broker_id == broker_client_order_id(identity)
    assert broker_id != intent.client_order_id
    assert instruction_identity(order) == identity
    assert economic_identity(order) == economic_identity(_order())
    assert economic_identity(order) != economic_identity(_order(Decimal("11")))
    assert instruction_identity(order) == instruction_identity(_order(Decimal("11")))
    assert economic_identity(_order(Decimal("10.0"))) == economic_identity(_order(Decimal("10")))


def test_lifecycle_persists_confirms_and_stops_before_submit() -> None:
    ledger = MemoryLedger()
    calls = {"n": 0}

    def transport(request: dict[str, str]) -> dict[str, object]:
        del request
        calls["n"] += 1
        return {"status": "accepted"}

    result, links = _run(ledger, transport=transport)
    assert result.reason == "ACKNOWLEDGED"
    assert result.submit_calls == 1
    assert result.resubmit_permitted is False
    assert result.submit_permitted is False
    assert calls["n"] == 0
    assert ledger.commits >= 2
    assert links.opens >= 3
    assert ledger.closed == links.opens
    intent, identity, _broker = identities(_order(), observed_at=_NOW)
    stored = str(ledger.rows[intent.intent_id]["digest"])
    assert result.digest == stored
    assert result.digest != identity
    assert result.digest != economic_identity(_order())
    assert RUNTIME_ROLE_CERTIFIED is False
    assert APPLICATION_DATABASE != TEST_DATABASE


def test_consumer_digest_cannot_confirm_writer_row() -> None:
    ledger = MemoryLedger()
    _run(ledger)
    intent, identity, _broker = identities(_order(), observed_at=_NOW)
    with pytest.raises(LedgerConflict):
        ledger.confirm(object(), intent.intent_id, identity)
    with pytest.raises(LedgerConflict):
        ledger.confirm(object(), intent.intent_id, economic_identity(_order()))


def test_duplicate_economic_identity_does_not_resubmit() -> None:
    ledger = MemoryLedger()
    first, _links = _run(ledger)
    second, _links = _run(ledger)
    assert first.reason == "ACKNOWLEDGED"
    assert second.reason == "ECONOMIC_REPLAY"
    assert second.submit_calls == 0
    assert second.broker_client_order_id == first.broker_client_order_id


def test_conflicting_economic_identity_is_rejected() -> None:
    ledger = MemoryLedger()
    _run(ledger)
    with pytest.raises(GrantError) as caught:
        _run(ledger, order=_order(Decimal("11")))
    assert caught.value.reason == "ECONOMIC_IDENTITY_CONFLICT"


def test_duplicate_client_order_id_conflicts() -> None:
    ledger = MemoryLedger()
    intent, _identity, _broker = identities(_order(), observed_at=_NOW)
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
            open_reader=links.open,
            commit=links.commit,
            synthetic=_UnitSynthetic(),
        )
    assert caught.value.reason == "COMMIT_UNCONFIRMED"


def test_exclusive_attempt_collision_stops() -> None:
    ledger = MemoryLedger()
    intent, _identity, _broker = identities(_order(), observed_at=_NOW)
    ledger.record_intent(object(), intent, event_id="event_claim_0001")
    ledger.rows[intent.intent_id]["attempt"] = "EXCLUSIVE"

    def replay_insert(
        connection: object,
        stored: PaperIntent,
        *,
        event_id: str,
        admission_ceiling: int | None = None,
        campaign_ceiling: int | None = None,
    ) -> PaperAdmission:
        del connection, event_id, admission_ceiling, campaign_ceiling
        return _admission(stored, _writer_digest(stored), inserted=True)

    ledger.record_intent = replay_insert  # type: ignore[method-assign]
    with pytest.raises(GrantError) as caught:
        _run(ledger)
    assert caught.value.reason == "EXCLUSIVE_ATTEMPT_COLLISION"


def test_commit_timeout_does_not_submit() -> None:
    ledger = MemoryLedger()
    links = Connections(ledger)

    def boom(connection: object) -> None:
        del connection
        raise TimeoutError

    with pytest.raises(GrantError) as caught:
        run_lifecycle(
            _order(),
            _session(),
            _observed(),
            ledger,
            now=_NOW,
            open_writer=links.open,
            open_reader=links.open,
            commit=boom,
            synthetic=_UnitSynthetic(),
        )
    assert caught.value.reason == "COMMIT_UNCERTAIN"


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
    calls = {"n": 0}

    def transport(request: dict[str, str]) -> dict[str, object]:
        del request
        calls["n"] += 1
        raise TimeoutError

    result, _links = _run(ledger, transport=transport, prior_outcome="UNKNOWN")
    assert result.reason == "AMBIGUOUS_RESULT_NO_RESUBMIT"
    assert result.submit_calls == 0
    assert calls["n"] == 0
    assert result.broker_client_order_id == identities(_order(), observed_at=_NOW)[2]


def test_broker_timeout_rejection_and_partial_fill_do_not_resubmit() -> None:
    broker_id = identities(_order(), observed_at=_NOW)[2]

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
    assert application_role_certified() is False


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
    assert "admission.digest" in source
    assert "admission_ceiling=MAX_NEW_PER_DAY" in source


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
        provenance_id="abc123def456abc123def456abc123def456abc123def456abc123def456abcd",
        instruction_id="statsedge_instruction_01",
    )
    assert instruction_identity(direct) != instruction_identity(stats)
    assert identities(direct, observed_at=_NOW)[2] != identities(stats, observed_at=_NOW)[2]
    assert instruction_identity(direct) == instruction_identity(_order())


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
            assert proposal["proposed_notional_bounds"] == "OPERATOR_DECISION_REQUIRED"


def test_research_flags_cannot_build_an_order() -> None:
    record = {
        "record_id": "a" * 64,
        "mentioned_symbols": ["AAPL"],
        "completeness": "COMPLETE",
        "handoff": True,
        "economic_dispatch": False,
        "order_intent": "NONE",
        "article_access": "FULL",
    }
    decision = classify_statsedge_handoff(record)
    assert decision["eligible_for_paper_campaign"] is False
    with pytest.raises(GrantError) as caught:
        statsedge_approved_order(
            record,
            limit_price=_PRICE,
            campaign_id="camp",
            account_id="acct",
            session_id="sess",
        )
    assert caught.value.reason == "STATSEDGE_NOT_ELIGIBLE"


def test_executable_statsedge_uses_same_lifecycle() -> None:
    instruction = ExecutableStatsEdgeInstruction(
        instruction_id="statsedge_instruction_01",
        provenance_id="b" * 64,
        authenticity="AUTHENTICATED",
        completeness="COMPLETE",
        current_validity="CURRENT",
        historical_replay=False,
        symbol="AAPL",
        side="BUY",
        quantity=Decimal("1"),
        limit_price=_PRICE,
        order_type="LIMIT",
        time_in_force="DAY",
        amendment_of=None,
        campaign_eligible=True,
    )
    order = consume_executable_statsedge(
        instruction, campaign_id="camp", account_id="acct", session_id="sess"
    )
    ledger = MemoryLedger()
    result, _links = _run(ledger, order=order)
    assert result.reason == "ACKNOWLEDGED"
    assert result.submit_calls == 1
    replay = ExecutableStatsEdgeInstruction(
        instruction_id="statsedge_instruction_01",
        provenance_id="b" * 64,
        authenticity="AUTHENTICATED",
        completeness="COMPLETE",
        current_validity="CURRENT",
        historical_replay=True,
        symbol="AAPL",
        side="BUY",
        quantity=Decimal("1"),
        limit_price=_PRICE,
        order_type="LIMIT",
        time_in_force="DAY",
        amendment_of=None,
        campaign_eligible=True,
    )
    with pytest.raises(GrantError) as caught:
        consume_executable_statsedge(
            replay, campaign_id="camp", account_id="acct", session_id="sess"
        )
    assert caught.value.reason == "HISTORICAL_REPLAY_NOT_EXECUTABLE"


def test_missing_statsedge_economics_are_not_defaulted() -> None:
    instruction = ExecutableStatsEdgeInstruction(
        instruction_id="statsedge_instruction_02",
        provenance_id="c" * 64,
        authenticity="AUTHENTICATED",
        completeness="COMPLETE",
        current_validity="CURRENT",
        historical_replay=False,
        symbol="AAPL",
        side="BUY",
        quantity=Decimal("1"),
        limit_price=Decimal("0"),
        order_type="LIMIT",
        time_in_force="DAY",
        amendment_of=None,
        campaign_eligible=True,
    )
    with pytest.raises(GrantError) as caught:
        consume_executable_statsedge(
            instruction, campaign_id="camp", account_id="acct", session_id="sess"
        )
    assert caught.value.reason == "LIMIT_PRICE_REJECTED"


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
    direct, _direct_identity, _broker = identities(_order(), observed_at=_NOW)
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
        provenance_id="abc123def456abc123def456abc123def456abc123def456abc123def456abcd",
        instruction_id="statsedge_instruction_01",
    )
    stats, _stats_identity, _stats_broker = identities(other, observed_at=_NOW)
    ledger.record_intent(object(), direct, event_id="event_direct_0001")
    ledger.record_intent(object(), stats, event_id="event_stats_00001")
    assert direct.intent_id != stats.intent_id
    assert direct.client_order_id != stats.client_order_id
    assert direct.daily_risk_id == stats.daily_risk_id
    stored_direct = str(ledger.rows[direct.intent_id]["digest"])
    stored_stats = str(ledger.rows[stats.intent_id]["digest"])
    assert stored_direct != stored_stats
    assert ledger.confirm(object(), direct.intent_id, stored_direct).intent_id == direct.intent_id
    assert ledger.confirm(object(), stats.intent_id, stored_stats).intent_id == stats.intent_id
    counts = ledger.counters(
        object(), direct.campaign_id, direct.session_id, direct.daily_risk_id
    )
    assert counts["admissions"] == 2


def test_distinct_instructions_with_identical_economics_stay_independent() -> None:
    first = identities(_order(instruction_id="direct_aapl_test_a"), observed_at=_NOW)
    second = identities(_order(instruction_id="direct_aapl_test_b"), observed_at=_NOW)
    assert first[0].intent_id != second[0].intent_id
    assert first[2] != second[2]
    assert first[0].daily_risk_id == second[0].daily_risk_id


def test_session_change_does_not_mint_a_new_economic_identity() -> None:
    first = identities(_order(), observed_at=_NOW)
    changed = approved_test_order(
        limit_price=_PRICE,
        campaign_id="camp",
        account_id="acct",
        session_id="other_session",
    )
    second = identities(changed, observed_at=_NOW)
    assert first[0].intent_id == second[0].intent_id
    assert first[0].session_id == second[0].session_id
    assert first[0].daily_risk_id == second[0].daily_risk_id
    assert first[2] == second[2]


def test_v1_identity_remains_recoverable() -> None:
    order = _order()
    recovered = v1_economic_identity(order)
    assert recovered != instruction_identity(order)
    assert IDENTITY_ALGORITHM == "lane2.paper.instruction.v2"
    assert len(recovered) == 64


def test_admission_ceiling_blocks_a_fourth_same_day_intent() -> None:
    ledger = MemoryLedger()
    for index in range(MAX_NEW_PER_DAY):
        _run(ledger, order=_order(instruction_id=f"direct_aapl_test_{index}"))
    with pytest.raises(GrantError) as caught:
        _run(ledger, order=_order(instruction_id="direct_aapl_test_overflow"))
    assert caught.value.reason == "ECONOMIC_IDENTITY_CONFLICT"


def test_unknown_first_order_blocks_unsafe_progression() -> None:
    with pytest.raises(GrantError) as caught:
        require_prerequisites(
            _order(instruction_id="direct_aapl_test_b"),
            _session(),
            _observed(open_orders=1, campaign_count=1, day_count=1),
            now=_NOW,
        )
    assert caught.value.reason == "OPEN_ORDER_LIMIT"


def test_dispatch_source_builds_request_and_stays_denied() -> None:
    order = _order()
    broker_id = identities(order, observed_at=_NOW)[2]
    body = build_paper_order_request(order, broker_client_order_id=broker_id)
    assert body["symbol"] == "AAPL"
    assert body["qty"] == "1"
    assert body["side"] == "buy"
    assert PAPER_ORDER_URL == "https://paper-api.alpaca.markets/v2/orders"
    calls = {"n": 0}

    def transport(method: str, url: str, payload: bytes) -> dict[str, object]:
        del method, url, payload
        calls["n"] += 1
        return {"status": "accepted"}

    with pytest.raises(GrantError) as caught:
        dispatch_paper_order(order, broker_client_order_id=broker_id, transport=transport)
    assert caught.value.reason == "ORDER_DURABILITY_UNAVAILABLE"
    assert calls["n"] == 0
    with pytest.raises(GrantError) as lookup:
        reconcile_paper_order(broker_client_order_id=broker_id)
    assert lookup.value.reason == "ORDER_DURABILITY_UNAVAILABLE"


def test_broker_identity_conflict_fails_closed() -> None:
    with pytest.raises(GrantError) as caught:
        validate_paper_order_response(
            {"status": "accepted", "client_order_id": "lane2other", "id": "abc"},
            broker_client_order_id="lane2expected",
            quantity=Decimal("1"),
        )
    assert caught.value.reason == "BROKER_IDENTITY_CONFLICT"


def test_confirmed_rejection_is_not_stored_as_unknown() -> None:
    source = SOURCE.read_text(encoding="utf-8")
    assert "BROKER_REJECTED_UNPERSISTABLE" in source
    mapped = 'stored = outcome if outcome in {"UNKNOWN", "ACKNOWLEDGED", "FILL"} else "UNKNOWN"'
    assert mapped not in source
    canceled = rehearse_broker_outcome(
        lambda request: {"status": "canceled", "client_order_id": request["client_order_id"]},
        broker_client_order_id=identities(_order(), observed_at=_NOW)[2],
    )
    assert canceled.outcome == "REJECTED"


def test_recover_reads_exact_committed_attempt_state() -> None:
    ledger = MemoryLedger()
    result, _links = _run(ledger)
    intent, _identity, _broker = identities(_order(), observed_at=_NOW)
    recovered = recover_committed_lifecycle(
        ledger, object(), intent.intent_id, str(result.digest)
    )
    assert recovered.intent_id == intent.intent_id
    assert recovered.digest == result.digest
    assert recovered.attempt_state == "SUBMISSION_NOTED"
    assert recovered.authorizes_submission is False


def test_integrated_writer_without_recover_fails_closed() -> None:
    adapter = IntegratedPaperLedger()
    recover = getattr(
        __import__("swingtrade.execution_ledger_paper", fromlist=["recover_paper_lifecycle"]),
        "recover_paper_lifecycle",
        None,
    )
    if recover is not None:
        pytest.skip("FINAL_WRITER_RECOVERY_PRESENT")
    with pytest.raises(GrantError) as caught:
        adapter.recover(object(), "i" + "a" * 20, "ab" * 32)
    assert caught.value.reason == "WRITER_RECOVERY_UNAVAILABLE"


def test_new_trading_day_changes_daily_risk_and_keeps_campaign_session() -> None:
    first = identities(_order(), observed_at=_NOW)
    later = identities(_order(), observed_at=_NOW + timedelta(days=1))
    assert first[0].intent_id == later[0].intent_id
    assert first[0].session_id == later[0].session_id
    assert first[0].daily_risk_id != later[0].daily_risk_id
    assert first[2] == later[2]


def test_campaign_limit_blocks_ninth_observed_order() -> None:
    with pytest.raises(GrantError) as caught:
        require_prerequisites(
            _order(),
            _session(),
            _observed(campaign_count=8, day_count=0),
            now=_NOW,
        )
    assert caught.value.reason == "RISK_LIMIT_EXHAUSTED"


def test_partial_fill_then_larger_fill_is_monotonic() -> None:
    ledger = MemoryLedger()
    intent, _identity, _broker = identities(_order(), observed_at=_NOW)
    ledger.record_intent(object(), intent, event_id="event_fill_000001")
    digest = str(ledger.rows[intent.intent_id]["digest"])
    ledger.record_outcome(
        object(),
        intent.intent_id,
        "FILL",
        event_id="event_fill_000002",
        fill_quantity=Decimal("0.5"),
        broker_order_id="broker-1",
        broker_status="partially_filled",
    )
    ledger.record_outcome(
        object(),
        intent.intent_id,
        "FILL",
        event_id="event_fill_000003",
        fill_quantity=Decimal("1"),
        broker_order_id="broker-1",
        broker_status="filled",
    )
    recovered = recover_committed_lifecycle(ledger, object(), intent.intent_id, digest)
    assert recovered.fill_quantity == "1"
    with pytest.raises(LedgerConflict):
        ledger.record_outcome(
            object(),
            intent.intent_id,
            "FILL",
            event_id="event_fill_000004",
            fill_quantity=Decimal("0.25"),
            broker_order_id="broker-1",
        )


def test_broker_outcome_cannot_be_reattributed() -> None:
    ledger = MemoryLedger()
    first, _links = _run(ledger, order=_order(instruction_id="direct_aapl_test_a"))
    second, _links = _run(ledger, order=_order(instruction_id="direct_aapl_test_b"))
    intent_a, _id_a, broker_a = identities(
        _order(instruction_id="direct_aapl_test_a"), observed_at=_NOW
    )
    intent_b, _id_b, broker_b = identities(
        _order(instruction_id="direct_aapl_test_b"), observed_at=_NOW
    )
    recovered_a = recover_committed_lifecycle(
        ledger, object(), intent_a.intent_id, str(first.digest)
    )
    recovered_b = recover_committed_lifecycle(
        ledger, object(), intent_b.intent_id, str(second.digest)
    )
    assert recovered_a.broker_order_id == "paper-unit-1"
    assert recovered_b.broker_order_id == "paper-unit-1"
    assert recovered_a.intent_id != recovered_b.intent_id
    assert broker_a != broker_b
    with pytest.raises(LedgerConflict):
        ledger.confirm(object(), intent_b.intent_id, str(first.digest))


def test_fixture_exchange_validates_without_opening_dispatch() -> None:
    order = _order()
    broker_id = identities(order, observed_at=_NOW)[2]
    calls = {"n": 0}

    def transport(request: dict[str, str]) -> dict[str, object]:
        calls["n"] += 1
        return {
            "status": "accepted",
            "client_order_id": request["client_order_id"],
            "symbol": "AAPL",
            "id": "paper-order-1",
        }

    outcome, fill, provider_id = rehearse_fixture_exchange(
        transport, order, broker_client_order_id=broker_id
    )
    assert outcome == "ACKNOWLEDGED"
    assert fill is None
    assert provider_id == "paper-order-1"
    assert calls["n"] == 1
    with pytest.raises(GrantError) as caught:
        dispatch_paper_order(order, broker_client_order_id=broker_id)
    assert caught.value.reason == "ORDER_DURABILITY_UNAVAILABLE"


def test_concurrent_distinct_admissions_keep_separate_identities() -> None:
    ledger = MemoryLedger()
    first = identities(_order(instruction_id="direct_aapl_test_a"), observed_at=_NOW)[0]
    second = identities(_order(instruction_id="direct_aapl_test_b"), observed_at=_NOW)[0]
    ledger.record_intent(object(), first, event_id="event_conc_000001")
    ledger.record_intent(object(), second, event_id="event_conc_000002")
    assert first.intent_id != second.intent_id
    assert ledger.rows[first.intent_id]["digest"] != ledger.rows[second.intent_id]["digest"]


def test_second_claim_cannot_take_exclusive_ownership() -> None:
    ledger = MemoryLedger()
    intent, _identity, _broker = identities(_order(), observed_at=_NOW)
    ledger.record_intent(object(), intent, event_id="event_own_0000001")
    first = ledger.claim_attempt(object(), intent.intent_id, event_id="event_own_0000002")
    second = ledger.claim_attempt(object(), intent.intent_id, event_id="event_own_0000003")
    assert first.inserted is True
    assert second.inserted is False
