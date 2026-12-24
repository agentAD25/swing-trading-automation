"""Commissioning driver and live GET-budget enforcement. Synthetic boundaries only."""

from __future__ import annotations

import json
import threading
from email.message import EmailMessage
from pathlib import Path

import pytest

from swingtrade.gmail_credential.secret import synthetic_fixture
from swingtrade.lane3a.composer import ApprovalEmail
from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.gate import TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED
from swingtrade.lane3a.gmail_activation import activate_commissioning
from swingtrade.lane3a.gmail_authority import mailbox_hash
from swingtrade.lane3a.gmail_budget import FileReplyBudget
from swingtrade.lane3a.gmail_custody import Lane3ACredentialAdapter, MockLane3ACredentialPort
from swingtrade.lane3a.gmail_driver import (
    execute_acceptance_chain,
    inspect_commissioning_gates,
    refuse_broker_submission,
    run_attended_commissioning,
)
from swingtrade.lane3a.gmail_grant import (
    DISCOVERY_QUERY,
    LANE3A_CUSTODY_TARGET,
    READONLY_SCOPE,
    SEND_SCOPE,
    SourceIdentity,
)
from swingtrade.lane3a.gmail_https import SEND_URL
from swingtrade.lane3a.gmail_live import LiveGmailPort
from swingtrade.lane3a.gmail_mime import build_request_mime
from swingtrade.lane3a.gmail_native import open_windows_native_port
from tests.unit.lane3a_support import CAMPAIGN, EXPIRES, NOW, SENDER

RECIPIENT = SENDER


def _source() -> SourceIdentity:
    from swingtrade.lane3a.gmail_driver import current_source

    return current_source()


def _grant_file(path: Path, source: SourceIdentity, **overrides: object) -> Path:
    send = {
        "capability": "GMAIL_SEND",
        "scope": SEND_SCOPE,
        "selector": "",
        "custody_target": LANE3A_CUSTODY_TARGET,
        "authorized_commit": source.commit,
        "authorized_tree": source.tree,
        "campaign_id": CAMPAIGN,
        "expires_at": EXPIRES,
        "revoked": False,
        "budget_limit": 1,
        "mailbox_hash": mailbox_hash(SENDER),
        "recipient_hash": mailbox_hash(RECIPIENT),
        "granted_scopes": [READONLY_SCOPE, SEND_SCOPE],
        "same_mailbox": True,
    }
    reply = dict(send)
    reply.update(
        {
            "capability": "GMAIL_REPLY_INTAKE",
            "scope": READONLY_SCOPE,
            "selector": DISCOVERY_QUERY,
            "budget_limit": 2,
        }
    )
    send.update({key: value for key, value in overrides.items() if key in send})
    path.write_text(
        json.dumps({"grants": {"GMAIL_SEND": send, "GMAIL_REPLY_INTAKE": reply}}),
        encoding="utf-8",
    )
    return path


def _email() -> ApprovalEmail:
    return ApprovalEmail(
        subject="TRADE APPROVAL REQUIRED — AAPL — req-drive",
        body="REQUEST_ID=req-drive\nSOURCE_CONTENT_DIGEST=" + ("a" * 64) + "\n",
        recipient=RECIPIENT,
        reply_to=RECIPIENT,
        request_id="req-drive",
        outgoing_message_id="out-drive",
        body_digest="b" * 64,
    )


def _raw() -> bytes:
    return build_request_mime(_email(), sender=SENDER, allow_synthetic=True)


class InjectedTokens:
    def access_token(self) -> str:
        return "synthetic-access"

    def granted_scopes(self) -> tuple[str, ...]:
        return (READONLY_SCOPE, SEND_SCOPE)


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
        self.timeout_on_get = False
        self.list_ids: list[str] = []
        self.messages: dict[str, dict[str, object]] = {}

    def exchange(
        self,
        method: str,
        url: str,
        body: bytes = b"",
        bearer: str | None = None,
    ) -> tuple[int, bytes]:
        del method, body, bearer
        self.calls.append(("CALL", url))
        if url.endswith("/profile"):
            return 200, json.dumps({"emailAddress": self.profile}).encode("utf-8")
        if url == SEND_URL:
            if self.timeout_on_send:
                raise TimeoutError
            return self.send_status, json.dumps(self.send_payload).encode("utf-8")
        if "maxResults=" in url:
            messages = [{"id": item, "threadId": "thread-1"} for item in self.list_ids]
            return 200, json.dumps({"messages": messages}).encode("utf-8")
        if self.timeout_on_get:
            raise TimeoutError
        provider_id = url.rsplit("/", 1)[-1].split("?", 1)[0]
        payload = self.messages.get(provider_id)
        if payload is None:
            return 404, b"{}"
        return 200, json.dumps(payload).encode("utf-8")


