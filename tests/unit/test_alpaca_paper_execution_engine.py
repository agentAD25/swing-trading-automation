"""Offline PAPER execution-engine checks. Synthetic transport only."""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from swingtrade.alpaca_paper_campaign import LIVE_HOST, classify_route
from swingtrade.alpaca_paper_dispatch import (
    PAPER_ORDER_URL,
    SyntheticPaperTransport,
    dispatch_paper_order,
    dispatch_synthetic_paper_order,
    paper_https_order_transport,
)
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import (
    ExecutableStatsEdgeInstruction,
    ObservationSet,
    SessionFacts,
    approved_test_order,
    campaign_extension_proposal,
    consume_executable_statsedge,
    evaluate_acceptance_authority,
    identities,
    recover_after_restart,
    require_prerequisites,
    run_lifecycle,
)
from swingtrade.alpaca_paper_order_sim import MAX_NEW_CAMPAIGN, MAX_NEW_PER_DAY
from swingtrade.execution_ledger import LedgerConflict
from tests.unit.test_alpaca_paper_lifecycle import Connections, MemoryLedger

_NOW = datetime(2026, 12, 21, 15, 0, tzinfo=UTC)
_PRICE = Decimal("10")


def _order(instruction_id: str = "direct_aapl_test_a", price: Decimal = _PRICE):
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


def _stats(**overrides: object) -> ExecutableStatsEdgeInstruction:
    values: dict[str, object] = {
        "instruction_id": "statsedge_instruction_01",
        "provenance_id": "b" * 64,
        "authenticity": "AUTHENTICATED",
        "completeness": "COMPLETE",
        "current_validity": "CURRENT",
        "historical_replay": False,
        "symbol": "AAPL",
        "side": "BUY",
        "quantity": Decimal("1"),
        "limit_price": _PRICE,
        "order_type": "LIMIT",
        "time_in_force": "DAY",
        "amendment_of": None,
        "campaign_eligible": True,
    }
    values.update(overrides)
    return ExecutableStatsEdgeInstruction(**values)  # type: ignore[arg-type]


def _run(ledger: MemoryLedger, **overrides: object):
    links = Connections(ledger)
    values: dict[str, object] = {
        "order": _order(),
        "session": _session(),
        "observed": _observed(),
        "ledger": ledger,
        "now": _NOW,
        "open_writer": links.open,
        "open_reader": links.open,
        "commit": links.commit,
        "close": links.close,
    }
    values.update(overrides)
    return run_lifecycle(**values), links  # type: ignore[arg-type]


def _ack(request: dict[str, str]) -> dict[str, object]:
    return {
        "status": "accepted",
        "client_order_id": request["client_order_id"],
        "symbol": "AAPL",
        "id": "paper-order-1",
        "filled_qty": "0",
    }


def test_production_dispatch_and_https_transport_stay_closed() -> None:
    order = _order()
    broker_id = identities(order, observed_at=_NOW)[2]
    with pytest.raises(GrantError) as denied:
        dispatch_paper_order(order, broker_client_order_id=broker_id)
    assert denied.value.reason == "ORDER_DURABILITY_UNAVAILABLE"
    with pytest.raises(GrantError) as https:
        paper_https_order_transport("POST", PAPER_ORDER_URL, b"{}")
    assert https.value.reason == "ORDER_DURABILITY_UNAVAILABLE"
    with pytest.raises(GrantError) as live:
        classify_route("POST", f"https://{LIVE_HOST}/v2/orders")
    assert live.value.reason == "LIVE_HOST_DENIED"


def test_synthetic_engine_reaches_provider_only_after_durable_submission() -> None:
    ledger = MemoryLedger()
    transport = SyntheticPaperTransport(_ack)
    result, _links = _run(ledger, synthetic=transport)
    intent, _identity, broker_id = identities(_order(), observed_at=_NOW)
    recovered = recover_after_restart(
        ledger, object(), intent.intent_id, str(result.digest)
    )
    assert result.reason == "ACKNOWLEDGED"
    assert result.submit_calls == 1
    assert len(transport.calls) == 1
    assert transport.calls[0]["client_order_id"] == broker_id
    assert ledger.rows[intent.intent_id]["attempt"] == "SUBMISSION_NOTED"
    assert ledger.rows[intent.intent_id]["broker_order_id"] == "paper-order-1"
    assert recovered.reason == "RECONCILE_REQUIRED"
    replay, _links = _run(ledger, synthetic=transport)
    assert replay.reason == "ECONOMIC_REPLAY"
    assert len(transport.calls) == 1


