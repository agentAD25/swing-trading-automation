"""Restricted Gmail HTTPS boundary. Import does not open a socket."""

from __future__ import annotations

import json
import re
from typing import Protocol
from urllib.parse import quote

from swingtrade.lane3a.errors import TradeCompletionRejected

SEND_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"
PROFILE_URL = "https://gmail.googleapis.com/gmail/v1/users/me/profile"
MESSAGES_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages"
TOKEN_URL = "https://oauth2.googleapis.com/token"
_MESSAGE_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_MAX_RESPONSE = 1_048_576
_MAX_MIME = 524_288


class HttpsTransport(Protocol):
    def exchange(
        self,
        method: str,
        url: str,
        body: bytes = b"",
        bearer: str | None = None,
    ) -> tuple[int, bytes]:
        """Return one HTTP status and body. Timeouts raise TimeoutError."""


def require_allowed_url(method: str, url: str) -> None:
    if method == "POST" and url in {SEND_URL, TOKEN_URL}:
        return
    if method != "GET":
        raise TradeCompletionRejected("GMAIL_ENDPOINT_REJECTED")
    if url == PROFILE_URL:
        return
    if url.startswith(MESSAGES_URL + "?"):
        query = url[len(MESSAGES_URL) + 1 :]
        if query.startswith("maxResults=") and "&q=" in query and "pageToken=" not in query:
            return
        raise TradeCompletionRejected("GMAIL_ENDPOINT_REJECTED")
    prefix = MESSAGES_URL + "/"
    if url.startswith(prefix) and url.endswith("?format=raw"):
        provider_id = url[len(prefix) : -len("?format=raw")]
        if _MESSAGE_ID.fullmatch(provider_id) is not None:
            return
    raise TradeCompletionRejected("GMAIL_ENDPOINT_REJECTED")


def list_url(selector: str, limit: int) -> str:
    if type(selector) is not str or selector.strip() == "" or limit < 1 or limit > 5:
        raise TradeCompletionRejected("SELECTOR_REJECTED")
    return f"{MESSAGES_URL}?maxResults={limit}&q={quote(selector, safe='')}"


def message_url(provider_id: str) -> str:
    if _MESSAGE_ID.fullmatch(provider_id) is None:
        raise TradeCompletionRejected("PROVIDER_MESSAGE_ABSENT")
    return f"{MESSAGES_URL}/{provider_id}?format=raw"


def encode_raw_mime(raw_rfc822: bytes) -> bytes:
    import base64

    if type(raw_rfc822) is not bytes or raw_rfc822 == b"":
        raise TradeCompletionRejected("MIME_REJECTED")
    if len(raw_rfc822) > _MAX_MIME:
        raise TradeCompletionRejected("MIME_OVERSIZED")
    encoded = base64.urlsafe_b64encode(raw_rfc822).decode("ascii")
    return json.dumps({"raw": encoded}, separators=(",", ":")).encode("ascii")


def decode_raw_mime(payload: object) -> bytes:
    import base64

    if type(payload) is not str or payload == "":
        raise TradeCompletionRejected("PROVIDER_MESSAGE_ABSENT")
    padded = payload + "=" * (-len(payload) % 4)
    try:
        return base64.urlsafe_b64decode(padded.encode("ascii"))
    except (ValueError, UnicodeEncodeError):
        raise TradeCompletionRejected("PROVIDER_MESSAGE_ABSENT") from None


class RestrictedGmailHttps:
    """One exchange through an injected opener. Redirects and proxies are refused."""

    def __init__(self, opener: object) -> None:
        self._opener = opener

    def exchange(
        self,
        method: str,
        url: str,
        body: bytes = b"",
        bearer: str | None = None,
    ) -> tuple[int, bytes]:
        require_allowed_url(method, url)
        opener_open = getattr(self._opener, "open", None)
        if not callable(opener_open):
            raise TradeCompletionRejected("GMAIL_TRANSPORT_REJECTED")
        from urllib.request import Request

        request = Request(url, data=body if method == "POST" else None, method=method)
        if bearer is not None:
            request.add_header("Authorization", "Bearer " + bearer)
        if method == "POST" and url == TOKEN_URL:
            request.add_header("Content-Type", "application/x-www-form-urlencoded")
        elif method == "POST":
            request.add_header("Content-Type", "application/json")
        try:
            response = opener_open(request, timeout=30)
        except TimeoutError:
            raise
        except TradeCompletionRejected:
            raise
        except Exception as error:
            recovered = _http_error_body(error)
            if recovered is not None:
                return recovered
            if method == "POST":
                raise TradeCompletionRejected("PROVIDER_TIMEOUT") from None
            raise TradeCompletionRejected("GMAIL_TRANSPORT_REJECTED") from None
        try:
            status = int(response.status)
            raw = response.read(_MAX_RESPONSE + 1)
        finally:
            response.close()
        if type(raw) is not bytes or len(raw) > _MAX_RESPONSE:
            raise TradeCompletionRejected("GMAIL_RESPONSE_OVERSIZED")
        return status, raw


