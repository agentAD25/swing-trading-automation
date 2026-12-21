"""Operator-gated PostgreSQL target checks for the M11 consumer acceptance.

Importing this module does not open a socket. A PostgreSQL URL is not
authorization. ``REAL_POSTGRESQL_EXECUTION`` stays ``NOT_RUN`` in source; only
the operator runner can report an executed result. The application database is
not a target of this module.
"""

from __future__ import annotations

import json
import os
import sys
import xml.etree.ElementTree as ET
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.engine.url import make_url
from sqlalchemy.pool import NullPool

GRANT_ENV = "SWINGTRADE_M11_POSTGRES_GRANT"
URL_ENV = "SWINGTRADE_TEST_POSTGRES_URL"
AUTHORIZATION_NAME = "OPERATOR_LANE2_M11_POSTGRES_CONSUMER_TEST_ONLY_AUTHORIZED"
REAL_POSTGRESQL_EXECUTION = "NOT_RUN"
SYSTEM_IDENTIFIER = "7707684291752896980"
REVISION = "0004_instruction_receipts"
HOST = "127.0.0.1"
PORT = 5433
DATABASE = "swingtrade_receipt_test"
ROLE = "swingtrade_migrator"
APP_DATABASE = "swingtrade_receipt_dev"
APP_ROLE = "swingtrade_app"
DISPOSABLE_ENV = "SWINGTRADE_LANE2_DISPOSABLE_POSTGRES"
DISPOSABLE_PORT_ENV = "SWINGTRADE_LANE2_DISPOSABLE_PORT"
DISPOSABLE_SID_ENV = "SWINGTRADE_LANE2_DISPOSABLE_SID"
_REFUSED = "unapproved PostgreSQL target"


def disposable_engineering_requested() -> bool:
    """True only for the isolated disposable engineering cluster, never 5432/5433."""

    if os.environ.get(DISPOSABLE_ENV) != "1":
        return False
    port_text = os.environ.get(DISPOSABLE_PORT_ENV, "")
    sid = os.environ.get(DISPOSABLE_SID_ENV, "")
    if not port_text.isdigit() or sid == "":
        return False
    port = int(port_text)
    return port not in {5432, 5433} and port > 0


def active_port() -> int:
    if disposable_engineering_requested():
        return int(os.environ[DISPOSABLE_PORT_ENV])
    return PORT


def active_system_identifier() -> str:
    if disposable_engineering_requested():
        return os.environ[DISPOSABLE_SID_ENV]
    return SYSTEM_IDENTIFIER
APP_BLOCKERS = (
    "lane1_stage_e_residual_coexistence_is_not_application_authentication",
    "attended_application_authentication_authorization",
    "role_privilege_verification",
    "database_revision_verification",
    "approved_windows_execution_identity",
    "shared_connection_boundary",
)
PAPER_ORDER_BLOCKERS = (
    ("durable_signed_campaign_identity", "PERSISTENCE", "missing_code_and_permission"),
    ("verified_paper_account_binding", "AUTHORIZATION", "missing_code_and_permission"),
    ("attended_session_provenance", "PERSISTENCE", "missing_code_and_permission"),
    ("fresh_broker_inventory", "IMPLEMENTATION", "missing_code"),
    ("daily_order_and_mutation_counters", "PERSISTENCE", "missing_code"),
    ("persistent_position_and_historical_fill", "PERSISTENCE", "missing_code"),
    ("approved_runtime_application_database", "INTEGRATION", "missing_integration_and_permission"),
    ("order_transport_authorization", "AUTHORIZATION", "missing_permission"),
    ("pre_dispatch_grant", "AUTHORIZATION", "missing_permission"),
    ("crash_safe_send_recovery_boundary", "DURABILITY", "missing_code_and_permission"),
)


class TargetRefused(RuntimeError):
    """The database target, identity, or isolation check failed closed."""

    def __init__(self) -> None:
        super().__init__(_REFUSED)


def live_requested() -> bool:
    """True only for the explicit M11 grant plus a URL. The URL alone is not enough."""

    return os.environ.get(GRANT_ENV) == "1" and bool(os.environ.get(URL_ENV))


