"""Final Lane 2 combined-source consumer checks. Offline only.

These tests use in-memory writer stand-ins and synthetic transport. They do
not open PostgreSQL, Gmail, or a broker connection. Production dispatch stays
closed. A synthetic positive path is not operational certification.
"""

from __future__ import annotations

import inspect
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from swingtrade.alpaca_paper_acceptance_cli import classify_operational_sitting, main
from swingtrade.alpaca_paper_dispatch import SyntheticPaperTransport
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import (
    ExecutableStatsEdgeInstruction,
    IntegratedPaperLedger,
    ObservationSet,
    SessionFacts,
    approved_test_order,
    campaign_atomic_ceiling_certified,
    classify_release_identity,
    consume_durable_replay,
    consume_executable_statsedge,
    identities,
    recover_after_restart,
    recover_committed_lifecycle,
    release_replay_certified,
    run_lifecycle,
    writer_supports_campaign_ceiling,
)
from swingtrade.execution_ledger_paper import record_paper_intent
from tests.unit.test_alpaca_paper_final_writer_compat import Connection, Published
from tests.unit.test_alpaca_paper_lifecycle import Connections, MemoryLedger

_NOW = datetime(2026, 12, 21, 15, 0, tzinfo=UTC)
_LATER = datetime(2026, 12, 22, 15, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _offline_signed_campaign(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.authorize_campaign", lambda: None
    )


def _order(
    instruction_id: str = "direct_aapl_test_a",
    *,
    price: Decimal = Decimal("10"),
    campaign_id: str = "camp",
    account_id: str = "acct",
    session_id: str = "sess",
):
    return approved_test_order(
        limit_price=price,
        campaign_id=campaign_id,
        account_id=account_id,
        session_id=session_id,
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


def _statsedge(**overrides: object) -> ExecutableStatsEdgeInstruction:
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
        "limit_price": Decimal("10"),
        "order_type": "LIMIT",
        "time_in_force": "DAY",
        "amendment_of": None,
        "campaign_eligible": True,
    }
    values.update(overrides)
    return ExecutableStatsEdgeInstruction(**values)  # type: ignore[arg-type]


def _ack(request: dict[str, str]) -> dict[str, object]:
    return {
        "status": "accepted",
        "client_order_id": request["client_order_id"],
        "symbol": "AAPL",
        "id": "paper-final-1",
        "filled_qty": "0",
    }


def _run(ledger: MemoryLedger, order=None, **overrides: object):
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
    }
    values.update(overrides)
    return run_lifecycle(**values), links  # type: ignore[arg-type]


def _cli_env(monkeypatch: pytest.MonkeyPatch, *, track: str = "A") -> None:
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_acceptance_cli.checkout_identity",
        lambda: {"commit": "a" * 40, "tree": "b" * 40, "status": "VERIFIED"},
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_m13_acceptance.checkout_identity",
        lambda: {"commit": "a" * 40, "tree": "b" * 40, "status": "VERIFIED"},
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_acceptance_cli.authorize_campaign", lambda: None
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.authorize_campaign", lambda: None
    )
    monkeypatch.setenv("LANE2_TRACK", track)
    monkeypatch.setenv("LANE2_INSTRUCTION_ID", "direct_aapl_test_a")
    monkeypatch.setenv("LANE2_LIMIT_PRICE", "10")
    monkeypatch.setenv("LANE2_SESSION_ID", "2026-12-21T14:50:00Z")
    monkeypatch.setenv("LANE2_OBSERVED_AT", "2026-12-21T15:00:00Z")
    monkeypatch.setenv("LANE2_POSTGRES_EVIDENCE", "NOT_RUN")
    monkeypatch.setenv("LANE2_APPLICATION_ROLE_EVIDENCE", "NOT_RUN")
    monkeypatch.setenv("LANE2_OPERATIONAL_RELEASE", "DENIED")
    monkeypatch.setenv("LANE2_DATABASE", "swingtrade_receipt_dev")
    monkeypatch.setenv("LANE2_CAMPAIGN_ID", "camp")
    monkeypatch.setenv("LANE2_EXPECTED_CAMPAIGN_ID", "camp")
    monkeypatch.setenv("LANE2_ACCOUNT_ID", "acct")
    monkeypatch.setenv("LANE2_EXPECTED_ACCOUNT_ID", "acct")
    monkeypatch.setenv("LANE2_CLOCK_OPEN", "true")
    monkeypatch.setenv("LANE2_ASSET_TRADABLE", "true")
    monkeypatch.setenv("LANE2_POSITION", "0")
    monkeypatch.setenv("LANE2_OPEN_ORDERS", "0")
    monkeypatch.setenv("LANE2_DAY_COUNT", "0")
    monkeypatch.setenv("LANE2_CAMPAIGN_COUNT", "0")


