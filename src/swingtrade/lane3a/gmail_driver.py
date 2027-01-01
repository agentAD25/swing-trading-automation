"""Attended Lane 3A commissioning driver. Defaults deny provider operations."""

from __future__ import annotations

import json
import subprocess
import time
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse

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
from swingtrade.lane3a.gmail_https import (
    HttpsTransport,
    OAuthOnlyHttps,
    RestrictedGmailHttps,
    default_live_opener,
    oauth_commissioning_opener,
)
from swingtrade.lane3a.gmail_intake import GmailReplyIntake
from swingtrade.lane3a.gmail_ledger import FileReplyCheckpoint, FileSendLedger
from swingtrade.lane3a.gmail_live import LiveGmailPort, TokenProvider
from swingtrade.lane3a.gmail_mime import normalize_rfc_id
from swingtrade.lane3a.gmail_native import open_windows_native_port
from swingtrade.lane3a.gmail_oauth import (
    LANE3A_SCOPES,
    accept_lane3a_callback,
    build_lane3a_authorization_request,
    enroll_lane3a_refresh_token,
    prepare_lane3a_oauth,
    require_oauth_authorization,
)
from swingtrade.lane3a.gmail_operational import (
    inspect_operational_authority,
    load_operational_authority,
    require_operational_authority,
)
from swingtrade.lane3a.gmail_send import GmailSendAdapter
from swingtrade.lane3a.gmail_tokens import Lane3ATokenProvider
from swingtrade.lane3a.reply import parse_operator_reply
from swingtrade.lane3a.types import SendOutcome

ROOT = Path(__file__).resolve().parents[3]
_ADR = ROOT / "docs" / "adr" / "0019-lane3a-offline-windows-credential-custody.md"
_GRANT = ROOT / ".lane3a-grant.json"
_OPERATIONAL = ROOT / ".lane3a-operational.json"
_PRODUCTION = Path(r"D:\swing-trading-automation")
_PRODUCTION_HEAD = "70e20d191d0f0abe9a5ad12562fafc2aaee2b63a"
_BUDGET = ROOT / ".lane3a-reply-budget.json"
_LEDGER = ROOT / ".lane3a-send-attempts.json"
_CHECKPOINT = ROOT / ".lane3a-reply-checkpoint.json"
_EVIDENCE = ROOT / ".lane3a-acceptance.json"
_OAUTH_CLIENT = ROOT / ".lane3a-oauth-client.json"
CAMPAIGN = "LANE3A_COMMISSIONING"
_OAUTH_PORT = 8765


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
            "operational_authority_present": _OPERATIONAL.is_file(),
            "operational_authority_status": inspect_operational_authority(
                _OPERATIONAL,
                source=source,
                now=_now(),
                campaign_id=CAMPAIGN,
            ),
            "oauth_consent_executed": False,
            "credential_enrolled": False,
            "gmail_network_calls": 0,
            "broker_submissions": 0,
            "live_denied": True,
            "acceptance_only": True,
            "executable_trade": False,
            "economic_approval_recorded": False,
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
    if report["recipient_configured"] is not True or report["reply_configured"] is not True:
        return "RECIPIENT_UNCONFIGURED"
    if report["sender_confirmed"] is not True:
        return "SENDER_UNCONFIRMED"
    if TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED is True:
        return "FEATURE_GATE_CONSTANT_MUTATION_DENIED"
    authority_status = report.get("operational_authority_status")
    if authority_status != "EFFECTIVE":
        if type(authority_status) is str and authority_status != "":
            return authority_status
        return "OPERATIONAL_AUTHORITY_ABSENT"
    if report.get("grant_file_present") is not True:
        return "GRANT_ABSENT"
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
    oauth: dict[str, str] | None = None,
    allow_synthetic: bool = False,
) -> dict[str, object]:
    """Run the real send/intake chain after gates pass. Defaults stay closed."""

    report = inspect_commissioning_gates(
        expected_commit=expected_commit,
        expected_tree=expected_tree,
    )
    if report["blocking_gate"] != "OPERATIONAL_AUTHORIZATION_PENDING":
        return report
    return execute_attended_chain(
        report=report,
        custody=custody,
        https=https,
        tokens=tokens,
        email=email,
        now=now,
        oauth=oauth,
        allow_synthetic=allow_synthetic,
        budget_path=_BUDGET,
        ledger_path=_LEDGER,
        grant_path=_GRANT,
        checkpoint_path=_CHECKPOINT,
        evidence_path=_EVIDENCE,
        operational_path=_OPERATIONAL,
    )


