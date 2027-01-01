"""Downstream commissioning chain after a real loopback callback."""

from __future__ import annotations

import base64
import json
import threading
import time
import urllib.error
import urllib.request
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import parse_qsl

import pytest

from swingtrade.gmail_credential.secret import synthetic_fixture
from swingtrade.group4_email.local_oauth_probe import (
    LocalOAuthProbeRejected,
    require_exact_granted_scope,
)
from swingtrade.lane3a.composer import ApprovalEmail
from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.gmail_authority import mailbox_hash
from swingtrade.lane3a.gmail_custody import Lane3ACredentialAdapter, MockLane3ACredentialPort
from swingtrade.lane3a.gmail_driver import (
    _wait_for_loopback_code,
    execute_acceptance_chain,
    refuse_broker_submission,
    write_source_bound_grants,
)
from swingtrade.lane3a.gmail_grant import (
    INTAKE_GET_BUDGET,
    INTAKE_LIST_BUDGET,
    LANE3A_CUSTODY_TARGET,
    READONLY_SCOPE,
    SEND_BUDGET,
    SEND_SCOPE,
    SourceIdentity,
)
from swingtrade.lane3a.gmail_https import TOKEN_URL
from swingtrade.lane3a.gmail_oauth import enroll_lane3a_refresh_token, prepare_lane3a_oauth
from swingtrade.lane3a.reply import parse_operator_reply
from tests.unit.lane3a_support import NOW, SENDER
from tests.unit.test_lane3a_commissioning_driver import (
    DRIVER_CAMPAIGN,
    InjectedHttps,
    InjectedTokens,
    _source,
)
from tests.unit.test_lane3a_oauth_loopback import CODE, ISSUER, SCOPE, _free_port, _query

RECIPIENT = "approval-recipient@example.invalid"


class TokenHttps:
    def __init__(self) -> None:
        self.scope = f"{READONLY_SCOPE} {SEND_SCOPE}"
        self.mailbox = SENDER
        self.refresh = "synthetic-refresh"
        self.token_form: dict[str, str] = {}

    def exchange(
        self,
        method: str,
        url: str,
        body: bytes = b"",
        bearer: str | None = None,
    ) -> tuple[int, bytes]:
        del method, bearer
        if url == TOKEN_URL:
            parsed = dict(parse_qsl(body.decode("ascii"), keep_blank_values=True))
            self.token_form = {
                "grant_type": parsed.get("grant_type", ""),
                "code_present": "true" if parsed.get("code") else "false",
                "code_verifier_present": "true" if parsed.get("code_verifier") else "false",
                "redirect_uri": parsed.get("redirect_uri", ""),
                "client_id_present": "true" if parsed.get("client_id") else "false",
            }
            payload: dict[str, str] = {
                "access_token": "synthetic-access",
                "scope": self.scope,
            }
            if self.refresh:
                payload["refresh_token"] = self.refresh
            return 200, json.dumps(payload).encode("utf-8")
        if url.endswith("/profile"):
            return 200, json.dumps({"emailAddress": self.mailbox}).encode("utf-8")
        return 404, b"{}"


def _reply_body(decision: str = "REJECT") -> str:
    return (
        "\n".join(
            [
                "REQUEST_ID=req-chain",
                "SOURCE_INSTRUCTION_ID=lane3a_commissioning_test",
                "SOURCE_CONTENT_DIGEST=" + ("a" * 64),
                "COMPLETION_REVISION=1",
                "SYMBOL=COMMISSIONINGTEST",
                "SIDE=BUY",
                "ENTRY_LIMIT=10.00",
                "STOP_LOSS=9.00",
                "TARGET_1=12.00",
                "QUANTITY=1",
                "VALID_UNTIL=2026-12-31T20:00:00+00:00",
                f"DECISION={decision}",
                "NONCE=" + ("a" * 64),
                "APPROVAL_TOKEN=" + ("b" * 64),
                "CAMPAIGN_ID=" + DRIVER_CAMPAIGN,
            ]
        )
        + "\n"
    )


