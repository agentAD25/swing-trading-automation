"""Signed operational-release classification. Offline only. No broker POST."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import (
    ObservationSet,
    SessionFacts,
    approved_test_order,
    operational_order_gate,
    operational_prerequisites_bound,
)
from swingtrade.alpaca_paper_operational_release import (
    canonical_release,
    load_published_release,
    prepare_release_fields,
    release_id_for,
    verify_signed_operational_release,
    write_signed_release,
)
from swingtrade.alpaca_paper_trusted_release import verify_trusted_operational_release

_NOW = datetime(2026, 12, 21, 15, 0, tzinfo=UTC)
_PASSPHRASE = "synthetic-passphrase"


def _order() -> object:
    return approved_test_order(
        limit_price=Decimal("10"),
        campaign_id="camp",
        account_id="acct",
        session_id="sess",
    )


def _session() -> SessionFacts:
    return SessionFacts(
        attested=True,
        windows_identity_ok=True,
        signed_campaign_ok=True,
        started_at=_NOW - timedelta(minutes=10),
        runtime_role_certified=True,
    )


def _observed() -> ObservationSet:
    return ObservationSet(
        account_id="acct",
        clock_open=True,
        asset_tradable=True,
        position=Decimal("0"),
        open_orders=0,
        day_count=0,
        campaign_count=0,
        observed_at=_NOW,
    )


def test_missing_release_and_evidence_keep_the_gate_closed() -> None:
    assert operational_prerequisites_bound() is False
    with pytest.raises(GrantError) as caught:
        operational_order_gate()
    assert caught.value.reason == "ORDER_DURABILITY_UNAVAILABLE"
    with pytest.raises(GrantError) as absent:
        load_published_release()
    assert absent.value.reason in {
        "OPERATIONAL_RELEASE_ABSENT",
        "GRANT_NOT_INSTALLED",
        "CAMPAIGN_ANCHOR_ABSENT",
    }
    result = verify_trusted_operational_release(
        _order(),  # type: ignore[arg-type]
        _session(),
        _observed(),
        now=_NOW,
        release_id="release-bound-1",
    )
    assert result != "OPERATIONAL_RELEASE_VERIFIED"


def test_prepare_refuses_missing_attended_evidence() -> None:
    with pytest.raises(Exception) as caught:
        prepare_release_fields(
            account_id="acct",
            campaign_id="camp",
            instruction_id="direct_aapl_test_a",
            economic_digest="a" * 64,
            quantity="1",
            limit_price="10",
            order_type="LIMIT",
            time_in_force="DAY",
            symbol="AAPL",
            side="BUY",
            session_started_at="2026-12-21T14:50:00Z",
            expires_at="2026-12-21T16:50:00Z",
            revocation_generation=1,
            track="A",
        )
    reason = getattr(caught.value, "reason", str(caught.value))
    assert reason in {
        "POSTGRES_EVIDENCE_REQUIRED",
        "CHECKOUT_UNVERIFIED",
        "WRITER_IDENTITY_MISMATCH",
        "GRANT_NOT_INSTALLED",
    }


def test_ephemeral_signature_is_not_production_authority(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.BestAvailableEncryption(_PASSPHRASE.encode()),
    )
    fields = {
        "decision": "OPERATOR_LANE2_PAPER_ORDER_RELEASE_AUTHORIZED",
        "commit": "a" * 40,
        "tree": "b" * 40,
        "writer_blob": "b84e99908dd4cc3261fe6b5a4cbe49830a5b4c48",
        "final_writer_evidence": "EVIDENCE_BOUND",
        "release_consume_evidence": "EVIDENCE_BOUND",
        "runtime_app_role_evidence": "EVIDENCE_BOUND",
        "database": "swingtrade_receipt_dev",
        "role": "swingtrade_app",
        "system_identifier": "7707684291752896980",
        "revision": "0004_instruction_receipts",
        "account_id": "acct",
        "campaign_id": "camp",
        "instruction_id": "direct_aapl_test_a",
        "economic_digest": "c" * 64,
        "quantity": "1",
        "limit_price": "10",
        "order_type": "LIMIT",
        "time_in_force": "DAY",
        "symbol": "AAPL",
        "side": "BUY",
        "session_started_at": "2026-12-21T14:50:00Z",
        "expires_at": "2026-12-21T16:50:00Z",
        "revocation_generation": 1,
        "authorized_operation": "POST https://paper-api.alpaca.markets/v2/orders",
        "track": "A",
    }
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_operational_release.PRODUCTION_PUBLIC_MODULUS",
        key.public_key().public_numbers().n,
    )
    release_id = write_signed_release(pem, _PASSPHRASE, fields, tmp_path)
    assert release_id == release_id_for(canonical_release(fields))
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_operational_release.release_directory",
        lambda: tmp_path,
    )
    loaded, bound = load_published_release()
    assert bound == release_id
    assert loaded["instruction_id"] == "direct_aapl_test_a"
    verified = verify_signed_operational_release(
        _order(),  # type: ignore[arg-type]
        _session(),
        _observed(),
        now=_NOW,
        release_id=release_id,
    )
    assert verified != "OPERATIONAL_RELEASE_VERIFIED"
    (tmp_path / "operational-release.bundle").write_text(
        json.dumps(fields), encoding="utf-8"
    )
    with pytest.raises(GrantError):
        load_published_release()
