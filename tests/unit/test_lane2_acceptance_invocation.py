"""Acceptance invocation identities stay test-owned and invocation-scoped."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from swingtrade.alpaca_paper_lifecycle import approved_test_order, identities
from tests.integration.lane2_acceptance_invocation import (
    INVOCATION_ENV,
    acceptance_account_id,
    acceptance_campaign_id,
    acceptance_invocation_id,
    acceptance_session_id,
)

_NOW = datetime(2026, 12, 21, 15, 0, tzinfo=UTC)


def test_invocation_identities_are_stable_within_one_process(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(INVOCATION_ENV, "abc12345def67890")
    assert acceptance_invocation_id() == "abc12345def67890"
    assert acceptance_campaign_id() == "lane2t_abc12345def67890"
    assert acceptance_account_id() == "lane2a_abc12345def67890"
    assert acceptance_session_id() == "lane2s_abc12345def67890"
    first = identities(
        approved_test_order(
            limit_price=Decimal("10"),
            campaign_id=acceptance_campaign_id(),
            account_id=acceptance_account_id(),
            session_id=acceptance_session_id(),
            instruction_id="app_one",
        ),
        observed_at=_NOW,
    )[0]
    second = identities(
        approved_test_order(
            limit_price=Decimal("10"),
            campaign_id=acceptance_campaign_id(),
            account_id=acceptance_account_id(),
            session_id=acceptance_session_id(),
            instruction_id="app_two",
        ),
        observed_at=_NOW,
    )[0]
    assert first.campaign_id == second.campaign_id
    assert first.account_namespace == second.account_namespace
    assert first.daily_risk_id == second.daily_risk_id
    assert first.intent_id != second.intent_id


def test_distinct_invocations_isolate_aggregate_counter_scope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(INVOCATION_ENV, "aaaaaaaaaaaaaaaa")
    left = identities(
        approved_test_order(
            limit_price=Decimal("10"),
            campaign_id=acceptance_campaign_id(),
            account_id=acceptance_account_id(),
            session_id=acceptance_session_id(),
            instruction_id="app_left",
        ),
        observed_at=_NOW,
    )[0]
    monkeypatch.setenv(INVOCATION_ENV, "bbbbbbbbbbbbbbbb")
    right = identities(
        approved_test_order(
            limit_price=Decimal("10"),
            campaign_id=acceptance_campaign_id(),
            account_id=acceptance_account_id(),
            session_id=acceptance_session_id(),
            instruction_id="app_right",
        ),
        observed_at=_NOW,
    )[0]
    predecessor = identities(
        approved_test_order(
            limit_price=Decimal("10"),
            campaign_id="camp",
            account_id="acct",
            session_id="sess",
            instruction_id="app_pred",
        ),
        observed_at=_NOW,
    )[0]
    assert left.campaign_id != right.campaign_id
    assert left.account_namespace != right.account_namespace
    assert left.daily_risk_id != right.daily_risk_id
    assert left.campaign_id != predecessor.campaign_id
    assert left.account_namespace != predecessor.account_namespace
    assert "paper" not in acceptance_campaign_id()