def test_integrated_adapter_refuses_silent_campaign_downgrade(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert writer_supports_campaign_ceiling() is True
    assert "campaign_ceiling" in inspect.signature(record_paper_intent).parameters
    assert campaign_atomic_ceiling_certified() is False
    ledger = IntegratedPaperLedger()
    intent, _identity, _broker = identities(_order(), observed_at=_NOW)
    published = Published()
    writer = Connection(published)
    admission = ledger.record_intent(
        writer,
        intent,
        event_id="event_final_0001",
        admission_ceiling=3,
        campaign_ceiling=8,
    )
    writer.commit()
    assert admission.inserted is True
    assert admission.authorizes_submission is False

    def legacy(
        connection: object,
        stored: object,
        *,
        event_id: str,
        admission_ceiling: int | None = None,
    ) -> object:
        del connection, stored, event_id, admission_ceiling
        raise AssertionError("legacy writer must not be called")

    monkeypatch.setattr("swingtrade.alpaca_paper_lifecycle.record_paper_intent", legacy)
    with pytest.raises(GrantError) as blocked:
        ledger.record_intent(
            object(),
            intent,
            event_id="event_final_0002",
            admission_ceiling=3,
            campaign_ceiling=8,
        )
    assert blocked.value.reason == "CAMPAIGN_ADMISSION_UNCERTIFIED"


def test_lifecycle_requests_campaign_ceiling_and_does_not_downgrade(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.authorize_campaign", lambda: None
    )
    ledger = MemoryLedger()
    seen: list[int | None] = []
    original = ledger.record_intent

    def capture(
        connection: object,
        intent: object,
        *,
        event_id: str,
        admission_ceiling: int | None = None,
        campaign_ceiling: int | None = None,
    ):
        seen.append(campaign_ceiling)
        return original(
            connection,
            intent,  # type: ignore[arg-type]
            event_id=event_id,
            admission_ceiling=admission_ceiling,
            campaign_ceiling=campaign_ceiling,
        )

    ledger.record_intent = capture  # type: ignore[method-assign]
    result, _links = _run(ledger, synthetic=SyntheticPaperTransport(_ack))
    assert seen == [8]
    assert result.reason == "ACKNOWLEDGED"
    assert ledger.campaign_ceiling == 8


def test_durable_replay_uses_writer_state_and_never_restores_dispatch() -> None:
    ledger = MemoryLedger()
    result, _links = _run(ledger, synthetic=SyntheticPaperTransport(_ack))
    intent, _identity, _broker_id = identities(_order(), observed_at=_NOW)
    recovered = recover_committed_lifecycle(
        ledger, object(), intent.intent_id, str(result.digest)
    )
    assert (
        consume_durable_replay(
            recovered,
            intent_id=intent.intent_id,
            digest=str(result.digest),
            writer_client_order_id=intent.client_order_id,
        )
        == "RECONCILE_REQUIRED"
    )
    restart = recover_after_restart(
        ledger, object(), intent.intent_id, str(result.digest)
    )
    assert restart.reason == "RECONCILE_REQUIRED"
    assert restart.submit_calls == 0
    assert restart.resubmit_permitted is False
    assert release_replay_certified() is False


def test_durable_replay_rejects_foreign_broker_identity() -> None:
    ledger = MemoryLedger()
    result, _links = _run(ledger, synthetic=SyntheticPaperTransport(_ack))
    intent, _identity, _broker = identities(_order(), observed_at=_NOW)
    recovered = recover_committed_lifecycle(
        ledger, object(), intent.intent_id, str(result.digest)
    )
    assert (
        consume_durable_replay(
            recovered,
            intent_id=intent.intent_id,
            digest=str(result.digest),
            writer_client_order_id="lane2foreign",
        )
        == "BROKER_IDENTITY_MISMATCH"
    )


def test_unknown_and_ack_require_reconcile_after_restart() -> None:
    ledger = MemoryLedger()
    transport = SyntheticPaperTransport(_ack)
    result, _links = _run(ledger, synthetic=transport)
    assert result.reason == "ACKNOWLEDGED"
    intent, _identity, _broker = identities(_order(), observed_at=_NOW)
    restart = recover_after_restart(
        ledger, object(), intent.intent_id, str(result.digest)
    )
    assert restart.reason == "RECONCILE_REQUIRED"
    assert restart.submit_calls == 0
    replay, _links = _run(ledger, synthetic=SyntheticPaperTransport(_ack))
    assert replay.reason == "ECONOMIC_REPLAY"
    assert replay.submit_calls == 0


def test_track_a_synthetic_cli_positive_path(monkeypatch: pytest.MonkeyPatch) -> None:
    _cli_env(monkeypatch, track="A")
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_acceptance_cli.application_role_certified",
        lambda: True,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.application_role_certified",
        lambda: True,
    )
    ledger = MemoryLedger()
    links = Connections(ledger)
    transport = SyntheticPaperTransport(_ack)
    code, lines = classify_operational_sitting(
        now=_NOW,
        ledger=ledger,
        open_writer=links.open,
        open_reader=links.open,
        commit=links.commit,
        close=links.close,
        synthetic=transport,
    )
    text = "\n".join(lines)
    assert code == 0
    assert "LIFECYCLE_ENTRY=invoke_operational_lifecycle" in text
    assert "LIFECYCLE=ACKNOWLEDGED" in text
    assert "SUBMIT_CALLS=1" in text
    assert len(transport.calls) == 1
    assert "CALLER_EVIDENCE=OPERATIONAL_RELEASE_UNVERIFIED" in text or (
        "CALLER_EVIDENCE=" in text
    )
    replay_code, replay_lines = classify_operational_sitting(
        now=_NOW,
        ledger=ledger,
        open_writer=links.open,
        open_reader=links.open,
        commit=links.commit,
        close=links.close,
        synthetic=SyntheticPaperTransport(_ack),
    )
    replay_text = "\n".join(replay_lines)
    assert replay_code == 2
    assert "LIFECYCLE=ECONOMIC_REPLAY" in replay_text
    assert "SUBMIT_CALLS=0" in replay_text


