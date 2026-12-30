"""Pin ADR-0019 Option A Accepted. No Gmail or credentials."""

from __future__ import annotations

from pathlib import Path

ADR = (
    Path(__file__).resolve().parents[2]
    / "docs"
    / "adr"
    / "0019-lane3a-offline-windows-credential-custody.md"
)


def test_adr0019_option_a_is_accepted() -> None:
    text = ADR.read_text(encoding="utf-8")
    assert "- Status: Accepted" in text
    assert "- Status: Proposed" not in text
    assert "Option A is accepted." in text
    assert "OPERATOR_ADR0019_LANE3A_OFFLINE_WINDOWS_CREDENTIAL_CUSTODY_OPTION_A_ACCEPTED" in text
    assert "92613935bbe6a91db4432a05ee146a552116c0ae" in text
    assert "swing-trading/lane3a/gmail/dev/refresh-token" in text
    assert "swing-trading/lane3/gmail/dev/refresh-token" in text
    assert "Option B — Reuse the production StatsEdge token" in text
    assert "Rejected." in text
    assert "This Decision is design/policy acceptance only." in text
    assert "does not enroll a" in text
