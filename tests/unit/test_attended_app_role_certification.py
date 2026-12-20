"""Application-role certification. Real PostgreSQL runs only after campaign activation."""

from __future__ import annotations

from decimal import Decimal

import pytest

from migrations_dev.attended_app import (
    campaign_active,
    invocation_suffix,
    open_application_connection,
    real_acceptance_required,
    real_certification_gate,
)
from migrations_dev.attended_env import release_read_transaction
from migrations_dev.attended_plan import (
    ATTENDED_TEST_CAMPAIGN_AUTHORIZED,
    CAMPAIGN_ID,
    standing_deny_problem,
)
from migrations_dev.attended_runtime import close_role_connection
from migrations_dev.plan import (
    APPLICATION_ROLE,
    DATABASE_EXECUTION_EFFECTIVE,
    HEAD,
    REQUIRED_DATABASE,
    REQUIRED_SYSTEM_IDENTIFIER,
    STAGE_E_CERTIFIED,
)
from swingtrade.execution_ledger_paper import (  # type: ignore[import-untyped]
    AUTHORIZES_SUBMISSION,
    PaperIntent,
    claim_paper_attempt,
    confirm_paper_intent,
    record_paper_intent,
    record_paper_outcome,
)

REQUIRED_CHECKS = (
    "revision_0004",
    "five_expected_tables",
    "exact_grants",
    "test_database_denial",
    "committed_records",
    "fresh_connection_durability",
    "independent_paper_economic_identities",
    "distinct_client_order_id",
    "exclusive_attempt_ownership",
    "idempotent_replay",
    "rejection_and_unknown_handling",
    "monotonic_fills",
    "restart_recovery",
    "account_isolation",
    "campaign_isolation",
    "unrelated_row_preservation",
)
BINDING = "ab" * 32
ACCOUNT = "cd" * 32


def certification_status() -> str:
    if standing_deny_problem() is not None:
        return "STANDING_DENY"
    if DATABASE_EXECUTION_EFFECTIVE or STAGE_E_CERTIFIED:
        return "STANDING_DENY"
    if ATTENDED_TEST_CAMPAIGN_AUTHORIZED:
        return "PUBLICATION_EXECUTION_REJECTED"
    return real_certification_gate()


def _require_real_acceptance() -> None:
    status = certification_status()
    if status == "CAMPAIGN_ACTIVE":
        return
    classification = f"NOT_RUN:{status}"
    if real_acceptance_required():
        pytest.fail(classification)
    pytest.skip(classification)


def _intent(suffix: str, account: str = ACCOUNT) -> PaperIntent:
    token = invocation_suffix()
    return PaperIntent(
        intent_id=f"attndcert{suffix}{token}",
        decision_id=f"attnddec{suffix}{token}",
        instrument_id=f"attndins{suffix}{token}",
        symbol="AAPL",
        side="BUY",
        quantity=Decimal("2"),
        limit_price=Decimal("10.50"),
        client_order_id=f"attndcli{suffix}{token}",
        campaign_id="lane4attnd01",
        campaign_binding=BINDING,
        account_namespace="paperacct",
        account_binding=account,
        session_id="attndsess01",
        daily_risk_id="attndrisk01",
        correlation_id=f"attndcor{suffix}{token}",
        environment="alpaca_paper",
    )


def test_certification_harness_stays_closed_without_real_execution() -> None:
    assert HEAD == "0004_instruction_receipts"
    assert APPLICATION_ROLE == "swingtrade_app"
    assert REQUIRED_DATABASE == "swingtrade_receipt_dev"
    assert REQUIRED_SYSTEM_IDENTIFIER == 7707684291752896980
    assert CAMPAIGN_ID == "LANE4ATTND01"
    assert len(REQUIRED_CHECKS) == 16
    assert AUTHORIZES_SUBMISSION is False
    if not campaign_active():
        assert certification_status() == "REAL_POSTGRESQL_NOT_AUTHORIZED"


def test_real_application_role_certification() -> None:
    _require_real_acceptance()
    from migrations_dev.attended_app import application_password
    from migrations_dev.env import (
        read_application_grants,
        read_inventory,
        read_test_database_connect,
    )
    from migrations_dev.plan import observed_application_grant_problem

    password = application_password()
    first = open_application_connection(password)
    second = None
    token = invocation_suffix()
    try:
        inventory = read_inventory(first)
        assert inventory.revision == HEAD
        grants = read_application_grants(first)
        assert observed_application_grant_problem(grants) is None
        assert read_test_database_connect(first) is False
        release_read_transaction(first)
        intent_a = _intent("aaaa")
        intent_b = _intent("bbbb", account="ef" * 32)
        transaction = first.begin()  # type: ignore[attr-defined]
        recorded_a = record_paper_intent(first, intent_a, event_id=f"attndevt01{token}")
        recorded_b = record_paper_intent(first, intent_b, event_id=f"attndevt02{token}")
        replay = record_paper_intent(first, intent_a, event_id=f"attndevt03{token}")
        claim_paper_attempt(first, intent_a.intent_id, event_id=f"attndevt04{token}")
        record_paper_outcome(
            first, intent_a.intent_id, "UNKNOWN", event_id=f"attndevt05{token}"
        )
        filled = record_paper_outcome(
            first,
            intent_a.intent_id,
            "FILL",
            event_id=f"attndevt06{token}",
            fill_quantity=Decimal("1"),
        )
        replayed_fill = record_paper_outcome(
            first,
            intent_a.intent_id,
            "FILL",
            event_id=f"attndevt07{token}",
            fill_quantity=Decimal("1"),
        )
        assert filled.outcome == "FILL"
        assert replayed_fill.inserted is False
        transaction.commit()
        assert recorded_a.inserted is True
        assert recorded_b.inserted is True
        assert recorded_a.client_order_id != recorded_b.client_order_id
        assert replay.inserted is False
        second = open_application_connection(password)
        release_read_transaction(second)
        confirm = second.begin()  # type: ignore[attr-defined]
        durable = confirm_paper_intent(second, intent_a.intent_id, recorded_a.digest)
        confirm.rollback()
        assert durable.intent_id == intent_a.intent_id
        assert durable.authorizes_submission is False
        release_read_transaction(second)
        replay_confirm = second.begin()  # type: ignore[attr-defined]
        replayed = confirm_paper_intent(second, intent_a.intent_id, recorded_a.digest)
        replay_confirm.rollback()
        assert replayed.intent_id == intent_a.intent_id
    finally:
        close_role_connection(first)
        close_role_connection(second)
        password = ""