def _reply_bytes(decision: str = "REJECT") -> bytes:
    message = EmailMessage()
    message["From"] = RECIPIENT
    message["To"] = SENDER
    message["Subject"] = "Re: TRADE APPROVAL REQUIRED"
    message["Message-ID"] = "<reply-chain@example.invalid>"
    message["In-Reply-To"] = "<out-chain@lane3a.invalid>"
    message.set_content(_reply_body(decision))
    return message.as_bytes()


def test_real_callback_then_enrollment_grants_send_and_reject(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    public = None
    from tests.unit import test_lane3a_commissioning_driver as driver_tests

    driver_tests._test_operator_key()
    public = driver_tests._TEST_OPERATOR_PUBLIC
    assert public is not None
    monkeypatch.setattr(
        "swingtrade.lane3a.gmail_operational._operator_public_identity",
        lambda: public,
    )
    monkeypatch.setattr(
        "swingtrade.lane3a.gmail_driver.load_mail_roles",
        lambda: (RECIPIENT, SENDER, SENDER),
    )
    port = _free_port()
    prepared = prepare_lane3a_oauth(client_id="desktop-client", port=port)
    result: dict[str, object] = {}

    def waiter() -> None:
        result["code"] = _wait_for_loopback_code(
            prepared["state"],
            port,
            timeout_seconds=5,
        )

    thread = threading.Thread(target=waiter, daemon=True)
    thread.start()
    time.sleep(0.25)
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{port}/favicon.ico", timeout=3)
    except urllib.error.HTTPError as favicon:
        assert favicon.code == 404
    query = _query(state=prepared["state"], code=CODE, iss=ISSUER, scope=SCOPE)
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/?{query}", timeout=3) as response:
        body = response.read().decode("utf-8", errors="replace")
    thread.join(timeout=5)
    assert CODE not in body
    code = str(result["code"])
    adapter = Lane3ACredentialAdapter(MockLane3ACredentialPort())
    token_https = TokenHttps()
    enrolled = enroll_lane3a_refresh_token(
        authorized=True,
        https=token_https,
        custody=adapter,
        client_id="desktop-client",
        code=code,
        code_verifier=prepared["code_verifier"],
        redirect_uri=prepared["redirect_uri"],
        expected_mailbox_hash=mailbox_hash(SENDER),
        client_secret="desktop-secret",
    )
    assert enrolled["refresh_token_stored"] is True
    assert enrolled["custody_target"] == LANE3A_CUSTODY_TARGET
    assert set(enrolled["granted_scopes"]) == {READONLY_SCOPE, SEND_SCOPE}
    assert token_https.token_form["grant_type"] == "authorization_code"
    assert token_https.token_form["code_present"] == "true"
    assert token_https.token_form["code_verifier_present"] == "true"
    assert token_https.token_form["redirect_uri"] == prepared["redirect_uri"]
    with pytest.raises(LocalOAuthProbeRejected) as statsedge:
        require_exact_granted_scope(f"{READONLY_SCOPE} {SEND_SCOPE}", READONLY_SCOPE)
    assert statsedge.value.code == "GMAIL_OAUTH_SCOPE_REJECTED"
    source = _source()
    grant_path = tmp_path / "grant.json"
    write_source_bound_grants(
        grant_path,
        source=source,
        sender=SENDER,
        recipient=RECIPIENT,
        now=NOW,
        campaign_id=DRIVER_CAMPAIGN,
        operational_authority=_trusted(tmp_path, source, monkeypatch),
    )
    https = InjectedHttps()
    request = (
        "REQUEST_ID=req-chain\nSOURCE_CONTENT_DIGEST=" + ("a" * 64) + "\n"
    ).encode("utf-8")
    reply = _reply_bytes("REJECT")
    https.list_ids = ["sent-1", "in-1"]
    https.messages["sent-1"] = {
        "id": "sent-1",
        "threadId": "thread-1",
        "labelIds": ["SENT"],
        "raw": base64.urlsafe_b64encode(request).decode("ascii").rstrip("="),
    }
    https.messages["in-1"] = {
        "id": "in-1",
        "threadId": "thread-1",
        "labelIds": ["INBOX"],
        "raw": base64.urlsafe_b64encode(reply).decode("ascii").rstrip("="),
    }
    email = ApprovalEmail(
        subject="TRADE APPROVAL REQUIRED — COMMISSIONING TEST — req-chain",
        body="REQUEST_ID=req-chain\nSOURCE_CONTENT_DIGEST=" + ("a" * 64) + "\n",
        recipient=RECIPIENT,
        reply_to=SENDER,
        request_id="req-chain",
        outgoing_message_id="out-chain",
        body_digest="b" * 64,
    )
    custody = Lane3ACredentialAdapter(MockLane3ACredentialPort())
    custody.store(synthetic_fixture(b"synthetic-refresh"))
    report = execute_acceptance_chain(
        report={"broker_submissions": 0},
        custody=custody,
        https=https,
        tokens=InjectedTokens(),
        email=email,
        now=NOW,
        allow_synthetic=True,
        budget_path=tmp_path / "budget.json",
        ledger_path=tmp_path / "ledger.json",
        grant_path=grant_path,
        campaign_id=DRIVER_CAMPAIGN,
        checkpoint_path=tmp_path / "checkpoint.json",
        evidence_path=tmp_path / "acceptance.json",
    )
    parsed = parse_operator_reply(
        _reply_body("REJECT"),
        from_header=RECIPIENT,
        authenticated_sender=RECIPIENT,
        receiver_auth_ok=True,
        authorized_senders=frozenset({RECIPIENT, SENDER}),
        message_id="<reply-chain@example.invalid>",
    )
    assert parsed.decision == "REJECT"
    quoted = "> DECISION=APPROVE\n"
    with pytest.raises(TradeCompletionRejected) as quoted_error:
        parse_operator_reply(
            quoted,
            from_header=RECIPIENT,
            authenticated_sender=RECIPIENT,
            receiver_auth_ok=True,
            authorized_senders=frozenset({RECIPIENT, SENDER}),
            message_id="<quoted@example.invalid>",
        )
    assert quoted_error.value.code in {
        "QUOTED_APPROVAL_IGNORED",
        "AMBIGUOUS_REPLY_BOUNDARY",
    }
    assert report["send_outcome"] == "SENT"
    assert report["reply_count"] == 1
    assert report["executable_trade"] is False
    assert report["economic_approval_recorded"] is False
    assert report["broker_submissions"] == 0
    duplicate = execute_acceptance_chain(
        report={"broker_submissions": 0},
        custody=custody,
        https=https,
        tokens=InjectedTokens(),
        email=email,
        now=NOW,
        allow_synthetic=True,
        budget_path=tmp_path / "budget.json",
        ledger_path=tmp_path / "ledger.json",
        grant_path=grant_path,
        campaign_id=DRIVER_CAMPAIGN,
        checkpoint_path=tmp_path / "checkpoint.json",
        evidence_path=tmp_path / "acceptance.json",
    )
    assert duplicate["driver_status"] == "DUPLICATE_SEND_REFUSED"
    https.timeout_on_send = True
    unknown_email = ApprovalEmail(
        subject="TRADE APPROVAL REQUIRED — COMMISSIONING TEST — req-unk",
        body="REQUEST_ID=req-unk\nSOURCE_CONTENT_DIGEST=" + ("a" * 64) + "\n",
        recipient=RECIPIENT,
        reply_to=SENDER,
        request_id="req-unk",
        outgoing_message_id="out-unk",
        body_digest="b" * 64,
    )
    unknown = execute_acceptance_chain(
        report={"broker_submissions": 0},
        custody=custody,
        https=https,
        tokens=InjectedTokens(),
        email=unknown_email,
        now=NOW,
        allow_synthetic=True,
        budget_path=tmp_path / "budget-unk.json",
        ledger_path=tmp_path / "ledger-unk.json",
        grant_path=grant_path,
        campaign_id=DRIVER_CAMPAIGN,
        checkpoint_path=tmp_path / "checkpoint-unk.json",
        evidence_path=tmp_path / "acceptance-unk.json",
    )
    assert unknown["driver_status"] == "SEND_UNKNOWN_REQUIRES_RECONCILIATION"
    with pytest.raises(TradeCompletionRejected) as restarted:
        execute_acceptance_chain(
            report={"broker_submissions": 0},
            custody=custody,
            https=https,
            tokens=InjectedTokens(),
            email=unknown_email,
            now=NOW,
            allow_synthetic=True,
            budget_path=tmp_path / "budget-unk.json",
            ledger_path=tmp_path / "ledger-unk.json",
            grant_path=grant_path,
            campaign_id=DRIVER_CAMPAIGN,
            checkpoint_path=tmp_path / "checkpoint-unk.json",
            evidence_path=tmp_path / "acceptance-unk.json",
        )
    assert restarted.value.code == "SEND_UNKNOWN_REQUIRES_RECONCILIATION"
    with pytest.raises(TradeCompletionRejected) as broker:
        refuse_broker_submission()
    assert broker.value.code == "BROKER_AUTHORIZATION_DENIED"
    assert SEND_BUDGET == 1
    assert INTAKE_LIST_BUDGET == 2
    assert INTAKE_GET_BUDGET == 5
    production = Lane3ACredentialAdapter(MockLane3ACredentialPort())
    assert production.present() is False


def test_wrong_account_and_missing_refresh_fail_closed_after_callback() -> None:
    port = _free_port()
    prepared = prepare_lane3a_oauth(client_id="desktop-client", port=port)
    result: dict[str, object] = {}

    def waiter() -> None:
        result["code"] = _wait_for_loopback_code(
            prepared["state"],
            port,
            timeout_seconds=5,
        )

    thread = threading.Thread(target=waiter, daemon=True)
    thread.start()
    time.sleep(0.25)
    query = _query(state=prepared["state"], code=CODE, iss=ISSUER, scope=SCOPE)
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/?{query}", timeout=3) as response:
        response.read()
    thread.join(timeout=5)
    code = str(result["code"])
    wrong = TokenHttps()
    wrong.mailbox = "other@example.invalid"
    wrong_custody = Lane3ACredentialAdapter(MockLane3ACredentialPort())
    with pytest.raises(TradeCompletionRejected) as account:
        enroll_lane3a_refresh_token(
            authorized=True,
            https=wrong,
            custody=wrong_custody,
            client_id="desktop-client",
            code=code,
            code_verifier=prepared["code_verifier"],
            redirect_uri=prepared["redirect_uri"],
            expected_mailbox_hash=mailbox_hash(SENDER),
            client_secret="desktop-secret",
        )
    assert account.value.code == "WRONG_ACCOUNT"
    assert wrong_custody.present() is False
    missing = TokenHttps()
    missing.refresh = ""
    missing_custody = Lane3ACredentialAdapter(MockLane3ACredentialPort())
    with pytest.raises(TradeCompletionRejected) as refresh:
        enroll_lane3a_refresh_token(
            authorized=True,
            https=missing,
            custody=missing_custody,
            client_id="desktop-client",
            code=code,
            code_verifier=prepared["code_verifier"],
            redirect_uri=prepared["redirect_uri"],
            expected_mailbox_hash=mailbox_hash(SENDER),
            client_secret="desktop-secret",
        )
    assert refresh.value.code == "GMAIL_OAUTH_REFRESH_TOKEN_ABSENT"
    assert missing_custody.present() is False


def _trusted(tmp_path: Path, source: SourceIdentity, monkeypatch: pytest.MonkeyPatch) -> object:
    del monkeypatch
    from tests.unit.test_lane3a_commissioning_driver import _operational_file

    path = _operational_file(tmp_path / "operational.json", source)
    from swingtrade.lane3a.gmail_operational import load_operational_authority

    return load_operational_authority(
        path,
        source=source,
        now=NOW,
        campaign_id=DRIVER_CAMPAIGN,
    )
