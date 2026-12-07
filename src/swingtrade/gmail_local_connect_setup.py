"""Windows-local Gmail standing-grant setup. It does not contact Google."""

from __future__ import annotations

import hashlib
import hmac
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
_RENEWAL_WINDOWS = {"YES_RENEW_7D": 7, "YES_RENEW_90D": 90}
_REQUIRED_SELECTOR = "label:StatsEdgeSignals"
_VERIFIER = r"^bc-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
_INDEPENDENT_VERIFIER = (
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
)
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


def canonical_certified_verifier(verifier: str) -> str:
    """Map an independent verifier UUID to the public `bc-UUID` record form."""

    if re.fullmatch(_VERIFIER, verifier) is not None:
        return verifier
    if re.fullmatch(_INDEPENDENT_VERIFIER, verifier) is not None:
        return f"bc-{verifier}"
    raise GrantSetupRejected("GMAIL_PILOT_GRANT_REJECTED")


def inspect_certified_gmail_binding(
    git: Callable[[list[str]], str],
    verifier: str,
) -> dict[str, str]:
    """Bind renewal to the certified Gmail source ancestor on origin/main."""

    canonical = canonical_certified_verifier(verifier)
    origin = git(["rev-parse", "origin/main"])
    remote = git(["ls-remote", "origin", "refs/heads/main"]).split()[0]
    head = git(["rev-parse", "HEAD"])
    head_tree = git(["rev-parse", "HEAD^{tree}"])
    head_blob = git(["rev-parse", f"HEAD:{_PILOT_PATH}"])
    origin_blob = git(["rev-parse", f"origin/main:{_PILOT_PATH}"])
    sha = re.compile(r"^[0-9a-f]{40}$")
    identities = (origin, remote, head, head_tree, head_blob, origin_blob)
    if any(sha.fullmatch(value) is None for value in identities):
        raise GrantSetupRejected("GMAIL_PILOT_CANONICAL_MISMATCH")
    if origin != remote or head_blob != origin_blob:
        raise GrantSetupRejected("GMAIL_PILOT_CANONICAL_MISMATCH")
    try:
        document = json.loads(git(["show", f"origin/main:{_ANCHOR_PATH}"]))
    except (json.JSONDecodeError, TypeError, ValueError) as rejected:
        raise GrantSetupRejected("GMAIL_PILOT_CANONICAL_MISMATCH") from rejected
    if type(document) is not dict:
        raise GrantSetupRejected("GMAIL_PILOT_CANONICAL_MISMATCH")
    commit = document.get("integrated_commit")
    tree = document.get("integrated_tree")
    recorded = document.get("verifier")
    mailbox = document.get("mailbox_hash")
    selector = document.get("selector")
    if type(commit) is not str or type(tree) is not str:
        raise GrantSetupRejected("GMAIL_PILOT_CANONICAL_MISMATCH")
    if type(mailbox) is not str or type(selector) is not str:
        raise GrantSetupRejected("GMAIL_PILOT_CANONICAL_MISMATCH")
    recorded_tree = git(["rev-parse", f"{commit}^{{tree}}"])
    recorded_blob = git(["rev-parse", f"{commit}:{_PILOT_PATH}"])
    ancestor_main = git(["merge-base", "--is-ancestor", commit, origin])
    ancestor_head = git(["merge-base", "--is-ancestor", commit, "HEAD"])
    if ancestor_main != "0" or ancestor_head != "0":
        raise GrantSetupRejected("GMAIL_PILOT_CANONICAL_MISMATCH")
    if recorded_blob == head_blob:
        if recorded != canonical or recorded_tree != tree:
            raise GrantSetupRejected("GMAIL_PILOT_CANONICAL_MISMATCH")
        source_commit = commit
        source_tree = tree
        source_blob = recorded_blob
    else:
        if head != origin or recorded == canonical or recorded_tree != tree:
            raise GrantSetupRejected("GMAIL_PILOT_CANONICAL_MISMATCH")
        source_commit = git(["rev-list", "-1", "HEAD", "--", _PILOT_PATH])
        if sha.fullmatch(source_commit) is None:
            raise GrantSetupRejected("GMAIL_PILOT_CANONICAL_MISMATCH")
        source_tree = git(["rev-parse", f"{source_commit}^{{tree}}"])
        source_blob = git(["rev-parse", f"{source_commit}:{_PILOT_PATH}"])
        source_on_origin = git(["merge-base", "--is-ancestor", source_commit, origin])
        source_on_head = git(["merge-base", "--is-ancestor", source_commit, "HEAD"])
        if any(sha.fullmatch(value) is None for value in (source_tree, source_blob)):
            raise GrantSetupRejected("GMAIL_PILOT_CANONICAL_MISMATCH")
        if source_on_origin != "0" or source_on_head != "0":
            raise GrantSetupRejected("GMAIL_PILOT_CANONICAL_MISMATCH")
        if source_blob != head_blob or source_commit == commit:
            raise GrantSetupRejected("GMAIL_PILOT_CANONICAL_MISMATCH")
    return {
        "commit": source_commit,
        "tree": source_tree,
        "source_blob": source_blob,
        "recorded_blob": source_blob,
        "verifier": canonical,
        "mailbox_hash": mailbox,
        "selector": selector,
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
    """Prepare a local replacement. The live grant is replaced once."""

    if confirm not in _RENEWAL_WINDOWS:
        raise GrantSetupRejected("GMAIL_OAUTH_GRANT_NOT_CONFIRMED")
    _require_renewal_window(confirm, now, approved_expires_at)
    if type(pepper) is not bytes or len(pepper) < 32:
        raise GrantSetupRejected("GMAIL_PILOT_GRANT_REJECTED")
    if not grant_file.is_file() or not key_file.is_file():
        raise GrantSetupRejected("GMAIL_OAUTH_GRANT_MISSING")
    if key_file.read_bytes() != pepper:
        raise GrantSetupRejected("GMAIL_PILOT_GRANT_REJECTED")
    recovered = recover_grant_renewal(
        grant_file=grant_file,
        key_file=key_file,
        public_file=public_file,
        pepper=pepper,
        now=now,
        protect=protect,
    )
    if recovered == "GMAIL_LOCAL_GRANT_RENEWAL_STAGED":
        current = json.loads(public_file.read_text(encoding="utf-8"))
        if current.get("expires_at") == approved_expires_at:
            return current
        _discard_package(_package_dir(grant_file))
    identity = inspect_certified_gmail_binding(git, verifier)
    envelope = json.loads(grant_file.read_text(encoding="utf-8"))
    evidence = _renewal_evidence(envelope, pepper, now)
    if evidence.mailbox_hash != identity["mailbox_hash"]:
        raise GrantSetupRejected("GMAIL_PILOT_MAILBOX_REJECTED")
    if evidence.selector != identity["selector"] or evidence.selector != _REQUIRED_SELECTOR:
        raise GrantSetupRejected("GMAIL_PILOT_GRANT_REJECTED")
    if evidence.scope != READONLY_SCOPE:
        raise GrantSetupRejected("GMAIL_PILOT_GRANT_REJECTED")
    public = public_standing_authorization(
        mailbox_commitment_hex=evidence.mailbox_hash,
        selector=evidence.selector,
        not_before=now,
        expires_at=approved_expires_at,
        integrated_commit=identity["commit"],
        integrated_tree=identity["tree"],
        verifier=identity["verifier"],
    )
    if (
        public["mailbox_hash"] != evidence.mailbox_hash
        or public["selector"] != evidence.selector
        or public["scope"] != READONLY_SCOPE
        or public["campaign"] != READONLY_CAMPAIGN
        or public["expires_at"] != approved_expires_at
        or public["not_before"] != now
        or public["integrated_commit"] != identity["commit"]
        or public["integrated_tree"] != identity["tree"]
        or public["verifier"] != identity["verifier"]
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
    replacement_raw = json.dumps(
        {"document": replacement, "mac": grant_mac(replacement, pepper)},
        separators=(",", ":"),
    ).encode("utf-8")
    public_raw = (json.dumps(public, indent=2) + "\n").encode("utf-8")
    original_raw = grant_file.read_bytes()
    original_key = key_file.read_bytes()
    if _sha256(replacement_raw) == _sha256(original_raw) and public_file.is_file():
        current = json.loads(public_file.read_text(encoding="utf-8"))
        if current == public:
            return public
    package = _package_dir(grant_file)
    install = _install_path(grant_file)
    _discard_package(package)
    _discard((install,))
    try:
        package.mkdir(parents=True, exist_ok=True)
        original_path = package / "original.json"
        replacement_path = package / "replacement.json"
        public_path = package / "public.json"
        original_path.write_bytes(original_raw)
        protect(original_path)
        replacement_path.write_bytes(replacement_raw)
        protect(replacement_path)
        public_path.write_bytes(public_raw)
        protect(public_path)
        intent = _seal_intent(
            {
                "state": "READY",
                "original_sha256": _sha256(original_raw),
                "replacement_sha256": _sha256(replacement_raw),
                "public_sha256": _sha256(public_raw),
                "expires_at": approved_expires_at,
                "not_before": now,
                "source_commit": identity["commit"],
            },
            pepper,
        )
        intent_path = package / "intent.json"
        intent_path.write_text(json.dumps(intent, separators=(",", ":")), encoding="utf-8")
        protect(intent_path)
        _commit_ready_package(
            grant_file=grant_file,
            public_file=public_file,
            package=package,
            pepper=pepper,
            protect=protect,
        )
        if key_file.read_bytes() != original_key:
            raise GrantSetupRejected("GMAIL_PILOT_GRANT_REJECTED")
    except BaseException:
        _abort_install(grant_file, original_raw)
        _discard((install,))
        if grant_file.read_bytes() != original_raw:
            grant_file.write_bytes(original_raw)
            protect(grant_file)
        raise
    return public


def recover_grant_renewal(
    *,
    grant_file: Path,
    key_file: Path,
    public_file: Path,
    pepper: bytes,
    now: int,
    protect: Callable[[Path], None],
) -> str:
    """Finish or discard an interrupted renewal. Revoked originals are not restored."""

    if type(pepper) is not bytes or len(pepper) < 32:
        raise GrantSetupRejected("GMAIL_PILOT_GRANT_REJECTED")
    if not grant_file.is_file() or not key_file.is_file():
        raise GrantSetupRejected("GMAIL_OAUTH_GRANT_MISSING")
    if key_file.read_bytes() != pepper:
        raise GrantSetupRejected("GMAIL_PILOT_GRANT_REJECTED")
    package = _package_dir(grant_file)
    intent_path = package / "intent.json"
    if not intent_path.is_file():
        _discard_package(package)
        return "GMAIL_RENEWAL_NOT_IN_PROGRESS"
    try:
        intent = _open_intent(intent_path.read_text(encoding="utf-8"), pepper)
    except GrantSetupRejected:
        _discard_package(package)
        return "GMAIL_RENEWAL_INCOMPLETE_DISCARDED"
    state = intent.get("state")
    original_path = package / "original.json"
    if state == "STAGING" or not original_path.is_file():
        _discard_package(package)
        return "GMAIL_RENEWAL_INCOMPLETE_DISCARDED"
    original_raw = original_path.read_bytes()
    if _sha256(original_raw) != intent.get("original_sha256"):
        _discard_package(package)
        return "GMAIL_RENEWAL_INCOMPLETE_DISCARDED"
    if _revoked_envelope(original_raw):
        _discard_package(package)
        return "GMAIL_RENEWAL_INCOMPLETE_DISCARDED"
    current = grant_file.read_bytes()
    if state == "READY" and _sha256(current) == intent.get("original_sha256"):
        _discard_package(package)
        return "GMAIL_RENEWAL_ORIGINAL_PRESERVED"
    if state in {"READY", "COMMITTED"} and _sha256(current) == intent.get("replacement_sha256"):
        _commit_ready_package(
            grant_file=grant_file,
            public_file=public_file,
            package=package,
            pepper=pepper,
            protect=protect,
        )
        return "GMAIL_LOCAL_GRANT_RENEWAL_STAGED"
    _discard_package(package)
    return "GMAIL_RENEWAL_INCOMPLETE_DISCARDED"


def _require_renewal_window(confirm: str, now: int, approved_expires_at: int) -> None:
    days = _RENEWAL_WINDOWS.get(confirm)
    if days is None or type(now) is not int or type(approved_expires_at) is not int:
        raise GrantSetupRejected("GMAIL_PILOT_GRANT_REJECTED")
    if approved_expires_at != now + days * 86400:
        raise GrantSetupRejected("GMAIL_PILOT_GRANT_REJECTED")


def _renewal_evidence(envelope: object, pepper: bytes, now: int) -> object:
    if type(envelope) is not dict:
        raise GrantSetupRejected("GMAIL_PILOT_GRANT_REJECTED")
    try:
        return authenticate_local_grant_evidence(
            envelope.get("document"),
            envelope.get("mac"),
            pepper,
            now,
        )
    except Exception as rejected:
        code = getattr(rejected, "code", "GMAIL_PILOT_GRANT_REJECTED")
        raise GrantSetupRejected(code) from None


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


def _package_dir(grant_file: Path) -> Path:
    return grant_file.with_name(grant_file.name + ".renewal")


def _install_path(grant_file: Path) -> Path:
    return grant_file.with_name(grant_file.name + ".install")


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _seal_intent(body: dict[str, object], key: bytes) -> dict[str, object]:
    ordered = {name: body[name] for name in sorted(body)}
    sealed = dict(ordered)
    sealed["seal"] = hmac.new(key, _intent_payload(ordered), "sha256").hexdigest()
    return sealed


def _open_intent(raw: str, key: bytes) -> dict[str, object]:
    try:
        body = json.loads(raw)
    except json.JSONDecodeError as rejected:
        raise GrantSetupRejected("GMAIL_PILOT_GRANT_REJECTED") from rejected
    if type(body) is not dict or "seal" not in body:
        raise GrantSetupRejected("GMAIL_PILOT_GRANT_REJECTED")
    expected = hmac.new(key, _intent_payload({k: body[k] for k in body if k != "seal"}), "sha256")
    if not hmac.compare_digest(str(body["seal"]), expected.hexdigest()):
        raise GrantSetupRejected("GMAIL_PILOT_GRANT_REJECTED")
    return body


def _intent_payload(body: dict[str, object]) -> bytes:
    ordered = {name: body[name] for name in sorted(body)}
    return json.dumps(ordered, separators=(",", ":")).encode("utf-8")


def _commit_ready_package(
    *,
    grant_file: Path,
    public_file: Path,
    package: Path,
    pepper: bytes,
    protect: Callable[[Path], None],
) -> None:
    intent = _open_intent((package / "intent.json").read_text(encoding="utf-8"), pepper)
    replacement_raw = (package / "replacement.json").read_bytes()
    public_raw = (package / "public.json").read_bytes()
    original_raw = (package / "original.json").read_bytes()
    if _sha256(replacement_raw) != intent.get("replacement_sha256"):
        raise GrantSetupRejected("GMAIL_PILOT_GRANT_REJECTED")
    if _sha256(public_raw) != intent.get("public_sha256"):
        raise GrantSetupRejected("GMAIL_PILOT_GRANT_REJECTED")
    if _sha256(original_raw) != intent.get("original_sha256"):
        raise GrantSetupRejected("GMAIL_PILOT_GRANT_REJECTED")
    current = grant_file.read_bytes()
    if _sha256(current) not in {intent.get("original_sha256"), intent.get("replacement_sha256")}:
        raise GrantSetupRejected("GMAIL_PILOT_GRANT_REJECTED")
    install = _install_path(grant_file)
    try:
        if _sha256(current) == intent.get("original_sha256"):
            install.write_bytes(replacement_raw)
            protect(install)
            os.replace(install, grant_file)
            protect(grant_file)
        public_file.parent.mkdir(parents=True, exist_ok=True)
        public_install = public_file.with_name(public_file.name + ".install")
        public_install.write_bytes(public_raw)
        protect(public_install)
        os.replace(public_install, public_file)
        protect(public_file)
        committed = dict(intent)
        committed["state"] = "COMMITTED"
        committed.pop("seal", None)
        sealed = _seal_intent(committed, pepper)
        (package / "intent.json").write_text(
            json.dumps(sealed, separators=(",", ":")),
            encoding="utf-8",
        )
        protect(package / "intent.json")
    except BaseException:
        _abort_install(grant_file, original_raw)
        _discard((install, public_file.with_name(public_file.name + ".install")))
        raise


def _abort_install(grant_file: Path, original_raw: bytes) -> None:
    if _revoked_envelope(original_raw):
        return
    if not grant_file.exists():
        grant_file.write_bytes(original_raw)
        return
    if grant_file.read_bytes() != original_raw:
        grant_file.write_bytes(original_raw)


def _revoked_envelope(raw: bytes) -> bool:
    try:
        envelope = json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        return True
    if type(envelope) is not dict:
        return True
    document = envelope.get("document")
    return type(document) is dict and document.get("revoked") is not False


def _discard_package(package: Path) -> None:
    if not package.exists():
        return
    for child in package.glob("*"):
        _discard((child,))
    try:
        package.rmdir()
    except OSError:
        return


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
    """Attended local renewal. It does not contact Google or mint a token."""

    if sys.platform != "win32":
        print("GMAIL_OAUTH_LIVE_UNAUTHORIZED")
        return 1
    import time

    paths = production_runtime_paths()
    try:
        pepper = paths.key_file.read_bytes()
        now = int(time.time())
        approved_7 = now + _RENEWAL_DAYS * 86400
        approved_90 = now + _RENEWAL_WINDOWS["YES_RENEW_90D"] * 86400
        print(f"campaign={READONLY_CAMPAIGN}")
        print(f"scope={READONLY_SCOPE}")
        print(f"selector={_REQUIRED_SELECTOR}")
        print(f"proposed_expires_at_7d={approved_7}")
        print(f"proposed_expires_at_90d={approved_90}")
        print("refresh_login=NOT_REQUIRED")
        print("decision_required_7d=OPERATOR_LANE3_READONLY_GRANT_RENEWAL_7D_AUTHORIZED")
        print("decision_required_90d=OPERATOR_LANE3_READONLY_GRANT_RENEWAL_90D_AUTHORIZED")
        print("recovery_entry=python -m swingtrade.gmail_local_connect_setup recover-7d")
        confirm = input("type YES_RENEW_7D or YES_RENEW_90D to approve> ").strip()
        expires_text = input(
            "type matching proposed_expires_at_7d or proposed_expires_at_90d to confirm> "
        ).strip()
        verifier = input("certified_source_verifier> ").strip()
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
    print(f"integrated_commit={public['integrated_commit']}")
    print(f"integrated_tree={public['integrated_tree']}")
    print("operator_public_record_required=yes")
    print("google_refresh_separate=yes")
    print(f"repo_file={_ANCHOR_PATH}")
    return 0


def recovery_main() -> int:
    """Recover an interrupted seven-day renewal. It does not contact Google."""

    if sys.platform != "win32":
        print("GMAIL_OAUTH_LIVE_UNAUTHORIZED")
        return 1
    import time

    paths = production_runtime_paths()
    try:
        code = recover_grant_renewal(
            grant_file=paths.grant_file,
            key_file=paths.key_file,
            public_file=paths.grant_file.parent / "public-authorization-renewal.json",
            pepper=paths.key_file.read_bytes(),
            now=int(time.time()),
            protect=protect_windows_file,
        )
    except (
        GrantSetupRejected,
        LocalOAuthProbeRejected,
        OSError,
        ValueError,
    ) as rejected:
        printed = getattr(rejected, "code", "GMAIL_PILOT_GRANT_REJECTED")
        print(printed)
        return 1
    print(code)
    return 0


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "renew-7d":
        raise SystemExit(renewal_main())
    if len(sys.argv) > 1 and sys.argv[1] == "recover-7d":
        raise SystemExit(recovery_main())
    raise SystemExit(main())
