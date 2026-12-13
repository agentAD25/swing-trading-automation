"""Attended PAPER writer certification for one isolated receipt-test sitting.

A skip is NOT_RUN. This module does not migrate, grant privileges, delete
rows, or open any target other than 127.0.0.1 port 5433.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Protocol

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, Connection, Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool

from swingtrade.execution_ledger import LedgerConflict
from swingtrade.execution_ledger_paper import (
    AUTHORIZED_ENVIRONMENT,
    PaperIntent,
    claim_paper_attempt,
    confirm_paper_intent,
    paper_counters,
    record_paper_intent,
    record_paper_outcome,
    record_paper_submission,
)

CAMPAIGN = "LANE4_PAPER_POSTGRES_CERT_20261213_R1"
GRANT = "SWINGTRADE_PAPER_CERT_GRANT"
PASSWORD = "SWINGTRADE_APP_PASSWORD"
HOST = "127.0.0.1"
PORT = 5433
DATABASE = "swingtrade_receipt_test"
ROLE = "swingtrade_app"
SCHEMA = "0004_instruction_receipts"
SYSTEM_IDENTIFIER = "7707684291752896980"
PREFIX = "paper_cert_"
DEDICATED_DATA = Path(r"D:\SwingTrade\PostgreSQL16\data")
PROTECTED_DATA = Path(r"C:\Program Files\PostgreSQL\16\data")
CONTROLDATA = Path(r"C:\Program Files\PostgreSQL\16\bin\pg_controldata.exe")
ROOT = Path(__file__).resolve().parents[2]
WRITER_BLOBS = {
    "src/swingtrade/domain.py": "20cd4c3b8659bb1e7e31637c984127a0c60cfa26",
    "src/swingtrade/persistence.py": "6ad3228ac50451e03bc117b49d99f549c69a7204",
    "src/swingtrade/execution_ledger_paper.py": "bb8d4136f9b5616c81af75a359d6ead6f8cca8d2",
}
TABLES = ("order_intents", "domain_events", "idempotency_records", "outbox_items")
BINDING = "ab" * 32
ACCOUNT = "cd" * 32
NOT_RUN = "PAPER PostgreSQL certification is NOT_RUN until the attended grant is set"


class CertStop(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _authorized() -> bool:
    return os.getenv(GRANT) == CAMPAIGN and bool(os.getenv(PASSWORD))


pytestmark = pytest.mark.skipif(not _authorized(), reason=NOT_RUN)


def git_blob(path: Path) -> str:
    payload = path.read_bytes()
    header = f"blob {len(payload)}\0".encode("ascii")
    return hashlib.sha1(header + payload).hexdigest()


def source_identity_problem(root: Path) -> str | None:
    for name, expected in WRITER_BLOBS.items():
        if git_blob(root / name) != expected:
            return "SOURCE_IDENTITY_MISMATCH"
    return None


def target_problem(host: str, port: int, database: str, user: str) -> str | None:
    if host != HOST or port != PORT or database != DATABASE or user != ROLE:
        return "TARGET_REFUSED"
    if port == 5432 or database != "swingtrade_receipt_test":
        return "TARGET_REFUSED"
    return None


def local_system_identifier(executable: Path, data_dir: Path) -> str:
    if data_dir.resolve() == PROTECTED_DATA.resolve():
        raise CertStop("PROTECTED_CLUSTER_REFUSED")
    completed = subprocess.run(
        [str(executable), str(data_dir)],
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        raise CertStop("LOCAL_IDENTITY_UNAVAILABLE")
    for line in completed.stdout.splitlines():
        if line.startswith("Database system identifier:"):
            return line.split(":", 1)[1].strip()
    raise CertStop("LOCAL_IDENTITY_UNAVAILABLE")


def _intent(intent_id: str, **overrides: object) -> PaperIntent:
    values: dict[str, object] = {
        "intent_id": intent_id,
        "decision_id": "paper_cert_decision01",
        "instrument_id": "paper_cert_instrument",
        "symbol": "AAPL",
        "side": "BUY",
        "quantity": Decimal("1"),
        "limit_price": Decimal("10"),
        "client_order_id": "paper_cert_client_001",
        "campaign_id": "paper_cert_campaign01",
        "campaign_binding": BINDING,
        "account_namespace": "paper_cert_account_01",
        "account_binding": ACCOUNT,
        "session_id": "paper_cert_session_01",
        "daily_risk_id": "paper_cert_risk_0001",
        "correlation_id": "paper_cert_corr_0001",
        "environment": AUTHORIZED_ENVIRONMENT,
    }
    values.update(overrides)
    return PaperIntent(**values)  # type: ignore[arg-type]


class _Transaction(Protocol):
    def commit(self) -> None: ...

    def rollback(self) -> None: ...


@dataclass
class Sitting:
    connection: Connection
    transaction: _Transaction
    engine: Engine


@contextmanager
def _sitting() -> Iterator[Sitting]:
    problem = target_problem(HOST, PORT, DATABASE, ROLE)
    if problem is not None:
        raise CertStop(problem)
    password = os.environ[PASSWORD]
    engine = create_engine(
        URL.create(
            "postgresql+psycopg",
            username=ROLE,
            password=password,
            host=HOST,
            port=PORT,
            database=DATABASE,
        ),
        poolclass=NullPool,
        echo=False,
        connect_args={"connect_timeout": 5},
    )
    try:
        connection = engine.connect()
    except SQLAlchemyError as exc:
        engine.dispose()
        sqlstate = getattr(getattr(exc, "orig", None), "sqlstate", None)
        if sqlstate == "28P01":
            raise CertStop("AUTHENTICATION_FAILED") from None
        if sqlstate == "3D000":
            raise CertStop("DATABASE_ABSENT") from None
        raise CertStop("CONNECT_FAILED") from None
    transaction = connection.begin()
    try:
        _guard(connection)
        yield Sitting(connection, transaction, engine)
    except CertStop:
        transaction.rollback()
        raise
    finally:
        connection.close()
        engine.dispose()


def _guard(connection: Connection) -> None:
    if local_system_identifier(CONTROLDATA, DEDICATED_DATA) != SYSTEM_IDENTIFIER:
        raise CertStop("SYSTEM_IDENTIFIER_MISMATCH")
    if source_identity_problem(ROOT) is not None:
        raise CertStop("SOURCE_IDENTITY_MISMATCH")
    row = connection.execute(
        text(
            "SELECT current_user, session_user, current_database(), "
            "inet_server_addr()::text, inet_server_port()"
        )
    ).one()
    address = str(row[3])
    if (
        row[0] != ROLE
        or row[1] != ROLE
        or row[2] != DATABASE
        or not address.startswith("127.0.0.1")
        or int(row[4]) != PORT
    ):
        raise CertStop("SESSION_IDENTITY_MISMATCH")
    connection.execute(text("SET lock_timeout = '5s'"))
    connection.execute(text("SET statement_timeout = '15s'"))


def _preflight(connection: Connection) -> None:
    _guard(connection)
    try:
        version = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    except SQLAlchemyError:
        raise CertStop("SCHEMA_ABSENT") from None
    if version != SCHEMA:
        raise CertStop("SCHEMA_UNEXPECTED")
    for table in TABLES:
        present = connection.execute(
            text("SELECT to_regclass(:name) IS NOT NULL"),
            {"name": "public." + table},
        ).scalar_one()
        if present is not True:
            raise CertStop("TABLE_ABSENT")
        for privilege in ("SELECT", "INSERT"):
            allowed = connection.execute(
                text("SELECT has_table_privilege(current_user, :table, :privilege)"),
                {"table": "public." + table, "privilege": privilege},
            ).scalar_one()
            if allowed is not True:
                raise CertStop("PRIVILEGE_ABSENT")
    collision = connection.execute(
        text("SELECT count(*) FROM order_intents WHERE starts_with(intent_id, :prefix)"),
        {"prefix": PREFIX},
    ).scalar_one()
    if int(collision) != 0:
        raise CertStop("IDENTITY_COLLISION")


def _unrelated(connection: Connection) -> int:
    counted = connection.execute(
        text("SELECT count(*) FROM order_intents WHERE NOT starts_with(intent_id, :prefix)"),
        {"prefix": PREFIX},
    ).scalar_one()
    return int(counted)


def _negative(connection: Connection, statement: str) -> str:
    savepoint = connection.begin_nested()
    try:
        connection.execute(text(statement))
    except SQLAlchemyError:
        savepoint.rollback()
        return "REJECTED"
    savepoint.rollback()
    return "PERMITTED"


def test_paper_postgres_certification_sitting() -> None:
    used: set[str] = set()

    def claim_id(intent_id: str) -> str:
        if not intent_id.startswith(PREFIX) or intent_id in used or len(used) >= 8:
            raise CertStop("INTENT_BUDGET")
        used.add(intent_id)
        return intent_id

    try:
        with _sitting() as sitting:
            _preflight(sitting.connection)
            preserved = _unrelated(sitting.connection)
            intent = _intent(claim_id("paper_cert_intent_01"))
            first = record_paper_intent(
                sitting.connection, intent, event_id="paper_cert_event_0001"
            )
            replay = record_paper_intent(
                sitting.connection, intent, event_id="paper_cert_event_0001"
            )
            if not first.inserted or replay.inserted or first.authorizes_submission:
                raise CertStop("ADMISSION_FAILED")
            with pytest.raises(LedgerConflict):
                record_paper_intent(
                    sitting.connection,
                    _intent("paper_cert_intent_01", quantity=Decimal("2")),
                    event_id="paper_cert_event_0002",
                )
            counts = paper_counters(
                sitting.connection,
                "paper_cert_campaign01",
                "paper_cert_session_01",
                "paper_cert_risk_0001",
            )
            if counts != {
                "admissions": 1,
                "exclusive_attempts": 0,
                "submissions": 0,
                "fills": 0,
            }:
                raise CertStop("COUNTER_FAILED")
            sitting.transaction.commit()
            digest = first.digest
        with _sitting() as fresh:
            confirmed = confirm_paper_intent(fresh.connection, "paper_cert_intent_01", digest)
            if confirmed.inserted or confirmed.authorizes_submission:
                raise CertStop("FRESH_CONFIRM_FAILED")
            fresh.transaction.rollback()
        with _sitting() as sitting:
            with pytest.raises(LedgerConflict):
                record_paper_intent(
                    sitting.connection,
                    _intent(
                        claim_id("paper_cert_intent_02"),
                        campaign_id="paper_cert_campaign02",
                    ),
                    event_id="paper_cert_event_0003",
                )
            with pytest.raises(LedgerConflict):
                record_paper_intent(
                    sitting.connection,
                    _intent(
                        claim_id("paper_cert_intent_03"),
                        client_order_id="paper_cert_client_003",
                    ),
                    event_id="paper_cert_event_0004",
                    admission_ceiling=1,
                )
            sitting.transaction.commit()
        _one_winner(
            lambda slot, barrier: _claim_once(slot, barrier),
        )
        _one_winner(
            lambda slot, barrier: _submit_once(slot, barrier),
        )
        with _sitting() as sitting:
            replay_attempt = claim_paper_attempt(
                sitting.connection,
                "paper_cert_intent_01",
                event_id="paper_cert_event_0006",
            )
            replay_submission = record_paper_submission(
                sitting.connection,
                "paper_cert_intent_01",
                event_id="paper_cert_event_0008",
            )
            unknown = record_paper_outcome(
                sitting.connection,
                "paper_cert_intent_01",
                "UNKNOWN",
                event_id="paper_cert_event_0014",
            )
            filled = record_paper_outcome(
                sitting.connection,
                "paper_cert_intent_01",
                "FILL",
                event_id="paper_cert_event_0009",
                fill_quantity=Decimal("1"),
            )
            duplicate = record_paper_outcome(
                sitting.connection,
                "paper_cert_intent_01",
                "FILL",
                event_id="paper_cert_event_0010",
                fill_quantity=Decimal("1"),
            )
            with pytest.raises(LedgerConflict):
                record_paper_outcome(
                    sitting.connection,
                    "paper_cert_intent_01",
                    "FILL",
                    event_id="paper_cert_event_0011",
                    fill_quantity=Decimal("2"),
                )
            if (
                replay_attempt.inserted
                or replay_submission.inserted
                or unknown.outcome != "UNKNOWN"
                or not filled.inserted
                or duplicate.inserted
                or filled.authorizes_submission
            ):
                raise CertStop("OUTCOME_FAILED")
            sitting.transaction.commit()
        with _sitting() as fresh:
            confirmed = confirm_paper_intent(fresh.connection, "paper_cert_intent_01", digest)
            if confirmed.outcome != "FILL" or confirmed.authorizes_submission:
                raise CertStop("UNKNOWN_OR_FILL_NOT_DURABLE")
            counts = paper_counters(
                fresh.connection,
                "paper_cert_campaign01",
                "paper_cert_session_01",
                "paper_cert_risk_0001",
            )
            if counts["admissions"] != 1 or counts["exclusive_attempts"] != 1:
                raise CertStop("COUNTER_FAILED")
            if counts["submissions"] != 1 or counts["fills"] != 1:
                raise CertStop("COUNTER_FAILED")
            fresh.transaction.rollback()
        with _sitting() as sitting:
            record_paper_intent(
                sitting.connection,
                _intent(
                    claim_id("paper_cert_intent_04"),
                    campaign_id="paper_cert_campaign04",
                    client_order_id="paper_cert_client_004",
                ),
                event_id="paper_cert_event_0012",
            )
            sitting.transaction.rollback()
        with _sitting() as fresh:
            visible = fresh.connection.execute(
                text("SELECT count(*) FROM order_intents WHERE intent_id = :intent_id"),
                {"intent_id": "paper_cert_intent_04"},
            ).scalar_one()
            if int(visible) != 0:
                raise CertStop("ROLLBACK_VISIBLE")
            fresh.transaction.rollback()
        _concurrency(claim_id)
        with _sitting() as sitting:
            if (
                _negative(
                    sitting.connection,
                    "UPDATE idempotency_records SET input_digest = input_digest "
                    "WHERE starts_with(key, 'paper_cert_missing')",
                )
                != "REJECTED"
            ):
                raise CertStop("LEAST_PRIVILEGE_FAIL")
            if (
                _negative(
                    sitting.connection,
                    "DELETE FROM order_intents WHERE intent_id = 'paper_cert_intent_01' AND false",
                )
                != "REJECTED"
            ):
                raise CertStop("LEAST_PRIVILEGE_FAIL")
            if (
                _negative(
                    sitting.connection,
                    "CREATE TABLE public.paper_cert_forbidden (id integer)",
                )
                != "REJECTED"
            ):
                raise CertStop("LEAST_PRIVILEGE_FAIL")
            if _unrelated(sitting.connection) != preserved:
                raise CertStop("UNRELATED_ROW_CHANGED")
            sitting.transaction.rollback()
    except CertStop as stopped:
        pytest.fail(stopped.code)


def _one_winner(worker: object) -> None:
    barrier = threading.Barrier(2)
    results: list[object] = []
    errors: list[BaseException] = []

    def run(slot: int) -> None:
        try:
            results.append(worker(slot, barrier))  # type: ignore[operator]
        except LedgerConflict:
            results.append("conflict")
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=run, args=(slot,)) for slot in (0, 1)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)
    if errors or len(results) != 2 or results.count(True) != 1:
        raise CertStop("CONCURRENCY_AMBIGUOUS")


def _claim_once(slot: int, barrier: threading.Barrier) -> bool:
    with _sitting() as sitting:
        barrier.wait(timeout=10)
        admission = claim_paper_attempt(
            sitting.connection,
            "paper_cert_intent_01",
            event_id=f"paper_cert_event_010{slot}",
        )
        sitting.transaction.commit()
        return admission.inserted


def _submit_once(slot: int, barrier: threading.Barrier) -> bool:
    with _sitting() as sitting:
        barrier.wait(timeout=10)
        admission = record_paper_submission(
            sitting.connection,
            "paper_cert_intent_01",
            event_id=f"paper_cert_event_011{slot}",
        )
        sitting.transaction.commit()
        return admission.inserted


def _concurrency(claim_id: object) -> None:
    conflict_id = claim_id("paper_cert_intent_05")  # type: ignore[operator]
    identical_id = claim_id("paper_cert_intent_06")  # type: ignore[operator]
    left = claim_id("paper_cert_intent_07")  # type: ignore[operator]
    right = claim_id("paper_cert_intent_08")  # type: ignore[operator]

    def conflicting(slot: int, barrier: threading.Barrier) -> bool:
        with _sitting() as sitting:
            barrier.wait(timeout=10)
            admission = record_paper_intent(
                sitting.connection,
                _intent(
                    conflict_id,
                    campaign_id="paper_cert_campaign05",
                    client_order_id="paper_cert_client_005",
                    quantity=Decimal("1") if slot == 0 else Decimal("2"),
                ),
                event_id="paper_cert_event_0013",
            )
            sitting.transaction.commit()
            return admission.inserted

    def identical(slot: int, barrier: threading.Barrier) -> bool:
        del slot
        with _sitting() as sitting:
            barrier.wait(timeout=10)
            admission = record_paper_intent(
                sitting.connection,
                _intent(
                    identical_id,
                    campaign_id="paper_cert_campaign06",
                    client_order_id="paper_cert_client_006",
                ),
                event_id="paper_cert_event_0020",
            )
            sitting.transaction.commit()
            return admission.inserted

    def limited(slot: int, barrier: threading.Barrier) -> bool:
        intent_id = left if slot == 0 else right
        client = "paper_cert_client_007" if slot == 0 else "paper_cert_client_008"
        with _sitting() as sitting:
            barrier.wait(timeout=10)
            record_paper_intent(
                sitting.connection,
                _intent(
                    intent_id,
                    campaign_id="paper_cert_campaign03",
                    client_order_id=client,
                ),
                event_id="paper_cert_event_0021" if slot == 0 else "paper_cert_event_0022",
                admission_ceiling=1,
            )
            sitting.transaction.commit()
            return True

    _one_winner(conflicting)
    _one_winner(identical)
    _one_winner(limited)
