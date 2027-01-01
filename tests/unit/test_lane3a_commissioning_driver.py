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
from swingtrade.lane3a.gmail_driver import CAMPAIGN as DRIVER_CAMPAIGN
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
from swingtrade.lane3a.gmail_ledger import FileSendLedger
from swingtrade.lane3a.gmail_live import LiveGmailPort
from swingtrade.lane3a.gmail_mime import build_request_mime
from swingtrade.lane3a.gmail_native import open_windows_native_port
from tests.unit.lane3a_support import CAMPAIGN, EXPIRES, NOW, SENDER

RECIPIENT = SENDER
_TEST_OPERATOR_KEY = None
_TEST_OPERATOR_PUBLIC: tuple[int, int] | None = None


def _test_operator_key() -> object:
    global _TEST_OPERATOR_KEY, _TEST_OPERATOR_PUBLIC
    if _TEST_OPERATOR_KEY is None:
        from cryptography.hazmat.primitives.asymmetric import rsa

        _TEST_OPERATOR_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        numbers = _TEST_OPERATOR_KEY.public_key().public_numbers()
        _TEST_OPERATOR_PUBLIC = (numbers.n, numbers.e)
    return _TEST_OPERATOR_KEY


@pytest.fixture(autouse=True)
def _offline_operator_trust(monkeypatch: pytest.MonkeyPatch) -> None:
    _test_operator_key()
    assert _TEST_OPERATOR_PUBLIC is not None
    monkeypatch.setattr(
        "swingtrade.lane3a.gmail_operational._operator_public_identity",
        lambda: _TEST_OPERATOR_PUBLIC,
    )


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


def test_driver_reports_proposed_adr_and_source_mismatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _source()
    monkeypatch.setattr("swingtrade.lane3a.gmail_driver.adr0019_accepted", lambda: False)
    proposed = inspect_commissioning_gates(
        expected_commit=source.commit,
        expected_tree=source.tree,
    )
    assert proposed["blocking_gate"] == "ADR0019_PROPOSED"
    assert proposed["feature_gate"] is False
    assert proposed["broker_submissions"] == 0
    monkeypatch.setattr("swingtrade.lane3a.gmail_driver.adr0019_accepted", lambda: True)
    monkeypatch.setattr(
        "swingtrade.lane3a.gmail_driver.load_mail_roles",
        lambda: ("pending@example.invalid", "pending@example.invalid", ""),
    )
    accepted = inspect_commissioning_gates(
        expected_commit=source.commit,
        expected_tree=source.tree,
    )
    assert accepted["adr0019_accepted"] is True
    assert accepted["blocking_gate"] == "RECIPIENT_UNCONFIGURED"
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
    with pytest.raises(TradeCompletionRejected) as boolean:
        open_windows_native_port(operational_authorized=True)
    assert boolean.value.code == "NATIVE_CUSTODY_UNAUTHORIZED"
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
        checkpoint_path=tmp_path / "checkpoint.json",
        evidence_path=tmp_path / "acceptance.json",
    )
    assert report["send_outcome"] == "SENT"
    assert report["reply_count"] == 1
    assert report["executable_trade"] is False
    assert report["economic_approval_recorded"] is False
    assert report["request_correlated"] is True
    assert report["acceptance_recorded"] is True
    assert report["replay_rejected"] is True
    assert report["attended_confirmation"] is True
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
        checkpoint_path=tmp_path / "checkpoint.json",
        evidence_path=tmp_path / "acceptance.json",
    )
    assert duplicate["send_reason"] == "IDEMPOTENT_REPLAY"
    assert duplicate["driver_status"] == "DUPLICATE_SEND_REFUSED"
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
        checkpoint_path=tmp_path / "checkpoint-unk.json",
        evidence_path=tmp_path / "acceptance-unk.json",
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
            checkpoint_path=tmp_path / "checkpoint-acct.json",
            evidence_path=tmp_path / "acceptance-acct.json",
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


