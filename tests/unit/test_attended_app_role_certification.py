"""Application-role certification. Real PostgreSQL runs only after campaign activation."""

from __future__ import annotations

from decimal import Decimal

from migrations_dev.attended_app import (
    campaign_active,
    open_application_connection,
    real_certification_gate,
)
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


def _intent(suffix: str, account: str = ACCOUNT) -> PaperIntent:
    return PaperIntent(
        intent_id=f"attndcert{suffix}",
        decision_id=f"attnddec{suffix}",
        instrument_id=f"attndins{suffix}",
        symbol="AAPL",
        side="BUY",
        quantity=Decimal("2"),
        limit_price=Decimal("10.50"),
        client_order_id=f"attndcli{suffix}",
        campaign_id="lane4attnd01",
        campaign_binding=BINDING,
        account_namespace="paperacct",
        account_binding=account,
        session_id="attndsess01",
        daily_risk_id="attndrisk01",
        correlation_id=f"attndcor{suffix}",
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
    if not campaign_active():
        assert certification_status() == "REAL_POSTGRESQL_NOT_AUTHORIZED"
        return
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
    try:
        inventory = read_inventory(first)
        assert inventory.revision == HEAD
        grants = read_application_grants(first)
        assert observed_application_grant_problem(grants) is None
        assert read_test_database_connect(first) is False
        intent_a = _intent("aaaa")
        intent_b = _intent("bbbb", account="ef" * 32)
        transaction = first.begin()  # type: ignore[attr-defined]
        recorded_a = record_paper_intent(first, intent_a, event_id="attndevt01")
        recorded_b = record_paper_intent(first, intent_b, event_id="attndevt02")
        replay = record_paper_intent(first, intent_a, event_id="attndevt03")
        claim_paper_attempt(first, intent_a.intent_id, event_id="attndevt04")
        record_paper_outcome(first, intent_a.intent_id, "UNKNOWN", event_id="attndevt05")
        record_paper_outcome(
            first,
            intent_a.intent_id,
            "FILL",
            event_id="attndevt06",
            fill_quantity=Decimal("1"),
        )
        record_paper_outcome(
            first,
            intent_a.intent_id,
            "FILL",
            event_id="attndevt07",
            fill_quantity=Decimal("2"),
        )
        transaction.commit()
        assert recorded_a.client_order_id != recorded_b.client_order_id
        assert replay.inserted is False
        second = open_application_connection(password)
        confirm = second.begin()  # type: ignore[attr-defined]
        durable = confirm_paper_intent(second, intent_a.intent_id, recorded_a.digest)
        confirm.rollback()
        assert durable.intent_id == intent_a.intent_id
        assert durable.authorizes_submission is False
    finally:
        close_role_connection(first)
        close_role_connection(second)
        password = ""
