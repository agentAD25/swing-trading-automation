"""Atomic campaign-ceiling checks for the PAPER writer. No database socket."""

from __future__ import annotations

import inspect
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import (
    CAMPAIGN_ATOMIC_CEILING_CERTIFIED,
    IntegratedPaperLedger,
    campaign_atomic_ceiling_certified,
    require_accepted_writer,
    require_certified_campaign_admission,
    trading_day,
    writer_supports_campaign_ceiling,
)
from swingtrade.alpaca_paper_order_sim import MAX_NEW_CAMPAIGN, MAX_NEW_PER_DAY
from swingtrade.execution_ledger import LedgerConflict, LedgerRejected
from swingtrade.execution_ledger_paper import (
    AUTHORIZES_SUBMISSION,
    PaperIntent,
    paper_counters,
    record_paper_intent,
    record_paper_outcome,
)
from tests.unit.test_execution_ledger_paper import ACCOUNT, BINDING, Connection, paper

NEW_YORK = ZoneInfo("America/New_York")


def _intent(serial: int, **overrides: object) -> PaperIntent:
    values: dict[str, object] = {
        "intent_id": f"intent_camp_{serial:03d}",
        "decision_id": f"decision_camp_{serial:03d}",
        "client_order_id": f"client_camp_{serial:03d}",
        "correlation_id": f"corr_camp_{serial:03d}",
        "campaign_id": "campaign_paper_001",
        "session_id": "session_paper_001",
        "daily_risk_id": "risk_paper_000001",
        "account_namespace": "account_synthetic",
        "account_binding": ACCOUNT,
        "campaign_binding": BINDING,
    }
    values.update(overrides)
    return paper(**values)


def _admit(
    connection: Connection,
    serial: int,
    *,
    admission_ceiling: int | None = 3,
    campaign_ceiling: int | None = 8,
    **overrides: object,
) -> object:
    return record_paper_intent(
        connection,
        _intent(serial, **overrides),
        event_id=f"event_camp_{serial:03d}",
        admission_ceiling=admission_ceiling,
        campaign_ceiling=campaign_ceiling,
    )


def test_campaign_ceiling_parameter_is_declared() -> None:
    parameters = inspect.signature(record_paper_intent).parameters
    assert "campaign_ceiling" in parameters
    assert parameters["campaign_ceiling"].default is None
    assert writer_supports_campaign_ceiling() is True
    assert CAMPAIGN_ATOMIC_CEILING_CERTIFIED is False
    assert campaign_atomic_ceiling_certified() is False
    assert AUTHORIZES_SUBMISSION is False


def test_legacy_admission_ceiling_stays_session_scoped_without_campaign_ceiling() -> None:
    connection = Connection()
    _admit(connection, 1, campaign_ceiling=None, admission_ceiling=1)
    second = _admit(
        connection,
        2,
        campaign_ceiling=None,
        admission_ceiling=1,
        session_id="session_paper_002",
    )
    assert second.inserted is True
    with pytest.raises(LedgerConflict):
        _admit(connection, 3, campaign_ceiling=None, admission_ceiling=1)


def test_three_day_campaign_accepts_eight_and_refuses_nine() -> None:
    connection = Connection()
    serial = 1
    for day, count in (
        ("risk_paper_day0001", 3),
        ("risk_paper_day0002", 3),
        ("risk_paper_day0003", 2),
    ):
        for _ in range(count):
            admitted = _admit(connection, serial, daily_risk_id=day)
            assert admitted.inserted is True
            assert admitted.authorizes_submission is False
            serial += 1
    with pytest.raises(LedgerConflict):
        _admit(connection, serial, daily_risk_id="risk_paper_day0003")
    replay = record_paper_intent(
        connection,
        _intent(1, daily_risk_id="risk_paper_day0001"),
        event_id="event_camp_001",
        admission_ceiling=3,
        campaign_ceiling=8,
    )
    assert replay.inserted is False
    assert replay.authorizes_submission is False


def test_fourth_same_day_admission_is_refused() -> None:
    connection = Connection()
    for serial in range(1, 4):
        _admit(connection, serial)
    with pytest.raises(LedgerConflict):
        _admit(connection, 4)


def test_same_day_session_change_cannot_bypass_daily_ceiling() -> None:
    connection = Connection()
    for serial in range(1, 4):
        _admit(connection, serial)
    with pytest.raises(LedgerConflict):
        _admit(connection, 4, session_id="session_paper_099")
    session_scoped = paper_counters(
        connection, "campaign_paper_001", "session_paper_099", "risk_paper_000001"
    )
    assert session_scoped["admissions"] == 0


def test_new_day_session_change_cannot_bypass_campaign_ceiling() -> None:
    connection = Connection()
    serial = 1
    for day in ("risk_paper_day0001", "risk_paper_day0002", "risk_paper_day0003"):
        limit = 2 if day.endswith("3") else 3
        for _ in range(limit):
            _admit(
                connection,
                serial,
                daily_risk_id=day,
                session_id=f"session_paper_{serial:03d}",
            )
            serial += 1
    with pytest.raises(LedgerConflict):
        _admit(
            connection,
            serial,
            daily_risk_id="risk_paper_day0004",
            session_id="session_paper_900",
        )