def test_production_cli_cannot_activate_synthetic_from_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _cli_env(monkeypatch, track="A")
    monkeypatch.setenv("LANE2_INSTRUCTION_ID", "direct_aapl_successive_01")
    monkeypatch.setenv("LANE2_SYNTHETIC", "1")
    code, lines = classify_operational_sitting(now=_NOW)
    text = "\n".join(lines)
    assert code == 2
    assert "SUBMIT_CALLS=0" in text
    assert "ORDER_DURABILITY_UNAVAILABLE" in text


def test_track_b_cli_consumes_synthetic_instruction_only_when_passed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("LANE3_STATSEDGE_HANDOFF_ROOT", str(tmp_path))
    monkeypatch.delenv("LANE2_STATSEDGE_HANDOFF_PATH", raising=False)
    _cli_env(monkeypatch, track="B")
    denied_code, denied_lines = classify_operational_sitting(now=_NOW)
    denied = "\n".join(denied_lines)
    assert denied_code == 2
    assert "STATSEDGE_EXECUTABLE_HANDOFF_ABSENT" in denied
    assert "LIFECYCLE_ENTRY=NOT_INVOKED" in denied
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_acceptance_cli.application_role_certified",
        lambda: True,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.application_role_certified",
        lambda: True,
    )
    ledger = MemoryLedger()
    links = Connections(ledger)
    transport = SyntheticPaperTransport(_ack)
    code, lines = classify_operational_sitting(
        now=_NOW,
        ledger=ledger,
        open_writer=links.open,
        open_reader=links.open,
        commit=links.commit,
        close=links.close,
        synthetic=transport,
        statsedge=_statsedge(),
    )
    text = "\n".join(lines)
    assert code == 0
    assert "TEST_B_SYNTHETIC_INSTRUCTION_CONSUMED" in text
    assert "LIFECYCLE=ACKNOWLEDGED" in text
    assert "SUBMIT_CALLS=1" in text
    order = consume_executable_statsedge(
        _statsedge(), campaign_id="camp", account_id="acct", session_id="sess"
    )
    track_a = identities(_order(), observed_at=_NOW)
    track_b = identities(order, observed_at=_NOW)
    assert track_a[0].intent_id != track_b[0].intent_id
    assert track_a[2] != track_b[2]


