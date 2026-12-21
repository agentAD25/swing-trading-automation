"""Trusted evidence and release classification. Offline only. No database."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from swingtrade.alpaca_paper_evidence import (
    classify_final_writer_evidence,
    classify_release_consume_evidence,
    classify_runtime_evidence,
    persist_sitting_evidence,
)
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import (
    ACCEPTED_WRITER_BLOB,
    ObservationSet,
    SessionFacts,
    application_role_certified,
    approved_test_order,
    campaign_atomic_ceiling_certified,
    release_replay_certified,
)
from swingtrade.alpaca_paper_runtime_db import open_runtime_application_connection
from swingtrade.alpaca_paper_trusted_release import (
    prepare_paper_order_release_binding,
    verify_trusted_operational_release,
)

_NOW = datetime(2026, 12, 21, 15, 0, tzinfo=UTC)


def test_missing_sitting_evidence_is_not_certification() -> None:
    assert classify_final_writer_evidence() != "EVIDENCE_BOUND"
    assert classify_release_consume_evidence() != "EVIDENCE_BOUND"
    assert classify_runtime_evidence() != "EVIDENCE_BOUND"
    assert classify_final_writer_evidence() in {"EVIDENCE_ABSENT", "CHECKOUT_UNVERIFIED"}
    assert classify_release_consume_evidence() in {"EVIDENCE_ABSENT", "CHECKOUT_UNVERIFIED"}
    assert classify_runtime_evidence() in {"EVIDENCE_ABSENT", "CHECKOUT_UNVERIFIED"}


def test_production_connection_stays_closed_without_evidence() -> None:
    try:
        open_runtime_application_connection()
    except GrantError as error:
        assert error.reason == "RUNTIME_ROLE_UNCERTIFIED"
    else:
        raise AssertionError("production connection opened")


def test_release_id_string_is_not_trusted_operational_release() -> None:
    order = approved_test_order(
        limit_price=Decimal("10"),
        campaign_id="camp",
        account_id="acct",
        session_id="sess",
    )
    session = SessionFacts(
        attested=True,
        windows_identity_ok=True,
        signed_campaign_ok=True,
        started_at=_NOW - timedelta(minutes=10),
        runtime_role_certified=True,
    )
    observed = ObservationSet(
        account_id="acct",
        clock_open=True,
        asset_tradable=True,
        position=Decimal("0"),
        open_orders=0,
        day_count=0,
        campaign_count=0,
        observed_at=_NOW,
    )
    result = verify_trusted_operational_release(
        order,
        session,
        observed,
        now=_NOW,
        release_id="release-bound-1",
    )
    assert result != "OPERATIONAL_RELEASE_VERIFIED"
    assert result not in {"", "PASS"}


def test_sanitized_sitting_receipt_is_bound_only_for_matching_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    identity = {
        "commit": "a" * 40,
        "tree": "b" * 40,
        "status": "VERIFIED",
    }
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_evidence.checkout_identity",
        lambda: identity,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_evidence.evidence_directory",
        lambda: tmp_path,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_evidence.installed_writer_blob",
        lambda: ACCEPTED_WRITER_BLOB,
    )
    persisted = persist_sitting_evidence(
        "runtime_app_role",
        result="LANE2_RUNTIME_APP_ROLE_PASS",
        tests=7,
        database="swingtrade_receipt_dev",
        role="swingtrade_app",
    )
    assert persisted == "EVIDENCE_PERSISTED"
    text = (tmp_path / "runtime-app-role.json").read_text(encoding="utf-8")
    assert "password" not in text.lower()
    assert "postgresql" not in text.lower()
    payload = __import__("json").loads(text)
    assert isinstance(payload.get("invocation_id"), str)
    assert payload["invocation_id"] != ""
    assert classify_runtime_evidence() == "EVIDENCE_BOUND"
    assert application_role_certified() is True
    assert campaign_atomic_ceiling_certified() is False
    assert classify_final_writer_evidence() == "EVIDENCE_ABSENT"
    assert release_replay_certified() is False


def test_unsigned_release_binding_is_not_a_signature() -> None:
    binding = prepare_paper_order_release_binding()
    assert binding["decision"] == "OPERATOR_LANE2_PAPER_ORDER_RELEASE_AUTHORIZED"
    assert binding["signature"] is None
    assert binding["limit_price"] is None
    assert binding["authorized_operation"] == (
        "POST https://paper-api.alpaca.markets/v2/orders"
    )
    assert application_role_certified() is False
    assert campaign_atomic_ceiling_certified() is False
    assert release_replay_certified() is False


def test_bound_sitting_evidence_does_not_treat_denied_caller_release_as_fabricated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Promoted sitting evidence must reach signed-release verification."""

    from swingtrade.alpaca_paper_acceptance_cli import classify_operational_sitting
    from swingtrade.alpaca_paper_lifecycle import evaluate_acceptance_authority

    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.application_role_certified",
        lambda: True,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.campaign_atomic_ceiling_certified",
        lambda: True,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.release_replay_certified",
        lambda: True,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.operational_order_gate",
        lambda: None,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_acceptance_cli.operational_order_gate",
        lambda: None,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_acceptance_cli.authorize_campaign",
        lambda: None,
    )
    identity = {
        "commit": "8bdca1c5395c39b81915eea34744ee59c7d94dd8",
        "tree": "28a0cf14c52f510e7826ec6fbe7349946e583f8d",
        "status": "VERIFIED",
    }
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_acceptance_cli.checkout_identity",
        lambda: identity,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_m13_acceptance.checkout_identity",
        lambda: identity,
    )
    classified = evaluate_acceptance_authority(
        postgres_evidence="NOT_RUN",
        application_role_evidence="NOT_RUN",
        operational_release="DENIED",
        instruction_id="direct_aapl_test_a",
        expected_instruction_id="direct_aapl_test_a",
        session_fresh=True,
        source_commit="8bdca1c5395c39b81915eea34744ee59c7d94dd8",
        expected_commit="8bdca1c5395c39b81915eea34744ee59c7d94dd8",
        source_tree="28a0cf14c52f510e7826ec6fbe7349946e583f8d",
        expected_tree="28a0cf14c52f510e7826ec6fbe7349946e583f8d",
        database="swingtrade_receipt_dev",
        expected_database="swingtrade_receipt_dev",
        campaign_id="camp",
        expected_campaign_id="camp",
        account_id="acct",
        expected_account_id="acct",
        evidence_expires_at="",
        now="2026-12-21T15:00:00Z",
        release_id="",
    )
    assert classified == "OPERATIONAL_RELEASE_UNVERIFIED"
    monkeypatch.setenv("LANE2_TRACK", "A")
    monkeypatch.setenv("LANE2_INSTRUCTION_ID", "direct_aapl_test_a")
    monkeypatch.setenv("LANE2_LIMIT_PRICE", "10")
    monkeypatch.setenv("LANE2_SESSION_ID", "2026-12-21T14:50:00Z")
    monkeypatch.setenv("LANE2_OBSERVED_AT", "2026-12-21T15:00:00Z")
    monkeypatch.setenv("LANE2_CAMPAIGN_ID", "camp")
    monkeypatch.setenv("LANE2_ACCOUNT_ID", "acct")
    monkeypatch.setenv("LANE2_CLOCK_OPEN", "true")
    monkeypatch.setenv("LANE2_ASSET_TRADABLE", "true")
    monkeypatch.setenv("LANE2_OPEN_ORDERS", "0")
    monkeypatch.setenv("LANE2_DAY_COUNT", "0")
    monkeypatch.setenv("LANE2_CAMPAIGN_COUNT", "0")
    monkeypatch.setenv("LANE2_POSITION", "0")
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_acceptance_cli.application_role_certified",
        lambda: True,
    )
    code, lines = classify_operational_sitting(
        now=datetime(2026, 12, 21, 15, 0, tzinfo=UTC),
        ledger=object(),
        open_writer=lambda: object(),
    )
    text = "\n".join(lines)
    assert "CALLER_EVIDENCE=OPERATIONAL_RELEASE_UNVERIFIED" in text
    assert "TWO_TRACK_DENIED OPERATIONAL_RELEASE_UNVERIFIED" not in text
    assert "PRODUCTION_ENTRY=TRUSTED_EVIDENCE_BOUND" in text
    assert "SUBMIT_CALLS=1" not in text
