"""Combined Lane 2 consumer checks against the installed PAPER writer.

These tests use the actual ``execution_ledger_paper`` module. They skip on a
Lane 2-only checkout whose writer lacks recovery. They do not open PostgreSQL
or a broker connection. Synthetic Test B economics are not an authenticated
StatsEdge instruction.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import (
    IntegratedPaperLedger,
    ObservationSet,
    SessionFacts,
    approved_test_order,
    identities,
    recover_after_restart,
    recover_committed_lifecycle,
    require_certified_campaign_admission,
    run_lifecycle,
)
from swingtrade.execution_ledger import LedgerConflict, LedgerRejected
from swingtrade.execution_ledger_paper import (
    PaperIntent,
    claim_paper_attempt,
    confirm_paper_intent,
    paper_counters,
    record_paper_intent,
    record_paper_outcome,
    record_paper_submission,
)
from tests.unit.test_alpaca_paper_final_writer_compat import Connection, Published

_NOW = datetime(2026, 12, 21, 15, 0, tzinfo=UTC)
_RECOVER = getattr(
    __import__("swingtrade.execution_ledger_paper", fromlist=["recover_paper_lifecycle"]),
    "recover_paper_lifecycle",
    None,
)
pytestmark = pytest.mark.skipif(
    _RECOVER is None or "order_type" not in PaperIntent.__dataclass_fields__,
    reason="COMBINED_WRITER_UNAVAILABLE",
)


def _order(instruction_id: str = "direct_aapl_test_a", **changes: object):
    values = {
        "limit_price": Decimal("10"),
        "campaign_id": "camp",
        "account_id": "acct",
        "session_id": "sess",
        "instruction_id": instruction_id,
    }
    values.update(changes)
    return approved_test_order(**values)  # type: ignore[arg-type]


def _session() -> SessionFacts:
    return SessionFacts(
        attested=True,
        windows_identity_ok=True,
        signed_campaign_ok=True,
        started_at=_NOW,
        runtime_role_certified=True,
    )


def _observed() -> ObservationSet:
    return ObservationSet(
        account_id="acct",
        clock_open=True,
        asset_tradable=True,
        position=Decimal("0"),
        open_orders=0,
        day_count=0,
        campaign_count=0,
        observed_at=_NOW,
    )


def _write(published: Published, action: Callable[[Connection], object]) -> object:
    writer = Connection(published)
    result = action(writer)
    writer.commit()
    return result


def test_combined_direct_aapl_admission_and_independent_second_instruction() -> None:
    published = Published()
    first, first_identity, first_broker = identities(_order(), observed_at=_NOW)
    second, second_identity, second_broker = identities(
        _order("direct_aapl_test_b_synthetic"), observed_at=_NOW
    )
    admitted = _write(
        published,
        lambda writer: record_paper_intent(writer, first, event_id="event_comb_00001"),
    )
    second_admission = _write(
        published,
        lambda writer: record_paper_intent(writer, second, event_id="event_comb_00002"),
    )
    assert first.intent_id != second.intent_id
    assert first_identity != second_identity
    assert first.client_order_id != second.client_order_id
    assert first_broker != second_broker
    assert first.client_order_id != first_broker
    assert admitted.digest != first_identity
    assert admitted.authorizes_submission is False
    assert second_admission.inserted is True
    confirmed = confirm_paper_intent(
        Connection(published), first.intent_id, admitted.digest
    )
    assert confirmed.digest == admitted.digest
    assert first.order_type == "limit"
    assert first.time_in_force == "day"
    assert first.source_fingerprint == ""


def test_combined_replay_conflict_and_exclusive_attempt() -> None:
    published = Published()
    intent, _identity, _broker = identities(_order(), observed_at=_NOW)
    first = _write(
        published,
        lambda writer: record_paper_intent(writer, intent, event_id="event_comb_00003"),
    )
    replay_writer = Connection(published)
    replay = record_paper_intent(replay_writer, intent, event_id="event_comb_00004")
    replay_writer.commit()
    assert replay.inserted is False
    assert replay.digest == first.digest
    conflicted = PaperIntent(**{**intent.__dict__, "quantity": Decimal("2")})
    with pytest.raises(LedgerConflict):
        record_paper_intent(
            Connection(published), conflicted, event_id="event_comb_00005"
        )
    claimed = _write(
        published,
        lambda writer: claim_paper_attempt(
            writer, intent.intent_id, event_id="event_comb_00006"
        ),
    )
    replay_claim = _write(
        published,
        lambda writer: claim_paper_attempt(
            writer, intent.intent_id, event_id="event_comb_00007"
        ),
    )
    assert claimed.inserted is True
    assert replay_claim.inserted is False
    submitted = _write(
        published,
        lambda writer: record_paper_submission(
            writer, intent.intent_id, event_id="event_comb_00008"
        ),
    )
    assert submitted.attempt_state == "SUBMISSION_NOTED"


def test_combined_unknown_rejected_and_monotonic_fills() -> None:
    published = Published()
    intent, _identity, _broker = identities(_order(), observed_at=_NOW)
    admission = _write(
        published,
        lambda writer: record_paper_intent(writer, intent, event_id="event_comb_00009"),
    )
    _write(
        published,
        lambda writer: claim_paper_attempt(
            writer, intent.intent_id, event_id="event_comb_00010"
        ),
    )
    _write(
        published,
        lambda writer: record_paper_submission(
            writer, intent.intent_id, event_id="event_comb_00011"
        ),
    )
    _write(
        published,
        lambda writer: record_paper_outcome(
            writer,
            intent.intent_id,
            "UNKNOWN",
            event_id="event_comb_00012",
            broker_order_id="broker-comb-1",
            broker_status="unknown",
            observed_at="2026-12-21T15:00:00Z",
        ),
    )
    recovered = recover_committed_lifecycle(
        IntegratedPaperLedger(),
        Connection(published),
        intent.intent_id,
        admission.digest,
    )
    assert recovered.outcome == "UNKNOWN"
    assert recovered.restart_class == "RECONCILE"
    restart = recover_after_restart(
        IntegratedPaperLedger(),
        Connection(published),
        intent.intent_id,
        admission.digest,
    )
    assert restart.reason == "RECONCILE_REQUIRED"
    assert restart.submit_calls == 0

    rejected_published = Published()
    rejected_intent, _rid, _rb = identities(
        _order("direct_aapl_rejected"), observed_at=_NOW
    )
    rejected_admission = _write(
        rejected_published,
        lambda writer: record_paper_intent(
            writer, rejected_intent, event_id="event_comb_00013"
        ),
    )
    _write(
        rejected_published,
        lambda writer: claim_paper_attempt(
            writer, rejected_intent.intent_id, event_id="event_comb_00014"
        ),
    )
    _write(
        rejected_published,
        lambda writer: record_paper_submission(
            writer, rejected_intent.intent_id, event_id="event_comb_00015"
        ),
    )
    _write(
        rejected_published,
        lambda writer: record_paper_outcome(
            writer,
            rejected_intent.intent_id,
            "REJECTED",
            event_id="event_comb_00016",
            broker_status="rejected",
            observed_at="2026-12-21T15:00:01Z",
        ),
    )
    closed = recover_committed_lifecycle(
        IntegratedPaperLedger(),
        Connection(rejected_published),
        rejected_intent.intent_id,
        rejected_admission.digest,
    )
    assert closed.outcome == "REJECTED"
    assert closed.restart_class == "TERMINAL"

    fill_published = Published()
    fill_intent, _fid, _fb = identities(_order("direct_aapl_fill"), observed_at=_NOW)
    fill_admission = _write(
        fill_published,
        lambda writer: record_paper_intent(
            writer, fill_intent, event_id="event_comb_00017"
        ),
    )
    _write(
        fill_published,
        lambda writer: claim_paper_attempt(
            writer, fill_intent.intent_id, event_id="event_comb_00018"
        ),
    )
    _write(
        fill_published,
        lambda writer: record_paper_submission(
            writer, fill_intent.intent_id, event_id="event_comb_00019"
        ),
    )
    _write(
        fill_published,
        lambda writer: record_paper_outcome(
            writer,
            fill_intent.intent_id,
            "FILL",
            event_id="event_comb_00020",
            fill_quantity=Decimal("0.5"),
            broker_order_id="broker-fill-comb",
            broker_status="partially_filled",
            observed_at="2026-12-21T15:00:02Z",
        ),
    )
    _write(
        fill_published,
        lambda writer: record_paper_outcome(
            writer,
            fill_intent.intent_id,
            "FILL",
            event_id="event_comb_00021",
            fill_quantity=Decimal("1"),
            broker_order_id="broker-fill-comb",
            broker_status="filled",
            observed_at="2026-12-21T15:00:03Z",
        ),
    )
    replayed = _write(
        fill_published,
        lambda writer: record_paper_outcome(
            writer,
            fill_intent.intent_id,
            "FILL",
            event_id="event_comb_00022",
            fill_quantity=Decimal("1"),
            broker_order_id="broker-fill-comb",
            broker_status="filled",
            observed_at="2026-12-21T15:00:03Z",
        ),
    )
    assert replayed.inserted is False
    with pytest.raises(LedgerConflict):
        record_paper_outcome(
            Connection(fill_published),
            fill_intent.intent_id,
            "FILL",
            event_id="event_comb_00023",
            fill_quantity=Decimal("0.25"),
            broker_order_id="broker-fill-comb",
            broker_status="partially_filled",
            observed_at="2026-12-21T15:00:04Z",
        )
    with pytest.raises((LedgerConflict, LedgerRejected)):
        record_paper_outcome(
            Connection(fill_published),
            fill_intent.intent_id,
            "FILL",
            event_id="event_comb_00024",
            fill_quantity=Decimal("2"),
            broker_order_id="broker-fill-comb",
            broker_status="filled",
            observed_at="2026-12-21T15:00:05Z",
        )
    filled = recover_committed_lifecycle(
        IntegratedPaperLedger(),
        Connection(fill_published),
        fill_intent.intent_id,
        fill_admission.digest,
    )
    assert filled.fill_quantity == "1"
    assert filled.broker_order_id == "broker-fill-comb"
    assert filled.restart_class == "TERMINAL"


def test_combined_account_and_campaign_isolation() -> None:
    published = Published()
    first, _i, _b = identities(_order(), observed_at=_NOW)
    other_account, _oi, _ob = identities(
        _order(account_id="acct_other"), observed_at=_NOW
    )
    other_campaign, _ci, _cb = identities(
        _order(campaign_id="camp_other"), observed_at=_NOW
    )
    _write(
        published,
        lambda writer: record_paper_intent(writer, first, event_id="event_comb_00025"),
    )
    _write(
        published,
        lambda writer: record_paper_intent(
            writer, other_account, event_id="event_comb_00026"
        ),
    )
    _write(
        published,
        lambda writer: record_paper_intent(
            writer, other_campaign, event_id="event_comb_00027"
        ),
    )
    reader = Connection(published)
    first_counts = paper_counters(
        reader, first.campaign_id, first.session_id, first.daily_risk_id
    )
    other_counts = paper_counters(
        reader,
        other_campaign.campaign_id,
        other_campaign.session_id,
        other_campaign.daily_risk_id,
    )
    assert first.account_namespace != other_account.account_namespace
    assert first.campaign_id != other_campaign.campaign_id
    assert first_counts["admissions"] == 2
    assert other_counts["admissions"] == 1


@pytest.mark.skipif(
    "campaign_ceiling" not in inspect.signature(record_paper_intent).parameters,
    reason="ATOMIC_CAMPAIGN_CEILING_BLOCKED",
)
def test_combined_campaign_ceiling_refuses_ninth_admission() -> None:
    from tests.unit.test_alpaca_paper_atomic_campaign_consumer import (
        test_writer_allows_three_then_three_then_two_and_refuses_ninth,
    )

    test_writer_allows_three_then_three_then_two_and_refuses_ninth()


def test_combined_daily_ceiling_does_not_enforce_campaign_eight() -> None:
    published = Published()
    admitted = 0
    last = None
    for day, count in (
        (_NOW, 3),
        (datetime(2026, 12, 22, 15, 0, tzinfo=UTC), 3),
        (datetime(2026, 12, 23, 15, 0, tzinfo=UTC), 3),
    ):
        for index in range(count):
            intent, _identity, _broker = identities(
                _order(f"direct_aapl_comb_cap_{day.day}_{index}"),
                observed_at=day,
            )
            _write(
                published,
                lambda writer, current=intent, serial=admitted: record_paper_intent(
                    writer,
                    current,
                    event_id=f"event_ccap_{serial:04d}",
                    admission_ceiling=3,
                ),
            )
            admitted += 1
            last = intent
    assert last is not None
    counts = paper_counters(
        Connection(published), last.campaign_id, last.session_id, last.daily_risk_id
    )
    assert admitted == 9
    assert counts["admissions"] == 3


def test_combined_lifecycle_stops_without_operational_release(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.authorize_campaign", lambda: None
    )
    published = Published()

    def open_connection() -> Connection:
        return Connection(published)

    def commit(connection: object) -> None:
        connection.commit()  # type: ignore[attr-defined]

    with pytest.raises(GrantError) as blocked:
        run_lifecycle(
            _order(),
            _session(),
            _observed(),
            IntegratedPaperLedger(),
            now=_NOW,
            open_writer=open_connection,
            open_reader=open_connection,
            commit=commit,
        )
    assert blocked.value.reason == "CAMPAIGN_ADMISSION_UNCERTIFIED"
    intent, _identity, _broker = identities(_order(), observed_at=_NOW)
    writer = Connection(published)
    admission = record_paper_intent(
        writer, intent, event_id="event_comb_life_01", admission_ceiling=3
    )
    writer.commit()
    recovered = recover_committed_lifecycle(
        IntegratedPaperLedger(),
        Connection(published),
        intent.intent_id,
        admission.digest,
    )
    assert recovered.attempt_state == "ADMITTED"
    assert recovered.authorizes_submission is False
    with pytest.raises(GrantError) as caught:
        require_certified_campaign_admission()
    assert caught.value.reason == "CAMPAIGN_ADMISSION_UNCERTIFIED"
