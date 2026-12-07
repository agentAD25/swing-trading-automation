"""Windows-local Gmail standing-grant setup. It does not contact Google."""

from __future__ import annotations

import json
import os
import re
import secrets
import sys
from collections.abc import Callable
from pathlib import Path

from swingtrade.gmail_local_connect import (
    desktop_client_from_json_text,
    mailbox_commitment,
    public_standing_authorization,
    write_operator_local_grant,
)
from swingtrade.group4_email.gmail_readonly_pilot import (
    READONLY_CAMPAIGN,
    READONLY_SCOPE,
    authenticate_local_grant_evidence,
    evaluate_canonical_authorization,
    grant_mac,
    production_runtime_paths,
)
from swingtrade.group4_email.local_oauth_probe import LocalOAuthProbeRejected

_PILOT_PATH = "src/swingtrade/group4_email/gmail_readonly_pilot.py"
_ANCHOR_PATH = "docs/connectivity/gmail-standing-authorization.json"
_MAX_DAYS = 366
_RENEWAL_DAYS = 7
_RENEWAL_CONFIRM = "YES_RENEW_7D"
_REQUIRED_SELECTOR = "label:StatsEdgeSignals"
_VERIFIER = r"^bc-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
_WINDOWS_SID = re.compile(r"^S-1-5(-\d+)+$")