def _custody() -> Lane3ACredentialAdapter:
    adapter = Lane3ACredentialAdapter(MockLane3ACredentialPort())
    adapter.store(synthetic_fixture(b"synthetic-refresh"))
    return adapter


def _live(https: InjectedHttps, budget: FileReplyBudget, source: SourceIdentity) -> LiveGmailPort:
    grant_path = Path(budget.path).with_name("grant.json")
    _grant_file(grant_path, source)
    activation = activate_commissioning(
        source=source,
        now=NOW,
        campaign_id=CAMPAIGN,
        grant_path=grant_path,
        custody=_custody(),
        granted_scopes=(READONLY_SCOPE, SEND_SCOPE),
        mailbox_hash=mailbox_hash(SENDER),
        paper_only=True,
        broker_authorized=False,
    )
    return LiveGmailPort(
        https=https,
        tokens=InjectedTokens(),
        send_grant=activation.send_grant,
        reply_grant=activation.reply_grant,
        source=source,
        campaign_id=CAMPAIGN,
        now=NOW,
        expected_recipient=RECIPIENT,
        activation=activation,
        reply_budget=budget,
    )


def test_driver_reports_proposed_adr_and_source_mismatch() -> None:
    source = _source()
    report = inspect_commissioning_gates(
        expected_commit=source.commit,
        expected_tree=source.tree,
    )
    assert report["blocking_gate"] == "ADR0019_PROPOSED"
    assert report["feature_gate"] is False
    assert report["broker_submissions"] == 0
    mismatch = inspect_commissioning_gates(expected_commit="0" * 40, expected_tree=source.tree)
    assert mismatch["blocking_gate"] == "SOURCE_IDENTITY_MISMATCH"
    closed = run_attended_commissioning(
        expected_commit=source.commit,
        expected_tree=source.tree,
    )
    assert closed["driver_status"] == "FAIL_CLOSED"
    assert closed["gmail_network_calls"] == 0
    assert TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED is False


def test_native_custody_and_broker_remain_closed() -> None:
    with pytest.raises(TradeCompletionRejected) as native:
        open_windows_native_port()
    assert native.value.code == "NATIVE_CUSTODY_UNAUTHORIZED"
    with pytest.raises(TradeCompletionRejected) as broker:
        refuse_broker_submission()
    assert broker.value.code == "BROKER_AUTHORIZATION_DENIED"