def app_database_authorized() -> bool:
    """receipt_dev is outside this test. Migrator evidence does not transfer."""

    return False


def paper_order_authorized() -> bool:
    """This harness does not authorize an Alpaca PAPER order."""

    return False


def application_acceptance_requirements() -> Mapping[str, object]:
    """Prepared application-consumer requirements. This does not connect."""

    return {
        "authorized": False,
        "blockers": APP_BLOCKERS,
        "database": APP_DATABASE,
        "host": HOST,
        "migrator_evidence_transfers": False,
        "port": PORT,
        "role": APP_ROLE,
    }


def target_refusal(url: str) -> str | None:
    """Reject a URL that is not the isolated receipt_test target. Do not connect."""

    if type(url) is not str or url == "":
        return _REFUSED
    try:
        parsed = make_url(url)
    except Exception:
        return _REFUSED
    approved = (
        parsed.drivername == "postgresql+psycopg"
        and parsed.host == HOST
        and parsed.port == active_port()
        and parsed.database == DATABASE
        and parsed.username == ROLE
    )
    if (
        not approved
        or parsed.port == 5432
        or (parsed.port == 5433 and disposable_engineering_requested())
        or parsed.database in {APP_DATABASE, "postgres"}
        or parsed.username in {APP_ROLE, "postgres"}
    ):
        return _REFUSED
    return None


def open_engine() -> Engine:
    """Connect only after the URL shape is the approved receipt_test target."""

    url = os.environ.get(URL_ENV, "")
    if target_refusal(url) is not None:
        raise TargetRefused()
    engine = create_engine(url, poolclass=NullPool)
    try:
        _assert_identity(engine)
    except TargetRefused:
        engine.dispose()
        raise
    except Exception:
        engine.dispose()
        raise TargetRefused() from None
    return engine


def begin_read_committed(connection: Connection) -> None:
    """Open one read-committed transaction. A different isolation aborts."""

    connection.begin()
    connection.execute(text("SET TRANSACTION ISOLATION LEVEL READ COMMITTED"))
    level = connection.execute(text("SELECT current_setting('transaction_isolation')")).scalar()
    if level != "read committed":
        raise TargetRefused()


def snapshot(engine: Engine) -> dict[str, object]:
    """Read revision, table counts, and intent ids. Do not write."""

    with engine.connect() as connection:
        transaction = connection.begin()
        try:
            revision = connection.execute(text("SELECT version_num FROM alembic_version")).scalar()
            intent_ids = connection.execute(text("SELECT intent_id FROM order_intents")).scalars()
            counts = connection.execute(
                text(
                    "SELECT "
                    "(SELECT count(*) FROM order_intents), "
                    "(SELECT count(*) FROM domain_events), "
                    "(SELECT count(*) FROM idempotency_records), "
                    "(SELECT count(*) FROM outbox_items), "
                    "(SELECT count(*) FROM instruction_receipts)"
                )
            ).one()
            recorded = {
                "counts": tuple(counts),
                "intent_ids": tuple(sorted(intent_ids.all())),
                "revision": revision,
            }
        finally:
            transaction.rollback()
    return recorded


def cleanup(engine: Engine, intent_ids: list[str]) -> None:
    """Delete only the named test intents. Pre-existing rows stay in place."""

    with engine.begin() as connection:
        for intent_id in intent_ids:
            connection.execute(
                text("DELETE FROM domain_events WHERE aggregate_id = :intent_id"),
                {"intent_id": intent_id},
            )
            connection.execute(
                text("DELETE FROM outbox_items WHERE intent_id = :intent_id"),
                {"intent_id": intent_id},
            )
            connection.execute(
                text(
                    "DELETE FROM idempotency_records "
                    "WHERE canonical_result->>'intent_id' = :intent_id"
                ),
                {"intent_id": intent_id},
            )
            connection.execute(
                text("DELETE FROM order_intents WHERE intent_id = :intent_id"),
                {"intent_id": intent_id},
            )