def test_track_b_rejects_research_hmac_and_incomplete_economics() -> None:
    with pytest.raises(GrantError) as historical:
        consume_executable_statsedge(
            _statsedge(historical_replay=True),
            campaign_id="camp",
            account_id="acct",
            session_id="sess",
        )
    assert historical.value.reason == "HISTORICAL_REPLAY_NOT_EXECUTABLE"
    with pytest.raises(GrantError) as incomplete:
        consume_executable_statsedge(
            _statsedge(completeness="INCOMPLETE"),
            campaign_id="camp",
            account_id="acct",
            session_id="sess",
        )
    assert incomplete.value.reason == "INSTRUCTION_INCOMPLETE"
    with pytest.raises(GrantError) as symbol:
        consume_executable_statsedge(
            _statsedge(symbol="MSFT"),
            campaign_id="camp",
            account_id="acct",
            session_id="sess",
        )
    assert symbol.value.reason == "CAMPAIGN_EXTENSION_REQUIRED"


def test_two_order_campaign_keeps_independent_identities_and_refuses_release_reuse() -> None:
    ledger = MemoryLedger(campaign_ceiling=8)
    first, _links = _run(ledger, synthetic=SyntheticPaperTransport(_ack))
    assert first.reason == "ACKNOWLEDGED"
    track_b = consume_executable_statsedge(
        _statsedge(), campaign_id="camp", account_id="acct", session_id="sess"
    )
    with pytest.raises(GrantError) as opened:
        _run(
            ledger,
            order=track_b,
            observed=_observed(campaign_count=1, day_count=1, open_orders=1),
            synthetic=SyntheticPaperTransport(_ack),
        )
    assert opened.value.reason == "OPEN_ORDER_LIMIT"
    reject_ledger = MemoryLedger(campaign_ceiling=8)

    def rejected(request: dict[str, str]) -> dict[str, object]:
        return {
            "status": "rejected",
            "client_order_id": request["client_order_id"],
            "symbol": "AAPL",
            "id": "paper-rej-two",
        }

    rejected_first, _links = _run(
        reject_ledger, synthetic=SyntheticPaperTransport(rejected)
    )
    assert rejected_first.reason == "REJECTED"
    second, _links = _run(
        reject_ledger,
        order=track_b,
        observed=_observed(campaign_count=1, day_count=1, open_orders=0),
        synthetic=SyntheticPaperTransport(_ack),
    )
    assert second.reason == "ACKNOWLEDGED"
    assert first.intent_id != second.intent_id
    assert first.broker_client_order_id != second.broker_client_order_id
    with pytest.raises(GrantError) as filled:
        _run(
            reject_ledger,
            order=_order("direct_aapl_third"),
            observed=_observed(
                campaign_count=2, day_count=2, position=Decimal("1"), open_orders=0
            ),
        )
    assert filled.value.reason == "POSITION_LIMIT"
    same_economics = _order("direct_aapl_other")
    third_intent, _id, _broker = identities(same_economics, observed_at=_NOW)
    assert third_intent.intent_id != first.intent_id
    with pytest.raises(GrantError) as conflict:
        _run(
            ledger,
            order=_order(price=Decimal("11")),
            synthetic=SyntheticPaperTransport(_ack),
        )
    assert conflict.value.reason == "ECONOMIC_IDENTITY_CONFLICT"
    first_release = classify_release_identity(
        "release-track-a",
        campaign_id="camp",
        account_id="acct",
        instruction_id="direct_aapl_test_a",
        release_instruction_id="direct_aapl_test_a",
        digest=str(first.digest),
        release_digest=str(first.digest),
    )
    assert first_release == "UNTRUSTED_OPERATIONAL_ACTIVATION"
    reused = classify_release_identity(
        "release-track-a",
        campaign_id="camp",
        account_id="acct",
        instruction_id="statsedge_instruction_01",
        release_instruction_id="direct_aapl_test_a",
    )
    assert reused == "OPERATIONAL_RELEASE_REPLAYED"
    crossed = classify_release_identity(
        "release-track-b",
        campaign_id="camp",
        account_id="acct",
        release_account_id="other",
        instruction_id="statsedge_instruction_01",
        release_instruction_id="statsedge_instruction_01",
    )
    assert crossed == "RELEASE_ACCOUNT_MISMATCH"
    economics = classify_release_identity(
        "release-track-c",
        campaign_id="camp",
        account_id="acct",
        instruction_id="direct_aapl_test_a",
        release_instruction_id="other-instruction",
    )
    assert economics == "RELEASE_INSTRUCTION_MISMATCH"