def test_direct_get_budget_concurrency_restart_and_unknown(tmp_path: Path) -> None:
    source = _source()
    https = InjectedHttps()
    budget = FileReplyBudget(tmp_path / "budget.json")
    port = _live(https, budget, source)
    https.messages["m1"] = {
        "id": "m1",
        "threadId": "thread-1",
        "labelIds": ["INBOX"],
        "raw": "cmF3LQ",
    }
    for _ in range(5):
        port.get_message("m1")
    with pytest.raises(TradeCompletionRejected) as sixth:
        port.get_message("m1")
    assert sixth.value.code == "BUDGET_EXHAUSTED"
    restarted = _live(https, FileReplyBudget(tmp_path / "budget.json"), source)
    with pytest.raises(TradeCompletionRejected) as restart:
        restarted.get_message("m1")
    assert restart.value.code == "BUDGET_EXHAUSTED"
    https.timeout_on_get = True
    fresh = FileReplyBudget(tmp_path / "unknown.json")
    unknown_port = _live(https, fresh, source)
    with pytest.raises(TradeCompletionRejected) as unknown:
        unknown_port.get_message("m1")
    assert unknown.value.code == "PROVIDER_TIMEOUT"
    assert fresh.gets_used() == 1
    concurrent_budget = FileReplyBudget(tmp_path / "concurrent.json")
    concurrent_port = _live(InjectedHttps(), concurrent_budget, source)
    concurrent_port.https.messages["m1"] = https.messages["m1"]  # type: ignore[attr-defined]
    errors: list[str] = []

    def _read() -> None:
        try:
            concurrent_port.get_message("m1")
        except TradeCompletionRejected as error:
            errors.append(error.code)

    threads = [threading.Thread(target=_read) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert concurrent_budget.gets_used() == 5
    assert errors.count("BUDGET_EXHAUSTED") == 3


def test_list_budget_allows_two_and_denies_third(tmp_path: Path) -> None:
    source = _source()
    https = InjectedHttps()
    port = _live(https, FileReplyBudget(tmp_path / "budget.json"), source)
    port.list_messages(DISCOVERY_QUERY)
    port.list_messages(DISCOVERY_QUERY)
    with pytest.raises(TradeCompletionRejected) as third:
        port.list_messages(DISCOVERY_QUERY)
    assert third.value.code == "BUDGET_EXHAUSTED"


def test_acceptance_chain_send_reply_duplicate_unknown_and_wrong_account(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _source()
    monkeypatch.setattr(
        "swingtrade.lane3a.gmail_driver.load_mail_roles",
        lambda: (SENDER, SENDER, SENDER),
    )
    grant = _grant_file(tmp_path / "grant.json", source)
    https = InjectedHttps()
    request = _raw()
    reply = EmailMessage()
    reply["From"] = SENDER
    reply["To"] = RECIPIENT
    reply["Subject"] = "Re: TRADE APPROVAL REQUIRED — AAPL — req-drive"
    reply["Message-ID"] = "<reply-drive@example.invalid>"
    reply["In-Reply-To"] = "<out-drive@lane3a.invalid>"
    reply.set_content(
        "\n".join(
            [
                "REQUEST_ID=req-drive",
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
                "NONCE=nonce-drive",
                "APPROVAL_TOKEN=token-drive",
                "CAMPAIGN_ID=" + CAMPAIGN,
                "ORDER_TYPE=LIMIT",
                "TIME_IN_FORCE=DAY",
            ]
        )
        + "\n"
    )
    import base64

    encoded_request = base64.urlsafe_b64encode(request).decode("ascii").rstrip("=")
    encoded_reply = base64.urlsafe_b64encode(reply.as_bytes()).decode("ascii").rstrip("=")
    https.list_ids = ["sent-1", "in-1"]
    https.messages["sent-1"] = {
        "id": "sent-1",
        "threadId": "thread-1",
        "labelIds": ["SENT"],
        "raw": encoded_request,
    }
    https.messages["in-1"] = {
        "id": "in-1",
        "threadId": "thread-1",
        "labelIds": ["INBOX"],
        "raw": encoded_reply,
    }
    report = execute_acceptance_chain(
        report={"broker_submissions": 0},
        custody=_custody(),
        https=https,
        tokens=InjectedTokens(),
        email=_email(),
        now=NOW,
        allow_synthetic=True,
        budget_path=tmp_path / "budget.json",
        ledger_path=tmp_path / "ledger.json",
        grant_path=grant,
        campaign_id=CAMPAIGN,
    )
    assert report["send_outcome"] == "SENT"
    assert report["reply_count"] == 1
    assert report["executable_trade"] is False
    assert report["economic_approval_recorded"] is False
    duplicate = execute_acceptance_chain(
        report={"broker_submissions": 0},
        custody=_custody(),
        https=https,
        tokens=InjectedTokens(),
        email=_email(),
        now=NOW,
        allow_synthetic=True,
        budget_path=tmp_path / "budget.json",
        ledger_path=tmp_path / "ledger.json",
        grant_path=grant,
        campaign_id=CAMPAIGN,
    )
    assert duplicate["send_reason"] == "IDEMPOTENT_REPLAY"
    https.timeout_on_send = True
    unknown = execute_acceptance_chain(
        report={"broker_submissions": 0},
        custody=_custody(),
        https=https,
        tokens=InjectedTokens(),
        email=ApprovalEmail(
            subject="TRADE APPROVAL REQUIRED — AAPL — req-unk",
            body="REQUEST_ID=req-unk\nSOURCE_CONTENT_DIGEST=" + ("a" * 64) + "\n",
            recipient=RECIPIENT,
            reply_to=RECIPIENT,
            request_id="req-unk",
            outgoing_message_id="out-unk",
            body_digest="b" * 64,
        ),
        now=NOW,
        allow_synthetic=True,
        budget_path=tmp_path / "budget-unk.json",
        ledger_path=tmp_path / "ledger-unk.json",
        grant_path=grant,
        campaign_id=CAMPAIGN,
    )
    assert unknown["driver_status"] == "SEND_UNKNOWN_REQUIRES_RECONCILIATION"
    https.timeout_on_send = False
    https.profile = "other@example.invalid"
    with pytest.raises(TradeCompletionRejected) as wrong:
        execute_acceptance_chain(
            report={"broker_submissions": 0},
            custody=_custody(),
            https=https,
            tokens=InjectedTokens(),
            email=ApprovalEmail(
                subject="TRADE APPROVAL REQUIRED — AAPL — req-acct",
                body="REQUEST_ID=req-acct\nSOURCE_CONTENT_DIGEST=" + ("a" * 64) + "\n",
                recipient=RECIPIENT,
                reply_to=RECIPIENT,
                request_id="req-acct",
                outgoing_message_id="out-acct",
                body_digest="b" * 64,
            ),
            now=NOW,
            allow_synthetic=True,
            budget_path=tmp_path / "budget-acct.json",
            ledger_path=tmp_path / "ledger-acct.json",
            grant_path=grant,
            campaign_id=CAMPAIGN,
        )
    assert wrong.value.code == "WRONG_ACCOUNT"


def test_grant_expiry_revocation_and_missing_scope(tmp_path: Path) -> None:
    source = _source()
    custody = _custody()
    expired = _grant_file(tmp_path / "expired.json", source, expires_at=NOW)
    with pytest.raises(TradeCompletionRejected) as grant_expired:
        activate_commissioning(
            source=source,
            now=NOW,
            campaign_id=CAMPAIGN,
            grant_path=expired,
            custody=custody,
            granted_scopes=(READONLY_SCOPE, SEND_SCOPE),
            mailbox_hash=mailbox_hash(SENDER),
            paper_only=True,
            broker_authorized=False,
        )
    assert grant_expired.value.code == "GRANT_EXPIRED"
    revoked = _grant_file(tmp_path / "revoked.json", source, revoked=True)
    with pytest.raises(TradeCompletionRejected) as grant_revoked:
        activate_commissioning(
            source=source,
            now=NOW,
            campaign_id=CAMPAIGN,
            grant_path=revoked,
            custody=custody,
            granted_scopes=(READONLY_SCOPE, SEND_SCOPE),
            mailbox_hash=mailbox_hash(SENDER),
            paper_only=True,
            broker_authorized=False,
        )
    assert grant_revoked.value.code == "GRANT_REVOKED"
    grant = _grant_file(tmp_path / "grant.json", source)
    with pytest.raises(TradeCompletionRejected) as scopes:
        activate_commissioning(
            source=source,
            now=NOW,
            campaign_id=CAMPAIGN,
            grant_path=grant,
            custody=custody,
            granted_scopes=(READONLY_SCOPE,),
            mailbox_hash=mailbox_hash(SENDER),
            paper_only=True,
            broker_authorized=False,
        )
    assert scopes.value.code == "OAUTH_SCOPE_REJECTED"


def test_wrong_target_and_collision() -> None:
    adapter = Lane3ACredentialAdapter(MockLane3ACredentialPort())
    with pytest.raises(TradeCompletionRejected) as target:
        adapter.store(
            synthetic_fixture(b"synthetic-refresh"),
            target="swing-trading/lane3/gmail/dev/refresh-token",
        )
    assert target.value.code == "PRODUCTION_CUSTODY_REUSE_DENIED"
    adapter.store(synthetic_fixture(b"synthetic-refresh"))
    with pytest.raises(TradeCompletionRejected) as collision:
        adapter.store(synthetic_fixture(b"other-refresh"))
    assert collision.value.code == "collision"


def test_live_destination_and_disabled_port(tmp_path: Path) -> None:
    source = _source()
    https = InjectedHttps()
    port = LiveGmailPort(
        https=https,
        tokens=InjectedTokens(),
        send_grant=None,
        reply_grant=None,
        source=source,
        campaign_id=CAMPAIGN,
        now=NOW,
        expected_recipient=RECIPIENT,
        activation=None,
        reply_budget=FileReplyBudget(tmp_path / "budget.json"),
    )
    with pytest.raises(TradeCompletionRejected) as disabled:
        port.get_message("m1")
    assert disabled.value.code == "TRADE_COMPLETION_EMAIL_WORKFLOW_DISABLED"
    assert https.calls == []
    with pytest.raises(TradeCompletionRejected) as live:
        build_request_mime(_email(), sender="api.alpaca.markets", allow_synthetic=True)
    assert live.value.code in {"MAILBOX_IDENTITY_REJECTED", "LIVE_DESTINATION_DENIED"}
