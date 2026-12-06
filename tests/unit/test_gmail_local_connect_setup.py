"""Offline tests for the attended Gmail grant setup command."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from swingtrade.gmail_local_connect_setup import (
    GrantSetupRejected,
    confirm_desktop_client,
    inspect_source_identity,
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
        selector="label:synthetic",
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
    assert selector_warning("label:synthetic") == "SELECTOR_NON_IDENTIFYING"
    assert selector_warning("from:signals@example.invalid") == "SELECTOR_REVEALS_ADDRESS"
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
    assert MAILBOX not in f"{mismatch.value} {refused.value} {present.value}"
