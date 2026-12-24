"""Lane 2A contract fixtures are discoverable and sanitized."""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests" / "fixtures" / "lane4a" / "contract_v1.json"


def test_contract_fixture_contains_required_cases() -> None:
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert payload["contract_version"] == "lane4a.trade_completion.1"
    assert payload["authorizes_submission"] is False
    assert set(payload["fixtures"]) == set("ABCDEFGHIJ")
    blob = FIXTURE.read_text(encoding="utf-8").lower()
    for banned in ("password", "refresh_token", "api_key", "secret"):
        assert banned not in blob
    assert payload["fixtures"]["J"]["expected"] == "LIVE_HOST_DENIED"
    assert payload["fixtures"]["I"]["may_resubmit"] is False
    assert payload["fixtures"]["E"]["broker_accepted"] is False
