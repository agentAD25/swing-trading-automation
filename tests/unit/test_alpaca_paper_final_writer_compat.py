"""Lane 2 consumer checks against the installed PAPER writer.

These tests use an in-memory connection. They do not open PostgreSQL or a
broker connection. Recovery checks run only when the installed writer
exposes ``recover_paper_lifecycle``.
"""

from __future__ import annotations

import copy
import inspect
import threading
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy.dialects import postgresql

from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import (
    IntegratedPaperLedger,
    approved_test_order,
    identities,
    recover_committed_lifecycle,
    run_lifecycle,
)
from swingtrade.execution_ledger import LedgerConflict
from swingtrade.execution_ledger_paper import (
    claim_paper_attempt,
    confirm_paper_intent,
    paper_counters,
    record_paper_intent,
    record_paper_outcome,
    record_paper_submission,
)

_NOW = datetime(2026, 12, 21, 15, 0, tzinfo=UTC)
_RECOVER = getattr(
    __import__("swingtrade.execution_ledger_paper", fromlist=["recover_paper_lifecycle"]),
    "recover_paper_lifecycle",
    None,
)


class Row:
    def __init__(self, mapping: dict[str, object]) -> None:
        self._mapping = mapping


class Result:
    def __init__(self, rows: list[Row]) -> None:
        self._rows = rows

    def first(self) -> Row | None:
        return self._rows[0] if self._rows else None

    def one_or_none(self) -> Row | None:
        if len(self._rows) > 1:
            raise AssertionError("multiple rows")
        return self._rows[0] if self._rows else None

    def all(self) -> list[Row]:
        return list(self._rows)


class Published:
    def __init__(self) -> None:
        self.idempotency: dict[str, dict[str, object]] = {}
        self.events: list[dict[str, object]] = []
        self.intents: dict[str, dict[str, object]] = {}
        self.outbox: dict[str, dict[str, object]] = {}


class Savepoint:
    def __init__(self, connection: Connection) -> None:
        connection.lock.acquire()
        self._connection = connection
        self._state = connection.snapshot()
        self._open = True

    def commit(self) -> None:
        self._release()

    def rollback(self) -> None:
        self._connection.restore(self._state)
        self._release()

    def _release(self) -> None:
        if self._open:
            self._open = False
            self._connection.lock.release()


