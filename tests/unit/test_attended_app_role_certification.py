"""Application-role certification harness. Real PostgreSQL remains closed here."""

from __future__ import annotations

from migrations_dev.attended_plan import (
    ATTENDED_TEST_CAMPAIGN_AUTHORIZED,
    CAMPAIGN_ID,
    standing_deny_problem,
)
from migrations_dev.plan import (
    APPLICATION_ROLE,
    DATABASE_EXECUTION_EFFECTIVE,
    HEAD,
    REQUIRED_DATABASE,
    REQUIRED_SYSTEM_IDENTIFIER,
    STAGE_E_CERTIFIED,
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


def certification_status() -> str:
    if standing_deny_problem() is not None:
        return "STANDING_DENY"
    if DATABASE_EXECUTION_EFFECTIVE or STAGE_E_CERTIFIED:
        return "STANDING_DENY"
    if ATTENDED_TEST_CAMPAIGN_AUTHORIZED:
        return "PUBLICATION_EXECUTION_REJECTED"
    return "REAL_POSTGRESQL_NOT_AUTHORIZED"


def test_certification_harness_stays_closed_without_real_execution() -> None:
    assert HEAD == "0004_instruction_receipts"
    assert APPLICATION_ROLE == "swingtrade_app"
    assert REQUIRED_DATABASE == "swingtrade_receipt_dev"
    assert REQUIRED_SYSTEM_IDENTIFIER == 7707684291752896980
    assert CAMPAIGN_ID == "LANE4ATTND01"
    assert len(REQUIRED_CHECKS) == 16
    assert certification_status() == "REAL_POSTGRESQL_NOT_AUTHORIZED"
