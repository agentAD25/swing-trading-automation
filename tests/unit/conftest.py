"""Keep unit tests isolated from attended ProgramData sitting receipts."""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def isolate_sitting_evidence(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Unit tests must not consume or rewrite live acceptance receipts."""

    isolated = tmp_path / "lane2-paper-acceptance-isolated"
    isolated.mkdir()
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_evidence.evidence_directory",
        lambda: isolated,
    )


@pytest.fixture(autouse=True)
def isolate_fill_observation(monkeypatch: pytest.MonkeyPatch) -> None:
    """Unit tests never open a live PAPER GET while persisting fills."""

    from swingtrade.alpaca_paper_broker_read import BrokerReadError

    def _offline(_client_order_id: str) -> object:
        raise BrokerReadError("ORDER_UNCONFIRMED")

    monkeypatch.setattr(
        "swingtrade.alpaca_paper_broker_read.observe_client_order",
        _offline,
    )
