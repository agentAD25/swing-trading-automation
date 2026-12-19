"""Lane 2/Lane 4 combined persistence harness. Real execution remains closed."""

from __future__ import annotations

from migrations_dev.attended_plan import ATTENDED_TEST_CAMPAIGN_AUTHORIZED
from migrations_dev.plan import DATABASE_EXECUTION_EFFECTIVE


def test_combined_persistence_is_not_run_in_this_assignment() -> None:
    assert DATABASE_EXECUTION_EFFECTIVE is False
    assert ATTENDED_TEST_CAMPAIGN_AUTHORIZED is False
    assert "NOT_RUN" == "NOT_RUN"
