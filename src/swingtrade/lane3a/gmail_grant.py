"""Separately gated Gmail send and reply-intake grants. Defaults deny."""

from __future__ import annotations

from dataclasses import dataclass

from swingtrade.gmail_credential.identity import CANONICAL_TARGET
from swingtrade.lane3a.errors import TradeCompletionRejected

READONLY_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send"
STATSEDGE_SELECTOR = "label:StatsEdgeSignals"
REPLY_SELECTOR = "label:Lane3AApprovalReplies"
SEND_BUDGET = 1
INTAKE_GET_BUDGET = 5
INTAKE_LIST_BUDGET = 2


@dataclass(frozen=True)
class CapabilityGrant:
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


@dataclass(frozen=True)
class SourceIdentity:
    commit: str
    tree: str


def require_grant(
    grant: CapabilityGrant | None,
    *,
    capability: str,
    required_scope: str,
    source: SourceIdentity,
    now: int,
    campaign_id: str,
    selector: str | None = None,
) -> CapabilityGrant:
    """Accept one exact grant. Missing, stale, or mismatched grants fail closed."""

    if grant is None:
        raise TradeCompletionRejected(f"{capability}_UNAUTHORIZED")
    if grant.revoked:
        raise TradeCompletionRejected("GRANT_REVOKED")
    if now >= grant.expires_at:
        raise TradeCompletionRejected("GRANT_EXPIRED")
    if grant.capability != capability:
        raise TradeCompletionRejected(f"{capability}_UNAUTHORIZED")
    if grant.scope != required_scope:
        raise TradeCompletionRejected("OAUTH_SCOPE_REJECTED")
    if grant.custody_target != CANONICAL_TARGET:
        raise TradeCompletionRejected("CREDENTIAL_TARGET_REJECTED")
    if grant.authorized_commit != source.commit or grant.authorized_tree != source.tree:
        raise TradeCompletionRejected("SOURCE_IDENTITY_MISMATCH")
    if grant.campaign_id != campaign_id:
        raise TradeCompletionRejected("STALE_CAMPAIGN")
    if selector is not None and grant.selector != selector:
        raise TradeCompletionRejected("SELECTOR_REJECTED")
    if grant.selector == STATSEDGE_SELECTOR:
        raise TradeCompletionRejected("STATSEDGE_SELECTOR_REUSE_DENIED")
    if grant.budget_limit < 1:
        raise TradeCompletionRejected("BUDGET_EXHAUSTED")
    return grant
