"""Atomic campaign-ceiling consumer cases for the accepted PAPER writer.

These tests call the installed ``record_paper_intent`` interface through an
in-memory connection. They are offline consumer compatibility checks. They
are not Lane 4's real PostgreSQL acceptance and they do not certify
application-role runtime.
"""

from __future__ import annotations

import inspect
import threading
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import (
    IntegratedPaperLedger,
    approved_test_order,
    campaign_atomic_ceiling_certified,
    identities,
    require_certified_campaign_admission,
    writer_supports_campaign_ceiling,
)
from swingtrade.execution_ledger import LedgerConflict
from swingtrade.execution_ledger_paper import record_paper_intent, record_paper_outcome
from tests.unit.test_alpaca_paper_final_writer_compat import Connection, Published
from tests.unit.test_alpaca_paper_lifecycle import MemoryLedger

_NOW = datetime(2026, 12, 21, 15, 0, tzinfo=UTC)
_DAY_TWO = datetime(2026, 12, 22, 15, 0, tzinfo=UTC)
_DAY_THREE = datetime(2026, 12, 23, 15, 0, tzinfo=UTC)


def _order(
    instruction_id: str,
    *,
    campaign_id: str = "camp",
    account_id: str = "acct",
    session_id: str = "sess",
):
    return approved_test_order(
        limit_price=Decimal("10"),
        campaign_id=campaign_id,
        account_id=account_id,
        session_id=session_id,
        instruction_id=instruction_id,
    )


def _admit(
    published: Published,
    instruction_id: str,
    observed_at: datetime,
    serial: int,
    *,
    session_id: str = "sess",
):
    intent, _identity, _broker = identities(
        _order(instruction_id, session_id=session_id), observed_at=observed_at
    )
    writer = Connection(published)
    admission = record_paper_intent(
        writer,
        intent,
        event_id=f"event_atom_{serial:04d}",
        admission_ceiling=3,
        campaign_ceiling=8,
    )
    writer.commit()
    return intent, admission


def test_memory_ledger_campaign_ceiling_is_not_durable_certification() -> None:
    ledger = MemoryLedger(campaign_ceiling=8)
    assert ledger.campaign_ceiling == 8
    assert writer_supports_campaign_ceiling() is True
    assert "campaign_ceiling" in inspect.signature(record_paper_intent).parameters
    assert campaign_atomic_ceiling_certified() is False
    with pytest.raises(GrantError) as caught:
        require_certified_campaign_admission()
    assert caught.value.reason == "CAMPAIGN_ADMISSION_UNCERTIFIED"


def test_writer_refuses_a_fourth_same_day_admission() -> None:
    published = Published()
    for index in range(3):
        _intent, admission = _admit(
            published, f"direct_aapl_day_{index}", _NOW, index
        )
        assert admission.inserted is True
    fourth, _identity, _broker = identities(
        _order("direct_aapl_day_fourth"), observed_at=_NOW
    )
    writer = Connection(published)
    with pytest.raises(LedgerConflict):
        record_paper_intent(
            writer,
            fourth,
            event_id="event_atom_day_fourth",
            admission_ceiling=3,
            campaign_ceiling=8,
        )


def test_writer_allows_three_then_three_then_two_and_refuses_ninth() -> None:
    published = Published()
    serial = 0
    last = None
    for day, count in ((_NOW, 3), (_DAY_TWO, 3), (_DAY_THREE, 2)):
        for index in range(count):
            last, admission = _admit(
                published, f"direct_aapl_atom_{day.day}_{index}", day, serial
            )
            serial += 1
            assert admission.inserted is True
            assert admission.authorizes_submission is False
    assert serial == 8
    ninth, _identity, _broker = identities(
        _order("direct_aapl_atom_ninth"), observed_at=_DAY_THREE
    )
    writer = Connection(published)
    with pytest.raises(LedgerConflict):
        record_paper_intent(
            writer,
            ninth,
            event_id="event_atom_ninth",
            admission_ceiling=3,
            campaign_ceiling=8,
        )
    assert last is not None
    replay_writer = Connection(published)
    replay = record_paper_intent(
        replay_writer,
        last,
        event_id="event_atom_replay",
        admission_ceiling=3,
        campaign_ceiling=8,
    )
    assert replay.inserted is False