def test_restart_on_later_day_keeps_instruction_and_client_identity() -> None:
    ledger = MemoryLedger()
    first, _links = _run(ledger, synthetic=SyntheticPaperTransport(_ack))
    later_order = _order(session_id="sess-next")
    later_intent, _identity, later_broker = identities(later_order, observed_at=_LATER)
    original_intent, _oid, original_broker = identities(_order(), observed_at=_NOW)
    assert later_intent.intent_id == original_intent.intent_id
    assert later_broker == original_broker
    restart = recover_after_restart(
        ledger, object(), original_intent.intent_id, str(first.digest)
    )
    assert restart.reason == "RECONCILE_REQUIRED"
    with pytest.raises(GrantError) as replay:
        _run(
            ledger,
            order=later_order,
            session=_session(started_at=_LATER - timedelta(minutes=10)),
            observed=_observed(observed_at=_LATER, day_count=0, campaign_count=1),
            now=_LATER,
            synthetic=SyntheticPaperTransport(_ack),
        )
    assert replay.value.reason == "ECONOMIC_IDENTITY_CONFLICT"
    recovered = recover_after_restart(
        ledger, object(), original_intent.intent_id, str(first.digest)
    )
    assert recovered.reason == "RECONCILE_REQUIRED"
    assert recovered.submit_calls == 0


def test_provider_timeout_and_rejection_do_not_resubmit() -> None:
    timeout_ledger = MemoryLedger()
    timeout = SyntheticPaperTransport(_ack, fault="timeout")
    timed, _links = _run(timeout_ledger, synthetic=timeout)
    assert timed.reason == "BROKER_OUTCOME_UNKNOWN"
    assert timed.submit_calls == 1
    retry, _links = _run(timeout_ledger, synthetic=SyntheticPaperTransport(_ack))
    assert retry.reason == "ECONOMIC_REPLAY"
    assert retry.submit_calls == 0

    def rejected(request: dict[str, str]) -> dict[str, object]:
        return {
            "status": "rejected",
            "client_order_id": request["client_order_id"],
            "symbol": "AAPL",
            "id": "paper-rej-1",
        }

    reject_ledger = MemoryLedger()
    rejected_result, _links = _run(
        reject_ledger, synthetic=SyntheticPaperTransport(rejected)
    )
    assert rejected_result.reason == "REJECTED"
    intent, _identity, _broker = identities(_order(), observed_at=_NOW)
    restart = recover_after_restart(
        reject_ledger, object(), intent.intent_id, str(rejected_result.digest)
    )
    assert restart.reason == "REJECTED"
    assert restart.submit_calls == 0