def default_live_opener(activation: object | None = None) -> object:
    """Build a TLS opener that ignores environment proxies and refuses redirects."""

    from swingtrade.lane3a.gate import TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED
    from swingtrade.lane3a.gmail_activation import commissioning_active

    if TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED is True:
        raise TradeCompletionRejected("FEATURE_GATE_CONSTANT_MUTATION_DENIED")
    if not commissioning_active(activation):
        raise TradeCompletionRejected("TRADE_COMPLETION_EMAIL_WORKFLOW_DISABLED")
    return _build_tls_opener()


def oauth_commissioning_opener(
    *,
    adr_accepted: object,
    operational_authority: object = None,
) -> object:
    """TLS opener for Desktop token exchange and profile verification only."""

    from swingtrade.lane3a.gate import TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED
    from swingtrade.lane3a.gmail_operational import operational_authority_allowed

    if TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED is True:
        raise TradeCompletionRejected("FEATURE_GATE_CONSTANT_MUTATION_DENIED")
    if adr_accepted is not True:
        raise TradeCompletionRejected("ADR0019_PROPOSED")
    if not operational_authority_allowed(operational_authority):
        raise TradeCompletionRejected("OPERATIONAL_AUTHORITY_ABSENT")
    return _build_tls_opener()


class OAuthOnlyHttps:
    """Restrict commissioning OAuth HTTPS to token and profile endpoints."""

    def __init__(self, inner: HttpsTransport) -> None:
        self._inner = inner

    def exchange(
        self,
        method: str,
        url: str,
        body: bytes = b"",
        bearer: str | None = None,
    ) -> tuple[int, bytes]:
        if url not in {TOKEN_URL, PROFILE_URL}:
            raise TradeCompletionRejected("GMAIL_ENDPOINT_REJECTED")
        return self._inner.exchange(method, url, body, bearer)


def _build_tls_opener() -> object:
    import ssl
    from http.client import HTTPResponse
    from urllib.request import (
        HTTPHandler,
        HTTPRedirectHandler,
        HTTPSHandler,
        ProxyHandler,
        Request,
        build_opener,
    )

    context = ssl.create_default_context()
    if context.check_hostname is not True or context.verify_mode != ssl.CERT_REQUIRED:
        raise TradeCompletionRejected("GMAIL_TRANSPORT_REJECTED")

    class _NoEnvironmentProxy(ProxyHandler):
        def __init__(self) -> None:
            super().__init__(proxies={})

    class _RefusePlain(HTTPHandler):
        def http_open(self, req: Request) -> HTTPResponse:
            del req
            raise TradeCompletionRejected("GMAIL_ENDPOINT_REJECTED")

    class _RefuseRedirect(HTTPRedirectHandler):
        def redirect_request(
            self,
            req: object,
            fp: object,
            code: int,
            msg: str,
            headers: object,
            newurl: str,
        ) -> None:
            del req, fp, code, msg, headers, newurl
            raise TradeCompletionRejected("GMAIL_REDIRECT_REJECTED")

    class _PinnedHttps(HTTPSHandler):
        def https_open(self, req: Request) -> HTTPResponse:
            allowed = (
                "https://gmail.googleapis.com/",
                "https://oauth2.googleapis.com/",
            )
            if not req.full_url.startswith(allowed):
                raise TradeCompletionRejected("GMAIL_ENDPOINT_REJECTED")
            return super().https_open(req)

    return build_opener(
        _NoEnvironmentProxy(),
        _RefusePlain(),
        _RefuseRedirect(),
        _PinnedHttps(context=context),
    )


def _http_error_body(error: Exception) -> tuple[int, bytes] | None:
    status = getattr(error, "code", None)
    reader = getattr(error, "read", None)
    if type(status) is not int or not callable(reader):
        return None
    raw = reader()
    if type(raw) is not bytes:
        return None
    return status, raw
