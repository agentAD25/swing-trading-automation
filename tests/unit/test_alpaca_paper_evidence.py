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
