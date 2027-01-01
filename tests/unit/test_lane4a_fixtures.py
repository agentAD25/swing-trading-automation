"""Lane 2A contract fixtures are discoverable and sanitized."""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FIXTURE_V1 = ROOT / "tests" / "fixtures" / "lane4a" / "contract_v1.json"
FIXTURE_V2 = ROOT / "tests" / "fixtures" / "lane4a" / "contract_v2.json"
FIXTURE_V3 = ROOT / "tests" / "fixtures" / "lane4a" / "contract_v3.json"
FIXTURE_V4 = ROOT / "tests" / "fixtures" / "lane4a" / "contract_v4.json"
FIXTURE_V5 = ROOT / "tests" / "fixtures" / "lane4a" / "contract_v5.json"
FIXTURE_V6 = ROOT / "tests" / "fixtures" / "lane4a" / "contract_v6.json"
FIXTURE_V7 = ROOT / "tests" / "fixtures" / "lane4a" / "contract_v7.json"
FIXTURE_V8 = ROOT / "tests" / "fixtures" / "lane4a" / "contract_v8.json"


def test_contract_fixture_contains_required_cases() -> None:
    historical = json.loads(FIXTURE_V1.read_text(encoding="utf-8"))
    assert historical["contract_version"] == "lane4a.trade_completion.1"
    payload = json.loads(FIXTURE_V2.read_text(encoding="utf-8"))
    assert payload["contract_version"] == "lane4a.trade_completion.2"
    assert payload["authorizes_submission"] is False
    assert set(payload["fixtures"]) == set("ABCDEFGHIJ")
    blob = FIXTURE_V2.read_text(encoding="utf-8").lower()
    for banned in ("password", "refresh_token", "api_key", "secret"):
        assert banned not in blob
    assert payload["fixtures"]["J"]["expected"] == "LIVE_HOST_DENIED"
    assert payload["fixtures"]["I"]["may_resubmit"] is False
    assert payload["fixtures"]["E"]["broker_accepted"] is False
    assert payload["fixtures"]["A"]["expected_eligibility"] == "ELIGIBLE"
    assert payload["fixtures"]["E"]["expected_eligibility"] == "PROTECTION_UNSUPPORTED"
    assert payload["lease"]["max_seconds"] == 300
    historical_v3 = json.loads(FIXTURE_V3.read_text(encoding="utf-8"))
    assert historical_v3["contract_version"] == "lane4a.trade_completion.3"
    historical_v4 = json.loads(FIXTURE_V4.read_text(encoding="utf-8"))
    assert historical_v4["contract_version"] == "lane4a.trade_completion.4"
    historical_v5 = json.loads(FIXTURE_V5.read_text(encoding="utf-8"))
    assert historical_v5["contract_version"] == "lane4a.trade_completion.5"
    historical_v6 = json.loads(FIXTURE_V6.read_text(encoding="utf-8"))
    assert historical_v6["contract_version"] == "lane4a.trade_completion.6"
    historical_v7 = json.loads(FIXTURE_V7.read_text(encoding="utf-8"))
    assert historical_v7["contract_version"] == "lane4a.trade_completion.7"
    assert historical_v7["broker_identity_contract"] == "lane4a.broker_identity.1"
    current = json.loads(FIXTURE_V8.read_text(encoding="utf-8"))
    assert current["contract_version"] == "lane4a.trade_completion.8"
    assert current["authorizes_submission"] is False
    assert "persist_fill_event" in current["consumer_apis"]
    assert "persist_native_oco_evidence" in current["consumer_apis"]
    assert "require_existing_admission" in current["consumer_apis"]
    assert "admit_protected_developmental_handoff" in current["consumer_apis"]
    assert "reconstruct_protected_lifecycle_view" in current["consumer_apis"]
    assert current["protected_operationally_executable"] is False
    assert current["broker_identity_contract"] == "lane2.broker_client_order_id.1"
    blob = FIXTURE_V8.read_text(encoding="utf-8").lower()
    for banned in ("password", "refresh_token", "api_key", "secret"):
        assert banned not in blob
