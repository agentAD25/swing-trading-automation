"""Campaign signature attacks. The signer is the synthetic test key."""

from __future__ import annotations

import hashlib
import inspect
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from swingtrade.alpaca_paper_campaign import (
    CAMPAIGN_NAME,
    READ_PATHS,
    _authorize_published,
    _confirm_bound,
    _session_start,
    authorize_campaign,
    canonical_campaign,
    classify_route,
    publication_high,
    publication_seal,
    read_budget_allowed,
    require_attended_session,
    require_same_account,
    verify_campaign,
)
from swingtrade.alpaca_paper_grant import (
    PRODUCTION_PUBLIC_EXPONENT,
    PRODUCTION_PUBLIC_MODULUS,
    GrantError,
)
from tests.unit.test_alpaca_paper_support import ACCOUNT, EXPONENT, MODULUS, SID, sign

_WHEN = datetime(2026, 12, 6, 15, 0, tzinfo=UTC)


def test_production_campaign_entry_has_no_caller_key(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assert inspect.signature(authorize_campaign).parameters == {}
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_campaign.program_data_directory",
        lambda: tmp_path / "absent-program-data",
    )
    with pytest.raises(GrantError) as caught:
        authorize_campaign()
    assert caught.value.reason in {
        "CAMPAIGN_NOT_INSTALLED",
        "GRANT_NOT_INSTALLED",
        "RUNTIME_PLATFORM_DENIED",
    }


def test_production_read_does_not_consult_the_standing_grant(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    def denied() -> object:
        raise AssertionError("standing grant")

    monkeypatch.setattr("swingtrade.alpaca_paper_grant.authorize_production", denied)
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_campaign.program_data_directory",
        lambda: tmp_path / "absent-program-data",
    )
    with pytest.raises(GrantError) as caught:
        authorize_campaign()
    assert caught.value.reason in {
        "CAMPAIGN_NOT_INSTALLED",
        "GRANT_NOT_INSTALLED",
        "RUNTIME_PLATFORM_DENIED",
    }


def test_approved_modulus_rejects_the_synthetic_signer() -> None:
    assert PRODUCTION_PUBLIC_MODULUS is not None
    assert PRODUCTION_PUBLIC_MODULUS.bit_length() == 3072
    assert PRODUCTION_PUBLIC_EXPONENT == 65537
    digest = hashlib.sha256(str(PRODUCTION_PUBLIC_MODULUS).encode("ascii")).hexdigest()
    assert digest == "82f1929fc0a1d785aadb95b56b0b65698141e82dbd537b10b4d413f909e81a88"
    assert PRODUCTION_PUBLIC_MODULUS != MODULUS
    payload, signature, revocation_payload, revocation_signature = _signed()
    with pytest.raises(GrantError) as caught:
        verify_campaign(
            payload,
            signature,
            PRODUCTION_PUBLIC_MODULUS,
            PRODUCTION_PUBLIC_EXPONENT,
            observed_sid=SID,
            now=_WHEN,
            revocation_payload=revocation_payload,
            revocation_signature=revocation_signature,
        )
    assert caught.value.reason == "GRANT_SIGNATURE_INVALID"


def test_missing_revocation_bundle_is_closed(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    root = tmp_path / "swing-trading" / "alpaca-paper-account-read"
    root.mkdir(parents=True)
    (root / "campaign.bundle").write_bytes(b"SWTG1\naa\n{}")
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_campaign.program_data_directory",
        lambda: tmp_path,
    )
    with pytest.raises(GrantError) as caught:
        authorize_campaign()
    if sys.platform == "win32":
        assert caught.value.reason == "CAMPAIGN_NOT_INSTALLED"
    else:
        assert caught.value.reason == "RUNTIME_PLATFORM_DENIED"


def test_attended_session_expires_after_two_hours() -> None:
    start = datetime(2026, 12, 6, 15, 0, tzinfo=UTC)
    require_attended_session(start, start + timedelta(hours=2))
    with pytest.raises(GrantError) as expired:
        require_attended_session(start, start + timedelta(hours=2, seconds=1))
    assert expired.value.reason == "SESSION_EXPIRED"
    with pytest.raises(GrantError) as future:
        require_attended_session(start, start - timedelta(seconds=1))
    assert future.value.reason == "SESSION_UNATTESTED"


