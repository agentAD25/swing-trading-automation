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
