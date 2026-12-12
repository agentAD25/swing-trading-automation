"""Offline individual-order evidence. No network and no order submission."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from swingtrade.alpaca_paper_broker_read import (
    BrokerReadError,
    ReadRetention,
    ScriptedBrokerTransport,
    attended_retention,
    observe_broker_read,
)
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_observations import parse_individual_order
from swingtrade.alpaca_paper_order_reconciliation import (
    DURABLE_CONTRACT_FIELDS,
    EVIDENCE_DURABLE,
    EVIDENCE_HISTORY,
    EVIDENCE_LOOKUP,
    EVIDENCE_SYNTAX,
    ExpectedOrderIdentity,
    durable_contract_gap,
    guarded_individual_read,
    reconcile_individual_order,
)
from swingtrade.alpaca_paper_order_sim import submit_campaign_order

NOW = datetime(2026, 12, 8, 15, 0, tzinfo=UTC)
STARTED = datetime(2026, 12, 8, 14, 0, tzinfo=UTC)
SESSION = "2026-12-08T14:00:00Z"
CAMPAIGN = "campaign0001"
ACCOUNT = "accountlabel"
CLIENT = "lane2order0001"
BROKER = "broker0001"
DISPATCH = "v1:submit:intent0001:" + ("ab" * 32)
PERSISTENCE = "coi1:dryrun:accountlabel:" + ("cd" * 32)


def _body(**overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "id": BROKER,
        "client_order_id": CLIENT,
        "symbol": "AAPL",
        "side": "buy",
        "type": "limit",
        "time_in_force": "day",
        "qty": "1",
        "filled_qty": "0",
        "status": "accepted",
        "created_at": "2026-12-08T14:30:00Z",
        "updated_at": "2026-12-08T14:31:00Z",
    }
    body.update(overrides)
    return body


def _retention(observed_at: datetime = NOW) -> ReadRetention:
    return attended_retention(
        session_started=STARTED,
        observed_at=observed_at,
        campaign_id=CAMPAIGN,
        account_id=ACCOUNT,
    )


def _expected(**overrides: object) -> ExpectedOrderIdentity:
    values: dict[str, object] = {
        "client_order_id": CLIENT,
        "broker_order_id": BROKER,
        "symbol": "AAPL",
        "side": "buy",
        "order_type": "limit",
        "time_in_force": "day",
        "qty": Decimal("1"),
        "session_id": SESSION,
        "campaign_id": CAMPAIGN,
        "account_id": ACCOUNT,
        "dispatch_key": DISPATCH,
        "persistence_identity": PERSISTENCE,
    }
    values.update(overrides)
    return ExpectedOrderIdentity(**values)  # type: ignore[arg-type]


def _observe(body: object, *, route: str = "order_client", status: int = 200) -> object:
    transport = ScriptedBrokerTransport(body, status=status)
    decision = observe_broker_read(
        route,
        transport,
        spent=0,
        retention=_retention(),
        client_order_id=CLIENT if route == "order_client" else None,
        order_id=BROKER if route == "order_id" else None,
    )
    assert transport.calls == 1
    return decision


def test_one_lookup_retains_a_typed_order_without_a_second_exchange() -> None:
    decision = _observe(_body())
    observation = decision.observation
    assert decision.reason == "ORDER_OBSERVED"
    assert observation.client_order_id == CLIENT
    assert observation.broker_order_id == BROKER
    assert observation.symbol == "AAPL"
    assert observation.side == "buy"
    assert observation.qty == Decimal("1")
    assert observation.filled_qty == Decimal("0")
    assert observation.campaign_owned is False
    assert observation.historical_fills_included is False
    assert observation.session_id == SESSION
    assert CLIENT not in repr(observation)
    assert "created_at" not in repr(decision)
    assert decision.submit_permitted is False


def test_reads_seconds_apart_share_one_session_and_a_copy_does_not_own_it() -> None:
    first = _retention(NOW)
    second = _retention(NOW + timedelta(seconds=5))
    assert first.session_id == second.session_id == SESSION
    assert first.observed_at != second.observed_at
    with pytest.raises(BrokerReadError) as expired:
        _retention(STARTED + timedelta(hours=2, seconds=1))
    assert expired.value.reason == "SESSION_EXPIRED"
    copied = ReadRetention(
        observed_at=NOW,
        session_id="copied-session",
        campaign_id=CAMPAIGN,
        account_id=ACCOUNT,
    )
    observation = _observe(_body()).observation
    copied_observation = parse_individual_order(
        _body(),
        route="order_client",
        lookup_identity=CLIENT,
        observed_at=copied.observed_at,
        session_id=copied.session_id,
        campaign_id=copied.campaign_id,
        account_id=copied.account_id,
    )
    refused = reconcile_individual_order(copied_observation, _expected(), now=NOW)
    assert refused.reason == "SESSION_MISMATCH"
    assert refused.campaign_owned is False
    assert refused.submit_permitted is False
    matched = reconcile_individual_order(observation, _expected(), now=NOW)
    assert matched.evidence_level == EVIDENCE_LOOKUP
    assert matched.evidence_level not in {EVIDENCE_DURABLE, EVIDENCE_HISTORY}
    assert matched.campaign_owned is False


def test_broker_id_swap_prefix_spoof_and_duplicate_identity_fail() -> None:
    swapped = _body(id="broker9999")
    with pytest.raises(BrokerReadError) as mismatch:
        _observe(swapped, route="order_id")
    assert mismatch.value.reason == "ORDER_ID_MISMATCH"
    with pytest.raises(BrokerReadError) as spoofed:
        observe_broker_read(
            "order_client",
            ScriptedBrokerTransport(_body()),
            spent=0,
            client_order_id="lane2:v1:submit:intent0001",
        )
    assert spoofed.value.reason == "CLIENT_ORDER_ID_REJECTED"
    assert spoofed.value.args == ("CLIENT_ORDER_ID_REJECTED",)
    prior = _observe(_body()).observation
    other = parse_individual_order(
        _body(id="broker9999"),
        route="order_client",
        lookup_identity=CLIENT,
        observed_at=NOW,
        session_id=SESSION,
        campaign_id=CAMPAIGN,
        account_id=ACCOUNT,
    )
    duplicate = reconcile_individual_order(
        other, _expected(broker_order_id=None), now=NOW, prior=prior
    )
    assert duplicate.reason == "CONFLICTING_RESTART"
    assert duplicate.reconcile_required is True
    assert duplicate.safe_to_retry is False


def test_cross_campaign_account_session_and_stale_observations_fail() -> None:
    observation = _observe(_body()).observation
    campaign = reconcile_individual_order(
        observation, _expected(campaign_id="campaign0002"), now=NOW
    )
    account = reconcile_individual_order(
        observation, _expected(account_id="otheraccount"), now=NOW
    )
    session = reconcile_individual_order(
        observation, _expected(session_id="2026-12-08T13:00:00Z"), now=NOW
    )
    stale = reconcile_individual_order(
        observation, _expected(), now=NOW + timedelta(minutes=3)
    )
    assert campaign.reason == "CAMPAIGN_IDENTITY_MISMATCH"
    assert account.reason == "ACCOUNT_MISMATCH"
    assert session.reason == "SESSION_MISMATCH"
    assert stale.reason == "STALE_OBSERVATION"
    assert stale.evidence_level == EVIDENCE_LOOKUP
    for decision in (campaign, account, session, stale):
        assert decision.submit_permitted is False
        assert decision.resubmit_permitted is False


def test_impossible_quantities_and_partial_cancel_are_not_a_flat_position() -> None:
    with pytest.raises(BrokerReadError) as exceeded:
        _observe(_body(filled_qty="2"))
    assert exceeded.value.reason == "FILLED_EXCEEDS_QTY"
    for raw in ("-1", "NaN", "Infinity", "-Infinity"):
        with pytest.raises(BrokerReadError) as bad:
            _observe(_body(qty=raw))
        assert bad.value.reason == "MALFORMED_BODY"
        assert raw not in str(bad.value)
    partial = parse_individual_order(
        _body(status="partially_filled", filled_qty="0.4"),
        route="order_client",
        lookup_identity=CLIENT,
        observed_at=NOW,
        session_id=SESSION,
        campaign_id=CAMPAIGN,
        account_id=ACCOUNT,
    )
    canceled = parse_individual_order(
        _body(status="canceled", filled_qty="0.4", updated_at="2026-12-08T14:40:00Z"),
        route="order_client",
        lookup_identity=CLIENT,
        observed_at=NOW,
        session_id=SESSION,
        campaign_id=CAMPAIGN,
        account_id=ACCOUNT,
    )
    decision = reconcile_individual_order(canceled, _expected(), now=NOW, prior=partial)
    assert decision.reason == "CANCELED_PARTIAL_FILL"
    assert decision.position_flat is False
    assert decision.historical_fill_confirmed is False
    assert decision.evidence_level == EVIDENCE_LOOKUP


def test_status_regression_unknown_submission_and_restart_conflict() -> None:
    filled = parse_individual_order(
        _body(status="filled", filled_qty="1", filled_at="2026-12-08T14:45:00Z"),
        route="order_client",
        lookup_identity=CLIENT,
        observed_at=NOW,
        session_id=SESSION,
        campaign_id=CAMPAIGN,
        account_id=ACCOUNT,
    )
    opened = parse_individual_order(
        _body(status="new"),
        route="order_client",
        lookup_identity=CLIENT,
        observed_at=NOW,
        session_id=SESSION,
        campaign_id=CAMPAIGN,
        account_id=ACCOUNT,
    )
    regressed = reconcile_individual_order(opened, _expected(), now=NOW, prior=filled)
    assert regressed.reason == "STATUS_REGRESSION"
    unknown = parse_individual_order(
        _body(status="submission_unknown"),
        route="order_client",
        lookup_identity=CLIENT,
        observed_at=NOW,
        session_id=SESSION,
        campaign_id=CAMPAIGN,
        account_id=ACCOUNT,
    )
    ambiguous = reconcile_individual_order(unknown, _expected(), now=NOW)
    assert ambiguous.reason == "UNKNOWN_SUBMISSION"
    assert ambiguous.reconcile_required is True
    assert ambiguous.safe_to_retry is False
    restarted = parse_individual_order(
        _body(id="broker9999"),
        route="order_client",
        lookup_identity=CLIENT,
        observed_at=NOW,
        session_id=SESSION,
        campaign_id=CAMPAIGN,
        account_id=ACCOUNT,
    )
    conflict = reconcile_individual_order(
        restarted, _expected(broker_order_id="broker9999"), now=NOW, prior=filled
    )
    assert conflict.reason == "CONFLICTING_RESTART"


def test_missing_durable_evidence_and_a_forged_fill_are_not_ownership() -> None:
    observation = _observe(_body(status="filled", filled_qty="1", filled_at="2026-12-08T14:45:00Z"))
    found = observation.observation
    injected = {
        "alpaca_client_order_id": CLIENT,
        "broker_order_id": BROKER,
        "broker_status": "filled",
        "filled_qty": "1",
        "acknowledgement_evidence": "forged",
        "commit_confirmation": True,
        "historical_fill": True,
        "signed_campaign_id": CAMPAIGN,
        "verified_account_id": ACCOUNT,
        "observation_timestamp": "2026-12-08T15:00:00Z",
    }
    assert durable_contract_gap(None) == DURABLE_CONTRACT_FIELDS
    assert durable_contract_gap(injected) == DURABLE_CONTRACT_FIELDS
    decision = reconcile_individual_order(found, _expected(), now=NOW, durable_provider=injected)
    assert decision.reason == "COMPLETE_FILL"
    assert decision.evidence_level == EVIDENCE_LOOKUP
    assert decision.campaign_owned is False
    assert decision.historical_fill_confirmed is False
    assert decision.missing_durable_fields == DURABLE_CONTRACT_FIELDS
    assert decision.durable_order_permitted is False
    forged = reconcile_individual_order(found, _expected(), now=NOW, historical_claimed=True)
    assert forged.reason == "FORGED_HISTORICAL_FILL"
    assert forged.evidence_level == EVIDENCE_LOOKUP
    found.historical_fills_included = True
    mutated = reconcile_individual_order(found, _expected(), now=NOW)
    assert mutated.reason == "FORGED_HISTORICAL_FILL"


def test_transport_faults_are_recorded_once_and_a_repeat_does_not_exchange() -> None:
    journal: dict[str, str] = {}
    timeout = ScriptedBrokerTransport(fault="timeout")
    with pytest.raises(BrokerReadError) as timed:
        guarded_individual_read(
            "order_client",
            timeout,
            journal,
            spent=0,
            retention=_retention(),
            client_order_id=CLIENT,
        )
    assert timed.value.reason == "TIMEOUT"
    assert timeout.calls == 1
    held = guarded_individual_read(
        "order_client",
        timeout,
        journal,
        spent=0,
        retention=_retention(),
        client_order_id=CLIENT,
    )
    assert held.reason == "RECONCILE_REQUIRED"
    assert timeout.calls == 1
    for status, reason in ((429, "HTTP_429"), (503, "HTTP_5XX")):
        book: dict[str, str] = {}
        transport = ScriptedBrokerTransport({"message": "hidden"}, status=status)
        with pytest.raises(BrokerReadError) as caught:
            guarded_individual_read(
                "order_id",
                transport,
                book,
                spent=0,
                retention=_retention(),
                order_id=BROKER,
            )
        assert caught.value.reason == reason
        assert "hidden" not in str(caught.value)
        assert transport.calls == 1
        repeat = guarded_individual_read(
            "order_id",
            transport,
            book,
            spent=0,
            retention=_retention(),
            order_id=BROKER,
        )
        assert repeat.reason == "RECONCILE_REQUIRED"
        assert repeat.safe_to_retry is False
        assert transport.calls == 1


def test_not_found_and_status_classes_do_not_authorize_another_order() -> None:
    missing = _observe({"message": "absent"}, status=404)
    assert missing.reason == "ORDER_NOT_FOUND"
    assert missing.observation is None
    assert "absent" not in repr(missing)
    absent = reconcile_individual_order(None, _expected(), now=NOW)
    assert absent.reason == "ORDER_NOT_FOUND"
    assert absent.position_flat is False
    assert absent.reconcile_required is True
    classes = {
        "pending_new": "MATCHING_PENDING_ORDER",
        "accepted": "MATCHING_OPEN_ORDER",
        "pending_cancel": "CANCEL_PENDING",
        "pending_replace": "REPLACE_PENDING",
        "replaced": "REPLACED_ORDER",
        "rejected": "REJECTED_ORDER",
        "expired": "EXPIRED_ORDER",
    }
    for status, reason in classes.items():
        filled = "1" if status == "replaced" else "0"
        extra = {"filled_at": "2026-12-08T14:45:00Z"} if filled == "1" else {}
        observation = parse_individual_order(
            _body(status=status, filled_qty=filled, **extra),
            route="order_client",
            lookup_identity=CLIENT,
            observed_at=NOW,
            session_id=SESSION,
            campaign_id=CAMPAIGN,
            account_id=ACCOUNT,
        )
        decision = reconcile_individual_order(observation, _expected(), now=NOW)
        assert decision.reason == reason
        assert decision.evidence_level == EVIDENCE_LOOKUP
        assert decision.submit_permitted is False
        assert decision.durable_order_permitted is False


def test_symbol_side_and_quantity_conflicts_stay_at_syntax_evidence() -> None:
    observation = parse_individual_order(
        _body(side="sell"),
        route="order_client",
        lookup_identity=CLIENT,
        observed_at=NOW,
        session_id=SESSION,
        campaign_id=CAMPAIGN,
        account_id=ACCOUNT,
    )
    side = reconcile_individual_order(observation, _expected(), now=NOW)
    quantity = reconcile_individual_order(
        observation, _expected(side="sell", qty=Decimal("2")), now=NOW
    )
    foreign = parse_individual_order(
        _body(client_order_id="lane2order0002"),
        route="order_client",
        lookup_identity="lane2order0002",
        observed_at=NOW,
        session_id=SESSION,
        campaign_id=CAMPAIGN,
        account_id=ACCOUNT,
    )
    client = reconcile_individual_order(foreign, _expected(), now=NOW)
    with pytest.raises(BrokerReadError) as symbol:
        _observe(_body(symbol="MSFT"))
    assert symbol.value.reason == "SYMBOL_REJECTED"
    assert side.reason == "UNEXPECTED_SIDE"
    assert quantity.reason == "CONFLICTING_QUANTITY"
    assert client.reason == "CLIENT_ORDER_MISMATCH"
    assert side.evidence_level == EVIDENCE_SYNTAX
    assert client.evidence_level == EVIDENCE_SYNTAX


def test_production_submission_remains_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("swingtrade.alpaca_paper_campaign.authorize_campaign", lambda: None)
    with pytest.raises(GrantError) as closed:
        submit_campaign_order()
    assert closed.value.reason == "ORDER_DURABILITY_UNAVAILABLE"
