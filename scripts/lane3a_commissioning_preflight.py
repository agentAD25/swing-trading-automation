"""PowerShell 5.1-safe Lane 3A commissioning preflight. No Gmail, no credentials."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from swingtrade.lane3a.gate import TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED
from swingtrade.lane3a.gmail_commission import commissioning_preflight
from swingtrade.lane3a.gmail_grant import SourceIdentity

ROOT = Path(__file__).resolve().parents[1]


def _git(*args: str) -> str:
    completed = subprocess.run(
        ["git", *args],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout.strip()


def main() -> None:
    commit = _git("rev-parse", "HEAD")
    tree = _git("rev-parse", "HEAD^{tree}")
    report = commissioning_preflight(SourceIdentity(commit, tree))
    report["feature_gate"] = TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED
    print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()
