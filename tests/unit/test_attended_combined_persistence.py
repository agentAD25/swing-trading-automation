"""Lane 2/Lane 4 combined persistence. Real execution waits for campaign activation."""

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
from migrations_dev.attended_plan import ATTENDED_TEST_CAMPAIGN_AUTHORIZED
from migrations_dev.attended_runtime import close_role_connection
from migrations_dev.plan import DATABASE_EXECUTION_EFFECTIVE
from swingtrade.execution_ledger_paper import (  # type: ignore[import-untyped]
    PaperIntent,
    confirm_paper_intent,
    record_paper_intent,
)


def _require_real_acceptance() -> None:
    status = real_certification_gate()
    if status == "CAMPAIGN_ACTIVE":
        return
    classification = f"NOT_RUN:{status}"
    if real_acceptance_required():
        pytest.fail(classification)
    pytest.skip(classification)


def test_combined_persistence_is_not_run_in_this_assignment() -> None:
    assert DATABASE_EXECUTION_EFFECTIVE is False
    assert ATTENDED_TEST_CAMPAIGN_AUTHORIZED is False
    if not campaign_active():
        assert real_certification_gate() == "REAL_POSTGRESQL_NOT_AUTHORIZED"


def test_combined_persistence_real_path() -> None:
    _require_real_acceptance()
    from migrations_dev.attended_app import application_password

    password = application_password()
    connection = open_application_connection(password)
    fresh = None
    token = invocation_suffix()
    try:
        intent = PaperIntent(
            intent_id=f"attndcomb{token}",
            decision_id=f"attndcombd{token}",
            instrument_id=f"attndcombi{token}",
            symbol="MSFT",
            side="BUY",
            quantity=Decimal("2"),
            limit_price=Decimal("11.25"),
            client_order_id=f"attndcombc{token}",
            campaign_id="lane4attnd01",
            campaign_binding="11" * 32,
            account_namespace="paperacct",
            account_binding="22" * 32,
            session_id="attndcombs1",
            daily_risk_id="attndcombr1",
            correlation_id=f"attndcombk{token}",
            environment="alpaca_paper",
        )
        release_read_transaction(connection)
        transaction = connection.begin()  # type: ignore[attr-defined]
        recorded = record_paper_intent(connection, intent, event_id=f"attndcombe{token}")
        replay = record_paper_intent(connection, intent, event_id=f"attndcombr{token}")
        transaction.commit()
        assert recorded.inserted is True
        assert replay.inserted is False
        fresh = open_application_connection(password)
        release_read_transaction(fresh)
        confirm = fresh.begin()  # type: ignore[attr-defined]
        durable = confirm_paper_intent(fresh, intent.intent_id, recorded.digest)
        confirm.rollback()
        assert durable.client_order_id == intent.client_order_id
        assert durable.authorizes_submission is False
        assert durable.intent_id == intent.intent_id
    finally:
        close_role_connection(connection)
        close_role_connection(fresh)
        password = ""
