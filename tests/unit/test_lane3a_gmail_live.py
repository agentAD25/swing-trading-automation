"""Live Gmail call chain with only the HTTPS boundary replaced."""

from __future__ import annotations

import base64
import json
import tempfile
from email.message import EmailMessage
from pathlib import Path

import pytest

from swingtrade.gmail_credential.secret import synthetic_fixture
from swingtrade.lane3a import gmail_authority
from swingtrade.lane3a.composer import ApprovalEmail
from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.gate import disable_offline_test_workflow, enable_offline_test_workflow
from swingtrade.lane3a.gmail_activation import activate_commissioning
from swingtrade.lane3a.gmail_api import FailClosedLiveGmailPort
from swingtrade.lane3a.gmail_authority import (
    authenticate_grant_document,
    load_grant_file,
    mailbox_hash,
    network_allowed,
)
from swingtrade.lane3a.gmail_budget import FileReplyBudget
from swingtrade.lane3a.gmail_custody import Lane3ACredentialAdapter, MockLane3ACredentialPort
from swingtrade.lane3a.gmail_grant import (
    DISCOVERY_QUERY,
    LANE3A_CUSTODY_TARGET,
    READONLY_SCOPE,
    REPLY_SELECTOR,
    SEND_SCOPE,
    STATSEDGE_SELECTOR,
    CapabilityGrant,
    SourceIdentity,
)
from swingtrade.lane3a.gmail_https import (
    SEND_URL,
    RestrictedGmailHttps,
    default_live_opener,
    require_allowed_url,
)
from swingtrade.lane3a.gmail_intake import GmailReplyIntake
from swingtrade.lane3a.gmail_ledger import FileSendLedger
from swingtrade.lane3a.gmail_live import FailClosedTokenProvider, LiveGmailPort
from swingtrade.lane3a.gmail_mime import build_request_mime
from swingtrade.lane3a.gmail_send import GmailSendAdapter
from swingtrade.lane3a.types import SendOutcome
from tests.unit.lane3a_support import CAMPAIGN, EXPIRES, NOW, SENDER

SOURCE = SourceIdentity("commit-live", "tree-live")
RECIPIENT = SENDER
REPLY_TO = SENDER
GRANT_DIR = Path(tempfile.mkdtemp(prefix="lane3a-grants-"))
COMBINED_GRANT = GRANT_DIR / "combined.json"


def setup_function() -> None:
    disable_offline_test_workflow()


def _document(capability: str, scope: str, selector: str, **overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "capability": capability,
        "scope": scope,
        "selector": selector,
        "custody_target": LANE3A_CUSTODY_TARGET,
        "authorized_commit": SOURCE.commit,
        "authorized_tree": SOURCE.tree,
        "campaign_id": CAMPAIGN,
        "expires_at": EXPIRES,
        "revoked": False,
        "budget_limit": 1 if capability == "GMAIL_SEND" else 2,
        "mailbox_hash": mailbox_hash(SENDER),
        "recipient_hash": mailbox_hash(RECIPIENT),
        "granted_scopes": [READONLY_SCOPE, SEND_SCOPE],
        "same_mailbox": True,
    }
    payload.update(overrides)
    return payload


def _trusted(
    capability: str,
    scope: str,
    selector: str,
    directory: Path | None = None,
    **overrides: object,
) -> object:
    path = (directory or GRANT_DIR) / f"{capability}.json"
    path.write_text(
        json.dumps({"grants": {capability: _document(capability, scope, selector, **overrides)}}),
        encoding="utf-8",
    )
    return load_grant_file(
        path,
        source=SOURCE,
        now=NOW,
        campaign_id=CAMPAIGN,
        capability=capability,
        required_scope=scope,
    )


class InjectedTokens:
    def __init__(self, scopes: tuple[str, ...] = (READONLY_SCOPE, SEND_SCOPE)) -> None:
        self.scopes = scopes
        self.fail = False

    def access_token(self) -> str:
        if self.fail:
            raise TradeCompletionRejected("CREDENTIAL_STORE_FAILURE")
        return "synthetic-access"

    def granted_scopes(self) -> tuple[str, ...]:
        if self.fail:
            raise TradeCompletionRejected("CREDENTIAL_STORE_FAILURE")
        return self.scopes


