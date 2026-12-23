"""Lane 4-compatible approval persistence port and in-memory test double.

The in-memory store is not PostgreSQL and is not durable. It exists so
idempotency, crash, and concurrency cases can be proven offline.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field, replace
from typing import Protocol

from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.lifecycle import transition
from swingtrade.lane3a.types import ApprovalState, SendOutcome


@dataclass(frozen=True)
class ApprovalRecord:
    idea_id: str
    request_id: str
    completion_revision: int
    source_content_digest: str
    state: ApprovalState
    send_outcome: str
    outgoing_message_id: str
    reply_id: str
    decision: str
    expires_at: int
    nonce: str
    token: str
    campaign_id: str
    handoff_published: bool
    revoked: bool
    audit: tuple[str, ...]


@dataclass(frozen=True)
class LogicalEvent:
    aggregate_type: str
    aggregate_id: str
    version: int
    kind: str


class ApprovalStore(Protocol):
    def put_new(self, record: ApprovalRecord) -> ApprovalRecord: ...

    def get(self, request_id: str) -> ApprovalRecord | None: ...

    def compare_and_set(
        self, request_id: str, expected: ApprovalState, updated: ApprovalRecord
    ) -> ApprovalRecord: ...

    def record_event(self, event: LogicalEvent) -> None: ...

    def events(self) -> tuple[LogicalEvent, ...]: ...


@dataclass
class InMemoryApprovalStore:
    """Process-local test double. Crash injection leaves UNKNOWN outcomes."""

    records: dict[str, ApprovalRecord] = field(default_factory=dict)
    idea_index: dict[str, str] = field(default_factory=dict)
    reply_index: dict[str, str] = field(default_factory=dict)
    idempotency: dict[str, str] = field(default_factory=dict)
    _events: list[LogicalEvent] = field(default_factory=list)
    _lock: threading.RLock = field(default_factory=threading.RLock)
    crash_before_commit: bool = False
    crash_after_approval: bool = False
    partial_commit: bool = False
    durable: bool = False

    def put_new(self, record: ApprovalRecord) -> ApprovalRecord:
        with self._lock:
            if self.crash_before_commit:
                raise TradeCompletionRejected("PERSISTENCE_CRASH_BEFORE_COMMIT")
            existing = self.records.get(record.request_id)
            if existing is not None:
                if existing.source_content_digest != record.source_content_digest:
                    raise TradeCompletionRejected("IDEA_DIGEST_CONFLICT")
                return existing
            prior_id = self.idea_index.get(record.idea_id)
            if prior_id is not None:
                prior = self.records[prior_id]
                if prior.source_content_digest != record.source_content_digest:
                    raise TradeCompletionRejected("IDEA_DIGEST_CONFLICT")
                if prior.state not in {
                    ApprovalState.CANCELLED,
                    ApprovalState.EXPIRED,
                    ApprovalState.REVOKED,
                }:
                    raise TradeCompletionRejected("IDEA_ALREADY_OPEN")
            self.records[record.request_id] = record
            self.idea_index[record.idea_id] = record.request_id
            self._append("trade_idea", record.idea_id, "IDEA_DETECTED")
            return record

    def get(self, request_id: str) -> ApprovalRecord | None:
        with self._lock:
            return self.records.get(request_id)

    def compare_and_set(
        self, request_id: str, expected: ApprovalState, updated: ApprovalRecord
    ) -> ApprovalRecord:
        with self._lock:
            if self.crash_before_commit:
                raise TradeCompletionRejected("PERSISTENCE_CRASH_BEFORE_COMMIT")
            current = self.records.get(request_id)
            if current is None:
                raise TradeCompletionRejected("REQUEST_ABSENT")
            if current.state is not expected:
                raise TradeCompletionRejected("CONCURRENT_STATE_CONFLICT")
            transition(
                current.state, updated.state, reason=updated.audit[-1] if updated.audit else ""
            )
            if self.partial_commit:
                raise TradeCompletionRejected("PARTIAL_PERSISTENCE_FAILURE")
            if current.decision == "APPROVE" and updated.decision not in {"", "APPROVE"}:
                raise TradeCompletionRejected("ACCEPTED_APPROVAL_IMMUTABLE")
            if (
                current.decision == "APPROVE"
                and updated.source_content_digest != current.source_content_digest
            ):
                raise TradeCompletionRejected("CHANGED_SOURCE_DIGEST")
            self.records[request_id] = updated
            self._append("approval_request", request_id, updated.state.value)
            if self.crash_after_approval and updated.state is ApprovalState.APPROVED:
                raise TradeCompletionRejected("CRASH_AFTER_APPROVAL")
            return updated

    def remember_reply(self, reply_id: str, request_id: str) -> str:
        with self._lock:
            existing = self.reply_index.get(reply_id)
            if existing is not None:
                if existing != request_id:
                    raise TradeCompletionRejected("REPLY_ID_CONFLICT")
                return "REPLAY"
            self.reply_index[reply_id] = request_id
            return "NEW"

    def remember_idempotency(self, key: str, digest: str) -> str:
        with self._lock:
            existing = self.idempotency.get(key)
            if existing is None:
                self.idempotency[key] = digest
                return "NEW"
            if existing != digest:
                raise TradeCompletionRejected("IDEMPOTENCY_CONFLICT")
            return "REPLAY"

    def record_event(self, event: LogicalEvent) -> None:
        with self._lock:
            self._events.append(event)

    def events(self) -> tuple[LogicalEvent, ...]:
        with self._lock:
            return tuple(self._events)

    def snapshot(self) -> dict[str, object]:
        """Copy process-local state for restart simulation. Not PostgreSQL."""

        with self._lock:
            return {
                "records": dict(self.records),
                "idea_index": dict(self.idea_index),
                "reply_index": dict(self.reply_index),
                "idempotency": dict(self.idempotency),
                "events": list(self._events),
            }

    def restore(self, snapshot: dict[str, object]) -> None:
        """Reload a prior snapshot. This remains a non-durable test double."""

        with self._lock:
            records = snapshot["records"]
            idea_index = snapshot["idea_index"]
            reply_index = snapshot["reply_index"]
            idempotency = snapshot["idempotency"]
            events = snapshot["events"]
            if not isinstance(records, dict) or not isinstance(idea_index, dict):
                raise TradeCompletionRejected("SNAPSHOT_INVALID")
            if not isinstance(reply_index, dict) or not isinstance(idempotency, dict):
                raise TradeCompletionRejected("SNAPSHOT_INVALID")
            if not isinstance(events, list):
                raise TradeCompletionRejected("SNAPSHOT_INVALID")
            self.records = dict(records)
            self.idea_index = dict(idea_index)
            self.reply_index = dict(reply_index)
            self.idempotency = dict(idempotency)
            self._events = list(events)

    def mark_send(
        self, request_id: str, outcome: SendOutcome, outgoing_message_id: str
    ) -> ApprovalRecord:
        current = self.get(request_id)
        if current is None:
            raise TradeCompletionRejected("REQUEST_ABSENT")
        if current.send_outcome == SendOutcome.SENT.value:
            return current
        if current.state is ApprovalState.APPROVAL_REQUEST_PREPARED:
            pending = replace(
                current,
                state=ApprovalState.APPROVAL_SEND_PENDING,
                outgoing_message_id=outgoing_message_id,
                audit=(*current.audit, "APPROVAL_SEND_PENDING"),
            )
            current = self.compare_and_set(
                request_id, ApprovalState.APPROVAL_REQUEST_PREPARED, pending
            )
        if outcome is SendOutcome.UNKNOWN:
            unknown = replace(
                current,
                state=ApprovalState.SEND_UNKNOWN,
                send_outcome=SendOutcome.UNKNOWN.value,
                audit=(*current.audit, "SEND_UNKNOWN"),
            )
            return self.compare_and_set(request_id, current.state, unknown)
        if outcome is SendOutcome.FAILED:
            raise TradeCompletionRejected("SEND_FAILED")
        sent = replace(
            current,
            state=ApprovalState.APPROVAL_SENT,
            send_outcome=SendOutcome.SENT.value,
            outgoing_message_id=outgoing_message_id,
            audit=(*current.audit, "APPROVAL_SENT"),
        )
        sent = self.compare_and_set(request_id, current.state, sent)
        awaiting = replace(
            sent,
            state=ApprovalState.AWAITING_OPERATOR_REPLY,
            audit=(*sent.audit, "AWAITING_OPERATOR_REPLY"),
        )
        return self.compare_and_set(request_id, ApprovalState.APPROVAL_SENT, awaiting)

    def _append(self, aggregate_type: str, aggregate_id: str, kind: str) -> None:
        version = 1 + sum(
            1
            for event in self._events
            if event.aggregate_type == aggregate_type and event.aggregate_id == aggregate_id
        )
        self._events.append(LogicalEvent(aggregate_type, aggregate_id, version, kind))
