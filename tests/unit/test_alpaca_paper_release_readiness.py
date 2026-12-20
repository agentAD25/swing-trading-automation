"""Offline PAPER release-readiness checks. No broker request and no database."""

from __future__ import annotations

import inspect
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from swingtrade.alpaca_paper_campaign import (
    CAMPAIGN_NAME,
    LIVE_HOST,
    READ_PATHS,
    canonical_campaign,
    classify_route,
)
from swingtrade.alpaca_paper_dispatch import dispatch_paper_order
from swingtrade.alpaca_paper_grant import PRODUCTION_PUBLIC_MODULUS, GrantError
from swingtrade.alpaca_paper_lifecycle import (
    ACCEPTED_WRITER_BLOB,
    ObservationSet,
    SessionFacts,
    approved_test_order,
    bind_release_source_identity,
    campaign_atomic_ceiling_certified,
    classify_offline_campaign_fixture,
    classify_release_identity,
    identities,
    installed_writer_blob,
    operational_order_gate,
    release_replay_certified,
    require_accepted_writer,
    require_certified_campaign_admission,
    verify_paper_release_readiness,
    writer_supports_campaign_ceiling,
)
from swingtrade.execution_ledger_paper import PaperIntent, record_paper_intent
from tests.unit.test_alpaca_paper_support import ACCOUNT, EXPONENT, MODULUS, SID, sign

_NOW = datetime(2026, 12, 21, 15, 0, tzinfo=UTC)
_COMMIT = "a" * 40
_TREE = "b" * 40
_CAMPAIGN_WHEN = datetime(2026, 12, 6, 15, 0, tzinfo=UTC)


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


def _campaign_fields(**overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "account_get_ceiling": 30,
        "account_id": ACCOUNT,
        "activated_at": "2026-12-01T00:00:00Z",
        "attendance": "attended",
        "broker_get_ceiling": 100,
        "campaign_id": CAMPAIGN_NAME,
        "durable_fields": ["intent_id", "idempotency_key", "client_order_id"],
        "expires_at": "2026-12-14T00:00:00Z",
        "grant_id": "campaign0001",
        "host": "paper-api.alpaca.markets",
        "max_new_campaign": 8,
        "max_new_per_day": 3,
        "max_notional": "500",
        "max_qty": "1",
        "max_replace_per_day": 4,
        "max_withdraw_per_day": 8,
        "read_paths": list(READ_PATHS),
        "revocation_generation": 1,
        "session_hours": 2,
        "windows_sid": SID,
    }
    body.update(overrides)
    return body


def _bundle(payload: bytes, signature: bytes) -> bytes:
    return b"SWTG1\n" + signature.hex().encode("ascii") + b"\n" + payload