class Connection:
    def __init__(self, published: Published | None = None) -> None:
        self.published = published or Published()
        self.idempotency = copy.deepcopy(self.published.idempotency)
        self.events = copy.deepcopy(self.published.events)
        self.intents = copy.deepcopy(self.published.intents)
        self.outbox = copy.deepcopy(self.published.outbox)
        self.lock = threading.RLock()

    def in_transaction(self) -> bool:
        return True

    def begin_nested(self) -> Savepoint:
        return Savepoint(self)

    def snapshot(self) -> dict[str, object]:
        return {
            "idempotency": copy.deepcopy(self.idempotency),
            "events": copy.deepcopy(self.events),
            "intents": copy.deepcopy(self.intents),
            "outbox": copy.deepcopy(self.outbox),
        }

    def restore(self, state: dict[str, object]) -> None:
        self.idempotency = state["idempotency"]  # type: ignore[assignment]
        self.events = state["events"]  # type: ignore[assignment]
        self.intents = state["intents"]  # type: ignore[assignment]
        self.outbox = state["outbox"]  # type: ignore[assignment]

    def commit(self) -> None:
        self.published.idempotency = copy.deepcopy(self.idempotency)
        self.published.events = copy.deepcopy(self.events)
        self.published.intents = copy.deepcopy(self.intents)
        self.published.outbox = copy.deepcopy(self.outbox)

    def execute(self, statement: object, parameters: dict[str, object] | None = None) -> Result:
        compiled = statement.compile(dialect=postgresql.dialect())  # type: ignore[attr-defined, no-untyped-call]
        sql = str(compiled)
        params = dict(compiled.params)
        if parameters:
            params.update(parameters)
        if "pg_advisory_xact_lock" in sql:
            return Result([Row({"pg_advisory_xact_lock": ""})])
        if sql.startswith("INSERT INTO idempotency_records"):
            key = str(params["key"])
            if key in self.idempotency:
                return Result([])
            self.idempotency[key] = {
                "key": key,
                "canonical_result": params["canonical_result"],
            }
            return Result([Row({"key": key})])
        if sql.startswith("UPDATE idempotency_records"):
            key = str(params.get("key_1"))
            if key not in self.idempotency:
                return Result([])
            self.idempotency[key] = {
                "key": key,
                "canonical_result": params["canonical_result"],
            }
            return Result([])
        if sql.startswith("SELECT idempotency_records"):
            if ">=" in sql and "key_2" in params:
                lower = str(params["key_1"])
                upper = str(params["key_2"])
                return Result(
                    [
                        Row(stored)
                        for key, stored in self.idempotency.items()
                        if lower <= key < upper
                    ]
                )
            stored = self.idempotency.get(str(params.get("key_1")))
            return Result([] if stored is None else [Row(stored)])
        if sql.startswith("INSERT INTO domain_events"):
            self.events.append(
                {
                    "event_id": params["event_id"],
                    "aggregate_type": params["aggregate_type"],
                    "aggregate_id": params["aggregate_id"],
                    "aggregate_version": params["aggregate_version"],
                    "canonical_event": params["canonical_event"],
                }
            )
            return Result([Row({"event_id": params["event_id"]})])
        if sql.startswith("SELECT domain_events"):
            intent_id = str(params["aggregate_id_1"])
            return Result(
                [Row(event) for event in self.events if event["aggregate_id"] == intent_id]
            )
        if sql.startswith("INSERT INTO order_intents"):
            intent_id = str(params["intent_id"])
            key = str(params["idempotency_key"])
            if intent_id in self.intents or any(
                row["idempotency_key"] == key for row in self.intents.values()
            ):
                return Result([])
            self.intents[intent_id] = {
                "intent_id": intent_id,
                "idempotency_key": key,
                "canonical_intent": params["canonical_intent"],
            }
            return Result([Row({"intent_id": intent_id})])
        if sql.startswith("SELECT order_intents"):
            stored = self.intents.get(str(params.get("intent_id_1")))
            return Result([] if stored is None else [Row(stored)])
        if sql.startswith("INSERT INTO outbox_items"):
            intent_id = str(params["intent_id"])
            if intent_id in self.outbox:
                return Result([])
            self.outbox[intent_id] = {"intent_id": intent_id, "state": params["state"]}
            return Result([Row({"intent_id": intent_id})])
        if sql.startswith("SELECT outbox_items"):
            stored = self.outbox.get(str(params.get("intent_id_1")))
            return Result([] if stored is None else [Row(stored)])
        raise AssertionError(sql)


def _order(instruction_id: str = "direct_aapl_test_a"):
    return approved_test_order(
        limit_price=Decimal("10"),
        campaign_id="camp",
        account_id="acct",
        session_id="sess",
        instruction_id=instruction_id,
    )


def test_canonical_writer_recovery_absence_is_explicit() -> None:
    adapter = IntegratedPaperLedger()
    if _RECOVER is not None:
        pytest.skip("FINAL_WRITER_RECOVERY_PRESENT")
    with pytest.raises(GrantError) as caught:
        adapter.recover(object(), "i" + "a" * 20, "ab" * 32)
    assert caught.value.reason == "WRITER_RECOVERY_UNAVAILABLE"


@pytest.mark.skipif(_RECOVER is None, reason="FINAL_WRITER_RECOVERY_UNAVAILABLE")
def test_final_writer_separates_digest_and_recovers_per_intent_state() -> None:
    published = Published()
    writer = Connection(published)
    intent, identity, broker_id = identities(_order(), observed_at=_NOW)
    admission = record_paper_intent(writer, intent, event_id="event_admit_00001")
    writer.commit()
    reader = Connection(published)
    confirmed = confirm_paper_intent(reader, intent.intent_id, admission.digest)
    recovered = recover_committed_lifecycle(
        IntegratedPaperLedger(), reader, intent.intent_id, admission.digest
    )
    assert admission.digest != identity
    assert confirmed.digest == admission.digest
    assert recovered.intent_id == intent.intent_id
    assert recovered.digest == admission.digest
    assert recovered.client_order_id == intent.client_order_id
    assert recovered.attempt_state == "ADMITTED"
    assert recovered.authorizes_submission is False
    assert broker_id != intent.client_order_id


