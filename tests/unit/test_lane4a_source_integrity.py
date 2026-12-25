"""Lane 4A source must not import unmerged Lane 3A runtime modules."""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LANE4A = ROOT / "src" / "swingtrade" / "lane4a"


def test_lane4a_does_not_import_lane3a() -> None:
    for path in LANE4A.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith("swingtrade.lane3a")
            if isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith("swingtrade.lane3a")


def test_guarded_alembic_head_remains_0003_and_0005_is_explicit() -> None:
    from migrations.env import ALLOWED_REVISIONS, EXPLICIT_LANE4A_REVISION

    names = sorted(path.name for path in (ROOT / "migrations" / "versions").glob("*.py"))
    assert names == [
        "0001_offline_foundation.py",
        "0002_canonical_order_intents.py",
        "0003_durable_dry_run_observation.py",
        "0004_instruction_receipts.py",
        "0005_trade_completion_approval.py",
    ]
    assert ALLOWED_REVISIONS[-1] == "0003_durable_dry_run_observation"
    assert EXPLICIT_LANE4A_REVISION == "0005_trade_completion_approval"
