"""Restart and restricted-role receipt checks.

These tests are not ordinary integration tests. They stay skipped unless a
separate attended grant names them. They do not start PostgreSQL, stop a
service, grant privileges, or run Alembic.
"""

from __future__ import annotations

import os

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine.url import make_url
from sqlalchemy.pool import NullPool

from swingtrade.instruction_receipt import ReceiptStoreUnavailable
from swingtrade.postgres_receipt_store import PostgresReceiptStore
from tests.integration.postgres_receipt_support import (
    DIGEST_A,
    RESTART_GRANT,
    RESTART_NOT_RUN,
    RESTRICTED_URL,
    ROLE_GRANT,
    ROLE_NOT_RUN,
    delete_key,
    fetch_row,
    open_engine,
    receipt,
)

RESTART_KEY = "<restart-receipt@example.invalid>"


@pytest.mark.skipif(os.getenv(RESTART_GRANT) != "1", reason=RESTART_NOT_RUN)
def test_committed_receipt_survives_an_attended_restart() -> None:
    phase = os.getenv("SWINGTRADE_RECEIPT_RESTART_PHASE")
    if phase not in {"write", "read"}:
        pytest.skip(
            "Set SWINGTRADE_RECEIPT_RESTART_PHASE to write or read around an "
            "attended service restart. This test does not start PostgreSQL."
        )
    engine = open_engine()
    try:
        if phase == "write":
            stored = receipt(RESTART_KEY)
            with engine.connect() as connection:
                transaction = connection.begin()
                inserted = PostgresReceiptStore(connection).compare_and_insert(RESTART_KEY, stored)
                assert inserted is None
                transaction.commit()
            return
        with engine.connect() as connection:
            row = fetch_row(connection, RESTART_KEY)
        assert row is not None
        assert row["content_digest"] == DIGEST_A
        delete_key(engine, RESTART_KEY)
    finally:
        engine.dispose()


@pytest.mark.skipif(
    os.getenv(ROLE_GRANT) != "1" or not os.getenv(RESTRICTED_URL),
    reason=ROLE_NOT_RUN,
)
def test_restricted_role_cannot_insert_a_receipt() -> None:
    parsed = make_url(os.environ[RESTRICTED_URL])
    if (
        parsed.drivername != "postgresql+psycopg"
        or parsed.host != "127.0.0.1"
        or parsed.port != 5433
        or parsed.database != "swingtrade_receipt_test"
        or parsed.username in {None, "swingtrade_migrator"}
    ):
        pytest.fail("restricted-role test refused an unapproved PostgreSQL target")
    engine = create_engine(os.environ[RESTRICTED_URL], poolclass=NullPool, echo=False)
    try:
        try:
            connection = engine.connect()
        except Exception:
            pytest.fail("restricted-role connection failed")
        transaction = None
        try:
            transaction = connection.begin()
            identity = connection.execute(
                text(
                    "SELECT current_user, "
                    "(SELECT rolsuper FROM pg_roles WHERE rolname = current_user)"
                )
            ).one()
            if identity[0] == "swingtrade_migrator" or identity[1] is not False:
                pytest.fail("restricted-role test refused a privileged role")
            present = connection.execute(
                text("SELECT to_regclass('public.instruction_receipts')")
            ).scalar()
            if present is None:
                pytest.skip(
                    "instruction_receipts is absent because revision 0004 has not been applied"
                )
            stored = receipt("<restricted-role@example.invalid>")
            with pytest.raises(ReceiptStoreUnavailable) as caught:
                PostgresReceiptStore(connection).compare_and_insert(stored.receipt_key, stored)
            assert str(caught.value) == "RECEIPT_STORE_UNAVAILABLE"
            assert caught.value.__cause__ is None
        finally:
            if transaction is not None:
                transaction.rollback()
            connection.close()
    finally:
        engine.dispose()
