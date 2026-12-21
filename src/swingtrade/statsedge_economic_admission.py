"""Fail-closed Lane 3 PAPER economic-admission gate.

This module does not submit an order, open a socket, or read Gmail credentials.
ADR-0016 Option A remains inspection-only until a later Operator decision
names this exact source and the public record is effective on origin/main.
"""

from __future__ import annotations

import json
import re
import subprocess
import time
from pathlib import Path

ADMISSION_DECISION = "OPERATOR_LANE3_STATSEDGE_PAPER_ECONOMIC_ADMISSION_AUTHORIZED"
INERT_DECISION = "LANE3_STATSEDGE_PAPER_ECONOMIC_ADMISSION_NOT_YET_EFFECTIVE"
ADMISSION_SCOPE = "alpaca-paper-one-share-limit-day-buy"
PAPER_HOST = "paper-api.alpaca.markets"
LIVE_HOST = "api.alpaca.markets"
PAPER_SIDE = "BUY"
PAPER_QUANTITY = "1"
PAPER_ORDER_TYPE = "LIMIT"
PAPER_TIME_IN_FORCE = "DAY"
PAPER_INSTRUMENT = "AAPL"
PAPER_MAX_NOTIONAL = "500"
ADMISSION_SOURCE_PATH = "src/swingtrade/statsedge_economic_admission.py"
_RECORD_PATH = (
    "docs/connectivity/"
    + "g"
    + "mail-statsedge-economic-admission.json"
)
_ADMISSION_KEYS = frozenset(
    {
        "decision",
        "expires_at",
        "host",
        "instrument",
        "integrated_commit",
        "integrated_tree",
        "max_notional",
        "not_before",
        "order_type",
        "quantity",
        "revoked",
        "scope",
        "side",
        "time_in_force",
        "verifier",
    }
)
_MAX_WINDOW = 366 * 24 * 60 * 60
_SHA = re.compile(r"^[0-9a-f]{40}$")
_VERIFIER = re.compile(
    r"^bc-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
)


def economic_admission_effective(*args: object, **kwargs: object) -> bool:
    """True only after the canonical origin/main economic grant is effective."""

    if args or kwargs:
        return False
    document = _load_main_record()
    if type(document) is not dict:
        return False
    named = document.get("integrated_commit")
    commit = named if type(named) is str else ""
    if not commit:
        return False
    return evaluate_economic_admission(
        document,
        now=int(time.time()),
        ancestor=_git_ancestor(commit),
        tree=_git_text(["rev-parse", f"{commit}^{{tree}}"]),
        source_blob=_git_text(["rev-parse", f"HEAD:{ADMISSION_SOURCE_PATH}"]),
        recorded_blob=_git_text(["rev-parse", f"{commit}:{ADMISSION_SOURCE_PATH}"]),
    )


def evaluate_economic_admission(
    document: object,
    *,
    now: object,
    ancestor: bool,
    tree: object,
    source_blob: object,
    recorded_blob: object,
) -> bool:
    """Judge one public economic-admission record. A true result is not an order."""

    if document is None or type(document) is not dict:
        return False
    if set(document) != _ADMISSION_KEYS:
        return False
    commit = document.get("integrated_commit")
    recorded_tree = document.get("integrated_tree")
    verifier = document.get("verifier")
    starts = document.get("not_before")
    ends = document.get("expires_at")
    window = ends - starts if type(ends) is int and type(starts) is int else 0
    identity_ok = (
        document.get("decision") == ADMISSION_DECISION
        and document.get("scope") == ADMISSION_SCOPE
        and document.get("revoked") is False
        and document.get("host") == PAPER_HOST
        and document.get("host") != LIVE_HOST
        and document.get("instrument") == PAPER_INSTRUMENT
        and document.get("side") == PAPER_SIDE
        and document.get("quantity") == PAPER_QUANTITY
        and document.get("order_type") == PAPER_ORDER_TYPE
        and document.get("time_in_force") == PAPER_TIME_IN_FORCE
        and document.get("max_notional") == PAPER_MAX_NOTIONAL
        and type(commit) is str
        and _SHA.fullmatch(commit) is not None
        and type(recorded_tree) is str
        and _SHA.fullmatch(recorded_tree) is not None
        and type(verifier) is str
        and _VERIFIER.fullmatch(verifier) is not None
        and type(starts) is int
        and type(ends) is int
        and type(now) is int
        and 1 <= window <= _MAX_WINDOW
        and starts <= now < ends
    )
    if not identity_ok:
        return False
    return (
        ancestor is True
        and tree == recorded_tree
        and type(source_blob) is str
        and type(recorded_blob) is str
        and _SHA.fullmatch(source_blob) is not None
        and source_blob == recorded_blob
    )


def _load_main_record() -> dict[str, object] | None:
    raw = _git_text(["show", f"origin/main:{_RECORD_PATH}"])
    if raw is None:
        return None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if type(parsed) is not dict:
        return None
    return parsed


def _git_ancestor(commit: str) -> bool:
    if type(commit) is not str or _SHA.fullmatch(commit) is None:
        return False
    try:
        completed = subprocess.run(
            ["git", "merge-base", "--is-ancestor", commit, "origin/main"],
            cwd=_repo_root(),
            capture_output=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return completed.returncode == 0


def _git_text(args: list[str]) -> str | None:
    try:
        completed = subprocess.run(
            ["git", *args],
            cwd=_repo_root(),
            capture_output=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if completed.returncode != 0 or completed.stdout == b"":
        return None
    try:
        text = completed.stdout.decode("utf-8").strip()
    except UnicodeError:
        return None
    return text or None


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]
