"""Pin ADR-0019 as Proposed until Operator acceptance. No Gmail or credentials."""

from __future__ import annotations

from pathlib import Path

ADR = (
    Path(__file__).resolve().parents[2]
    / "docs"
    / "adr"
    / "0019-lane3a-offline-windows-credential-custody.md"
)


def test_adr0019_remains_proposed_with_blank_decision() -> None:
    text = ADR.read_text(encoding="utf-8")
    assert "- Status: Proposed" in text
    assert "- Status: Accepted" not in text
    assert "Leave blank while status is `Proposed`." in text
    assert "swing-trading/lane3a/gmail/dev/refresh-token" in text
    assert "swing-trading/lane3/gmail/dev/refresh-token" in text
    assert "Option B — Reuse the production StatsEdge token" in text
    assert "Rejected." in text
