"""Combined-tree pytest configuration for isolated Lane 2A v5 consumer tests."""

from __future__ import annotations

import os
from pathlib import Path

import pytest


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


@pytest.fixture(autouse=True)
def isolate_fill_observation(monkeypatch: pytest.MonkeyPatch) -> None:
    """Integration tests never open a live PAPER GET while persisting fills."""

    from swingtrade.alpaca_paper_broker_read import BrokerReadError

    def _offline(_client_order_id: str) -> object:
        raise BrokerReadError("ORDER_UNCONFIRMED")

    monkeypatch.setattr(
        "swingtrade.alpaca_paper_broker_read.observe_client_order",
        _offline,
    )
