"""Offline PAPER release-readiness checks. No broker request and no database."""

from __future__ import annotations

import inspect
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from swingtrade.alpaca_paper_campaign import LIVE_HOST
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import (
    ACCEPTED_WRITER_BLOB,
    ObservationSet,
    SessionFacts,
    approved_test_order,
    campaign_atomic_ceiling_certified,
    installed_writer_blob,
    operational_order_gate,
    require_accepted_writer,
    require_certified_campaign_admission,
    verify_paper_release_readiness,
    writer_supports_campaign_ceiling,
)
from swingtrade.execution_ledger_paper import PaperIntent, record_paper_intent

_NOW = datetime(2026, 12, 21, 15, 0, tzinfo=UTC)
_COMMIT = "a" * 40
_TREE = "b" * 40


def _order(**changes: object):
    order = approved_test_order(
        limit_price=Decimal("10"),
        campaign_id="camp",
        account_id="acct",
        session_id="sess",
    )
    return replace(order, **changes) if changes else order


def _session(**changes: object) -> SessionFacts:
    session = SessionFacts(
        attested=True,
        windows_identity_ok=True,
        signed_campaign_ok=True,
        started_at=_NOW - timedelta(minutes=10),
        runtime_role_certified=True,
    )
    return replace(session, **changes) if changes else session


def _observed(**changes: object) -> ObservationSet:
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
    return replace(observed, **changes) if changes else observed


def _verify(**changes: object) -> str:
    values = {
        "order": _order(),
        "session": _session(),
        "observed": _observed(),
        "now": _NOW,
        "source_commit": _COMMIT,
        "expected_commit": _COMMIT,
        "source_tree": _TREE,
        "expected_tree": _TREE,
        "operational_release": "DENIED",
    }
    values.update(changes)
    return verify_paper_release_readiness(**values)  # type: ignore[arg-type]


def test_integrated_writer_blob_and_intent_fields() -> None:
    assert installed_writer_blob() == ACCEPTED_WRITER_BLOB
    require_accepted_writer()
    assert "order_type" in PaperIntent.__dataclass_fields__
    assert "time_in_force" in PaperIntent.__dataclass_fields__
    assert "source_fingerprint" in PaperIntent.__dataclass_fields__
    assert writer_supports_campaign_ceiling() is False
    assert "campaign_ceiling" not in inspect.signature(record_paper_intent).parameters
    assert campaign_atomic_ceiling_certified() is False
    with pytest.raises(GrantError) as caught:
        require_certified_campaign_admission()
    assert caught.value.reason == "CAMPAIGN_ADMISSION_UNCERTIFIED"


def test_release_verifier_rejects_fabricated_authority_and_stays_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.authorize_campaign", lambda: None
    )
    assert _verify(operational_release="RELEASED") == "FABRICATED_OPERATIONAL_RELEASE"
    assert _verify(source_commit="c" * 40) == "SOURCE_INTEGRITY_MISMATCH"
    assert _verify(order=_order(host=LIVE_HOST)) == "LIVE_HOST_DENIED"
    assert _verify(order=_order(quantity=Decimal("2"))) == "QUANTITY_REJECTED"
    assert _verify(session=_session(started_at=_NOW - timedelta(hours=3))) == "SESSION_EXPIRED"
    assert _verify(observed=_observed(account_id="other")) == "ACCOUNT_MISMATCH"
    assert _verify() == "RUNTIME_ROLE_UNCERTIFIED"
    with pytest.raises(GrantError) as caught:
        operational_order_gate()
    assert caught.value.reason == "ORDER_DURABILITY_UNAVAILABLE"


def test_release_verifier_replay_is_not_authority(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.authorize_campaign", lambda: None
    )
    first = _verify(release_id="release-fixture-1")
    second = _verify(release_id="release-fixture-1")
    assert first == "UNTRUSTED_OPERATIONAL_ACTIVATION"
    assert second == "OPERATIONAL_RELEASE_REPLAYED"