def _signed_campaign(
    *,
    revoked: list[str] | None = None,
    generation: int = 1,
    **overrides: object,
) -> tuple[bytes, bytes]:
    payload = canonical_campaign(
        _campaign_fields(revocation_generation=generation, **overrides)
    )
    revocation = json.dumps(
        {"generation": generation, "revoked_grant_ids": revoked or []},
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return _bundle(payload, sign(payload)), _bundle(revocation, sign(revocation))


def test_integrated_writer_blob_and_intent_fields() -> None:
    assert installed_writer_blob() == ACCEPTED_WRITER_BLOB
    require_accepted_writer()
    assert "order_type" in PaperIntent.__dataclass_fields__
    assert "time_in_force" in PaperIntent.__dataclass_fields__
    assert "source_fingerprint" in PaperIntent.__dataclass_fields__
    assert writer_supports_campaign_ceiling() is False
    assert "campaign_ceiling" not in inspect.signature(record_paper_intent).parameters
    assert campaign_atomic_ceiling_certified() is False
    assert release_replay_certified() is False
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
    assert _verify(source_commit="short") == "SOURCE_INTEGRITY_MISMATCH"
    assert _verify(order=_order(host=LIVE_HOST)) == "LIVE_HOST_DENIED"
    assert _verify(order=_order(quantity=Decimal("2"))) == "QUANTITY_REJECTED"
    assert _verify(order=_order(symbol="MSFT")) == "UNSUPPORTED_SYMBOL"
    assert _verify(order=_order(limit_price=Decimal("501"))) == "LIMIT_PRICE_REJECTED"
    assert _verify(session=_session(started_at=_NOW - timedelta(hours=3))) == "SESSION_EXPIRED"
    assert _verify(session=_session(windows_identity_ok=False)) == "WINDOWS_IDENTITY_MISMATCH"
    assert _verify(session=_session(signed_campaign_ok=False)) == "SIGNED_AUTHORIZATION_ABSENT"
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
    assert (
        _verify(
            release_id="release-fixture-2",
            release_campaign_id="other-campaign",
        )
        == "RELEASE_CAMPAIGN_MISMATCH"
    )
    assert (
        _verify(
            release_id="release-fixture-3",
            release_account_id="other-account",
        )
        == "RELEASE_ACCOUNT_MISMATCH"
    )


def test_process_restart_does_not_certify_release_replay() -> None:
    from swingtrade.alpaca_paper_lifecycle import _CONSUMED_RELEASES

    first = classify_release_identity(
        "release-restart-1", campaign_id="camp", account_id="acct"
    )
    assert first == "UNTRUSTED_OPERATIONAL_ACTIVATION"
    _CONSUMED_RELEASES.clear()
    restarted = classify_release_identity(
        "release-restart-1", campaign_id="camp", account_id="acct"
    )
    assert restarted == "UNTRUSTED_OPERATIONAL_ACTIVATION"
    assert release_replay_certified() is False


def test_offline_campaign_fixture_reuses_signed_bundles() -> None:
    campaign, revocation = _signed_campaign()
    assert (
        classify_offline_campaign_fixture(
            campaign,
            revocation,
            modulus=MODULUS,
            exponent=EXPONENT,
            observed_sid=SID,
            now=_CAMPAIGN_WHEN,
            account_id=ACCOUNT,
        )
        == "OFFLINE_CAMPAIGN_FIXTURE_VERIFIED"
    )
    assert (
        classify_offline_campaign_fixture(
            campaign,
            revocation,
            modulus=MODULUS,
            exponent=EXPONENT,
            observed_sid=SID,
            now=_CAMPAIGN_WHEN,
            account_id=ACCOUNT,
            campaign_path="C:/untrusted/campaign.bundle",
        )
        == "ARBITRARY_CAMPAIGN_PATH_REJECTED"
    )
    assert PRODUCTION_PUBLIC_MODULUS is not None
    assert (
        classify_offline_campaign_fixture(
            campaign,
            revocation,
            modulus=PRODUCTION_PUBLIC_MODULUS,
            exponent=EXPONENT,
            observed_sid=SID,
            now=_CAMPAIGN_WHEN,
            account_id=ACCOUNT,
        )
        == "FIXTURE_PRODUCTION_MODULUS_REJECTED"
    )


def test_offline_campaign_fixture_negatives() -> None:
    campaign, revocation = _signed_campaign()
    tampered = campaign[:-1] + (b"0" if campaign[-1:] != b"0" else b"1")
    assert (
        classify_offline_campaign_fixture(
            tampered,
            revocation,
            modulus=MODULUS,
            exponent=EXPONENT,
            observed_sid=SID,
            now=_CAMPAIGN_WHEN,
            account_id=ACCOUNT,
        )
        == "GRANT_SIGNATURE_INVALID"
    )
    revoked_campaign, revoked_bundle = _signed_campaign(revoked=["campaign0001"])
    assert (
        classify_offline_campaign_fixture(
            revoked_campaign,
            revoked_bundle,
            modulus=MODULUS,
            exponent=EXPONENT,
            observed_sid=SID,
            now=_CAMPAIGN_WHEN,
            account_id=ACCOUNT,
        )
        == "GRANT_REVOKED"
    )
    expired_campaign, expired_revocation = _signed_campaign()
    assert (
        classify_offline_campaign_fixture(
            expired_campaign,
            expired_revocation,
            modulus=MODULUS,
            exponent=EXPONENT,
            observed_sid=SID,
            now=datetime(2026, 12, 15, tzinfo=UTC),
            account_id=ACCOUNT,
        )
        == "GRANT_EXPIRED"
    )
    assert (
        classify_offline_campaign_fixture(
            campaign,
            revocation,
            modulus=MODULUS,
            exponent=EXPONENT,
            observed_sid="S-1-5-21-0-0-0-0",
            now=_CAMPAIGN_WHEN,
            account_id=ACCOUNT,
        )
        == "IDENTITY_MISMATCH"
    )
    assert (
        classify_offline_campaign_fixture(
            campaign,
            revocation,
            modulus=MODULUS,
            exponent=EXPONENT,
            observed_sid=SID,
            now=_CAMPAIGN_WHEN,
            account_id="other-account",
        )
        == "ACCOUNT_MISMATCH"
    )
    rolled_campaign, _rolled = _signed_campaign(generation=2)
    _current, stale_revocation = _signed_campaign(generation=1)
    assert (
        classify_offline_campaign_fixture(
            rolled_campaign,
            stale_revocation,
            modulus=MODULUS,
            exponent=EXPONENT,
            observed_sid=SID,
            now=_CAMPAIGN_WHEN,
            account_id=ACCOUNT,
        )
        == "GRANT_REVOCATION_MISMATCH"
    )


def test_missing_signed_campaign_stays_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    def absent() -> None:
        raise GrantError("CAMPAIGN_NOT_INSTALLED")

    monkeypatch.setattr("swingtrade.alpaca_paper_lifecycle.authorize_campaign", absent)
    assert _verify() == "CAMPAIGN_NOT_INSTALLED"


def test_writer_identity_mismatch_is_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.authorize_campaign", lambda: None
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.installed_writer_blob",
        lambda: "0" * 40,
    )
    assert _verify() == "WRITER_IDENTITY_MISMATCH"