def test_production_entrypoint_stays_closed_with_injected_boundaries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    del tmp_path
    source = _source()
    inspected = inspect_commissioning_gates(
        expected_commit=source.commit,
        expected_tree=source.tree,
    )
    closed = run_attended_commissioning(
        expected_commit=source.commit,
        expected_tree=source.tree,
        custody=_custody(),
        https=InjectedHttps(),
        tokens=InjectedTokens(),
        email=_email(),
        now=NOW,
        allow_synthetic=True,
    )
    assert closed["blocking_gate"] == inspected["blocking_gate"]
    assert closed["blocking_gate"] != "OPERATIONAL_AUTHORIZATION_PENDING"
    assert closed["gmail_network_calls"] == 0
    assert closed["driver_status"] == "FAIL_CLOSED"
    monkeypatch.setattr("swingtrade.lane3a.gmail_driver.adr0019_accepted", lambda: True)
    monkeypatch.setattr(
        "swingtrade.lane3a.gmail_driver.load_mail_roles",
        _configured_roles,
    )
    monkeypatch.setattr(
        "swingtrade.lane3a.gmail_driver._OPERATIONAL",
        Path("missing-operational.json"),
    )
    missing_authority = run_attended_commissioning(
        expected_commit=source.commit,
        expected_tree=source.tree,
        custody=_custody(),
        https=InjectedHttps(),
        tokens=InjectedTokens(),
        email=_email(),
        now=NOW,
        allow_synthetic=True,
    )
    assert missing_authority["blocking_gate"] == "OPERATIONAL_AUTHORITY_ABSENT"
    assert missing_authority["gmail_network_calls"] == 0
    assert missing_authority["driver_status"] == "FAIL_CLOSED"


def _operational_file(path: Path, source: SourceIdentity, **overrides: object) -> Path:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding

    from swingtrade.lane3a.gmail_operational import (
        OPERATIONAL_DECISION,
        canonical_operational_payload,
        current_windows_sid,
    )

    payload: dict[str, object] = {
        "capability": "LANE3A_OPERATIONAL_COMMISSIONING",
        "decision": OPERATIONAL_DECISION,
        "authorized_commit": source.commit,
        "authorized_tree": source.tree,
        "campaign_id": DRIVER_CAMPAIGN,
        "expires_at": EXPIRES,
        "revoked": False,
        "custody_target": LANE3A_CUSTODY_TARGET,
        "oauth_enrollment_authorized": True,
        "custody_authorized": True,
        "windows_sid": current_windows_sid(),
    }
    payload.update(overrides)
    unsigned = dict(payload)
    unsigned.pop("signature", None)
    key = _test_operator_key()
    signature = key.sign(  # type: ignore[attr-defined]
        canonical_operational_payload(unsigned),
        padding.PKCS1v15(),
        hashes.SHA256(),
    )
    payload["signature"] = signature.hex()
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_missing_consent_and_oauth_opener_fail_closed(tmp_path: Path) -> None:
    from swingtrade.lane3a.gmail_driver import enroll_after_consent, execute_attended_chain
    from swingtrade.lane3a.gmail_https import oauth_commissioning_opener
    from swingtrade.lane3a.gmail_operational import load_operational_authority

    with pytest.raises(TradeCompletionRejected) as opener:
        oauth_commissioning_opener(adr_accepted=False)
    assert opener.value.code == "ADR0019_PROPOSED"
    with pytest.raises(TradeCompletionRejected) as accepted_only:
        oauth_commissioning_opener(adr_accepted=True)
    assert accepted_only.value.code == "OPERATIONAL_AUTHORITY_ABSENT"
    empty = Lane3ACredentialAdapter(MockLane3ACredentialPort())
    with pytest.raises(TradeCompletionRejected) as missing_authority:
        enroll_after_consent(
            custody=empty,
            https=InjectedHttps(),
            sender=SENDER,
            oauth=None,
            allow_synthetic=True,
        )
    assert missing_authority.value.code == "OPERATIONAL_AUTHORITY_ABSENT"
    source = _source()
    authority = load_operational_authority(
        _operational_file(tmp_path / "operational.json", source),
        source=source,
        now=NOW,
        campaign_id=DRIVER_CAMPAIGN,
    )
    with pytest.raises(TradeCompletionRejected) as consent:
        enroll_after_consent(
            custody=empty,
            https=InjectedHttps(),
            sender=SENDER,
            oauth=None,
            allow_synthetic=True,
            operational_authority=authority,
            source=source,
            now=NOW,
            campaign_id=DRIVER_CAMPAIGN,
        )
    assert consent.value.code == "GMAIL_OAUTH_LIVE_UNAUTHORIZED"
    with pytest.raises(TradeCompletionRejected) as attended_missing:
        execute_attended_chain(
            report={"broker_submissions": 0},
            custody=empty,
            https=InjectedHttps(),
            tokens=InjectedTokens(),
            email=_email(),
            now=NOW,
            oauth=None,
            allow_synthetic=True,
            budget_path=Path("unused-budget.json"),
            ledger_path=Path("unused-ledger.json"),
            grant_path=Path("unused-grant.json"),
            checkpoint_path=Path("unused-checkpoint.json"),
            operational_path=tmp_path / "absent-operational.json",
        )
    assert attended_missing.value.code == "OPERATIONAL_AUTHORITY_ABSENT"
    with pytest.raises(TradeCompletionRejected) as attended:
        execute_attended_chain(
            report={"broker_submissions": 0},
            custody=empty,
            https=InjectedHttps(),
            tokens=InjectedTokens(),
            email=_email(),
            now=NOW,
            oauth=None,
            allow_synthetic=True,
            budget_path=Path("unused-budget.json"),
            ledger_path=Path("unused-ledger.json"),
            grant_path=_grant_file(tmp_path / "grant.json", source),
            checkpoint_path=Path("unused-checkpoint.json"),
            operational_path=tmp_path / "operational.json",
        )
    assert attended.value.code == "GMAIL_OAUTH_LIVE_UNAUTHORIZED"


