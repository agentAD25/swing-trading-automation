"""Disposable signing-key provisioning tests. No production key is created."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
from provision_pg_signing_key import (  # type: ignore[import-untyped]
    DISPOSABLE_TEST_FIXTURE,
    KEY_NAME,
    PACKET_NAME,
    PRODUCTION_CUSTODY,
    TEMP_KEY_NAME,
    acl_problem,
    agent_file_access_problem,
    apply_windows_acl,
    current_windows_identity,
    current_windows_sid,
    cursor_environment_problem,
    independent_fingerprint,
    isolation_problem,
    main,
    observed_cursor_sids,
    overwrite_problem,
    parent_access_problem,
    provision,
    public_packet,
    read_acl,
    reparse_problem,
    resolved_custody_problem,
)

from migrations_dev.plan import ALPACA_PUBLIC_MODULUS, TRUST_ANCHOR_MODULUS

ROOT = Path(__file__).resolve().parents[2]
OPERATOR_SID = "S-1-5-21-1-2-3-1001"
CURSOR_SID = "S-1-5-21-1-2-3-1002"


def _acl(operator: str) -> str:
    return (
        f"{KEY_NAME} NT AUTHORITY\\SYSTEM:(F)\n"
        "        BUILTIN\\Administrators:(F)\n"
        f"        {operator}:(F)\n"
    )


def _provision(custody: Path, **overrides: object) -> dict[str, object]:
    values: dict[str, object] = {
        "source_root": ROOT,
        "passphrase_reader": lambda _prompt: "fixture-passphrase",
        "current_identity": "operator-test",
        "fixture_label": DISPOSABLE_TEST_FIXTURE,
        "acl_reader": lambda _path, operator: _acl(operator),
        "current_sid": OPERATOR_SID,
        "cursor_sids": frozenset({CURSOR_SID}),
    }
    values.update(overrides)
    return provision(custody, **values)  # type: ignore[arg-type]


def test_fixture_provision_writes_only_public_packet(tmp_path: Path) -> None:
    custody = tmp_path / "custody"
    packet = _provision(custody)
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


def test_isolation_same_unknown_and_distinct_identities() -> None:
    assert isolation_problem(OPERATOR_SID, frozenset({OPERATOR_SID})) == (
        "CURSOR_IDENTITY_NOT_ISOLATED"
    )
    assert isolation_problem(OPERATOR_SID, None) == "CURSOR_IDENTITY_UNAVAILABLE"
    assert isolation_problem(None, frozenset({CURSOR_SID})) == "CURSOR_IDENTITY_UNAVAILABLE"
    assert isolation_problem(OPERATOR_SID, frozenset({CURSOR_SID})) is None
    assert cursor_environment_problem({"CURSOR_TRACE_ID": "1"}) == "CURSOR_ENVIRONMENT_REJECTED"
    assert cursor_environment_problem({}) is None


def test_caller_supplied_identity_cannot_bypass_isolation() -> None:
    assert (
        main(
            [
                "--production",
                "--expected-commit",
                "0" * 40,
                "--expected-script-sha256",
                "0" * 64,
                "--cursor-identity",
                "someone-else",
            ]
        )
        == 2
    )


def test_overwrite_forbidden_paths_and_unexpected_state(tmp_path: Path) -> None:
    custody = tmp_path / "custody"
    custody.mkdir()
    (custody / KEY_NAME).write_text("existing\n", encoding="utf-8")
    assert overwrite_problem(custody) == "KEY_OVERWRITE_REJECTED"
    unexpected = tmp_path / "unexpected"
    unexpected.mkdir()
    (unexpected / "notes.txt").write_text("no\n", encoding="utf-8")
    assert overwrite_problem(unexpected) == "CUSTODY_STATE_REJECTED"
    assert resolved_custody_problem(ROOT / "docs", source_root=ROOT) == "CUSTODY_PATH_REJECTED"
    assert (
        resolved_custody_problem(
            Path(r"D:\SwingTrade\PostgreSQL16\data\keys"),
            source_root=ROOT,
        )
        == "CUSTODY_PATH_REJECTED"
    )
    assert resolved_custody_problem(PRODUCTION_CUSTODY, source_root=ROOT) is None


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
    assert (
        acl_problem(
            "NT AUTHORITY\\SYSTEM:(I)(F)\nBUILTIN\\Administrators:(F)\noperator-test:(F)\n",
            "operator-test",
        )
        == "ACL_REJECTED"
    )
    with pytest.raises(ValueError, match="ALPACA_TRUST_ANCHOR_REJECTED"):
        public_packet(ALPACA_PUBLIC_MODULUS, 65537)
    with pytest.raises(ValueError, match="TRUST_ANCHOR_ABSENT"):
        public_packet((1 << 1024) + 1, 65537)
    with pytest.raises(ValueError, match="TRUST_ANCHOR_ABSENT"):
        public_packet((1 << 3072) + 1, 3)


def test_fixture_refuses_overwrite_and_empty_passphrase(tmp_path: Path) -> None:
    custody = tmp_path / "custody"
    _provision(custody)
    with pytest.raises(ValueError, match="KEY_OVERWRITE_REJECTED"):
        _provision(custody)
    empty = tmp_path / "empty"
    with pytest.raises(ValueError, match="PASSPHRASE_REJECTED"):
        _provision(empty, passphrase_reader=lambda _prompt: "")


def test_partial_write_and_acl_failure_leave_no_usable_key(tmp_path: Path) -> None:
    partial = tmp_path / "partial"

    def fail_write(path: Path, _data: bytes) -> None:
        path.write_bytes(b"partial")
        raise OSError("disk")

    with pytest.raises(OSError):
        _provision(partial, key_writer=fail_write)
    assert not (partial / KEY_NAME).exists()
    assert not (partial / TEMP_KEY_NAME).exists()
    failed_acl = tmp_path / "acl-fail"
    with pytest.raises(ValueError, match="ACL_REJECTED"):
        _provision(
            failed_acl,
            acl_reader=lambda _path, _operator: "Everyone:(F)\n",
        )
    assert not (failed_acl / KEY_NAME).exists()
    assert not (failed_acl / PACKET_NAME).exists()


def test_fingerprint_mismatch_and_secret_diagnostics(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "provision_pg_signing_key.trust_anchor_fingerprint",
        lambda _modulus, _exponent: "00" * 32,
    )
    with pytest.raises(ValueError, match="FINGERPRINT_MISMATCH"):
        public_packet((1 << 3072) + 1, 65537)
    from provision_pg_signing_key import _safe_code

    assert _safe_code(RuntimeError("passphrase=fixture-passphrase")) == "KEY_WRITE_FAILED"
    assert "fixture-passphrase" not in _safe_code(RuntimeError("BEGIN PRIVATE KEY"))


def test_source_hash_dirty_and_cursor_execution_refusals(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    script = Path(__file__).resolve().parent / "provision_pg_signing_key.py"
    digest = __import__("hashlib").sha256(script.read_bytes()).hexdigest()
    monkeypatch.setattr(
        "provision_pg_signing_key.subprocess.check_output",
        lambda *_args, **_kwargs: "deadbeef",
    )
    assert (
        main(
            [
                "--production",
                "--expected-commit",
                "0" * 40,
                "--expected-script-sha256",
                "11" * 32,
            ]
        )
        == 2
    )
    assert digest != "11" * 32
    assert cursor_environment_problem({"CURSOR_AGENT": "1"}) == "CURSOR_ENVIRONMENT_REJECTED"


@pytest.mark.skipif(os.name != "nt", reason="Windows custody checks")
def test_windows_same_identity_and_cursor_observation() -> None:
    sid = current_windows_sid()
    observed = observed_cursor_sids()
    assert sid is not None
    assert observed is not None
    assert isolation_problem(sid, observed) == "CURSOR_IDENTITY_NOT_ISOLATED"
    assert current_windows_identity() != ""


@pytest.mark.skipif(os.name != "nt", reason="Windows custody checks")
def test_windows_acl_parent_and_junction_refusal(tmp_path: Path) -> None:
    identity = current_windows_identity()
    protected = tmp_path / "protected"
    protected.mkdir()
    acl_text = apply_windows_acl(protected, identity)
    assert acl_problem(acl_text, identity) is None
    inherited = tmp_path / "inherited"
    inherited.mkdir()
    inherited_acl = read_acl(inherited)
    assert acl_problem(inherited_acl, identity) == "ACL_REJECTED"
    parent = tmp_path / "open-parent"
    parent.mkdir()
    subprocess.check_call(["icacls", str(parent), "/grant", "BUILTIN\\Users:(RX)"])
    sid = current_windows_sid()
    assert sid is not None
    users_sid = "S-1-5-32-545"
    assert parent_access_problem(parent, frozenset({users_sid})) == "CUSTODY_PARENT_ACCESSIBLE"
    target = tmp_path / "junction-target"
    target.mkdir()
    link = tmp_path / "junction-link"
    subprocess.check_call(["cmd", "/c", "mklink", "/J", str(link), str(target)])
    assert reparse_problem(link) == "CUSTODY_PATH_REJECTED"
    assert resolved_custody_problem(link, source_root=ROOT) == "CUSTODY_PATH_REJECTED"
    agent_acl = (
        f"{KEY_NAME} NT AUTHORITY\\SYSTEM:(F)\n"
        "        BUILTIN\\Administrators:(F)\n"
        f"        {identity}:(F)\n"
    )
    assert agent_file_access_problem(agent_acl, frozenset({sid})) == "ACL_REJECTED"