def test_session_file_is_reread_and_rejects_a_bad_timestamp(tmp_path: Path) -> None:
    with pytest.raises(GrantError) as missing:
        _session_start(tmp_path)
    assert missing.value.reason == "SESSION_UNATTESTED"
    (tmp_path / "attended-session.txt").write_bytes(b"not-a-time\n")
    with pytest.raises(GrantError) as malformed:
        _session_start(tmp_path)
    assert malformed.value.reason == "SESSION_UNATTESTED"
    (tmp_path / "attended-session.txt").write_bytes(b"2026-12-06T15:00:00Z\n")
    assert _session_start(tmp_path) == _session_start(tmp_path)


def test_publication_swap_does_not_return_the_earlier_grant(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "published"
    current = _publish(root, generation=1, grant_id="campaign0001", revoked=[])
    verified = _authorize_published(
        root,
        modulus=MODULUS,
        exponent=EXPONENT,
        observed_sid=SID,
        now=_WHEN,
    )
    assert verified.grant_id == "campaign0001"
    assert verified.generation == 1
    replacement = _publish_bytes(generation=2, grant_id="campaign0002", revoked=["campaign0001"])
    original = current["_read_exact"]
    seen = {"session": 0}

    def swapping(path: Path) -> bytes:
        blob = original(path)
        if path.name == "attended-session.txt":
            seen["session"] += 1
            if seen["session"] == 1:
                for name, payload in replacement.items():
                    (root / name).write_bytes(payload)
        return blob

    monkeypatch.setattr("swingtrade.alpaca_paper_campaign._read_exact", swapping)
    with pytest.raises(GrantError) as caught:
        _authorize_published(
            root,
            modulus=MODULUS,
            exponent=EXPONENT,
            observed_sid=SID,
            now=_WHEN,
        )
    assert caught.value.reason == "AUTHORIZATION_NOT_COMMITTED"
    monkeypatch.undo()
    with pytest.raises(GrantError) as stale:
        _confirm_bound(verified, root, now=_WHEN)
    assert stale.value.reason == "AUTHORIZATION_NOT_COMMITTED"
    _publish(root, generation=1, grant_id="campaign0001", revoked=[])
    current = _authorize_published(
        root,
        modulus=MODULUS,
        exponent=EXPONENT,
        observed_sid=SID,
        now=_WHEN,
    )
    with pytest.raises(GrantError) as expired:
        _confirm_bound(current, root, now=datetime(2026, 12, 14, tzinfo=UTC))
    assert expired.value.reason == "GRANT_EXPIRED"
    (root / "attended-session.txt").write_bytes(b"2026-12-06T12:00:00Z\n")
    with pytest.raises(GrantError) as session:
        _confirm_bound(current, root, now=_WHEN)
    assert session.value.reason == "SESSION_EXPIRED"


def test_signed_campaign_binds_the_envelope() -> None:
    payload, signature, revocation_payload, revocation_signature = _signed()
    verified = verify_campaign(
        payload,
        signature,
        MODULUS,
        EXPONENT,
        observed_sid=SID,
        now=_WHEN,
        revocation_payload=revocation_payload,
        revocation_signature=revocation_signature,
    )
    assert repr(verified) == "VerifiedCampaign()"
    assert verified.ledger_id == "acctget0001"
    assert verified.daily_ceiling == 30
    require_same_account(ACCOUNT, ACCOUNT)


def test_forged_expired_revoked_and_mismatched_campaigns_fail() -> None:
    payload, signature, revocation_payload, revocation_signature = _signed()
    forged = bytearray(signature)
    forged[0] ^= 1
    _deny(
        lambda: _verify(payload, bytes(forged), revocation_payload, revocation_signature),
        "GRANT_SIGNATURE_INVALID",
    )
    _deny(
        lambda: _verify(
            payload,
            signature,
            revocation_payload,
            revocation_signature,
            observed_sid="S-1-5-21-9-9-9-9",
        ),
        "IDENTITY_MISMATCH",
    )
    later = datetime(2026, 12, 20, tzinfo=UTC)
    _deny(
        lambda: _verify(payload, signature, revocation_payload, revocation_signature, now=later),
        "GRANT_EXPIRED",
    )
    revoked_payload, revoked_signature = _revocation(["campaign0001"])
    _deny(
        lambda: _verify(payload, signature, revoked_payload, revoked_signature),
        "GRANT_REVOKED",
    )
    with pytest.raises(GrantError) as mismatch:
        require_same_account(ACCOUNT, "other-account")
    assert mismatch.value.reason == "ACCOUNT_MISMATCH"
    assert "other-account" not in str(mismatch.value)


def test_live_host_unapproved_route_and_budgets_fail() -> None:
    with pytest.raises(GrantError) as live:
        classify_route("GET", "https://api.alpaca.markets/v2/account")
    assert live.value.reason == "LIVE_HOST_DENIED"
    with pytest.raises(GrantError) as asset:
        classify_route("GET", "https://paper-api.alpaca.markets/v2/assets/TSLA")
    assert asset.value.reason == "ROUTE_DENIED"
    assert classify_route("GET", "https://paper-api.alpaca.markets/v2/clock") == "READ"
    with pytest.raises(GrantError) as order:
        classify_route("POST", "https://paper-api.alpaca.markets/v2/orders")
    assert order.value.reason == "ORDER_DURABILITY_UNAVAILABLE"
    read_budget_allowed("account", 29)
    read_budget_allowed("broker", 99)
    with pytest.raises(GrantError) as account_budget:
        read_budget_allowed("account", 30)
    assert account_budget.value.reason == "READ_BUDGET_EXHAUSTED"
    with pytest.raises(GrantError) as broker_budget:
        read_budget_allowed("broker", 100)
    assert broker_budget.value.reason == "READ_BUDGET_EXHAUSTED"
    wide = _fields(expires_at="2026-12-20T00:00:00Z")
    payload = canonical_campaign(wide)
    _deny(lambda: _verify(payload, sign(payload), *_revocation([])), "CAMPAIGN_WINDOW_REJECTED")


def _verify(
    payload: bytes,
    signature: bytes,
    revocation_payload: bytes,
    revocation_signature: bytes,
    *,
    observed_sid: str = SID,
    now: datetime = _WHEN,
) -> object:
    return verify_campaign(
        payload,
        signature,
        MODULUS,
        EXPONENT,
        observed_sid=observed_sid,
        now=now,
        revocation_payload=revocation_payload,
        revocation_signature=revocation_signature,
    )


def _deny(operation: object, reason: str) -> None:
    with pytest.raises(GrantError) as caught:
        operation()  # type: ignore[operator]
    assert caught.value.reason == reason


def _signed() -> tuple[bytes, bytes, bytes, bytes]:
    payload = canonical_campaign(_fields())
    revocation_payload, revocation_signature = _revocation([])
    return payload, sign(payload), revocation_payload, revocation_signature


def _revocation(revoked: list[str]) -> tuple[bytes, bytes]:
    import json

    payload = json.dumps(
        {"generation": 1, "revoked_grant_ids": revoked},
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return payload, sign(payload)


def _publish(
    root: Path, *, generation: int, grant_id: str, revoked: list[str]
) -> dict[str, object]:
    from swingtrade import alpaca_paper_campaign as campaign

    root.mkdir(parents=True, exist_ok=True)
    for name, payload in _publish_bytes(
        generation=generation, grant_id=grant_id, revoked=revoked
    ).items():
        (root / name).write_bytes(payload)
    return {"_read_exact": campaign._read_exact}


def _publish_bytes(*, generation: int, grant_id: str, revoked: list[str]) -> dict[str, bytes]:
    import json

    payload = canonical_campaign(_fields(revocation_generation=generation, grant_id=grant_id))
    revocation = json.dumps(
        {"generation": generation, "revoked_grant_ids": revoked},
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    campaign = b"SWTG1\n" + sign(payload).hex().encode("ascii") + b"\n" + payload
    revocation_bundle = b"SWTG1\n" + sign(revocation).hex().encode("ascii") + b"\n" + revocation
    return {
        "campaign.bundle": campaign,
        "campaign-revocation.bundle": revocation_bundle,
        "authorization.seal": publication_seal(generation, campaign, revocation_bundle),
        "revocation.high": publication_high(generation),
        "attended-session.txt": b"2026-12-06T15:00:00Z\n",
    }


def _fields(**overrides: object) -> dict[str, object]:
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