def test_missing_prerequisite_prevents_synthetic_transport() -> None:
    ledger = MemoryLedger()
    transport = SyntheticPaperTransport(_ack)
    with pytest.raises(GrantError) as caught:
        _run(ledger, session=_session(signed_campaign_ok=False), synthetic=transport)
    assert caught.value.reason == "SIGNED_AUTHORIZATION_ABSENT"
    assert transport.calls == []


def test_generic_transport_cannot_open_synthetic_lifecycle() -> None:
    ledger = MemoryLedger()
    calls = {"n": 0}

    def generic(request: dict[str, str]) -> dict[str, object]:
        calls["n"] += 1
        return _ack(request)

    with pytest.raises(GrantError) as caught:
        _run(ledger, synthetic=generic)
    assert caught.value.reason == "SYNTHETIC_BOUNDARY_REQUIRED"
    assert calls["n"] == 0


def test_synthetic_rejection_partial_full_and_unknown() -> None:
    rejected = SyntheticPaperTransport(
        lambda request: {
            "status": "rejected",
            "client_order_id": request["client_order_id"],
            "id": "paper-reject-1",
        }
    )
    result, _links = _run(MemoryLedger(), synthetic=rejected)
    assert result.reason == "REJECTED"

    canceled = SyntheticPaperTransport(
        lambda request: {
            "status": "canceled",
            "client_order_id": request["client_order_id"],
            "id": "paper-cancel-1",
        }
    )
    result, _links = _run(MemoryLedger(), synthetic=canceled)
    assert result.reason == "REJECTED"

    partial = SyntheticPaperTransport(
        lambda request: {
            "status": "partially_filled",
            "filled_qty": "0.5",
            "client_order_id": request["client_order_id"],
            "symbol": "AAPL",
            "id": "paper-partial-1",
        }
    )
    ledger = MemoryLedger()
    result, _links = _run(ledger, synthetic=partial)
    intent = identities(_order(), observed_at=_NOW)[0]
    assert result.reason == "FILL"
    ledger.record_outcome(
        object(),
        intent.intent_id,
        "FILL",
        event_id="event_fill_full_0001",
        fill_quantity=Decimal("1"),
        broker_order_id="paper-partial-1",
        broker_status="filled",
    )
    assert str(ledger.rows[intent.intent_id]["fill"]) == "1"

    timeout = SyntheticPaperTransport(_ack, fault="timeout")
    unknown, _links = _run(MemoryLedger(), synthetic=timeout)
    assert unknown.reason == "BROKER_OUTCOME_UNKNOWN"
    retry, _links = _run(
        MemoryLedger(), synthetic=timeout, prior_outcome="UNKNOWN"
    )
    assert retry.reason == "AMBIGUOUS_RESULT_NO_RESUBMIT"


def test_two_track_matrix_and_exposure_blocks() -> None:
    direct = _order()
    stats = consume_executable_statsedge(
        _stats(), campaign_id="camp", account_id="acct", session_id="sess"
    )
    assert identities(direct, observed_at=_NOW)[0].intent_id != identities(
        stats, observed_at=_NOW
    )[0].intent_id
    other_econ = consume_executable_statsedge(
        _stats(instruction_id="statsedge_instruction_02", limit_price=Decimal("11")),
        campaign_id="camp",
        account_id="acct",
        session_id="sess",
    )
    assert identities(stats, observed_at=_NOW)[0].intent_id != identities(
        other_econ, observed_at=_NOW
    )[0].intent_id
    assert identities(stats, observed_at=_NOW)[2] != identities(other_econ, observed_at=_NOW)[2]
    with pytest.raises(GrantError) as opened:
        require_prerequisites(
            stats, _session(), _observed(open_orders=1, campaign_count=1, day_count=1), now=_NOW
        )
    assert opened.value.reason == "OPEN_ORDER_LIMIT"
    with pytest.raises(GrantError) as filled:
        require_prerequisites(
            stats,
            _session(),
            _observed(position=Decimal("1"), campaign_count=1, day_count=1),
            now=_NOW,
        )
    assert filled.value.reason == "POSITION_LIMIT"
    with pytest.raises(GrantError) as daily:
        require_prerequisites(stats, _session(), _observed(day_count=3), now=_NOW)
    assert daily.value.reason == "RISK_LIMIT_EXHAUSTED"
    with pytest.raises(GrantError) as campaign:
        require_prerequisites(stats, _session(), _observed(campaign_count=8), now=_NOW)
    assert campaign.value.reason == "RISK_LIMIT_EXHAUSTED"
    with pytest.raises(GrantError) as symbol:
        consume_executable_statsedge(
            _stats(symbol="MSFT"), campaign_id="camp", account_id="acct", session_id="sess"
        )
    assert symbol.value.reason == "CAMPAIGN_EXTENSION_REQUIRED"
    with pytest.raises(GrantError) as incomplete:
        consume_executable_statsedge(
            _stats(completeness="INCOMPLETE"),
            campaign_id="camp",
            account_id="acct",
            session_id="sess",
        )
    assert incomplete.value.reason == "INSTRUCTION_INCOMPLETE"
    with pytest.raises(GrantError) as stale:
        consume_executable_statsedge(
            _stats(current_validity="STALE"),
            campaign_id="camp",
            account_id="acct",
            session_id="sess",
        )
    assert stale.value.reason == "INSTRUCTION_NOT_CURRENT"
    proposal = campaign_extension_proposal("MSFT", _stats(symbol="MSFT"))
    assert proposal["authorized"] is False
    assert proposal["required_side"] == "BUY"
    assert proposal["proposed_notional_bounds"] == "OPERATOR_DECISION_REQUIRED"


