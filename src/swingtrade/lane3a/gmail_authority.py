"""Trusted Lane 3A Gmail grants. A caller object cannot enable the network."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass, field
from pathlib import Path

from swingtrade.gmail_credential.identity import CANONICAL_TARGET
from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.gmail_grant import (
    ALLOWED_REPLY_SELECTORS,
    FORBIDDEN_SCOPES,
    LANE3A_CUSTODY_TARGET,
    STATSEDGE_SELECTOR,
    SourceIdentity,
)

_GRANT_KEYS = frozenset(
    {
        "authorized_commit",
        "authorized_tree",
        "budget_limit",
        "campaign_id",
        "capability",
        "custody_target",
        "expires_at",
        "granted_scopes",
        "mailbox_hash",
        "recipient_hash",
        "revoked",
        "same_mailbox",
        "scope",
        "selector",
    }
)


class _Trusted:
    """Private proof that a local grant file authenticated."""


_TRUSTED = _Trusted()
_PROCESS_KEY = secrets.token_bytes(32)
_ISSUED: set[int] = set()


def mailbox_hash(mailbox: str) -> str:
    if type(mailbox) is not str or mailbox.strip() == "":
        raise TradeCompletionRejected("MAILBOX_IDENTITY_REJECTED")
    return hashlib.sha256(mailbox.strip().lower().encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class TrustedLane3AGrant:
    """Grant proof held only after local authentication. Callers cannot mint it."""

    capability: str
    scope: str
    selector: str
    custody_target: str
    authorized_commit: str
    authorized_tree: str
    campaign_id: str
    expires_at: int
    revoked: bool
    budget_limit: int
    mailbox_hash: str
    recipient_hash: str
    granted_scopes: tuple[str, ...]
    same_mailbox: bool
    seal: str = field(default="", repr=False, compare=False)
    proof: object = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.proof is not _TRUSTED:
            raise TradeCompletionRejected("GRANT_UNVERIFIED")


def _grant_seal(grant: TrustedLane3AGrant) -> str:
    payload = {
        "authorized_commit": grant.authorized_commit,
        "authorized_tree": grant.authorized_tree,
        "budget_limit": grant.budget_limit,
        "campaign_id": grant.campaign_id,
        "capability": grant.capability,
        "custody_target": grant.custody_target,
        "expires_at": grant.expires_at,
        "granted_scopes": list(grant.granted_scopes),
        "mailbox_hash": grant.mailbox_hash,
        "recipient_hash": grant.recipient_hash,
        "revoked": grant.revoked,
        "same_mailbox": grant.same_mailbox,
        "scope": grant.scope,
        "selector": grant.selector,
    }
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return hmac.new(_PROCESS_KEY, raw, hashlib.sha256).hexdigest()


def network_allowed(grant: object) -> bool:
    """A test boolean or caller-supplied grant object does not enable the network."""

    if type(grant) is not TrustedLane3AGrant or grant.proof is not _TRUSTED:
        return False
    if id(grant) not in _ISSUED:
        return False
    return hmac.compare_digest(grant.seal, _grant_seal(grant))


def load_grant_file(
    path: Path,
    *,
    source: SourceIdentity,
    now: int,
    campaign_id: str,
    capability: str,
    required_scope: str,
) -> TrustedLane3AGrant:
    """Load one ignored local grant file. Caller dictionaries cannot mint proof."""

    if not path.is_file():
        raise TradeCompletionRejected(f"{capability}_UNAUTHORIZED")
    payload = json.loads(path.read_text(encoding="utf-8"))
    if type(payload) is not dict:
        raise TradeCompletionRejected("GRANT_DOCUMENT_REJECTED")
    grants = payload.get("grants")
    if type(grants) is not dict or capability not in grants:
        raise TradeCompletionRejected(f"{capability}_UNAUTHORIZED")
    fields = _validate_grant_document(
        grants[capability],
        source=source,
        now=now,
        campaign_id=campaign_id,
        capability=capability,
        required_scope=required_scope,
    )
    scopes = fields["granted_scopes"]
    if type(scopes) is not tuple:
        raise TradeCompletionRejected("OAUTH_SCOPE_REJECTED")
    expires_at = fields["expires_at"]
    budget_limit = fields["budget_limit"]
    if type(expires_at) is not int or type(budget_limit) is not int:
        raise TradeCompletionRejected("GRANT_DOCUMENT_REJECTED")
    grant = TrustedLane3AGrant(
        capability=str(fields["capability"]),
        scope=str(fields["scope"]),
        selector=str(fields["selector"]),
        custody_target=str(fields["custody_target"]),
        authorized_commit=str(fields["authorized_commit"]),
        authorized_tree=str(fields["authorized_tree"]),
        campaign_id=str(fields["campaign_id"]),
        expires_at=expires_at,
        revoked=False,
        budget_limit=budget_limit,
        mailbox_hash=str(fields["mailbox_hash"]),
        recipient_hash=str(fields["recipient_hash"]),
        granted_scopes=scopes,
        same_mailbox=bool(fields["same_mailbox"]),
        proof=_TRUSTED,
    )
    issued = TrustedLane3AGrant(
        capability=grant.capability,
        scope=grant.scope,
        selector=grant.selector,
        custody_target=grant.custody_target,
        authorized_commit=grant.authorized_commit,
        authorized_tree=grant.authorized_tree,
        campaign_id=grant.campaign_id,
        expires_at=grant.expires_at,
        revoked=grant.revoked,
        budget_limit=grant.budget_limit,
        mailbox_hash=grant.mailbox_hash,
        recipient_hash=grant.recipient_hash,
        granted_scopes=grant.granted_scopes,
        same_mailbox=grant.same_mailbox,
        seal=_grant_seal(grant),
        proof=_TRUSTED,
    )
    _ISSUED.add(id(issued))
    return issued


def authenticate_grant_document(
    document: object,
    *,
    source: SourceIdentity,
    now: int,
    campaign_id: str,
    capability: str,
    required_scope: str,
) -> TrustedLane3AGrant:
    """Reject caller-supplied documents. Network proof comes only from a grant file."""

    del document, source, now, campaign_id, required_scope
    raise TradeCompletionRejected(f"{capability}_UNAUTHORIZED")


def _validate_grant_document(
    document: object,
    *,
    source: SourceIdentity,
    now: int,
    campaign_id: str,
    capability: str,
    required_scope: str,
) -> dict[str, object]:
    """Validate grant fields only. This helper cannot mint network proof."""

    if type(document) is not dict:
        raise TradeCompletionRejected(f"{capability}_UNAUTHORIZED")
    if set(document) != _GRANT_KEYS:
        raise TradeCompletionRejected("GRANT_DOCUMENT_REJECTED")
    granted = document["granted_scopes"]
    if type(granted) is not list or any(type(item) is not str for item in granted):
        raise TradeCompletionRejected("OAUTH_SCOPE_REJECTED")
    scopes = tuple(granted)
    if any(scope in FORBIDDEN_SCOPES for scope in scopes):
        raise TradeCompletionRejected("OAUTH_SCOPE_REJECTED")
    if required_scope not in scopes:
        raise TradeCompletionRejected("OAUTH_SCOPE_REJECTED")
    if document["capability"] != capability:
        raise TradeCompletionRejected(f"{capability}_UNAUTHORIZED")
    if document["scope"] != required_scope:
        raise TradeCompletionRejected("OAUTH_SCOPE_REJECTED")
    if document["revoked"] is True:
        raise TradeCompletionRejected("GRANT_REVOKED")
    if document["revoked"] is not False:
        raise TradeCompletionRejected("GRANT_DOCUMENT_REJECTED")
    expires_at = document["expires_at"]
    if type(expires_at) is not int or now >= expires_at:
        raise TradeCompletionRejected("GRANT_EXPIRED")
    if document["authorized_commit"] != source.commit:
        raise TradeCompletionRejected("SOURCE_IDENTITY_MISMATCH")
    if document["authorized_tree"] != source.tree:
        raise TradeCompletionRejected("SOURCE_IDENTITY_MISMATCH")
    if document["campaign_id"] != campaign_id:
        raise TradeCompletionRejected("STALE_CAMPAIGN")
    if document["custody_target"] == CANONICAL_TARGET:
        raise TradeCompletionRejected("PRODUCTION_CUSTODY_REUSE_DENIED")
    if document["custody_target"] != LANE3A_CUSTODY_TARGET:
        raise TradeCompletionRejected("CREDENTIAL_TARGET_REJECTED")
    selector = document["selector"]
    if type(selector) is not str or selector == STATSEDGE_SELECTOR:
        raise TradeCompletionRejected("STATSEDGE_SELECTOR_REUSE_DENIED")
    if capability == "GMAIL_REPLY_INTAKE" and selector not in ALLOWED_REPLY_SELECTORS:
        raise TradeCompletionRejected("SELECTOR_REJECTED")
    if capability == "GMAIL_SEND" and selector != "":
        raise TradeCompletionRejected("SELECTOR_REJECTED")
    budget = document["budget_limit"]
    if type(budget) is not int or budget < 1:
        raise TradeCompletionRejected("BUDGET_EXHAUSTED")
    mailbox = document["mailbox_hash"]
    recipient = document["recipient_hash"]
    if type(mailbox) is not str or len(mailbox) != 64:
        raise TradeCompletionRejected("MAILBOX_IDENTITY_REJECTED")
    if type(recipient) is not str or len(recipient) != 64:
        raise TradeCompletionRejected("RECIPIENT_UNCONFIGURED")
    if document["same_mailbox"] is not True and document["same_mailbox"] is not False:
        raise TradeCompletionRejected("GRANT_DOCUMENT_REJECTED")
    return {
        "capability": capability,
        "scope": required_scope,
        "selector": selector,
        "custody_target": LANE3A_CUSTODY_TARGET,
        "authorized_commit": source.commit,
        "authorized_tree": source.tree,
        "campaign_id": campaign_id,
        "expires_at": expires_at,
        "revoked": False,
        "budget_limit": budget,
        "mailbox_hash": mailbox,
        "recipient_hash": recipient,
        "granted_scopes": scopes,
        "same_mailbox": bool(document["same_mailbox"]),
    }


def require_trusted(
    grant: object,
    *,
    capability: str,
    required_scope: str,
    source: SourceIdentity,
    now: int,
    campaign_id: str,
) -> TrustedLane3AGrant:
    if not isinstance(grant, TrustedLane3AGrant) or not network_allowed(grant):
        raise TradeCompletionRejected(f"{capability}_UNAUTHORIZED")
    trusted = grant
    if trusted.revoked:
        raise TradeCompletionRejected("GRANT_REVOKED")
    if now >= trusted.expires_at:
        raise TradeCompletionRejected("GRANT_EXPIRED")
    if trusted.capability != capability or trusted.scope != required_scope:
        raise TradeCompletionRejected("OAUTH_SCOPE_REJECTED")
    if trusted.authorized_commit != source.commit or trusted.authorized_tree != source.tree:
        raise TradeCompletionRejected("SOURCE_IDENTITY_MISMATCH")
    if trusted.campaign_id != campaign_id:
        raise TradeCompletionRejected("STALE_CAMPAIGN")
    if required_scope not in trusted.granted_scopes:
        raise TradeCompletionRejected("OAUTH_SCOPE_REJECTED")
    return trusted
