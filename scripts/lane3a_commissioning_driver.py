"""PowerShell 5.1-safe attended Lane 3A commissioning driver."""

from __future__ import annotations

import json
import sys

from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.gmail_driver import (
    current_source,
    inspect_commissioning_gates,
    run_attended_commissioning,
)


def main(argv: list[str]) -> int:
    source = current_source()
    expected_commit = source.commit
    expected_tree = source.tree
    if "--expect-commit" in argv:
        expected_commit = argv[argv.index("--expect-commit") + 1]
    if "--expect-tree" in argv:
        expected_tree = argv[argv.index("--expect-tree") + 1]
    try:
        if "--inspect-only" in argv or len(argv) == 1:
            report = inspect_commissioning_gates(
                expected_commit=expected_commit,
                expected_tree=expected_tree,
            )
            report["driver_status"] = "FAIL_CLOSED"
        else:
            report = run_attended_commissioning(
                expected_commit=expected_commit,
                expected_tree=expected_tree,
            )
    except TradeCompletionRejected as error:
        report = inspect_commissioning_gates(
            expected_commit=expected_commit,
            expected_tree=expected_tree,
        )
        report["driver_status"] = "FAIL_CLOSED"
        report["blocking_gate"] = error.code
    print(json.dumps(report, sort_keys=True))
    return 0 if report.get("driver_status") == "SYNTHETIC_ACCEPTANCE" else 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