def test_one_order_outcome_cannot_bind_to_the_other() -> None:
    ledger = MemoryLedger()
    first = SyntheticPaperTransport(
        lambda request: {
            "status": "accepted",
            "client_order_id": request["client_order_id"],
            "symbol": "AAPL",
            "id": "paper-a",
        }
    )
    second = SyntheticPaperTransport(
        lambda request: {
            "status": "accepted",
            "client_order_id": request["client_order_id"],
            "symbol": "AAPL",
            "id": "paper-b",
        }
    )
    result_a, _links = _run(ledger, order=_order("direct_aapl_test_a"), synthetic=first)
    result_b, _links = _run(ledger, order=_order("direct_aapl_test_b"), synthetic=second)
    intent_a = identities(_order("direct_aapl_test_a"), observed_at=_NOW)[0]
    intent_b = identities(_order("direct_aapl_test_b"), observed_at=_NOW)[0]
    assert result_a.digest != result_b.digest
    assert ledger.rows[intent_a.intent_id]["broker_order_id"] == "paper-a"
    assert ledger.rows[intent_b.intent_id]["broker_order_id"] == "paper-b"
    with pytest.raises(LedgerConflict):
        ledger.confirm(object(), intent_b.intent_id, str(result_a.digest))


def test_synthetic_campaign_ceiling_across_days_sessions_and_replay() -> None:
    ledger = MemoryLedger(campaign_ceiling=MAX_NEW_CAMPAIGN)
    days = (
        datetime(2026, 12, 21, 15, 0, tzinfo=UTC),
        datetime(2026, 12, 22, 15, 0, tzinfo=UTC),
        datetime(2026, 12, 23, 15, 0, tzinfo=UTC),
    )
    admitted = 0
    for day_index, day in enumerate(days):
        count = 3 if day_index < 2 else 2
        for item in range(count):
            order = approved_test_order(
                limit_price=_PRICE,
                campaign_id="camp",
                account_id="acct",
                session_id=f"sess_{day_index}",
                instruction_id=f"direct_aapl_day{day_index}_{item}",
            )
            intent = identities(order, observed_at=day)[0]
            ledger.record_intent(
                object(),
                intent,
                event_id=f"event_camp_{admitted:04d}",
                admission_ceiling=MAX_NEW_PER_DAY,
            )
            admitted += 1
    assert admitted == 8
    replay = identities(
        approved_test_order(
            limit_price=_PRICE,
            campaign_id="camp",
            account_id="acct",
            session_id="sess_replay",
            instruction_id="direct_aapl_day0_0",
        ),
        observed_at=days[0],
    )[0]
    replayed = ledger.record_intent(
        object(), replay, event_id="event_camp_replay", admission_ceiling=MAX_NEW_PER_DAY
    )
    assert replayed.inserted is False
    ninth = identities(
        approved_test_order(
            limit_price=_PRICE,
            campaign_id="camp",
            account_id="acct",
            session_id="sess_new",
            instruction_id="direct_aapl_ninth",
        ),
        observed_at=days[2],
    )[0]
    with pytest.raises(LedgerConflict):
        ledger.record_intent(
            object(), ninth, event_id="event_camp_ninth", admission_ceiling=MAX_NEW_PER_DAY
        )
    other = identities(
        approved_test_order(
            limit_price=_PRICE,
            campaign_id="other",
            account_id="acct",
            session_id="sess",
            instruction_id="direct_aapl_other",
        ),
        observed_at=days[2],
    )[0]
    isolated = ledger.record_intent(
        object(), other, event_id="event_camp_other", admission_ceiling=MAX_NEW_PER_DAY
    )
    assert isolated.inserted is True