class InjectedHttps:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.profile = SENDER
        self.send_status = 200
        self.send_payload: dict[str, object] = {
            "id": "msg-1",
            "threadId": "thread-1",
            "labelIds": ["SENT"],
        }
        self.timeout_on_send = False
        self.ambiguous_send = False
        self.list_ids: list[str] = []
        self.messages: dict[str, dict[str, object]] = {}
        self.last_query = ""

    def exchange(
        self,
        method: str,
        url: str,
        body: bytes = b"",
        bearer: str | None = None,
    ) -> tuple[int, bytes]:
        del body, bearer
        self.calls.append((method, url))
        if url.endswith("/profile"):
            return 200, json.dumps({"emailAddress": self.profile}).encode("utf-8")
        if url == SEND_URL:
            if self.timeout_on_send:
                raise TimeoutError
            if self.ambiguous_send:
                return 200, b"not-json"
            return self.send_status, json.dumps(self.send_payload).encode("utf-8")
        if "maxResults=" in url:
            self.last_query = url
            messages = [{"id": item, "threadId": "thread-1"} for item in self.list_ids]
            return 200, json.dumps({"messages": messages}).encode("utf-8")
        provider_id = url.rsplit("/", 1)[-1].split("?", 1)[0]
        payload = self.messages.get(provider_id)
        if payload is None:
            return 404, b"{}"
        return 200, json.dumps(payload).encode("utf-8")


def _email() -> ApprovalEmail:
    return ApprovalEmail(
        subject="TRADE APPROVAL REQUIRED — AAPL — req-live",
        body="REQUEST_ID=req-live\nSOURCE_CONTENT_DIGEST=" + ("a" * 64) + "\n",
        recipient=RECIPIENT,
        reply_to=REPLY_TO,
        request_id="req-live",
        outgoing_message_id="out-live",
        body_digest="b" * 64,
    )


def _raw() -> bytes:
    return build_request_mime(_email(), sender=SENDER, allow_synthetic=True)


def _adapter_grant() -> CapabilityGrant:
    return CapabilityGrant(
        capability="GMAIL_SEND",
        scope=SEND_SCOPE,
        selector="",
        custody_target="swing-trading/lane3a/gmail/dev/refresh-token",
        authorized_commit=SOURCE.commit,
        authorized_tree=SOURCE.tree,
        campaign_id=CAMPAIGN,
        expires_at=EXPIRES,
        revoked=False,
        budget_limit=1,
    )


def _intake_grant() -> CapabilityGrant:
    return CapabilityGrant(
        capability="GMAIL_REPLY_INTAKE",
        scope=READONLY_SCOPE,
        selector=DISCOVERY_QUERY,
        custody_target="swing-trading/lane3a/gmail/dev/refresh-token",
        authorized_commit=SOURCE.commit,
        authorized_tree=SOURCE.tree,
        campaign_id=CAMPAIGN,
        expires_at=EXPIRES,
        revoked=False,
        budget_limit=2,
    )


def _combined_grants() -> Path:
    COMBINED_GRANT.write_text(
        json.dumps(
            {
                "grants": {
                    "GMAIL_SEND": _document("GMAIL_SEND", SEND_SCOPE, ""),
                    "GMAIL_REPLY_INTAKE": _document(
                        "GMAIL_REPLY_INTAKE", READONLY_SCOPE, DISCOVERY_QUERY
                    ),
                }
            }
        ),
        encoding="utf-8",
    )
    return COMBINED_GRANT


def _activation() -> object:
    custody = Lane3ACredentialAdapter(MockLane3ACredentialPort())
    if not custody.present():
        custody.store(synthetic_fixture(b"synthetic-refresh"))
    return activate_commissioning(
        source=SOURCE,
        now=NOW,
        campaign_id=CAMPAIGN,
        grant_path=_combined_grants(),
        custody=custody,
        granted_scopes=(READONLY_SCOPE, SEND_SCOPE),
        mailbox_hash=mailbox_hash(SENDER),
        paper_only=True,
        broker_authorized=False,
    )