class GrantSetupRejected(Exception):
    """Sanitized setup failure. The message is the stable code."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def inspect_source_identity(git: Callable[[list[str]], str]) -> dict[str, str]:
    """Read origin/main and HEAD identities. Placeholder strings are rejected."""

    origin = git(["rev-parse", "origin/main"])
    origin_tree = git(["rev-parse", "origin/main^{tree}"])
    head = git(["rev-parse", "HEAD"])
    head_tree = git(["rev-parse", "HEAD^{tree}"])
    source = git(["rev-parse", f"HEAD:{_PILOT_PATH}"])
    recorded = git(["rev-parse", f"origin/main:{_PILOT_PATH}"])
    remote = git(["ls-remote", "origin", "refs/heads/main"]).split()[0]
    ancestor = git(["merge-base", "--is-ancestor", origin, "HEAD"])
    sha = re.compile(r"^[0-9a-f]{40}$")
    identities = (origin, origin_tree, head, head_tree, source, recorded, remote)
    if any(sha.fullmatch(value) is None for value in identities):
        raise GrantSetupRejected("GMAIL_PILOT_CANONICAL_MISMATCH")
    if origin != head or origin != remote or origin_tree != head_tree or source != recorded:
        raise GrantSetupRejected("GMAIL_PILOT_CANONICAL_MISMATCH")
    if ancestor != "0":
        raise GrantSetupRejected("GMAIL_PILOT_CANONICAL_MISMATCH")
    return {
        "commit": origin,
        "tree": origin_tree,
        "source_blob": source,
        "recorded_blob": recorded,
    }


def confirm_desktop_client(text: str) -> str:
    """Accept one installed Desktop client. The client id is not returned."""

    desktop_client_from_json_text(text, capability="readonly")
    return "GMAIL_OAUTH_CLIENT_SHAPE_PASS"


def run_grant_setup(
    *,
    mailbox: str,
    selector: str,
    days: int,
    confirm: str,
    now: int,
    verifier: str,
    git: Callable[[list[str]], str],
    client_text: str,
    pepper: bytes,
    grant_file: Path,
    key_file: Path,
    public_file: Path,
    protect: Callable[[Path], None],
) -> dict[str, object]:
    """Create matching local and public records. Existing files are not replaced."""

    if confirm != "YES":
        raise GrantSetupRejected("GMAIL_OAUTH_GRANT_NOT_CONFIRMED")
    if type(days) is not int or days < 1 or days > _MAX_DAYS:
        raise GrantSetupRejected("GMAIL_PILOT_GRANT_REJECTED")
    if re.fullmatch(_VERIFIER, verifier) is None:
        raise GrantSetupRejected("GMAIL_PILOT_GRANT_REJECTED")
    confirm_desktop_client(client_text)
    identity = inspect_source_identity(git)
    if grant_file.exists() or key_file.exists() or public_file.exists():
        raise GrantSetupRejected("GMAIL_OAUTH_GRANT_ALREADY_PRESENT")
    digest = mailbox_commitment(mailbox, pepper)
    public = public_standing_authorization(
        mailbox_commitment_hex=digest,
        selector=selector,
        not_before=now,
        expires_at=now + days * 86400,
        integrated_commit=identity["commit"],
        integrated_tree=identity["tree"],
        verifier=verifier,
    )
    shape = evaluate_canonical_authorization(
        public,
        now=now,
        ancestor=True,
        tree=identity["tree"],
        source_blob=identity["source_blob"],
        recorded_blob=identity["recorded_blob"],
    )
    if shape != "GMAIL_CANONICAL_GRANT_SHAPE_PASS":
        raise GrantSetupRejected(shape)
    grant_stage = _stage_path(grant_file)
    key_stage = _stage_path(key_file)
    public_stage = _stage_path(public_file)
    staged = (grant_stage, key_stage, public_stage)
    committed: list[Path] = []
    _discard(staged)
    try:
        write_operator_local_grant(
            mailbox=mailbox,
            selector=selector,
            pepper=pepper,
            now=now,
            expires_at=now + days * 86400,
            grant_file=grant_stage,
            key_file=key_stage,
        )
        protect(key_stage)
        protect(grant_stage)
        public_stage.parent.mkdir(parents=True, exist_ok=True)
        public_stage.write_text(json.dumps(public, indent=2) + "\n", encoding="utf-8")
        protect(public_stage)
        if mailbox in public_stage.read_text(encoding="utf-8"):
            raise GrantSetupRejected("GMAIL_PILOT_MAILBOX_REJECTED")
        for source, destination in (
            (grant_stage, grant_file),
            (key_stage, key_file),
            (public_stage, public_file),
        ):
            os.replace(source, destination)
            committed.append(destination)
            protect(destination)
    except BaseException:
        _discard((*staged, *committed))
        raise
    return public


def run_grant_renewal(
    *,
    confirm: str,
    approved_expires_at: int,
    now: int,
    verifier: str,
    git: Callable[[list[str]], str],
    pepper: bytes,
    grant_file: Path,
    key_file: Path,
    public_file: Path,
    protect: Callable[[Path], None],
) -> dict[str, object]:
    """Stage a seven-day replacement. Existing files are kept until replace."""

    if confirm != _RENEWAL_CONFIRM:
        raise GrantSetupRejected("GMAIL_OAUTH_GRANT_NOT_CONFIRMED")
    if type(now) is not int or type(approved_expires_at) is not int:
        raise GrantSetupRejected("GMAIL_PILOT_GRANT_REJECTED")
    if approved_expires_at != now + _RENEWAL_DAYS * 86400:
        raise GrantSetupRejected("GMAIL_PILOT_GRANT_REJECTED")
    if re.fullmatch(_VERIFIER, verifier) is None:
        raise GrantSetupRejected("GMAIL_PILOT_GRANT_REJECTED")
    if type(pepper) is not bytes or len(pepper) < 32:
        raise GrantSetupRejected("GMAIL_PILOT_GRANT_REJECTED")
    if not grant_file.is_file() or not key_file.is_file():
        raise GrantSetupRejected("GMAIL_OAUTH_GRANT_MISSING")
    stored_key = key_file.read_bytes()
    if stored_key != pepper:
        raise GrantSetupRejected("GMAIL_PILOT_GRANT_REJECTED")
    envelope = json.loads(grant_file.read_text(encoding="utf-8"))
    if type(envelope) is not dict:
        raise GrantSetupRejected("GMAIL_PILOT_GRANT_REJECTED")
    try:
        evidence = authenticate_local_grant_evidence(
            envelope.get("document"),
            envelope.get("mac"),
            pepper,
            now,
        )
    except Exception as rejected:
        code = getattr(rejected, "code", "GMAIL_PILOT_GRANT_REJECTED")
        raise GrantSetupRejected(code) from None
    if evidence.selector != _REQUIRED_SELECTOR or evidence.scope != READONLY_SCOPE:
        raise GrantSetupRejected("GMAIL_PILOT_GRANT_REJECTED")
    identity = inspect_source_identity(git)
    public = public_standing_authorization(
        mailbox_commitment_hex=evidence.mailbox_hash,
        selector=evidence.selector,
        not_before=now,
        expires_at=approved_expires_at,
        integrated_commit=identity["commit"],
        integrated_tree=identity["tree"],
        verifier=verifier,
    )
    if (
        public["mailbox_hash"] != evidence.mailbox_hash
        or public["selector"] != evidence.selector
        or public["scope"] != READONLY_SCOPE
        or public["campaign"] != READONLY_CAMPAIGN
        or public["expires_at"] != approved_expires_at
        or public["not_before"] != now
    ):
        raise GrantSetupRejected("GMAIL_PILOT_GRANT_REJECTED")
    shape = evaluate_canonical_authorization(
        public,
        now=now,
        ancestor=True,
        tree=identity["tree"],
        source_blob=identity["source_blob"],
        recorded_blob=identity["recorded_blob"],
    )
    if shape != "GMAIL_CANONICAL_GRANT_SHAPE_PASS":
        raise GrantSetupRejected(shape)
    replacement = _renewal_document(envelope["document"], now, approved_expires_at)
    if replacement["mailbox_hash"] != public["mailbox_hash"]:
        raise GrantSetupRejected("GMAIL_PILOT_MAILBOX_REJECTED")
    if replacement["selector"] != public["selector"]:
        raise GrantSetupRejected("GMAIL_PILOT_GRANT_REJECTED")
    if replacement["expires_at"] != public["expires_at"]:
        raise GrantSetupRejected("GMAIL_PILOT_GRANT_REJECTED")
    grant_stage = _stage_path(grant_file)
    public_stage = _stage_path(public_file)
    staged = (grant_stage, public_stage)
    _discard(staged)
    committed: list[Path] = []
    original_grant = grant_file.read_bytes()
    original_key = key_file.read_bytes()
    try:
        grant_stage.write_text(
            json.dumps(
                {"document": replacement, "mac": grant_mac(replacement, pepper)},
                separators=(",", ":"),
            ),
            encoding="utf-8",
        )
        protect(grant_stage)
        public_stage.parent.mkdir(parents=True, exist_ok=True)
        public_stage.write_text(json.dumps(public, indent=2) + "\n", encoding="utf-8")
        protect(public_stage)
        for source, destination in (
            (grant_stage, grant_file),
            (public_stage, public_file),
        ):
            os.replace(source, destination)
            committed.append(destination)
            protect(destination)
        if key_file.read_bytes() != original_key:
            raise GrantSetupRejected("GMAIL_PILOT_GRANT_REJECTED")
    except BaseException:
        _discard(staged)
        if grant_file.read_bytes() != original_grant and original_grant:
            grant_file.write_bytes(original_grant)
        raise
    return public


def _renewal_document(
    previous: object,
    now: int,
    expires_at: int,
) -> dict[str, object]:
    if type(previous) is not dict:
        raise GrantSetupRejected("GMAIL_PILOT_GRANT_REJECTED")
    document = dict(previous)
    document["not_before"] = now
    document["expires_at"] = expires_at
    return document


def selector_warning(selector: str) -> str:
    if "@" in selector:
        return "SELECTOR_REVEALS_ADDRESS"
    return "SELECTOR_NON_IDENTIFYING"


def current_windows_sid() -> str:
    """Return the attended process SID. The value is not logged."""

    import ctypes
    from ctypes import wintypes

    if sys.platform != "win32":
        raise GrantSetupRejected("GMAIL_PILOT_CUSTODY_REJECTED")
    token_query = 0x0008
    token_user = 1
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class _SidAndAttributes(ctypes.Structure):
        _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", wintypes.DWORD)]

    class _TokenUser(ctypes.Structure):
        _fields_ = [("User", _SidAndAttributes)]

    open_token = advapi32.OpenProcessToken
    open_token.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    open_token.restype = wintypes.BOOL
    convert = advapi32.ConvertSidToStringSidW
    convert.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    convert.restype = wintypes.BOOL
    token = wintypes.HANDLE()
    value: str | None = None
    if not open_token(kernel32.GetCurrentProcess(), token_query, ctypes.byref(token)):
        raise GrantSetupRejected("GMAIL_PILOT_CUSTODY_REJECTED")
    try:
        size = wintypes.DWORD()
        advapi32.GetTokenInformation(token, token_user, None, 0, ctypes.byref(size))
        if size.value < ctypes.sizeof(_TokenUser):
            raise GrantSetupRejected("GMAIL_PILOT_CUSTODY_REJECTED")
        buffer = ctypes.create_string_buffer(size.value)
        if not advapi32.GetTokenInformation(
            token,
            token_user,
            buffer,
            size,
            ctypes.byref(size),
        ):
            raise GrantSetupRejected("GMAIL_PILOT_CUSTODY_REJECTED")
        sid = ctypes.cast(buffer, ctypes.POINTER(_TokenUser)).contents.User.Sid
        rendered = wintypes.LPWSTR()
        if not convert(sid, ctypes.byref(rendered)):
            raise GrantSetupRejected("GMAIL_PILOT_CUSTODY_REJECTED")
        try:
            value = rendered.value
        finally:
            kernel32.LocalFree(rendered)
    finally:
        kernel32.CloseHandle(token)
    if type(value) is not str or _WINDOWS_SID.fullmatch(value) is None:
        raise GrantSetupRejected("GMAIL_PILOT_CUSTODY_REJECTED")
    return value


def protect_windows_file(
    path: Path,
    *,
    account: Callable[[], str] | None = None,
    invoke: Callable[[list[str]], int] | None = None,
) -> None:
    """Restrict a local file to the current SID. The SID is not printed."""

    if invoke is None and sys.platform != "win32":
        return
    if not path.is_file():
        raise GrantSetupRejected("GMAIL_PILOT_CUSTODY_REJECTED")
    sid = (account or current_windows_sid)()
    if type(sid) is not str or _WINDOWS_SID.fullmatch(sid) is None:
        raise GrantSetupRejected("GMAIL_PILOT_CUSTODY_REJECTED")
    runner = invoke or _run_icacls
    grant = [
        "icacls",
        str(path),
        "/inheritance:r",
        "/grant:r",
        f"*{sid}:(F)",
    ]
    owner = ["icacls", str(path), "/setowner", f"*{sid}"]
    if runner(grant) != 0 or runner(owner) != 0:
        raise GrantSetupRejected("GMAIL_PILOT_CUSTODY_REJECTED")


def _run_icacls(argv: list[str]) -> int:
    import subprocess

    if any(argument.startswith("/grant:r") and argument != "/grant:r" for argument in argv):
        raise GrantSetupRejected("GMAIL_PILOT_CUSTODY_REJECTED")
    completed = subprocess.run(
        argv,
        capture_output=True,
        timeout=10,
        check=False,
    )
    return int(completed.returncode)


def _stage_path(path: Path) -> Path:
    return path.with_name(path.name + ".staging")


def _discard(paths: tuple[Path, ...] | list[Path]) -> None:
    for path in paths:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            continue


def _git(args: list[str], cwd: Path) -> str:
    import subprocess

    completed = subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        timeout=20,
        check=False,
    )
    if args[:2] == ["merge-base", "--is-ancestor"]:
        return str(completed.returncode)
    if completed.returncode != 0:
        raise GrantSetupRejected("GMAIL_PILOT_CANONICAL_MISMATCH")
    try:
        return completed.stdout.decode("utf-8").strip()
    except UnicodeError:
        raise GrantSetupRejected("GMAIL_PILOT_CANONICAL_MISMATCH") from None


def main() -> int:
    """Attended setup. Prompts stay on this computer."""

    if sys.platform != "win32":
        print("GMAIL_OAUTH_LIVE_UNAUTHORIZED")
        return 1
    import getpass
    import time

    paths = production_runtime_paths()
    try:
        client_text = paths.client_file.read_text(encoding="utf-8")
        confirm_desktop_client(client_text)
        print("client=GMAIL_OAUTH_CLIENT_SHAPE_PASS")
        print(f"campaign={READONLY_CAMPAIGN}")
        print(f"scope={READONLY_SCOPE}")
        print("token_attempts=20")
        print("read_gets=50")
        print("max_messages=10")
        print("methods=GET,POST")
        print("suggested_days=1")
        mailbox = getpass.getpass("mailbox> ")
        selector = input("selector> ").strip()
        print(f"selector_privacy={selector_warning(selector)}")
        days_text = input("days [1]> ").strip() or "1"
        days = int(days_text)
        confirm = input("type YES to approve> ").strip()
        verifier = input("verifier> ").strip()
        public = run_grant_setup(
            mailbox=mailbox,
            selector=selector,
            days=days,
            confirm=confirm,
            now=int(time.time()),
            verifier=verifier,
            git=lambda args: _git(args, Path.cwd()),
            client_text=client_text,
            pepper=secrets.token_bytes(32),
            grant_file=paths.grant_file,
            key_file=paths.key_file,
            public_file=paths.grant_file.parent / "public-authorization.json",
            protect=protect_windows_file,
        )
    except (
        GrantSetupRejected,
        LocalOAuthProbeRejected,
        OSError,
        ValueError,
    ) as rejected:
        code = getattr(rejected, "code", "GMAIL_PILOT_GRANT_REJECTED")
        print(code)
        return 1
    print("GMAIL_LOCAL_GRANT_WRITTEN")
    print(f"campaign={public['campaign']}")
    print(f"selector_privacy={selector_warning(str(public['selector']))}")
    print(f"repo_file={_ANCHOR_PATH}")
    return 0


def renewal_main() -> int:
    """Attended seven-day renewal. It does not contact Google or mint a token."""

    if sys.platform != "win32":
        print("GMAIL_OAUTH_LIVE_UNAUTHORIZED")
        return 1
    import time

    paths = production_runtime_paths()
    try:
        pepper = paths.key_file.read_bytes()
        now = int(time.time())
        approved = now + _RENEWAL_DAYS * 86400
        print(f"campaign={READONLY_CAMPAIGN}")
        print(f"scope={READONLY_SCOPE}")
        print(f"selector={_REQUIRED_SELECTOR}")
        print(f"proposed_expires_at={approved}")
        print("refresh_login=NOT_REQUIRED")
        confirm = input("type YES_RENEW_7D to approve> ").strip()
        expires_text = input("type proposed_expires_at to confirm> ").strip()
        verifier = input("verifier> ").strip()
        public = run_grant_renewal(
            confirm=confirm,
            approved_expires_at=int(expires_text),
            now=now,
            verifier=verifier,
            git=lambda args: _git(args, Path.cwd()),
            pepper=pepper,
            grant_file=paths.grant_file,
            key_file=paths.key_file,
            public_file=paths.grant_file.parent / "public-authorization-renewal.json",
            protect=protect_windows_file,
        )
    except (
        GrantSetupRejected,
        LocalOAuthProbeRejected,
        OSError,
        ValueError,
    ) as rejected:
        code = getattr(rejected, "code", "GMAIL_PILOT_GRANT_REJECTED")
        print(code)
        return 1
    print("GMAIL_LOCAL_GRANT_RENEWAL_STAGED")
    print(f"campaign={public['campaign']}")
    print(f"expires_at={public['expires_at']}")
    print("operator_public_record_required=yes")
    print("google_refresh_separate=yes")
    return 0


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "renew-7d":
        raise SystemExit(renewal_main())
    raise SystemExit(main())