def test_concurrent_eighth_allocation_has_one_winner() -> None:
    ledger = MemoryLedger(campaign_ceiling=MAX_NEW_CAMPAIGN)
    days = (
        datetime(2026, 12, 21, 15, 0, tzinfo=UTC),
        datetime(2026, 12, 22, 15, 0, tzinfo=UTC),
        datetime(2026, 12, 23, 15, 0, tzinfo=UTC),
    )
    seeded = 0
    for day_index, day in enumerate(days):
        count = 3 if day_index < 2 else 1
        for item in range(count):
            intent = identities(
                _order(f"direct_aapl_pre_{day_index}_{item}"), observed_at=day
            )[0]
            ledger.record_intent(
                object(),
                intent,
                event_id=f"event_pre_{seeded:04d}",
                admission_ceiling=MAX_NEW_PER_DAY,
            )
            seeded += 1
    winners: list[str] = []
    errors: list[str] = []

    def admit(instruction_id: str) -> None:
        intent = identities(_order(instruction_id), observed_at=days[2])[0]
        try:
            result = ledger.record_intent(
                object(),
                intent,
                event_id=f"event_{instruction_id[-8:]}",
                admission_ceiling=MAX_NEW_PER_DAY,
            )
            if result.inserted:
                winners.append(instruction_id)
        except LedgerConflict:
            errors.append(instruction_id)

    threads = [
        threading.Thread(target=admit, args=("direct_aapl_race_a",)),
        threading.Thread(target=admit, args=("direct_aapl_race_b",)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(winners) == 1
    assert len(errors) == 1


def test_fabricated_runner_evidence_is_rejected() -> None:
    assert (
        evaluate_acceptance_authority(
            postgres_evidence="PASS",
            application_role_evidence="NOT_RUN",
            operational_release="DENIED",
            instruction_id="direct_aapl_test_a",
            expected_instruction_id="direct_aapl_test_a",
            session_fresh=True,
        )
        == "FABRICATED_POSTGRES_EVIDENCE"
    )
    assert (
        evaluate_acceptance_authority(
            postgres_evidence="NOT_RUN",
            application_role_evidence="CERTIFIED",
            operational_release="DENIED",
            instruction_id="direct_aapl_test_a",
            expected_instruction_id="direct_aapl_test_a",
            session_fresh=True,
        )
        == "FABRICATED_APPLICATION_ROLE_EVIDENCE"
    )
    assert (
        evaluate_acceptance_authority(
            postgres_evidence="NOT_RUN",
            application_role_evidence="NOT_RUN",
            operational_release="OPERATOR_LANE2_PAPER_ORDER_RELEASED",
            instruction_id="direct_aapl_test_a",
            expected_instruction_id="direct_aapl_test_a",
            session_fresh=True,
        )
        == "FABRICATED_OPERATIONAL_RELEASE"
    )
    assert (
        evaluate_acceptance_authority(
            postgres_evidence="NOT_RUN",
            application_role_evidence="NOT_RUN",
            operational_release="DENIED",
            instruction_id="other",
            expected_instruction_id="direct_aapl_test_a",
            session_fresh=True,
        )
        == "INSTRUCTION_IDENTITY_MISMATCH"
    )
    assert (
        evaluate_acceptance_authority(
            postgres_evidence="NOT_RUN",
            application_role_evidence="NOT_RUN",
            operational_release="DENIED",
            instruction_id="direct_aapl_test_a",
            expected_instruction_id="direct_aapl_test_a",
            session_fresh=False,
        )
        == "SESSION_EXPIRED"
    )
    honest = evaluate_acceptance_authority(
        postgres_evidence="NOT_RUN",
        application_role_evidence="NOT_RUN",
        operational_release="DENIED",
        instruction_id="direct_aapl_test_a",
        expected_instruction_id="direct_aapl_test_a",
        session_fresh=True,
    )
    assert honest in {"RUNTIME_ROLE_UNCERTIFIED", "ORDER_DURABILITY_UNAVAILABLE"}


def test_synthetic_dispatch_helper_rejects_generic_callable() -> None:
    with pytest.raises(GrantError) as caught:
        dispatch_synthetic_paper_order(
            _order(),
            broker_client_order_id=identities(_order(), observed_at=_NOW)[2],
            transport=_ack,  # type: ignore[arg-type]
        )
    assert caught.value.reason == "SYNTHETIC_BOUNDARY_REQUIRED"
