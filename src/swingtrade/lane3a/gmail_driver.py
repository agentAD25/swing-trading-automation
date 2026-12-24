"""Attended Lane 3A commissioning driver. Defaults deny provider operations."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from swingtrade.lane3a.composer import ApprovalEmail
from swingtrade.lane3a.config import load_mail_roles
from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.gate import TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED
from swingtrade.lane3a.gmail_activation import activate_commissioning
from swingtrade.lane3a.gmail_authority import mailbox_hash
from swingtrade.lane3a.gmail_budget import FileReplyBudget
from swingtrade.lane3a.gmail_commission import commissioning_preflight
from swingtrade.lane3a.gmail_custody import Lane3ACredentialAdapter
from swingtrade.lane3a.gmail_grant import (
    DISCOVERY_QUERY,
    INTAKE_GET_BUDGET,
    INTAKE_LIST_BUDGET,
    LANE3A_CUSTODY_TARGET,
    READONLY_SCOPE,
    SEND_BUDGET,
    SEND_SCOPE,
    CapabilityGrant,
    SourceIdentity,
)
from swingtrade.lane3a.gmail_https import HttpsTransport, RestrictedGmailHttps, default_live_opener
from swingtrade.lane3a.gmail_intake import GmailReplyIntake
from swingtrade.lane3a.gmail_ledger import FileSendLedger
from swingtrade.lane3a.gmail_live import LiveGmailPort, TokenProvider
from swingtrade.lane3a.gmail_native import open_windows_native_port
from swingtrade.lane3a.gmail_oauth import LANE3A_SCOPES
from swingtrade.lane3a.gmail_send import GmailSendAdapter
from swingtrade.lane3a.gmail_tokens import Lane3ATokenProvider
from swingtrade.lane3a.types import SendOutcome

ROOT = Path(__file__).resolve().parents[3]
_ADR = ROOT / "docs" / "adr" / "0019-lane3a-offline-windows-credential-custody.md"
_GRANT = ROOT / ".lane3a-grant.json"
_PRODUCTION = Path(r"D:\swing-trading-automation")
_PRODUCTION_HEAD = "70e20d191d0f0abe9a5ad12562fafc2aaee2b63a"
_BUDGET = ROOT / ".lane3a-reply-budget.json"
_LEDGER = ROOT / ".lane3a-send-attempts.json"
_EVIDENCE = ROOT / ".lane3a-acceptance.json"
CAMPAIGN = "LANE3A_COMMISSIONING"


def _git(*args: str) -> str:
    completed = subprocess.run(
        ["git", *args],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout.strip()


def current_source() -> SourceIdentity:
    return SourceIdentity(_git("rev-parse", "HEAD"), _git("rev-parse", "HEAD^{tree}"))


def adr0019_accepted() -> bool:
    text = _ADR.read_text(encoding="utf-8")
    return "- Status: Accepted" in text and "- Status: Proposed" not in text


def inspect_commissioning_gates(
    *,
    expected_commit: str | None = None,
    expected_tree: str | None = None,
) -> dict[str, object]:
    """Return sanitized gate state. This function never opens Gmail or custody."""

    source = current_source()
    recipient, reply_to, sender = load_mail_roles()
    production_head = subprocess.run(
        ["git", "-C", str(_PRODUCTION), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    report = commissioning_preflight(source)
    report.update(
        {
            "expected_commit": expected_commit or source.commit,
            "expected_tree": expected_tree or source.tree,
            "source_match": (expected_commit in {None, source.commit})
            and (expected_tree in {None, source.tree}),
            "production_head": production_head,
            "production_unchanged": production_head == _PRODUCTION_HEAD,
            "adr0019_accepted": adr0019_accepted(),
            "feature_gate": TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED,
            "custody_target": LANE3A_CUSTODY_TARGET,
            "required_scopes": list(LANE3A_SCOPES),
            "send_budget": SEND_BUDGET,
            "list_budget": INTAKE_LIST_BUDGET,
            "get_budget": INTAKE_GET_BUDGET,
            "discovery_query": DISCOVERY_QUERY,
            "recipient_configured": recipient != "" and not recipient.endswith("@example.invalid"),
            "reply_configured": reply_to != "" and not reply_to.endswith("@example.invalid"),
            "sender_confirmed": sender != "",
            "grant_file_present": _GRANT.is_file(),
            "oauth_consent_executed": False,
            "credential_enrolled": False,
            "gmail_network_calls": 0,
            "broker_submissions": 0,
            "live_denied": True,
            "acceptance_only": True,
            "executable_trade": False,
        }
    )
    if sender != "":
        report["sender_hash"] = mailbox_hash(sender)
    report["blocking_gate"] = _blocking_gate(report)
    report["driver_status"] = "FAIL_CLOSED"
    return report


def _blocking_gate(report: dict[str, object]) -> str:
    if report["source_match"] is not True:
        return "SOURCE_IDENTITY_MISMATCH"
    if report["production_unchanged"] is not True:
        return "PRODUCTION_CHECKOUT_CHANGED"
    if report["adr0019_accepted"] is not True:
        return "ADR0019_PROPOSED"
    if report["sender_confirmed"] is not True:
        return "SENDER_UNCONFIRMED"
    if report["grant_file_present"] is not True:
        return "GRANT_ABSENT"
    if TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED is True:
        return "FEATURE_GATE_CONSTANT_MUTATION_DENIED"
    return "OPERATIONAL_AUTHORIZATION_PENDING"


def run_attended_commissioning(
    *,
    expected_commit: str,
    expected_tree: str,
    custody: Lane3ACredentialAdapter | None = None,
    https: HttpsTransport | None = None,
    tokens: TokenProvider | None = None,
    email: ApprovalEmail | None = None,
    now: int | None = None,
    allow_synthetic: bool = False,
) -> dict[str, object]:
    """Run the real send/intake chain after gates pass. Defaults stay closed."""

    report = inspect_commissioning_gates(
        expected_commit=expected_commit,
        expected_tree=expected_tree,
    )
    pending = report["blocking_gate"] != "OPERATIONAL_AUTHORIZATION_PENDING"
    if allow_synthetic is not True and pending:
        return report
    if allow_synthetic is not True:
        report["blocking_gate"] = "OPERATIONAL_AUTHORIZATION_PENDING"
        return report
    if custody is None or https is None or tokens is None or email is None or now is None:
        raise TradeCompletionRejected("SYNTHETIC_BOUNDARY_REQUIRED")
    return execute_acceptance_chain(
        report=report,
        custody=custody,
        https=https,
        tokens=tokens,
        email=email,
        now=now,
        allow_synthetic=True,
        budget_path=_BUDGET,
        ledger_path=_LEDGER,
        grant_path=_GRANT,
    )


def execute_acceptance_chain(
    *,
    report: dict[str, object],
    custody: Lane3ACredentialAdapter,
    https: HttpsTransport,
    tokens: TokenProvider,
    email: ApprovalEmail,
    now: int,
    allow_synthetic: bool,
    budget_path: Path,
    ledger_path: Path,
    grant_path: Path,
    campaign_id: str = CAMPAIGN,
) -> dict[str, object]:
    """Acceptance-only email path. It cannot create an executable broker instruction."""

    source = current_source()
    recipient, _reply_to, sender = load_mail_roles()
    if allow_synthetic:
        sender = email.recipient if sender == "" else sender
        recipient = email.recipient
    if sender == "":
        raise TradeCompletionRejected("SENDER_UNCONFIRMED")
    activation = activate_commissioning(
        source=source,
        now=now,
        campaign_id=campaign_id,
        grant_path=grant_path,
        custody=custody,
        granted_scopes=LANE3A_SCOPES,
        mailbox_hash=mailbox_hash(sender),
        paper_only=True,
        broker_authorized=False,
    )
    live = LiveGmailPort(
        https=https,
        tokens=tokens,
        send_grant=activation.send_grant,
        reply_grant=activation.reply_grant,
        source=source,
        campaign_id=campaign_id,
        now=now,
        expected_recipient=recipient,
        activation=activation,
        reply_budget=FileReplyBudget(budget_path),
    )
    send_grant = CapabilityGrant(
        capability="GMAIL_SEND",
        scope=SEND_SCOPE,
        selector="",
        custody_target=LANE3A_CUSTODY_TARGET,
        authorized_commit=source.commit,
        authorized_tree=source.tree,
        campaign_id=campaign_id,
        expires_at=now + 3600,
        revoked=False,
        budget_limit=SEND_BUDGET,
    )
    adapter = GmailSendAdapter(
        port=live,
        grant=send_grant,
        source=source,
        sender=sender,
        campaign_id=campaign_id,
        now=now,
        allow_synthetic=allow_synthetic,
        ledger=FileSendLedger(ledger_path),
        activation=activation,
    )
    result = adapter.send(email)
    report["send_outcome"] = result.outcome.value
    report["send_reason"] = result.reason
    report["gmail_network_calls"] = live.network_calls
    if result.outcome is SendOutcome.UNKNOWN:
        report["driver_status"] = "SEND_UNKNOWN_REQUIRES_RECONCILIATION"
        report["broker_submissions"] = 0
        report["executable_trade"] = False
        return report
    if result.outcome is not SendOutcome.SENT:
        report["driver_status"] = "SEND_NOT_ACCEPTED"
        report["broker_submissions"] = 0
        return report
    reply_grant = CapabilityGrant(
        capability="GMAIL_REPLY_INTAKE",
        scope=READONLY_SCOPE,
        selector=DISCOVERY_QUERY,
        custody_target=LANE3A_CUSTODY_TARGET,
        authorized_commit=source.commit,
        authorized_tree=source.tree,
        campaign_id=campaign_id,
        expires_at=now + 3600,
        revoked=False,
        budget_limit=INTAKE_LIST_BUDGET,
    )
    intake = GmailReplyIntake(
        port=live,
        grant=reply_grant,
        source=source,
        campaign_id=campaign_id,
        authorized_senders=frozenset({sender, recipient}),
        now=now,
        activation=activation,
    )
    replies = intake.fetch(email.outgoing_message_id, email.request_id)
    report["reply_count"] = len(replies)
    report["driver_status"] = "ACCEPTANCE_EMAIL_ONLY"
    report["broker_submissions"] = 0
    report["executable_trade"] = False
    report["economic_approval_recorded"] = False
    _write_evidence(report)
    del live
    return report


def open_live_boundaries() -> tuple[Lane3ACredentialAdapter, RestrictedGmailHttps]:
    """Open native custody and Gmail HTTPS. Call only after authority is effective."""

    source = current_source()
    _recipient, _reply_to, sender = load_mail_roles()
    custody = Lane3ACredentialAdapter(open_windows_native_port(operational_authorized=True))
    activation = activate_commissioning(
        source=source,
        now=_now(),
        campaign_id=CAMPAIGN,
        grant_path=_GRANT,
        custody=custody,
        granted_scopes=LANE3A_SCOPES,
        mailbox_hash=mailbox_hash(sender),
        paper_only=True,
        broker_authorized=False,
    )
    https = RestrictedGmailHttps(default_live_opener(activation))
    Lane3ATokenProvider(
        custody=custody,
        https=https,
        activation=activation,
        source=source,
        campaign_id=CAMPAIGN,
        client_id=_client_id(),
        client_secret=_client_secret(),
    )
    return custody, https


def refuse_broker_submission() -> None:
    raise TradeCompletionRejected("BROKER_AUTHORIZATION_DENIED")


def _write_evidence(report: dict[str, object]) -> None:
    payload = {
        "broker_submissions": 0,
        "driver_status": report.get("driver_status"),
        "executable_trade": False,
        "reply_count": report.get("reply_count", 0),
        "send_outcome": report.get("send_outcome"),
    }
    _EVIDENCE.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")


def _now() -> int:
    import time

    return int(time.time())


def _client_id() -> str:
    path = ROOT / ".lane3a-oauth-client.json"
    if not path.is_file():
        raise TradeCompletionRejected("GMAIL_OAUTH_TOKEN_REJECTED")
    payload = json.loads(path.read_text(encoding="utf-8"))
    if type(payload) is not dict or type(payload.get("client_id")) is not str:
        raise TradeCompletionRejected("GMAIL_OAUTH_TOKEN_REJECTED")
    client_id = str(payload["client_id"]).strip()
    if client_id == "":
        raise TradeCompletionRejected("GMAIL_OAUTH_TOKEN_REJECTED")
    return client_id


def _client_secret() -> str | None:
    path = ROOT / ".lane3a-oauth-client.json"
    if not path.is_file():
        return None
    payload = json.loads(path.read_text(encoding="utf-8"))
    if type(payload) is not dict:
        return None
    secret = payload.get("client_secret")
    if secret in {None, ""}:
        return None
    if type(secret) is not str:
        raise TradeCompletionRejected("GMAIL_OAUTH_TOKEN_REJECTED")
    return secret
