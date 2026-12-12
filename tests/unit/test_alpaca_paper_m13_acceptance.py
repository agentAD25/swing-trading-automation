"""M13 runner guards. These tests do not open a broker socket or a database."""

from __future__ import annotations

import ast
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from swingtrade.alpaca_paper_campaign import require_attended_session
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_m13_acceptance import (
    LANE4_REMAINING,
    _apply_observation,
    execute,
    main,
    postgres_rehearsal,
    publish,
    requests_remaining,
)
from swingtrade.alpaca_paper_observations import ClockObservation, PositionsObservation
from tests.unit.test_alpaca_paper_support import LEDGER, WHEN, prepare

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "src" / "swingtrade" / "alpaca_paper_m13_acceptance.py"
VERIFIED = {"commit": "a" * 40, "status": "VERIFIED", "tree": "b" * 40}


def test_checkout_and_activation_blockers_perform_no_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_m13_acceptance.read_paper_account",
        lambda: calls.append("account"),
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_m13_acceptance.read_paper_broker",
        lambda *_args, **_kwargs: calls.append("broker"),
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_m13_acceptance.checkout_identity",
        lambda: {"commit": "", "status": "CHECKOUT_UNVERIFIED", "tree": ""},
    )
    blocked = execute("account")
    assert blocked["status"] == "BLOCKED"
    assert blocked["reason"] == "CHECKOUT_UNVERIFIED"
    assert blocked["live_read"] == "NOT_RUN"
    assert blocked["broker_io"] == "NOT_USED"
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_m13_acceptance.checkout_identity", lambda: VERIFIED
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_m13_acceptance.artifact_authorization",
        lambda: "AUTHORIZED",
    )
    for reason in ("SESSION_EXPIRED", "GRANT_REVOKED", "CAMPAIGN_ANCHOR_ABSENT"):
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_m13_acceptance.activation",
            lambda reason=reason: (reason, None),
        )
        result = execute("reads")
        assert result["status"] == "BLOCKED"
        assert result["reason"] == reason
        assert result["live_read"] == "NOT_RUN"
        assert result["broker_io"] == "NOT_USED"
    assert calls == []


def test_expired_session_is_rejected_before_a_request() -> None:
    started = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
    with pytest.raises(GrantError) as expired:
        require_attended_session(started, started + timedelta(hours=2, seconds=1))
    assert expired.value.reason == "SESSION_EXPIRED"


def test_budget_inspection_does_not_reset_or_reserve(tmp_path: Path) -> None:
    grant, ledger = prepare(tmp_path / LEDGER)
    assert ledger.reserve(grant, WHEN) == 1
    before = (tmp_path / LEDGER / "ledger.json").read_bytes()
    from swingtrade.alpaca_paper_m13_acceptance import _spent

    assert _spent(tmp_path / LEDGER, grant) in {1, 0}
    assert (tmp_path / LEDGER / "ledger.json").read_bytes() == before
    assert requests_remaining("account", 0) == 30
    assert requests_remaining("account", 30) == 0
    assert requests_remaining("broker", 99) == 1
    assert requests_remaining("broker", 100) == 0
    with pytest.raises(GrantError) as exhausted:
        requests_remaining("account", 31)
    assert exhausted.value.reason == "READ_BUDGET_EXHAUSTED"


def test_full_ledger_blocks_without_a_read(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_m13_acceptance.checkout_identity", lambda: VERIFIED
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_m13_acceptance.artifact_authorization",
        lambda: "AUTHORIZED",
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_m13_acceptance.activation",
        lambda: ("VERIFIED", object()),
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_m13_acceptance._spent_pair",
        lambda _grant: (30, 0),
    )
    calls: list[str] = []
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_m13_acceptance.read_paper_account",
        lambda: calls.append("account"),
    )
    result = execute("account")
    assert result["status"] == "BLOCKED"
    assert result["reason"] == "READ_BUDGET_EXHAUSTED"
    assert result["live_read"] == "NOT_RUN"
    assert calls == []


