"""Offline fixture PostgreSQL receipt-consumer tests. No database or mailbox."""

from __future__ import annotations

import json
import socket
import threading
from dataclasses import replace
from types import SimpleNamespace

import psycopg
import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import SQLAlchemyError

from swingtrade.fixture_postgres_receipt_consumer import (
    REAL_POSTGRESQL_EXECUTION,
    admit_fixture_receipt,
    evidence_after_authoritative_read,
    evidence_after_commit,
    evidence_after_conflicting_read,
    evidence_after_insert,
    evidence_after_lost_ack,
    evidence_after_missing_row,
    resubmission_permitted,
)
from swingtrade.group4_email.contract import (
    EMAIL_RETENTION_POLICY,
    PARSER_VERSION,
    SCHEMA_VERSION,
    CanonicalInstructionEnvelope,
    Disposition,
    FieldEvidence,
    MessageType,
    ParseOutcome,
    ParseProvenance,
    ReasonCode,
    TradeAmendmentInstruction,
)
from swingtrade.group4_email.normalize import content_digest
from swingtrade.instruction_receipt import (
    ReceiptEvidenceRejected,
    ReceiptKind,
    ReceiptStoreUnavailable,
)
from swingtrade.postgres_receipt_store import PostgresReceiptStore
from swingtrade.receipt_commit import CommitClassification, evaluate_receipt_commit

MESSAGE_ID = "<tday@example.invalid>"
DIGEST_A = content_digest(b"synthetic-receipt-a")
DIGEST_B = content_digest(b"synthetic-receipt-b")
COLUMNS = (
    "receipt_key",
    "content_digest",
    "disposition",
    "message_type",
    "reasons",
    "instruction_ids",
    "message_id",
    "provider_type",
    "parser_version",
    "schema_version",
    "retention_policy",
    "provider_message_ref",
    "source_timestamp",
)


class _StoredRow:
    def __init__(self, values: dict[str, object]) -> None:
        self._mapping = values


class _Result:
    def __init__(self, inserted_key: str | None, row: _StoredRow | None = None) -> None:
        self.inserted_key = inserted_key
        self._row = row

    def first(self) -> _StoredRow | None:
        if self.inserted_key is None:
            return None
        return _StoredRow({"receipt_key": self.inserted_key})

    def one(self) -> _StoredRow:
        if self._row is None:
            raise SQLAlchemyError("receipt row missing")
        return self._row


class FakeConnection:
    """Caller-owned in-process transaction. It does not open a socket."""

    def __init__(self) -> None:
        self.rows: dict[str, dict[str, object]] = {}
        self.inserts = 0
        self.selects = 0
        self.commits = 0
        self.rollbacks = 0
        self.closes = 0
        self._snapshot: dict[str, dict[str, object]] | None = None
        self._lock = threading.Lock()
        self.fail_with: BaseException | None = None
        self.closed = False

    def begin(self) -> None:
        self._snapshot = json.loads(json.dumps(self.rows))

    def rollback(self) -> None:
        self.rollbacks += 1
        self.rows = {} if self._snapshot is None else json.loads(json.dumps(self._snapshot))

    def commit(self) -> None:
        if self.closed:
            raise psycopg.OperationalError("connection closed")
        self.commits += 1

    def close(self) -> None:
        self.closes += 1
        self.closed = True

    def execute(self, statement: object) -> _Result:
        if self.closed:
            raise psycopg.OperationalError("connection closed")
        compiled = statement.compile(dialect=postgresql.dialect())  # type: ignore[attr-defined]
        if statement.is_insert:  # type: ignore[attr-defined]
            return self._insert(dict(compiled.params))
        if statement.is_select:  # type: ignore[attr-defined]
            self.selects += 1
            key = next(
                value
                for name, value in dict(compiled.params).items()
                if name.startswith("receipt_key") and type(value) is str
            )
            values = self.rows.get(key)
            return _Result(None, None if values is None else _StoredRow(dict(values)))
        raise AssertionError("unexpected SQL")

    def _insert(self, params: dict[str, object]) -> _Result:
        self.inserts += 1
        error = self.fail_with
        self.fail_with = None
        if error is not None:
            raise error
        values = {name: params[name] for name in COLUMNS}
        key = values["receipt_key"]
        assert type(key) is str
        with self._lock:
            if key in self.rows:
                return _Result(None)
            self.rows[key] = values
            return _Result(key)


def _instruction(digest: str) -> CanonicalInstructionEnvelope:
    return CanonicalInstructionEnvelope(
        instruction_id=f"v1:email_instruction:{digest}:0",
        message_type=MessageType.NEW_TRADE,
        payload=TradeAmendmentInstruction(
            evidence=(FieldEvidence("quantity", "EXAMPLE_QUANTITY_77"),)
        ),
        evidence=(FieldEvidence("body", "RAW_MIME_BODY_TOKEN"),),
    )


