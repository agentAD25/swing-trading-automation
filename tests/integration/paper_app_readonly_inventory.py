"""Attended read-only inventory of the application database.

This module performs no writes, migrations, grants, or PAPER admissions.
It refuses to run unless the inventory grant is set. A skip or refusal is
NOT_RUN.
"""

from __future__ import annotations

import getpass
import os
import subprocess
from collections.abc import Callable
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, Connection, Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool

GRANT = "SWINGTRADE_PAPER_APP_INVENTORY_GRANT"
CAMPAIGN = "LANE4_PAPER_APP_INVENTORY_20261221"
HOST = "127.0.0.1"
PORT = 5433
DATABASE = "swingtrade_receipt_dev"
TEST_DATABASE = "swingtrade_receipt_test"
ROLE = "swingtrade_app"
SCHEMA = "0004_instruction_receipts"
SYSTEM_IDENTIFIER = "7707684291752896980"
AUTH_ATTEMPT_LIMIT = 3
DEDICATED_SERVICE = "postgresql-swingtrade-16"
PROTECTED_SERVICE = "postgresql-x64-16"
DEDICATED_DATA = Path(r"D:\SwingTrade\PostgreSQL16\data")
PROTECTED_DATA = Path(r"C:\Program Files\PostgreSQL\16\data")
CONTROLDATA = Path(r"C:\Program Files\PostgreSQL\16\bin\pg_controldata.exe")
RESULT_PATH = Path(r"D:\SwingTrade\stage-f-session\paper-app-inventory\inventory-result.txt")
TABLES = (
    "order_intents",
    "domain_events",
    "idempotency_records",
    "outbox_items",
    "instruction_receipts",
)
PRIVILEGES = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE")
REFUSED_PORTS = frozenset({5432})


