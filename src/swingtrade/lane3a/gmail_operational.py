"""Source-bound Lane 3A operational authority. Design acceptance is not enough."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from swingtrade.alpaca_paper_grant import (
    PRODUCTION_PUBLIC_EXPONENT,
    PRODUCTION_PUBLIC_MODULUS,
    verify_pkcs1_sha256,
)
from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.gmail_grant import LANE3A_CUSTODY_TARGET, SourceIdentity

OPERATIONAL_CAPABILITY = "LANE3A_OPERATIONAL_COMMISSIONING"
OPERATIONAL_DECISION = "OPERATOR_LANE3A_OPERATIONAL_COMMISSIONING_AUTHORIZED"
_OPERATIONAL_KEYS = frozenset(
    {
        "authorized_commit",
        "authorized_tree",
        "campaign_id",
        "capability",
        "custody_authorized",
        "custody_target",
        "decision",
        "expires_at",
        "oauth_enrollment_authorized",
        "revoked",
        "signature",
        "windows_sid",
    }
)
_SIGNED_KEYS = (
    "authorized_commit",
    "authorized_tree",
    "campaign_id",
    "capability",
    "custody_authorized",
    "custody_target",
    "decision",
    "expires_at",
    "oauth_enrollment_authorized",
    "revoked",
    "windows_sid",
)
_BROAD_WRITE_PRINCIPALS = (
    "Everyone",
    "BUILTIN\\Users",
    "NT AUTHORITY\\Authenticated Users",
)
_WRITE_MARKERS = ("(F)", "(M)", "(W)", "(WD)", "(AD)", "(WDAC)", "(WO)")


class _Trusted:
    """Private proof that a local operational-authority file authenticated."""


_TRUSTED = _Trusted()
_PROCESS_KEY = secrets.token_bytes(32)
_ISSUED: set[int] = set()


@dataclass(frozen=True)
class TrustedOperationalAuthority:
    """Operational proof held only after Operator signature authentication."""

    capability: str
    authorized_commit: str
    authorized_tree: str
    campaign_id: str
    expires_at: int
    revoked: bool
    custody_target: str
    oauth_enrollment_authorized: bool
    custody_authorized: bool
    seal: str = field(default="", repr=False, compare=False)
    proof: object = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.proof is not _TRUSTED:
            raise TradeCompletionRejected("OPERATIONAL_AUTHORITY_UNVERIFIED")


def _authority_seal(authority: TrustedOperationalAuthority) -> str:
    payload = {
        "authorized_commit": authority.authorized_commit,
        "authorized_tree": authority.authorized_tree,
        "campaign_id": authority.campaign_id,
        "capability": authority.capability,
        "custody_authorized": authority.custody_authorized,
        "custody_target": authority.custody_target,
        "expires_at": authority.expires_at,
        "oauth_enrollment_authorized": authority.oauth_enrollment_authorized,
        "revoked": authority.revoked,
    }
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return hmac.new(_PROCESS_KEY, raw, hashlib.sha256).hexdigest()


def operational_authority_allowed(authority: object) -> bool:
    """A caller boolean or copied object does not authorize custody or OAuth."""

    if type(authority) is not TrustedOperationalAuthority or authority.proof is not _TRUSTED:
        return False
    if id(authority) not in _ISSUED:
        return False
    return hmac.compare_digest(authority.seal, _authority_seal(authority))


def require_operational_authority(
    authority: object,
    *,
    source: SourceIdentity,
    now: int,
    campaign_id: str,
) -> TrustedOperationalAuthority:
    if not operational_authority_allowed(authority):
        raise TradeCompletionRejected("OPERATIONAL_AUTHORITY_ABSENT")
    trusted = authority
    if type(trusted) is not TrustedOperationalAuthority:
        raise TradeCompletionRejected("OPERATIONAL_AUTHORITY_ABSENT")
    if trusted.revoked:
        raise TradeCompletionRejected("OPERATIONAL_AUTHORITY_REVOKED")
    if now >= trusted.expires_at:
        raise TradeCompletionRejected("OPERATIONAL_AUTHORITY_EXPIRED")
    if trusted.authorized_commit != source.commit or trusted.authorized_tree != source.tree:
        raise TradeCompletionRejected("SOURCE_IDENTITY_MISMATCH")
    if trusted.campaign_id != campaign_id:
        raise TradeCompletionRejected("STALE_CAMPAIGN")
    if trusted.oauth_enrollment_authorized is not True or trusted.custody_authorized is not True:
        raise TradeCompletionRejected("OPERATIONAL_AUTHORITY_INVALID")
    if trusted.custody_target != LANE3A_CUSTODY_TARGET:
        raise TradeCompletionRejected("CREDENTIAL_TARGET_REJECTED")
    return trusted


def canonical_operational_payload(fields: dict[str, object]) -> bytes:
    """Canonical Operator-signed bytes. A local writer cannot mint this proof."""

    body = {key: fields.get(key) for key in _SIGNED_KEYS}
    return json.dumps(body, separators=(",", ":"), sort_keys=True).encode("utf-8")


def current_windows_sid() -> str:
    """Return the current process Windows SID. This is not a credential."""

    if sys.platform != "win32":
        raise TradeCompletionRejected("OPERATIONAL_AUTHORITY_CUSTODY_REJECTED")
    import ctypes
    from ctypes import wintypes

    token_query = 0x0008
    token_user = 1
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    token = wintypes.HANDLE()
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    advapi32.OpenProcessToken.argtypes = (
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    )
    advapi32.OpenProcessToken.restype = wintypes.BOOL
    process = kernel32.GetCurrentProcess()
    if not advapi32.OpenProcessToken(process, token_query, ctypes.byref(token)):
        raise TradeCompletionRejected("OPERATIONAL_AUTHORITY_CUSTODY_REJECTED")
    try:
        needed = wintypes.DWORD(0)
        advapi32.GetTokenInformation(token, token_user, None, 0, ctypes.byref(needed))
        if needed.value < 1:
            raise TradeCompletionRejected("OPERATIONAL_AUTHORITY_CUSTODY_REJECTED")
        buffer = ctypes.create_string_buffer(needed.value)
        if not advapi32.GetTokenInformation(
            token, token_user, buffer, needed, ctypes.byref(needed)
        ):
            raise TradeCompletionRejected("OPERATIONAL_AUTHORITY_CUSTODY_REJECTED")
        sid_ptr = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p)).contents
        text = ctypes.c_wchar_p()
        if not advapi32.ConvertSidToStringSidW(sid_ptr, ctypes.byref(text)):
            raise TradeCompletionRejected("OPERATIONAL_AUTHORITY_CUSTODY_REJECTED")
        try:
            value = text.value
        finally:
            kernel32.LocalFree(text)
        if type(value) is not str or value == "":
            raise TradeCompletionRejected("OPERATIONAL_AUTHORITY_CUSTODY_REJECTED")
        return value
    finally:
        kernel32.CloseHandle(token)


def require_operational_file_custody(path: Path) -> None:
    """Refuse an authority file that is not held by the current Windows user."""

    if sys.platform != "win32" or not path.is_file():
        raise TradeCompletionRejected("OPERATIONAL_AUTHORITY_CUSTODY_REJECTED")
    completed = subprocess.run(
        ["icacls", str(path)],
        check=False,
        capture_output=True,
        text=True,
        timeout=10,
    )
    if completed.returncode != 0:
        raise TradeCompletionRejected("OPERATIONAL_AUTHORITY_CUSTODY_REJECTED")
    listing = completed.stdout
    for principal in _BROAD_WRITE_PRINCIPALS:
        for line in listing.splitlines():
            if principal in line and any(marker in line for marker in _WRITE_MARKERS):
                raise TradeCompletionRejected("OPERATIONAL_AUTHORITY_CUSTODY_REJECTED")
    whoami = subprocess.run(
        ["whoami"],
        check=False,
        capture_output=True,
        text=True,
        timeout=10,
    )
    account = whoami.stdout.strip()
    short = account.split("\\")[-1] if account else ""
    if whoami.returncode != 0 or short == "" or short.casefold() not in listing.casefold():
        raise TradeCompletionRejected("OPERATIONAL_AUTHORITY_CUSTODY_REJECTED")


def _operator_public_identity() -> tuple[int, int]:
    """Return the Operator-approved public identity. Callers cannot supply a key."""

    if PRODUCTION_PUBLIC_MODULUS is None:
        raise TradeCompletionRejected("OPERATIONAL_AUTHORITY_UNVERIFIED")
    return PRODUCTION_PUBLIC_MODULUS, PRODUCTION_PUBLIC_EXPONENT


def _require_operator_signature(document: dict[str, object]) -> None:
    signature_hex = document.get("signature")
    if type(signature_hex) is not str or signature_hex == "":
        raise TradeCompletionRejected("OPERATIONAL_AUTHORITY_UNSIGNED")
    try:
        signature = bytes.fromhex(signature_hex)
    except ValueError:
        raise TradeCompletionRejected("OPERATIONAL_AUTHORITY_SIGNATURE_INVALID") from None
    modulus, exponent = _operator_public_identity()
    payload = canonical_operational_payload(document)
    if not verify_pkcs1_sha256(payload, signature, modulus, exponent):
        raise TradeCompletionRejected("OPERATIONAL_AUTHORITY_SIGNATURE_INVALID")


def load_operational_authority(
    path: Path,
    *,
    source: SourceIdentity,
    now: int,
    campaign_id: str,
) -> TrustedOperationalAuthority:
    """Load one ignored local authority file. Unsigned JSON cannot mint proof."""

    if not path.is_file():
        raise TradeCompletionRejected("OPERATIONAL_AUTHORITY_ABSENT")
    require_operational_file_custody(path)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        raise TradeCompletionRejected("OPERATIONAL_AUTHORITY_INVALID") from None
    fields = _validate_operational_document(
        payload,
        source=source,
        now=now,
        campaign_id=campaign_id,
    )
    expires_at = fields["expires_at"]
    if type(expires_at) is not int:
        raise TradeCompletionRejected("OPERATIONAL_AUTHORITY_INVALID")
    authority = TrustedOperationalAuthority(
        capability=str(fields["capability"]),
        authorized_commit=str(fields["authorized_commit"]),
        authorized_tree=str(fields["authorized_tree"]),
        campaign_id=str(fields["campaign_id"]),
        expires_at=expires_at,
        revoked=False,
        custody_target=str(fields["custody_target"]),
        oauth_enrollment_authorized=True,
        custody_authorized=True,
        proof=_TRUSTED,
    )
    issued = TrustedOperationalAuthority(
        capability=authority.capability,
        authorized_commit=authority.authorized_commit,
        authorized_tree=authority.authorized_tree,
        campaign_id=authority.campaign_id,
        expires_at=authority.expires_at,
        revoked=authority.revoked,
        custody_target=authority.custody_target,
        oauth_enrollment_authorized=authority.oauth_enrollment_authorized,
        custody_authorized=authority.custody_authorized,
        seal=_authority_seal(authority),
        proof=_TRUSTED,
    )
    _ISSUED.add(id(issued))
    return issued


def inspect_operational_authority(
    path: Path,
    *,
    source: SourceIdentity,
    now: int,
    campaign_id: str,
) -> str:
    """Return EFFECTIVE or the fail-closed gate code. Never opens custody or Gmail."""

    try:
        load_operational_authority(path, source=source, now=now, campaign_id=campaign_id)
    except TradeCompletionRejected as error:
        return error.code
    return "EFFECTIVE"


def authenticate_operational_document(document: object) -> TrustedOperationalAuthority:
    """Reject caller-supplied documents. Proof comes only from an authority file."""

    del document
    raise TradeCompletionRejected("OPERATIONAL_AUTHORITY_ABSENT")


def _validate_operational_document(
    document: object,
    *,
    source: SourceIdentity,
    now: int,
    campaign_id: str,
) -> dict[str, object]:
    if type(document) is not dict:
        raise TradeCompletionRejected("OPERATIONAL_AUTHORITY_INVALID")
    if set(document) != _OPERATIONAL_KEYS:
        raise TradeCompletionRejected("OPERATIONAL_AUTHORITY_INVALID")
    if document["capability"] != OPERATIONAL_CAPABILITY:
        raise TradeCompletionRejected("OPERATIONAL_AUTHORITY_INVALID")
    if document["decision"] != OPERATIONAL_DECISION:
        raise TradeCompletionRejected("OPERATIONAL_AUTHORITY_INVALID")
    observed_sid = current_windows_sid()
    if document["windows_sid"] != observed_sid:
        raise TradeCompletionRejected("OPERATIONAL_AUTHORITY_IDENTITY_MISMATCH")
    _require_operator_signature(document)
    if document["revoked"] is True:
        raise TradeCompletionRejected("OPERATIONAL_AUTHORITY_REVOKED")
    if document["revoked"] is not False:
        raise TradeCompletionRejected("OPERATIONAL_AUTHORITY_INVALID")
    expires_at = document["expires_at"]
    if type(expires_at) is not int or now >= expires_at:
        raise TradeCompletionRejected("OPERATIONAL_AUTHORITY_EXPIRED")
    if document["authorized_commit"] != source.commit:
        raise TradeCompletionRejected("SOURCE_IDENTITY_MISMATCH")
    if document["authorized_tree"] != source.tree:
        raise TradeCompletionRejected("SOURCE_IDENTITY_MISMATCH")
    if document["campaign_id"] != campaign_id:
        raise TradeCompletionRejected("STALE_CAMPAIGN")
    if document["custody_target"] != LANE3A_CUSTODY_TARGET:
        raise TradeCompletionRejected("CREDENTIAL_TARGET_REJECTED")
    if document["oauth_enrollment_authorized"] is not True:
        raise TradeCompletionRejected("OPERATIONAL_AUTHORITY_INVALID")
    if document["custody_authorized"] is not True:
        raise TradeCompletionRejected("OPERATIONAL_AUTHORITY_INVALID")
    return {
        "capability": OPERATIONAL_CAPABILITY,
        "authorized_commit": source.commit,
        "authorized_tree": source.tree,
        "campaign_id": campaign_id,
        "expires_at": expires_at,
        "revoked": False,
        "custody_target": LANE3A_CUSTODY_TARGET,
        "oauth_enrollment_authorized": True,
        "custody_authorized": True,
    }