def _outcome(
    *,
    digest: str = DIGEST_A,
    message_id: str | None = MESSAGE_ID,
    disposition: Disposition = Disposition.ACCEPT,
    provider_type: str = "FIXTURE",
) -> ParseOutcome:
    instructions = (_instruction(digest),) if disposition is Disposition.ACCEPT else ()
    return ParseOutcome(
        disposition=disposition,
        message_type=MessageType.NEW_TRADE if instructions else MessageType.UNKNOWN,
        reasons=() if instructions else (ReasonCode.MISSING_SIZING.value,),
        instructions=instructions,
        evidence=(FieldEvidence("price", "PRICE_51.0000"),),
        content_digest=digest,
        message_id=message_id,
        provenance=ParseProvenance(
            retention_policy=EMAIL_RETENTION_POLICY,
            provider_type=provider_type,
            provider_message_ref=message_id,
            raw_sha256=digest,
            parser_version=PARSER_VERSION,
            schema_version=SCHEMA_VERSION,
            source_timestamp="2024-01-01T00:00:00Z",
        ),
    )


@pytest.fixture(autouse=True)
def _no_database_socket(monkeypatch: pytest.MonkeyPatch) -> None:
    def blocked(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("real database socket")

    monkeypatch.setattr(socket, "create_connection", blocked)


def test_valid_fixture_is_first_writer_without_commit() -> None:
    connection = FakeConnection()
    connection.begin()
    decision = admit_fixture_receipt(_outcome(), connection)
    evidence = evidence_after_insert(decision)

    assert decision.kind is ReceiptKind.NEW
    assert connection.inserts == 1
    assert connection.commits == 0
    assert connection.rollbacks == 0
    assert evidence.classification is CommitClassification.INSERTED
    assert resubmission_permitted(evidence) is False
    assert REAL_POSTGRESQL_EXECUTION == "NOT_RUN — AUTHORIZATION_REQUIRED"


def test_caller_commit_is_required_before_committed_label() -> None:
    connection = FakeConnection()
    connection.begin()
    decision = admit_fixture_receipt(_outcome(), connection)
    connection.commit()
    evidence = evidence_after_commit(decision)

    assert connection.commits == 1
    assert evidence.classification is CommitClassification.COMMITTED
    assert resubmission_permitted(evidence) is False


def test_same_content_replays_without_replacement() -> None:
    connection = FakeConnection()
    first = admit_fixture_receipt(_outcome(), connection)
    replay = admit_fixture_receipt(_outcome(), connection)

    assert first.kind is ReceiptKind.NEW
    assert replay.kind is ReceiptKind.REPLAY
    assert replay.receipt.content_digest == DIGEST_A
    assert len(connection.rows) == 1


def test_conflicting_content_keeps_the_original() -> None:
    connection = FakeConnection()
    admit_fixture_receipt(_outcome(), connection)
    conflict = admit_fixture_receipt(_outcome(digest=DIGEST_B), connection)

    assert conflict.kind is ReceiptKind.CONFLICT
    assert conflict.receipt.content_digest == DIGEST_A
    assert connection.rows[MESSAGE_ID]["content_digest"] == DIGEST_A


def test_rollback_discards_the_uncommitted_insert() -> None:
    connection = FakeConnection()
    connection.begin()
    admit_fixture_receipt(_outcome(), connection)
    connection.rollback()

    assert connection.rollbacks == 1
    assert connection.commits == 0
    assert connection.rows == {}


def test_lost_ack_prohibits_blind_resubmission() -> None:
    connection = FakeConnection()
    decision = admit_fixture_receipt(_outcome(), connection)
    evidence = evidence_after_lost_ack(decision)

    assert evidence.classification is CommitClassification.LOST_ACK
    assert resubmission_permitted(evidence) is False


def test_authoritative_read_after_lost_ack_is_not_a_new_insert() -> None:
    connection = FakeConnection()
    decision = admit_fixture_receipt(_outcome(), connection)
    selects_before = connection.selects
    evidence = evidence_after_authoritative_read(decision)

    assert evidence.classification is CommitClassification.AUTHORITATIVE_READ
    assert resubmission_permitted(evidence) is False
    assert connection.inserts == 1
    assert connection.selects == selects_before
    assert REAL_POSTGRESQL_EXECUTION.startswith("NOT_RUN")


def test_matching_read_does_not_permit_a_second_writer() -> None:
    first = FakeConnection()
    decision = admit_fixture_receipt(_outcome(), first)
    evidence = evidence_after_authoritative_read(decision)
    second = FakeConnection()

    assert resubmission_permitted(evidence) is False
    if resubmission_permitted(evidence):
        admit_fixture_receipt(_outcome(), second)
    assert second.inserts == 0
    assert second.rows == {}
    assert first.inserts == 1


def test_missing_row_after_lost_ack_permits_one_new_insert() -> None:
    connection = FakeConnection()
    decision = admit_fixture_receipt(_outcome(), connection)
    connection.rollback()
    evidence = evidence_after_missing_row(decision)

    assert evidence.classification is CommitClassification.MISSING_ROW
    assert resubmission_permitted(evidence) is True
    retry = admit_fixture_receipt(_outcome(), connection)
    assert retry.kind is ReceiptKind.NEW
    assert connection.inserts == 2


def test_conflicting_read_does_not_permit_resubmission() -> None:
    connection = FakeConnection()
    decision = admit_fixture_receipt(_outcome(), connection)
    evidence = evidence_after_conflicting_read(decision, DIGEST_B)

    assert evidence.classification is CommitClassification.CONFLICT
    assert evidence.content_digest == DIGEST_A
    assert resubmission_permitted(evidence) is False
    assert connection.inserts == 1


def test_same_receipt_replay_does_not_permit_another_insert() -> None:
    connection = FakeConnection()
    first = admit_fixture_receipt(_outcome(), connection)
    replay = admit_fixture_receipt(_outcome(), connection)
    evidence = evaluate_receipt_commit(
        [
            {
                "event": "insert_ok",
                "receipt_key": first.receipt.receipt_key,
                "content_digest": first.receipt.content_digest,
            },
            {
                "event": "insert_ok",
                "receipt_key": replay.receipt.receipt_key,
                "content_digest": replay.receipt.content_digest,
            },
        ]
    )

    assert replay.kind is ReceiptKind.REPLAY
    assert evidence.classification is CommitClassification.REPLAY
    assert resubmission_permitted(evidence) is False
    assert len(connection.rows) == 1


@pytest.mark.parametrize(
    ("event", "classification"),
    [
        ("unavailable", CommitClassification.UNAVAILABLE),
        ("timeout", CommitClassification.TIMEOUT),
        ("serialization_uncertain", CommitClassification.SERIALIZATION_UNCERTAIN),
        ("read_only", CommitClassification.READ_ONLY),
    ],
)
def test_unresolved_storage_outcomes_do_not_permit_resubmission(
    event: str, classification: CommitClassification
) -> None:
    evidence = evaluate_receipt_commit([{"event": event}])

    assert evidence.classification is classification
    assert resubmission_permitted(evidence) is False


def test_empty_returning_does_not_permit_resubmission() -> None:
    connection = FakeConnection()
    decision = admit_fixture_receipt(_outcome(), connection)
    evidence = evaluate_receipt_commit(
        [
            {
                "event": "insert_returning_empty",
                "receipt_key": decision.receipt.receipt_key,
                "content_digest": decision.receipt.content_digest,
            }
        ]
    )

    assert evidence.classification is CommitClassification.EMPTY_RETURNING
    assert resubmission_permitted(evidence) is False


def test_postgres_receipt_store_has_no_public_authoritative_read() -> None:
    public = {name for name in dir(PostgresReceiptStore) if not name.startswith("_")}

    assert "compare_and_insert" in public
    assert public.isdisjoint({"get", "read", "fetch", "select", "load", "authoritative_read"})


def test_rejected_evidence_does_not_permit_resubmission() -> None:
    assert resubmission_permitted(object()) is False  # type: ignore[arg-type]


def test_unavailable_connection_fails_closed_without_sql() -> None:
    connection = SimpleNamespace()

    with pytest.raises(ReceiptStoreUnavailable):
        admit_fixture_receipt(_outcome(), connection)


def test_rejected_provenance_does_not_execute_sql() -> None:
    connection = FakeConnection()
    bogus = replace(_outcome(), provenance=replace(_outcome().provenance, provider_type="MAILBOX"))

    with pytest.raises(ReceiptEvidenceRejected):
        admit_fixture_receipt(bogus, connection)
    assert connection.inserts == 0
    assert connection.selects == 0


def test_closed_connection_is_unavailable() -> None:
    connection = FakeConnection()
    connection.close()

    with pytest.raises(ReceiptStoreUnavailable):
        admit_fixture_receipt(_outcome(), connection)
    assert connection.closes == 1


def test_storage_error_does_not_create_an_order_intent() -> None:
    connection = FakeConnection()
    connection.fail_with = psycopg.OperationalError("disk full")

    with pytest.raises(ReceiptStoreUnavailable):
        admit_fixture_receipt(_outcome(), connection)
    assert "order_intent" not in dir(connection)
