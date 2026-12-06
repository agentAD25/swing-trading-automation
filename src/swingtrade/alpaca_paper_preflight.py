"""Read-only local preflight. It does not call Alpaca or read credentials.

The production public key stays pinned in the grant module. A caller cannot
supply a substitute. This module does not create a request ledger.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

from swingtrade.alpaca_paper_account_read import ACCOUNT_URL
from swingtrade.alpaca_paper_boundary import evaluate_paper_boundary
from swingtrade.alpaca_paper_campaign import DURABLE_OUTBOX_READY
from swingtrade.alpaca_paper_grant import (
    DAILY_CEILING,
    GRANT_NAME,
    PRODUCTION_PUBLIC_MODULUS,
    GrantError,
    authorize_production,
    current_windows_sid,
    program_data_directory,
    split_bundle,
)
from swingtrade.alpaca_paper_order_sim import submit_campaign_order
from swingtrade.alpaca_paper_request_budget import posix_mode_rejected

_MAX_BUNDLE = 65536


class PreflightReport:
    """Reason codes for one local inspection. Identity text is omitted."""

    __slots__ = (
        "anchor_present",
        "campaign_authorized",
        "fails_closed",
        "identity_observed",
        "offline_implementation_ready",
        "order_execution_ready",
        "order_route_available",
        "platform_compatible",
        "read_connectivity_ready",
        "reasons",
    )

    def __init__(
        self,
        reasons: tuple[str, ...],
        *,
        anchor_present: bool,
        campaign_authorized: bool,
        fails_closed: bool,
        identity_observed: bool,
        offline_implementation_ready: bool,
        order_execution_ready: bool,
        order_route_available: bool,
        platform_compatible: bool,
        read_connectivity_ready: bool,
    ) -> None:
        self.reasons = reasons
        self.anchor_present = anchor_present
        self.campaign_authorized = campaign_authorized
        self.fails_closed = fails_closed
        self.identity_observed = identity_observed
        self.offline_implementation_ready = offline_implementation_ready
        self.order_execution_ready = order_execution_ready
        self.order_route_available = order_route_available
        self.platform_compatible = platform_compatible
        self.read_connectivity_ready = read_connectivity_ready

    def __repr__(self) -> str:
        return (
            "PreflightReport("
            f"anchor_present={self.anchor_present}, "
            f"fails_closed={self.fails_closed}, "
            f"order_route_available={self.order_route_available}, "
            f"reasons={self.reasons})"
        )


def run_preflight() -> PreflightReport:
    """Inspect this machine. The caller cannot supply a SID or a public key."""
    location_reason = ""
    root = Path()
    try:
        root = program_data_directory() / "swing-trading" / "alpaca-paper-account-read"
    except GrantError as error:
        location_reason = error.reason
    observed = True
    try:
        current_windows_sid()
    except GrantError:
        observed = False
    return inspect_installation(
        root,
        identity_observed=observed,
        location_reason=location_reason,
    )


def inspect_installation(
    root: Path,
    *,
    identity_observed: bool,
    location_reason: str = "",
    now: datetime | None = None,
) -> PreflightReport:
    """Inspect one directory. This does not create files or trust the directory."""
    reasons: list[str] = [f"SOURCE_{_commit()}", f"PACKAGE_{_package_digest()[:16]}"]
    if location_reason != "":
        reasons.append(location_reason)
    reasons.append("PLATFORM_COMPATIBLE" if sys.platform == "win32" else "PLATFORM_DENIED")
    reasons.append("IDENTITY_OBSERVED" if identity_observed else "IDENTITY_UNOBSERVED")
    if not root.exists() or not root.is_dir() or root.is_symlink():
        reasons.append("INSTALL_ABSENT")
    else:
        reasons.append("INSTALL_PRESENT")
        _ledger(root, _bundles(root, reasons, now), reasons)
    anchor_present = PRODUCTION_PUBLIC_MODULUS is not None
    reasons.append("ANCHOR_PRESENT" if anchor_present else "ANCHOR_ABSENT")
    if not anchor_present:
        reasons.append("TERMS_UNVERIFIED")
    closed = _closed()
    reasons.append("FAIL_CLOSED" if closed else "FAIL_OPEN")
    route = _route_open()
    reasons.append("ORDER_ROUTE_CLOSED" if not route else "ORDER_ROUTE_AVAILABLE")
    campaign_authorized = False
    read_ready = False
    order_ready = False
    offline_ready = closed and not route and not DURABLE_OUTBOX_READY
    reasons.append("OFFLINE_IMPLEMENTATION_PRESENT" if offline_ready else "OFFLINE_INCOMPLETE")
    reasons.append("CAMPAIGN_AUTHORIZED" if campaign_authorized else "CAMPAIGN_UNAUTHORIZED")
    reasons.append("READ_CONNECTIVITY_READY" if read_ready else "READ_CONNECTIVITY_CLOSED")
    reasons.append("ORDER_EXECUTION_READY" if order_ready else "ORDER_DURABILITY_UNAVAILABLE")
    return PreflightReport(
        tuple(reasons),
        anchor_present=anchor_present,
        campaign_authorized=campaign_authorized,
        fails_closed=closed,
        identity_observed=identity_observed,
        offline_implementation_ready=offline_ready,
        order_execution_ready=order_ready,
        order_route_available=route,
        platform_compatible=sys.platform == "win32",
        read_connectivity_ready=read_ready,
    )


def _closed() -> bool:
    try:
        authorize_production()
    except GrantError as error:
        if error.reason != "GRANT_ANCHOR_ABSENT":
            return False
    else:
        return False
    return not _route_open()


def _route_open() -> bool:
    try:
        submit_campaign_order()
    except GrantError as error:
        if error.reason not in {"CAMPAIGN_ANCHOR_ABSENT", "ORDER_DURABILITY_UNAVAILABLE"}:
            return True
    else:
        return True
    decision = evaluate_paper_boundary("https://paper-api.alpaca.markets/v2/orders", "GET")
    return any(
        (
            decision.connect_allowed,
            decision.network_permitted,
            decision.submit_permitted,
            decision.cancel_permitted,
            decision.replace_permitted,
            decision.resubmit_permitted,
            decision.safe_to_retry,
        )
    )


def _bundles(root: Path, reasons: list[str], now: datetime | None) -> str | None:
    grant_payload = _syntax(root / "grant.bundle", "GRANT", reasons)
    _syntax(root / "revocation.bundle", "REVOCATION", reasons)
    if grant_payload is None:
        return None
    return _terms(grant_payload, reasons, now)


def _syntax(path: Path, label: str, reasons: list[str]) -> bytes | None:
    if path.is_symlink() or not path.is_file():
        reasons.append(f"{label}_ABSENT")
        return None
    try:
        payload = path.read_bytes()
    except OSError:
        reasons.append(f"{label}_UNREADABLE")
        return None
    if not 0 < len(payload) <= _MAX_BUNDLE:
        reasons.append(f"{label}_MALFORMED")
        return None
    try:
        body, _signature = split_bundle(payload)
    except GrantError:
        reasons.append(f"{label}_MALFORMED")
        return None
    reasons.append(f"{label}_SYNTAX_OK")
    return body


def _terms(payload: bytes, reasons: list[str], now: datetime | None) -> str | None:
    try:
        fields = json.loads(payload.decode("utf-8"), object_pairs_hook=_pairs)
    except (UnicodeError, json.JSONDecodeError, ValueError):
        reasons.append("TERMS_MALFORMED")
        return None
    if type(fields) is not dict:
        reasons.append("TERMS_MALFORMED")
        return None
    consistent = (
        fields.get("capability") == GRANT_NAME
        and fields.get("method") == "GET"
        and fields.get("endpoint") == ACCOUNT_URL
        and fields.get("daily_ceiling") == DAILY_CEILING
        and type(fields.get("account_id")) is str
        and fields.get("account_id") != ""
    )
    reasons.append("TERMS_SHAPE_OK" if consistent else "TERMS_INCONSISTENT")
    reasons.append("ACCOUNT_FIELD_PRESENT" if consistent else "ACCOUNT_FIELD_ABSENT")
    _window(fields.get("activated_at"), fields.get("expires_at"), reasons, now)
    ledger_id = fields.get("ledger_id")
    if type(ledger_id) is str and ledger_id.isalnum() and 1 <= len(ledger_id) <= 64:
        return ledger_id
    return None


def _window(
    activated: object,
    expires: object,
    reasons: list[str],
    now: datetime | None,
) -> None:
    if type(activated) is not str or type(expires) is not str:
        reasons.append("WINDOW_MALFORMED")
        return
    try:
        start = datetime.strptime(activated, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
        stop = datetime.strptime(expires, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        reasons.append("WINDOW_MALFORMED")
        return
    if now is None:
        now = datetime.now(UTC)
    if now.tzinfo is None:
        reasons.append("CLOCK_DENIED")
        return
    if now < start:
        reasons.append("WINDOW_NOT_ACTIVE")
    elif now >= stop:
        reasons.append("WINDOW_EXPIRED")
    else:
        reasons.append("WINDOW_IN_RANGE")


def _ledger(root: Path, ledger_id: str | None, reasons: list[str]) -> None:
    if ledger_id is None:
        reasons.append("LEDGER_UNBOUND")
        return
    directory = root / ledger_id
    if directory.is_symlink() or not directory.is_dir():
        reasons.append("LEDGER_ABSENT")
        return
    body = directory / "ledger.json"
    high = directory / "ledger.high"
    if body.is_symlink() or high.is_symlink():
        reasons.append("LEDGER_SUBSTITUTED")
        return
    if not body.is_file() or not high.is_file():
        reasons.append("LEDGER_ABSENT")
        return
    reasons.append("LEDGER_PRESENT")
    try:
        mode = body.stat().st_mode
    except OSError:
        reasons.append("LEDGER_UNREADABLE")
        return
    if sys.platform != "win32" and posix_mode_rejected(mode):
        reasons.append("LEDGER_GROUP_WRITABLE")
    else:
        reasons.append("LEDGER_MODE_CHECKED")


def _pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    found: dict[str, object] = {}
    for key, value in pairs:
        if key in found:
            raise ValueError("duplicate")
        found[key] = value
    return found


def _commit() -> str:
    root = Path(__file__).resolve().parents[2]
    completed = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"],
        check=False,
        capture_output=True,
        text=True,
    )
    token = completed.stdout.strip()
    if completed.returncode != 0 or len(token) != 40:
        return "COMMIT_UNAVAILABLE"
    if any(char not in "0123456789abcdef" for char in token):
        return "COMMIT_UNAVAILABLE"
    return token


def _package_digest() -> str:
    directory = Path(__file__).resolve().parent
    hasher = hashlib.sha256()
    for path in sorted(directory.glob("alpaca_paper*.py")):
        hasher.update(path.name.encode("ascii"))
        hasher.update(b"\0")
        hasher.update(path.read_bytes())
    return hasher.hexdigest()
