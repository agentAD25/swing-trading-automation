"""Unattended PAPER runtime checks. Synthetic only. No broker POST."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from swingtrade.alpaca_paper_credential_inventory import canonical_names
from swingtrade.alpaca_paper_delegated_signer import (
    issue_delegation,
    refuse_root_runtime_authority,
    sign_operational_release,
    verify_delegation,
)
from swingtrade.alpaca_paper_durable_recovery import (
    classify_consume_record,
    classify_restart_state,
    recovery_decision,
)
from swingtrade.alpaca_paper_full_market_authorization import (
    renew_standing_session,
    require_order_entry_window,
    require_runtime_window,
)
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_market_calendar import (
    classify_market_window,
    require_broker_clock,
)
from swingtrade.alpaca_paper_premarket_readiness import evaluate_premarket_readiness
from swingtrade.alpaca_paper_runtime_custody import protect_bytes, unprotect_bytes
from swingtrade.alpaca_paper_standing_authorization import (
    STANDING_DECISION,
    instruction_authorized,
    load_standing_authorization,
)
from swingtrade.alpaca_paper_unattended_runtime import (
    dispatch_production_cli,
    issue_operational_release,
    process_instruction,
    renew_runtime_session,
)

# Monday 2026-12-21 10:00 ET = 15:00 UTC
_REGULAR = datetime(2026, 12, 21, 15, 0, tzinfo=UTC)
_PREMARKET = datetime(2026, 12, 21, 13, 30, tzinfo=UTC)
_AFTERNOON = datetime(2026, 12, 21, 19, 0, tzinfo=UTC)
_CLOSE = datetime(2026, 12, 21, 21, 0, tzinfo=UTC)
_POSTMARKET = datetime(2026, 12, 21, 21, 30, tzinfo=UTC)
_EARLY_CLOSE = datetime(2026, 11, 27, 18, 30, tzinfo=UTC)
_HOLIDAY = datetime(2026, 12, 25, 15, 0, tzinfo=UTC)


def _synthetic_submit() -> object:
    submit = type("S", (), {})()
    submit.synthetic_boundary = True
    submit.exchange = lambda _request: None
    return submit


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


def _consume(**overrides: str) -> dict[str, str]:
    values = {
        "release_id": "rel_fixture",
        "instruction_id": "direct_aapl_test_a",
        "campaign_id": "lane2t_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        "account_namespace": "lane2a_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        "economic_digest": "a" * 64,
        "intent_id": "intent1",
        "client_order_id": "client1",
        "attempt_id": "claim1",
        "operation": "POST https://paper-api.alpaca.markets/v2/orders",
        "environment": "PAPER_VALIDATION",
    }
    values.update(overrides)
    return values


def _usable_probes() -> dict[str, object]:
    return {
        name: (lambda: "USABLE")
        for name in (
            "signing",
            "delegated_signer",
            "database",
            "application_role",
            "broker",
            "paper_account",
            "campaign",
            "revocation",
            "source_ingestion",
            "runtime_service",
        )
    }


def test_canonical_credential_names_are_stable() -> None:
    names = canonical_names()
    assert "RSA Signing Key Password" in names
    assert "PostgreSQL App Password" in names
    assert "Lane 3 Handoff Authentication Key" in names


def test_dpapi_roundtrip_does_not_echo_secret() -> None:
    protected = protect_bytes(b"synthetic-runtime-secret")
    assert b"synthetic-runtime-secret" not in protected
    assert unprotect_bytes(protected) == b"synthetic-runtime-secret"


def test_standing_authorization_refuses_wildcard_and_live(tmp_path: Path) -> None:
    path = tmp_path / "authorization.json"
    path.write_text(__import__("json").dumps(_policy(instruments=["*"])), encoding="utf-8")
    with pytest.raises(GrantError) as caught:
        load_standing_authorization(path, now=_REGULAR)
    assert caught.value.reason == "UNRESTRICTED_INSTRUMENTS_DENIED"
    path.write_text(__import__("json").dumps(_policy(live="AUTHORIZED")), encoding="utf-8")
    with pytest.raises(GrantError) as live:
        load_standing_authorization(path, now=_REGULAR)
    assert live.value.reason == "LIVE_DENIED"


def test_unauthorized_instruction_produces_zero_submissions() -> None:
    result = process_instruction(
        _instruction(symbol="MSFT", source="STATSEDGE", limit_price="10"),
        policy=_policy(),
        submit=_synthetic_submit(),
        now=_REGULAR,
    )
    assert result["submit_calls"] == 0
    assert result["reason"] == "CAMPAIGN_EXTENSION_REQUIRED"


def test_uncertain_execution_is_not_retried() -> None:
    calls = {"n": 0}

    def _exchange(_request: dict[str, str]) -> None:
        calls["n"] += 1

    submit = type("S", (), {})()
    submit.synthetic_boundary = True
    submit.exchange = _exchange
    result = process_instruction(
        _instruction(limit_price="10", uncertain="True"),
        policy=_policy(),
        submit=submit,
        now=_REGULAR,
    )
    assert result["submit_calls"] == 0
    assert result["reason"] == "UNCERTAIN_EXECUTION_NO_RETRY"
    assert calls["n"] == 0


def test_authorized_synthetic_instruction_can_submit_once() -> None:
    calls = {"n": 0}

    def _exchange(_request: dict[str, str]) -> None:
        calls["n"] += 1

    submit = type("S", (), {})()
    submit.synthetic_boundary = True
    submit.exchange = _exchange
    result = process_instruction(
        _instruction(limit_price="10"),
        policy=_policy(),
        submit=submit,
        now=_REGULAR,
    )
    assert result["submit_calls"] == 1
    assert calls["n"] == 1


def test_instruction_authorized_rejects_notional() -> None:
    with pytest.raises(GrantError) as caught:
        instruction_authorized(
            _policy(),
            symbol="AAPL",
            side="BUY",
            source="DIRECT_AAPL",
            quantity="1",
            limit_price="501",
        )
    assert caught.value.reason == "NOTIONAL_LIMIT"


def test_premarket_readiness_never_submits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_premarket_readiness.checkout_identity",
        lambda: {"status": "VERIFIED", "commit": "c", "tree": "t"},
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_premarket_readiness.require_accepted_writer",
        lambda: None,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_premarket_readiness.classify_final_writer_evidence",
        lambda: "EVIDENCE_BOUND",
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_premarket_readiness.classify_release_consume_evidence",
        lambda: "EVIDENCE_BOUND",
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_premarket_readiness.classify_runtime_evidence",
        lambda: "EVIDENCE_BOUND",
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_premarket_readiness.inspect_installed_publication",
        lambda: ("PUBLICATION_VERIFIED", "SESSION_CURRENT"),
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_premarket_readiness.load_standing_authorization",
        lambda now=None: _policy(),
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_premarket_readiness.custody_available",
        lambda _target: True,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_premarket_readiness.installed_writer_blob",
        lambda: "b84e99908dd4cc3261fe6b5a4cbe49830a5b4c48",
    )
    report = evaluate_premarket_readiness(
        now=_PREMARKET,
        probes=_usable_probes(),  # type: ignore[arg-type]
        consume_classes=["A", "A"],
    )
    assert report["submit_calls"] == 0
    assert report["live"] == "DENIED"
    assert report["status"] == "READY"
    assert report["prompts"] == 0


def test_market_calendar_windows() -> None:
    assert classify_market_window(_PREMARKET) == "PREMARKET"
    assert classify_market_window(_REGULAR) == "REGULAR_ORDER_ENTRY"
    assert classify_market_window(_AFTERNOON) == "REGULAR_ORDER_ENTRY"
    assert classify_market_window(_CLOSE) == "POSTMARKET"
    assert classify_market_window(_POSTMARKET) == "POSTMARKET"
    assert classify_market_window(_HOLIDAY) == "HOLIDAY"
    assert classify_market_window(_EARLY_CLOSE) == "POSTMARKET"


def test_startup_before_open_and_open_transition_without_prompt() -> None:
    require_runtime_window(_policy(), now=_PREMARKET)
    with pytest.raises(GrantError) as closed:
        require_order_entry_window(_policy(), now=_PREMARKET)
    assert closed.value.reason == "ORDER_ENTRY_WINDOW_CLOSED"
    opened = process_instruction(
        _instruction(limit_price="10"),
        policy=_policy(),
        submit=_synthetic_submit(),
        now=_REGULAR,
    )
    assert opened["submit_calls"] == 1


def test_session_expiration_renews_under_standing_authority() -> None:
    started = _REGULAR - timedelta(hours=3)
    status = renew_runtime_session(
        _policy(),
        now=_AFTERNOON,
        session_started_at=started,
    )
    assert status == "RUNTIME_SESSION_RENEWED"
    renewed = renew_standing_session(
        _policy(),
        now=_AFTERNOON,
        session_started_at=started,
    )
    assert renewed["status"] == "RUNTIME_SESSION_RENEWED"


def test_holiday_and_expired_authority_refuse_submission() -> None:
    holiday = process_instruction(
        _instruction(limit_price="10"),
        policy=_policy(expires_at="2026-12-26T22:00:00Z"),
        submit=_synthetic_submit(),
        now=_HOLIDAY,
    )
    assert holiday["submit_calls"] == 0
    expired = process_instruction(
        _instruction(limit_price="10"),
        policy=_policy(expires_at="2026-12-21T14:00:00Z"),
        submit=_synthetic_submit(),
        now=_REGULAR,
    )
    assert expired["submit_calls"] == 0
    assert expired["reason"] == "STANDING_AUTHORIZATION_EXPIRED"


def test_historical_records_do_not_block_and_current_replay_does() -> None:
    historical = process_instruction(
        _instruction(limit_price="10"),
        policy=_policy(),
        submit=_synthetic_submit(),
        now=_REGULAR,
        consume_classes=["A", "A", "B"],
    )
    assert historical["submit_calls"] == 1
    replay = process_instruction(
        _instruction(limit_price="10"),
        policy=_policy(),
        submit=_synthetic_submit(),
        now=_REGULAR,
        consume_classes=["C"],
    )
    assert replay["submit_calls"] == 0
    assert replay["reason"] == "PRIOR_TEST_A_CONSUMPTION"


def test_unknown_broker_submission_does_not_resubmit() -> None:
    result = process_instruction(
        _instruction(limit_price="10"),
        policy=_policy(),
        submit=_synthetic_submit(),
        now=_REGULAR,
        submission_state="UNKNOWN",
    )
    assert result["submit_calls"] == 0
    assert result["reason"] == "UNCERTAIN_EXECUTION_NO_RETRY"


def test_revoked_policy_missing_activation_and_live_endpoint() -> None:
    revoked = process_instruction(
        _instruction(limit_price="10"),
        policy=_policy(revoked=True),
        submit=_synthetic_submit(),
        now=_REGULAR,
    )
    assert revoked["submit_calls"] == 0
    closed = dispatch_production_cli(_instruction(limit_price="10"), policy=_policy(), now=_REGULAR)
    assert closed["submit_calls"] == 0
    assert closed["status"] == "BLOCKED"
    assert closed["reason"] in {
        "UNATTENDED_RUNTIME_NOT_ACTIVATED",
        "PREMARKET_READINESS_BLOCKED",
        "STANDING_AUTHORIZATION_ABSENT",
        "DELEGATED_SIGNER_UNAVAILABLE",
        "ORDER_DURABILITY_UNAVAILABLE",
        "POSTGRESQL_APP_PASSWORD_UNAVAILABLE",
        "CREDENTIAL_USABILITY_UNVALIDATED",
        "CAMPAIGN_CONTINUATION_REQUIRED",
        "CAMPAIGN_EXPIRED",
    }
    live = process_instruction(
        _instruction(limit_price="10", live_endpoint="True"),
        policy=_policy(),
        submit=_synthetic_submit(),
        now=_REGULAR,
    )
    assert live["submit_calls"] == 0
    assert live["reason"] == "LIVE_DENIED"


def test_daily_and_campaign_ceilings() -> None:
    daily = process_instruction(
        _instruction(limit_price="10"),
        policy=_policy(),
        submit=_synthetic_submit(),
        now=_REGULAR,
        daily_count=3,
    )
    campaign = process_instruction(
        _instruction(limit_price="10"),
        policy=_policy(),
        submit=_synthetic_submit(),
        now=_REGULAR,
        campaign_count=8,
    )
    assert daily["reason"] == "DAILY_CEILING_REJECTED"
    assert campaign["reason"] == "CAMPAIGN_CEILING_REJECTED"
    assert daily["submit_calls"] == 0
    assert campaign["submit_calls"] == 0


def test_durable_recovery_classification() -> None:
    assert classify_consume_record(_consume()) == "A"
    assert classify_consume_record(_consume(campaign_id="camp", account_namespace="acct")) == "A"
    current = _consume(
        campaign_id="c1213953d70ceb813eb80",
        account_namespace="ab58feb2b15a1b57985a9",
        economic_digest="3c62f2951df39e295c7a8cf6e29571725c8a9fbceaee8b94f94bb12884005e49",
        intent_id="i1",
        client_order_id="c1",
        attempt_id="a1",
    )
    assert classify_consume_record(current) == "C"
    unrelated = dict(current)
    unrelated["instruction_id"] = "statsedge_track_b"
    assert classify_consume_record(unrelated) == "B"
    assert classify_consume_record(_consume(campaign_id="")) == "D"
    historical = dict(current)
    historical["economic_digest"] = (
        "1ae9fe1d0dec8d324169a70178e2c88f6205013bf711e602802d57d40d766e98"
    )
    historical["release_id"] = (
        "b36fac7134521dbfe151cc19c8bb631557db8dfef6333f97dce3907d93791e9d"
    )
    historical["intent_id"] = "id02c9078a58ed7d"
    historical["client_order_id"] = "c559087b0b2ef52f"
    historical["attempt_id"] = "c6ea255091d7aaaa"
    assert classify_consume_record(historical) == "H"
    forged = dict(historical)
    forged["economic_digest"] = "b" * 64
    assert classify_consume_record(forged) == "D"
    assert recovery_decision(["A", "B"]) == "DURABLE_STATE_CLEAR"
    assert recovery_decision(["A", "A", "A", "A", "H"]) == "HISTORICAL_TEST_A_QUARANTINED"
    assert (
        classify_restart_state(
            consume_classes=["A", "A", "A", "A", "H"],
            submission_state="ABSENT",
            instruction_id="direct_aapl_test_a",
        )
        == "HISTORICAL_TEST_A_QUARANTINED"
    )
    assert (
        classify_restart_state(
            consume_classes=["A", "A", "A", "A", "H"],
            submission_state="ABSENT",
            instruction_id="direct_aapl_replacement_01",
        )
        == "RESTART_CLEAR"
    )
    assert classify_restart_state(consume_classes=["A"], submission_state="UNKNOWN") == (
        "UNCERTAIN_EXECUTION_NO_RETRY"
    )


def test_delegated_signer_and_revocation() -> None:
    root = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    delegated = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_pem = delegated.public_key().public_bytes(
        encoding=Encoding.PEM,
        format=PublicFormat.SubjectPublicKeyInfo,
    )
    document = issue_delegation(
        root,
        delegated_public_pem=public_pem,
        campaign_id="paper-campaign-1",
        expires_at="2027-01-04T21:33:36Z",
        generation=1,
    )
    verify_delegation(document, root.public_key(), now=_REGULAR, expected_generation=1)
    signature = sign_operational_release(
        delegated,
        b"release-bytes",
        document,
        root.public_key(),
    )
    assert signature != b""
    revoked = dict(document)
    revoked["revoked"] = True
    with pytest.raises(GrantError) as caught:
        verify_delegation(revoked, root.public_key(), now=_REGULAR)
    assert caught.value.reason == "DELEGATED_SIGNER_REVOKED"
    with pytest.raises(GrantError) as root_denied:
        refuse_root_runtime_authority()
    assert root_denied.value.reason == "ROOT_AUTHORITY_DENIED"


def test_release_issuance_requires_delegated_signer() -> None:
    blocked = issue_operational_release(
        _instruction(),
        policy=_policy(),
        now=_REGULAR,
        delegated_ready=False,
    )
    prepared = issue_operational_release(
        _instruction(),
        policy=_policy(),
        now=_REGULAR,
        delegated_ready=True,
    )
    assert blocked["reason"] == "DELEGATED_SIGNER_UNAVAILABLE"
    assert prepared["status"] == "RELEASE_PREPARED"
    assert prepared["submit_calls"] == 0


def test_broker_clock_discrepancy_fails_closed() -> None:
    require_broker_clock(_REGULAR, _REGULAR)
    with pytest.raises(GrantError) as caught:
        require_broker_clock(_REGULAR, _REGULAR + timedelta(seconds=30))
    assert caught.value.reason == "BROKER_CLOCK_DISCREPANCY"


def test_market_close_refuses_new_order_entry() -> None:
    result = process_instruction(
        _instruction(limit_price="10"),
        policy=_policy(),
        submit=_synthetic_submit(),
        now=_CLOSE,
    )
    assert result["submit_calls"] == 0
    assert result["reason"] == "ORDER_ENTRY_WINDOW_CLOSED"
