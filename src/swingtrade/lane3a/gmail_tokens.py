"""Lane 3A token provider. Refresh material never appears in logs or repr."""

from __future__ import annotations

import json
from dataclasses import dataclass
from urllib.parse import urlencode

from swingtrade.group4_email.local_oauth_probe import (
    LocalOAuthProbeRejected,
    build_refresh_request,
)
from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.gmail_activation import require_activation
from swingtrade.lane3a.gmail_custody import Lane3ACredentialAdapter
from swingtrade.lane3a.gmail_grant import SourceIdentity
from swingtrade.lane3a.gmail_https import TOKEN_URL, HttpsTransport
from swingtrade.lane3a.gmail_oauth import require_granted_scopes


@dataclass
class Lane3ATokenProvider:
    """Refresh one access token from Lane 3A custody after activation."""

    custody: Lane3ACredentialAdapter
    https: HttpsTransport
    activation: object
    source: SourceIdentity
    campaign_id: str
    client_id: str
    client_secret: str | None = None
    _access_token: str = ""
    _scopes: tuple[str, ...] = ()

    def __repr__(self) -> str:
        return "Lane3ATokenProvider(redacted)"

    def access_token(self) -> str:
        self._refresh()
        if self._access_token == "":
            raise TradeCompletionRejected("CREDENTIAL_STORE_FAILURE")
        return self._access_token

    def granted_scopes(self) -> tuple[str, ...]:
        self._refresh()
        if self._scopes == ():
            raise TradeCompletionRejected("OAUTH_SCOPE_REJECTED")
        return self._scopes

    def _refresh(self) -> None:
        require_activation(self.activation, source=self.source, campaign_id=self.campaign_id)
        if self._access_token != "":
            return
        view = self.custody.retrieve()
        refresh = view.material().decode("ascii")
        try:
            token_request = build_refresh_request(
                refresh_token=refresh,
                client_id=self.client_id,
                client_secret=self.client_secret,
            )
        except LocalOAuthProbeRejected:
            raise TradeCompletionRejected("GMAIL_OAUTH_TOKEN_REJECTED") from None
        body = urlencode(dict(token_request.form)).encode("ascii")
        try:
            status, raw = self.https.exchange("POST", TOKEN_URL, body, None)
        except TimeoutError:
            raise TradeCompletionRejected("PROVIDER_TIMEOUT") from None
        if status != 200:
            raise TradeCompletionRejected("CREDENTIAL_STORE_FAILURE")
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise TradeCompletionRejected("CREDENTIAL_STORE_FAILURE") from None
        if type(payload) is not dict:
            raise TradeCompletionRejected("CREDENTIAL_STORE_FAILURE")
        token = payload.get("access_token")
        scope = payload.get("scope")
        if type(token) is not str or token.strip() == "":
            raise TradeCompletionRejected("CREDENTIAL_STORE_FAILURE")
        self._scopes = require_granted_scopes(scope)
        self._access_token = token
        del refresh