def test_mock_budget_cannot_bypass_durable_get_ceiling(tmp_path: Path) -> None:
    source = _source()
    https = InjectedHttps()
    https.messages["m1"] = {
        "id": "m1",
        "threadId": "thread-1",
        "labelIds": ["INBOX"],
        "raw": "cmF3LQ",
    }

    class NoopBudget:
        path = tmp_path / "noop.json"

        def consume_get(self) -> None:
            return None

        def consume_list(self) -> None:
            return None

    port = _live(https, FileReplyBudget(tmp_path / "unused.json"), source)
    port.reply_budget = NoopBudget()
    port.__post_init__()
    for _ in range(5):
        port.get_message("m1")
    with pytest.raises(TradeCompletionRejected) as sixth:
        port.get_message("m1")
    assert sixth.value.code == "BUDGET_EXHAUSTED"
    restarted = _live(https, FileReplyBudget(tmp_path / "noop.json"), source)
    with pytest.raises(TradeCompletionRejected) as restart:
        restarted.get_message("m1")
    assert restart.value.code == "BUDGET_EXHAUSTED"


def test_missing_receipt_wrong_reply_and_self_sent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import base64

    source = _source()
    monkeypatch.setattr(
        "swingtrade.lane3a.gmail_driver.load_mail_roles",
        lambda: (SENDER, SENDER, SENDER),
    )
    grant = _grant_file(tmp_path / "grant.json", source)
    https = InjectedHttps()
    https.send_payload = {"id": "", "threadId": "", "labelIds": []}
    missing = execute_acceptance_chain(
        report={"broker_submissions": 0},
        custody=_custody(),
        https=https,
        tokens=InjectedTokens(),
        email=_email(),
        now=NOW,
        allow_synthetic=True,
        budget_path=tmp_path / "budget-miss.json",
        ledger_path=tmp_path / "ledger-miss.json",
        grant_path=grant,
        campaign_id=CAMPAIGN,
        checkpoint_path=tmp_path / "checkpoint-miss.json",
        evidence_path=tmp_path / "acceptance-miss.json",
    )
    assert missing["driver_status"] in {
        "MISSING_RECEIPT",
        "SEND_UNKNOWN_REQUIRES_RECONCILIATION",
    }
    https.send_payload = {"id": "msg-1", "threadId": "thread-1", "labelIds": ["SENT"]}
    request = _raw()
    encoded_request = base64.urlsafe_b64encode(request).decode("ascii").rstrip("=")
    https.list_ids = ["sent-1"]
    https.messages["sent-1"] = {
        "id": "sent-1",
        "threadId": "thread-1",
        "labelIds": ["SENT"],
        "raw": encoded_request,
    }
    self_sent = execute_acceptance_chain(
        report={"broker_submissions": 0},
        custody=_custody(),
        https=https,
        tokens=InjectedTokens(),
        email=ApprovalEmail(
            subject="TRADE APPROVAL REQUIRED — AAPL — req-self",
            body="REQUEST_ID=req-self\nSOURCE_CONTENT_DIGEST=" + ("a" * 64) + "\n",
            recipient=RECIPIENT,
            reply_to=RECIPIENT,
            request_id="req-self",
            outgoing_message_id="out-self",
            body_digest="b" * 64,
        ),
        now=NOW,
        allow_synthetic=True,
        budget_path=tmp_path / "budget-self.json",
        ledger_path=tmp_path / "ledger-self.json",
        grant_path=grant,
        campaign_id=CAMPAIGN,
        checkpoint_path=tmp_path / "checkpoint-self.json",
        evidence_path=tmp_path / "acceptance-self.json",
    )
    assert self_sent["reply_count"] == 0
    assert self_sent["driver_status"] == "ORIGINAL_OUTBOUND_IGNORED"
    wrong = EmailMessage()
    wrong["From"] = SENDER
    wrong["To"] = RECIPIENT
    wrong["Subject"] = "Re: TRADE APPROVAL REQUIRED"
    wrong["Message-ID"] = "<wrong@example.invalid>"
    wrong["In-Reply-To"] = "<other@lane3a.invalid>"
    wrong.set_content("REQUEST_ID=other\nDECISION=APPROVE\n")
    encoded_wrong = base64.urlsafe_b64encode(wrong.as_bytes()).decode("ascii").rstrip("=")
    https.list_ids = ["wrong-1"]
    https.messages["wrong-1"] = {
        "id": "wrong-1",
        "threadId": "thread-1",
        "labelIds": ["INBOX"],
        "raw": encoded_wrong,
    }
    unmatched = execute_acceptance_chain(
        report={"broker_submissions": 0},
        custody=_custody(),
        https=https,
        tokens=InjectedTokens(),
        email=ApprovalEmail(
            subject="TRADE APPROVAL REQUIRED — AAPL — req-wrong",
            body="REQUEST_ID=req-wrong\nSOURCE_CONTENT_DIGEST=" + ("a" * 64) + "\n",
            recipient=RECIPIENT,
            reply_to=RECIPIENT,
            request_id="req-wrong",
            outgoing_message_id="out-wrong",
            body_digest="b" * 64,
        ),
        now=NOW,
        allow_synthetic=True,
        budget_path=tmp_path / "budget-wrong.json",
        ledger_path=tmp_path / "ledger-wrong.json",
        grant_path=grant,
        campaign_id=CAMPAIGN,
        checkpoint_path=tmp_path / "checkpoint-wrong.json",
        evidence_path=tmp_path / "acceptance-wrong.json",
    )
    assert unmatched["reply_count"] == 0
    assert unmatched["economic_approval_recorded"] is False