@pytest.mark.skipif(_RECOVER is None, reason="FINAL_WRITER_RECOVERY_UNAVAILABLE")
def test_final_writer_exclusive_claim_and_separate_submission_confirm() -> None:
    published = Published()
    writer = Connection(published)
    intent, _identity, _broker = identities(_order(), observed_at=_NOW)
    admission = record_paper_intent(writer, intent, event_id="event_admit_00002")
    writer.commit()
    claim_writer = Connection(published)
    claimed = claim_paper_attempt(
        claim_writer, intent.intent_id, event_id="event_claim_00002"
    )
    claim_writer.commit()
    claim_reader = Connection(published)
    recovered = recover_committed_lifecycle(
        IntegratedPaperLedger(), claim_reader, intent.intent_id, admission.digest
    )
    assert claimed.inserted is True
    assert recovered.attempt_state == "EXCLUSIVE"
    second = claim_paper_attempt(
        Connection(published), intent.intent_id, event_id="event_claim_00003"
    )
    assert second.inserted is False
    submit_writer = Connection(published)
    record_paper_submission(submit_writer, intent.intent_id, event_id="event_submit_0002")
    submit_writer.commit()
    submit_reader = Connection(published)
    submitted = recover_committed_lifecycle(
        IntegratedPaperLedger(), submit_reader, intent.intent_id, admission.digest
    )
    counts = paper_counters(
        submit_reader, intent.campaign_id, intent.session_id, intent.daily_risk_id
    )
    assert submitted.attempt_state == "SUBMISSION_NOTED"
    assert counts["submissions"] == 1


@pytest.mark.skipif(_RECOVER is None, reason="FINAL_WRITER_RECOVERY_UNAVAILABLE")
def test_final_writer_rejection_cancellation_and_monotonic_fills() -> None:
    published = Published()
    writer = Connection(published)
    intent, _identity, _broker = identities(_order(), observed_at=_NOW)
    admission = record_paper_intent(writer, intent, event_id="event_admit_00003")
    writer.commit()
    outcome_params = inspect.signature(record_paper_outcome).parameters
    reject_writer = Connection(published)
    kwargs: dict[str, object] = {}
    if "broker_order_id" in outcome_params:
        kwargs = {
            "broker_order_id": "broker-reject-1",
            "broker_status": "canceled",
            "observed_at": "2026-12-21T15:00:00Z",
        }
    record_paper_outcome(
        reject_writer,
        intent.intent_id,
        "REJECTED",
        event_id="event_reject_0003",
        **kwargs,  # type: ignore[arg-type]
    )
    reject_writer.commit()
    recovered = recover_committed_lifecycle(
        IntegratedPaperLedger(),
        Connection(published),
        intent.intent_id,
        admission.digest,
    )
    assert recovered.outcome == "REJECTED"
    assert recovered.broker_status == "canceled"
    assert recovered.broker_order_id == "broker-reject-1"

    fill_published = Published()
    fill_writer = Connection(fill_published)
    fill_intent, _fill_identity, _fill_broker = identities(
        _order("direct_aapl_test_fill"), observed_at=_NOW
    )
    fill_admission = record_paper_intent(
        fill_writer, fill_intent, event_id="event_admit_00004"
    )
    fill_writer.commit()
    first_fill = Connection(fill_published)
    record_paper_outcome(
        first_fill,
        fill_intent.intent_id,
        "FILL",
        event_id="event_fill_000004",
        fill_quantity=Decimal("0.5"),
        broker_order_id="broker-fill-1",
        broker_status="partially_filled",
        observed_at="2026-12-21T15:00:00Z",
    )
    first_fill.commit()
    second_fill = Connection(fill_published)
    record_paper_outcome(
        second_fill,
        fill_intent.intent_id,
        "FILL",
        event_id="event_fill_000005",
        fill_quantity=Decimal("1"),
        broker_order_id="broker-fill-1",
        broker_status="filled",
        observed_at="2026-12-21T15:01:00Z",
    )
    second_fill.commit()
    filled = recover_committed_lifecycle(
        IntegratedPaperLedger(),
        Connection(fill_published),
        fill_intent.intent_id,
        fill_admission.digest,
    )
    assert filled.fill_quantity == "1"
    with pytest.raises(LedgerConflict):
        record_paper_outcome(
            Connection(fill_published),
            fill_intent.intent_id,
            "FILL",
            event_id="event_fill_000006",
            fill_quantity=Decimal("0.25"),
            broker_order_id="broker-fill-1",
            broker_status="partially_filled",
            observed_at="2026-12-21T15:02:00Z",
        )


