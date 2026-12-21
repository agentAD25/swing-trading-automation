"""Gated PAPER runtime database construction. Production stays closed.

The approved runtime target is ``swingtrade_app`` on
``swingtrade_receipt_dev``. A caller URL, boolean, or environment override
cannot open this path. Credentials are not read while certification flags
remain false.
"""

from __future__ import annotations

import getpass
import os
import sys
from urllib.parse import quote

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.pool import NullPool

from swingtrade.alpaca_paper_evidence import classify_runtime_evidence
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_import_integrity import require_checkout_imports
from swingtrade.alpaca_paper_lifecycle import (
    APPLICATION_DATABASE,
    APPLICATION_ROLE,
    CLUSTER_HOST,
    CLUSTER_PORT,
    CLUSTER_SYSTEM_IDENTIFIER,
    SCHEMA_REVISION,
    application_role_certified,
    require_accepted_writer,
)

FORBIDDEN_URL_ENV = (
    "SWINGTRADE_TEST_POSTGRES_URL",
    "DATABASE_URL",
    "SWINGTRADE_DATABASE_URL",
    "SWINGTRADE_APP_POSTGRES_URL",
)
APP_PASSWORD_STDIN_FLAG = "SWINGTRADE_APP_PASSWORD_STDIN"


def runtime_target() -> dict[str, object]:
    """Return the approved application-role runtime target."""

    return {
        "host": CLUSTER_HOST,
        "port": CLUSTER_PORT,
        "database": APPLICATION_DATABASE,
        "role": APPLICATION_ROLE,
        "system_identifier": CLUSTER_SYSTEM_IDENTIFIER,
        "revision": SCHEMA_REVISION,
    }


def refuse_caller_database_override() -> None:
    """A caller-supplied database URL is not runtime authority."""

    for name in FORBIDDEN_URL_ENV:
        if os.environ.get(name):
            raise GrantError("DATABASE_URL_OVERRIDE_DENIED")


def require_runtime_prerequisites() -> None:
    """Open the production connection gates. This is not broker submission."""

    require_checkout_imports()
    refuse_caller_database_override()
    require_accepted_writer()
    if classify_runtime_evidence() != "EVIDENCE_BOUND":
        raise GrantError("RUNTIME_ROLE_UNCERTIFIED")
    if not application_role_certified():
        raise GrantError("RUNTIME_ROLE_UNCERTIFIED")


def _application_password() -> str:
    """Read the application-role password only after every gate has passed."""

    try:
        from swingtrade.alpaca_paper_runtime_custody import read_app_runtime_password

        custodied = read_app_runtime_password()
        if custodied != "":
            return custodied
    except GrantError:
        if os.environ.get("LANE2_UNATTENDED_RUNTIME") == "1":
            raise GrantError("CREDENTIAL_UNAVAILABLE") from None
    if os.environ.get("LANE2_UNATTENDED_RUNTIME") == "1":
        raise GrantError("CREDENTIAL_UNAVAILABLE")
    if os.environ.get(APP_PASSWORD_STDIN_FLAG) == "1":
        line = sys.stdin.readline()
        return line.rstrip("\r\n")
    if sys.stdin.isatty():
        return getpass.getpass("PostgreSQL Application Runtime Password: ")
    return ""


def _runtime_url(password: str) -> str:
    encoded = quote(password, safe="")
    return (
        f"postgresql+psycopg://{APPLICATION_ROLE}:{encoded}"
        f"@{CLUSTER_HOST}:{CLUSTER_PORT}/{APPLICATION_DATABASE}"
    )


def _assert_runtime_identity(connection: Connection) -> None:
    identity = connection.execute(
        text(
            "SELECT current_user, current_database(), "
            "inet_server_addr()::text, inet_server_port(), "
            "(SELECT system_identifier FROM pg_control_system()), "
            "(SELECT version_num FROM alembic_version)"
        )
    ).one()
    if (
        identity[0] != APPLICATION_ROLE
        or identity[1] != APPLICATION_DATABASE
        or identity[2] not in {"127.0.0.1", "127.0.0.1/32"}
        or identity[3] != CLUSTER_PORT
        or str(identity[4]) != CLUSTER_SYSTEM_IDENTIFIER
        or identity[5] != SCHEMA_REVISION
    ):
        raise GrantError("RUNTIME_DATABASE_IDENTITY_MISMATCH")


def open_runtime_application_connection() -> object:
    """Construct the application-role connection only after every gate passes."""

    require_runtime_prerequisites()
    password = _application_password()
    if password == "":
        raise GrantError("APPLICATION_AUTHENTICATION_ABSENT")
    engine: Engine | None = None
    connection: Connection | None = None
    try:
        engine = create_engine(_runtime_url(password), poolclass=NullPool)
        connection = engine.connect()
        connection.begin()
        connection.execute(text("SET TRANSACTION ISOLATION LEVEL READ COMMITTED"))
        _assert_runtime_identity(connection)
    except GrantError:
        if connection is not None:
            connection.close()
        if engine is not None:
            engine.dispose()
        raise
    except Exception:
        if connection is not None:
            connection.close()
        if engine is not None:
            engine.dispose()
        raise GrantError("POSTGRES_OPERATIONAL_CONNECTION_UNAVAILABLE") from None
    finally:
        password = ""
    connection._swingtrade_runtime_engine = engine  # type: ignore[attr-defined]
    return connection


def close_runtime_application_connection(connection: object) -> None:
    """Close one runtime connection and dispose its engine."""

    engine = getattr(connection, "_swingtrade_runtime_engine", None)
    close = getattr(connection, "close", None)
    if callable(close):
        close()
    dispose = getattr(engine, "dispose", None)
    if callable(dispose):
        dispose()


def confirm_runtime_connection(connection: object) -> None:
    """Refuse a connection that is not the approved application-role target."""

    execute = getattr(connection, "execute", None)
    if not callable(execute):
        raise GrantError("POSTGRES_OPERATIONAL_CONNECTION_UNAVAILABLE")
    _assert_runtime_identity(connection)  # type: ignore[arg-type]


def open_runtime_confirmation_connection() -> object:
    """Open an independent confirmation connection after the same gates."""

    return open_runtime_application_connection()
