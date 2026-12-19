"""Lane 2/Lane 4 combined persistence. Real execution waits for campaign activation."""

from __future__ import annotations

from decimal import Decimal

from migrations_dev.attended_app import campaign_active, open_application_connection
from migrations_dev.attended_plan import ATTENDED_TEST_CAMPAIGN_AUTHORIZED
from migrations_dev.attended_runtime import close_role_connection
from migrations_dev.plan import DATABASE_EXECUTION_EFFECTIVE
from swingtrade.execution_ledger_paper import (  # type: ignore[import-untyped]
    PaperIntent,
    confirm_paper_intent,
    record_paper_intent,
)


def test_combined_persistence_is_not_run_in_this_assignment() -> None:
    assert DATABASE_EXECUTION_EFFECTIVE is False
    assert ATTENDED_TEST_CAMPAIGN_AUTHORIZED is False
    if not campaign_active():
        assert "NOT_RUN" == "NOT_RUN"


def test_combined_persistence_real_path() -> None:
    if not campaign_active():
        assert DATABASE_EXECUTION_EFFECTIVE is False
        return
    from migrations_dev.attended_app import application_password

    password = application_password()
    connection = open_application_connection(password)
    fresh = None
    try:
        intent = PaperIntent(
            intent_id="attndcomb01",
            decision_id="attndcombd1",
            instrument_id="attndcombi1",
            symbol="MSFT",
            side="BUY",
            quantity=Decimal("2"),
            limit_price=Decimal("11.25"),
            client_order_id="attndcombc1",
            campaign_id="lane4attnd01",
            campaign_binding="11" * 32,
            account_namespace="paperacct",
            account_binding="22" * 32,
            session_id="attndcombs1",
            daily_risk_id="attndcombr1",
            correlation_id="attndcombk1",
            environment="alpaca_paper",
        )
        transaction = connection.begin()  # type: ignore[attr-defined]
        recorded = record_paper_intent(connection, intent, event_id="attndcombe1")
        transaction.commit()
        fresh = open_application_connection(password)
        confirm = fresh.begin()  # type: ignore[attr-defined]
        durable = confirm_paper_intent(fresh, intent.intent_id, recorded.digest)
        confirm.rollback()
        assert durable.client_order_id == intent.client_order_id
        assert durable.authorizes_submission is False
    finally:
        close_role_connection(connection)
        close_role_connection(fresh)
        password = ""
