"""Source-bound Lane 3A operational authority. Design acceptance is not enough."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass, field
from pathlib import Path

from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.gmail_grant import LANE3A_CUSTODY_TARGET, SourceIdentity

OPERATIONAL_CAPABILITY = "LANE3A_OPERATIONAL_COMMISSIONING"
_OPERATIONAL_KEYS = frozenset(
    {
        "authorized_commit",
        "authorized_tree",
        "campaign_id",
        "capability",
        "custody_authorized",
        "custody_target",
        "expires_at",
        "oauth_enrollment_authorized",
        "revoked",
    }
)


class _Trusted:
    """Private proof that a local operational-authority file authenticated."""


_TRUSTED = _Trusted()
_PROCESS_KEY = secrets.token_bytes(32)
_ISSUED: set[int] = set()


@dataclass(frozen=True)
class TrustedOperationalAuthority:
    """Operational proof held only after local file authentication."""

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


def load_operational_authority(
    path: Path,
    *,
    source: SourceIdentity,
    now: int,
    campaign_id: str,
) -> TrustedOperationalAuthority:
    """Load one ignored local authority file. Caller dictionaries cannot mint proof."""

    if not path.is_file():
        raise TradeCompletionRejected("OPERATIONAL_AUTHORITY_ABSENT")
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