@pytest.mark.skipif(_RECOVER is None, reason="FINAL_WRITER_RECOVERY_UNAVAILABLE")
def test_final_writer_counters_are_not_campaign_wide_across_days() -> None:
    published = Published()
    first_writer = Connection(published)
    first, _identity, _broker = identities(_order(), observed_at=_NOW)
    record_paper_intent(first_writer, first, event_id="event_admit_00005")
    first_writer.commit()
    later, _later_identity, _later_broker = identities(
        _order("direct_aapl_test_day2"),
        observed_at=datetime(2026, 12, 22, 15, 0, tzinfo=UTC),
    )
    later_writer = Connection(published)
    record_paper_intent(later_writer, later, event_id="event_admit_00006")
    later_writer.commit()
    reader = Connection(published)
    day_one = paper_counters(
        reader, first.campaign_id, first.session_id, first.daily_risk_id
    )
    day_two = paper_counters(
        reader, later.campaign_id, later.session_id, later.daily_risk_id
    )
    assert first.daily_risk_id != later.daily_risk_id
    assert day_one["admissions"] == 1
    assert day_two["admissions"] == 1
    campaign_wide = day_one["admissions"] + day_two["admissions"]
    assert campaign_wide == 2
    assert day_one["admissions"] != campaign_wide


@pytest.mark.skipif(
    "campaign_ceiling" not in inspect.signature(record_paper_intent).parameters,
    reason="ATOMIC_CAMPAIGN_CEILING_BLOCKED",
)
def test_final_writer_campaign_ceiling_refuses_ninth_admission() -> None:
    from tests.unit.test_alpaca_paper_atomic_campaign_consumer import (
        test_writer_allows_three_then_three_then_two_and_refuses_ninth,
    )

    test_writer_allows_three_then_three_then_two_and_refuses_ninth()


@pytest.mark.skipif(_RECOVER is None, reason="FINAL_WRITER_RECOVERY_UNAVAILABLE")
def test_final_writer_daily_ceiling_does_not_enforce_campaign_eight() -> None:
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
                _order(f"direct_aapl_cap_{day.day}_{index}"),
                observed_at=day,
            )
            writer = Connection(published)
            record_paper_intent(
                writer,
                intent,
                event_id=f"event_cap_{admitted:04d}",
                admission_ceiling=3,
            )
            writer.commit()
            admitted += 1
            last = intent
    assert last is not None
    counts = paper_counters(
        Connection(published), last.campaign_id, last.session_id, last.daily_risk_id
    )
    assert admitted == 9
    assert counts["admissions"] == 3



@pytest.mark.skipif(_RECOVER is None, reason="FINAL_WRITER_RECOVERY_UNAVAILABLE")
def test_final_writer_lifecycle_stops_before_dispatch(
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

    from swingtrade.alpaca_paper_lifecycle import ObservationSet, SessionFacts

    with pytest.raises(GrantError) as blocked:
        run_lifecycle(
            _order(),
            SessionFacts(
                attested=True,
                windows_identity_ok=True,
                signed_campaign_ok=True,
                started_at=_NOW,
                runtime_role_certified=True,
            ),
            ObservationSet(
                account_id="acct",
                clock_open=True,
                asset_tradable=True,
                position=Decimal("0"),
                open_orders=0,
                day_count=0,
                campaign_count=0,
                observed_at=_NOW,
            ),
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
        writer, intent, event_id="event_compat_life_01", admission_ceiling=3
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
