"""Checkout-local import integrity for Lane 2 PAPER acceptance.

Acceptance must load ``swingtrade`` from this checkout. A stale protected
checkout, a site-package shadow, or an inherited ``PYTHONPATH`` cannot
produce a false PASS. This module opens no database and no broker route.
"""

from __future__ import annotations

import sys
from pathlib import Path

from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import (
    ACCEPTED_WRITER_BLOB,
    installed_writer_blob,
    require_accepted_writer,
)

STALE_WRITER_BLOB = "3f416c3945e72d12334bb8827e6a4f5a36a61b41"
_REQUIRED_MODULES = (
    "swingtrade",
    "swingtrade.alpaca_paper_lifecycle",
    "swingtrade.alpaca_paper_acceptance_cli",
    "swingtrade.alpaca_paper_import_integrity",
    "swingtrade.alpaca_paper_release_consume",
    "swingtrade.alpaca_paper_runtime_db",
    "swingtrade.alpaca_paper_evidence",
    "swingtrade.alpaca_paper_trusted_release",
    "swingtrade.alpaca_paper_statsedge_consumer",
    "swingtrade.alpaca_paper_historical_recovery",
    "swingtrade.execution_ledger_paper",
)


def checkout_root() -> Path:
    """Return the repository root that contains this module."""

    return Path(__file__).resolve().parents[2]


def checkout_src() -> Path:
    """Return the checkout-local ``src`` directory."""

    return (checkout_root() / "src").resolve()


def _module_file(name: str) -> Path:
    module = sys.modules.get(name)
    if module is None:
        __import__(name)
        module = sys.modules[name]
    location = getattr(module, "__file__", None)
    if type(location) is not str or location == "":
        raise GrantError("STALE_IMPORT_REJECTED")
    return Path(location).resolve()


def imported_package_origin() -> Path:
    """Return the resolved ``swingtrade`` package origin."""

    return _module_file("swingtrade").parent


def require_checkout_imports() -> None:
    """Refuse acceptance when imports are not this checkout's source."""

    src = checkout_src()
    if not src.is_dir():
        raise GrantError("STALE_IMPORT_REJECTED")
    for name in _REQUIRED_MODULES:
        location = _module_file(name)
        if src not in location.parents and location.parent != src:
            raise GrantError("STALE_IMPORT_REJECTED")
        if "site-packages" in location.parts:
            raise GrantError("STALE_IMPORT_REJECTED")
    origin = imported_package_origin()
    if origin != (src / "swingtrade").resolve():
        raise GrantError("STALE_IMPORT_REJECTED")
    blob = installed_writer_blob()
    if blob == STALE_WRITER_BLOB or blob != ACCEPTED_WRITER_BLOB:
        raise GrantError("WRITER_IDENTITY_MISMATCH")
    require_accepted_writer()
