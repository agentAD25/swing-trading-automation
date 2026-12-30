"""Combined-tree pytest configuration for isolated Lane 2A v5 consumer tests."""

from __future__ import annotations

import os
from pathlib import Path


def pytest_configure() -> None:
    here = Path(__file__).resolve().parents[1]
    if (here / "src" / "swingtrade" / "lane4a").is_dir():
        return
    root = Path(
        os.environ.get(
            "LANE4A_SOURCE_ROOT",
            r"D:\SwingTrade\lane4a-trade-completion-durability",
        )
    )
    if not (root / "src" / "swingtrade" / "lane4a").is_dir():
        return
    from tests.integration.lane2a_v5_support import extend_lane4a_package_path

    extend_lane4a_package_path()
