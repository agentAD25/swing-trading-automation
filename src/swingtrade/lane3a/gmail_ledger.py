"""Restart-safe local send and reply ledgers. These files are not PostgreSQL."""

from __future__ import annotations

import json
from pathlib import Path

from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.gmail_intake import ReplyCheckpoint


class FileSendLedger:
    """Persist send attempts so an UNKNOWN outcome survives restart."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> dict[str, object]:
        if not self.path.is_file():
            return {}
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        if type(payload) is not dict:
            raise TradeCompletionRejected("SEND_LEDGER_INVALID")
        attempts: dict[str, object] = {}
        for key, value in payload.items():
            if type(value) is not dict:
                raise TradeCompletionRejected("SEND_LEDGER_INVALID")
            attempts[str(key)] = {
                "outgoing_message_id": str(value["outgoing_message_id"]),
                "request_id": str(value["request_id"]),
                "outcome": str(value["outcome"]),
                "provider_ack_id": value.get("provider_ack_id"),
                "reason": str(value["reason"]),
            }
        return attempts

    def save(self, attempts: dict[str, object]) -> None:
        self.path.write_text(json.dumps(attempts, indent=2, sort_keys=True), encoding="utf-8")


class FileReplyCheckpoint:
    """Independent Lane 3A reply checkpoint. StatsEdge checkpoints stay untouched."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> ReplyCheckpoint:
        if not self.path.is_file():
            return ReplyCheckpoint()
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        if type(payload) is not dict:
            raise TradeCompletionRejected("REPLY_CHECKPOINT_INVALID")
        return ReplyCheckpoint(
            seen_provider_ids=set(payload.get("seen_provider_ids", [])),
            consumed_reply_ids=set(payload.get("consumed_reply_ids", [])),
            gets_used=int(payload.get("gets_used", 0)),
            lists_used=int(payload.get("lists_used", 0)),
        )

    def save(self, checkpoint: ReplyCheckpoint) -> None:
        payload = {
            "seen_provider_ids": sorted(checkpoint.seen_provider_ids),
            "consumed_reply_ids": sorted(checkpoint.consumed_reply_ids),
            "gets_used": checkpoint.gets_used,
            "lists_used": checkpoint.lists_used,
        }
        self.path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
