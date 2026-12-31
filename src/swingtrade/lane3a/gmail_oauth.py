"""Lane 3A Desktop OAuth shapes. Real consent stays unauthorized by default."""

from __future__ import annotations

import json
from urllib.parse import urlencode

from swingtrade.gmail_credential.secret import synthetic_fixture
from swingtrade.group4_email.local_oauth_probe import (
    LocalOAuthProbeRejected,
    build_token_request,
    loopback_redirect,
    new_oauth_state,
    new_pkce_verifier,
    pkce_s256_challenge,
    validate_callback,
    validate_redirect_uri,
)
from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.gmail_authority import mailbox_hash
from swingtrade.lane3a.gmail_custody import Lane3ACredentialAdapter
from swingtrade.lane3a.gmail_grant import FORBIDDEN_SCOPES, READONLY_SCOPE, SEND_SCOPE
from swingtrade.lane3a.gmail_https import PROFILE_URL, TOKEN_URL, HttpsTransport

LANE3A_SCOPES = (READONLY_SCOPE, SEND_SCOPE)
_AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"


def lane3a_scope_parameter() -> str:
    return " ".join(LANE3A_SCOPES)


def require_granted_scopes(scope: object) -> tuple[str, ...]:
    if type(scope) is not str or scope.strip() == "":
        raise TradeCompletionRejected("OAUTH_SCOPE_REJECTED")
    granted = tuple(part for part in scope.split(" ") if part)
    if any(item in FORBIDDEN_SCOPES for item in granted):
        raise TradeCompletionRejected("OAUTH_SCOPE_REJECTED")
    if set(granted) != set(LANE3A_SCOPES):
        raise TradeCompletionRejected("OAUTH_SCOPE_REJECTED")
    return granted


def build_lane3a_authorization_request(
    *,
    client_id: str,
    redirect_uri: str,
    state: str,
    code_challenge: str,
) -> dict[str, object]:
    if type(client_id) is not str or client_id == "":
        raise TradeCompletionRejected("GMAIL_OAUTH_TOKEN_REJECTED")
    return {
        "endpoint": _AUTH_ENDPOINT,
        "parameters": {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "scope": lane3a_scope_parameter(),
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            "state": state,
            "access_type": "offline",
            "prompt": "consent",
        },
    }


def prepare_lane3a_oauth(*, client_id: str, port: int) -> dict[str, str]:
    redirect_uri = loopback_redirect(port)
    validate_redirect_uri(redirect_uri, port)
    state = new_oauth_state()
    verifier = new_pkce_verifier()
    challenge = pkce_s256_challenge(verifier)
    request = build_lane3a_authorization_request(
        client_id=client_id,
        redirect_uri=redirect_uri,
        state=state,
        code_challenge=challenge,
    )
    return {
        "endpoint": str(request["endpoint"]),
        "redirect_uri": redirect_uri,
        "state": state,
        "code_verifier": verifier,
        "code_challenge": challenge,
        "scope": lane3a_scope_parameter(),
    }


def accept_lane3a_callback(pairs: object, expected_state: str) -> str:
    """Accept parse_qsl output. Shared StatsEdge validation still requires a tuple."""

    normalized: object = tuple(pairs) if type(pairs) is list else pairs
    try:
        return validate_callback(normalized, expected_state)
    except Exception as error:
        code = getattr(error, "code", "GMAIL_OAUTH_CALLBACK_REJECTED")
        raise TradeCompletionRejected(str(code)) from None


def require_oauth_authorization(authorized: object) -> None:
    if authorized is not True:
        raise TradeCompletionRejected("GMAIL_OAUTH_LIVE_UNAUTHORIZED")


def enroll_lane3a_refresh_token(
    *,
    authorized: object,
    https: HttpsTransport,
    custody: Lane3ACredentialAdapter,
    client_id: str,
    code: str,
    code_verifier: str,
    redirect_uri: str,
    expected_mailbox_hash: str,
    client_secret: str | None = None,
) -> dict[str, object]:
    """Exchange one code and store the refresh token in Lane 3A custody only."""

    require_oauth_authorization(authorized)
    if type(client_id) is not str or client_id == "":
        raise TradeCompletionRejected("GMAIL_OAUTH_TOKEN_REJECTED")
    try:
        token_request = build_token_request(
            code=code,
            code_verifier=code_verifier,
            client_id=client_id,
            redirect_uri=redirect_uri,
            client_secret=client_secret,
        )
    except LocalOAuthProbeRejected:
        raise TradeCompletionRejected("GMAIL_OAUTH_TOKEN_REJECTED") from None
    body = urlencode(dict(token_request.form)).encode("ascii")
    try:
        status, raw = https.exchange("POST", TOKEN_URL, body, None)
    except TimeoutError:
        raise TradeCompletionRejected("PROVIDER_TIMEOUT") from None
    if status != 200:
        raise TradeCompletionRejected("GMAIL_OAUTH_TOKEN_REJECTED")
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise TradeCompletionRejected("GMAIL_OAUTH_TOKEN_REJECTED") from None
    if type(payload) is not dict:
        raise TradeCompletionRejected("GMAIL_OAUTH_TOKEN_REJECTED")
    scopes = require_granted_scopes(payload.get("scope"))
    refresh = payload.get("refresh_token")
    access = payload.get("access_token")
    if type(refresh) is not str or refresh.strip() == "":
        raise TradeCompletionRejected("GMAIL_OAUTH_REFRESH_TOKEN_ABSENT")
    if type(access) is not str or access.strip() == "":
        raise TradeCompletionRejected("GMAIL_OAUTH_TOKEN_REJECTED")
    profile_status, profile_raw = https.exchange("GET", PROFILE_URL, b"", access)
    if profile_status != 200:
        raise TradeCompletionRejected("MAILBOX_IDENTITY_REJECTED")
    try:
        profile = json.loads(profile_raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise TradeCompletionRejected("MAILBOX_IDENTITY_REJECTED") from None
    if type(profile) is not dict:
        raise TradeCompletionRejected("MAILBOX_IDENTITY_REJECTED")
    email_address = str(profile.get("emailAddress", "")).strip().lower()
    observed = mailbox_hash(email_address)
    if observed != expected_mailbox_hash:
        raise TradeCompletionRejected("WRONG_ACCOUNT")
    custody.store(synthetic_fixture(refresh.encode("ascii")))
    return {
        "custody_target": custody.retrieve().target,
        "mailbox_hash": observed,
        "granted_scopes": list(scopes),
        "refresh_token_stored": True,
    }
