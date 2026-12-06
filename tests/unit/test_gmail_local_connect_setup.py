"""Offline tests for the attended Gmail grant setup command."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from swingtrade.gmail_local_connect_setup import (
    GrantSetupRejected,
    confirm_desktop_client,
    inspect_source_identity,
    protect_windows_file,
    run_grant_setup,
    selector_warning,
)

COMMIT = "a" * 40
TREE = "b" * 40
BLOB = "c" * 40
VERIFIER = "bc-a40df664-c1fa-4c88-8ee1-009fc39422d9"
CLIENT = json.dumps({"installed": {"client_id": "synthetic-desktop-client"}})
MAILBOX = "operator@example.invalid"


def _git(args: list[str]) -> str:
    if args[:2] == ["ls-remote", "origin"]:
        return COMMIT + "\trefs/heads/main"
    if args[:2] == ["merge-base", "--is-ancestor"]:
        return "0"
    target = args[-1]
    if target in {"origin/main", "HEAD"}:
        return COMMIT
    if target.endswith("^{tree}"):
        return TREE
    if target.endswith("gmail_readonly_pilot.py"):
        return BLOB
    raise AssertionError(args)


def test_setup_writes_hmac_public_record_without_the_mailbox(tmp_path: Path) -> None:
    grant = tmp_path / "standing-grant.json"
    key = tmp_path / "grant-key.bin"
    public = tmp_path / "public-authorization.json"
    protected: list[Path] = []
    document = run_grant_setup(
        mailbox=MAILBOX,
        selector="label:StatsEdgeSignals",
        days=1,
        confirm="YES",
        now=1_700_000_000,
        verifier=VERIFIER,
        git=_git,
        client_text=CLIENT,
        pepper=b"p" * 32,
        grant_file=grant,
        key_file=key,
        public_file=public,
        protect=protected.append,
    )
    payload = json.loads(public.read_text(encoding="utf-8"))

    assert confirm_desktop_client(CLIENT) == "GMAIL_OAUTH_CLIENT_SHAPE_PASS"
    assert selector_warning("label:StatsEdgeSignals") == "SELECTOR_NON_IDENTIFYING"
    assert selector_warning("label:synthetic") == "SELECTOR_NON_IDENTIFYING"
    assert selector_warning("from:signals@example.invalid") == "SELECTOR_REVEALS_ADDRESS"
    assert payload["selector"] == "label:StatsEdgeSignals"
    assert document["mailbox_hash"] == payload["mailbox_hash"]
    assert MAILBOX not in public.read_text(encoding="utf-8")
    assert MAILBOX not in grant.read_text(encoding="utf-8")
    assert payload["integrated_commit"] == COMMIT
    assert payload["integrated_tree"] == TREE
    assert grant in protected
    assert key in protected


def test_setup_rejects_stale_main_existing_files_and_unconfirmed_grants(
    tmp_path: Path,
) -> None:
    def stale(args: list[str]) -> str:
        if args[:2] == ["ls-remote", "origin"]:
            return ("d" * 40) + "\trefs/heads/main"
        return _git(args)

    identity = inspect_source_identity(_git)
    with pytest.raises(GrantSetupRejected) as mismatch:
        inspect_source_identity(stale)
    with pytest.raises(GrantSetupRejected) as refused:
        run_grant_setup(
            mailbox=MAILBOX,
            selector="label:synthetic",
            days=1,
            confirm="no",
            now=1,
            verifier=VERIFIER,
            git=_git,
            client_text=CLIENT,
            pepper=b"p" * 32,
            grant_file=tmp_path / "standing-grant.json",
            key_file=tmp_path / "grant-key.bin",
            public_file=tmp_path / "public-authorization.json",
            protect=lambda _path: None,
        )
    existing = tmp_path / "taken"
    existing.write_text("no", encoding="utf-8")
    with pytest.raises(GrantSetupRejected) as present:
        run_grant_setup(
            mailbox=MAILBOX,
            selector="label:synthetic",
            days=1,
            confirm="YES",
            now=1,
            verifier=VERIFIER,
            git=_git,
            client_text=CLIENT,
            pepper=b"p" * 32,
            grant_file=existing,
            key_file=tmp_path / "grant-key.bin",
            public_file=tmp_path / "public-authorization.json",
            protect=lambda _path: None,
        )

    assert identity["commit"] == COMMIT
    assert identity["source_blob"] == BLOB
    assert mismatch.value.code == "GMAIL_PILOT_CANONICAL_MISMATCH"
    assert refused.value.code == "GMAIL_OAUTH_GRANT_NOT_CONFIRMED"
    assert present.value.code == "GMAIL_OAUTH_GRANT_ALREADY_PRESENT"
    assert existing.read_text(encoding="utf-8") == "no"
    assert MAILBOX not in f"{mismatch.value} {refused.value} {present.value}"


def test_protect_windows_file_separates_grant_switch_from_sid(tmp_path: Path) -> None:
    path = tmp_path / "secret.bin"
    path.write_bytes(b"x")
    commands: list[list[str]] = []

    def invoke(argv: list[str]) -> int:
        commands.append(list(argv))
        return 0

    protect_windows_file(path, account=lambda: "S-1-5-21-1-2-3-1001", invoke=invoke)

    assert commands[0] == [
        "icacls",
        str(path),
        "/inheritance:r",
        "/grant:r",
        "*S-1-5-21-1-2-3-1001:(F)",
    ]
    assert commands[1] == ["icacls", str(path), "/setowner", "*S-1-5-21-1-2-3-1001"]
    concatenated = "/grant:rS-1-5-21-1-2-3-1001:(F)"
    assert all(argument != concatenated for argv in commands for argument in argv)
    assert all(not argument.startswith("/grant:r*") for argv in commands for argument in argv)
    with pytest.raises(GrantSetupRejected) as rejected:
        protect_windows_file(path, account=lambda: "LocalUser", invoke=invoke)
    assert rejected.value.code == "GMAIL_PILOT_CUSTODY_REJECTED"
    assert "LocalUser" not in str(rejected.value)


def test_setup_discards_staging_when_acl_protection_fails(tmp_path: Path) -> None:
    grant = tmp_path / "standing-grant.json"
    key = tmp_path / "grant-key.bin"
    public = tmp_path / "public-authorization.json"
    leftover = tmp_path / "standing-grant.json.staging"
    leftover.write_text("leftover", encoding="utf-8")

    def boom(_path: Path) -> None:
        raise GrantSetupRejected("GMAIL_PILOT_CUSTODY_REJECTED")

    with pytest.raises(GrantSetupRejected) as rejected:
        run_grant_setup(
            mailbox=MAILBOX,
            selector="label:StatsEdgeSignals",
            days=1,
            confirm="YES",
            now=1_700_000_000,
            verifier=VERIFIER,
            git=_git,
            client_text=CLIENT,
            pepper=b"p" * 32,
            grant_file=grant,
            key_file=key,
            public_file=public,
            protect=boom,
        )

    assert rejected.value.code == "GMAIL_PILOT_CUSTODY_REJECTED"
    assert not grant.exists()
    assert not key.exists()
    assert not public.exists()
    assert list(tmp_path.glob("*.staging")) == []
    assert MAILBOX not in str(rejected.value)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows ACL")
def test_protect_windows_file_acl_is_current_account_only(tmp_path: Path) -> None:
    import getpass
    import subprocess

    from swingtrade.gmail_local_connect_setup import current_windows_sid

    path = tmp_path / "secret.bin"
    path.write_bytes(b"secret")
    before = subprocess.run(
        ["icacls", str(path)],
        capture_output=True,
        timeout=10,
        check=False,
    )
    protect_windows_file(path)
    after = subprocess.run(
        ["icacls", str(path)],
        capture_output=True,
        timeout=10,
        check=False,
    )
    broken = subprocess.run(
        ["icacls", str(path), "/inheritance:r", f"/grant:r{getpass.getuser()}:(F)"],
        capture_output=True,
        timeout=10,
        check=False,
    )
    listed = after.stdout.decode("utf-8", "replace")
    sid = current_windows_sid()

    assert before.returncode == 0
    assert after.returncode == 0
    assert broken.returncode != 0
    assert path.read_bytes() == b"secret"
    assert "(F)" in listed
    assert "(I)" not in listed
    assert "Users:" not in listed
    assert sid.startswith("S-1-5-")
    source = (
        Path(__file__).parents[2] / "src" / "swingtrade" / "gmail_local_connect_setup.py"
    ).read_text(encoding="utf-8")
    assert "/grant:r{" not in source
    assert 'f"/grant:r' not in source
