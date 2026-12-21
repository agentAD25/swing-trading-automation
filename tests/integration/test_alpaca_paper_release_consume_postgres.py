"""Durable release consume-once on real PostgreSQL. Stays NOT_RUN.

These cases use existing revision-0004 ``idempotency_records``. They skip
unless a distinct release-consume grant and receipt-test URL are present.
The final-writer consumer grant is not authorization for this sitting.
"""

from __future__ import annotations

import os
import threading
from uuid import uuid4

import pytest

from swingtrade.alpaca_paper_release_consume import (
    ReleaseBinding,
    confirm_release,
    consume_release,
    release_record_key,
)
from swingtrade.execution_ledger_paper import AUTHORIZED_ENVIRONMENT
from tests.integration.alpaca_paper_attempt_postgres import (
    URL_ENV,
    begin_read_committed,
    open_engine,
)
from tests.integration.lane2_acceptance_invocation import (
    acceptance_account_id,
    acceptance_campaign_id,
)

GRANT_ENV = "SWINGTRADE_LANE2_RELEASE_CONSUME_POSTGRES_GRANT"
AUTHORIZATION = "OPERATOR_LANE2_RELEASE_CONSUME_POSTGRES_TEST_ONLY_AUTHORIZED"
_NOT_RUN = (
    "NOT_RUN: durable release consume-once PostgreSQL acceptance requires "
    "SWINGTRADE_LANE2_RELEASE_CONSUME_POSTGRES_GRANT=1 and a receipt_test URL. "
    "REAL_POSTGRESQL_EXECUTION remains NOT_RUN."
)


def release_consume_live_requested() -> bool:
    return os.environ.get(GRANT_ENV) == "1" and bool(os.environ.get(URL_ENV))


pytestmark = pytest.mark.skipif(not release_consume_live_requested(), reason=_NOT_RUN)


def _binding(release_id: str, **overrides: str) -> ReleaseBinding:
    values = {
        "release_id": release_id,
        "environment": AUTHORIZED_ENVIRONMENT,
        "account_namespace": acceptance_account_id(),
        "campaign_id": acceptance_campaign_id(),
        "instruction_id": "direct_aapl_test_a",
        "economic_digest": "a" * 64,
        "intent_id": "intent1",
        "client_order_id": "client1",
        "attempt_id": "claim1",
    }
    values.update(overrides)
    return ReleaseBinding(**values)


def _open(engine: object) -> object:
    connection = engine.connect()  # type: ignore[attr-defined]
    begin_read_committed(connection)
    return connection


def _cleanup(engine: object, release_id: str) -> None:
    connection = engine.connect()  # type: ignore[attr-defined]
    try:
        connection.execute(
            __import__("sqlalchemy").text(
                "DELETE FROM idempotency_records WHERE key = :key"
            ),
            {"key": release_record_key(release_id)},
        )
        connection.commit()
    finally:
        connection.close()


def test_release_consume_first_and_independent_confirm() -> None:
    engine = open_engine()
    release_id = f"rel_{uuid4().hex[:12]}"
    binding = _binding(release_id)
    try:
        writer = _open(engine)
        try:
            first = consume_release(writer, binding)
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        reader = _open(engine)
        try:
            confirmed = confirm_release(reader, binding)
        finally:
            reader.close()  # type: ignore[attr-defined]
        assert first.inserted is True
        assert confirmed == "RELEASE_CONSUMED"
    finally:
        _cleanup(engine, release_id)
        engine.dispose()


def test_release_consume_replay_and_conflicts() -> None:
    engine = open_engine()
    release_id = f"rel_{uuid4().hex[:12]}"
    binding = _binding(release_id)
    try:
        writer = _open(engine)
        try:
            consume_release(writer, binding)
            writer.commit()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        reader = _open(engine)
        try:
            replay = consume_release(reader, binding)
            instruction = consume_release(
                reader, _binding(release_id, instruction_id="other")
            )
            digest = consume_release(
                reader, _binding(release_id, economic_digest="b" * 64)
            )
            account = consume_release(
                reader, _binding(release_id, account_namespace="other")
            )
            campaign = consume_release(reader, _binding(release_id, campaign_id="other"))
            intent = consume_release(reader, _binding(release_id, intent_id="intent2"))
            client = consume_release(
                reader, _binding(release_id, client_order_id="client2")
            )
            attempt = consume_release(reader, _binding(release_id, attempt_id="claim2"))
            assert release_record_key(release_id) == release_record_key(release_id)
        finally:
            reader.close()  # type: ignore[attr-defined]
        assert replay.reason == "OPERATIONAL_RELEASE_REPLAYED"
        assert instruction.reason == "RELEASE_INSTRUCTION_MISMATCH"
        assert digest.reason == "RELEASE_ECONOMICS_MISMATCH"
        assert account.reason == "RELEASE_ACCOUNT_MISMATCH"
        assert campaign.reason == "RELEASE_CAMPAIGN_MISMATCH"
        assert intent.reason == "RELEASE_INSTRUCTION_MISMATCH"
        assert client.reason == "BROKER_IDENTITY_MISMATCH"
        assert attempt.reason == "RELEASE_ATTEMPT_MISMATCH"
    finally:
        _cleanup(engine, release_id)
        engine.dispose()


def test_release_consume_rollback_and_uncertain_commit() -> None:
    engine = open_engine()
    release_id = f"rel_{uuid4().hex[:12]}"
    binding = _binding(release_id)
    try:
        writer = _open(engine)
        try:
            consume_release(writer, binding)
            writer.rollback()  # type: ignore[attr-defined]
        finally:
            writer.close()  # type: ignore[attr-defined]
        reader = _open(engine)
        try:
            assert confirm_release(reader, binding) == "COMMIT_UNCONFIRMED"
        finally:
            reader.close()  # type: ignore[attr-defined]
    finally:
        _cleanup(engine, release_id)
        engine.dispose()


def test_release_consume_concurrent_once() -> None:
    engine = open_engine()
    release_id = f"rel_{uuid4().hex[:12]}"
    binding = _binding(release_id)
    results: list[str] = []

    def worker() -> None:
        connection = _open(engine)
        try:
            outcome = consume_release(connection, binding)
            connection.commit()  # type: ignore[attr-defined]
            results.append(outcome.reason)
        finally:
            connection.close()  # type: ignore[attr-defined]

    try:
        threads = [threading.Thread(target=worker) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert results.count("RELEASE_CONSUMED") == 1
        assert results.count("OPERATIONAL_RELEASE_REPLAYED") == 3
    finally:
        _cleanup(engine, release_id)
        engine.dispose()