def test_caller_sha_cannot_replace_checkout_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_m13_acceptance.checkout_identity",
        lambda: {"commit": "a" * 40, "tree": "b" * 40, "status": "VERIFIED"},
    )
    assert bind_release_source_identity("a" * 40, "b" * 40) == "SOURCE_IDENTITY_BOUND"
    assert (
        bind_release_source_identity("c" * 40, "b" * 40) == "SOURCE_INTEGRITY_MISMATCH"
    )
    assert (
        bind_release_source_identity(
            "a" * 40, "b" * 40, claimed_commit="d" * 40
        )
        == "SOURCE_INTEGRITY_MISMATCH"
    )


def test_classifier_result_cannot_open_dispatch() -> None:
    with pytest.raises(GrantError) as caught:
        dispatch_paper_order(
            _order(),
            broker_client_order_id=identities(_order(), observed_at=_NOW)[2],
        )
    assert caught.value.reason == "ORDER_DURABILITY_UNAVAILABLE"
    with pytest.raises(GrantError) as route:
        classify_route("POST", "https://paper-api.alpaca.markets/v2/orders")
    assert route.value.reason == "ORDER_DURABILITY_UNAVAILABLE"
    with pytest.raises(GrantError) as live:
        classify_route("POST", "https://api.alpaca.markets/v2/orders")
    assert live.value.reason == "LIVE_HOST_DENIED"
    with pytest.raises(GrantError) as denied:
        classify_route("POST", "https://paper-api.alpaca.markets/v2/account")
    assert denied.value.reason == "ROUTE_DENIED"


def test_release_verifier_source_has_no_network_or_credential_path() -> None:
    source = inspect.getsource(verify_paper_release_readiness)
    fixture = inspect.getsource(classify_offline_campaign_fixture)
    for text in (source, fixture):
        assert "load_privileged_credentials" not in text
        assert "urllib" not in text
        assert "paper_https_order_transport" not in text
        assert "APCA-API" not in text