class InventoryStop(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def authorized() -> bool:
    return os.getenv(GRANT) == CAMPAIGN


def target_problem(host: str, port: int, database: str, user: str) -> str | None:
    if user != ROLE or host != HOST or port != PORT or database != DATABASE:
        return "TARGET_REFUSED"
    if port in REFUSED_PORTS or database == TEST_DATABASE:
        return "TARGET_REFUSED"
    return None


def authentication_retry_problem(sqlstate: str | None, attempts_used: int) -> str | None:
    if sqlstate != "28P01":
        return None
    if attempts_used < AUTH_ATTEMPT_LIMIT:
        return "AUTHENTICATION_RETRY"
    return "AUTHENTICATION_FAILED"


def privilege_matrix_problem(grants: dict[str, dict[str, bool]]) -> str | None:
    for table in TABLES:
        held = grants.get(table, {})
        if held.get("SELECT") is not True or held.get("INSERT") is not True:
            return "PRIVILEGE_ABSENT"
        if held.get("DELETE") is True or held.get("TRUNCATE") is True:
            return "PRIVILEGE_EXCESS"
        if table == "outbox_items":
            if held.get("UPDATE") is not True:
                return "PRIVILEGE_ABSENT"
        elif held.get("UPDATE") is True:
            return "PRIVILEGE_EXCESS"
    return None


def service_state(name: str) -> tuple[str, str]:
    completed = subprocess.run(
        ["sc.exe", "qc", name],
        check=False,
        capture_output=True,
        text=True,
    )
    query = subprocess.run(
        ["sc.exe", "query", name],
        check=False,
        capture_output=True,
        text=True,
    )
    start = "UNKNOWN"
    status = "UNKNOWN"
    for line in completed.stdout.splitlines():
        if "START_TYPE" in line:
            start = line.split(":", 1)[1].strip()
    for line in query.stdout.splitlines():
        if "STATE" in line:
            status = line.split(":", 1)[1].strip()
    return status, start


def local_system_identifier() -> str:
    if DEDICATED_DATA.resolve() == PROTECTED_DATA.resolve():
        raise InventoryStop("PROTECTED_CLUSTER_REFUSED")
    completed = subprocess.run(
        [str(CONTROLDATA), str(DEDICATED_DATA)],
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        raise InventoryStop("LOCAL_IDENTITY_UNAVAILABLE")
    for line in completed.stdout.splitlines():
        if line.startswith("Database system identifier:"):
            return line.split(":", 1)[1].strip()
    raise InventoryStop("LOCAL_IDENTITY_UNAVAILABLE")


def start_dedicated() -> None:
    status, _start = service_state(DEDICATED_SERVICE)
    if "RUNNING" not in status:
        started = subprocess.run(
            ["sc.exe", "start", DEDICATED_SERVICE],
            check=False,
            capture_output=True,
            text=True,
        )
        if started.returncode != 0:
            raise InventoryStop("DEDICATED_START_FAILED")


def restore_dedicated() -> None:
    subprocess.run(
        ["sc.exe", "stop", DEDICATED_SERVICE],
        check=False,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        ["sc.exe", "config", DEDICATED_SERVICE, "start=", "demand"],
        check=False,
        capture_output=True,
        text=True,
    )


def protected_unchanged(before: tuple[str, str]) -> bool:
    return service_state(PROTECTED_SERVICE) == before


def read_secret(reader: Callable[[str], str] | None = None) -> str:
    prompt = getpass.getpass if reader is None else reader
    secret = prompt("swingtrade_app password: ")
    if secret == "":
        raise InventoryStop("CREDENTIALS_ABSENT")
    return secret


def connect_engine(secret: str) -> Engine:
    problem = target_problem(HOST, PORT, DATABASE, ROLE)
    if problem is not None:
        raise InventoryStop(problem)
    return create_engine(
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


def sqlstate_of(exc: BaseException) -> str | None:
    state = getattr(exc, "sqlstate", None)
    if isinstance(state, str):
        return state
    nested = getattr(exc, "orig", None)
    state = getattr(nested, "sqlstate", None)
    if isinstance(state, str):
        return state
    return None


def collect_secret(
    reader: Callable[[str], str] | None = None,
    login: Callable[[str], None] | None = None,
) -> str:
    attempts = 0
    checker = confirm_login if login is None else login
    while True:
        secret = read_secret(reader)
        attempts += 1
        try:
            checker(secret)
        except InventoryStop as stopped:
            retry = authentication_retry_problem(
                "28P01" if stopped.code == "AUTHENTICATION_FAILED" else None,
                attempts,
            )
            if retry == "AUTHENTICATION_RETRY":
                continue
            raise
        return secret


def confirm_login(secret: str) -> None:
    engine = connect_engine(secret)
    connection: Connection | None = None
    try:
        connection = engine.connect()
        transaction = connection.begin()
        try:
            connection.execute(text("SET TRANSACTION READ ONLY"))
            user = connection.execute(text("SELECT current_user")).scalar_one()
            if str(user) != ROLE:
                raise InventoryStop("SESSION_IDENTITY_MISMATCH")
        finally:
            transaction.rollback()
    except SQLAlchemyError as exc:
        if sqlstate_of(exc) == "28P01":
            raise InventoryStop("AUTHENTICATION_FAILED") from None
        if sqlstate_of(exc) == "3D000":
            raise InventoryStop("DATABASE_ABSENT") from None
        raise InventoryStop("CONNECT_FAILED") from None
    finally:
        if connection is not None:
            connection.close()
        engine.dispose()


def inventory_lines(secret: str) -> list[str]:
    engine = connect_engine(secret)
    connection: Connection | None = None
    lines = [
        f"TARGET={HOST}:{PORT}/{DATABASE}",
        f"ROLE={ROLE}",
        "WRITES=NONE",
    ]
    try:
        connection = engine.connect()
        transaction = connection.begin()
        try:
            connection.execute(text("SET TRANSACTION READ ONLY"))
            identity = connection.execute(
                text(
                    "SELECT current_user, session_user, current_database(), "
                    "inet_server_addr()::text, inet_server_port()"
                )
            ).one()
            if (
                str(identity[0]) != ROLE
                or str(identity[1]) != ROLE
                or str(identity[2]) != DATABASE
                or not str(identity[3]).startswith("127.0.0.1")
                or int(identity[4]) != PORT
            ):
                raise InventoryStop("SESSION_IDENTITY_MISMATCH")
            connected = connection.execute(
                text("SELECT system_identifier::text FROM pg_control_system()")
            ).scalar_one()
            lines.append(f"SYSTEM_IDENTIFIER={connected}")
            if str(connected) != SYSTEM_IDENTIFIER:
                raise InventoryStop("CONNECTED_IDENTIFIER_MISMATCH")
            present = connection.execute(
                text("SELECT to_regclass('public.alembic_version') IS NOT NULL")
            ).scalar_one()
            if present is True:
                revision = connection.execute(
                    text("SELECT version_num FROM alembic_version")
                ).scalar_one()
                lines.append(f"ALEMBIC_REVISION={revision}")
            else:
                lines.append("ALEMBIC_REVISION=ABSENT")
            grants: dict[str, dict[str, bool]] = {}
            for table in TABLES:
                exists = connection.execute(
                    text("SELECT to_regclass(:name) IS NOT NULL"),
                    {"name": "public." + table},
                ).scalar_one()
                lines.append(f"TABLE_{table}={'PRESENT' if exists is True else 'ABSENT'}")
                grants[table] = {}
                if exists is True:
                    for privilege in PRIVILEGES:
                        allowed = connection.execute(
                            text(
                                "SELECT has_table_privilege(current_user, :table, :privilege)"
                            ),
                            {"table": "public." + table, "privilege": privilege},
                        ).scalar_one()
                        grants[table][privilege] = allowed is True
                        lines.append(
                            f"PRIV_{table}_{privilege}={'TRUE' if allowed is True else 'FALSE'}"
                        )
            usage = connection.execute(
                text("SELECT has_schema_privilege(current_user, 'public', 'USAGE')")
            ).scalar_one()
            create_allowed = connection.execute(
                text("SELECT has_schema_privilege(current_user, 'public', 'CREATE')")
            ).scalar_one()
            test_connect = connection.execute(
                text(
                    "SELECT has_database_privilege(current_user, :database, 'CONNECT')"
                ),
                {"database": TEST_DATABASE},
            ).scalar_one()
            lines.append(f"SCHEMA_USAGE={'TRUE' if usage is True else 'FALSE'}")
            lines.append(f"SCHEMA_CREATE={'TRUE' if create_allowed is True else 'FALSE'}")
            lines.append(
                "TEST_DATABASE_CONNECT="
                + ("TRUE" if test_connect is True else "FALSE")
            )
            matrix = privilege_matrix_problem(grants)
            lines.append(f"GRANT_MATRIX={matrix or 'MATCH'}")
            if test_connect is True:
                lines.append("ISOLATION=TEST_DATABASE_CONNECT_PRESENT")
            else:
                lines.append("ISOLATION=TEST_DATABASE_CONNECT_DENIED")
        finally:
            transaction.rollback()
    finally:
        if connection is not None:
            connection.close()
        engine.dispose()
    return lines


def write_result(lines: list[str]) -> None:
    RESULT_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULT_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    for line in lines:
        print(line)


def run_inventory(
    reader: Callable[[str], str] | None = None,
    login: Callable[[str], None] | None = None,
    inventor: Callable[[str], list[str]] | None = None,
) -> int:
    lines = ["PROCEDURE=PAPER_APP_READONLY_INVENTORY", f"CAMPAIGN={CAMPAIGN}"]
    if not authorized():
        lines.append("RESULT=INVENTORY_NOT_AUTHORIZED")
        write_result(lines)
        return 2
    protected_before = service_state(PROTECTED_SERVICE)
    started = False
    exit_code = 2
    try:
        local_id = local_system_identifier()
        lines.append(f"LOCAL_IDENTIFIER={local_id}")
        if local_id != SYSTEM_IDENTIFIER:
            raise InventoryStop("LOCAL_IDENTIFIER_MISMATCH")
        start_dedicated()
        started = True
        secret = collect_secret(reader, login)
        observed = inventory_lines(secret) if inventor is None else inventor(secret)
        lines.extend(observed)
        secret = ""
        lines.append("RESULT=INVENTORY_RECORDED")
        write_result(lines)
        exit_code = 0
    except InventoryStop as stopped:
        lines.append(f"RESULT={stopped.code}")
        write_result(lines)
        exit_code = 2
    finally:
        if started:
            restore_dedicated()
        dedicated_status, dedicated_start = service_state(DEDICATED_SERVICE)
        lines_final = [
            f"DEDICATED_FINAL={dedicated_status}/{dedicated_start}",
            "PROTECTED_CHECK="
            + (
                "PROTECTED_SERVICE_UNCHANGED"
                if protected_unchanged(protected_before)
                else "PROTECTED_SERVICE_CHANGED"
            ),
        ]
        if RESULT_PATH.is_file():
            existing = RESULT_PATH.read_text(encoding="utf-8").rstrip("\n")
            RESULT_PATH.write_text(
                existing + "\n" + "\n".join(lines_final) + "\n", encoding="utf-8"
            )
        for line in lines_final:
            print(line)
    return exit_code


def main() -> int:
    return run_inventory()


if __name__ == "__main__":
    raise SystemExit(main())