def test_writer_restart_keeps_campaign_count() -> None:
    published = Published()
    serial = 0
    for day, count in ((_NOW, 3), (_DAY_TWO, 3), (_DAY_THREE, 2)):
        for index in range(count):
            _admit(published, f"direct_aapl_restart_{day.day}_{index}", day, serial)
            serial += 1
    restarted = Published()
    restarted.idempotency = dict(published.idempotency)
    restarted.events = list(published.events)
    restarted.intents = dict(published.intents)
    restarted.outbox = dict(published.outbox)
    ninth, _identity, _broker = identities(
        _order("direct_aapl_restart_ninth"), observed_at=_DAY_THREE
    )
    writer = Connection(restarted)
    with pytest.raises(LedgerConflict):
        record_paper_intent(
            writer,
            ninth,
            event_id="event_atom_restart_ninth",
            admission_ceiling=3,
            campaign_ceiling=8,
        )


def test_writer_concurrent_final_slot_has_one_winner() -> None:
    published = Published()
    for serial, day in enumerate(
        [_NOW, _NOW, _NOW, _DAY_TWO, _DAY_TWO, _DAY_TWO, _DAY_THREE]
    ):
        _admit(published, f"direct_aapl_slot_{serial}", day, serial)
    winners: list[str] = []
    errors: list[str] = []

    def contend(instruction_id: str) -> None:
        intent, _identity, _broker = identities(
            _order(instruction_id), observed_at=_DAY_THREE
        )
        writer = Connection(published)
        try:
            admission = record_paper_intent(
                writer,
                intent,
                event_id=f"event_{instruction_id}",
                admission_ceiling=3,
                campaign_ceiling=8,
            )
            writer.commit()
            if admission.inserted:
                winners.append(instruction_id)
        except LedgerConflict:
            errors.append(instruction_id)

    threads = [
        threading.Thread(target=contend, args=("direct_aapl_slot_a",)),
        threading.Thread(target=contend, args=("direct_aapl_slot_b",)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(winners) == 1
    assert len(errors) == 1


def test_writer_new_session_does_not_reset_campaign_capacity() -> None:
    published = Published()
    serial = 0
    for day, count in ((_NOW, 3), (_DAY_TWO, 3), (_DAY_THREE, 2)):
        for index in range(count):
            _admit(published, f"direct_aapl_sess_{day.day}_{index}", day, serial)
            serial += 1
    later = approved_test_order(
        limit_price=Decimal("10"),
        campaign_id="camp",
        account_id="acct",
        session_id="sess-later",
        instruction_id="direct_aapl_sess_later",
    )
    intent, _identity, _broker = identities(later, observed_at=_DAY_THREE)
    writer = Connection(published)
    with pytest.raises(LedgerConflict):
        record_paper_intent(
            writer,
            intent,
            event_id="event_atom_session",
            admission_ceiling=3,
            campaign_ceiling=8,
        )


def test_writer_account_and_campaign_isolation() -> None:
    published = Published()
    first, _admission = _admit(published, "direct_aapl_iso_1", _NOW, 0)
    other_account, _identity, _broker = identities(
        _order("direct_aapl_iso_acct", account_id="other"),
        observed_at=_NOW,
    )
    other_campaign, _identity, _broker = identities(
        _order("direct_aapl_iso_camp", campaign_id="other-camp"),
        observed_at=_NOW,
    )
    writer = Connection(published)
    account_admission = record_paper_intent(
        writer,
        other_account,
        event_id="event_atom_acct",
        admission_ceiling=3,
        campaign_ceiling=8,
    )
    writer.commit()
    campaign_writer = Connection(published)
    campaign_admission = record_paper_intent(
        campaign_writer,
        other_campaign,
        event_id="event_atom_camp",
        admission_ceiling=3,
        campaign_ceiling=8,
    )
    campaign_writer.commit()
    assert first.account_namespace != other_account.account_namespace
    assert first.campaign_id != other_campaign.campaign_id
    assert account_admission.inserted is True
    assert campaign_admission.inserted is True


def test_writer_unknown_and_rejected_do_not_release_capacity() -> None:
    published = Published()
    admitted = []
    serial = 0
    for day, count in ((_NOW, 3), (_DAY_TWO, 3), (_DAY_THREE, 2)):
        for index in range(count):
            intent, _admission = _admit(
                published, f"direct_aapl_hold_{day.day}_{index}", day, serial
            )
            admitted.append(intent)
            serial += 1
    unknown = Connection(published)
    record_paper_outcome(
        unknown,
        admitted[0].intent_id,
        "UNKNOWN",
        event_id="event_atom_unknown",
    )
    unknown.commit()
    rejected = Connection(published)
    record_paper_outcome(
        rejected,
        admitted[1].intent_id,
        "REJECTED",
        event_id="event_atom_rejected",
    )
    rejected.commit()
    ninth, _identity, _broker = identities(
        _order("direct_aapl_hold_ninth"), observed_at=_DAY_THREE
    )
    writer = Connection(published)
    with pytest.raises(LedgerConflict):
        record_paper_intent(
            writer,
            ninth,
            event_id="event_atom_hold_ninth",
            admission_ceiling=3,
            campaign_ceiling=8,
        )


def test_integrated_adapter_enforces_campaign_ceiling_when_caller_omits_it() -> None:
    published = Published()
    ledger = IntegratedPaperLedger()
    serial = 0
    last = None
    for day, count in ((_NOW, 3), (_DAY_TWO, 3), (_DAY_THREE, 2)):
        for index in range(count):
            intent, _identity, _broker = identities(
                _order(f"direct_aapl_omit_{day.day}_{index}"),
                observed_at=day,
            )
            writer = Connection(published)
            admission = ledger.record_intent(
                writer,
                intent,
                event_id=f"event_omit_{serial:04d}",
                admission_ceiling=3,
            )
            writer.commit()
            assert admission.inserted is True
            last = intent
            serial += 1
    assert serial == 8
    ninth, _identity, _broker = identities(
        _order("direct_aapl_omit_ninth"),
        observed_at=_DAY_THREE,
    )
    writer = Connection(published)
    with pytest.raises(LedgerConflict):
        ledger.record_intent(
            writer,
            ninth,
            event_id="event_omit_ninth",
            admission_ceiling=3,
        )
    assert last is not None
    replay = ledger.record_intent(
        Connection(published),
        last,
        event_id="event_omit_replay",
        admission_ceiling=3,
    )
    assert replay.inserted is False


def test_integrated_adapter_refuses_weakened_or_widened_ceilings() -> None:
    ledger = IntegratedPaperLedger()
    intent, _identity, _broker = identities(_order("direct_aapl_widen"), observed_at=_NOW)
    writer = Connection(Published())
    with pytest.raises(GrantError) as daily:
        ledger.record_intent(
            writer,
            intent,
            event_id="event_widen_daily",
            admission_ceiling=4,
            campaign_ceiling=8,
        )
    assert daily.value.reason == "DAILY_CEILING_REJECTED"
    with pytest.raises(GrantError) as campaign:
        ledger.record_intent(
            writer,
            intent,
            event_id="event_widen_campaign",
            admission_ceiling=3,
            campaign_ceiling=9,
        )
    assert campaign.value.reason == "CAMPAIGN_CEILING_REJECTED"
    admitted = ledger.record_intent(
        writer,
        intent,
        event_id="event_none_ceilings",
        admission_ceiling=None,
        campaign_ceiling=None,
    )
    writer.commit()
    assert admitted.inserted is True


def test_legacy_writer_without_campaign_ceiling_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def legacy(
        connection: object,
        intent: object,
        *,
        event_id: str,
        admission_ceiling: int | None = None,
    ) -> object:
        del connection, intent, event_id, admission_ceiling
        raise AssertionError("legacy writer must not receive a campaign ceiling")

    monkeypatch.setattr("swingtrade.alpaca_paper_lifecycle.record_paper_intent", legacy)
    intent, _identity, _broker = identities(
        _order("direct_aapl_legacy"), observed_at=_NOW
    )
    with pytest.raises(GrantError) as caught:
        IntegratedPaperLedger().record_intent(
            object(),
            intent,
            event_id="event_atom_legacy",
            admission_ceiling=3,
            campaign_ceiling=8,
        )
    assert caught.value.reason == "CAMPAIGN_ADMISSION_UNCERTIFIED"
