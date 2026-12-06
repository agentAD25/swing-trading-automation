"""Windows-local Gmail standing-grant setup. It does not contact Google."""

from __future__ import annotations

import json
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
    evaluate_canonical_authorization,
    production_runtime_paths,
)
from swingtrade.group4_email.local_oauth_probe import LocalOAuthProbeRejected

_PILOT_PATH = "src/swingtrade/group4_email/gmail_readonly_pilot.py"
_ANCHOR_PATH = "docs/connectivity/gmail-standing-authorization.json"
_MAX_DAYS = 366
_VERIFIER = r"^bc-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"


class GrantSetupRejected(Exception):
    """Sanitized setup failure. The message is the stable code."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def inspect_source_identity(git: Callable[[list[str]], str]) -> dict[str, str]:
    """Read origin/main and HEAD identities. Placeholder strings are rejected."""

    import re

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

    import re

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
    write_operator_local_grant(
        mailbox=mailbox,
        selector=selector,
        pepper=pepper,
        now=now,
        expires_at=now + days * 86400,
        grant_file=grant_file,
        key_file=key_file,
    )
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
    public_file.parent.mkdir(parents=True, exist_ok=True)
    public_file.write_text(json.dumps(public, indent=2) + "\n", encoding="utf-8")
    protect(grant_file)
    protect(key_file)
    protect(public_file)
    if mailbox in public_file.read_text(encoding="utf-8"):
        raise GrantSetupRejected("GMAIL_PILOT_MAILBOX_REJECTED")
    return public


def selector_warning(selector: str) -> str:
    if "@" in selector:
        return "SELECTOR_REVEALS_ADDRESS"
    return "SELECTOR_NON_IDENTIFYING"


def protect_windows_file(path: Path) -> None:
    """Restrict a local file to the current user. This does not print the path owner."""

    import getpass
    import subprocess

    if sys.platform != "win32":
        return
    user = getpass.getuser()
    completed = subprocess.run(
        ["icacls", str(path), "/inheritance:r", f"/grant:r{user}:(F)"],
        capture_output=True,
        timeout=10,
        check=False,
    )
    if completed.returncode != 0:
        raise GrantSetupRejected("GMAIL_PILOT_CUSTODY_REJECTED")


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


if __name__ == "__main__":
    raise SystemExit(main())
