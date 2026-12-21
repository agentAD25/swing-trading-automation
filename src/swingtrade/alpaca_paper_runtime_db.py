"""Gated PAPER runtime database construction. Production stays closed.

The approved runtime target is ``swingtrade_app`` on
``swingtrade_receipt_dev``. A caller URL, boolean, or environment override
cannot open this path. Credentials are not read while certification flags
remain false.
"""

from __future__ import annotations

import os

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
    campaign_atomic_ceiling_certified,
    operational_order_gate,
    release_replay_certified,
    require_accepted_writer,
)

FORBIDDEN_URL_ENV = (
    "SWINGTRADE_TEST_POSTGRES_URL",
    "DATABASE_URL",
    "SWINGTRADE_DATABASE_URL",
)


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
    """Open the production refusal gates in the accepted order."""

    require_checkout_imports()
    refuse_caller_database_override()
    require_accepted_writer()
    operational_order_gate()
    if not application_role_certified():
        raise GrantError("RUNTIME_ROLE_UNCERTIFIED")
    if not campaign_atomic_ceiling_certified():
        raise GrantError("CAMPAIGN_ADMISSION_UNCERTIFIED")
    if not release_replay_certified():
        raise GrantError("OPERATIONAL_RELEASE_REPLAY_UNCERTIFIED")


def open_runtime_application_connection() -> object:
    """Construct the application-role connection only after every gate passes."""

    require_runtime_prerequisites()
    raise GrantError("APPLICATION_AUTHENTICATION_ABSENT")