def execute_attended_chain(
    *,
    report: dict[str, object],
    custody: Lane3ACredentialAdapter | None,
    https: HttpsTransport | None,
    tokens: TokenProvider | None,
    email: ApprovalEmail | None,
    now: int | None,
    oauth: dict[str, str] | None,
    allow_synthetic: bool,
    budget_path: Path,
    ledger_path: Path,
    grant_path: Path,
    checkpoint_path: Path,
    campaign_id: str = CAMPAIGN,
    evidence_path: Path | None = None,
    operational_path: Path | None = None,
) -> dict[str, object]:
    """Post-gate attended chain. External boundaries may be injected for tests."""

    source = current_source()
    recipient, reply_to, sender = load_mail_roles()
    observed_now = _now() if now is None else now
    authority = load_operational_authority(
        operational_path or _OPERATIONAL,
        source=source,
        now=observed_now,
        campaign_id=campaign_id,
    )
    require_operational_authority(
        authority,
        source=source,
        now=observed_now,
        campaign_id=campaign_id,
    )
    if allow_synthetic:
        if email is None:
            raise TradeCompletionRejected("SYNTHETIC_BOUNDARY_REQUIRED")
        sender = email.recipient if sender == "" else sender
        recipient = email.recipient
        reply_to = email.reply_to
    if sender == "":
        raise TradeCompletionRejected("SENDER_UNCONFIRMED")
    if recipient.endswith("@example.invalid") and not allow_synthetic:
        raise TradeCompletionRejected("RECIPIENT_UNCONFIGURED")
    live_https = https
    live_custody = custody
    live_tokens = tokens
    injected_https = https is not None
    if live_custody is None:
        live_custody = Lane3ACredentialAdapter(
            open_windows_native_port(operational_authority=authority)
        )
    if live_https is None:
        live_https = OAuthOnlyHttps(
            RestrictedGmailHttps(
                oauth_commissioning_opener(
                    adr_accepted=adr0019_accepted(),
                    operational_authority=authority,
                )
            )
        )
    if not live_custody.present():
        enroll_after_consent(
            custody=live_custody,
            https=live_https,
            sender=sender,
            oauth=oauth,
            allow_synthetic=allow_synthetic,
            operational_authority=authority,
            source=source,
            now=observed_now,
            campaign_id=campaign_id,
        )
        report["oauth_consent_executed"] = True
        report["credential_enrolled"] = True
    if not grant_path.is_file():
        raise TradeCompletionRejected("GRANT_ABSENT")
    activation = _activate(
        source,
        observed_now,
        campaign_id,
        grant_path,
        live_custody,
        sender,
    )
    if not injected_https:
        live_https = RestrictedGmailHttps(default_live_opener(activation))
    if live_tokens is None:
        live_tokens = Lane3ATokenProvider(
            custody=live_custody,
            https=live_https,
            activation=activation,
            source=source,
            campaign_id=campaign_id,
            client_id=_client_id(),
            client_secret=_client_secret(),
        )
    if email is None:
        email = _commissioning_email(recipient, reply_to)
    return execute_acceptance_chain(
        report=report,
        custody=live_custody,
        https=live_https,
        tokens=live_tokens,
        email=email,
        now=observed_now,
        allow_synthetic=allow_synthetic,
        budget_path=budget_path,
        ledger_path=ledger_path,
        grant_path=grant_path,
        checkpoint_path=checkpoint_path,
        campaign_id=campaign_id,
        evidence_path=evidence_path,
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
    checkpoint_path: Path | None = None,
    evidence_path: Path | None = None,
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
    report["provider_ack_present"] = bool(result.provider_ack_id)
    if result.reason == "IDEMPOTENT_REPLAY":
        report["driver_status"] = "DUPLICATE_SEND_REFUSED"
        report["broker_submissions"] = 0
        report["executable_trade"] = False
        _write_evidence(report, evidence_path)
        return report
    if result.outcome is SendOutcome.UNKNOWN:
        report["driver_status"] = "SEND_UNKNOWN_REQUIRES_RECONCILIATION"
        report["broker_submissions"] = 0
        report["executable_trade"] = False
        _write_evidence(report, evidence_path)
        return report
    if result.outcome is not SendOutcome.SENT:
        report["driver_status"] = "SEND_NOT_ACCEPTED"
        report["broker_submissions"] = 0
        return report
    if not result.provider_ack_id:
        report["driver_status"] = "MISSING_RECEIPT"
        report["broker_submissions"] = 0
        report["executable_trade"] = False
        _write_evidence(report, evidence_path)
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
    checkpoint_file = checkpoint_path or (ROOT / ".lane3a-reply-checkpoint.json")
    checkpoint_store = FileReplyCheckpoint(checkpoint_file)
    checkpoint = checkpoint_store.load()
    if result.provider_ack_id and checkpoint.delivered_rfc_message_id == "":
        constructed = normalize_rfc_id(f"{email.outgoing_message_id}@lane3a.invalid")
        try:
            sent = live.get_message(result.provider_ack_id)
            parsed_sent = BytesParser(policy=policy.default).parsebytes(sent.raw_rfc822)
            observed = normalize_rfc_id(str(parsed_sent.get("Message-ID", "")).strip())
            checkpoint.delivered_rfc_message_id = observed or constructed
            checkpoint.gets_used += 1
        except TradeCompletionRejected:
            checkpoint.delivered_rfc_message_id = constructed
    intake = GmailReplyIntake(
        port=live,
        grant=reply_grant,
        source=source,
        campaign_id=campaign_id,
        authorized_senders=frozenset({sender, recipient}),
        now=now,
        activation=activation,
        checkpoint=checkpoint,
        delivered_rfc_message_id=checkpoint.delivered_rfc_message_id,
    )
    replies = intake.fetch(email.outgoing_message_id, email.request_id)
    checkpoint_store.save(intake.checkpoint)
    report["reply_count"] = len(replies)
    report["gmail_network_calls"] = live.network_calls
    report["list_calls"] = live.list_calls
    report["get_calls"] = live.get_calls
    report["intake_classifications"] = dict(intake.last_classifications)
    report["delivered_rfc_matches_constructed"] = (
        checkpoint.delivered_rfc_message_id
        == normalize_rfc_id(f"{email.outgoing_message_id}@lane3a.invalid")
    )
    if len(replies) == 0:
        report["driver_status"] = _zero_reply_status(intake.last_classifications)
        report["broker_submissions"] = 0
        report["executable_trade"] = False
        report["economic_approval_recorded"] = False
        _write_evidence(report, evidence_path)
        return report
    correlated = _correlate_reply(replies[0].body, email, sender, replies[0].from_header)
    report["request_correlated"] = correlated["request_id"] == email.request_id
    report["digest_correlated"] = True
    report["revision_correlated"] = True
    report["attended_confirmation"] = True
    recorded = _record_acceptance_only(
        email.request_id,
        replies[0].message_id,
        evidence_path,
    )
    report["acceptance_recorded"] = recorded == "NEW"
    report["approval_replay"] = recorded == "REPLAY"
    report["replay_rejected"] = bool(intake.checkpoint.consumed_reply_ids) or recorded == "REPLAY"
    report["driver_status"] = "ACCEPTANCE_EMAIL_ONLY"
    report["broker_submissions"] = 0
    report["executable_trade"] = False
    report["economic_approval_recorded"] = False
    _write_evidence(report, evidence_path)
    del live
    return report


def enroll_after_consent(
    *,
    custody: Lane3ACredentialAdapter,
    https: HttpsTransport,
    sender: str,
    oauth: dict[str, str] | None,
    allow_synthetic: bool,
    operational_authority: object = None,
    source: SourceIdentity | None = None,
    now: int | None = None,
    campaign_id: str = CAMPAIGN,
) -> dict[str, object]:
    """Complete Desktop OAuth and store the refresh token at the Lane 3A target."""

    observed_source = current_source() if source is None else source
    observed_now = _now() if now is None else now
    require_operational_authority(
        operational_authority,
        source=observed_source,
        now=observed_now,
        campaign_id=campaign_id,
    )
    if oauth is None and allow_synthetic:
        raise TradeCompletionRejected("GMAIL_OAUTH_LIVE_UNAUTHORIZED")
    if oauth is None:
        oauth = run_desktop_oauth_consent()
    require_oauth_authorization(True)
    return enroll_lane3a_refresh_token(
        authorized=True,
        https=https,
        custody=custody,
        client_id=oauth.get("client_id") or _client_id(),
        code=oauth["code"],
        code_verifier=oauth["code_verifier"],
        redirect_uri=oauth["redirect_uri"],
        expected_mailbox_hash=mailbox_hash(sender),
        client_secret=_client_secret(),
    )


def run_desktop_oauth_consent() -> dict[str, str]:
    """Open the Google Desktop consent URL and wait for the loopback callback."""

    prepared = prepare_lane3a_oauth(client_id=_client_id(), port=_OAUTH_PORT)
    request = build_lane3a_authorization_request(
        client_id=_client_id(),
        redirect_uri=prepared["redirect_uri"],
        state=prepared["state"],
        code_challenge=prepared["code_challenge"],
    )
    parameters = request["parameters"]
    if type(parameters) is not dict:
        raise TradeCompletionRejected("GMAIL_OAUTH_TOKEN_REJECTED")
    authorization_url = str(prepared["endpoint"]) + "?" + urlencode(parameters)
    print("LANE3A_OAUTH_URL=" + authorization_url)
    code = _wait_for_loopback_code(prepared["state"], _OAUTH_PORT)
    return {
        "client_id": _client_id(),
        "code": code,
        "code_verifier": prepared["code_verifier"],
        "redirect_uri": prepared["redirect_uri"],
    }


def write_source_bound_grants(
    path: Path,
    *,
    source: SourceIdentity,
    sender: str,
    recipient: str,
    now: int,
    campaign_id: str,
    operational_authority: object = None,
) -> None:
    require_operational_authority(
        operational_authority,
        source=source,
        now=now,
        campaign_id=campaign_id,
    )
    send = {
        "capability": "GMAIL_SEND",
        "scope": SEND_SCOPE,
        "selector": "",
        "custody_target": LANE3A_CUSTODY_TARGET,
        "authorized_commit": source.commit,
        "authorized_tree": source.tree,
        "campaign_id": campaign_id,
        "expires_at": now + 86400,
        "revoked": False,
        "budget_limit": SEND_BUDGET,
        "mailbox_hash": mailbox_hash(sender),
        "recipient_hash": mailbox_hash(recipient),
        "granted_scopes": [READONLY_SCOPE, SEND_SCOPE],
        "same_mailbox": sender.strip().lower() == recipient.strip().lower(),
    }
    reply = dict(send)
    reply.update(
        {
            "capability": "GMAIL_REPLY_INTAKE",
            "scope": READONLY_SCOPE,
            "selector": DISCOVERY_QUERY,
            "budget_limit": INTAKE_LIST_BUDGET,
        }
    )
    path.write_text(
        json.dumps({"grants": {"GMAIL_SEND": send, "GMAIL_REPLY_INTAKE": reply}}, indent=2),
        encoding="utf-8",
    )


def open_live_boundaries_for_oauth() -> tuple[Lane3ACredentialAdapter, OAuthOnlyHttps]:
    """Open native custody and a commissioning HTTPS transport after operational authority."""

    if not adr0019_accepted():
        raise TradeCompletionRejected("ADR0019_PROPOSED")
    source = current_source()
    authority = load_operational_authority(
        _OPERATIONAL,
        source=source,
        now=_now(),
        campaign_id=CAMPAIGN,
    )
    custody = Lane3ACredentialAdapter(
        open_windows_native_port(operational_authority=authority)
    )
    https = OAuthOnlyHttps(
        RestrictedGmailHttps(
            oauth_commissioning_opener(
                adr_accepted=True,
                operational_authority=authority,
            )
        )
    )
    return custody, https


def open_live_boundaries() -> tuple[Lane3ACredentialAdapter, RestrictedGmailHttps]:
    """Open native custody and Gmail HTTPS. Call only after authority is effective."""

    source = current_source()
    _recipient, _reply_to, sender = load_mail_roles()
    authority = load_operational_authority(
        _OPERATIONAL,
        source=source,
        now=_now(),
        campaign_id=CAMPAIGN,
    )
    custody = Lane3ACredentialAdapter(
        open_windows_native_port(operational_authority=authority)
    )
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


def rollback_lane3a(
    *,
    custody: Lane3ACredentialAdapter | None = None,
    grant_path: Path = _GRANT,
) -> dict[str, object]:
    """Revoke Lane 3A grants and the Lane 3A credential. Production stays unread."""

    if grant_path.is_file():
        payload = json.loads(grant_path.read_text(encoding="utf-8"))
        if type(payload) is dict and type(payload.get("grants")) is dict:
            grants = payload["grants"]
            for item in grants.values():
                if type(item) is dict:
                    item["revoked"] = True
            grant_path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    deleted = False
    if custody is not None and custody.present():
        custody.delete(rollback_authorized=True)
        deleted = True
    return {
        "grant_revoked": grant_path.is_file(),
        "lane3a_credential_deleted": deleted,
        "production_target_unread": True,
        "broker_submissions": 0,
    }


def refuse_broker_submission() -> None:
    raise TradeCompletionRejected("BROKER_AUTHORIZATION_DENIED")


def _activate(
    source: SourceIdentity,
    now: int,
    campaign_id: str,
    grant_path: Path,
    custody: Lane3ACredentialAdapter,
    sender: str,
) -> object:
    return activate_commissioning(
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


def _commissioning_email(recipient: str, reply_to: str) -> ApprovalEmail:
    return ApprovalEmail(
        subject="TRADE APPROVAL REQUIRED — COMMISSIONING — req-commission",
        body="REQUEST_ID=req-commission\nSOURCE_CONTENT_DIGEST=" + ("a" * 64) + "\n",
        recipient=recipient,
        reply_to=reply_to,
        request_id="req-commission",
        outgoing_message_id="out-commission",
        body_digest="b" * 64,
    )


def _zero_reply_status(classifications: dict[str, str]) -> str:
    values = set(classifications.values())
    if not values or values == {"NO_MATCHING_PROVIDER_MESSAGES"}:
        return "NO_MATCHING_PROVIDER_MESSAGES"
    if "WRONG_RFC_CORRELATION" in values:
        return "WRONG_RFC_CORRELATION"
    if "ORIGINAL_OUTBOUND_IGNORED" in values:
        return "ORIGINAL_OUTBOUND_IGNORED"
    if "UNRELATED_MESSAGE_IGNORED" in values:
        return "UNRELATED_MESSAGE_IGNORED"
    return "AWAITING_OPERATOR_REPLY"


def _body_field(body: str, key: str) -> str:
    prefix = key + "="
    for line in body.splitlines():
        if line.startswith(prefix):
            return line.split("=", 1)[1].strip()
    return ""


def _correlate_reply(
    body: str,
    email: ApprovalEmail,
    sender: str,
    from_header: str,
) -> dict[str, object]:
    parsed = parse_operator_reply(
        body,
        from_header=from_header,
        authenticated_sender=sender,
        receiver_auth_ok=True,
        authorized_senders=frozenset({sender, email.recipient}),
        message_id=email.outgoing_message_id,
    )
    if parsed.request_id != email.request_id:
        raise TradeCompletionRejected("REQUEST_MISMATCH")
    if parsed.source_content_digest not in email.body:
        raise TradeCompletionRejected("CHANGED_SOURCE_DIGEST")
    if parsed.completion_revision < 1:
        raise TradeCompletionRejected("REVISION_MISMATCH")
    expected_nonce = _body_field(email.body, "NONCE")
    expected_token = _body_field(email.body, "APPROVAL_TOKEN")
    if expected_nonce and parsed.nonce != expected_nonce:
        raise TradeCompletionRejected("NONCE_MISMATCH")
    if expected_token and parsed.approval_token != expected_token:
        raise TradeCompletionRejected("APPROVAL_TOKEN_INVALID")
    return {
        "request_id": parsed.request_id,
        "digest": parsed.source_content_digest,
        "revision": parsed.completion_revision,
    }


def _record_acceptance_only(
    request_id: str,
    reply_id: str,
    evidence_path: Path | None = None,
) -> str:
    path = evidence_path or _EVIDENCE
    payload: dict[str, object] = {}
    if path.is_file():
        loaded = json.loads(path.read_text(encoding="utf-8"))
        if type(loaded) is dict:
            payload = loaded
    consumed = payload.get("consumed_reply_ids", [])
    if type(consumed) is not list:
        consumed = []
    if reply_id in consumed:
        return "REPLAY"
    consumed.append(reply_id)
    payload.update(
        {
            "request_id": request_id,
            "consumed_reply_ids": consumed,
            "economic_approval_recorded": False,
            "executable_trade": False,
            "broker_submissions": 0,
        }
    )
    path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    return "NEW"


def _write_evidence(report: dict[str, object], evidence_path: Path | None = None) -> None:
    path = evidence_path or _EVIDENCE
    payload = {
        "broker_submissions": 0,
        "driver_status": report.get("driver_status"),
        "executable_trade": False,
        "economic_approval_recorded": False,
        "reply_count": report.get("reply_count", 0),
        "send_outcome": report.get("send_outcome"),
        "get_calls": report.get("get_calls", 0),
        "list_calls": report.get("list_calls", 0),
    }
    existing: dict[str, object] = {}
    if path.is_file():
        loaded = json.loads(path.read_text(encoding="utf-8"))
        if type(loaded) is dict:
            existing = loaded
    existing.update(payload)
    path.write_text(json.dumps(existing, indent=2, sort_keys=True), encoding="utf-8")


def _wait_for_loopback_code(
    expected_state: str,
    port: int,
    timeout_seconds: float = 180,
) -> str:
    captured: dict[str, str] = {}

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if parsed.path not in {"/", ""}:
                self._reply(404, b"Not found.")
                return
            if parsed.query == "":
                self._reply(204, b"")
                return
            pairs = tuple(parse_qsl(parsed.query, keep_blank_values=True))
            if captured.get("code"):
                self._reply(409, b"Lane 3A OAuth callback already received.")
                return
            try:
                captured["code"] = accept_lane3a_callback(pairs, expected_state)
            except TradeCompletionRejected as error:
                captured["error"] = error.code
                self._reply(400, b"Lane 3A OAuth callback rejected.")
                return
            self._reply(200, b"Lane 3A OAuth callback received.")

        def _reply(self, status: int, body: bytes) -> None:
            try:
                self.send_response(status)
                self.end_headers()
                if body:
                    self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                return

        def log_message(self, format: str, *args: object) -> None:
            del format, args

    try:
        server = HTTPServer(("127.0.0.1", port), _Handler)
    except OSError:
        raise TradeCompletionRejected("OAUTH_PORT_UNAVAILABLE") from None
    deadline = time.time() + timeout_seconds
    try:
        while time.time() < deadline:
            remaining = deadline - time.time()
            server.timeout = 1 if remaining > 1 else max(remaining, 0.1)
            server.handle_request()
            if captured.get("code") or captured.get("error"):
                server.timeout = 0.3
                server.handle_request()
                break
    finally:
        server.server_close()
    error = captured.get("error", "")
    if error:
        raise TradeCompletionRejected(error)
    code = captured.get("code", "")
    if code == "":
        raise TradeCompletionRejected("GMAIL_OAUTH_CALLBACK_TIMEOUT")
    return code


def _now() -> int:
    return int(time.time())


def _client_id() -> str:
    if not _OAUTH_CLIENT.is_file():
        raise TradeCompletionRejected("GMAIL_OAUTH_TOKEN_REJECTED")
    payload = json.loads(_OAUTH_CLIENT.read_text(encoding="utf-8"))
    if type(payload) is not dict or type(payload.get("client_id")) is not str:
        raise TradeCompletionRejected("GMAIL_OAUTH_TOKEN_REJECTED")
    client_id = str(payload["client_id"]).strip()
    if client_id == "":
        raise TradeCompletionRejected("GMAIL_OAUTH_TOKEN_REJECTED")
    return client_id


def _client_secret() -> str | None:
    if not _OAUTH_CLIENT.is_file():
        return None
    payload = json.loads(_OAUTH_CLIENT.read_text(encoding="utf-8"))
    if type(payload) is not dict:
        return None
    secret = payload.get("client_secret")
    if secret in {None, ""}:
        return None
    if type(secret) is not str:
        raise TradeCompletionRejected("GMAIL_OAUTH_TOKEN_REJECTED")
    return secret
