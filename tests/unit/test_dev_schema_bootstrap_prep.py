"""Offline deny-gate checks for bootstrap preparation. No database connection."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from migrations_dev.env import invoke_development_environment
from migrations_dev.plan import (
    CAMPAIGN_STATE_PATH,
    DATABASE_EXECUTION_EFFECTIVE,
    GRANT_SQL,
    HEAD,
    REQUIRED_SYSTEM_IDENTIFIER,
    STAGE_E_CERTIFIED,
    TRUST_ANCHOR_MODULUS,
    DevSchemaRejected,
    Inventory,
    authorization_problem,
    campaign_status_problem,
    chain_problems,
    execution_attestation_problem,
    execution_block,
    grant_problems,
    inventory_problems,
    parse_target,
    reconcile,
    trust_anchor_problem,
)

ROOT = Path(__file__).resolve().parents[2]


def test_standing_execution_constants_remain_closed() -> None:
    assert TRUST_ANCHOR_MODULUS is None
    assert STAGE_E_CERTIFIED is False
    assert DATABASE_EXECUTION_EFFECTIVE is False
    assert CAMPAIGN_STATE_PATH == ""
    assert execution_block() == "SECURITY_PREREQUISITE_BLOCKED"
    assert execution_attestation_problem("status=BOUND") == "TRUST_ANCHOR_ABSENT"
    assert trust_anchor_problem(None, 65537) == "TRUST_ANCHOR_ABSENT"


def test_wrong_host_port_database_and_executor_are_rejected() -> None:
    cases = (
        (
            "postgresql+psycopg://swingtrade_migrator@localhost:5433/swingtrade_receipt_dev",
            "localhost_alias",
        ),
        (
            "postgresql+psycopg://swingtrade_migrator@127.0.0.1:5432/swingtrade_receipt_dev",
            "PORT_5432_REJECTED",
        ),
        (
            "postgresql+psycopg://swingtrade_migrator@127.0.0.1:5433/swingtrade_receipt_test",
            "TEST_DATABASE_REJECTED",
        ),
        (
            "postgresql+psycopg://swingtrade_app@127.0.0.1:5433/swingtrade_receipt_dev",
            "APP_EXECUTOR_REJECTED",
        ),
        (
            "postgresql+psycopg://postgres@127.0.0.1:5433/swingtrade_receipt_dev",
            "SUPERUSER_REJECTED",
        ),
    )
    for raw, code in cases:
        with pytest.raises(DevSchemaRejected) as caught:
            parse_target(raw)
        assert caught.value.code == code


def test_wrong_cluster_identifier_constant_is_fixed() -> None:
    assert REQUIRED_SYSTEM_IDENTIFIER == 7707684291752896980
    source = (ROOT / "migrations_dev" / "plan.py").read_text(encoding="utf-8")
    assert "7707684291752896980" in source
    assert "REQUIRED_SYSTEM_IDENTIFIER = 7707684291752896980" in source


def test_forged_and_unsigned_authorization_cannot_succeed() -> None:
    problem = authorization_problem(
        '{"payload":{},"signature":"Zm9yZ2Vk"}',
        modulus=None,
        exponent=65537,
        identity=("0" * 40, "1" * 40),
        windows_identity="operator",
        now=__import__("datetime").datetime.now(__import__("datetime").UTC),
        campaign_text="campaign_id=LANE4\nstatus=NOT_STARTED\n",
        migration_ok=True,
    )
    assert problem in {"AUTHORIZATION_MALFORMED", "TRUST_ANCHOR_ABSENT"}
    assert execution_attestation_problem('{"payload":{},"signature":"x"}') == (
        "TRUST_ANCHOR_ABSENT"
    )


def test_attacker_controlled_key_is_not_a_trust_anchor() -> None:
    assert TRUST_ANCHOR_MODULUS is None
    undersized = (1 << 1024) + 1
    assert trust_anchor_problem(undersized, 65537) == "TRUST_ANCHOR_ABSENT"
    source = (ROOT / "migrations_dev" / "plan.py").read_text(encoding="utf-8")
    assert "TRUST_ANCHOR_MODULUS: int | None = None" in source
    alpaca = (ROOT / "src" / "swingtrade" / "alpaca_paper_grant.py").read_text(
        encoding="utf-8"
    )
    assert "PRODUCTION_PUBLIC_MODULUS" in alpaca
    assert "PRODUCTION_PUBLIC_MODULUS" not in source


def test_unauthorized_revision_and_unapproved_grants_are_rejected() -> None:
    from migrations_dev.plan import CHAIN

    assert "REVISION_BEYOND_CEILING" in chain_problems((*CHAIN, ("0005_more", HEAD)))
    extra = GRANT_SQL + ("GRANT ALL ON domain_events TO swingtrade_app",)
    assert grant_problems(extra) == ["PRIVILEGE_REJECTED"]
    missing_update = (
        "GRANT SELECT, INSERT ON domain_events TO swingtrade_app",
        "GRANT SELECT, INSERT ON idempotency_records TO swingtrade_app",
        "GRANT SELECT, INSERT ON order_intents TO swingtrade_app",
        "GRANT SELECT, INSERT ON outbox_items TO swingtrade_app",
        "GRANT SELECT, INSERT ON instruction_receipts TO swingtrade_app",
    )
    assert grant_problems(missing_update) == ["PRIVILEGE_REJECTED"]
    assert grant_problems(GRANT_SQL) == []


def test_replay_partial_schema_and_ambiguous_inventory_are_rejected() -> None:
    started = "campaign_id=LANE4BOOT\nstatus=STARTED\n"
    assert campaign_status_problem(started, "LANE4BOOT") == "CAMPAIGN_REPLAY_REJECTED"
    verified = "campaign_id=LANE4BOOT\nstatus=COMMITTED_VERIFIED\n"
    assert campaign_status_problem(verified, "LANE4BOOT") == "CAMPAIGN_REPLAY_REJECTED"
    ambiguous = Inventory(None, frozenset(), outcome="ambiguous")
    assert inventory_problems(ambiguous) == ["AMBIGUOUS_RETRY_REJECTED"]
    assert reconcile(ambiguous) == "AMBIGUOUS_RETRY_REJECTED"
    partial = Inventory(None, frozenset({"order_intents"}))
    assert inventory_problems(partial) == ["UNEXPECTED_OBJECTS"]


def test_environment_overrides_and_missing_manifest_do_not_open_the_entry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("SWINGTRADE_DEV_SCHEMA_MANIFEST", raising=False)
    monkeypatch.setenv("SWINGTRADE_STAGE_E_CERTIFIED", "true")
    assert invoke_development_environment() == "POLICY_OVERRIDE_REJECTED"
    monkeypatch.delenv("SWINGTRADE_STAGE_E_CERTIFIED", raising=False)
    monkeypatch.setenv("SWINGTRADE_DATABASE_EXECUTION_EFFECTIVE", "true")
    assert invoke_development_environment() == "POLICY_OVERRIDE_REJECTED"
    monkeypatch.delenv("SWINGTRADE_DATABASE_EXECUTION_EFFECTIVE", raising=False)
    monkeypatch.setenv("SWINGTRADE_TRUST_ANCHOR_MODULUS", "123")
    assert invoke_development_environment() == "POLICY_OVERRIDE_REJECTED"
    monkeypatch.delenv("SWINGTRADE_TRUST_ANCHOR_MODULUS", raising=False)
    assert invoke_development_environment() == "MANIFEST_MISSING"


def test_protected_paths_and_revision_bytes_remain_unmodified() -> None:
    guard = (ROOT / "migrations" / "env.py").read_bytes()
    assert b"swingtrade_receipt_test" in guard
    plan = (ROOT / "migrations_dev" / "plan.py").read_text(encoding="utf-8")
    assert "STAGE_E_CERTIFIED = False" in plan
    assert "DATABASE_EXECUTION_EFFECTIVE = False" in plan
    env = (ROOT / "migrations_dev" / "env.py").read_text(encoding="utf-8")
    assert "execution_attestation_problem" in env
    assert os.environ.get("SWINGTRADE_DEV_POSTGRES_URL") in {None, ""}
