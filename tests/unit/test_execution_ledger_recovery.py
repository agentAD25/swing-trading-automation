"""Synthetic recovery tests. They are not PostgreSQL durability evidence."""

from __future__ import annotations

import pytest

from swingtrade.execution_ledger_identity import client_order_identity
from swingtrade.execution_ledger_recovery import (
    CURRENT_OUTBOX_COLUMNS,
    PERSISTENCE,
    REAL_POSTGRESQL_EXECUTION,
    REQUIRED_SCHEMA_DELTA,
    DuplicateClaim,
    InvalidRecoveryTransition,
    OutboxIdentityDisagreement,
    RecoveryState,
    RestartClass,
    SyntheticRecoveryLedger,
    classify_restart,
    classify_write,
    require_outbox_agreement,
    transition,
)
from swingtrade.persistence import OutboxRow
from tests.unit.test_execution_ledger_identity import make_intent

INTENT = "int_1"


def identity(account: str = "acct_a"):
    return client_order_identity(
        make_intent(),
        environment="local",
        account_namespace=account,
    )


def claimed_ledger() -> SyntheticRecoveryLedger:
    ledger = SyntheticRecoveryLedger()
    ledger.record_admission(INTENT, identity())
    ledger.advance(INTENT, RecoveryState.ELIGIBLE_UNCLAIMED)
    ledger.claim(INTENT, "claim_a")
    return ledger


def test_invalid_edges_and_duplicate_claims_do_not_replace_state() -> None:
    ledger = claimed_ledger()
    assert ledger.claim(INTENT, "claim_a") is RecoveryState.CLAIMED
    with pytest.raises(DuplicateClaim):
        ledger.claim(INTENT, "claim_b")
    assert ledger.identity_of(INTENT) == identity().value
    blocked = (
        (RecoveryState.SUBMISSION_UNKNOWN, RecoveryState.ELIGIBLE_UNCLAIMED),
        (RecoveryState.SUBMISSION_UNKNOWN, RecoveryState.CLAIMED),
        (RecoveryState.SUBMISSION_UNKNOWN, RecoveryState.SUBMISSION_ATTEMPTED),
        (RecoveryState.SUBMISSION_ATTEMPTED, RecoveryState.ELIGIBLE_UNCLAIMED),
        (RecoveryState.TERMINALLY_RECONCILED, RecoveryState.DRY_RUN_ADMITTED),
        (RecoveryState.REJECTED, RecoveryState.BROKER_ACKNOWLEDGED),
        (RecoveryState.DRY_RUN_ADMITTED, RecoveryState.SUBMISSION_ATTEMPTED),
    )
    for current, proposed in blocked:
        with pytest.raises(InvalidRecoveryTransition):
            transition(current, proposed)
    with pytest.raises(InvalidRecoveryTransition):
        SyntheticRecoveryLedger().claim(INTENT, "claim_a")


def test_unknown_submission_keeps_identity_and_forbids_resubmission() -> None:
    ledger = claimed_ledger()
    original = ledger.identity_of(INTENT)
    ledger.advance(INTENT, RecoveryState.SUBMISSION_ATTEMPTED)
    lost = ledger.lose_acknowledgement(INTENT)
    assert lost.kind is RestartClass.RECONCILE_BEFORE_ANY_SEND
    assert lost.may_resubmit is False
    assert ledger.identity_of(INTENT) == original
    with pytest.raises(InvalidRecoveryTransition):
        ledger.advance(INTENT, RecoveryState.ELIGIBLE_UNCLAIMED)
    assert classify_write(inserted=True, committed=False, broker_acknowledged=False) == (
        "UNCOMMITTED_NOT_DURABLE"
    )
    assert classify_write(inserted=True, committed=True, broker_acknowledged=False) == (
        "DURABLE_NOT_ACKNOWLEDGED"
    )
    with pytest.raises(InvalidRecoveryTransition):
        classify_write(inserted=True, committed=False, broker_acknowledged=True)


@pytest.mark.parametrize("state", list(RecoveryState))
def test_restart_classification_never_authorizes_a_send(state: RecoveryState) -> None:
    classification = classify_restart(state)
    assert classification.may_resubmit is False
    assert classification.kind in RestartClass
    with pytest.raises(InvalidRecoveryTransition):
        type(classification)(classification.kind, True)


def test_outbox_disagreement_and_schema_gap_submit_nothing() -> None:
    current = identity()
    require_outbox_agreement(
        intent_dispatch_key=current.dispatch_key,
        outbox_idempotency_key=current.dispatch_key,
        identity=current,
    )
    other = identity(account="acct_b")
    with pytest.raises(OutboxIdentityDisagreement):
        require_outbox_agreement(
            intent_dispatch_key=current.dispatch_key,
            outbox_idempotency_key="v1:dispatch:int_1:not-the-stored-key",
            identity=current,
        )
    ledger = SyntheticRecoveryLedger()
    ledger.record_admission(INTENT, current)
    with pytest.raises(OutboxIdentityDisagreement):
        ledger.record_admission(INTENT, other)
    assert ledger.identity_of(INTENT) == current.value
    assert PERSISTENCE == "NOT_DURABLE"
    assert REAL_POSTGRESQL_EXECUTION == "NOT_RUN"
    assert tuple(OutboxRow.__table__.columns.keys()) == CURRENT_OUTBOX_COLUMNS
    assert all(name not in OutboxRow.__table__.columns for name in REQUIRED_SCHEMA_DELTA)
