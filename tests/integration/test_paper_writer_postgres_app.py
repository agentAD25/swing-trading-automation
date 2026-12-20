"""Attended PAPER writer certification for one application-role sitting.

A skip is NOT_RUN. This module does not migrate, grant privileges, delete
rows, or open swingtrade_receipt_test.
"""

from __future__ import annotations

import getpass
import hashlib
import os
import subprocess
import threading
from collections.abc import Callable, Iterator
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
    recover_paper_lifecycle,
)

CAMPAIGN = "LANE4_PAPER_APP_RUNTIME_20261221"
GRANT = "SWINGTRADE_PAPER_APP_GRANT"
HOST = "127.0.0.1"
PORT = 5433
DATABASE = "swingtrade_receipt_dev"
ROLE = "swingtrade_app"
SCHEMA = "0004_instruction_receipts"
SYSTEM_IDENTIFIER = "7707684291752896980"
PREFIX = "paper_app_"
DEDICATED_DATA = Path(r"D:\SwingTrade\PostgreSQL16\data")
PROTECTED_DATA = Path(r"C:\Program Files\PostgreSQL\16\data")
CONTROLDATA = Path(r"C:\Program Files\PostgreSQL\16\bin\pg_controldata.exe")
ROOT = Path(__file__).resolve().parents[2]
WRITER_BLOBS = {
    "src/swingtrade/domain.py": "20cd4c3b8659bb1e7e31637c984127a0c60cfa26",
    "src/swingtrade/persistence.py": "6ad3228ac50451e03bc117b49d99f549c69a7204",
    "src/swingtrade/execution_ledger_paper.py": "3f416c3945e72d12334bb8827e6a4f5a36a61b41",
}
TABLES = ("order_intents", "domain_events", "idempotency_records", "outbox_items")
OUTBOX_TABLE = "outbox_items"
VERSION_TABLE = "alembic_version"
AUTH_ATTEMPT_LIMIT = 3
TABLE_PRIVILEGES = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE")
REFUSED_ROLES = frozenset(
    {
        "postgres",
        "swingtrade_test_runner",
        "swingtrade_cluster_admin",
        "swingtrade_migrator",
    }
)
_OPEN = 0
_OPEN_GUARD = threading.Lock()
BINDING = "ab" * 32
ACCOUNT = "cd" * 32
NOT_RUN = "PAPER application-role certification is NOT_RUN until the attended grant is set"


