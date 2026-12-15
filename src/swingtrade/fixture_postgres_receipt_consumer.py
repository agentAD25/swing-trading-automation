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
# Another insert is allowed only after a later missing-row observation.
# Matching reads, conflicts, commits, replays, and unresolved outcomes stay closed.
_RESUBMIT = frozenset({CommitClassification.MISSING_ROW})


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
    """Fold a later matching identity after a lost acknowledgment.

    This injects a synthetic matching ``authoritative_read`` event. It does not
    query PostgreSQL and is not fresh-connection proof.
    ``PostgresReceiptStore`` still has no public read method; that read remains
    a separate Lane 1 contract. A matching stored receipt terminates
    reconciliation. It does not authorize another insert.
    """

    return evaluate_receipt_commit(
        [
            _identity("insert_ok", decision),
            _identity("lost_ack", decision),
            _identity("authoritative_read", decision),
        ]
    )


def evidence_after_missing_row(decision: ReceiptDecision) -> CommitEvidence:
    """Fold a later missing-row observation after a lost acknowledgment.

    This is synthetic. It does not query PostgreSQL.
    """

    return evaluate_receipt_commit(
        [
            _identity("insert_ok", decision),
            _identity("lost_ack", decision),
            _identity("missing_row", decision),
        ]
    )


def evidence_after_conflicting_read(
    decision: ReceiptDecision, observed_digest: str
) -> CommitEvidence:
    """Fold a later conflicting digest after a lost acknowledgment.

    This is synthetic. It does not query PostgreSQL. A conflict stays closed.
    """

    return evaluate_receipt_commit(
        [
            _identity("insert_ok", decision),
            _identity("lost_ack", decision),
            {
                "event": "authoritative_read",
                "receipt_key": decision.receipt.receipt_key,
                "content_digest": observed_digest,
            },
        ]
    )


def resubmission_permitted(evidence: CommitEvidence) -> bool:
    """Return whether another insert attempt is allowed.

    Matching authoritative reads, caller-confirmed commits, replays, and
    conflicts mean the receipt already exists and must not be inserted again.
    Lost acknowledgment, uncommitted insert, empty returning, timeout,
    serialization uncertainty, read-only, and unavailable stay closed. Only a
    later missing-row observation permits a new insert.
    ``PostgresReceiptStore`` has no public read; callers must not treat these
    synthetic folds as PostgreSQL durability.
    """

    if type(evidence) is not CommitEvidence:
        return False
    return evidence.classification in _RESUBMIT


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