def test_windows_driver_entrypoint_reports_proposed_adr() -> None:
    import subprocess
    import sys

    inspected = inspect_commissioning_gates()
    completed = subprocess.run(
        [sys.executable, "scripts/lane3a_commissioning_driver.py"],
        cwd=Path(__file__).resolve().parents[2],
        check=False,
        capture_output=True,
        text=True,
        env={
            **__import__("os").environ,
            "PYTHONPATH": str(Path(__file__).resolve().parents[2] / "src"),
        },
    )
    assert completed.returncode == 2
    payload = json.loads(completed.stdout.strip().splitlines()[-1])
    assert payload["blocking_gate"] == inspected["blocking_gate"]
    assert payload["gmail_network_calls"] == 0
    assert payload["broker_submissions"] == 0
    powershell = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-File",
            ".\\scripts\\lane3a_commissioning_driver.ps1",
        ],
        cwd=Path(__file__).resolve().parents[2],
        check=False,
        capture_output=True,
        text=True,
    )
    # Dirty worktrees fail closed before the driver; a clean tree must exit 2.
    if "WORKTREE_DIRTY" in (powershell.stderr + powershell.stdout):
        assert powershell.returncode != 0
    else:
        assert powershell.returncode == 2
        assert str(inspected["blocking_gate"]) in powershell.stdout