def junit_counts(path: str) -> dict[str, int]:
    """Count a pytest JUnit file. Do not parse a quiet console summary."""

    root = ET.parse(path).getroot()
    totals = {"errors": 0, "failures": 0, "skipped": 0, "tests": 0}
    nodes = [node for node in root.iter("testsuite")]
    for node in nodes:
        for key in totals:
            totals[key] += int(node.attrib.get(key, "0"))
    return totals


def redact_secret_text(text: str, extra_secrets: tuple[str, ...] = ()) -> str:
    """Remove passwords, URLs, and caller-supplied canaries from one diagnostic."""

    cleaned = text
    for secret in extra_secrets:
        if secret:
            cleaned = cleaned.replace(secret, "[redacted]")
    lowered = cleaned.lower()
    if (
        "://" in cleaned
        or "password" in lowered
        or "swingtrade_test_postgres" in lowered
        or "pgpassword" in lowered
    ):
        return "[redacted]"
    return cleaned


def sanitized_junit_failures(path: str) -> str:
    """Return failed node names and assertions without secrets or URLs."""

    root = ET.parse(path).getroot()
    lines: list[str] = []
    for case in root.iter("testcase"):
        problem = case.find("failure")
        if problem is None:
            problem = case.find("error")
        if problem is None:
            continue
        name = case.attrib.get("name", "unknown")
        message = (problem.attrib.get("message") or problem.text or "").strip()
        message = " ".join(message.split())
        message = redact_secret_text(message)
        if len(message) > 400:
            message = message[:400]
        lines.append(f"FAILED {name}: {message}")
    return "\n".join(lines)


def classify_connect_failure(error: BaseException) -> str:
    """Classify a connection failure without returning the URL or password."""

    text = f"{type(error).__name__} {error}".lower()
    if "password" in text or "authentication" in text or "auth" in text:
        return "M11_POSTGRES_AUTHENTICATION_FAILED"
    if (
        "could not connect" in text
        or "connection refused" in text
        or "timeout" in text
        or "actively refused" in text
    ):
        return "M11_POSTGRES_CONNECTIVITY_FAILED"
    return "M11_POSTGRES_IDENTITY_REFUSED"


def _assert_identity(engine: Engine) -> None:
    with engine.connect() as connection:
        transaction = connection.begin()
        try:
            connection.execute(text("SET TRANSACTION ISOLATION LEVEL READ COMMITTED"))
            identity = connection.execute(
                text(
                    "SELECT current_user, current_database(), "
                    "inet_server_addr()::text, inet_server_port(), "
                    "(SELECT system_identifier FROM pg_control_system()), "
                    "(SELECT version_num FROM alembic_version)"
                )
            ).one()
            level = connection.execute(
                text("SELECT current_setting('transaction_isolation')")
            ).scalar()
        finally:
            transaction.rollback()
    if (
        identity[0] != ROLE
        or identity[1] != DATABASE
        or identity[2] not in {"127.0.0.1", "127.0.0.1/32"}
        or identity[3] != active_port()
        or str(identity[4]) != active_system_identifier()
        or identity[5] != REVISION
        or level != "read committed"
    ):
        raise TargetRefused()


def _public_snapshot(raw: Mapping[str, object]) -> dict[str, object]:
    counts = raw["counts"]
    intent_ids = raw["intent_ids"]
    if not isinstance(counts, tuple) or not isinstance(intent_ids, tuple):
        raise TargetRefused()
    return {
        "counts": [int(count) for count in counts],
        "intent_ids": [str(intent_id) for intent_id in intent_ids],
        "revision": raw["revision"],
    }


def _write_snapshot(path: str, raw: Mapping[str, object]) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(_public_snapshot(raw), handle, sort_keys=True)