def test_sanitizer_drops_account_identity_and_secrets() -> None:
    observed = datetime(2026, 12, 8, 15, 0, tzinfo=UTC)
    marker = "SECRET-MARKER-ACCOUNT"
    clock = ClockObservation(
        provider_at=observed,
        is_open=True,
        observed_at=observed,
        session_id="SECRET-SESSION",
        campaign_id="SECRET-CAMPAIGN",
        account_id=marker,
    )
    payload: dict[str, object] = {}

    class Decision:
        observation = clock

    _apply_observation(payload, "clock", Decision())  # type: ignore[arg-type]
    assert payload["market_clock"] == "OPEN"
    encoded = json.dumps(payload)
    assert marker not in encoded
    assert "SECRET-SESSION" not in encoded
    position = PositionsObservation(
        symbol=None,
        qty=Decimal("0"),
        flat=True,
        unexpected=False,
        observed_at=observed,
        session_id="SECRET-SESSION",
        campaign_id="SECRET-CAMPAIGN",
        account_id=marker,
    )

    class Positions:
        observation = position

    held: dict[str, object] = {}
    _apply_observation(held, "positions", Positions())  # type: ignore[arg-type]
    assert held["position_state"] == "EMPTY_ACCOUNT_POSITION"
    assert held["campaign_owned_inventory"] is False
    assert held["account_position_is_campaign_inventory"] is False
    assert marker not in json.dumps(held)
    leaked = {"status": "PASS", "reason": "swing-trading/lane2/alpaca/paper/secret"}
    assert "REDACTION_REFUSED" in publish(leaked)


def test_postgres_grant_is_not_a_connection_or_a_live_pass(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("SWINGTRADE_M11_POSTGRES_GRANT", raising=False)
    monkeypatch.delenv("SWINGTRADE_TEST_POSTGRES_URL", raising=False)
    absent = postgres_rehearsal()
    assert absent["status"] == "NOT_RUN"
    assert absent["postgresql"] == "NOT_CONNECTED"
    assert absent["live_read"] == "NOT_RUN"
    monkeypatch.setenv("SWINGTRADE_M11_POSTGRES_GRANT", "1")
    monkeypatch.setenv("SWINGTRADE_TEST_POSTGRES_URL", "postgresql://db.example/secret-url")
    ready = postgres_rehearsal()
    assert ready["status"] == "READY_TO_RUN"
    assert ready["postgresql"] == "NOT_CONNECTED"
    rendered = publish(ready)
    assert "secret-url" not in rendered
    assert "postgresql://" not in rendered


def test_order_command_stays_blocked_and_flags_stay_false() -> None:
    result = execute("order")
    assert result["status"] == "BLOCKED"
    assert result["reason"] == "ORDER_DURABILITY_UNAVAILABLE"
    assert result["submit_permitted"] is False
    assert result["connect_allowed"] is False
    assert result["network_permitted"] is False
    assert result["safe_to_retry"] is False
    assert result["broker_io"] == "NOT_USED"
    assert main(["m13", "order", "--transport"]) == 1


def test_runner_source_has_no_alternate_client_or_live_report() -> None:
    source = SOURCE.read_text(encoding="utf-8")
    assert "paper_read_report" not in source
    assert "urlopen" not in source
    assert "create_engine" not in source
    tree = ast.parse(source)
    environ_functions: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            for child in ast.walk(node):
                if isinstance(child, ast.Attribute) and child.attr == "environ":
                    environ_functions.append(node.name)
        if isinstance(node, ast.Attribute) and node.attr == "urlopen":
            raise AssertionError(node.attr)
    assert set(environ_functions) == {"postgres_rehearsal"}
    assert "add_a_writer_other_than_record_dry_run_intent" in LANE4_REMAINING
    assert "use_the_single_accepted_connection_boundary" in LANE4_REMAINING
    from swingtrade.alpaca_paper_m13_acceptance import _remaining_field

    assert _remaining_field("account", "LEDGER_MISSING") is None