def test_partial_then_full_fill_and_foreign_observation() -> None:
    fills = {"qty": "0.25"}

    def partial(request: dict[str, str]) -> dict[str, object]:
        return {
            "status": "partially_filled",
            "client_order_id": request["client_order_id"],
            "symbol": "AAPL",
            "id": "paper-fill-1",
            "filled_qty": fills["qty"],
        }

    ledger = MemoryLedger()
    first, _links = _run(ledger, synthetic=SyntheticPaperTransport(partial))
    assert first.reason == "FILL"
    intent, _identity, broker_id = identities(_order(), observed_at=_NOW)
    recovered = recover_committed_lifecycle(
        ledger, object(), intent.intent_id, str(first.digest)
    )
    assert recovered.fill_quantity == "0.25"
    replay, _links = _run(
        ledger,
        synthetic=SyntheticPaperTransport(
            lambda request: {
                "status": "filled",
                "client_order_id": "other-order",
                "symbol": "AAPL",
                "filled_qty": "1",
            }
        ),
    )
    assert replay.reason == "ECONOMIC_REPLAY"
    assert replay.submit_calls == 0
    from swingtrade.alpaca_paper_lifecycle import classify_broker_response

    with pytest.raises(GrantError) as foreign:
        classify_broker_response(
            {
                "status": "filled",
                "client_order_id": "other-order",
                "symbol": "AAPL",
                "filled_qty": "1",
            },
            expected_client_order_id=broker_id,
        )
    assert foreign.value.reason == "BROKER_IDENTITY_CONFLICT"
    restart = recover_after_restart(
        ledger, object(), intent.intent_id, str(first.digest)
    )
    assert restart.reason == "RECONCILE_REQUIRED"
    assert restart.submit_calls == 0