class CertStop(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _authorized() -> bool:
    return os.getenv(GRANT) == CAMPAIGN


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
    if user in REFUSED_ROLES or user != ROLE:
        return "TARGET_REFUSED"
    if host != HOST or port != PORT or database != DATABASE:
        return "TARGET_REFUSED"
    if port == 5432 or database != "swingtrade_receipt_dev":
        return "TARGET_REFUSED"
    return None


def credential_problem(secret: str) -> str | None:
    if secret == "":
        return "CREDENTIALS_ABSENT"
    return None


def local_identity_problem(identifier: str) -> str | None:
    if identifier != SYSTEM_IDENTIFIER:
        return "LOCAL_IDENTIFIER_MISMATCH"
    return None


def connected_identity_problem(
    local_id: str, connected_id: str | None, *, unavailable: bool
) -> str | None:
    if local_id != SYSTEM_IDENTIFIER:
        return "LOCAL_IDENTIFIER_MISMATCH"
    if unavailable or connected_id is None or connected_id == "":
        return "SERVER_IDENTITY_UNAVAILABLE"
    if connected_id != local_id:
        return "CONNECTED_IDENTIFIER_MISMATCH"
    return None


def session_problem(
    current_user: str, session_user: str, database: str, address: str, port: int
) -> str | None:
    if (
        current_user != ROLE
        or session_user != ROLE
        or database != DATABASE
        or not address.startswith("127.0.0.1")
        or port != PORT
    ):
        return "SESSION_IDENTITY_MISMATCH"
    return None


def revision_problem(*, table_present: bool, unreadable: bool, version: str | None) -> str | None:
    if not table_present:
        return "SCHEMA_VERSION_TABLE_ABSENT"
    if unreadable:
        return "SCHEMA_VERSION_UNREADABLE"
    if version != SCHEMA:
        return "SCHEMA_VERSION_UNEXPECTED"
    return None


def privilege_problem(grants: dict[str, dict[str, bool]]) -> str | None:
    """Require the reviewed application matrix and refuse unauthorized rights.

    ``transition_outbox`` updates ``outbox_items.state``. That UPDATE is an
    accepted runtime requirement. UPDATE on the other ledger tables is excess.
    """

    for table in TABLES:
        held = grants.get(table, {})
        if held.get("SELECT") is not True or held.get("INSERT") is not True:
            return "PRIVILEGE_ABSENT"
        if held.get("DELETE") is True or held.get("TRUNCATE") is True:
            return "PRIVILEGE_EXCESS"
        if table == OUTBOX_TABLE:
            if held.get("UPDATE") is not True:
                return "PRIVILEGE_ABSENT"
        elif held.get("UPDATE") is True:
            return "PRIVILEGE_EXCESS"
    version = grants.get(VERSION_TABLE, {})
    if version.get("SELECT") is not True:
        return "PRIVILEGE_ABSENT"
    if (
        version.get("INSERT") is True
        or version.get("UPDATE") is True
        or version.get("DELETE") is True
        or version.get("TRUNCATE") is True
    ):
        return "PRIVILEGE_EXCESS"
    return None


def schema_privilege_problem(create_allowed: bool) -> str | None:
    if create_allowed:
        return "PRIVILEGE_EXCESS"
    return None


def collision_problem(count: int) -> str | None:
    if count != 0:
        return "IDENTITY_COLLISION"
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
        "decision_id": "paper_app_decision01",
        "instrument_id": "paper_app_instrument",
        "symbol": "AAPL",
        "side": "BUY",
        "quantity": Decimal("1"),
        "limit_price": Decimal("10"),
        "client_order_id": "paper_app_client_001",
        "campaign_id": "paper_app_campaign01",
        "campaign_binding": BINDING,
        "account_namespace": "paper_app_account_01",
        "account_binding": ACCOUNT,
        "session_id": "paper_app_session_01",
        "daily_risk_id": "paper_app_risk_0001",
        "correlation_id": "paper_app_corr_0001",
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


@dataclass
class _Attended:
    secret: str
    local_id: str


_ATTENDED: _Attended | None = None


def read_attended_secret(reader: Callable[[str], str] | None = None) -> str:
    prompt = getpass.getpass if reader is None else reader
    secret = prompt("swingtrade_app password: ")
    problem = credential_problem(secret)
    if problem is not None:
        raise CertStop(problem)
    return secret


def authentication_retry_problem(sqlstate: str | None, attempts_used: int) -> str | None:
    """A rejected password is not a synthetic certification attempt."""

    if sqlstate != "28P01":
        return None
    if attempts_used < AUTH_ATTEMPT_LIMIT:
        return "AUTHENTICATION_RETRY"
    return "AUTHENTICATION_FAILED"


def confirm_application_login(secret: str) -> None:
    """Read-only authentication. This does not admit a PAPER row."""

    problem = target_problem(HOST, PORT, DATABASE, ROLE)
    if problem is not None:
        raise CertStop(problem)
    engine = create_engine(
        URL.create(
            "postgresql+psycopg",
            username=ROLE,
            password=secret,
            host=HOST,
            port=PORT,
            database=DATABASE,
        ),
        poolclass=NullPool,
        echo=False,
        connect_args={"connect_timeout": 5},
    )
    connection: Connection | None = None
    try:
        connection = engine.connect()
        transaction = connection.begin()
        try:
            connection.execute(text("SET TRANSACTION READ ONLY"))
            row = connection.execute(
                text(
                    "SELECT current_user, session_user, current_database(), "
                    "inet_server_addr()::text, inet_server_port()"
                )
            ).one()
            session = session_problem(
                str(row[0]), str(row[1]), str(row[2]), str(row[3]), int(row[4])
            )
            if session is not None:
                raise CertStop(session)
        finally:
            transaction.rollback()
    except SQLAlchemyError as exc:
        sqlstate = getattr(getattr(exc, "orig", None), "sqlstate", None)
        if sqlstate == "28P01":
            raise CertStop("AUTHENTICATION_FAILED") from None
        if sqlstate == "3D000":
            raise CertStop("DATABASE_ABSENT") from None
        raise CertStop("CONNECT_FAILED") from None
    finally:
        if connection is not None:
            connection.close()
        engine.dispose()


def collect_attended_secret(
    reader: Callable[[str], str] | None = None,
    login: Callable[[str], None] | None = None,
) -> str:
    """Permit up to three attended attempts after an explicit auth rejection."""

    attempts = 0
    checker = confirm_application_login if login is None else login
    while True:
        secret = read_attended_secret(reader)
        attempts += 1
        try:
            checker(secret)
        except CertStop as stopped:
            retry = authentication_retry_problem(
                "28P01" if stopped.code == "AUTHENTICATION_FAILED" else None,
                attempts,
            )
            if retry == "AUTHENTICATION_RETRY":
                continue
            raise
        return secret


def _prepare_attended() -> None:
    global _ATTENDED
    local_id = local_system_identifier(CONTROLDATA, DEDICATED_DATA)
    problem = local_identity_problem(local_id)
    if problem is not None:
        raise CertStop(problem)
    _ATTENDED = _Attended(collect_attended_secret(), local_id)


def _reserve_connection() -> None:
    global _OPEN
    with _OPEN_GUARD:
        if _OPEN >= 4:
            raise CertStop("CONNECTION_BUDGET")
        _OPEN += 1


def _release_connection() -> None:
    global _OPEN
    with _OPEN_GUARD:
        if _OPEN > 0:
            _OPEN -= 1


@contextmanager
def _sitting() -> Iterator[Sitting]:
    problem = target_problem(HOST, PORT, DATABASE, ROLE)
    if problem is not None:
        raise CertStop(problem)
    attended = _ATTENDED
    if attended is None:
        raise CertStop("CREDENTIALS_ABSENT")
    password = attended.secret
    _reserve_connection()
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
    connection: Connection | None = None
    try:
        connection = engine.connect()
    except SQLAlchemyError as exc:
        engine.dispose()
        _release_connection()
        sqlstate = getattr(getattr(exc, "orig", None), "sqlstate", None)
        if sqlstate == "28P01":
            raise CertStop("AUTHENTICATION_FAILED") from None
        if sqlstate == "3D000":
            raise CertStop("DATABASE_ABSENT") from None
        raise CertStop("CONNECT_FAILED") from None
    transaction = connection.begin()
    try:
        _guard(connection, attended.local_id)
        yield Sitting(connection, transaction, engine)
    except CertStop:
        transaction.rollback()
        raise
    finally:
        if connection is not None:
            connection.close()
        engine.dispose()
        _release_connection()


def _sqlstate(exc: BaseException) -> str | None:
    state = getattr(exc, "sqlstate", None)
    if isinstance(state, str):
        return state
    nested = getattr(exc, "orig", None)
    state = getattr(nested, "sqlstate", None)
    if isinstance(state, str):
        return state
    return None


def _connected_system_identifier(connection: Connection) -> str:
    savepoint = connection.begin_nested()
    try:
        value = connection.execute(
            text("SELECT system_identifier::text FROM pg_control_system()")
        ).scalar_one()
    except SQLAlchemyError:
        savepoint.rollback()
        raise CertStop("SERVER_IDENTITY_UNAVAILABLE") from None
    savepoint.commit()
    if not isinstance(value, str) or value == "":
        raise CertStop("SERVER_IDENTITY_UNAVAILABLE")
    return value


def _guard(connection: Connection, local_id: str) -> None:
    if source_identity_problem(ROOT) is not None:
        raise CertStop("SOURCE_IDENTITY_MISMATCH")
    connected = _connected_system_identifier(connection)
    problem = connected_identity_problem(local_id, connected, unavailable=False)
    if problem is not None:
        raise CertStop(problem)
    row = connection.execute(
        text(
            "SELECT current_user, session_user, current_database(), "
            "inet_server_addr()::text, inet_server_port()"
        )
    ).one()
    session = session_problem(str(row[0]), str(row[1]), str(row[2]), str(row[3]), int(row[4]))
    if session is not None:
        raise CertStop(session)
    connection.execute(text("SET lock_timeout = '5s'"))
    connection.execute(text("SET statement_timeout = '15s'"))


def _revision(connection: Connection) -> None:
    present = connection.execute(
        text("SELECT to_regclass('public.alembic_version') IS NOT NULL")
    ).scalar_one()
    if present is not True:
        raise CertStop("SCHEMA_VERSION_TABLE_ABSENT")
    savepoint = connection.begin_nested()
    try:
        version = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    except SQLAlchemyError as exc:
        savepoint.rollback()
        if _sqlstate(exc) == "42P01":
            raise CertStop("SCHEMA_VERSION_TABLE_ABSENT") from None
        raise CertStop("SCHEMA_VERSION_UNREADABLE") from None
    savepoint.commit()
    problem = revision_problem(
        table_present=True,
        unreadable=False,
        version=version if isinstance(version, str) else None,
    )
    if problem is not None:
        raise CertStop(problem)


def _preflight(connection: Connection) -> None:
    _revision(connection)
    grants: dict[str, dict[str, bool]] = {}
    for table in (*TABLES, VERSION_TABLE):
        present = connection.execute(
            text("SELECT to_regclass(:name) IS NOT NULL"),
            {"name": "public." + table},
        ).scalar_one()
        if present is not True:
            raise CertStop("TABLE_ABSENT")
        grants[table] = {}
        for privilege in TABLE_PRIVILEGES:
            allowed = connection.execute(
                text("SELECT has_table_privilege(current_user, :table, :privilege)"),
                {"table": "public." + table, "privilege": privilege},
            ).scalar_one()
            grants[table][privilege] = allowed is True
    problem = privilege_problem(grants)
    if problem is not None:
        raise CertStop(problem)
    create_allowed = connection.execute(
        text("SELECT has_schema_privilege(current_user, 'public', 'CREATE')")
    ).scalar_one()
    schema_problem = schema_privilege_problem(create_allowed is True)
    if schema_problem is not None:
        raise CertStop(schema_problem)
    collision = connection.execute(
        text("SELECT count(*) FROM order_intents WHERE starts_with(intent_id, :prefix)"),
        {"prefix": PREFIX},
    ).scalar_one()
    collision_code = collision_problem(int(collision))
    if collision_code is not None:
        raise CertStop(collision_code)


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


def test_paper_app_runtime_sitting() -> None:
    used: set[str] = set()

    def claim_id(intent_id: str) -> str:
        if not intent_id.startswith(PREFIX) or intent_id in used or len(used) >= 9:
            raise CertStop("INTENT_BUDGET")
        used.add(intent_id)
        return intent_id

    try:
        _prepare_attended()
        with _sitting() as sitting:
            _preflight(sitting.connection)
            preserved = _unrelated(sitting.connection)
            intent = _intent(claim_id("paper_app_intent_01"))
            first = record_paper_intent(
                sitting.connection, intent, event_id="paper_app_event_0001"
            )
            replay = record_paper_intent(
                sitting.connection, intent, event_id="paper_app_event_0001"
            )
            if not first.inserted or replay.inserted or first.authorizes_submission:
                raise CertStop("ADMISSION_FAILED")
            with pytest.raises(LedgerConflict):
                record_paper_intent(
                    sitting.connection,
                    _intent("paper_app_intent_01", quantity=Decimal("2")),
                    event_id="paper_app_event_0002",
                )
            counts = paper_counters(
                sitting.connection,
                "paper_app_campaign01",
                "paper_app_session_01",
                "paper_app_risk_0001",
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
            confirmed = confirm_paper_intent(fresh.connection, "paper_app_intent_01", digest)
            if confirmed.inserted or confirmed.authorizes_submission:
                raise CertStop("FRESH_CONFIRM_FAILED")
            fresh.transaction.rollback()
        with _sitting() as sitting:
            with pytest.raises(LedgerConflict):
                record_paper_intent(
                    sitting.connection,
                    _intent(
                        claim_id("paper_app_intent_02"),
                        campaign_id="paper_app_campaign02",
                    ),
                    event_id="paper_app_event_0003",
                )
            with pytest.raises(LedgerConflict):
                record_paper_intent(
                    sitting.connection,
                    _intent(
                        claim_id("paper_app_intent_03"),
                        client_order_id="paper_app_client_003",
                    ),
                    event_id="paper_app_event_0004",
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
                "paper_app_intent_01",
                event_id="paper_app_event_0006",
            )
            replay_submission = record_paper_submission(
                sitting.connection,
                "paper_app_intent_01",
                event_id="paper_app_event_0008",
            )
            unknown = record_paper_outcome(
                sitting.connection,
                "paper_app_intent_01",
                "UNKNOWN",
                event_id="paper_app_event_0014",
            )
            filled = record_paper_outcome(
                sitting.connection,
                "paper_app_intent_01",
                "FILL",
                event_id="paper_app_event_0009",
                fill_quantity=Decimal("1"),
            )
            duplicate = record_paper_outcome(
                sitting.connection,
                "paper_app_intent_01",
                "FILL",
                event_id="paper_app_event_0010",
                fill_quantity=Decimal("1"),
            )
            with pytest.raises(LedgerConflict):
                record_paper_outcome(
                    sitting.connection,
                    "paper_app_intent_01",
                    "FILL",
                    event_id="paper_app_event_0011",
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
            confirmed = confirm_paper_intent(fresh.connection, "paper_app_intent_01", digest)
            if confirmed.outcome != "FILL" or confirmed.authorizes_submission:
                raise CertStop("UNKNOWN_OR_FILL_NOT_DURABLE")
            counts = paper_counters(
                fresh.connection,
                "paper_app_campaign01",
                "paper_app_session_01",
                "paper_app_risk_0001",
            )
            if counts["admissions"] != 1 or counts["exclusive_attempts"] != 1:
                raise CertStop("COUNTER_FAILED")
            if counts["submissions"] != 1 or counts["fills"] != 1:
                raise CertStop("COUNTER_FAILED")
            fresh.transaction.rollback()
        with _sitting() as sitting:
            second = record_paper_intent(
                sitting.connection,
                _intent(
                    claim_id("paper_app_intent_09"),
                    decision_id="paper_app_decision09",
                    instrument_id="paper_app_instr_09",
                    symbol="TESTB",
                    limit_price=Decimal("11"),
                    client_order_id="paper_app_client_009",
                    campaign_id="paper_app_campaign09",
                    campaign_binding="12" * 32,
                    session_id="paper_app_session_09",
                    daily_risk_id="paper_app_risk_0009",
                    correlation_id="paper_app_corr_0009",
                    source_fingerprint="34" * 32,
                ),
                event_id="paper_app_event_0030",
            )
            if not second.inserted or second.digest == digest or second.authorizes_submission:
                raise CertStop("SECOND_LIFECYCLE_FAILED")
            claim_paper_attempt(
                sitting.connection,
                "paper_app_intent_09",
                event_id="paper_app_event_0031",
            )
            record_paper_submission(
                sitting.connection,
                "paper_app_intent_09",
                event_id="paper_app_event_0032",
            )
            record_paper_outcome(
                sitting.connection,
                "paper_app_intent_09",
                "UNKNOWN",
                event_id="paper_app_event_0033",
                broker_status="unknown",
                observed_at="2026-12-21T15:02:00Z",
            )
            counts_a = paper_counters(
                sitting.connection,
                "paper_app_campaign01",
                "paper_app_session_01",
                "paper_app_risk_0001",
            )
            counts_b = paper_counters(
                sitting.connection,
                "paper_app_campaign09",
                "paper_app_session_09",
                "paper_app_risk_0009",
            )
            if counts_a["fills"] != 1 or counts_b["fills"] != 0:
                raise CertStop("COUNTER_CROSS_CONTAMINATION")
            if counts_b["admissions"] != 1 or counts_b["submissions"] != 1:
                raise CertStop("SECOND_COUNTER_FAILED")
            sitting.transaction.commit()
            second_digest = second.digest
        with _sitting() as fresh:
            recovered_a = recover_paper_lifecycle(fresh.connection, "paper_app_intent_01", digest)
            recovered_b = recover_paper_lifecycle(
                fresh.connection, "paper_app_intent_09", second_digest
            )
            if recovered_a.outcome != "FILL" or recovered_b.outcome != "UNKNOWN":
                raise CertStop("TWO_LIFECYCLE_RECOVERY_FAILED")
            if recovered_a.authorizes_submission or recovered_b.authorizes_submission:
                raise CertStop("TWO_LIFECYCLE_RECOVERY_FAILED")
            with pytest.raises(LedgerConflict):
                recover_paper_lifecycle(fresh.connection, "paper_app_intent_01", second_digest)
            fresh.transaction.rollback()
        with _sitting() as sitting:
            record_paper_intent(
                sitting.connection,
                _intent(
                    claim_id("paper_app_intent_04"),
                    campaign_id="paper_app_campaign04",
                    client_order_id="paper_app_client_004",
                ),
                event_id="paper_app_event_0012",
            )
            sitting.transaction.rollback()
        with _sitting() as fresh:
            visible = fresh.connection.execute(
                text("SELECT count(*) FROM order_intents WHERE intent_id = :intent_id"),
                {"intent_id": "paper_app_intent_04"},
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
                    "WHERE starts_with(key, 'paper_app_missing')",
                )
                != "REJECTED"
            ):
                raise CertStop("LEAST_PRIVILEGE_FAIL")
            if (
                _negative(
                    sitting.connection,
                    "DELETE FROM order_intents WHERE intent_id = 'paper_app_intent_01' AND false",
                )
                != "REJECTED"
            ):
                raise CertStop("LEAST_PRIVILEGE_FAIL")
            if (
                _negative(
                    sitting.connection,
                    "CREATE TABLE public.paper_app_forbidden (id integer)",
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
            "paper_app_intent_01",
            event_id=f"paper_app_event_010{slot}",
        )
        sitting.transaction.commit()
        return bool(admission.inserted)


def _submit_once(slot: int, barrier: threading.Barrier) -> bool:
    with _sitting() as sitting:
        barrier.wait(timeout=10)
        admission = record_paper_submission(
            sitting.connection,
            "paper_app_intent_01",
            event_id=f"paper_app_event_011{slot}",
        )
        sitting.transaction.commit()
        return bool(admission.inserted)


def _concurrency(claim_id: object) -> None:
    conflict_id = claim_id("paper_app_intent_05")  # type: ignore[operator]
    identical_id = claim_id("paper_app_intent_06")  # type: ignore[operator]
    left = claim_id("paper_app_intent_07")  # type: ignore[operator]
    right = claim_id("paper_app_intent_08")  # type: ignore[operator]

    def conflicting(slot: int, barrier: threading.Barrier) -> bool:
        with _sitting() as sitting:
            barrier.wait(timeout=10)
            admission = record_paper_intent(
                sitting.connection,
                _intent(
                    conflict_id,
                    campaign_id="paper_app_campaign05",
                    client_order_id="paper_app_client_005",
                    quantity=Decimal("1") if slot == 0 else Decimal("2"),
                ),
                event_id="paper_app_event_0013",
            )
            sitting.transaction.commit()
            return bool(admission.inserted)

    def identical(slot: int, barrier: threading.Barrier) -> bool:
        del slot
        with _sitting() as sitting:
            barrier.wait(timeout=10)
            admission = record_paper_intent(
                sitting.connection,
                _intent(
                    identical_id,
                    campaign_id="paper_app_campaign06",
                    client_order_id="paper_app_client_006",
                ),
                event_id="paper_app_event_0020",
            )
            sitting.transaction.commit()
            return bool(admission.inserted)

    def limited(slot: int, barrier: threading.Barrier) -> bool:
        intent_id = left if slot == 0 else right
        client = "paper_app_client_007" if slot == 0 else "paper_app_client_008"
        with _sitting() as sitting:
            barrier.wait(timeout=10)
            record_paper_intent(
                sitting.connection,
                _intent(
                    intent_id,
                    campaign_id="paper_app_campaign03",
                    client_order_id=client,
                ),
                event_id="paper_app_event_0021" if slot == 0 else "paper_app_event_0022",
                admission_ceiling=1,
            )
            sitting.transaction.commit()
            return True

    _one_winner(conflicting)
    _one_winner(identical)
    _one_winner(limited)
