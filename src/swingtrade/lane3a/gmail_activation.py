"""Commissioning activation. Defaults deny Gmail network operations."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass, field
from pathlib import Path

from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.gate import TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED
from swingtrade.lane3a.gmail_authority import TrustedLane3AGrant, load_grant_file
from swingtrade.lane3a.gmail_custody import Lane3ACredentialAdapter
from swingtrade.lane3a.gmail_grant import (
    INTAKE_GET_BUDGET,
    INTAKE_LIST_BUDGET,
    READONLY_SCOPE,
    SEND_BUDGET,
    SEND_SCOPE,
    SourceIdentity,
)
from swingtrade.lane3a.gmail_oauth import LANE3A_SCOPES

_PROCESS_KEY = secrets.token_bytes(32)
_ISSUED: set[int] = set()


class _Activated:
    """Private proof that commissioning activation authenticated."""


_ACTIVATED = _Activated()


@dataclass(frozen=True)
class CommissioningActivation:
    source_commit: str
    source_tree: str
    campaign_id: str
    send_grant: TrustedLane3AGrant
    reply_grant: TrustedLane3AGrant
    seal: str = field(default="", repr=False, compare=False)
    proof: object = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.proof is not _ACTIVATED:
            raise TradeCompletionRejected("COMMISSIONING_UNAUTHORIZED")


def _seal(activation: CommissioningActivation) -> str:
    raw = (
        f"{activation.source_commit}|{activation.source_tree}|{activation.campaign_id}|"
        f"{activation.send_grant.mailbox_hash}|{activation.reply_grant.selector}"
    ).encode()
    return hmac.new(_PROCESS_KEY, raw, hashlib.sha256).hexdigest()


def commissioning_active(activation: object) -> bool:
    if type(activation) is not CommissioningActivation or activation.proof is not _ACTIVATED:
        return False
    if id(activation) not in _ISSUED:
        return False
    return hmac.compare_digest(activation.seal, _seal(activation))


def activate_commissioning(
    *,
    source: SourceIdentity,
    now: int,
    campaign_id: str,
    grant_path: Path,
    custody: Lane3ACredentialAdapter,
    granted_scopes: tuple[str, ...],
    mailbox_hash: str,
    paper_only: bool,
    broker_authorized: bool,
) -> CommissioningActivation:
    """Issue one activation. A grant file alone does not enable the network."""

    if TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED is True:
        raise TradeCompletionRejected("FEATURE_GATE_CONSTANT_MUTATION_DENIED")
    if paper_only is not True or broker_authorized is not False:
        raise TradeCompletionRejected("BROKER_AUTHORIZATION_DENIED")
    if set(granted_scopes) != set(LANE3A_SCOPES):
        raise TradeCompletionRejected("OAUTH_SCOPE_REJECTED")
    send_grant = load_grant_file(
        grant_path,
        source=source,
        now=now,
        campaign_id=campaign_id,
        capability="GMAIL_SEND",
        required_scope=SEND_SCOPE,
    )
    reply_grant = load_grant_file(
        grant_path,
        source=source,
        now=now,
        campaign_id=campaign_id,
        capability="GMAIL_REPLY_INTAKE",
        required_scope=READONLY_SCOPE,
    )
    if send_grant.budget_limit != SEND_BUDGET:
        raise TradeCompletionRejected("BUDGET_EXHAUSTED")
    if reply_grant.budget_limit != INTAKE_LIST_BUDGET:
        raise TradeCompletionRejected("BUDGET_EXHAUSTED")
    if INTAKE_GET_BUDGET != 5:
        raise TradeCompletionRejected("BUDGET_EXHAUSTED")
    if send_grant.mailbox_hash != mailbox_hash or reply_grant.mailbox_hash != mailbox_hash:
        raise TradeCompletionRejected("WRONG_ACCOUNT")
    if not custody.present():
        raise TradeCompletionRejected("CREDENTIAL_STORE_FAILURE")
    draft = CommissioningActivation(
        source_commit=source.commit,
        source_tree=source.tree,
        campaign_id=campaign_id,
        send_grant=send_grant,
        reply_grant=reply_grant,
        proof=_ACTIVATED,
    )
    issued = CommissioningActivation(
        source_commit=draft.source_commit,
        source_tree=draft.source_tree,
        campaign_id=draft.campaign_id,
        send_grant=draft.send_grant,
        reply_grant=draft.reply_grant,
        seal=_seal(draft),
        proof=_ACTIVATED,
    )
    _ISSUED.add(id(issued))
    return issued


def require_activation(
    activation: object,
    *,
    source: SourceIdentity,
    campaign_id: str,
) -> CommissioningActivation:
    if not isinstance(activation, CommissioningActivation) or not commissioning_active(activation):
        raise TradeCompletionRejected("COMMISSIONING_UNAUTHORIZED")
    if activation.source_commit != source.commit or activation.source_tree != source.tree:
        raise TradeCompletionRejected("SOURCE_IDENTITY_MISMATCH")
    if activation.campaign_id != campaign_id:
        raise TradeCompletionRejected("STALE_CAMPAIGN")
    return activation