def _port(
    https: InjectedHttps,
    tokens: InjectedTokens | None = None,
    **overrides: object,
) -> LiveGmailPort:
    payload: dict[str, object] = {
        "https": https,
        "tokens": tokens or InjectedTokens(),
        "send_grant": _trusted("GMAIL_SEND", SEND_SCOPE, "", GRANT_DIR),
        "reply_grant": _trusted("GMAIL_REPLY_INTAKE", READONLY_SCOPE, DISCOVERY_QUERY, GRANT_DIR),
        "source": SOURCE,
        "campaign_id": CAMPAIGN,
        "now": NOW,
        "expected_recipient": RECIPIENT,
        "activation": _activation(),
        "reply_budget": FileReplyBudget(Path(tempfile.mkdtemp(prefix="lane3a-budget-")) / "b.json"),
    }
    payload.update(overrides)
    return LiveGmailPort(**payload)  # type: ignore[arg-type]


def _raw_message(raw: bytes, labels: list[str], provider_id: str) -> dict[str, object]:
    encoded = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    return {
        "id": provider_id,
        "threadId": "thread-1",
        "labelIds": labels,
        "raw": encoded,
    }


def _intake(https: InjectedHttps) -> GmailReplyIntake:
    return GmailReplyIntake(
        port=_port(https),
        grant=_intake_grant(),
        source=SOURCE,
        campaign_id=CAMPAIGN,
        authorized_senders=frozenset({SENDER}),
        now=NOW,
        activation=_activation(),
    )


def test_import_and_default_live_port_make_zero_network_calls() -> None:
    enable_offline_test_workflow()
    closed = FailClosedLiveGmailPort()
    with pytest.raises(TradeCompletionRejected) as denied:
        closed.send_raw(b"raw")
    assert denied.value.code == "GMAIL_SEND_UNAUTHORIZED"
    assert closed.network_calls == 0
    https = InjectedHttps()
    port = _port(https, send_grant=None, reply_grant=None)
    with pytest.raises(TradeCompletionRejected) as missing:
        port.send_raw(_raw())
    assert missing.value.code == "GMAIL_SEND_UNAUTHORIZED"
    assert https.calls == []
    assert port.network_calls == 0


def test_caller_grant_and_boolean_cannot_enable_live_network() -> None:
    enable_offline_test_workflow()
    https = InjectedHttps()
    caller = _adapter_grant()
    assert network_allowed(caller) is False
    assert network_allowed(True) is False
    port = _port(https, send_grant=caller)
    with pytest.raises(TradeCompletionRejected) as denied:
        port.send_raw(_raw())
    assert denied.value.code == "GMAIL_SEND_UNAUTHORIZED"
    port = _port(https, send_grant=True)
    with pytest.raises(TradeCompletionRejected) as flagged:
        port.send_raw(_raw())
    assert flagged.value.code == "GMAIL_SEND_UNAUTHORIZED"
    minted = _trusted("GMAIL_SEND", SEND_SCOPE, "", GRANT_DIR)
    object.__setattr__(minted, "seal", "00" * 32)
    assert network_allowed(minted) is False
    assert not hasattr(gmail_authority, "_authenticate_grant_document")
    assert not hasattr(gmail_authority, "_issue_file_grant")
    port = _port(https, send_grant=minted)
    with pytest.raises(TradeCompletionRejected) as resealed:
        port.send_raw(_raw())
    assert resealed.value.code == "GMAIL_SEND_UNAUTHORIZED"
    assert https.calls == []


def test_live_send_call_chain_posts_base64url_mime() -> None:
    enable_offline_test_workflow()
    https = InjectedHttps()
    port = _port(https)
    adapter = GmailSendAdapter(
        port=port,
        grant=_adapter_grant(),
        source=SOURCE,
        sender=SENDER,
        campaign_id=CAMPAIGN,
        now=NOW,
        allow_synthetic=True,
        activation=_activation(),
    )
    result = adapter.send(_email())
    assert result.outcome is SendOutcome.SENT
    assert result.provider_ack_id == "msg-1"
    assert ("POST", SEND_URL) in https.calls
    assert any(url.endswith("/profile") for _, url in https.calls)
    replay = adapter.send(_email())
    assert replay.reason == "IDEMPOTENT_REPLAY"


def test_live_send_rejected_status_is_not_retried() -> None:
    enable_offline_test_workflow()
    https = InjectedHttps()
    https.send_status = 403
    adapter = GmailSendAdapter(
        port=_port(https),
        grant=_adapter_grant(),
        source=SOURCE,
        sender=SENDER,
        campaign_id=CAMPAIGN,
        now=NOW,
        allow_synthetic=True,
        activation=_activation(),
    )
    with pytest.raises(TradeCompletionRejected) as rejected:
        adapter.send(_email())
    assert rejected.value.code == "PROVIDER_SEND_REJECTED"
    assert https.calls.count(("POST", SEND_URL)) == 1


