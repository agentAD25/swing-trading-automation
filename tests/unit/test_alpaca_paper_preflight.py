"""Local preflight. Bundles are synthetic and contain no credentials."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from swingtrade.alpaca_paper_account_read import ACCOUNT_URL
from swingtrade.alpaca_paper_grant import DAILY_CEILING, GRANT_NAME
from swingtrade.alpaca_paper_preflight import inspect_installation, run_preflight

_WHEN = datetime(2026, 12, 6, 15, 0, tzinfo=UTC)


def test_missing_anchor_fails_closed(tmp_path: Path) -> None:
    report = inspect_installation(tmp_path, identity_observed=False, now=_WHEN)
    assert report.anchor_present is False
    assert report.fails_closed is True
    assert report.offline_implementation_ready is True
    assert report.campaign_authorized is False
    assert report.read_connectivity_ready is False
    assert report.order_execution_ready is False
    assert report.order_route_available is False
    assert "ANCHOR_ABSENT" in report.reasons
    assert "ORDER_ROUTE_CLOSED" in report.reasons
    assert "FAIL_CLOSED" in report.reasons
    assert report.identity_observed is False


def test_bundle_syntax_does_not_authorize(tmp_path: Path) -> None:
    _bundle(
        tmp_path / "grant.bundle",
        {
            "account_id": "synthetic-account",
            "activated_at": "2026-12-01T00:00:00Z",
            "capability": GRANT_NAME,
            "daily_ceiling": DAILY_CEILING,
            "endpoint": ACCOUNT_URL,
            "expires_at": "2026-12-20T00:00:00Z",
            "ledger_id": "ledger0001",
            "method": "GET",
        },
    )
    _bundle(tmp_path / "revocation.bundle", {"generation": 1})
    ledger = tmp_path / "ledger0001"
    ledger.mkdir()
    (ledger / "ledger.json").write_bytes(b"{}")
    (ledger / "ledger.high").write_bytes(b"0\n")
    report = inspect_installation(tmp_path, identity_observed=True, now=_WHEN)
    assert "GRANT_SYNTAX_OK" in report.reasons
    assert "REVOCATION_SYNTAX_OK" in report.reasons
    assert "TERMS_SHAPE_OK" in report.reasons
    assert "ACCOUNT_FIELD_PRESENT" in report.reasons
    assert "WINDOW_IN_RANGE" in report.reasons
    assert "LEDGER_PRESENT" in report.reasons
    assert "TERMS_UNVERIFIED" in report.reasons
    assert report.fails_closed is True
    assert "synthetic-account" not in repr(report)


def test_inconsistent_terms_and_expired_window(tmp_path: Path) -> None:
    _bundle(
        tmp_path / "grant.bundle",
        {
            "account_id": "",
            "activated_at": "2026-01-01T00:00:00Z",
            "capability": "OTHER",
            "daily_ceiling": 31,
            "endpoint": "https://api.alpaca.markets/v2/account",
            "expires_at": "2026-02-01T00:00:00Z",
            "method": "POST",
        },
    )
    report = inspect_installation(tmp_path, identity_observed=True, now=_WHEN)
    assert "TERMS_INCONSISTENT" in report.reasons
    assert "WINDOW_EXPIRED" in report.reasons
    assert "LEDGER_UNBOUND" in report.reasons
    assert report.order_route_available is False


def test_run_preflight_accepts_no_caller_identity(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    import swingtrade.alpaca_paper_preflight as preflight

    monkeypatch.setattr(preflight, "program_data_directory", lambda: tmp_path)
    monkeypatch.setattr(preflight, "current_windows_sid", lambda: "S-1-5-21-1-2-3-4")
    report = run_preflight()
    assert report.identity_observed is True
    assert report.fails_closed is True
    assert "S-1-5-21-1-2-3-4" not in repr(report)


def _bundle(path: Path, fields: dict[str, object]) -> None:
    payload = json.dumps(fields, separators=(",", ":"), sort_keys=True).encode("utf-8")
    path.write_bytes(b"SWTG1\naa\n" + payload)
