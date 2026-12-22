"""Autonomous PAPER service checks. Synthetic only. No broker POST."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import (
    BestAvailableEncryption,
    Encoding,
    NoEncryption,
    PrivateFormat,
)

from swingtrade.alpaca_paper_campaign_continuation import (
    continuation_window,
    require_continuation_before_expiry,
)
from swingtrade.alpaca_paper_credential_inventory import (
    CANONICAL_OPERATOR_NAMES,
    FORBIDDEN_OPERATOR_PROMPTS,
    canonical_names,
    operator_prompt,
)
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_key_load import classify_key_load, classify_pem_format
from swingtrade.alpaca_paper_production_runtime import (
    deny_root_runtime_signing,
    production_activation_effective,
    run_runtime_cycle,
)
from swingtrade.alpaca_paper_standing_authorization import STANDING_DECISION
from swingtrade.alpaca_paper_trust_root import (
    LOST_KEY_DECISION,
    REPLACEMENT_DECISION,
    SUPERSEDED_FINGERPRINT,
    classify_trust_root,
    preserve_historical_binding,
    public_fingerprint,
    replacement_record,
    require_generation_advance,
    require_replacement_authorization,
)

_REGULAR = datetime(2026, 12, 21, 15, 0, tzinfo=UTC)
_SOURCE = Path(__file__).resolve().parents[2] / "src" / "swingtrade"


def _policy(**overrides: object) -> dict[str, object]:
    values: dict[str, object] = {
        "decision": STANDING_DECISION,
        "environment": "PAPER_VALIDATION",
        "host": "paper-api.alpaca.markets",
        "account_id": "acct",
        "instruments": ["AAPL"],
        "instruction_sources": ["DIRECT_AAPL", "STATSEDGE"],
        "directions": ["BUY"],
        "max_qty": "1",
        "max_notional": "500",
        "max_open": 1,
        "max_position": 1,
        "max_new_per_day": 3,
        "max_new_campaign": 8,
        "order_type": "LIMIT",
        "time_in_force": "DAY",
        "session_hours": 2,
        "instruction_freshness_seconds": 300,
        "expires_at": "2027-01-04T16:42:11Z",
        "revoked": False,
        "emergency_disable": False,
        "live": "DENIED",
    }
    values.update(overrides)
    return values


def _instruction(**overrides: str) -> dict[str, str]:
    values = {
        "symbol": "AAPL",
        "side": "BUY",
        "source": "DIRECT_AAPL",
        "quantity": "1",
        "limit_price": "338",
        "instruction_id": "direct_aapl_test_a",
    }
    values.update(overrides)
    return values


def _synthetic_broker() -> object:
    broker = type("B", (), {})()
    broker.synthetic_boundary = True
    broker.exchange = lambda _request: None
    return broker


def _encrypted_pem(password: bytes) -> bytes:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, BestAvailableEncryption(password))


def test_canonical_operator_names_are_exact() -> None:
    names = canonical_names()
    for name in CANONICAL_OPERATOR_NAMES:
        assert name in names
        assert operator_prompt(name) == name + ": "
    assert "Alpaca PAPER Signing Key Passphrase" not in names
    assert "PostgreSQL Application Runtime Password" not in names


def test_operator_prompts_do_not_use_historical_aliases() -> None:
    scanned = (
        "alpaca_paper_runtime_db.py",
        "alpaca_paper_operational_release.py",
        "alpaca_paper_campaign_sign.py",
        "alpaca_paper_runtime_enrollment.py",
        "alpaca_paper_credential_inventory.py",
    )
    for name in scanned:
        text = (_SOURCE / name).read_text(encoding="utf-8")
        if name == "alpaca_paper_credential_inventory.py":
            continue
        for alias in FORBIDDEN_OPERATOR_PROMPTS:
            assert alias not in text


def test_key_load_classifies_missing_empty_unlock_and_malformed() -> None:
    pem = _encrypted_pem(b"synthetic-password")
    assert classify_pem_format(pem) == "ENCRYPTED_PKCS8"
    assert classify_key_load(b"", "x") == "SIGNING_KEY_ABSENT"
    assert classify_key_load(pem, None) == "CREDENTIAL_MISSING"
    assert classify_key_load(pem, "") == "CREDENTIAL_EMPTY"
    assert classify_key_load(pem, "wrong") == "ENCRYPTED_KEY_UNLOCK_FAILED"
    assert classify_key_load(b"not-a-key", "x") == "SIGNING_KEY_MALFORMED"
    assert classify_key_load(pem, "synthetic-password") == "SIGNING_KEY_UNLOCKED"
    plain = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
        Encoding.PEM,
        PrivateFormat.PKCS8,
        NoEncryption(),
    )
    assert classify_key_load(plain, "unused") == "UNSUPPORTED_ENCRYPTION"


def test_lost_key_recovery_requires_authorization_and_prevents_rollback() -> None:
    with pytest.raises(GrantError) as denied:
        require_replacement_authorization({"live": "DENIED", "economic_expansion": False})
    assert denied.value.reason == "LOST_KEY_RECOVERY_UNAUTHORIZED"
    decision = {
        "lost_key": LOST_KEY_DECISION,
        "replacement": REPLACEMENT_DECISION,
        "live": "DENIED",
        "economic_expansion": False,
    }
    require_replacement_authorization(decision)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    numbers = key.public_key().public_numbers()
    fingerprint = public_fingerprint(numbers.n, numbers.e)
    assert fingerprint != SUPERSEDED_FINGERPRINT
    assert (
        classify_trust_root(
            presented_fingerprint=SUPERSEDED_FINGERPRINT,
            pinned_fingerprint=fingerprint,
        )
        == "SUPERSEDED_AUTHORITY_REVOKED"
    )
    assert (
        classify_trust_root(
            presented_fingerprint=fingerprint,
            pinned_fingerprint=SUPERSEDED_FINGERPRINT,
            replacement_authorized=False,
        )
        == "TRUST_ROOT_REPLACEMENT_UNAUTHORIZED"
    )
    with pytest.raises(GrantError) as rollback:
        require_generation_advance(2, 2)
    assert rollback.value.reason == "TRUST_ROOT_ROLLBACK_DENIED"
    record = replacement_record(
        decision=decision,
        new_modulus=numbers.n,
        new_exponent=numbers.e,
        previous_generation=1,
        proposed_generation=2,
    )
    assert record["campaign_accounting"] == "PRESERVED"
    assert record["release_consumption"] == "PRESERVED"
    assert (
        preserve_historical_binding(
            historical_fingerprint=SUPERSEDED_FINGERPRINT,
            current_fingerprint=fingerprint,
        )
        == "HISTORICAL_EVIDENCE_PRESERVED_SUPERSEDED_ROOT"
    )


def test_production_runtime_stays_closed_without_activation() -> None:
    assert production_activation_effective() is False
    closed = run_runtime_cycle(
        _instruction(),
        policy=_policy(),
        now=_REGULAR,
        delegated_ready=True,
    )
    assert closed["submit_calls"] == 0
    assert closed["reason"] == "UNATTENDED_RUNTIME_NOT_ACTIVATED"
    assert closed["prompts"] == 0


def test_synthetic_cycle_is_not_production_and_renews_session() -> None:
    started = _REGULAR - timedelta(hours=3)
    result = run_runtime_cycle(
        _instruction(limit_price="10"),
        policy=_policy(),
        now=_REGULAR,
        session_started_at=started,
        delegated_ready=True,
        broker=_synthetic_broker(),
        consume_classes=["A", "A", "A"],
    )
    assert result["submit_calls"] == 1
    assert result["production"] is False
    assert result["session"] == "RUNTIME_SESSION_RENEWED"
    assert result["prompts"] == 0


def test_runtime_refuses_replay_uncertain_live_and_unauthorized() -> None:
    replay = run_runtime_cycle(
        _instruction(limit_price="10"),
        policy=_policy(),
        now=_REGULAR,
        delegated_ready=True,
        broker=_synthetic_broker(),
        consume_classes=["C"],
    )
    uncertain = run_runtime_cycle(
        _instruction(limit_price="10"),
        policy=_policy(),
        now=_REGULAR,
        delegated_ready=True,
        broker=_synthetic_broker(),
        submission_state="UNKNOWN",
    )
    live = run_runtime_cycle(
        _instruction(limit_price="10", live_endpoint="True"),
        policy=_policy(),
        now=_REGULAR,
        delegated_ready=True,
        broker=_synthetic_broker(),
    )
    unauthorized = run_runtime_cycle(
        _instruction(symbol="MSFT", source="STATSEDGE", limit_price="10"),
        policy=_policy(),
        now=_REGULAR,
        delegated_ready=True,
        broker=_synthetic_broker(),
    )
    assert replay["submit_calls"] == 0
    assert uncertain["reason"] == "UNCERTAIN_EXECUTION_NO_RETRY"
    assert live["submit_calls"] == 0
    assert unauthorized["submit_calls"] == 0


def test_campaign_continuation_preserves_identity_and_counters() -> None:
    window = continuation_window(now=_REGULAR, daily_count=1, campaign_count=2)
    assert window["campaign_id"] == "paper-campaign-1"
    assert window["preserved_daily_count"] == 1
    assert window["preserved_campaign_count"] == 2
    assert window["identity_replacement"] is False
    assert (
        require_continuation_before_expiry(
            now=_REGULAR,
            expires_at=datetime(2026, 12, 21, 21, 33, 36, tzinfo=UTC),
        )
        == "CAMPAIGN_CONTINUATION_REQUIRED"
    )
    with pytest.raises(GrantError) as caught:
        continuation_window(now=_REGULAR, campaign_id="paper-campaign-2")
    assert caught.value.reason == "CAMPAIGN_IDENTITY_REPLACEMENT_DENIED"


def test_enrollment_refuses_missing_authorization(tmp_path: Path) -> None:
    from swingtrade.alpaca_paper_one_time_enrollment import (
        load_consolidated_decision,
        run_one_time_enrollment,
    )

    with pytest.raises(GrantError) as missing:
        load_consolidated_decision(tmp_path / "absent.json")
    assert missing.value.reason == "CONSOLIDATED_AUTHORIZATION_ABSENT"
    with pytest.raises(GrantError) as denied:
        run_one_time_enrollment(
            decision={"live": "DENIED", "economic_expansion": False},
            rsa_signing_key_password="synthetic-root-password",
            postgres_app_password="synthetic-app-password",
            destination=tmp_path / "root",
            custody=tmp_path / "custody",
        )
    assert denied.value.reason == "LOST_KEY_RECOVERY_UNAUTHORIZED"


def test_authorized_enrollment_preserves_campaign_and_hides_secrets(tmp_path: Path) -> None:
    from swingtrade.alpaca_paper_one_time_enrollment import run_one_time_enrollment
    from swingtrade.alpaca_paper_trust_root import LOST_KEY_DECISION, REPLACEMENT_DECISION

    result = run_one_time_enrollment(
        decision={
            "lost_key": LOST_KEY_DECISION,
            "replacement": REPLACEMENT_DECISION,
            "live": "DENIED",
            "economic_expansion": False,
            "expires_at": "2027-01-04T21:33:36Z",
        },
        rsa_signing_key_password="synthetic-root-password",
        postgres_app_password="synthetic-app-password",
        destination=tmp_path / "root",
        custody=tmp_path / "custody",
    )
    assert result["status"] == "ENROLLMENT_COMPLETE"
    assert result["campaign_id"] == "paper-campaign-1"
    assert result["submit_calls"] == 0
    assert result["secret_printed"] is False
    blob = (tmp_path / "custody" / "app-runtime.dpapi").read_bytes()
    assert b"synthetic-app-password" not in blob
    key = (tmp_path / "root" / "private-key.pem").read_bytes()
    assert b"BEGIN ENCRYPTED PRIVATE KEY" in key
    assert b"synthetic-root-password" not in key
    with pytest.raises(GrantError) as spent:
        run_one_time_enrollment(
            decision={
                "lost_key": LOST_KEY_DECISION,
                "replacement": REPLACEMENT_DECISION,
                "live": "DENIED",
                "economic_expansion": False,
                "expires_at": "2027-01-04T21:33:36Z",
            },
            rsa_signing_key_password="synthetic-root-password",
            postgres_app_password="synthetic-app-password",
            destination=tmp_path / "root",
            custody=tmp_path / "custody",
        )
    assert spent.value.reason == "ENROLLMENT_ALREADY_COMPLETE"


def test_production_dispatch_stays_closed_without_activation() -> None:
    from swingtrade.alpaca_paper_production_runtime import dispatch_production

    result = dispatch_production(_instruction(limit_price="10"), policy=_policy(), now=_REGULAR)
    assert result["submit_calls"] == 0
    assert result["status"] == "BLOCKED"
    assert result["live"] == "DENIED"
    live = dispatch_production(
        _instruction(limit_price="10", live_endpoint="True"),
        policy=_policy(),
        now=_REGULAR,
    )
    assert live["reason"] == "LIVE_DENIED"
    assert live["submit_calls"] == 0


def test_missing_enrolled_sid_fails_closed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from swingtrade.alpaca_paper_runtime_custody import require_enrolled_identity

    monkeypatch.setattr(
        "swingtrade.alpaca_paper_runtime_custody.custody_directory",
        lambda: tmp_path / "missing-custody",
    )
    with pytest.raises(GrantError) as caught:
        require_enrolled_identity()
    assert caught.value.reason == "RUNTIME_IDENTITY_ACCESS_FAILURE"


def test_uncertain_submission_reconciles_without_resubmit() -> None:
    from swingtrade.alpaca_paper_production_runtime import (
        dispatch_production,
        reconcile_uncertain_submission,
    )

    report = reconcile_uncertain_submission("UNKNOWN")
    assert report["submit_calls"] == 0
    assert report["resubmit"] is False
    result = dispatch_production(
        _instruction(limit_price="10"),
        policy=_policy(),
        now=_REGULAR,
        submission_state="UNKNOWN",
    )
    assert result["reason"] == "UNCERTAIN_EXECUTION_NO_RETRY"
    assert result["submit_calls"] == 0


def test_root_runtime_signing_is_denied() -> None:
    with pytest.raises(GrantError) as caught:
        deny_root_runtime_signing()
    assert caught.value.reason == "ROOT_AUTHORITY_DENIED"


def test_dpapi_canary_does_not_echo_secret() -> None:
    from swingtrade.alpaca_paper_runtime_custody import protect_bytes, unprotect_bytes

    protected = protect_bytes(b"canary-secret-value")
    assert b"canary-secret-value" not in protected
    assert unprotect_bytes(protected) == b"canary-secret-value"