def test_live_send_fail_closed_matrix() -> None:
    enable_offline_test_workflow()
    https = InjectedHttps()
    with pytest.raises(TradeCompletionRejected) as caller_doc:
        authenticate_grant_document(
            _document("GMAIL_SEND", SEND_SCOPE, ""),
            source=SOURCE,
            now=NOW,
            campaign_id=CAMPAIGN,
            capability="GMAIL_SEND",
            required_scope=SEND_SCOPE,
        )
    assert caller_doc.value.code == "GMAIL_SEND_UNAUTHORIZED"
    with pytest.raises(TradeCompletionRejected) as scope:
        _trusted(
            "GMAIL_SEND",
            SEND_SCOPE,
            "",
            GRANT_DIR,
            granted_scopes=[READONLY_SCOPE],
        )
    assert scope.value.code == "OAUTH_SCOPE_REJECTED"
    with pytest.raises(TradeCompletionRejected) as expired:
        _trusted("GMAIL_SEND", SEND_SCOPE, "", GRANT_DIR, expires_at=NOW)
    assert expired.value.code == "GRANT_EXPIRED"
    with pytest.raises(TradeCompletionRejected) as revoked:
        _trusted("GMAIL_SEND", SEND_SCOPE, "", GRANT_DIR, revoked=True)
    assert revoked.value.code == "GRANT_REVOKED"
    with pytest.raises(TradeCompletionRejected) as source:
        _trusted("GMAIL_SEND", SEND_SCOPE, "", GRANT_DIR, authorized_commit="other")
    assert source.value.code == "SOURCE_IDENTITY_MISMATCH"
    with pytest.raises(TradeCompletionRejected) as custody:
        _trusted(
            "GMAIL_SEND",
            SEND_SCOPE,
            "",
            GRANT_DIR,
            custody_target="swing-trading/lane3/gmail/dev/refresh-token",
        )
    assert custody.value.code == "PRODUCTION_CUSTODY_REUSE_DENIED"
    port = _port(https, tokens=InjectedTokens(scopes=(READONLY_SCOPE,)))
    with pytest.raises(TradeCompletionRejected) as missing_send:
        port.send_raw(_raw())
    assert missing_send.value.code == "OAUTH_SCOPE_REJECTED"
    https.profile = "other@example.invalid"
    port = _port(https)
    with pytest.raises(TradeCompletionRejected) as account:
        port.send_raw(_raw())
    assert account.value.code == "WRONG_ACCOUNT"
    https.profile = SENDER
    bad = EmailMessage()
    bad["From"] = SENDER
    bad["To"] = "other@example.invalid"
    bad["Subject"] = "TRADE APPROVAL REQUIRED — AAPL — req-live"
    bad["Message-ID"] = "<out-live@lane3a.invalid>"
    bad.set_content("REQUEST_ID=req-live\n")
    port = _port(https)
    with pytest.raises(TradeCompletionRejected) as recipient:
        port.send_raw(bad.as_bytes())
    assert recipient.value.code == "WRONG_RECIPIENT"
    tokens = InjectedTokens()
    tokens.fail = True
    port = _port(https, tokens=tokens)
    with pytest.raises(TradeCompletionRejected) as creds:
        port.send_raw(_raw())
    assert creds.value.code == "CREDENTIAL_STORE_FAILURE"
    with pytest.raises(TradeCompletionRejected) as endpoint:
        require_allowed_url("POST", "https://gmail.googleapis.com/gmail/v1/users/me/messages")
    assert endpoint.value.code == "GMAIL_ENDPOINT_REJECTED"
    with pytest.raises(TradeCompletionRejected) as live_host:
        build_request_mime(_email(), sender="api.alpaca.markets", allow_synthetic=True)
    assert live_host.value.code in {"MAILBOX_IDENTITY_REJECTED", "LIVE_DESTINATION_DENIED"}


