"""Lane 4-compatible approval persistence port and in-memory test double.

The in-memory store is not PostgreSQL and is not durable. It exists so
idempotency, crash, and concurrency cases can be proven offline.
"""

from __future__ import annotations

import json
import threading
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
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
    economics_digest: str = ""
    attended_confirmed: bool = False
    instruction_key: str = ""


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
    postgresql_durable: bool = False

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

    def get_by_idea(self, idea_id: str) -> ApprovalRecord | None:
        with self._lock:
            request_id = self.idea_index.get(idea_id)
            if request_id is None:
                return None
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
            if current.state is not updated.state:
                transition(
                    current.state, updated.state, reason=updated.audit[-1] if updated.audit else ""
                )
            elif not updated.audit or updated.audit[-1].strip() == "":
                raise TradeCompletionRejected("TRANSITION_REASON_REQUIRED")
            if self.partial_commit:
                raise TradeCompletionRejected("PARTIAL_PERSISTENCE_FAILURE")
            if current.decision == "APPROVE" and updated.decision not in {"", "APPROVE"}:
                raise TradeCompletionRejected("ACCEPTED_APPROVAL_IMMUTABLE")
            if (
                current.decision == "APPROVE"
                and updated.source_content_digest != current.source_content_digest
            ):
                raise TradeCompletionRejected("CHANGED_SOURCE_DIGEST")
            if current.attended_confirmed and updated.economics_digest not in {
                "",
                current.economics_digest,
            }:
                raise TradeCompletionRejected("ECONOMICS_REVISION_REQUIRED")
            if current.instruction_key and updated.instruction_key not in {
                "",
                current.instruction_key,
            }:
                raise TradeCompletionRejected("ECONOMICS_REVISION_REQUIRED")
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


class FileApprovalStore(InMemoryApprovalStore):
    """Restart-safe local file port. This is not PostgreSQL durability."""

    def __init__(self, path: Path) -> None:
        super().__init__()
        self.path = path
        self.durable = True
        self.postgresql_durable = False
        self._load()

    def put_new(self, record: ApprovalRecord) -> ApprovalRecord:
        stored = super().put_new(record)
        self._persist()
        return stored

    def compare_and_set(
        self, request_id: str, expected: ApprovalState, updated: ApprovalRecord
    ) -> ApprovalRecord:
        stored = super().compare_and_set(request_id, expected, updated)
        self._persist()
        return stored

    def remember_reply(self, reply_id: str, request_id: str) -> str:
        result = super().remember_reply(reply_id, request_id)
        self._persist()
        return result

    def remember_idempotency(self, key: str, digest: str) -> str:
        result = super().remember_idempotency(key, digest)
        self._persist()
        return result

    def restore(self, snapshot: dict[str, object]) -> None:
        super().restore(snapshot)
        self._persist()

    def _persist(self) -> None:
        payload = {
            "records": {key: _record_to_dict(value) for key, value in self.records.items()},
            "idea_index": dict(self.idea_index),
            "reply_index": dict(self.reply_index),
            "idempotency": dict(self.idempotency),
            "events": [asdict(event) for event in self._events],
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
        tmp.replace(self.path)

    def _load(self) -> None:
        if not self.path.is_file():
            return
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise TradeCompletionRejected("SNAPSHOT_INVALID")
        records_raw = payload.get("records")
        if not isinstance(records_raw, dict):
            raise TradeCompletionRejected("SNAPSHOT_INVALID")
        records = {key: _record_from_dict(value) for key, value in records_raw.items()}
        events_raw = payload.get("events", [])
        if not isinstance(events_raw, list):
            raise TradeCompletionRejected("SNAPSHOT_INVALID")
        events = [
            LogicalEvent(
                str(item["aggregate_type"]),
                str(item["aggregate_id"]),
                int(item["version"]),
                str(item["kind"]),
            )
            for item in events_raw
            if isinstance(item, dict)
        ]
        self.restore(
            {
                "records": records,
                "idea_index": dict(payload.get("idea_index", {})),
                "reply_index": dict(payload.get("reply_index", {})),
                "idempotency": dict(payload.get("idempotency", {})),
                "events": events,
            }
        )


def _record_to_dict(record: ApprovalRecord) -> dict[str, object]:
    payload = asdict(record)
    payload["state"] = record.state.value
    payload["audit"] = list(record.audit)
    return payload


def _record_from_dict(payload: object) -> ApprovalRecord:
    if not isinstance(payload, dict):
        raise TradeCompletionRejected("SNAPSHOT_INVALID")
    audit = payload.get("audit", ())
    if not isinstance(audit, list | tuple):
        raise TradeCompletionRejected("SNAPSHOT_INVALID")
    return ApprovalRecord(
        idea_id=str(payload["idea_id"]),
        request_id=str(payload["request_id"]),
        completion_revision=int(payload["completion_revision"]),
        source_content_digest=str(payload["source_content_digest"]),
        state=ApprovalState(str(payload["state"])),
        send_outcome=str(payload["send_outcome"]),
        outgoing_message_id=str(payload["outgoing_message_id"]),
        reply_id=str(payload["reply_id"]),
        decision=str(payload["decision"]),
        expires_at=int(payload["expires_at"]),
        nonce=str(payload["nonce"]),
        token=str(payload["token"]),
        campaign_id=str(payload["campaign_id"]),
        handoff_published=bool(payload["handoff_published"]),
        revoked=bool(payload["revoked"]),
        audit=tuple(str(item) for item in audit),
        economics_digest=str(payload.get("economics_digest", "")),
        attended_confirmed=bool(payload.get("attended_confirmed", False)),
        instruction_key=str(payload.get("instruction_key", "")),
    )
