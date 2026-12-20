"""Durable 72-hour / 50-run testing controller. Tests cannot reset this budget."""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from migrations_dev.attended_plan import (
    CAMPAIGN_ID,
    MAX_INVOCATION_SECONDS,
    MAX_TEST_RUNS,
    activation_window,
    allowlist_problem,
    campaign_checksum,
    campaign_limit_problem,
    parse_campaign,
    sql_attempt_problem,
    test_role_problem,
)

Clock = Callable[[], datetime]


def utc_now() -> datetime:
    return datetime.now(UTC)


class CampaignStore:
    def __init__(
        self,
        directory: Path,
        *,
        clock: Clock | None = None,
        campaign_id: str = CAMPAIGN_ID,
        max_runs: int = MAX_TEST_RUNS,
    ) -> None:
        self.directory = directory
        self.state_path = directory / "test-campaign.json"
        self.history_path = directory / "test-history.jsonl"
        self.lock_path = directory / "test-campaign.lock"
        self.clock = utc_now if clock is None else clock
        self.campaign_id = campaign_id
        self.max_runs = max_runs

    def initialize(self, *, source_commit: str, source_tree: str) -> str | None:
        if self.state_path.exists() or self.history_path.exists() or self.lock_path.exists():
            return "CAMPAIGN_STATE_REJECTED"
        self.directory.mkdir(parents=True, exist_ok=True)
        state = self._blank_state(source_commit, source_tree)
        self._write_state(state)
        self.history_path.write_text("", encoding="utf-8", newline="\n")
        return None

    def reserve(
        self,
        *,
        invocation_id: str,
        entry: str,
        role: str,
        source_commit: str,
        source_tree: str,
        command_text: str,
    ) -> str | None:
        allow = allowlist_problem(entry)
        if allow is not None:
            return allow
        role_problem = test_role_problem(role)
        if role_problem is not None:
            return role_problem
        sql_problem = sql_attempt_problem(command_text)
        if sql_problem is not None:
            return sql_problem
        locked = self._acquire()
        if locked is not None:
            return locked
        try:
            state = self._read_state()
            if state is None:
                return "CAMPAIGN_STATE_REJECTED"
            if (
                state.get("source_commit") != source_commit
                or state.get("source_tree") != source_tree
            ):
                return "SOURCE_MISMATCH"
            history_ids = self._history_ids()
            if history_ids is None:
                return "CAMPAIGN_STATE_REJECTED"
            now = self.clock()
            problem = campaign_limit_problem(
                state,
                now=now,
                invocation_id=invocation_id,
                history_ids=history_ids,
                expected_campaign_id=self.campaign_id,
            )
            if problem is not None:
                return problem
            current_runs = state["allocated_runs"]
            if type(current_runs) is not int:
                return "CAMPAIGN_STATE_REJECTED"
            allocated = current_runs + 1
            if allocated > self.max_runs:
                return "TEST_RUN_LIMIT_REJECTED"
            if state.get("status") == "NOT_STARTED":
                activated, expires = activation_window(now)
                state["status"] = "ACTIVE"
                state["activated_at"] = activated
                state["expires_at"] = expires
            state["allocated_runs"] = allocated
            state["last_seen_at"] = _stamp(now)
            self._append_history(
                {
                    "invocation_id": invocation_id,
                    "entry": entry,
                    "status": "RESERVED",
                    "allocated_runs": allocated,
                    "reserved_at": _stamp(now),
                }
            )
            self._write_state(state)
            return None
        finally:
            self._release()

    def finish(self, invocation_id: str, outcome: str) -> str | None:
        locked = self._acquire()
        if locked is not None:
            return locked
        try:
            history_ids = self._history_ids()
            if history_ids is None or invocation_id not in history_ids:
                return "CAMPAIGN_STATE_REJECTED"
            self._append_history(
                {
                    "invocation_id": invocation_id,
                    "status": outcome,
                    "finished_at": _stamp(self.clock()),
                }
            )
            return None
        finally:
            self._release()

    def update_source(
        self,
        *,
        source_commit: str,
        source_tree: str,
        authorized: bool,
    ) -> str | None:
        if not authorized:
            return "SOURCE_UPDATE_UNAUTHORIZED"
        locked = self._acquire()
        if locked is not None:
            return locked
        try:
            state = self._read_state()
            if state is None:
                return "CAMPAIGN_STATE_REJECTED"
            allocated = state.get("allocated_runs")
            activated = state.get("activated_at")
            expires = state.get("expires_at")
            state["source_commit"] = source_commit
            state["source_tree"] = source_tree
            if state.get("allocated_runs") != allocated:
                return "CAMPAIGN_STATE_REJECTED"
            if state.get("activated_at") != activated or state.get("expires_at") != expires:
                return "CAMPAIGN_STATE_REJECTED"
            self._write_state(state)
            return None
        finally:
            self._release()

    def extend(self) -> str:
        return "CAMPAIGN_EXTENSION_REJECTED"

    def reset_counter(self) -> str:
        return "COUNTER_RESET_REJECTED"

    def remaining_seconds(self) -> int | None:
        state = self._read_state()
        if state is None:
            return None
        expires = state.get("expires_at")
        if type(expires) is not str or expires == "":
            return MAX_INVOCATION_SECONDS
        parsed = datetime.fromisoformat(expires.replace("Z", "+00:00"))
        remaining = int((parsed - self.clock()).total_seconds())
        if remaining <= 0:
            return 0
        return min(MAX_INVOCATION_SECONDS, remaining)

    def last_finished_outcome(self) -> str | None:
        if not self.history_path.is_file():
            return None
        last: str | None = None
        try:
            lines = self.history_path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeError):
            return None
        for line in lines:
            if line.strip() == "":
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                return None
            if type(item) is not dict:
                return None
            status = item.get("status")
            if type(status) is str and status != "RESERVED":
                last = status
        return last

    def snapshot(self) -> dict[str, object] | None:
        return self._read_state()

    def entry_passed(self, entry: str) -> bool:
        if not self.history_path.is_file():
            return False
        reserved: dict[str, str] = {}
        passed: set[str] = set()
        try:
            lines = self.history_path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeError):
            return False
        for line in lines:
            if line.strip() == "":
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                return False
            if type(item) is not dict or type(item.get("invocation_id")) is not str:
                return False
            invocation_id = str(item["invocation_id"])
            if item.get("status") == "RESERVED" and item.get("entry") == entry:
                reserved[invocation_id] = entry
            if item.get("status") == "PASSED" and invocation_id in reserved:
                passed.add(invocation_id)
        return bool(passed)

    def _blank_state(self, source_commit: str, source_tree: str) -> dict[str, object]:
        state: dict[str, object] = {
            "activated_at": "",
            "allocated_runs": 0,
            "campaign_id": self.campaign_id,
            "expires_at": "",
            "last_seen_at": "",
            "max_runs": self.max_runs,
            "source_commit": source_commit,
            "source_tree": source_tree,
            "status": "NOT_STARTED",
        }
        state["checksum"] = campaign_checksum(state)
        return state

    def _read_state(self) -> dict[str, object] | None:
        if not self.state_path.is_file():
            return None
        try:
            text = self.state_path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            return None
        return parse_campaign(text)

    def _write_state(self, state: dict[str, object]) -> None:
        payload = dict(state)
        payload["checksum"] = campaign_checksum(payload)
        tmp = self.state_path.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        tmp.replace(self.state_path)

    def _history_ids(self) -> frozenset[str] | None:
        if not self.history_path.is_file():
            return None
        found: set[str] = set()
        try:
            lines = self.history_path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeError):
            return None
        reserved = 0
        for line in lines:
            if line.strip() == "":
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                return None
            if type(item) is not dict or type(item.get("invocation_id")) is not str:
                return None
            found.add(str(item["invocation_id"]))
            if item.get("status") == "RESERVED":
                reserved += 1
        state = self._read_state()
        allocated = None if state is None else state.get("allocated_runs")
        if state is None or type(allocated) is not int or allocated != reserved:
            return None
        return frozenset(found)

    def _append_history(self, record: dict[str, object]) -> None:
        with self.history_path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n")
            handle.flush()
            os.fsync(handle.fileno())

    def _acquire(self) -> str | None:
        for _attempt in range(50):
            try:
                descriptor = os.open(str(self.lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                time.sleep(0.02)
                continue
            except OSError:
                return "CAMPAIGN_STATE_REJECTED"
            os.close(descriptor)
            return None
        return "CAMPAIGN_LOCK_REJECTED"

    def _release(self) -> None:
        try:
            self.lock_path.unlink(missing_ok=True)
        except OSError:
            return


def _stamp(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