def test_timeout_ambiguous_restart_and_no_auto_retry(tmp_path: Path) -> None:
    enable_offline_test_workflow()
    https = InjectedHttps()
    https.timeout_on_send = True
    ledger = FileSendLedger(tmp_path / "attempts.json")
    adapter = GmailSendAdapter(
        port=_port(https),
        grant=_adapter_grant(),
        source=SOURCE,
        sender=SENDER,
        campaign_id=CAMPAIGN,
        now=NOW,
        allow_synthetic=True,
        ledger=ledger,
        activation=_activation(),
    )
    unknown = adapter.send(_email())
    assert unknown.outcome is SendOutcome.UNKNOWN
    restarted = GmailSendAdapter(
        port=_port(InjectedHttps()),
        grant=_adapter_grant(),
        source=SOURCE,
        sender=SENDER,
        campaign_id=CAMPAIGN,
        now=NOW,
        allow_synthetic=True,
        ledger=ledger,
        activation=_activation(),
    )
    with pytest.raises(TradeCompletionRejected) as retry:
        restarted.send(_email())
    assert retry.value.code == "SEND_UNKNOWN_REQUIRES_RECONCILIATION"
    https = InjectedHttps()
    https.ambiguous_send = True
    adapter = GmailSendAdapter(
        port=_port(https),
        grant=_adapter_grant(),
        source=SOURCE,
        sender=SENDER,
        campaign_id=CAMPAIGN,
        now=NOW,
        allow_synthetic=True,
        activation=_activation(),
    )
    ambiguous = adapter.send(_email())
    assert ambiguous.outcome is SendOutcome.UNKNOWN
    assert ambiguous.reason == "PROVIDER_ACK_INVALID"


def test_discovery_query_finds_reply_and_rejects_label_assumptions() -> None:
    enable_offline_test_workflow()
    https = InjectedHttps()
    request = _raw()
    reply = EmailMessage()
    reply["From"] = SENDER
    reply["To"] = REPLY_TO
    reply["Subject"] = "Re: TRADE APPROVAL REQUIRED — AAPL — req-live"
    reply["Message-ID"] = "<reply-live@example.invalid>"
    reply["In-Reply-To"] = "<out-live@lane3a.invalid>"
    reply.set_content(
        "\n".join(
            [
                "REQUEST_ID=req-live",
                "SOURCE_INSTRUCTION_ID=statsedge_idea_01",
                "SOURCE_CONTENT_DIGEST=" + ("a" * 64),
                "COMPLETION_REVISION=1",
                "SYMBOL=AAPL",
                "SIDE=BUY",
                "ENTRY_LIMIT=10.00",
                "STOP_LOSS=9.00",
                "TARGET_1=12.00",
                "QUANTITY=1",
                "VALID_UNTIL=2026-12-23T20:00:00+00:00",
                "DECISION=APPROVE",
                "NONCE=nonce-live",
                "APPROVAL_TOKEN=token-live",
                "CAMPAIGN_ID=" + CAMPAIGN,
                "ORDER_TYPE=LIMIT",
                "TIME_IN_FORCE=DAY",
            ]
        )
        + "\n"
    )
    https.list_ids = ["sent-1", "in-1"]
    https.messages["sent-1"] = _raw_message(request, ["SENT"], "sent-1")
    https.messages["in-1"] = _raw_message(reply.as_bytes(), ["INBOX"], "in-1")
    intake = _intake(https)
    found = intake.fetch("out-live", "req-live")
    assert len(found) == 1
    assert "TRADE%20APPROVAL%20REQUIRED" in https.last_query
    assert REPLY_SELECTOR not in https.last_query
    https.list_ids = ["sent-1"]
    https.messages = {"sent-1": _raw_message(request, ["SENT"], "sent-1")}
    intake.checkpoint.seen_provider_ids.clear()
    intake.checkpoint.consumed_reply_ids.clear()
    intake.checkpoint.lists_used = 0
    intake.checkpoint.gets_used = 0
    assert intake.fetch("out-live", "req-live") == ()