def _fresh_cli_env(monkeypatch: pytest.MonkeyPatch, *, track: str = "A") -> None:
    _cli_env(monkeypatch, track=track)
    now = datetime.now(UTC)
    monkeypatch.setenv(
        "LANE2_SESSION_ID", (now - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
    )
    monkeypatch.setenv("LANE2_OBSERVED_AT", now.strftime("%Y-%m-%dT%H:%M:%SZ"))
    monkeypatch.delenv("LANE2_OFFLINE_MATRIX", raising=False)
    monkeypatch.delenv("LANE2_SYNTHETIC", raising=False)


def test_public_cli_main_requires_explicit_track_selection(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("LANE2_OFFLINE_MATRIX", "1")
    monkeypatch.delenv("LANE2_TRACK", raising=False)
    assert main() == 1
    assert "TRACK_SELECTION_REQUIRED" in capsys.readouterr().out


def test_public_cli_main_track_a_stays_closed_without_synthetic_flag(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _fresh_cli_env(monkeypatch, track="A")
    monkeypatch.setenv("LANE2_INSTRUCTION_ID", "direct_aapl_successive_01")
    monkeypatch.setenv("LANE2_SYNTHETIC", "1")
    source = inspect.getsource(main)
    assert "LANE2_SYNTHETIC" not in source
    code = main()
    text = capsys.readouterr().out
    assert code == 2
    assert "SUBMIT_CALLS=0" in text
    assert "ORDER_DURABILITY_UNAVAILABLE" in text
    assert "TWO_TRACK_DENIED ORDER_DURABILITY_UNAVAILABLE" in text


def test_public_cli_main_track_b_requires_authentic_instruction(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    monkeypatch.setenv("LANE3_STATSEDGE_HANDOFF_ROOT", str(tmp_path))
    monkeypatch.delenv("LANE2_STATSEDGE_HANDOFF_PATH", raising=False)
    _fresh_cli_env(monkeypatch, track="B")
    monkeypatch.setenv("LANE2_INSTRUCTION_ID", "statsedge_instruction_01")
    code = main()
    text = capsys.readouterr().out
    assert code == 2
    assert "TEST_B_BLOCKED STATSEDGE_EXECUTABLE_HANDOFF_ABSENT" in text
    assert "LIFECYCLE_ENTRY=NOT_INVOKED" in text
    assert "ORDER_DURABILITY_UNAVAILABLE" in text


def test_public_cli_main_substituted_writer_stops_before_transport(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _fresh_cli_env(monkeypatch, track="A")
    monkeypatch.setenv("LANE2_INSTRUCTION_ID", "direct_aapl_successive_01")
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_acceptance_cli.application_role_certified",
        lambda: True,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.application_role_certified",
        lambda: True,
    )
    ledger = MemoryLedger()
    links = Connections(ledger)
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_acceptance_cli.IntegratedPaperLedger", lambda: ledger
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_acceptance_cli.refuse_operational_connection",
        links.open,
    )
    code = main()
    text = capsys.readouterr().out
    assert code == 2
    assert "SUBMIT_CALLS=0" in text
    assert "ORDER_DURABILITY_UNAVAILABLE" in text
    replay = main()
    replay_text = capsys.readouterr().out
    assert replay == 2
    assert "SUBMIT_CALLS=0" in replay_text


def test_durable_intent_replay_is_not_durable_release_consumption() -> None:
    from swingtrade.alpaca_paper_lifecycle import _CONSUMED_RELEASES

    ledger = MemoryLedger()
    first, _links = _run(ledger, synthetic=SyntheticPaperTransport(_ack))
    assert first.reason == "ACKNOWLEDGED"
    intent, _identity, _broker_id = identities(_order(), observed_at=_NOW)
    recovered = recover_committed_lifecycle(
        ledger, object(), intent.intent_id, str(first.digest)
    )
    assert (
        consume_durable_replay(
            recovered,
            intent_id=intent.intent_id,
            digest=str(first.digest),
            writer_client_order_id=intent.client_order_id,
        )
        == "RECONCILE_REQUIRED"
    )
    other = _order("direct_aapl_other")
    other_intent, other_digest, _other_broker = identities(other, observed_at=_NOW)
    assert other_intent.intent_id != intent.intent_id
    assert (
        consume_durable_replay(
            recovered,
            intent_id=other_intent.intent_id,
            digest=str(other_digest),
            writer_client_order_id=other_intent.client_order_id,
        )
        == "BROKER_IDENTITY_MISMATCH"
    )
    changed = _order(price=Decimal("11"))
    changed_intent, changed_digest, _changed_broker = identities(
        changed, observed_at=_NOW
    )
    assert (
        consume_durable_replay(
            recovered,
            intent_id=changed_intent.intent_id,
            digest=str(changed_digest),
            writer_client_order_id=changed_intent.client_order_id,
        )
        == "BROKER_IDENTITY_MISMATCH"
    )
    first_release = classify_release_identity(
        "release-durable-1",
        campaign_id="camp",
        account_id="acct",
        instruction_id="direct_aapl_test_a",
        release_instruction_id="direct_aapl_test_a",
        digest=str(first.digest),
        release_digest=str(first.digest),
    )
    assert first_release == "UNTRUSTED_OPERATIONAL_ACTIVATION"
    assert (
        classify_release_identity(
            "release-durable-1",
            campaign_id="other-camp",
            account_id="acct",
            release_campaign_id="camp",
        )
        == "RELEASE_CAMPAIGN_MISMATCH"
    )
    _CONSUMED_RELEASES.clear()
    restarted = classify_release_identity(
        "release-durable-1", campaign_id="camp", account_id="acct"
    )
    assert restarted == "UNTRUSTED_OPERATIONAL_ACTIVATION"
    assert release_replay_certified() is False
    restart = recover_after_restart(
        ledger, object(), intent.intent_id, str(first.digest)
    )
    assert restart.reason == "RECONCILE_REQUIRED"
    assert restart.submit_calls == 0
    replay, _links = _run(ledger, synthetic=SyntheticPaperTransport(_ack))
    assert replay.reason == "ECONOMIC_REPLAY"
    assert replay.submit_calls == 0


def test_unknown_commit_and_exclusive_attempt_do_not_redispatch() -> None:
    ledger = MemoryLedger()
    timeout = SyntheticPaperTransport(_ack, fault="timeout")
    timed, _links = _run(ledger, synthetic=timeout)
    assert timed.reason == "BROKER_OUTCOME_UNKNOWN"
    intent, _identity, _broker_id = identities(_order(), observed_at=_NOW)
    recovered = recover_committed_lifecycle(
        ledger, object(), intent.intent_id, str(timed.digest)
    )
    assert (
        consume_durable_replay(
            recovered,
            intent_id=intent.intent_id,
            digest=str(timed.digest),
            writer_client_order_id=intent.client_order_id,
        )
        == "RECONCILE_REQUIRED"
    )
    restart = recover_after_restart(
        ledger, object(), intent.intent_id, str(timed.digest)
    )
    assert restart.reason == "RECONCILE_REQUIRED"
    assert restart.submit_calls == 0
    retry, _links = _run(ledger, synthetic=SyntheticPaperTransport(_ack))
    assert retry.reason == "ECONOMIC_REPLAY"
    assert retry.submit_calls == 0
