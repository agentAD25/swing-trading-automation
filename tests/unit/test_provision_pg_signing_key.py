"""Disposable signing-key provisioning tests. No production key is created."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from provision_pg_signing_key import (  # type: ignore[import-untyped]
    DISPOSABLE_TEST_FIXTURE,
    KEY_NAME,
    PACKET_NAME,
    PRODUCTION_CUSTODY,
    acl_problem,
    cursor_environment_problem,
    independent_fingerprint,
    isolation_problem,
    overwrite_problem,
    provision,
    public_packet,
    resolved_custody_problem,
)

from migrations_dev.plan import ALPACA_PUBLIC_MODULUS, TRUST_ANCHOR_MODULUS

ROOT = Path(__file__).resolve().parents[2]


def _acl(operator: str) -> str:
    return (
        f"{KEY_NAME} NT AUTHORITY\\SYSTEM:(F)\n"
        "        BUILTIN\\Administrators:(F)\n"
        f"        {operator}:(F)\n"
    )


def test_fixture_provision_writes_only_public_packet(tmp_path: Path) -> None:
    custody = tmp_path / "custody"
    packet = provision(
        custody,
        source_root=ROOT,
        passphrase_reader=lambda _prompt: "fixture-passphrase",
        current_identity="operator-test",
        cursor_identity="cursor-test",
        fixture_label=DISPOSABLE_TEST_FIXTURE,
        acl_reader=lambda _path, operator: _acl(operator),
    )
    stored = json.loads((custody / PACKET_NAME).read_text(encoding="utf-8"))
    key_bytes = (custody / KEY_NAME).read_bytes()
    assert packet == stored
    assert set(stored) == {"bits", "exponent", "fingerprint", "modulus"}
    assert stored["bits"] >= 3072
    assert stored["exponent"] == 65537
    assert stored["fingerprint"] == independent_fingerprint(int(str(stored["modulus"])), 65537)
    assert b"BEGIN ENCRYPTED PRIVATE KEY" in key_bytes
    assert b"fixture-passphrase" not in key_bytes
    assert "fixture-passphrase" not in json.dumps(stored)
    assert TRUST_ANCHOR_MODULUS is None


def test_overwrite_forbidden_paths_and_cursor_isolation(tmp_path: Path) -> None:
    custody = tmp_path / "custody"
    custody.mkdir()
    (custody / KEY_NAME).write_text("existing\n", encoding="utf-8")
    assert overwrite_problem(custody) == "KEY_OVERWRITE_REJECTED"
    assert resolved_custody_problem(ROOT / "docs", source_root=ROOT) == "CUSTODY_PATH_REJECTED"
    assert (
        resolved_custody_problem(
            Path(r"D:\SwingTrade\PostgreSQL16\data\keys"),
            source_root=ROOT,
        )
        == "CUSTODY_PATH_REJECTED"
    )
    assert resolved_custody_problem(PRODUCTION_CUSTODY, source_root=ROOT) is None
    assert isolation_problem("same-user", "same-user") == "CURSOR_IDENTITY_NOT_ISOLATED"
    assert isolation_problem("operator", None) == "CURSOR_IDENTITY_UNAVAILABLE"
    assert isolation_problem("operator", "cursor-agent") is None
    assert cursor_environment_problem({"CURSOR_TRACE_ID": "1"}) == "CURSOR_ENVIRONMENT_REJECTED"
    assert cursor_environment_problem({}) is None


def test_acl_and_alpaca_refusal() -> None:
    assert acl_problem(_acl("operator-test"), "operator-test") is None
    assert acl_problem("Everyone:(F)\noperator-test:(F)\n", "operator-test") == "ACL_REJECTED"
    assert (
        acl_problem(
            "NT AUTHORITY\\SYSTEM:(F)\nBUILTIN\\Administrators:(F)\noperator-test:(F)\n"
            "BUILTIN\\Users:(F)\n",
            "operator-test",
        )
        == "ACL_REJECTED"
    )
    with pytest.raises(ValueError, match="ALPACA_TRUST_ANCHOR_REJECTED"):
        public_packet(ALPACA_PUBLIC_MODULUS, 65537)
    with pytest.raises(ValueError, match="TRUST_ANCHOR_ABSENT"):
        public_packet((1 << 1024) + 1, 65537)


def test_fixture_refuses_overwrite_and_empty_passphrase(tmp_path: Path) -> None:
    custody = tmp_path / "custody"
    provision(
        custody,
        source_root=ROOT,
        passphrase_reader=lambda _prompt: "fixture-passphrase",
        current_identity="operator-test",
        cursor_identity="cursor-test",
        fixture_label=DISPOSABLE_TEST_FIXTURE,
        acl_reader=lambda _path, operator: _acl(operator),
    )
    with pytest.raises(ValueError, match="KEY_OVERWRITE_REJECTED"):
        provision(
            custody,
            source_root=ROOT,
            passphrase_reader=lambda _prompt: "fixture-passphrase",
            current_identity="operator-test",
            cursor_identity="cursor-test",
            fixture_label=DISPOSABLE_TEST_FIXTURE,
            acl_reader=lambda _path, operator: _acl(operator),
        )
    empty = tmp_path / "empty"
    with pytest.raises(ValueError, match="PASSPHRASE_REJECTED"):
        provision(
            empty,
            source_root=ROOT,
            passphrase_reader=lambda _prompt: "",
            current_identity="operator-test",
            cursor_identity="cursor-test",
            fixture_label=DISPOSABLE_TEST_FIXTURE,
            acl_reader=lambda _path, operator: _acl(operator),
        )
