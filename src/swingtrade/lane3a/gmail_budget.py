"""Durable Lane 3A reply-network budget. StatsEdge budgets stay independent."""

from __future__ import annotations

import json
import threading
from pathlib import Path

from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.gmail_grant import INTAKE_GET_BUDGET, INTAKE_LIST_BUDGET

_LOCK = threading.Lock()


class FileReplyBudget:
    """Persist list and GET consumption so restart cannot reset the ceiling."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lists_used = 0
        self._gets_used = 0
        self._load()

    def lists_used(self) -> int:
        return self._lists_used

    def gets_used(self) -> int:
        return self._gets_used

    def consume_list(self) -> None:
        with _LOCK:
            self._load()
            if self._lists_used >= INTAKE_LIST_BUDGET:
                raise TradeCompletionRejected("BUDGET_EXHAUSTED")
            self._lists_used += 1
            self._save()

    def consume_get(self) -> None:
        with _LOCK:
            self._load()
            if self._gets_used >= INTAKE_GET_BUDGET:
                raise TradeCompletionRejected("BUDGET_EXHAUSTED")
            self._gets_used += 1
            self._save()

    def _load(self) -> None:
        if not self.path.is_file():
            return
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        if type(payload) is not dict:
            raise TradeCompletionRejected("REPLY_BUDGET_INVALID")
        lists_used = payload.get("lists_used", 0)
        gets_used = payload.get("gets_used", 0)
        if type(lists_used) is not int or type(gets_used) is not int:
            raise TradeCompletionRejected("REPLY_BUDGET_INVALID")
        if lists_used < 0 or gets_used < 0:
            raise TradeCompletionRejected("REPLY_BUDGET_INVALID")
        self._lists_used = lists_used
        self._gets_used = gets_used

    def _save(self) -> None:
        payload = {"gets_used": self._gets_used, "lists_used": self._lists_used}
        self.path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")


class MemoryReplyBudget:
    """In-process budget for tests that do not need a restart file."""

    def __init__(self) -> None:
        self._lists_used = 0
        self._gets_used = 0
        self._lock = threading.Lock()

    def lists_used(self) -> int:
        return self._lists_used

    def gets_used(self) -> int:
        return self._gets_used

    def consume_list(self) -> None:
        with self._lock:
            if self._lists_used >= INTAKE_LIST_BUDGET:
                raise TradeCompletionRejected("BUDGET_EXHAUSTED")
            self._lists_used += 1

    def consume_get(self) -> None:
        with self._lock:
            if self._gets_used >= INTAKE_GET_BUDGET:
                raise TradeCompletionRejected("BUDGET_EXHAUSTED")
            self._gets_used += 1