def _command(argv: list[str]) -> int:
    if len(argv) < 2:
        print("M11_POSTGRES_FAIL")
        return 1
    command = argv[1]
    if command == "target-check":
        if target_refusal(os.environ.get(URL_ENV, "")) is not None:
            print("M11_POSTGRES_IDENTITY_REFUSED")
            return 1
        print("M11_POSTGRES_TARGET_ACCEPTED")
        return 0
    if command == "junit":
        if len(argv) != 3:
            print("M11_POSTGRES_FAIL")
            return 1
        try:
            counts = junit_counts(argv[2])
        except (OSError, ET.ParseError, ValueError):
            print("M11_POSTGRES_FAIL")
            return 1
        print(
            "tests={tests} failures={failures} errors={errors} skipped={skipped}".format(**counts)
        )
        return 0
    if command == "redact-file":
        if len(argv) != 3:
            print("M11_POSTGRES_FAIL")
            return 1
        try:
            raw = Path(argv[2]).read_text(encoding="utf-8", errors="replace")
        except OSError:
            print("M11_POSTGRES_FAIL")
            return 1
        extra = tuple(
            value
            for value in (
                os.environ.get("SWINGTRADE_LANE2_RUNTIME_APP_ROLE_PASSWORD", ""),
                os.environ.get("PGPASSWORD", ""),
            )
            if value
        )
        print(redact_secret_text(raw, extra_secrets=extra))
        return 0
    if command == "runtime-preflight":
        password = os.environ.get("SWINGTRADE_LANE2_RUNTIME_APP_ROLE_PASSWORD", "")
        if password == "":
            print("APPLICATION_AUTHENTICATION_ABSENT")
            return 1
        try:
            from urllib.parse import quote

            from swingtrade.alpaca_paper_lifecycle import (
                APPLICATION_DATABASE,
                APPLICATION_ROLE,
                CLUSTER_HOST,
            )

            url = (
                f"postgresql+psycopg://{APPLICATION_ROLE}:{quote(password, safe='')}"
                f"@{CLUSTER_HOST}:{active_port()}/{APPLICATION_DATABASE}"
            )
            engine = create_engine(url, poolclass=NullPool)
            try:
                with engine.connect() as connection:
                    connection.execute(text("SELECT 1"))
            finally:
                engine.dispose()
        except Exception:
            print("M11_POSTGRES_AUTHENTICATION_FAILED")
            return 1
        print("AUTH_PREFLIGHT_OK")
        return 0
    if command == "junit-failures":
        if len(argv) != 3:
            print("M11_POSTGRES_FAIL")
            return 1
        try:
            report = sanitized_junit_failures(argv[2])
        except (OSError, ET.ParseError, ValueError):
            print("M11_POSTGRES_FAIL")
            return 1
        if report:
            print(report)
        return 0
    if command == "verify-before":
        return _verify_before(argv)
    if command == "verify-after":
        return _verify_after(argv)
    print("M11_POSTGRES_FAIL")
    return 1


def _verify_before(argv: list[str]) -> int:
    if len(argv) != 3:
        print("M11_POSTGRES_FAIL")
        return 1
    try:
        engine = open_engine()
        try:
            _write_snapshot(argv[2], snapshot(engine))
        finally:
            engine.dispose()
    except TargetRefused:
        print("M11_POSTGRES_IDENTITY_REFUSED")
        return 1
    except Exception as error:
        print(classify_connect_failure(error))
        return 1
    print("M11_POSTGRES_IDENTITY_OK")
    return 0


def _verify_after(argv: list[str]) -> int:
    if len(argv) != 3:
        print("M11_POSTGRES_FAIL")
        return 1
    try:
        with open(argv[2], encoding="utf-8") as handle:
            before: Any = json.load(handle)
        engine = open_engine()
        try:
            after = _public_snapshot(snapshot(engine))
        finally:
            engine.dispose()
    except TargetRefused:
        print("M11_POSTGRES_IDENTITY_REFUSED")
        return 1
    except (OSError, json.JSONDecodeError):
        print("M11_POSTGRES_FAIL")
        return 1
    except Exception as error:
        print(classify_connect_failure(error))
        return 1
    if before != after:
        print("M11_POSTGRES_PRESERVATION_FAILED")
        return 1
    print("M11_POSTGRES_PRESERVED")
    return 0


if __name__ == "__main__":
    sys.exit(_command(sys.argv))
