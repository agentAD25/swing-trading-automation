"""Pure outbox recovery model. Not a durable table and not a broker action.

Today's ``outbox_items`` row is ``intent_id``, ``idempotency_key``, and
``state``. It cannot store a client-order identity, a claim token, or a
checked recovery state. This module validates those transitions in memory.
``PERSISTENCE`` stays ``NOT_DURABLE``. A successful insert is neither a
committed transaction nor a broker acknowledgement.

``SUBMISSION_UNKNOWN`` and ``SUBMISSION_ATTEMPTED`` classify as
reconcile-before-any-send. No transition from an unknown outcome returns to
an unclaimed or claimed state. ``may_resubmit`` is always false.

A future revision may add the columns in ``REQUIRED_SCHEMA_DELTA``. That
revision is not written here. It would still need
``LANE1_POSTGRES_STANDING_RECEIPT_CLUSTER_AUTHORIZED`` and its own execution
decision. Revision ``0004`` is outside this model.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from swingtrade.execution_ledger_identity import ClientOrderIdentity

PERSISTENCE = "NOT_DURABLE"
REAL_POSTGRESQL_EXECUTION = "NOT_RUN"
CURRENT_OUTBOX_COLUMNS = ("intent_id", "idempotency_key", "state")
REQUIRED_SCHEMA_DELTA = (
    "client_order_identity",
    "environment",
    "account_namespace",
    "claim_token",
    "recovery_state_check",
)


class RecoveryState(StrEnum):
    DRY_RUN_ADMITTED = "DRY_RUN_ADMITTED"
    ELIGIBLE_UNCLAIMED = "ELIGIBLE_UNCLAIMED"
    CLAIMED = "CLAIMED"
    SUBMISSION_ATTEMPTED = "SUBMISSION_ATTEMPTED"
    SUBMISSION_UNKNOWN = "SUBMISSION_UNKNOWN"
    BROKER_ACKNOWLEDGED = "BROKER_ACKNOWLEDGED"
    REJECTED = "REJECTED"
    TERMINALLY_RECONCILED = "TERMINALLY_RECONCILED"


class RestartClass(StrEnum):
    LOCAL_REPLAY = "LOCAL_REPLAY"
    NOT_SENT = "NOT_SENT"
    RESERVED_NOT_SENT = "RESERVED_NOT_SENT"
    RECONCILE_BEFORE_ANY_SEND = "RECONCILE_BEFORE_ANY_SEND"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    TERMINAL = "TERMINAL"


class InvalidRecoveryTransition(RuntimeError):
    """The proposed recovery edge is not in the offline model."""

    def __init__(self) -> None:
        super().__init__("INVALID_RECOVERY_TRANSITION")


class DuplicateClaim(RuntimeError):
    """A second claim token must not replace the first."""

    def __init__(self) -> None:
        super().__init__("DUPLICATE_CLAIM")


class OutboxIdentityDisagreement(RuntimeError):
    """The outbox key and the client-order identity do not name one intent."""

    def __init__(self) -> None:
        super().__init__("OUTBOX_IDENTITY_DISAGREEMENT")


@dataclass(frozen=True)
class RestartClassification:
    kind: RestartClass
    may_resubmit: bool = False

    def __post_init__(self) -> None:
        if self.may_resubmit is not False:
            raise InvalidRecoveryTransition()


_ALLOWED: dict[RecoveryState, frozenset[RecoveryState]] = {
    RecoveryState.DRY_RUN_ADMITTED: frozenset({RecoveryState.ELIGIBLE_UNCLAIMED}),
    RecoveryState.ELIGIBLE_UNCLAIMED: frozenset({RecoveryState.CLAIMED}),
    RecoveryState.CLAIMED: frozenset({RecoveryState.SUBMISSION_ATTEMPTED}),
    RecoveryState.SUBMISSION_ATTEMPTED: frozenset(
        {
            RecoveryState.SUBMISSION_UNKNOWN,
            RecoveryState.BROKER_ACKNOWLEDGED,
            RecoveryState.REJECTED,
        }
    ),
    RecoveryState.SUBMISSION_UNKNOWN: frozenset(
        {RecoveryState.BROKER_ACKNOWLEDGED, RecoveryState.REJECTED}
    ),
    RecoveryState.BROKER_ACKNOWLEDGED: frozenset({RecoveryState.TERMINALLY_RECONCILED}),
    RecoveryState.REJECTED: frozenset({RecoveryState.TERMINALLY_RECONCILED}),
    RecoveryState.TERMINALLY_RECONCILED: frozenset(),
}

_RESTART: dict[RecoveryState, RestartClass] = {
    RecoveryState.DRY_RUN_ADMITTED: RestartClass.LOCAL_REPLAY,
    RecoveryState.ELIGIBLE_UNCLAIMED: RestartClass.NOT_SENT,
    RecoveryState.CLAIMED: RestartClass.RESERVED_NOT_SENT,
    RecoveryState.SUBMISSION_ATTEMPTED: RestartClass.RECONCILE_BEFORE_ANY_SEND,
    RecoveryState.SUBMISSION_UNKNOWN: RestartClass.RECONCILE_BEFORE_ANY_SEND,
    RecoveryState.BROKER_ACKNOWLEDGED: RestartClass.ACKNOWLEDGED,
    RecoveryState.REJECTED: RestartClass.TERMINAL,
    RecoveryState.TERMINALLY_RECONCILED: RestartClass.TERMINAL,
}


def transition(current: RecoveryState, proposed: RecoveryState) -> RecoveryState:
    """Accept one legal edge. Unknown outcomes cannot become unclaimed."""

    if type(current) is not RecoveryState or type(proposed) is not RecoveryState:
        raise InvalidRecoveryTransition()
    if proposed not in _ALLOWED[current]:
        raise InvalidRecoveryTransition()
    return proposed


def classify_restart(state: RecoveryState) -> RestartClassification:
    """Say what a restart must resolve. The result never permits resubmission."""

    if type(state) is not RecoveryState:
        raise InvalidRecoveryTransition()
    return RestartClassification(_RESTART[state], False)


def classify_write(*, inserted: bool, committed: bool, broker_acknowledged: bool) -> str:
    """Separate an insert, a commit, and a broker acknowledgement."""

    if (
        type(inserted) is not bool
        or type(committed) is not bool
        or type(broker_acknowledged) is not bool
    ):
        raise InvalidRecoveryTransition()
    if broker_acknowledged and not committed:
        raise InvalidRecoveryTransition()
    if inserted and not committed:
        return "UNCOMMITTED_NOT_DURABLE"
    if committed and not broker_acknowledged:
        return "DURABLE_NOT_ACKNOWLEDGED"
    if committed and broker_acknowledged:
        return "ACKNOWLEDGED_STILL_NOT_PERMISSION"
    if not inserted and not committed:
        return "ABSENT"
    raise InvalidRecoveryTransition()


def require_outbox_agreement(
    *,
    intent_dispatch_key: str,
    outbox_idempotency_key: str,
    identity: ClientOrderIdentity,
) -> None:
    """Fail closed when the stored key and the identity diverge."""

    if (
        type(intent_dispatch_key) is not str
        or type(outbox_idempotency_key) is not str
        or type(identity) is not ClientOrderIdentity
        or intent_dispatch_key == ""
        or intent_dispatch_key != outbox_idempotency_key
        or identity.dispatch_key != intent_dispatch_key
    ):
        raise OutboxIdentityDisagreement()


@dataclass
class _MemoryRow:
    intent_id: str
    dispatch_key: str
    identity: str
    state: RecoveryState
    claim_token: str | None


class SyntheticRecoveryLedger:
    """In-memory stand-in. It is not PostgreSQL and it submits nothing."""

    def __init__(self) -> None:
        self._rows: dict[str, _MemoryRow] = {}

    def record_admission(
        self,
        intent_id: str,
        identity: ClientOrderIdentity,
    ) -> RecoveryState:
        if type(intent_id) is not str or intent_id == "":
            raise OutboxIdentityDisagreement()
        if intent_id in self._rows:
            row = self._rows[intent_id]
            if row.dispatch_key != identity.dispatch_key or row.identity != identity.value:
                raise OutboxIdentityDisagreement()
            return row.state
        self._rows[intent_id] = _MemoryRow(
            intent_id,
            identity.dispatch_key,
            identity.value,
            RecoveryState.DRY_RUN_ADMITTED,
            None,
        )
        return RecoveryState.DRY_RUN_ADMITTED

    def advance(self, intent_id: str, proposed: RecoveryState) -> RecoveryState:
        row = self._row(intent_id)
        row.state = transition(row.state, proposed)
        return row.state

    def claim(self, intent_id: str, claim_token: str) -> RecoveryState:
        if (
            type(claim_token) is not str
            or claim_token == ""
            or any(character.isspace() or ord(character) < 32 for character in claim_token)
        ):
            raise InvalidRecoveryTransition()
        row = self._row(intent_id)
        if row.state is RecoveryState.CLAIMED and row.claim_token == claim_token:
            return row.state
        if row.claim_token is not None:
            raise DuplicateClaim()
        if row.state is not RecoveryState.ELIGIBLE_UNCLAIMED:
            raise InvalidRecoveryTransition()
        row.claim_token = claim_token
        row.state = transition(row.state, RecoveryState.CLAIMED)
        return row.state

    def lose_acknowledgement(self, intent_id: str) -> RestartClassification:
        """Move an attempt to unknown. Keep the identity and do not resubmit."""

        row = self._row(intent_id)
        if row.state is not RecoveryState.SUBMISSION_ATTEMPTED:
            raise InvalidRecoveryTransition()
        row.state = transition(row.state, RecoveryState.SUBMISSION_UNKNOWN)
        return classify_restart(row.state)

    def identity_of(self, intent_id: str) -> str:
        return self._row(intent_id).identity

    def _row(self, intent_id: str) -> _MemoryRow:
        row = self._rows.get(intent_id)
        if row is None:
            raise InvalidRecoveryTransition()
        return row