def test_restart_preserves_daily_and_campaign_counts() -> None:
    published = Connection()
    serial = 1
    for day, count in (("risk_paper_day0001", 3), ("risk_paper_day0002", 3)):
        for _ in range(count):
            writer = Connection(published.published)
            _admit(writer, serial, daily_risk_id=day)
            writer.commit()
            serial += 1
    restarted = Connection(published.published)
    _admit(restarted, serial, daily_risk_id="risk_paper_day0003")
    restarted.commit()
    serial += 1
    _admit(restarted, serial, daily_risk_id="risk_paper_day0003")
    restarted.commit()
    later = Connection(published.published)
    with pytest.raises(LedgerConflict):
        _admit(later, serial + 1, daily_risk_id="risk_paper_day0003")


def test_account_and_campaign_identities_cannot_borrow_capacity() -> None:
    connection = Connection()
    for serial in range(1, 9):
        day = "risk_paper_day0001" if serial <= 3 else "risk_paper_day0002"
        if serial > 6:
            day = "risk_paper_day0003"
        _admit(connection, serial, daily_risk_id=day)
    other_account = _admit(
        connection,
        20,
        account_namespace="account_other_01",
        daily_risk_id="risk_paper_day0001",
    )
    other_campaign = _admit(
        connection,
        21,
        campaign_id="campaign_paper_002",
        daily_risk_id="risk_paper_day0001",
    )
    assert other_account.inserted is True
    assert other_campaign.inserted is True
    with pytest.raises(LedgerConflict):
        _admit(connection, 9, daily_risk_id="risk_paper_day0003")


def test_unknown_and_rejected_outcomes_do_not_free_capacity() -> None:
    connection = Connection()
    first = _admit(connection, 1)
    record_paper_outcome(connection, first.intent_id, "UNKNOWN", event_id="event_out_0001")
    second = _admit(connection, 2)
    record_paper_outcome(connection, second.intent_id, "REJECTED", event_id="event_out_0002")
    _admit(connection, 3)
    with pytest.raises(LedgerConflict):
        _admit(connection, 4)
    for serial in range(4, 9):
        day = "risk_paper_day0002" if serial <= 6 else "risk_paper_day0003"
        _admit(connection, serial, daily_risk_id=day)
    with pytest.raises(LedgerConflict):
        _admit(connection, 9, daily_risk_id="risk_paper_day0003")


def test_conflicting_replay_and_invalid_ceilings_fail_closed() -> None:
    connection = Connection()
    _admit(connection, 1)
    with pytest.raises(LedgerConflict):
        record_paper_intent(
            connection,
            _intent(1, quantity=_intent(1).quantity + 1),
            event_id="event_camp_001",
            admission_ceiling=3,
            campaign_ceiling=8,
        )
    for ceiling in (0, -1, True, 1.5, "8"):
        with pytest.raises(LedgerRejected):
            record_paper_intent(
                connection,
                _intent(2),
                event_id="event_camp_002",
                admission_ceiling=3,
                campaign_ceiling=ceiling,  # type: ignore[arg-type]
            )
        with pytest.raises(LedgerRejected):
            record_paper_intent(
                connection,
                _intent(2),
                event_id="event_camp_002",
                admission_ceiling=ceiling,  # type: ignore[arg-type]
                campaign_ceiling=8,
            )


def test_rollback_leaves_no_committed_campaign_admission() -> None:
    connection = Connection()
    _admit(connection, 1)
    connection.rollback()
    reader = Connection(connection.published)
    admitted = _admit(reader, 1)
    assert admitted.inserted is True


def test_new_york_trading_day_boundary_and_dst_are_distinct_daily_keys() -> None:
    before_midnight = datetime(2026, 3, 8, 4, 30, tzinfo=UTC)
    after_midnight = datetime(2026, 3, 8, 5, 30, tzinfo=UTC)
    spring_forward = datetime(2026, 3, 8, 7, 30, tzinfo=UTC)
    assert trading_day(before_midnight) == "2026-03-07"
    assert trading_day(after_midnight) == "2026-03-08"
    assert trading_day(spring_forward) == "2026-03-08"
    assert before_midnight.astimezone(NEW_YORK).date().isoformat() == "2026-03-07"
    connection = Connection()
    for serial in range(1, 4):
        _admit(connection, serial, daily_risk_id="risk_paper_dst0001")
    next_day = _admit(connection, 4, daily_risk_id="risk_paper_dst0002")
    assert next_day.inserted is True


def test_lane2_consumer_can_pass_daily_and_campaign_ceilings() -> None:
    connection = Connection()
    ledger = IntegratedPaperLedger()
    admitted = ledger.record_intent(
        connection,
        _intent(1),
        event_id="event_camp_001",
        admission_ceiling=MAX_NEW_PER_DAY,
        campaign_ceiling=MAX_NEW_CAMPAIGN,
    )
    assert admitted.inserted is True
    assert admitted.authorizes_submission is False
    with pytest.raises(GrantError) as writer_gate:
        require_accepted_writer()
    assert writer_gate.value.reason == "WRITER_IDENTITY_MISMATCH"
    with pytest.raises(GrantError) as campaign_gate:
        require_certified_campaign_admission()
    assert campaign_gate.value.reason == "CAMPAIGN_ADMISSION_UNCERTIFIED"


def test_malformed_identifiers_fail_closed_before_capacity_use() -> None:
    connection = Connection()
    with pytest.raises(LedgerRejected):
        record_paper_intent(
            connection,
            _intent(1, campaign_id="BAD"),
            event_id="event_camp_001",
            admission_ceiling=3,
            campaign_ceiling=8,
        )
    assert connection.idempotency == {}