CONFIGURED_MAILBOX = "commissioning@lane3a.test"
FUTURE_EXPIRY = 2_100_000_000


def _configured_roles() -> tuple[str, str, str]:
    return (CONFIGURED_MAILBOX, CONFIGURED_MAILBOX, CONFIGURED_MAILBOX)


def test_accepted_adr_clears_only_the_design_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    source = _source()
    monkeypatch.setattr("swingtrade.lane3a.gmail_driver.adr0019_accepted", lambda: True)
    monkeypatch.setattr(
        "swingtrade.lane3a.gmail_driver.load_mail_roles",
        lambda: (CONFIGURED_MAILBOX, CONFIGURED_MAILBOX, ""),
    )
    report = inspect_commissioning_gates(
        expected_commit=source.commit,
        expected_tree=source.tree,
    )
    assert report["adr0019_accepted"] is True
    assert report["blocking_gate"] == "SENDER_UNCONFIRMED"
    closed = run_attended_commissioning(
        expected_commit=source.commit,
        expected_tree=source.tree,
        custody=_custody(),
        https=InjectedHttps(),
        tokens=InjectedTokens(),
        email=_email(),
        now=NOW,
        allow_synthetic=True,
    )
    assert closed["blocking_gate"] == "SENDER_UNCONFIRMED"
    assert closed["gmail_network_calls"] == 0
    assert closed["driver_status"] == "FAIL_CLOSED"


def test_missing_stale_revoked_and_wrong_source_authority_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from swingtrade.lane3a.gmail_driver import write_source_bound_grants
    from swingtrade.lane3a.gmail_operational import (
        authenticate_operational_document,
        load_operational_authority,
    )

    source = _source()
    monkeypatch.setattr("swingtrade.lane3a.gmail_driver.adr0019_accepted", lambda: True)
    monkeypatch.setattr("swingtrade.lane3a.gmail_driver.load_mail_roles", _configured_roles)
    missing = tmp_path / "missing-operational.json"
    monkeypatch.setattr("swingtrade.lane3a.gmail_driver._OPERATIONAL", missing)
    monkeypatch.setattr("swingtrade.lane3a.gmail_driver._GRANT", tmp_path / "grant.json")
    _grant_file(tmp_path / "grant.json", source)
    absent = inspect_commissioning_gates(
        expected_commit=source.commit,
        expected_tree=source.tree,
    )
    assert absent["blocking_gate"] == "OPERATIONAL_AUTHORITY_ABSENT"
    closed = run_attended_commissioning(
        expected_commit=source.commit,
        expected_tree=source.tree,
        custody=_custody(),
        https=InjectedHttps(),
        tokens=InjectedTokens(),
        email=_email(),
        now=NOW,
        allow_synthetic=True,
    )
    assert closed["gmail_network_calls"] == 0
    assert closed["driver_status"] == "FAIL_CLOSED"
    stale = _operational_file(
        tmp_path / "stale.json",
        source,
        expires_at=1,
    )
    monkeypatch.setattr("swingtrade.lane3a.gmail_driver._OPERATIONAL", stale)
    assert inspect_commissioning_gates()["blocking_gate"] == "OPERATIONAL_AUTHORITY_EXPIRED"
    revoked = _operational_file(
        tmp_path / "revoked.json",
        source,
        revoked=True,
        expires_at=FUTURE_EXPIRY,
    )
    monkeypatch.setattr("swingtrade.lane3a.gmail_driver._OPERATIONAL", revoked)
    assert inspect_commissioning_gates()["blocking_gate"] == "OPERATIONAL_AUTHORITY_REVOKED"
    wrong = _operational_file(
        tmp_path / "wrong.json",
        source,
        authorized_commit="0" * 40,
        expires_at=FUTURE_EXPIRY,
    )
    monkeypatch.setattr("swingtrade.lane3a.gmail_driver._OPERATIONAL", wrong)
    assert inspect_commissioning_gates()["blocking_gate"] == "SOURCE_IDENTITY_MISMATCH"
    with pytest.raises(TradeCompletionRejected) as minted:
        authenticate_operational_document({"capability": "LANE3A_OPERATIONAL_COMMISSIONING"})
    assert minted.value.code == "OPERATIONAL_AUTHORITY_ABSENT"
    with pytest.raises(TradeCompletionRejected) as grants:
        write_source_bound_grants(
            tmp_path / "auto-grant.json",
            source=source,
            sender=CONFIGURED_MAILBOX,
            recipient=CONFIGURED_MAILBOX,
            now=NOW,
            campaign_id=DRIVER_CAMPAIGN,
        )
    assert grants.value.code == "OPERATIONAL_AUTHORITY_ABSENT"
    assert not (tmp_path / "auto-grant.json").is_file()
    effective = _operational_file(
        tmp_path / "effective.json",
        source,
        expires_at=FUTURE_EXPIRY,
    )
    loaded = load_operational_authority(
        effective,
        source=source,
        now=NOW,
        campaign_id=DRIVER_CAMPAIGN,
    )
    assert loaded.capability == "LANE3A_OPERATIONAL_COMMISSIONING"


