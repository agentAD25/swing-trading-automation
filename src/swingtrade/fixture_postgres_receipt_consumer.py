"""Offline fixture-backed PostgreSQL receipt consumer.

The caller owns the connection and its transaction. This module does not open a
socket, begin, commit, roll back, retry, or close that connection. An
``INSERTED`` label is not a durable commit. Fresh-connection PostgreSQL proof
is ``NOT_RUN`` until a separate Operator grant.

``admit_instruction_receipt`` still rejects non-fixture provenance. This is not
a mailbox-to-database bridge and not an order path.
"""

from __future__ import annotations

from swingtrade.group4_email.contract import ParseOutcome
from swingtrade.instruction_receipt import (
    ReceiptDecision,
    ReceiptKind,
    admit_instruction_receipt,
)
from swingtrade.postgres_receipt_store import PostgresReceiptStore
from swingtrade.receipt_commit import CommitClassification, CommitEvidence, evaluate_receipt_commit

REAL_POSTGRESQL_EXECUTION = "NOT_RUN — AUTHORIZATION_REQUIRED"
_UNCONFIRMED = frozenset(
    {
        CommitClassification.LOST_ACK,
        CommitClassification.TIMEOUT,
        CommitClassification.SERIALIZATION_UNCERTAIN,
        CommitClassification.UNAVAILABLE,
        CommitClassification.EMPTY_RETURNING,
        CommitClassification.INSERTED,
    }
)


def admit_fixture_receipt(outcome: ParseOutcome, connection: object) -> ReceiptDecision:
    """Project and compare-and-insert inside the caller's open transaction.

    Returning ``NEW`` means the statement inserted inside that still-open
    transaction. It is not commit confirmation and it is not durability.
    """

    return admit_instruction_receipt(outcome, PostgresReceiptStore(connection))


def evidence_after_insert(decision: ReceiptDecision) -> CommitEvidence:
    """Record a local insert observation. This is not ``COMMITTED``."""

    return evaluate_receipt_commit([_identity("insert_ok", decision)])


def evidence_after_commit(decision: ReceiptDecision) -> CommitEvidence:
    """Record caller-confirmed commit. This is not a fresh-connection reread."""

    return evaluate_receipt_commit(
        [_identity("insert_ok", decision), _identity("commit_confirmed", decision)]
    )


def evidence_after_lost_ack(decision: ReceiptDecision) -> CommitEvidence:
    """Record lost commit acknowledgment. Blind resubmission stays prohibited."""

    return evaluate_receipt_commit(
        [_identity("insert_ok", decision), _identity("lost_ack", decision)]
    )


def evidence_after_authoritative_read(decision: ReceiptDecision) -> CommitEvidence:
    """Fold a later read of the stored identity after a lost acknowledgment."""

    return evaluate_receipt_commit(
        [
            _identity("insert_ok", decision),
            _identity("lost_ack", decision),
            _identity("authoritative_read", decision),
        ]
    )


def resubmission_permitted(evidence: CommitEvidence) -> bool:
    """Return whether another insert attempt is allowed.

    Uncertain commit, lost acknowledgment, and insert-without-commit stay
    closed until an authoritative read exists. ``PostgresReceiptStore`` has no
    public read method; that read is a separate Lane 1 contract.
    """

    if type(evidence) is not CommitEvidence:
        return False
    return evidence.classification not in _UNCONFIRMED


def _identity(kind: str, decision: ReceiptDecision) -> dict[str, str]:
    receipt = decision.receipt
    event = {
        "event": kind,
        "receipt_key": receipt.receipt_key,
        "content_digest": receipt.content_digest,
    }
    if decision.kind is ReceiptKind.REPLAY:
        event["detail"] = "replay"
    return event
