"""Lane 3A custody, OAuth, and commissioning activation. Synthetic only."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from swingtrade.gmail_credential.identity import (
    CANONICAL_TARGET,
    CRED_PERSIST_SESSION,
    NATIVE_BACKEND_ENABLED,
)
from swingtrade.gmail_credential.secret import synthetic_fixture
from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.gate import (
    TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED,
    disable_offline_test_workflow,
    enable_offline_test_workflow,
)
from swingtrade.lane3a.gmail_activation import activate_commissioning, commissioning_active
from swingtrade.lane3a.gmail_authority import mailbox_hash
from swingtrade.lane3a.gmail_custody import (
    Lane3ACredentialAdapter,
    MockLane3ACredentialPort,
    NativeLane3ACredentialPort,
    classify_lane3a_target,
)
from swingtrade.lane3a.gmail_grant import (
    DISCOVERY_QUERY,
    LANE3A_CUSTODY_TARGET,
    READONLY_SCOPE,
    SEND_SCOPE,
    SourceIdentity,
)
from swingtrade.lane3a.gmail_https import TOKEN_URL, require_allowed_url
from swingtrade.lane3a.gmail_live import FailClosedTokenProvider, LiveGmailPort
from swingtrade.lane3a.gmail_native import (
    FakeNativeBindings,
    WindowsAdvapi32Bindings,
    open_windows_native_port,
)
from swingtrade.lane3a.gmail_oauth import (
    accept_lane3a_callback,
    build_lane3a_authorization_request,
    enroll_lane3a_refresh_token,
    prepare_lane3a_oauth,
    require_granted_scopes,
    require_oauth_authorization,
)
from swingtrade.lane3a.gmail_tokens import Lane3ATokenProvider
from tests.unit.lane3a_support import CAMPAIGN, EXPIRES, NOW, SENDER

SOURCE = SourceIdentity("commit-custody", "tree-custody")
SECRET = b"synthetic-refresh"


def setup_function() -> None:
    disable_offline_test_workflow()


def _adapter() -> tuple[Lane3ACredentialAdapter, MockLane3ACredentialPort]:
    port = MockLane3ACredentialPort()
    return Lane3ACredentialAdapter(port), port


def _grant_file(path: Path, **overrides: object) -> Path:
    send = {
        "capability": "GMAIL_SEND",
        "scope": SEND_SCOPE,
        "selector": "",
        "custody_target": LANE3A_CUSTODY_TARGET,
        "authorized_commit": SOURCE.commit,
        "authorized_tree": SOURCE.tree,
        "campaign_id": CAMPAIGN,
        "expires_at": EXPIRES,
        "revoked": False,
        "budget_limit": 1,
        "mailbox_hash": mailbox_hash(SENDER),
        "recipient_hash": mailbox_hash(SENDER),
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
    path.write_text(json.dumps({"grants": {"GMAIL_SEND": send, "GMAIL_REPLY_INTAKE": reply}}))
    return path


class TokenHttps:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.scope = f"{READONLY_SCOPE} {SEND_SCOPE}"
        self.mailbox = SENDER
        self.refresh = "synthetic-refresh"
        self.fail_status = 200

    def exchange(
        self,
        method: str,
        url: str,
        body: bytes = b"",
        bearer: str | None = None,
    ) -> tuple[int, bytes]:
        del body, bearer
        self.calls.append((method, url))
        if url == TOKEN_URL:
            if self.fail_status != 200:
                return self.fail_status, b"{}"
            return 200, json.dumps(
                {
                    "access_token": "synthetic-access",
                    "refresh_token": self.refresh,
                    "scope": self.scope,
                }
            ).encode("utf-8")
        if url.endswith("/profile"):
            return 200, json.dumps({"emailAddress": self.mailbox}).encode("utf-8")
        return 404, b"{}"


def test_fresh_authorized_custody_installation() -> None:
    adapter, port = _adapter()
    adapter.store(synthetic_fixture(SECRET))
    view = adapter.retrieve()
    assert view.material() == SECRET
    assert view.target == LANE3A_CUSTODY_TARGET
    assert "synthetic-refresh" not in repr(view)
    assert "synthetic-refresh" not in repr(adapter)
    assert port.live_allocation_count() == 0
    assert port.native_calls == 0


def test_existing_target_collision_and_no_implicit_overwrite() -> None:
    adapter, _port = _adapter()
    adapter.store(synthetic_fixture(SECRET))
    with pytest.raises(TradeCompletionRejected) as collision:
        adapter.store(synthetic_fixture(b"other-refresh"))
    assert collision.value.code == "collision"
    assert adapter.retrieve().material() == SECRET
    with pytest.raises(TradeCompletionRejected) as replace:
        adapter.replace(synthetic_fixture(b"other-refresh"))
    assert replace.value.code == "REPLACEMENT_UNAUTHORIZED"


def test_unauthorized_and_production_targets_are_rejected() -> None:
    adapter, port = _adapter()
    with pytest.raises(TradeCompletionRejected) as production:
        adapter.store(synthetic_fixture(SECRET), target=CANONICAL_TARGET)
    assert production.value.code == "PRODUCTION_CUSTODY_REUSE_DENIED"
    with pytest.raises(TradeCompletionRejected) as other:
        adapter.store(synthetic_fixture(SECRET), target="swing-trading/other")
    assert other.value.code == "target_rejected"
    with pytest.raises(TradeCompletionRejected) as case:
        adapter.retrieve(target="Swing-Trading/Lane3A/Gmail/Dev/Refresh-Token")
    assert case.value.code == "non_canonical_target"
    assert classify_lane3a_target(CANONICAL_TARGET) == "production_isolated"
    assert port.create_attempts == 0
    assert NATIVE_BACKEND_ENABLED is False


def test_invalid_persistence_missing_and_native_failures() -> None:
    adapter, port = _adapter()
    with pytest.raises(TradeCompletionRejected) as persist:
        adapter.store(synthetic_fixture(SECRET), persist=CRED_PERSIST_SESSION)
    assert persist.value.code == "unsupported_persistence"
    with pytest.raises(TradeCompletionRejected) as missing:
        adapter.retrieve()
    assert missing.value.code == "missing"
    port.operation_fault = "native_api_failure"
    with pytest.raises(TradeCompletionRejected) as native:
        adapter.store(synthetic_fixture(SECRET))
    assert native.value.code == "native_api_failure"
    port.operation_fault = "ambiguous_write"
    with pytest.raises(TradeCompletionRejected) as uncertain:
        adapter.store(synthetic_fixture(SECRET))
    assert uncertain.value.code == "ambiguous_write"
    assert port.create_attempts == 2


def test_interrupted_enrollment_does_not_retry_write() -> None:
    adapter, port = _adapter()
    port.operation_fault = "interrupted_write"
    with pytest.raises(TradeCompletionRejected) as interrupted:
        adapter.store(synthetic_fixture(SECRET))
    assert interrupted.value.code == "interrupted_write"
    assert port.create_attempts == 1
    assert adapter.present() is False


def test_native_port_uses_injected_boundary_and_refuses_real_windows() -> None:
    bindings = FakeNativeBindings()
    adapter = Lane3ACredentialAdapter(NativeLane3ACredentialPort(bindings))
    adapter.store(synthetic_fixture(SECRET))
    assert adapter.retrieve().material() == SECRET
    assert "write" in bindings.calls
    assert bindings.freed >= 1
    with pytest.raises(TradeCompletionRejected) as closed:
        NativeLane3ACredentialPort()
    assert closed.value.code == "NATIVE_CUSTODY_UNAUTHORIZED"
    with pytest.raises(TradeCompletionRejected) as real:
        WindowsAdvapi32Bindings()
    assert real.value.code == "NATIVE_CUSTODY_UNAUTHORIZED"
    with pytest.raises(TradeCompletionRejected) as opened:
        open_windows_native_port()
    assert opened.value.code == "NATIVE_CUSTODY_UNAUTHORIZED"
    bindings.read_fault = "incorrect_windows_user"
    with pytest.raises(TradeCompletionRejected) as user:
        adapter.retrieve()
    assert user.value.code == "incorrect_windows_user"
    bindings.read_fault = "corrupt"
    with pytest.raises(TradeCompletionRejected) as corrupt:
        adapter.retrieve()
    assert corrupt.value.code == "fail_closed"
    bindings.free_fault = True
    bindings.read_fault = None
    with pytest.raises(TradeCompletionRejected) as freed:
        adapter.retrieve()
    assert freed.value.code == "credential_free_failure"


def test_oauth_requests_both_scopes_and_rejects_partial_grants() -> None:
    prepared = prepare_lane3a_oauth(client_id="desktop-client", port=8765)
    request = build_lane3a_authorization_request(
        client_id="desktop-client",
        redirect_uri=prepared["redirect_uri"],
        state=prepared["state"],
        code_challenge=prepared["code_challenge"],
    )
    parameters = request["parameters"]
    assert isinstance(parameters, dict)
    assert parameters["scope"] == f"{READONLY_SCOPE} {SEND_SCOPE}"
    assert parameters["code_challenge_method"] == "S256"
    assert "include_granted_scopes" not in parameters
    assert parameters["access_type"] == "offline"
    assert parameters["prompt"] == "consent"
    require_granted_scopes(f"{SEND_SCOPE} {READONLY_SCOPE}")
    with pytest.raises(TradeCompletionRejected) as partial:
        require_granted_scopes(READONLY_SCOPE)
    assert partial.value.code == "OAUTH_SCOPE_REJECTED"
    with pytest.raises(TradeCompletionRejected) as extra:
        require_granted_scopes(f"{READONLY_SCOPE} {SEND_SCOPE} https://mail.google.com/")
    assert extra.value.code == "OAUTH_SCOPE_REJECTED"
    with pytest.raises(TradeCompletionRejected) as live:
        require_oauth_authorization(False)
    assert live.value.code == "GMAIL_OAUTH_LIVE_UNAUTHORIZED"
    code = accept_lane3a_callback(
        (("state", prepared["state"]), ("code", "auth-code")),
        prepared["state"],
    )
    assert code == "auth-code"
    with pytest.raises(TradeCompletionRejected) as state:
        accept_lane3a_callback((("state", "other"), ("code", "auth-code")), prepared["state"])
    assert state.value.code == "GMAIL_OAUTH_STATE_REJECTED"


def test_enrollment_stores_only_lane3a_custody_and_checks_mailbox() -> None:
    adapter, _port = _adapter()
    https = TokenHttps()
    result = enroll_lane3a_refresh_token(
        authorized=True,
        https=https,
        custody=adapter,
        client_id="desktop-client",
        code="auth-code",
        code_verifier="v" * 64,
        redirect_uri="http://127.0.0.1:8765/",
        expected_mailbox_hash=mailbox_hash(SENDER),
        client_secret="desktop-secret",
    )
    assert result["refresh_token_stored"] is True
    assert "desktop-secret" not in repr(result)
    assert result["custody_target"] == LANE3A_CUSTODY_TARGET
    assert adapter.retrieve().material() == SECRET
    https.mailbox = "other@example.invalid"
    other, _ = _adapter()
    with pytest.raises(TradeCompletionRejected) as wrong:
        enroll_lane3a_refresh_token(
            authorized=True,
            https=https,
            custody=other,
            client_id="desktop-client",
            code="auth-code",
            code_verifier="v" * 64,
            redirect_uri="http://127.0.0.1:8765/",
            expected_mailbox_hash=mailbox_hash(SENDER),
        )
    assert wrong.value.code == "WRONG_ACCOUNT"
    https.mailbox = SENDER
    https.scope = READONLY_SCOPE
    with pytest.raises(TradeCompletionRejected) as scopes:
        enroll_lane3a_refresh_token(
            authorized=True,
            https=https,
            custody=other,
            client_id="desktop-client",
            code="auth-code",
            code_verifier="v" * 64,
            redirect_uri="http://127.0.0.1:8765/",
            expected_mailbox_hash=mailbox_hash(SENDER),
        )
    assert scopes.value.code == "OAUTH_SCOPE_REJECTED"
    with pytest.raises(TradeCompletionRejected) as denied:
        enroll_lane3a_refresh_token(
            authorized=False,
            https=https,
            custody=other,
            client_id="desktop-client",
            code="auth-code",
            code_verifier="v" * 64,
            redirect_uri="http://127.0.0.1:8765/",
            expected_mailbox_hash=mailbox_hash(SENDER),
        )
    assert denied.value.code == "GMAIL_OAUTH_LIVE_UNAUTHORIZED"
    https.scope = f"{READONLY_SCOPE} {SEND_SCOPE}"
    https.refresh = ""
    missing, _ = _adapter()
    with pytest.raises(TradeCompletionRejected) as refresh:
        enroll_lane3a_refresh_token(
            authorized=True,
            https=https,
            custody=missing,
            client_id="desktop-client",
            code="auth-code",
            code_verifier="v" * 64,
            redirect_uri="http://127.0.0.1:8765/",
            expected_mailbox_hash=mailbox_hash(SENDER),
        )
    assert refresh.value.code == "GMAIL_OAUTH_REFRESH_TOKEN_ABSENT"
    assert missing.present() is False


def test_activation_requires_grants_custody_scopes_and_paper_only(tmp_path: Path) -> None:
    adapter, _port = _adapter()
    grant_path = _grant_file(tmp_path / "grant.json")
    with pytest.raises(TradeCompletionRejected) as missing:
        activate_commissioning(
            source=SOURCE,
            now=NOW,
            campaign_id=CAMPAIGN,
            grant_path=grant_path,
            custody=adapter,
            granted_scopes=(READONLY_SCOPE, SEND_SCOPE),
            mailbox_hash=mailbox_hash(SENDER),
            paper_only=True,
            broker_authorized=False,
        )
    assert missing.value.code == "CREDENTIAL_STORE_FAILURE"
    adapter.store(synthetic_fixture(SECRET))
    activation = activate_commissioning(
        source=SOURCE,
        now=NOW,
        campaign_id=CAMPAIGN,
        grant_path=grant_path,
        custody=adapter,
        granted_scopes=(READONLY_SCOPE, SEND_SCOPE),
        mailbox_hash=mailbox_hash(SENDER),
        paper_only=True,
        broker_authorized=False,
    )
    assert commissioning_active(activation) is True
    assert TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED is False
    enable_offline_test_workflow()
    assert commissioning_active(True) is False
    with pytest.raises(TradeCompletionRejected) as scopes:
        activate_commissioning(
            source=SOURCE,
            now=NOW,
            campaign_id=CAMPAIGN,
            grant_path=grant_path,
            custody=adapter,
            granted_scopes=(READONLY_SCOPE,),
            mailbox_hash=mailbox_hash(SENDER),
            paper_only=True,
            broker_authorized=False,
        )
    assert scopes.value.code == "OAUTH_SCOPE_REJECTED"
    with pytest.raises(TradeCompletionRejected) as broker:
        activate_commissioning(
            source=SOURCE,
            now=NOW,
            campaign_id=CAMPAIGN,
            grant_path=grant_path,
            custody=adapter,
            granted_scopes=(READONLY_SCOPE, SEND_SCOPE),
            mailbox_hash=mailbox_hash(SENDER),
            paper_only=True,
            broker_authorized=True,
        )
    assert broker.value.code == "BROKER_AUTHORIZATION_DENIED"
    with pytest.raises(TradeCompletionRejected) as source:
        activate_commissioning(
            source=SourceIdentity("other", SOURCE.tree),
            now=NOW,
            campaign_id=CAMPAIGN,
            grant_path=grant_path,
            custody=adapter,
            granted_scopes=(READONLY_SCOPE, SEND_SCOPE),
            mailbox_hash=mailbox_hash(SENDER),
            paper_only=True,
            broker_authorized=False,
        )
    assert source.value.code == "SOURCE_IDENTITY_MISMATCH"
    expired = _grant_file(tmp_path / "expired.json", expires_at=NOW)
    with pytest.raises(TradeCompletionRejected) as grant_expired:
        activate_commissioning(
            source=SOURCE,
            now=NOW,
            campaign_id=CAMPAIGN,
            grant_path=expired,
            custody=adapter,
            granted_scopes=(READONLY_SCOPE, SEND_SCOPE),
            mailbox_hash=mailbox_hash(SENDER),
            paper_only=True,
            broker_authorized=False,
        )
    assert grant_expired.value.code == "GRANT_EXPIRED"
    revoked = _grant_file(tmp_path / "revoked.json", revoked=True)
    with pytest.raises(TradeCompletionRejected) as grant_revoked:
        activate_commissioning(
            source=SOURCE,
            now=NOW,
            campaign_id=CAMPAIGN,
            grant_path=revoked,
            custody=adapter,
            granted_scopes=(READONLY_SCOPE, SEND_SCOPE),
            mailbox_hash=mailbox_hash(SENDER),
            paper_only=True,
            broker_authorized=False,
        )
    assert grant_revoked.value.code == "GRANT_REVOKED"


def test_token_provider_and_live_port_fail_closed_without_activation(tmp_path: Path) -> None:
    adapter, _port = _adapter()
    adapter.store(synthetic_fixture(SECRET))
    https = TokenHttps()
    provider = Lane3ATokenProvider(
        custody=adapter,
        https=https,
        activation=None,
        source=SOURCE,
        campaign_id=CAMPAIGN,
        client_id="desktop-client",
    )
    with pytest.raises(TradeCompletionRejected) as closed:
        provider.access_token()
    assert closed.value.code == "COMMISSIONING_UNAUTHORIZED"
    assert https.calls == []
    assert "synthetic-refresh" not in repr(provider)
    activation = activate_commissioning(
        source=SOURCE,
        now=NOW,
        campaign_id=CAMPAIGN,
        grant_path=_grant_file(tmp_path / "grant.json"),
        custody=adapter,
        granted_scopes=(READONLY_SCOPE, SEND_SCOPE),
        mailbox_hash=mailbox_hash(SENDER),
        paper_only=True,
        broker_authorized=False,
    )
    provider = Lane3ATokenProvider(
        custody=adapter,
        https=https,
        activation=activation,
        source=SOURCE,
        campaign_id=CAMPAIGN,
        client_id="desktop-client",
    )
    assert provider.access_token() == "synthetic-access"
    assert set(provider.granted_scopes()) == {READONLY_SCOPE, SEND_SCOPE}
    require_allowed_url("POST", TOKEN_URL)
    closed_tokens = FailClosedTokenProvider()
    with pytest.raises(TradeCompletionRejected) as creds:
        closed_tokens.access_token()
    assert creds.value.code == "CREDENTIAL_STORE_FAILURE"
    live = LiveGmailPort(
        https=https,
        tokens=closed_tokens,
        send_grant=None,
        reply_grant=None,
        source=SOURCE,
        campaign_id=CAMPAIGN,
        now=NOW,
        expected_recipient=SENDER,
        activation=None,
    )
    with pytest.raises(TradeCompletionRejected) as gated:
        live.send_raw(b"raw")
    assert gated.value.code == "TRADE_COMPLETION_EMAIL_WORKFLOW_DISABLED"
    assert live.network_calls == 0