def test_missing_grant_after_operational_authority_denies_provider_operations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from swingtrade.lane3a.gmail_driver import execute_attended_chain

    source = _source()
    monkeypatch.setattr("swingtrade.lane3a.gmail_driver.adr0019_accepted", lambda: True)
    monkeypatch.setattr("swingtrade.lane3a.gmail_driver.load_mail_roles", _configured_roles)
    operational = _operational_file(
        tmp_path / "operational.json",
        source,
        expires_at=FUTURE_EXPIRY,
    )
    monkeypatch.setattr("swingtrade.lane3a.gmail_driver._OPERATIONAL", operational)
    monkeypatch.setattr("swingtrade.lane3a.gmail_driver._GRANT", tmp_path / "absent-grant.json")
    report = inspect_commissioning_gates(
        expected_commit=source.commit,
        expected_tree=source.tree,
    )
    assert report["blocking_gate"] == "GRANT_ABSENT"
    https = InjectedHttps()
    with pytest.raises(TradeCompletionRejected) as missing:
        execute_attended_chain(
            report={"broker_submissions": 0},
            custody=_custody(),
            https=https,
            tokens=InjectedTokens(),
            email=_email(),
            now=NOW,
            oauth=None,
            allow_synthetic=True,
            budget_path=tmp_path / "budget.json",
            ledger_path=tmp_path / "ledger.json",
            grant_path=tmp_path / "absent-grant.json",
            checkpoint_path=tmp_path / "checkpoint.json",
            operational_path=operational,
        )
    assert missing.value.code == "GRANT_ABSENT"
    assert https.calls == []


def test_torn_send_ledger_fails_closed_and_preserves_unknown(tmp_path: Path) -> None:
    ledger_path = tmp_path / "attempts.json"
    ledger = FileSendLedger(ledger_path)
    ledger.save(
        {
            "out-drive": {
                "outgoing_message_id": "out-drive",
                "request_id": "req-drive",
                "outcome": "UNKNOWN",
                "provider_ack_id": None,
                "reason": "SEND_PENDING",
            }
        }
    )
    loaded = ledger.load()
    assert loaded["out-drive"]["outcome"] == "UNKNOWN"
    ledger_path.write_text("{torn", encoding="utf-8")
    with pytest.raises(TradeCompletionRejected) as torn:
        FileSendLedger(ledger_path).load()
    assert torn.value.code == "SEND_LEDGER_INVALID"
    restored = tmp_path / "restored.json"
    FileSendLedger(restored).save(loaded)
    restarted = FileSendLedger(restored).load()
    assert restarted["out-drive"]["outcome"] == "UNKNOWN"
    assert restarted["out-drive"]["reason"] == "SEND_PENDING"


