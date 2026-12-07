"""Offline tests for the attended Gmail grant setup command."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from swingtrade.gmail_credential.identity import CANONICAL_TARGET
from swingtrade.gmail_local_connect import mailbox_commitment
from swingtrade.gmail_local_connect_setup import (
    GrantSetupRejected,
    _package_dir,
    _seal_intent,
    _sha256,
    canonical_certified_verifier,
    confirm_desktop_client,
    inspect_certified_gmail_binding,
    inspect_source_identity,
    protect_windows_file,
    recover_grant_renewal,
    run_grant_renewal,
    run_grant_setup,
    selector_warning,
)
from swingtrade.group4_email.gmail_readonly_pilot import READONLY_CAMPAIGN, READONLY_SCOPE

COMMIT = "a" * 40
TREE = "b" * 40
BLOB = "c" * 40
MAIN = "d" * 40
MAIN_TREE = "e" * 40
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


def _certified_git(pepper: bytes, *, verifier: str = VERIFIER):
    digest = mailbox_commitment(MAILBOX, pepper)
    anchor = {
        "campaign": READONLY_CAMPAIGN,
        "custody_target": CANONICAL_TARGET,
        "decision": "LANE1_GMAIL_STANDING_READONLY_CONNECTION_AUTHORIZED",
        "expires_at": 1,
        "integrated_commit": COMMIT,
        "integrated_tree": TREE,
        "mailbox_hash": digest,
        "not_before": 0,
        "revoked": False,
        "runtime": "win32",
        "scope": READONLY_SCOPE,
        "selector": "label:StatsEdgeSignals",
        "verifier": verifier,
    }

    def git(args: list[str]) -> str:
        if args[:2] == ["ls-remote", "origin"]:
            return MAIN + "\trefs/heads/main"
        if args[:2] == ["merge-base", "--is-ancestor"]:
            return "0"
        if args[:1] == ["show"] and args[-1].endswith("gmail-standing-authorization.json"):
            return json.dumps(anchor)
        target = args[-1]
        if target in {"origin/main", "HEAD"}:
            return MAIN
        if target == f"{COMMIT}^{{tree}}":
            return TREE
        if target.endswith("^{tree}"):
            return MAIN_TREE
        if target.endswith("gmail_readonly_pilot.py"):
            return BLOB
        raise AssertionError(args)

    return git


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


def test_renewal_accepts_expired_envelope_and_does_not_widen_access(tmp_path: Path) -> None:
    from swingtrade.gmail_local_connect import write_operator_local_grant
    from swingtrade.group4_email.gmail_readonly_pilot import (
        PilotRejected,
        authenticate_local_grant_evidence,
        validate_operator_grant,
    )

    grant = tmp_path / "standing-grant.json"
    key = tmp_path / "grant-key.bin"
    public = tmp_path / "public-authorization.json"
    pepper = b"p" * 32
    now = 1_800_000_000
    write_operator_local_grant(
        mailbox=MAILBOX,
        selector="label:StatsEdgeSignals",
        pepper=pepper,
        now=now - 86_400,
        expires_at=now - 60,
        grant_file=grant,
        key_file=key,
    )
    original_key = key.read_bytes()
    original_grant = grant.read_bytes()
    git = _certified_git(pepper)
    envelope = json.loads(grant.read_text(encoding="utf-8"))
    evidence = authenticate_local_grant_evidence(
        envelope["document"],
        envelope["mac"],
        pepper,
        now,
    )
    with pytest.raises(PilotRejected):
        validate_operator_grant(envelope["document"], envelope["mac"], pepper, now)
    with pytest.raises(GrantSetupRejected) as refused:
        run_grant_renewal(
            confirm="YES",
            approved_expires_at=now + 7 * 86400,
            now=now,
            verifier=VERIFIER,
            git=git,
            pepper=pepper,
            grant_file=grant,
            key_file=key,
            public_file=public,
            protect=lambda _path: None,
        )
    with pytest.raises(GrantSetupRejected) as window:
        run_grant_renewal(
            confirm="YES_RENEW_7D",
            approved_expires_at=now + 8 * 86400,
            now=now,
            verifier=VERIFIER,
            git=git,
            pepper=pepper,
            grant_file=grant,
            key_file=key,
            public_file=public,
            protect=lambda _path: None,
        )
    document = run_grant_renewal(
        confirm="YES_RENEW_7D",
        approved_expires_at=now + 7 * 86400,
        now=now,
        verifier=VERIFIER,
        git=git,
        pepper=pepper,
        grant_file=grant,
        key_file=key,
        public_file=public,
        protect=lambda _path: None,
    )
    renewed = json.loads(grant.read_text(encoding="utf-8"))
    live = validate_operator_grant(renewed["document"], renewed["mac"], pepper, now)

    assert evidence.expired is True
    assert evidence.selector == "label:StatsEdgeSignals"
    assert refused.value.code == "GMAIL_OAUTH_GRANT_NOT_CONFIRMED"
    assert window.value.code == "GMAIL_PILOT_GRANT_REJECTED"
    assert original_grant != grant.read_bytes()
    assert key.read_bytes() == original_key
    assert document["expires_at"] == now + 7 * 86400
    assert document["mailbox_hash"] == evidence.mailbox_hash
    assert document["selector"] == "label:StatsEdgeSignals"
    assert document["scope"].endswith("gmail.readonly")
    assert document["integrated_commit"] == COMMIT
    assert document["integrated_tree"] == TREE
    assert document["verifier"] == VERIFIER
    assert live.expires_at == now + 7 * 86400
    assert MAILBOX not in public.read_text(encoding="utf-8")
    assert MAILBOX not in grant.read_text(encoding="utf-8")
    binding = inspect_certified_gmail_binding(git, VERIFIER)
    assert binding["commit"] == COMMIT
    assert binding["tree"] == TREE
    assert binding["source_blob"] == BLOB


def test_renewal_accepts_operator_confirmed_90_day_window(tmp_path: Path) -> None:
    from swingtrade.gmail_local_connect import write_operator_local_grant
    from swingtrade.group4_email.gmail_readonly_pilot import validate_operator_grant

    grant = tmp_path / "standing-grant.json"
    key = tmp_path / "grant-key.bin"
    public = tmp_path / "public-authorization.json"
    pepper = b"p" * 32
    now = 1_800_000_000
    write_operator_local_grant(
        mailbox=MAILBOX,
        selector="label:StatsEdgeSignals",
        pepper=pepper,
        now=now - 86_400,
        expires_at=now - 60,
        grant_file=grant,
        key_file=key,
    )
    document = run_grant_renewal(
        confirm="YES_RENEW_90D",
        approved_expires_at=now + 90 * 86400,
        now=now,
        verifier=VERIFIER,
        git=_certified_git(pepper),
        pepper=pepper,
        grant_file=grant,
        key_file=key,
        public_file=public,
        protect=lambda _path: None,
    )
    with pytest.raises(GrantSetupRejected) as mismatched:
        run_grant_renewal(
            confirm="YES_RENEW_90D",
            approved_expires_at=now + 7 * 86400,
            now=now,
            verifier=VERIFIER,
            git=_certified_git(pepper),
            pepper=pepper,
            grant_file=grant,
            key_file=key,
            public_file=public,
            protect=lambda _path: None,
        )
    renewed = json.loads(grant.read_text(encoding="utf-8"))
    live = validate_operator_grant(renewed["document"], renewed["mac"], pepper, now)
    assert document["expires_at"] == now + 90 * 86400
    assert live.expires_at == now + 90 * 86400
    assert mismatched.value.code == "GMAIL_PILOT_GRANT_REJECTED"
    assert MAILBOX not in public.read_text(encoding="utf-8")


def test_renewal_keeps_original_grant_when_mac_is_wrong(tmp_path: Path) -> None:
    from swingtrade.gmail_local_connect import write_operator_local_grant

    grant = tmp_path / "standing-grant.json"
    key = tmp_path / "grant-key.bin"
    public = tmp_path / "public-authorization.json"
    pepper = b"p" * 32
    write_operator_local_grant(
        mailbox=MAILBOX,
        selector="label:StatsEdgeSignals",
        pepper=pepper,
        now=1,
        expires_at=10,
        grant_file=grant,
        key_file=key,
    )
    original = grant.read_bytes()
    payload = json.loads(grant.read_text(encoding="utf-8"))
    payload["mac"] = "0" * 64
    grant.write_text(json.dumps(payload), encoding="utf-8")
    tampered = grant.read_bytes()
    with pytest.raises(GrantSetupRejected) as rejected:
        run_grant_renewal(
            confirm="YES_RENEW_7D",
            approved_expires_at=1 + 7 * 86400,
            now=1,
            verifier=VERIFIER,
            git=_certified_git(pepper),
            pepper=pepper,
            grant_file=grant,
            key_file=key,
            public_file=public,
            protect=lambda _path: None,
        )
    assert rejected.value.code == "GMAIL_PILOT_GRANT_REJECTED"
    assert grant.read_bytes() == tampered
    assert grant.read_bytes() != original
    assert not public.exists()
    assert key.read_bytes() == pepper


def test_renewal_rejects_unassociated_verifier_and_revoked_evidence(tmp_path: Path) -> None:
    from swingtrade.gmail_local_connect import write_operator_local_grant
    from swingtrade.group4_email.gmail_readonly_pilot import grant_mac

    grant = tmp_path / "standing-grant.json"
    key = tmp_path / "grant-key.bin"
    public = tmp_path / "public-authorization.json"
    pepper = b"p" * 32
    write_operator_local_grant(
        mailbox=MAILBOX,
        selector="label:StatsEdgeSignals",
        pepper=pepper,
        now=1,
        expires_at=10,
        grant_file=grant,
        key_file=key,
    )
    original = grant.read_bytes()
    with pytest.raises(GrantSetupRejected) as verifier:
        run_grant_renewal(
            confirm="YES_RENEW_7D",
            approved_expires_at=1 + 7 * 86400,
            now=1,
            verifier="bc-00000000-0000-0000-0000-000000000000",
            git=_certified_git(pepper),
            pepper=pepper,
            grant_file=grant,
            key_file=key,
            public_file=public,
            protect=lambda _path: None,
        )
    envelope = json.loads(grant.read_text(encoding="utf-8"))
    envelope["document"]["revoked"] = True
    envelope["mac"] = grant_mac(envelope["document"], pepper)
    grant.write_text(json.dumps(envelope, separators=(",", ":")), encoding="utf-8")
    revoked = grant.read_bytes()
    with pytest.raises(GrantSetupRejected) as refused:
        run_grant_renewal(
            confirm="YES_RENEW_7D",
            approved_expires_at=1 + 7 * 86400,
            now=1,
            verifier=VERIFIER,
            git=_certified_git(pepper),
            pepper=pepper,
            grant_file=grant,
            key_file=key,
            public_file=public,
            protect=lambda _path: None,
        )
    assert verifier.value.code == "GMAIL_PILOT_CANONICAL_MISMATCH"
    assert refused.value.code == "GMAIL_PILOT_GRANT_REJECTED"
    assert grant.read_bytes() == revoked
    assert original != revoked
    assert not public.exists()
    assert key.read_bytes() == pepper


def test_interrupted_renewal_keeps_original_then_completes_ready_package(
    tmp_path: Path,
) -> None:
    from swingtrade.gmail_local_connect import write_operator_local_grant

    grant = tmp_path / "standing-grant.json"
    key = tmp_path / "grant-key.bin"
    public = tmp_path / "public-authorization.json"
    budget = tmp_path / "budget.json"
    budget.write_text('{"token_attempts":4,"read_gets":30}', encoding="utf-8")
    pepper = b"p" * 32
    now = 1_800_000_000
    write_operator_local_grant(
        mailbox=MAILBOX,
        selector="label:StatsEdgeSignals",
        pepper=pepper,
        now=now - 86_400,
        expires_at=now - 60,
        grant_file=grant,
        key_file=key,
    )
    original = grant.read_bytes()
    git = _certified_git(pepper)

    def fail_install(path: Path) -> None:
        if path.name.endswith(".install"):
            raise GrantSetupRejected("GMAIL_PILOT_CUSTODY_REJECTED")

    with pytest.raises(GrantSetupRejected) as blocked:
        run_grant_renewal(
            confirm="YES_RENEW_7D",
            approved_expires_at=now + 7 * 86400,
            now=now,
            verifier=VERIFIER,
            git=git,
            pepper=pepper,
            grant_file=grant,
            key_file=key,
            public_file=public,
            protect=fail_install,
        )
    assert grant.read_bytes() == original
    recovered = recover_grant_renewal(
        grant_file=grant,
        key_file=key,
        public_file=public,
        pepper=pepper,
        now=now,
        protect=lambda _path: None,
    )
    document = run_grant_renewal(
        confirm="YES_RENEW_7D",
        approved_expires_at=now + 7 * 86400,
        now=now,
        verifier=VERIFIER,
        git=git,
        pepper=pepper,
        grant_file=grant,
        key_file=key,
        public_file=public,
        protect=lambda _path: None,
    )
    again = run_grant_renewal(
        confirm="YES_RENEW_7D",
        approved_expires_at=now + 7 * 86400,
        now=now,
        verifier=VERIFIER,
        git=git,
        pepper=pepper,
        grant_file=grant,
        key_file=key,
        public_file=public,
        protect=lambda _path: None,
    )
    assert blocked.value.code == "GMAIL_PILOT_CUSTODY_REJECTED"
    assert recovered == "GMAIL_RENEWAL_ORIGINAL_PRESERVED"
    assert document["expires_at"] == now + 7 * 86400
    assert again["expires_at"] == now + 7 * 86400
    assert again["integrated_commit"] == COMMIT
    assert key.read_bytes() == pepper
    assert budget.read_text(encoding="utf-8") == '{"token_attempts":4,"read_gets":30}'
    assert MAILBOX not in public.read_text(encoding="utf-8")


def test_certified_binding_rejects_tree_and_blob_mismatch() -> None:
    pepper = b"p" * 32
    base = _certified_git(pepper)

    def wrong_tree(args: list[str]) -> str:
        if args[-1] == f"{COMMIT}^{{tree}}":
            return "f" * 40
        return base(args)

    def wrong_blob(args: list[str]) -> str:
        if args[-1] == f"{COMMIT}:src/swingtrade/group4_email/gmail_readonly_pilot.py":
            return "f" * 40
        return base(args)

    with pytest.raises(GrantSetupRejected) as tree:
        inspect_certified_gmail_binding(wrong_tree, VERIFIER)
    with pytest.raises(GrantSetupRejected) as blob:
        inspect_certified_gmail_binding(wrong_blob, VERIFIER)
    binding = inspect_certified_gmail_binding(base, VERIFIER)
    assert tree.value.code == "GMAIL_PILOT_CANONICAL_MISMATCH"
    assert blob.value.code == "GMAIL_PILOT_CANONICAL_MISMATCH"
    assert binding["commit"] == COMMIT
    assert binding["tree"] == TREE
    assert binding["source_blob"] == BLOB


def test_recover_completes_replacement_and_discards_stale_or_revoked_packages(
    tmp_path: Path,
) -> None:
    from swingtrade.gmail_local_connect import write_operator_local_grant
    from swingtrade.group4_email.gmail_readonly_pilot import (
        evaluate_canonical_authorization,
        grant_mac,
    )

    grant = tmp_path / "standing-grant.json"
    key = tmp_path / "grant-key.bin"
    public = tmp_path / "public-authorization.json"
    pepper = b"p" * 32
    now = 1_800_000_000
    write_operator_local_grant(
        mailbox=MAILBOX,
        selector="label:StatsEdgeSignals",
        pepper=pepper,
        now=now - 86_400,
        expires_at=now - 60,
        grant_file=grant,
        key_file=key,
    )
    original = grant.read_bytes()
    first = run_grant_renewal(
        confirm="YES_RENEW_7D",
        approved_expires_at=now + 7 * 86400,
        now=now,
        verifier=VERIFIER,
        git=_certified_git(pepper),
        pepper=pepper,
        grant_file=grant,
        key_file=key,
        public_file=public,
        protect=lambda _path: None,
    )
    replacement = grant.read_bytes()
    public.unlink()
    recovered = recover_grant_renewal(
        grant_file=grant,
        key_file=key,
        public_file=public,
        pepper=pepper,
        now=now,
        protect=lambda _path: None,
    )
    later = now + 60
    second = run_grant_renewal(
        confirm="YES_RENEW_7D",
        approved_expires_at=later + 7 * 86400,
        now=later,
        verifier=VERIFIER,
        git=_certified_git(pepper),
        pepper=pepper,
        grant_file=grant,
        key_file=key,
        public_file=public,
        protect=lambda _path: None,
    )
    envelope = json.loads(original.decode("utf-8"))
    envelope["document"]["revoked"] = True
    envelope["mac"] = grant_mac(envelope["document"], pepper)
    revoked_raw = json.dumps(envelope, separators=(",", ":")).encode("utf-8")
    current = grant.read_bytes()
    package = _package_dir(grant)
    for child in package.glob("*"):
        child.unlink()
    (package / "original.json").write_bytes(revoked_raw)
    (package / "replacement.json").write_bytes(b"{}")
    (package / "public.json").write_bytes(b"{}")
    intent = _seal_intent(
        {
            "state": "READY",
            "original_sha256": _sha256(revoked_raw),
            "replacement_sha256": _sha256(b"{}"),
            "public_sha256": _sha256(b"{}"),
            "expires_at": later + 7 * 86400,
            "not_before": later,
            "source_commit": COMMIT,
        },
        pepper,
    )
    (package / "intent.json").write_text(
        json.dumps(intent, separators=(",", ":")),
        encoding="utf-8",
    )
    discarded = recover_grant_renewal(
        grant_file=grant,
        key_file=key,
        public_file=public,
        pepper=pepper,
        now=later,
        protect=lambda _path: None,
    )
    expired_public = dict(first)
    expired_public["expires_at"] = now - 1
    expired_public["not_before"] = now - 86_400
    shape = evaluate_canonical_authorization(
        expired_public,
        now=later,
        ancestor=True,
        tree=TREE,
        source_blob=BLOB,
        recorded_blob=BLOB,
    )
    assert recovered == "GMAIL_LOCAL_GRANT_RENEWAL_STAGED"
    assert public.exists()
    assert grant.read_bytes() == current
    assert first["expires_at"] == now + 7 * 86400
    assert second["expires_at"] == later + 7 * 86400
    assert second["expires_at"] != first["expires_at"]
    assert discarded == "GMAIL_RENEWAL_INCOMPLETE_DISCARDED"
    assert grant.read_bytes() == current
    assert grant.read_bytes() != revoked_raw
    assert grant.read_bytes() != original
    assert replacement != original
    assert shape != "GMAIL_CANONICAL_GRANT_SHAPE_PASS"
    assert key.read_bytes() == pepper
    assert MAILBOX not in public.read_text(encoding="utf-8")


NEW_VERIFIER = "bc-bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
SOURCE = "12" * 20
SOURCE_TREE = "13" * 20
NEW_BLOB = "14" * 20
CANONICAL_MAIN = "542a1db8bd4407b4cf3f627af8da595eafe2e7e9"
CANONICAL_MAIN_TREE = "2007282783843df83d36aac72b0c688d9df8c32a"
CERTIFIED_SOURCE = "bbc11ad4edae8553d4a408ccf1181e3482d18e38"
CERTIFIED_TREE = "035168a459aa3aacc7e372c7976e0f567512bf45"
NEW_PILOT = "65210fffcea9bbff1a7eea5a47faf56c6692fbfd"
OLD_SOURCE = "ceaeb7d2f957fd354e0a2ae8d50b4c7d61e3b265"
OLD_TREE = "610f86b118c36781cc8d0a867bc4f9da8cc37efc"
OLD_PILOT = "64a45d6dd24a263603883d2c0fe727abe8d7611a"
OLD_PUBLIC_VERIFIER = "bc-86c8aa7d-aeed-487a-8de3-ec9e2bccaf3c"
INDEPENDENT_VERIFIER = "0eaab87d-5ba1-4194-9e35-63da807c0299"
CANONICAL_SOURCE_VERIFIER = "bc-0eaab87d-5ba1-4194-9e35-63da807c0299"


def _changed_blob_git(
    pepper: bytes,
    *,
    head: str = MAIN,
    head_tree: str = MAIN_TREE,
    head_blob: str = NEW_BLOB,
    source: str = SOURCE,
    source_tree: str = SOURCE_TREE,
    old_commit: str = COMMIT,
    old_tree: str = TREE,
    old_blob: str = "f" * 40,
    old_verifier: str = VERIFIER,
    origin: str | None = None,
):
    digest = mailbox_commitment(MAILBOX, pepper)
    main = origin if origin is not None else head
    anchor = {
        "campaign": READONLY_CAMPAIGN,
        "custody_target": CANONICAL_TARGET,
        "decision": "LANE1_GMAIL_STANDING_READONLY_CONNECTION_AUTHORIZED",
        "expires_at": 1,
        "integrated_commit": old_commit,
        "integrated_tree": old_tree,
        "mailbox_hash": digest,
        "not_before": 0,
        "revoked": False,
        "runtime": "win32",
        "scope": READONLY_SCOPE,
        "selector": "label:StatsEdgeSignals",
        "verifier": old_verifier,
    }

    def git(args: list[str]) -> str:
        if args[:2] == ["ls-remote", "origin"]:
            return main + "\trefs/heads/main"
        if args[:2] == ["merge-base", "--is-ancestor"]:
            return "0"
        if args[:2] == ["rev-list", "-1"]:
            return source
        if args[:1] == ["show"] and args[-1].endswith("gmail-standing-authorization.json"):
            return json.dumps(anchor)
        target = args[-1]
        if target == "origin/main":
            return main
        if target == "HEAD":
            return head
        if target == f"{old_commit}^{{tree}}":
            return old_tree
        if target == f"{source}^{{tree}}":
            return source_tree
        if target == "HEAD^{tree}":
            return head_tree
        if target.endswith("^{tree}"):
            return head_tree
        if target == f"{old_commit}:src/swingtrade/group4_email/gmail_readonly_pilot.py":
            return old_blob
        if target == f"{source}:src/swingtrade/group4_email/gmail_readonly_pilot.py":
            return head_blob
        if target.endswith("gmail_readonly_pilot.py"):
            return head_blob
        raise AssertionError(args)

    return git


def test_canonical_verifier_prefixes_independent_uuid() -> None:
    assert canonical_certified_verifier(CANONICAL_SOURCE_VERIFIER) == CANONICAL_SOURCE_VERIFIER
    assert canonical_certified_verifier(INDEPENDENT_VERIFIER) == CANONICAL_SOURCE_VERIFIER
    with pytest.raises(GrantSetupRejected) as rejected:
        canonical_certified_verifier("bc-86c8aa7d")
    assert rejected.value.code == "GMAIL_PILOT_GRANT_REJECTED"


def test_binding_selects_certified_source_ancestor_not_head() -> None:
    pepper = b"p" * 32
    git = _changed_blob_git(
        pepper,
        head=CANONICAL_MAIN,
        head_tree=CANONICAL_MAIN_TREE,
        head_blob=NEW_PILOT,
        source=CERTIFIED_SOURCE,
        source_tree=CERTIFIED_TREE,
        old_commit=OLD_SOURCE,
        old_tree=OLD_TREE,
        old_blob=OLD_PILOT,
        old_verifier=OLD_PUBLIC_VERIFIER,
    )
    prefixed = inspect_certified_gmail_binding(git, CANONICAL_SOURCE_VERIFIER)
    independent = inspect_certified_gmail_binding(git, INDEPENDENT_VERIFIER)
    with pytest.raises(GrantSetupRejected) as old_verifier:
        inspect_certified_gmail_binding(git, OLD_PUBLIC_VERIFIER)
    with pytest.raises(GrantSetupRejected) as old_uuid:
        inspect_certified_gmail_binding(git, "86c8aa7d-aeed-487a-8de3-ec9e2bccaf3c")
    with pytest.raises(GrantSetupRejected) as malformed:
        inspect_certified_gmail_binding(git, "not-a-verifier")
    with pytest.raises(GrantSetupRejected) as empty:
        inspect_certified_gmail_binding(git, "")

    def wrong_source_blob(args: list[str]) -> str:
        if args[-1] == f"{CERTIFIED_SOURCE}:src/swingtrade/group4_email/gmail_readonly_pilot.py":
            return OLD_PILOT
        return git(args)

    with pytest.raises(GrantSetupRejected) as blob:
        inspect_certified_gmail_binding(wrong_source_blob, CANONICAL_SOURCE_VERIFIER)

    assert prefixed["commit"] == CERTIFIED_SOURCE
    assert prefixed["tree"] == CERTIFIED_TREE
    assert prefixed["source_blob"] == NEW_PILOT
    assert prefixed["verifier"] == CANONICAL_SOURCE_VERIFIER
    assert independent["commit"] == CERTIFIED_SOURCE
    assert independent["verifier"] == CANONICAL_SOURCE_VERIFIER
    assert prefixed["commit"] != CANONICAL_MAIN
    assert prefixed["tree"] != CANONICAL_MAIN_TREE
    assert old_verifier.value.code == "GMAIL_PILOT_CANONICAL_MISMATCH"
    assert old_uuid.value.code == "GMAIL_PILOT_CANONICAL_MISMATCH"
    assert malformed.value.code == "GMAIL_PILOT_GRANT_REJECTED"
    assert empty.value.code == "GMAIL_PILOT_GRANT_REJECTED"
    assert blob.value.code == "GMAIL_PILOT_CANONICAL_MISMATCH"


def test_renewal_rebinds_blob_introducing_ancestor_when_pilot_blob_changes(
    tmp_path: Path,
) -> None:
    from swingtrade.gmail_local_connect import write_operator_local_grant

    grant = tmp_path / "standing-grant.json"
    key = tmp_path / "grant-key.bin"
    public = tmp_path / "public-authorization.json"
    pepper = b"p" * 32
    now = 1_800_000_000
    write_operator_local_grant(
        mailbox=MAILBOX,
        selector="label:StatsEdgeSignals",
        pepper=pepper,
        now=now - 86_400,
        expires_at=now - 60,
        grant_file=grant,
        key_file=key,
    )
    rebind = _changed_blob_git(pepper)
    diverged = _changed_blob_git(pepper, head="1" * 40, origin=MAIN)

    with pytest.raises(GrantSetupRejected) as old_verifier:
        run_grant_renewal(
            confirm="YES_RENEW_7D",
            approved_expires_at=now + 7 * 86400,
            now=now,
            verifier=VERIFIER,
            git=rebind,
            pepper=pepper,
            grant_file=grant,
            key_file=key,
            public_file=public,
            protect=lambda _path: None,
        )
    with pytest.raises(GrantSetupRejected) as not_canonical:
        run_grant_renewal(
            confirm="YES_RENEW_7D",
            approved_expires_at=now + 7 * 86400,
            now=now,
            verifier=NEW_VERIFIER,
            git=diverged,
            pepper=pepper,
            grant_file=grant,
            key_file=key,
            public_file=public,
            protect=lambda _path: None,
        )
    document = run_grant_renewal(
        confirm="YES_RENEW_7D",
        approved_expires_at=now + 7 * 86400,
        now=now,
        verifier=NEW_VERIFIER,
        git=rebind,
        pepper=pepper,
        grant_file=grant,
        key_file=key,
        public_file=public,
        protect=lambda _path: None,
    )
    grant_90 = tmp_path / "standing-grant-90.json"
    key_90 = tmp_path / "grant-key-90.bin"
    public_90 = tmp_path / "public-authorization-90.json"
    write_operator_local_grant(
        mailbox=MAILBOX,
        selector="label:StatsEdgeSignals",
        pepper=pepper,
        now=now - 86_400,
        expires_at=now - 60,
        grant_file=grant_90,
        key_file=key_90,
    )
    ninety = run_grant_renewal(
        confirm="YES_RENEW_90D",
        approved_expires_at=now + 90 * 86400,
        now=now,
        verifier=INDEPENDENT_VERIFIER,
        git=_changed_blob_git(
            pepper,
            head=CANONICAL_MAIN,
            head_tree=CANONICAL_MAIN_TREE,
            head_blob=NEW_PILOT,
            source=CERTIFIED_SOURCE,
            source_tree=CERTIFIED_TREE,
            old_commit=OLD_SOURCE,
            old_tree=OLD_TREE,
            old_blob=OLD_PILOT,
            old_verifier=OLD_PUBLIC_VERIFIER,
        ),
        pepper=pepper,
        grant_file=grant_90,
        key_file=key_90,
        public_file=public_90,
        protect=lambda _path: None,
    )
    assert old_verifier.value.code == "GMAIL_PILOT_CANONICAL_MISMATCH"
    assert not_canonical.value.code == "GMAIL_PILOT_CANONICAL_MISMATCH"
    assert document["integrated_commit"] == SOURCE
    assert document["integrated_tree"] == SOURCE_TREE
    assert document["integrated_commit"] != MAIN
    assert document["verifier"] == NEW_VERIFIER
    assert document["expires_at"] == now + 7 * 86400
    assert ninety["integrated_commit"] == CERTIFIED_SOURCE
    assert ninety["integrated_tree"] == CERTIFIED_TREE
    assert ninety["integrated_commit"] != CANONICAL_MAIN
    assert ninety["verifier"] == CANONICAL_SOURCE_VERIFIER
    assert ninety["expires_at"] == now + 90 * 86400
    assert MAILBOX not in public.read_text(encoding="utf-8")
    assert MAILBOX not in public_90.read_text(encoding="utf-8")


def test_renewal_main_prints_90d_decision_and_window() -> None:
    source = (
        Path(__file__).parents[2] / "src" / "swingtrade" / "gmail_local_connect_setup.py"
    ).read_text(encoding="utf-8")
    assert "decision_required_90d=OPERATOR_LANE3_READONLY_GRANT_RENEWAL_90D_AUTHORIZED" in source
    assert "decision_required=OPERATOR_LANE3_READONLY_GRANT_RENEWAL_7D_AUTHORIZED" not in source
    assert 'print(f"proposed_expires_at={approved_7}")' not in source
    assert "proposed_expires_at_7d or proposed_expires_at_90d" in source
