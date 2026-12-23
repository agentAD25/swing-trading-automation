"""Pin Lane 2 ADR-0017 Option A acceptance. No Gmail, broker, or database."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LANE2_ADR = ROOT / "docs" / "adr" / "0017-standing-unattended-paper-runtime.md"
LANE3_ADR = ROOT / "docs" / "adr" / "0017-statsedge-paper-economic-admission.md"
ADR_0018 = ROOT / "docs" / "adr" / "0018-lost-key-trust-root-recovery.md"


def test_lane2_adr0017_option_a_is_accepted_for_combined_successor() -> None:
    text = LANE2_ADR.read_text(encoding="utf-8")
    assert "- Status: Accepted" in text
    assert "- Status: Proposed" not in text
    assert "Option A is accepted." in text
    assert (
        "OPERATOR_ADR0017_STANDING_UNATTENDED_PAPER_RUNTIME_OPTION_A_ACCEPTED"
        in text
    )
    assert "f4448c8f5f73db4b38286a3e72d80dd060a08888" in text
    assert "b35028de76cf681fc75a48742b772dbffcffa866" in text
    assert "2e4121d6-8dc0-4c2f-bf3c-e82852adfcda" in text
    assert "paper-campaign-1" in text
    assert "BUY-only unattended economic" in text
    assert "`LIVE` remains denied." in text
    assert "Unattended SELL remains denied." in text
    assert "does not activate unattended execution" in text


def test_lane3_adr0017_and_adr0018_remain_distinct() -> None:
    lane3 = LANE3_ADR.read_text(encoding="utf-8")
    lost_key = ADR_0018.read_text(encoding="utf-8")
    assert "- Status: Accepted" in lane3
    assert "OPERATOR_ADR0017_STATSEDGE_PAPER_ECONOMIC_ADMISSION_OPTION_A_ACCEPTED" in lane3
    assert "- Status: Proposed" in lost_key
    assert "ADR-0018 remains\nProposed" in LANE2_ADR.read_text(encoding="utf-8")
