"""Mixed-history classification. Ambiguous durable rows fail closed."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_historical_recovery import classify_durable_intent_row
from swingtrade.alpaca_paper_market_calendar import (
    classify_market_window,
    order_entry_allowed,
)
from swingtrade.execution_ledger_paper import PAPER_MODE

_DRY_RUN = {
    "decision_id": "dec_keep",
    "idempotency_key": "v1:dispatch:intent_keep:" + "ab" * 32,
    "instrument_id": "ins_keep",
    "intent_id": "intent_keep",
    "mode": "DRY_RUN",
    "quantity": "1",
    "run_id": "run_keep",
    "side": "BUY",
}


def _paper_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "account_binding": "a" * 64,
        "account_namespace": "acctns",
        "admission_key": "v1:paper_admit:intent_paper:" + "cd" * 32,
        "campaign_binding": "b" * 64,
        "campaign_id": "campns",
        "client_order_id": "client_paper",
        "correlation_id": "corr_paper",
        "daily_risk_id": "day_paper",
        "decision_id": "dec_paper",
        "environment": "PAPER_VALIDATION",
        "instrument_id": "ins_paper",
        "intent_id": "intent_paper",
        "limit_price": "342",
        "mode": PAPER_MODE,
        "order_type": "limit",
        "quantity": "1",
        "session_id": "sess_paper",
        "side": "BUY",
        "source_fingerprint": "",
        "symbol": "AAPL",
        "time_in_force": "day",
    }
    payload.update(overrides)
    return payload


def test_valid_dry_run_row_is_classified_non_economic() -> None:
    mapping = {
        "intent_id": "intent_keep",
        "canonical_intent": dict(_DRY_RUN),
        "canonical_observation": {"mode": "DRY_RUN", "state": "FILLED"},
    }
    assert classify_durable_intent_row(mapping) == "DRY_RUN"


def test_lane4_preservation_stub_is_classified_non_economic() -> None:
    mapping = {
        "intent_id": "intent_preserve_keep",
        "input_digest": "ab" * 32,
        "canonical_intent": {"mode": "DRY_RUN"},
        "canonical_observation": {"mode": "DRY_RUN"},
    }
    assert classify_durable_intent_row(mapping) == "DRY_RUN"


def test_preservation_stub_with_extra_key_fails_closed() -> None:
    mapping = {
        "intent_id": "intent_preserve_keep",
        "input_digest": "ab" * 32,
        "canonical_intent": {"mode": "DRY_RUN", "quantity": "1"},
        "canonical_observation": {"mode": "DRY_RUN"},
    }
    with pytest.raises(GrantError) as caught:
        classify_durable_intent_row(mapping)
    assert caught.value.reason == "HISTORICAL_IDENTITY_MALFORMED"


def test_preservation_stub_missing_observation_fails_closed() -> None:
    mapping = {
        "intent_id": "intent_preserve_keep",
        "input_digest": "ab" * 32,
        "canonical_intent": {"mode": "DRY_RUN"},
        "canonical_observation": None,
    }
    with pytest.raises(GrantError) as caught:
        classify_durable_intent_row(mapping)
    assert caught.value.reason == "HISTORICAL_IDENTITY_MALFORMED"


def test_preservation_stub_paper_observation_fails_closed() -> None:
    mapping = {
        "intent_id": "intent_preserve_keep",
        "input_digest": "ab" * 32,
        "canonical_intent": {"mode": "DRY_RUN"},
        "canonical_observation": {"mode": PAPER_MODE},
    }
    with pytest.raises(GrantError) as caught:
        classify_durable_intent_row(mapping)
    assert caught.value.reason == "HISTORICAL_IDENTITY_MALFORMED"


def test_preservation_stub_invalid_digest_fails_closed() -> None:
    mapping = {
        "intent_id": "intent_preserve_keep",
        "input_digest": "not-a-digest",
        "canonical_intent": {"mode": "DRY_RUN"},
        "canonical_observation": {"mode": "DRY_RUN"},
    }
    with pytest.raises(GrantError) as caught:
        classify_durable_intent_row(mapping)
    assert caught.value.reason == "HISTORICAL_IDENTITY_MALFORMED"


def test_preservation_stub_extra_observation_key_fails_closed() -> None:
    mapping = {
        "intent_id": "intent_preserve_keep",
        "input_digest": "ab" * 32,
        "canonical_intent": {"mode": "DRY_RUN"},
        "canonical_observation": {"mode": "DRY_RUN", "state": "PENDING"},
    }
    with pytest.raises(GrantError) as caught:
        classify_durable_intent_row(mapping)
    assert caught.value.reason == "HISTORICAL_IDENTITY_MALFORMED"


def test_preservation_stub_with_paper_keys_fails_closed() -> None:
    mapping = {
        "intent_id": "intent_preserve_keep",
        "input_digest": "ab" * 32,
        "canonical_intent": {
            "mode": "DRY_RUN",
            "admission_key": "v1:paper_admit:intent_preserve_keep:" + "cd" * 32,
        },
        "canonical_observation": {"mode": "DRY_RUN"},
    }
    with pytest.raises(GrantError) as caught:
        classify_durable_intent_row(mapping)
    assert caught.value.reason == "HISTORICAL_IDENTITY_MALFORMED"


def test_valid_paper_row_is_classified_paper() -> None:
    mapping = {
        "intent_id": "intent_paper",
        "canonical_intent": _paper_payload(),
        "canonical_observation": {"mode": PAPER_MODE, "state": "ADMITTED"},
    }
    assert classify_durable_intent_row(mapping) == PAPER_MODE


def test_missing_mode_is_not_classified_as_dry_run() -> None:
    payload = dict(_DRY_RUN)
    del payload["mode"]
    mapping = {
        "intent_id": "intent_keep",
        "canonical_intent": payload,
        "canonical_observation": None,
    }
    with pytest.raises(GrantError) as caught:
        classify_durable_intent_row(mapping)
    assert caught.value.reason == "HISTORICAL_IDENTITY_MALFORMED"


def test_unknown_mode_fails_closed() -> None:
    payload = dict(_DRY_RUN)
    payload["mode"] = "SIM"
    mapping = {
        "intent_id": "intent_keep",
        "canonical_intent": payload,
        "canonical_observation": None,
    }
    with pytest.raises(GrantError) as caught:
        classify_durable_intent_row(mapping)
    assert caught.value.reason == "HISTORICAL_IDENTITY_MALFORMED"


def test_dry_run_with_paper_keys_fails_closed() -> None:
    payload = dict(_DRY_RUN)
    payload["admission_key"] = "v1:paper_admit:intent_keep:" + "cd" * 32
    mapping = {
        "intent_id": "intent_keep",
        "canonical_intent": payload,
        "canonical_observation": None,
    }
    with pytest.raises(GrantError) as caught:
        classify_durable_intent_row(mapping)
    assert caught.value.reason == "HISTORICAL_IDENTITY_MALFORMED"


def test_contradictory_dry_run_paper_observation_fails_closed() -> None:
    mapping = {
        "intent_id": "intent_keep",
        "canonical_intent": dict(_DRY_RUN),
        "canonical_observation": {"mode": PAPER_MODE, "state": "ADMITTED"},
    }
    with pytest.raises(GrantError) as caught:
        classify_durable_intent_row(mapping)
    assert caught.value.reason == "HISTORICAL_IDENTITY_MALFORMED"


def test_paper_row_with_dry_run_observation_fails_closed() -> None:
    mapping = {
        "intent_id": "intent_paper",
        "canonical_intent": _paper_payload(),
        "canonical_observation": {"mode": "DRY_RUN", "state": "FILLED"},
    }
    with pytest.raises(GrantError) as caught:
        classify_durable_intent_row(mapping)
    assert caught.value.reason == "HISTORICAL_IDENTITY_MALFORMED"


def test_december_calendar_windows_for_readiness() -> None:
    early = datetime(2026, 12, 24, 17, 30, tzinfo=UTC)
    after_early = datetime(2026, 12, 24, 18, 30, tzinfo=UTC)
    holiday = datetime(2026, 12, 25, 15, 0, tzinfo=UTC)
    weekend = datetime(2026, 12, 26, 15, 0, tzinfo=UTC)
    regular = datetime(2026, 12, 28, 15, 0, tzinfo=UTC)
    assert classify_market_window(early) == "REGULAR_ORDER_ENTRY"
    assert order_entry_allowed(early) is True
    assert classify_market_window(after_early) == "POSTMARKET"
    assert order_entry_allowed(after_early) is False
    assert classify_market_window(holiday) == "HOLIDAY"
    assert classify_market_window(weekend) == "HOLIDAY"
    assert classify_market_window(regular) == "REGULAR_ORDER_ENTRY"
    assert order_entry_allowed(regular) is True