def test_reply_intake_rejects_missing_read_statsedge_and_concurrency() -> None:
    enable_offline_test_workflow()
    https = InjectedHttps()
    port = _port(https, tokens=InjectedTokens(scopes=(SEND_SCOPE,)))
    with pytest.raises(TradeCompletionRejected) as missing_read:
        port.list_messages(DISCOVERY_QUERY)
    assert missing_read.value.code == "OAUTH_SCOPE_REJECTED"
    port = _port(https)
    with pytest.raises(TradeCompletionRejected) as statsedge:
        port.list_messages(STATSEDGE_SELECTOR)
    assert statsedge.value.code == "SELECTOR_REJECTED"
    with pytest.raises(TradeCompletionRejected) as label:
        _trusted(
            "GMAIL_REPLY_INTAKE",
            READONLY_SCOPE,
            STATSEDGE_SELECTOR,
            GRANT_DIR,
        )
    assert label.value.code == "STATSEDGE_SELECTOR_REUSE_DENIED"
    intake = _intake(https)
    intake._busy = True
    with pytest.raises(TradeCompletionRejected) as busy:
        intake.fetch("out-live", "req-live")
    assert busy.value.code == "CONCURRENT_REPLY_PROCESSING"
    closed = FailClosedTokenProvider()
    with pytest.raises(TradeCompletionRejected) as creds:
        closed.access_token()
    assert creds.value.code == "CREDENTIAL_STORE_FAILURE"


def test_restricted_https_rejects_wrong_method_and_does_not_open_on_import() -> None:
    with pytest.raises(TradeCompletionRejected) as denied:
        RestrictedGmailHttps(object()).exchange("DELETE", SEND_URL)
    assert denied.value.code == "GMAIL_ENDPOINT_REJECTED"
    with pytest.raises(TradeCompletionRejected) as opener:
        default_live_opener()
    assert opener.value.code == "TRADE_COMPLETION_EMAIL_WORKFLOW_DISABLED"
    disable_offline_test_workflow()
    https = InjectedHttps()
    port = _port(https, activation=None)
    with pytest.raises(TradeCompletionRejected) as gated:
        port.send_raw(_raw())
    assert gated.value.code == "TRADE_COMPLETION_EMAIL_WORKFLOW_DISABLED"
    assert https.calls == []
    enable_offline_test_workflow()
    port = _port(https, activation=None)
    with pytest.raises(TradeCompletionRejected) as fixture_flag:
        port.send_raw(_raw())
    assert fixture_flag.value.code == "TRADE_COMPLETION_EMAIL_WORKFLOW_DISABLED"
    assert https.calls == []


def test_live_intake_rejects_quoted_forged_and_mismatched_replies() -> None:
    enable_offline_test_workflow()
    https = InjectedHttps()
    quoted = EmailMessage()
    quoted["From"] = SENDER
    quoted["To"] = REPLY_TO
    quoted["Message-ID"] = "<quoted@example.invalid>"
    quoted["In-Reply-To"] = "<out-live@lane3a.invalid>"
    quoted.set_content("> DECISION=APPROVE\nREQUEST_ID=req-live\n")
    https.list_ids = ["q-1"]
    https.messages["q-1"] = _raw_message(quoted.as_bytes(), ["INBOX"], "q-1")
    intake = _intake(https)
    with pytest.raises(TradeCompletionRejected) as quoted_caught:
        intake.fetch("out-live", "req-live")
    assert quoted_caught.value.code in {
        "QUOTED_APPROVAL_IGNORED",
        "AMBIGUOUS_REPLY_BOUNDARY",
    }
    forged = EmailMessage()
    forged["From"] = "attacker@example.invalid"
    forged["To"] = REPLY_TO
    forged["Message-ID"] = "<forged@example.invalid>"
    forged["In-Reply-To"] = "<out-live@lane3a.invalid>"
    forged.set_content("REQUEST_ID=req-live\nDECISION=APPROVE\n")
    https.list_ids = ["f-1"]
    https.messages["f-1"] = _raw_message(forged.as_bytes(), ["INBOX"], "f-1")
    intake = _intake(https)
    with pytest.raises(TradeCompletionRejected) as forged_caught:
        intake.fetch("out-live", "req-live")
    assert forged_caught.value.code == "SENDER_SPOOFED"
    mismatch = EmailMessage()
    mismatch["From"] = SENDER
    mismatch["To"] = REPLY_TO
    mismatch["Message-ID"] = "<mismatch@example.invalid>"
    mismatch["In-Reply-To"] = "<other-request@lane3a.invalid>"
    mismatch.set_content("REQUEST_ID=other\nDECISION=APPROVE\n")
    https.list_ids = ["m-1"]
    https.messages["m-1"] = _raw_message(mismatch.as_bytes(), ["INBOX"], "m-1")
    intake = _intake(https)
    assert intake.fetch("out-live", "req-live") == ()