def test_unsigned_copied_and_modified_authority_cannot_mint_proof(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from swingtrade.lane3a.gmail_operational import (
        OPERATIONAL_DECISION,
        TrustedOperationalAuthority,
        current_windows_sid,
        load_operational_authority,
        operational_authority_allowed,
    )

    source = _source()

    unsigned = tmp_path / "unsigned.json"
    unsigned.write_text(
        json.dumps(
            {
                "capability": "LANE3A_OPERATIONAL_COMMISSIONING",
                "decision": OPERATIONAL_DECISION,
                "authorized_commit": source.commit,
                "authorized_tree": source.tree,
                "campaign_id": DRIVER_CAMPAIGN,
                "expires_at": FUTURE_EXPIRY,
                "revoked": False,
                "custody_target": LANE3A_CUSTODY_TARGET,
                "oauth_enrollment_authorized": True,
                "custody_authorized": True,
                "windows_sid": current_windows_sid(),
                "signature": "",
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(TradeCompletionRejected) as unsigned_load:
        load_operational_authority(
            unsigned,
            source=source,
            now=NOW,
            campaign_id=DRIVER_CAMPAIGN,
        )
    assert unsigned_load.value.code == "OPERATIONAL_AUTHORITY_UNSIGNED"
    copied = tmp_path / "copied.json"
    copied.write_bytes(unsigned.read_bytes())
    with pytest.raises(TradeCompletionRejected) as copied_load:
        load_operational_authority(
            copied,
            source=source,
            now=NOW,
            campaign_id=DRIVER_CAMPAIGN,
        )
    assert copied_load.value.code == "OPERATIONAL_AUTHORITY_UNSIGNED"
    signed = _operational_file(
        tmp_path / "signed.json",
        source,
        expires_at=FUTURE_EXPIRY,
    )
    loaded = load_operational_authority(
        signed,
        source=source,
        now=NOW,
        campaign_id=DRIVER_CAMPAIGN,
    )
    assert operational_authority_allowed(loaded) is True
    tampered = json.loads(signed.read_text(encoding="utf-8"))
    tampered["expires_at"] = FUTURE_EXPIRY + 10
    modified = tmp_path / "modified.json"
    modified.write_text(json.dumps(tampered), encoding="utf-8")
    with pytest.raises(TradeCompletionRejected) as modified_load:
        load_operational_authority(
            modified,
            source=source,
            now=NOW,
            campaign_id=DRIVER_CAMPAIGN,
        )
    assert modified_load.value.code == "OPERATIONAL_AUTHORITY_SIGNATURE_INVALID"
    forged = TrustedOperationalAuthority(
        capability=loaded.capability,
        authorized_commit=loaded.authorized_commit,
        authorized_tree=loaded.authorized_tree,
        campaign_id=loaded.campaign_id,
        expires_at=loaded.expires_at,
        revoked=False,
        custody_target=loaded.custody_target,
        oauth_enrollment_authorized=True,
        custody_authorized=True,
        seal=loaded.seal,
        proof=loaded.proof,
    )
    assert operational_authority_allowed(forged) is False
    from swingtrade.alpaca_paper_grant import (
        PRODUCTION_PUBLIC_EXPONENT,
        PRODUCTION_PUBLIC_MODULUS,
    )

    assert PRODUCTION_PUBLIC_MODULUS is not None
    monkeypatch.setattr(
        "swingtrade.lane3a.gmail_operational._operator_public_identity",
        lambda: (PRODUCTION_PUBLIC_MODULUS, PRODUCTION_PUBLIC_EXPONENT),
    )
    with pytest.raises(TradeCompletionRejected) as production_root:
        load_operational_authority(
            signed,
            source=source,
            now=NOW,
            campaign_id=DRIVER_CAMPAIGN,
        )
    assert production_root.value.code == "OPERATIONAL_AUTHORITY_SIGNATURE_INVALID"


def test_world_writable_operational_file_fails_custody(
    tmp_path: Path,
) -> None:
    import subprocess

    from swingtrade.lane3a.gmail_operational import load_operational_authority

    source = _source()
    path = _operational_file(
        tmp_path / "world.json",
        source,
        expires_at=FUTURE_EXPIRY,
    )
    granted = subprocess.run(
        ["icacls", str(path), "/grant", "Everyone:(F)"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert granted.returncode == 0
    with pytest.raises(TradeCompletionRejected) as custody:
        load_operational_authority(
            path,
            source=source,
            now=NOW,
            campaign_id=DRIVER_CAMPAIGN,
        )
    assert custody.value.code == "OPERATIONAL_AUTHORITY_CUSTODY_REJECTED"
