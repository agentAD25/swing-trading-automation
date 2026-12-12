"""Offline tests for the attended Windows Gmail profile command."""

from __future__ import annotations

import ast
import hashlib
import importlib
import json
import socket
from collections.abc import Mapping
from pathlib import Path
from types import SimpleNamespace
from urllib import error as urllib_error
from urllib import request as urllib_request
from urllib.parse import parse_qsl

import pytest

import swingtrade.gmail_local_connect as connect
from swingtrade.gmail_local_connect import (
    LocalOAuthProbeEvidence,
    LocalOAuthProbeRejected,
    LoopbackListener,
    ProfileTransport,
    desktop_client_from_document,
    desktop_client_from_json_text,
    run_offline_profile_shape,
)
from swingtrade.group4_email.local_oauth_probe import (
    DesktopClientConfig,
    build_profile_request,
    pkce_s256_challenge,
    run_attended_profile_probe,
)

METADATA = "https://www.googleapis.com/auth/gmail.metadata"
AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
LEGACY_AUTH = "https://accounts.google.com/o/oauth2/auth"
TOKEN = "https://oauth2.googleapis.com/token"
PROFILE = "https://gmail.googleapis.com/gmail/v1/users/me/profile"
CLIENT_ID = "synthetic-desktop-client"
EMAIL = "shape-check@example.invalid"
ACCESS = "synthetic-access-token"
REFRESH = "synthetic-refresh-token"
SECRET = "synthetic-client-secret-value"
MODULE = Path("src/swingtrade/gmail_local_connect.py")
_BLOBS = {
    "src/swingtrade/group4_email/local_oauth_probe.py": (
        "2160891b111c215ee6a5868fbd84b190e2b24026"
    ),
    "tests/group4_email/test_local_oauth_probe.py": ("e5c1a5479cde3bb896d3b90a876392a1db2319ed"),
    "tests/group4_email/test_attacks.py": "0997ba2237e8d0643061ec65e9a8032380abb611",
}


class Boundary:
    """Injected clock, listener, browser, and HTTP boundary."""

    def __init__(self) -> None:
        self.port = 43123
        self.closed = 0
        self.binds = 0
        self.waits: list[int] = []
        self.opens: list[object] = []
        self.posts: list[tuple[str, dict[str, str]]] = []
        self.gets: list[tuple[str, bytes]] = []
        self.mode = "ok"
        self.token_status = 200
        self.token_body: dict[str, object] = {
            "access_token": ACCESS,
            "refresh_token": REFRESH,
            "scope": METADATA,
            "token_type": "Bearer",
        }
        self.profile_body: dict[str, object] = {
            "emailAddress": EMAIL,
            "messagesTotal": 3,
            "threadsTotal": 2,
            "historyId": "history-shape",
        }

    def bind(self) -> int:
        self.binds += 1
        if self.mode == "bind-fail":
            raise RuntimeError("listener")
        return self.port

    def close(self) -> None:
        self.closed += 1

    def wait(self, timeout_seconds: int) -> tuple[tuple[str, str], ...] | None:
        self.waits.append(timeout_seconds)
        if self.mode == "timeout":
            return None
        if self.mode == "cancel":
            raise KeyboardInterrupt
        if self.mode == "listener-fail":
            raise RuntimeError("listener")
        state = dict(self.opens[-1].parameters)["state"]  # type: ignore[attr-defined]
        if self.mode == "mismatch":
            return (("state", "other-state"), ("code", "synthetic-code"))
        if self.mode == "missing-state":
            return (("code", "synthetic-code"),)
        if self.mode == "duplicate-state":
            return (("state", state), ("state", state), ("code", "synthetic-code"))
        if self.mode == "missing-code":
            return (("state", state),)
        if self.mode == "duplicate-code":
            return (("state", state), ("code", "one"), ("code", "two"))
        if self.mode == "oauth-error":
            return (("error", "access_denied"), ("state", state))
        return (("state", state), ("code", "synthetic-code"))

    def monotonic(self) -> float:
        return 0.0

    def open(self, request: object) -> None:
        self.opens.append(request)
        if self.mode == "browser":
            raise RuntimeError("browser")

    def post_form(self, endpoint: str, form: Mapping[str, str]) -> Mapping[str, object]:
        self.posts.append((endpoint, dict(form)))
        return {"status": self.token_status, "body": self.token_body}

    def get_profile(self, endpoint: str, body: bytes) -> Mapping[str, object]:
        self.gets.append((endpoint, body))
        return {"status": 200, "body": self.profile_body}


class _Sock:
    def __init__(self, host: str = "127.0.0.1", port: int = 54321) -> None:
        self.host = host
        self.port = port
        self.bound: tuple[str, int] | None = None
        self.listening = 0
        self.timeout: float | None = None
        self.closed = False
        self.accept_result: tuple[object, tuple[object, ...]] | None = None
        self.accept_error: BaseException | None = None

    def bind(self, address: tuple[str, int]) -> None:
        self.bound = address

    def listen(self, backlog: int) -> None:
        self.listening = backlog

    def getsockname(self) -> tuple[str, int]:
        return (self.host, self.port)

    def settimeout(self, value: float | None) -> None:
        self.timeout = value

    def accept(self) -> tuple[object, tuple[object, ...]]:
        if self.accept_error is not None:
            raise self.accept_error
        assert self.accept_result is not None
        return self.accept_result

    def close(self) -> None:
        self.closed = True


class _Conn:
    def __init__(self, payload: bytes) -> None:
        self.payload = payload
        self.sent = b""
        self.closed = False

    def recv(self, bufsize: int) -> bytes:
        piece = self.payload[:bufsize]
        self.payload = self.payload[bufsize:]
        return piece

    def sendall(self, data: bytes) -> None:
        self.sent += data

    def close(self) -> None:
        self.closed = True


def _client(**installed: object) -> DesktopClientConfig:
    body: dict[str, object] = {"client_id": CLIENT_ID}
    body.update(installed)
    return desktop_client_from_document({"installed": body})


def _run(boundary: Boundary | None = None, **installed: object) -> LocalOAuthProbeEvidence:
    probe = boundary or Boundary()
    return run_offline_profile_shape(_client(**installed), probe, probe, probe, probe)


def _reject(callback: object) -> LocalOAuthProbeRejected:
    with pytest.raises(LocalOAuthProbeRejected) as caught:
        callback()  # type: ignore[operator]
    return caught.value


def _blob(path: str) -> str:
    raw = Path(path).read_bytes()
    prefix = b"blob " + str(len(raw)).encode("ascii") + b"\0"
    return hashlib.sha1(prefix + raw).hexdigest()


def _executable(nodes: list[ast.stmt]) -> list[ast.stmt]:
    return [node for node in nodes if not isinstance(node, ast.Expr)]


def test_import_and_discovery_are_inert(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("socket")

    monkeypatch.setattr(socket, "socket", boom)
    monkeypatch.setattr(urllib_request, "urlopen", boom)
    reloaded = importlib.reload(connect)

    assert reloaded.run_local_windows_profile_proof is not None


def test_suite_does_not_call_the_live_command() -> None:
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            name = func.id if isinstance(node.func, ast.Name) else getattr(func, "attr", "")
            assert name != "run_local_windows_profile_proof"


def test_non_windows_refusal_precedes_socket_import() -> None:
    tree = ast.parse(MODULE.read_text(encoding="utf-8"))
    function = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "run_local_windows_profile_proof"
    )
    body = _executable(function.body)
    imported = {
        alias.name for node in tree.body if isinstance(node, ast.Import) for alias in node.names
    }
    imported_from = {node.module for node in tree.body if isinstance(node, ast.ImportFrom)}

    assert isinstance(body[0], ast.If)
    assert any(isinstance(node, ast.Raise) for node in ast.walk(body[0]))
    assert all(not isinstance(node, (ast.Import, ast.ImportFrom)) for node in body[0].body)
    assert any(isinstance(node, ast.Import) for node in body[1:])
    assert "socket" not in imported
    assert "webbrowser" not in imported
    assert imported_from.isdisjoint({"socket", "webbrowser", "urllib.request", "urllib.error"})


def test_explicit_attended_invocation_is_under_main() -> None:
    tree = ast.parse(MODULE.read_text(encoding="utf-8"))
    guards = [
        node
        for node in tree.body
        if isinstance(node, ast.If) and ast.dump(node.test).find("__main__") >= 0
    ]
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "run_local_windows_profile_proof"
    ]

    assert len(guards) == 1
    assert len(calls) == 1
    assert calls[0] in list(ast.walk(guards[0]))
    missing = _reject(lambda: connect._path_argument(["prog"]))
    assert missing.code == "GMAIL_OAUTH_TOKEN_REJECTED"


def test_invalid_or_missing_client_configuration() -> None:
    missing = _reject(lambda: desktop_client_from_document({}))
    web = _reject(lambda: desktop_client_from_document({"web": {"client_id": CLIENT_ID}}))
    broken = _reject(lambda: desktop_client_from_json_text("{"))
    empty = _reject(lambda: desktop_client_from_json_text(""))
    custody = _reject(
        lambda: desktop_client_from_document(
            {"installed": {"client_id": CLIENT_ID, "refresh_token": SECRET}}
        )
    )

    assert missing.code == "GMAIL_OAUTH_TOKEN_PRE_EXCHANGE_REJECTED"
    assert web.code == "GMAIL_OAUTH_TOKEN_PRE_EXCHANGE_REJECTED"
    assert broken.code == "GMAIL_OAUTH_TOKEN_PRE_EXCHANGE_REJECTED"
    assert empty.code == "GMAIL_OAUTH_TOKEN_PRE_EXCHANGE_REJECTED"
    assert custody.code == "GMAIL_OAUTH_TOKEN_PRE_EXCHANGE_REJECTED"
    assert SECRET not in f"{custody} {custody!r}"


def test_desktop_client_validation_forces_loopback_metadata() -> None:
    client = _client()
    enabled = _reject(
        lambda: desktop_client_from_document(
            {"installed": {"client_id": CLIENT_ID, "network_permitted": True}}
        )
    )

    assert client.client_type == "installed"
    assert client.network_permitted is False
    assert client.scopes == (METADATA,)
    assert client.redirect_host == "127.0.0.1"
    assert client.redirect_path == "/"
    assert enabled.code == "GMAIL_OAUTH_LIVE_UNAUTHORIZED"
    assert SECRET not in repr(_client(client_secret=SECRET))


def test_loopback_bind_uses_an_ephemeral_port() -> None:
    sock = _Sock()
    listener = LoopbackListener(lambda: sock)
    port = listener.bind()

    assert sock.bound == ("127.0.0.1", 0)
    assert sock.listening == 1
    assert port == 54321


def test_callback_wait_is_capped_at_120_seconds() -> None:
    sock = _Sock()
    sock.accept_error = TimeoutError
    listener = LoopbackListener(lambda: sock)
    listener.bind()

    assert listener.wait(120) is None
    assert sock.timeout == 120
    assert listener.wait(180) is None
    assert sock.timeout == 120


def test_listener_closes_on_success_and_failure() -> None:
    success = Boundary()
    evidence = _run(success)
    failed = Boundary()
    failed.mode = "timeout"
    error = _reject(lambda: _run(failed))
    failed_closed = Boundary()
    failed_closed.mode = "bind-fail"
    bind_error = _reject(lambda: _run(failed_closed))

    assert evidence.content_retained is False
    assert success.closed == 1
    assert error.code == "GMAIL_OAUTH_CALLBACK_REJECTED"
    assert bind_error.code == "GMAIL_OAUTH_REDIRECT_REJECTED"
    assert failed.closed == 1
    assert failed_closed.closed == 1


def test_browser_launch_failure_closes_the_listener() -> None:
    boundary = Boundary()
    boundary.mode = "browser"
    error = _reject(lambda: _run(boundary))

    assert error.code == "GMAIL_OAUTH_CALLBACK_REJECTED"
    assert boundary.closed == 1
    assert boundary.posts == []


def test_operator_cancellation_closes_the_listener() -> None:
    boundary = Boundary()
    boundary.mode = "cancel"

    with pytest.raises(KeyboardInterrupt):
        _run(boundary)

    assert boundary.closed == 1
    assert boundary.posts == []


def test_pkce_helpers_are_reused_not_duplicated() -> None:
    boundary = Boundary()
    _run(boundary)
    verifier = boundary.posts[0][1]["code_verifier"]
    challenge = dict(boundary.opens[0].parameters)["code_challenge"]  # type: ignore[attr-defined]
    source = MODULE.read_text(encoding="utf-8")

    assert challenge == pkce_s256_challenge(verifier)
    assert "def pkce_s256_challenge" not in source
    assert "import hashlib" not in source
    assert "def new_oauth_state" not in source


def test_state_and_verifier_are_fresh() -> None:
    first = Boundary()
    second = Boundary()
    _run(first)
    _run(second)

    assert dict(first.opens[0].parameters)["state"] != dict(second.opens[0].parameters)["state"]  # type: ignore[attr-defined]
    assert first.posts[0][1]["code_verifier"] != second.posts[0][1]["code_verifier"]


@pytest.mark.parametrize(
    ("mode", "code"),
    [
        ("mismatch", "GMAIL_OAUTH_STATE_REJECTED"),
        ("missing-state", "GMAIL_OAUTH_STATE_REJECTED"),
        ("duplicate-state", "GMAIL_OAUTH_STATE_REJECTED"),
        ("missing-code", "GMAIL_OAUTH_CALLBACK_REJECTED"),
        ("duplicate-code", "GMAIL_OAUTH_CALLBACK_REJECTED"),
        ("oauth-error", "GMAIL_OAUTH_CALLBACK_REJECTED"),
    ],
)
def test_callback_failures_stop_before_token_exchange(mode: str, code: str) -> None:
    boundary = Boundary()
    boundary.mode = mode
    error = _reject(lambda: _run(boundary))

    assert error.code == code
    assert boundary.posts == []
    assert SECRET not in f"{error} {error!r}"


def test_wrong_callback_uri_is_rejected() -> None:
    accepted = _client(redirect_uris=["http://localhost/"])
    public = _reject(lambda: _client(redirect_uris=["https://example.invalid/callback"]))
    sock = _Sock()
    listener = LoopbackListener(lambda: sock)
    listener.bind()
    connection = _Conn(b"GET /callback?code=synthetic&state=synthetic HTTP/1.1\r\n\r\n")
    sock.accept_result = (connection, ("127.0.0.1", 9))
    path_error = _reject(lambda: listener.wait(120))

    assert accepted.redirect_host == "127.0.0.1"
    assert accepted.redirect_path == "/"
    assert public.code == "GMAIL_OAUTH_REDIRECT_REJECTED"
    assert path_error.code == "GMAIL_OAUTH_REDIRECT_REJECTED"
    assert b"synthetic" not in connection.sent


@pytest.mark.parametrize(
    "redirect",
    [
        "http://127.0.0.1",
        "http://127.0.0.1/",
        "http://127.0.0.1:43123/",
        "http://localhost",
        "http://localhost/",
    ],
)
def test_approved_redirect_declarations_stay_on_loopback(redirect: str) -> None:
    client = _client(redirect_uris=[redirect])

    assert client.redirect_host == "127.0.0.1"
    assert client.redirect_path == "/"
    assert client.network_permitted is False


@pytest.mark.parametrize("auth_uri", [AUTH, LEGACY_AUTH])
def test_approved_auth_declarations_do_not_change_runtime_endpoint(auth_uri: str) -> None:
    boundary = Boundary()
    evidence = _run(boundary, auth_uri=auth_uri, redirect_uris=["http://127.0.0.1/"])
    opened = boundary.opens[0]
    parameters = dict(opened.parameters)  # type: ignore[attr-defined]

    assert evidence.profile_result == "GMAIL_OAUTH_PROFILE_SHAPE_PASS"
    assert opened.endpoint == AUTH
    assert parameters["redirect_uri"] == "http://127.0.0.1:43123/"
    assert parameters["scope"] == METADATA
    assert boundary.posts[0][0] == TOKEN
    assert boundary.gets == [(PROFILE, b"")]
    assert auth_uri == LEGACY_AUTH or opened.endpoint == auth_uri
    assert LEGACY_AUTH not in opened.endpoint


def test_google_desktop_declarations_remain_metadata_loopback() -> None:
    boundary = Boundary()
    client = _client(
        client_secret=SECRET,
        project_id="synthetic-project",
        auth_provider_x509_cert_url="https://www.googleapis.com/oauth2/v1/certs",
        auth_uri=LEGACY_AUTH,
        token_uri=TOKEN,
        redirect_uris=["http://localhost", "http://localhost/", "http://127.0.0.1/"],
    )
    evidence = run_offline_profile_shape(client, boundary, boundary, boundary, boundary)
    opened = boundary.opens[0]
    parameters = dict(opened.parameters)  # type: ignore[attr-defined]
    form = boundary.posts[0][1]

    assert client.client_type == "installed"
    assert client.redirect_host == "127.0.0.1"
    assert client.redirect_path == "/"
    assert client.scopes == (METADATA,)
    assert client.network_permitted is False
    assert evidence.profile_result == "GMAIL_OAUTH_PROFILE_SHAPE_PASS"
    assert evidence.content_retained is False
    assert opened.endpoint == AUTH
    assert parameters["redirect_uri"] == "http://127.0.0.1:43123/"
    assert parameters["scope"] == METADATA
    assert "client_secret" not in parameters
    assert boundary.posts[0][0] == TOKEN
    assert set(form) == {"grant_type", "code", "code_verifier", "client_id", "redirect_uri"}
    assert "client_secret" not in form
    assert "refresh_token" not in form
    assert "access_token" not in form
    assert SECRET not in repr(client)
    assert SECRET not in repr(opened)
    assert SECRET not in repr(evidence)
    assert boundary.gets == [(PROFILE, b"")]


@pytest.mark.parametrize(
    "redirect",
    [
        "http://localhost:80",
        "http://localhost:80/",
        "http://localhost/callback",
        "http://localhost/callback/",
        "https://localhost",
        "https://localhost/",
        "http://localhost.example/",
        "http://localhost.example",
        "http://evil.localhost/",
        "http://userinfo@localhost/",
        "http://localhost/?query=1",
        "http://localhost?query=1",
        "http://localhost/#fragment",
        "http://localhost#fragment",
        "http://127.0.0.1/callback",
        "http://127.0.0.1:80/extra",
        "https://example.invalid/callback",
        "urn:ietf:wg:oauth:2.0:oob",
        "http://0.0.0.0/",
        "http://[::1]/",
        "not a uri",
    ],
)
def test_unapproved_redirect_declarations_are_rejected(redirect: str) -> None:
    error = _reject(lambda: _client(redirect_uris=[redirect]))

    assert error.code == "GMAIL_OAUTH_REDIRECT_REJECTED"
    assert redirect not in f"{error} {error!r}"


def test_mixed_redirect_list_rejects_one_unapproved_entry() -> None:
    error = _reject(lambda: _client(redirect_uris=["http://localhost", "http://localhost:1/"]))

    assert error.code == "GMAIL_OAUTH_REDIRECT_REJECTED"


@pytest.mark.parametrize(
    "auth_uri",
    [
        "https://accounts.google.com/o/oauth2/authorize",
        "https://accounts.google.com/o/oauth2/v2/authorize",
        "https://accounts.google.com/o/oauth2/v3/auth",
        "https://accounts.google.com/o/oauth2/auth/",
        "https://accounts.google.com/o/oauth2/v2/auth/",
        "https://accounts.google.com/o/oauth2/auth?query=1",
        "https://accounts.google.com/o/oauth2/v2/auth?query=1",
        "https://accounts.google.com/o/oauth2/auth#fragment",
        "https://accounts.google.com/o/oauth2/v2/auth#fragment",
        "http://accounts.google.com/o/oauth2/auth",
        "https://evil.example/o/oauth2/auth",
        "https://accounts.google.com/o/oauth2/auth.invalid",
    ],
)
def test_unapproved_auth_declarations_are_rejected(auth_uri: str) -> None:
    error = _reject(lambda: _client(auth_uri=auth_uri))

    assert error.code == "GMAIL_OAUTH_ENDPOINT_REJECTED"
    assert auth_uri not in f"{error} {error!r}"


@pytest.mark.parametrize(
    "token_uri",
    [
        "https://oauth2.googleapis.com/token/extra",
        "https://oauth2.googleapis.com/token?query=1",
        "https://www.googleapis.com/oauth2/v4/token",
        "https://example.invalid/token",
    ],
)
def test_unapproved_token_declarations_are_rejected(token_uri: str) -> None:
    error = _reject(lambda: _client(token_uri=token_uri, auth_uri=LEGACY_AUTH))

    assert error.code == "GMAIL_OAUTH_ENDPOINT_REJECTED"
    assert token_uri not in f"{error} {error!r}"


def test_declaration_compat_preserves_fail_closed_client_rules() -> None:
    web = _reject(lambda: desktop_client_from_document({"web": {"client_id": CLIENT_ID}}))
    missing = _reject(lambda: desktop_client_from_document({"installed": {}}))
    broken = _reject(lambda: desktop_client_from_json_text("{"))
    secret_type = _reject(lambda: _client(client_secret=1, redirect_uris=["http://localhost"]))
    custody = _reject(
        lambda: _client(
            refresh_token=REFRESH,
            auth_uri=LEGACY_AUTH,
            redirect_uris=["http://localhost"],
        )
    )
    offline = _reject(lambda: _client(access_type="offline", prompt="consent"))
    enabled = _reject(lambda: _client(network_permitted=True))

    assert web.code == "GMAIL_OAUTH_TOKEN_PRE_EXCHANGE_REJECTED"
    assert missing.code == "GMAIL_OAUTH_TOKEN_PRE_EXCHANGE_REJECTED"
    assert broken.code == "GMAIL_OAUTH_TOKEN_PRE_EXCHANGE_REJECTED"
    assert secret_type.code == "GMAIL_OAUTH_TOKEN_PRE_EXCHANGE_REJECTED"
    assert custody.code == "GMAIL_OAUTH_TOKEN_PRE_EXCHANGE_REJECTED"
    assert offline.code == "GMAIL_OAUTH_SCOPE_REJECTED"
    assert enabled.code == "GMAIL_OAUTH_LIVE_UNAUTHORIZED"
    assert SECRET not in f"{custody} {custody!r}"
    assert REFRESH not in f"{custody} {custody!r}"


def test_token_exchange_rejection_and_malformed_response() -> None:
    denied = Boundary()
    denied.token_status = 401
    denied_error = _reject(lambda: _run(denied))

    def malformed(
        _method: str,
        _endpoint: str,
        _body: bytes,
        timeout: int,
        _token: str | None,
    ) -> tuple[int, object]:
        assert timeout == 30
        return 200, ["not-an-object"]

    transport = ProfileTransport(malformed)  # type: ignore[arg-type]
    form = {
        "grant_type": "authorization_code",
        "code": "synthetic-code",
        "code_verifier": "a" * 43,
        "client_id": CLIENT_ID,
        "redirect_uri": "http://127.0.0.1:43123/",
    }
    malformed_error = _reject(lambda: transport.post_form(TOKEN, form))

    assert denied_error.code == "GMAIL_OAUTH_TOKEN_REJECTED"
    assert denied.gets == []
    assert malformed_error.code == "GMAIL_OAUTH_TOKEN_RESPONSE_MALFORMED"


def test_missing_and_extra_scope_are_rejected() -> None:
    missing = Boundary()
    missing.token_body = {"access_token": ACCESS, "token_type": "Bearer"}
    extra = Boundary()
    extra.token_body = {
        "access_token": ACCESS,
        "scope": METADATA + " https://www.googleapis.com/auth/gmail.readonly",
    }
    missing_error = _reject(lambda: _run(missing))
    extra_error = _reject(lambda: _run(extra))
    config_error = _reject(
        lambda: _client(scopes=["https://www.googleapis.com/auth/gmail.readonly"])
    )

    assert missing_error.code == "GMAIL_OAUTH_SCOPE_REJECTED"
    assert extra_error.code == "GMAIL_OAUTH_SCOPE_REJECTED"
    assert config_error.code == "GMAIL_OAUTH_SCOPE_REJECTED"
    assert missing.gets == []
    assert extra.gets == []


def test_refresh_token_is_not_retained() -> None:
    calls: list[tuple[str, str, int]] = []

    def exchange(
        method: str,
        endpoint: str,
        body: bytes,
        timeout: int,
        token: str | None,
    ) -> tuple[int, dict[str, object]]:
        calls.append((method, endpoint, timeout))
        if method == "POST":
            assert token is None
            assert b"client_secret" not in body
            assert b"refresh_token" not in body
            return 200, {
                "access_token": ACCESS,
                "refresh_token": REFRESH,
                "scope": METADATA,
            }
        assert token == ACCESS
        return 200, {
            "emailAddress": EMAIL,
            "messagesTotal": 3,
            "threadsTotal": 2,
            "historyId": "history-shape",
        }

    boundary = Boundary()
    transport = ProfileTransport(exchange)
    evidence = run_offline_profile_shape(_client(), transport, boundary, boundary, boundary)

    assert evidence.profile_result == "GMAIL_OAUTH_PROFILE_SHAPE_PASS"
    assert transport._access == []
    assert REFRESH not in repr(transport)
    assert REFRESH not in repr(evidence)
    assert ACCESS not in repr(evidence)
    assert calls == [("POST", TOKEN, 30), ("GET", PROFILE, 30)]


def test_no_credential_or_token_persistence() -> None:
    source = MODULE.read_text(encoding="utf-8")
    tree = ast.parse(source)
    opens = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "open"
    ]

    assert "token.json" not in source
    assert "os.environ" not in source
    assert "getenv" not in source
    assert "CredWrite" not in source
    assert opens
    assert all(keyword.arg == "encoding" for node in opens for keyword in node.keywords)


def test_public_errors_omit_provider_material(capsys: pytest.CaptureFixture[str]) -> None:
    boundary = Boundary()
    evidence = _run(boundary)
    state = dict(boundary.opens[0].parameters)["state"]  # type: ignore[attr-defined]
    verifier = boundary.posts[0][1]["code_verifier"]
    rendered = f"{evidence} {evidence!r} {boundary.opens[0]}"

    assert state not in rendered
    assert verifier not in rendered
    assert EMAIL not in rendered
    assert ACCESS not in rendered
    assert REFRESH not in rendered
    assert "GMAIL_GATE_C_REAL_CONNECTIVITY_PASS" not in capsys.readouterr().out
    assert evidence.profile_result == "GMAIL_OAUTH_PROFILE_SHAPE_PASS"


def test_profile_get_is_exact_and_empty() -> None:
    boundary = Boundary()
    _run(boundary)
    request = build_profile_request("GET", PROFILE)

    assert boundary.gets == [(PROFILE, b"")]
    assert request.method == "GET"
    assert request.url == PROFILE
    assert request.body == b""
    assert boundary.waits == [120]


def test_second_profile_call_and_other_endpoints_send_nothing() -> None:
    calls: list[str] = []

    def exchange(
        method: str,
        endpoint: str,
        _body: bytes,
        _timeout: int,
        _token: str | None,
    ) -> tuple[int, dict[str, object]]:
        calls.append(endpoint)
        if method == "POST":
            return 200, {"access_token": ACCESS, "scope": METADATA}
        return 200, {
            "emailAddress": EMAIL,
            "messagesTotal": 1,
            "threadsTotal": 1,
            "historyId": "history-shape",
        }

    transport = ProfileTransport(exchange)
    transport.post_form(
        TOKEN,
        {
            "grant_type": "authorization_code",
            "code": "synthetic-code",
            "code_verifier": "a" * 43,
            "client_id": CLIENT_ID,
            "redirect_uri": "http://127.0.0.1:1/",
        },
    )
    transport.get_profile(PROFILE, b"")
    second = _reject(lambda: transport.get_profile(PROFILE, b""))
    messages = "https://gmail.googleapis.com/gmail/v1/users/me/messages"
    other = _reject(lambda: transport.get_profile(messages, b""))
    posted = _reject(lambda: transport.post_form(messages, {"grant_type": "authorization_code"}))

    assert second.code == "GMAIL_OAUTH_ENDPOINT_REJECTED"
    assert other.code == "GMAIL_OAUTH_ENDPOINT_REJECTED"
    assert posted.code == "GMAIL_OAUTH_ENDPOINT_REJECTED"
    assert calls == [TOKEN, PROFILE]


def test_profile_shape_is_checked_and_discarded() -> None:
    evidence = _run()
    invalid = Boundary()
    invalid.profile_body = {
        "emailAddress": EMAIL,
        "messagesTotal": True,
        "threadsTotal": 2,
        "historyId": "history-shape",
    }
    error = _reject(lambda: _run(invalid))

    assert evidence.profile_result == "GMAIL_OAUTH_PROFILE_SHAPE_PASS"
    assert evidence.content_retained is False
    assert set(LocalOAuthProbeEvidence.__dataclass_fields__) == {
        "callback_result",
        "scope_result",
        "token_exchange_result",
        "profile_result",
        "content_retained",
    }
    assert error.code == "GMAIL_OAUTH_PROFILE_REJECTED"
    assert EMAIL not in f"{error} {evidence!r}"


def test_synthetic_flow_does_not_contact_a_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("provider")

    monkeypatch.setattr(socket, "socket", boom)
    monkeypatch.setattr(urllib_request, "urlopen", boom)
    monkeypatch.setattr("builtins.open", boom)
    evidence = _run()

    assert evidence.profile_result == "GMAIL_OAUTH_PROFILE_SHAPE_PASS"
    assert evidence.profile_result != "GMAIL_GATE_C_REAL_CONNECTIVITY_PASS"


def test_module_has_no_database_broker_or_economic_imports() -> None:
    source = MODULE.read_text(encoding="utf-8")
    tree = ast.parse(source)
    allowed = {
        "json",
        "sys",
        "collections.abc",
        "typing",
        "swingtrade.group4_email.gmail_readonly_pilot",
        "swingtrade.group4_email.local_oauth_probe",
        "__future__",
    }
    imported = {
        alias.name for node in tree.body if isinstance(node, ast.Import) for alias in node.names
    }
    imported_from = {node.module for node in tree.body if isinstance(node, ast.ImportFrom)}

    assert "OrderIntent" not in source
    assert "tradestation" not in source.lower()
    assert "psycopg" not in source
    assert "postgres" not in source.lower()
    assert imported <= allowed
    assert imported_from <= allowed


def test_certified_gate_b_and_item_22_blobs_stay_unchanged() -> None:
    error = _reject(run_attended_profile_probe)

    assert error.code == "GMAIL_OAUTH_LIVE_UNAUTHORIZED"
    assert str(error) == "GMAIL_OAUTH_LIVE_UNAUTHORIZED"
    for path, blob in _BLOBS.items():
        assert _blob(path) == blob


def test_real_pass_token_is_only_loaded_by_the_windows_command() -> None:
    tree = ast.parse(MODULE.read_text(encoding="utf-8"))
    stack: list[str] = []
    loads: list[tuple[str, ...]] = []

    class Visitor(ast.NodeVisitor):
        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            stack.append(node.name)
            self.generic_visit(node)
            stack.pop()

        def visit_Name(self, node: ast.Name) -> None:
            if node.id == "_REAL_PASS" and isinstance(node.ctx, ast.Load):
                loads.append(tuple(stack))

    Visitor().visit(tree)

    assert set(loads) == {("run_local_windows_profile_proof",)}
    assert loads


_Call = tuple[str, str, bytes, str | None]
_READONLY = "https://www.googleapis.com/auth/gmail.readonly"
_HIDDEN = (
    ACCESS,
    REFRESH,
    SECRET,
    EMAIL,
    CLIENT_ID,
    "synthetic-error-description",
    "synthetic-invalid-json",
    "synthetic-doc",
    "synthetic-transport-failure",
    "ambiguous-send",
    "synthetic-non-object",
    "synthetic-code",
    "mailbox@example.invalid",
    "synthetic-header",
)


class _AmbiguousSend(Exception):
    """Synthetic exception whose send completion state is unknown."""


def _block_providers(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("provider")

    monkeypatch.setattr(socket, "socket", boom)
    monkeypatch.setattr(socket, "create_connection", boom)
    monkeypatch.setattr(urllib_request, "urlopen", boom)
    monkeypatch.setattr(urllib_request, "build_opener", boom)


def _direct_form() -> dict[str, str]:
    return {
        "grant_type": "authorization_code",
        "code": "synthetic-code",
        "code_verifier": "a" * 43,
        "client_id": CLIENT_ID,
        "redirect_uri": "http://127.0.0.1:43123/",
    }


def _assert_code(error: LocalOAuthProbeRejected, code: str) -> None:
    assert error.code == code
    assert str(error) == code
    assert repr(error) == code
    assert error.__cause__ is None


def _assert_hidden(rendered: str) -> None:
    for hidden in _HIDDEN:
        assert hidden not in rendered


def _profile_body() -> dict[str, object]:
    return {
        "emailAddress": EMAIL,
        "messagesTotal": 1,
        "threadsTotal": 1,
        "historyId": "history-shape",
    }


def _methods(calls: list[_Call]) -> list[str]:
    return [method for method, _endpoint, _body, _token in calls]


def _exchange_calls(
    outcome: tuple[int, object] | BaseException,
) -> tuple[list[_Call], ProfileTransport]:
    calls: list[_Call] = []

    def exchange(
        method: str,
        endpoint: str,
        body: bytes,
        timeout: int,
        token: str | None,
    ) -> tuple[int, object]:
        assert timeout == 30
        calls.append((method, endpoint, body, token))
        if method == "GET":
            assert token == ACCESS
            return 200, _profile_body()
        assert token is None
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    return calls, ProfileTransport(exchange)


def _success_calls() -> tuple[list[_Call], ProfileTransport]:
    calls: list[_Call] = []

    def exchange(
        method: str,
        endpoint: str,
        body: bytes,
        timeout: int,
        token: str | None,
    ) -> tuple[int, dict[str, object]]:
        assert timeout == 30
        calls.append((method, endpoint, body, token))
        if method == "POST":
            assert token is None
            return 200, {
                "access_token": ACCESS,
                "refresh_token": REFRESH,
                "scope": METADATA,
                "token_type": "Bearer",
            }
        assert method == "GET"
        assert endpoint == PROFILE
        assert body == b""
        assert token == ACCESS
        return 200, _profile_body()

    return calls, ProfileTransport(exchange)


def _reject_diagnostic(
    outcome: tuple[int, object] | BaseException,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[LocalOAuthProbeRejected, list[_Call], Boundary, ProfileTransport]:
    _block_providers(monkeypatch)
    calls, transport = _exchange_calls(outcome)
    boundary = Boundary()
    error = _reject(
        lambda: run_offline_profile_shape(_client(), transport, boundary, boundary, boundary)
    )
    return error, calls, boundary, transport


def _assert_not_retried(transport: ProfileTransport, calls: list[_Call]) -> None:
    error = _reject(lambda: transport.post_form(TOKEN, _direct_form()))

    _assert_code(error, "GMAIL_OAUTH_ENDPOINT_REJECTED")
    assert _methods(calls) == ["POST"]


def _provider_error_body() -> dict[str, object]:
    return {
        "error": "invalid_grant",
        "error_description": "synthetic-error-description",
        "access_token": ACCESS,
        "refresh_token": REFRESH,
    }


def _assert_http_status(
    status: int,
    code: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    error, calls, _boundary, transport = _reject_diagnostic(
        (status, _provider_error_body()),
        monkeypatch,
    )
    rendered = f"{error} {error!r} {capsys.readouterr().out}"

    _assert_code(error, code)
    _assert_hidden(rendered)
    assert _methods(calls) == ["POST"]
    assert calls[0][1] == TOKEN
    assert transport._profiles == 0
    assert transport._access == []


def _request_header_names() -> list[str]:
    tree = ast.parse(MODULE.read_text(encoding="utf-8"))
    names: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr == "Request":
            assert all(keyword.arg != "headers" for keyword in node.keywords)
        if node.func.attr != "add_header" or not node.args:
            continue
        header = node.args[0]
        assert isinstance(header, ast.Constant)
        assert isinstance(header.value, str)
        names.append(header.value)
    return names


def _assert_module_prints_codes_only() -> None:
    tree = ast.parse(MODULE.read_text(encoding="utf-8"))
    prints = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "print"
    ]

    assert prints
    for node in prints:
        assert len(node.args) == 1
        assert not node.keywords
        arg = node.args[0]
        if isinstance(arg, ast.Attribute):
            assert arg.attr == "code"
        elif isinstance(arg, ast.Call):
            assert isinstance(arg.func, ast.Name)
            assert arg.func.id == "inspect_local_research_records"
            assert arg.args == []
            assert arg.keywords == []
        else:
            assert isinstance(arg, ast.Name)
            assert arg.id in {
                "_REAL_PASS",
                "_REAL_BLOCKED",
                "_POLL_PASS",
                "_RECOVERY_PASS",
                "_CORRECTION_PASS",
            }


def test_token_diagnostic_pre_exchange_refusal(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _block_providers(monkeypatch)

    def boom(*_args: object, **_kwargs: object) -> Mapping[str, object]:
        raise AssertionError("token post")

    monkeypatch.setattr(ProfileTransport, "post_form", boom)
    samples = (
        lambda: desktop_client_from_document({}),
        lambda: desktop_client_from_document({"web": {"client_id": CLIENT_ID}}),
        lambda: desktop_client_from_document({"installed": {}}),
        lambda: desktop_client_from_document({"installed": "client"}),
        lambda: desktop_client_from_json_text("{"),
        lambda: desktop_client_from_json_text(""),
        lambda: desktop_client_from_json_text("a" * 8193),
        lambda: desktop_client_from_document(
            {"installed": {"client_id": CLIENT_ID, "refresh_token": REFRESH}}
        ),
        lambda: _client(client_secret=1),
    )

    for sample in samples:
        error = _reject(sample)
        rendered = f"{error} {error!r} {capsys.readouterr().out}"
        _assert_code(error, "GMAIL_OAUTH_TOKEN_PRE_EXCHANGE_REJECTED")
        _assert_hidden(rendered)


def test_token_diagnostic_http_200_success(monkeypatch: pytest.MonkeyPatch) -> None:
    _block_providers(monkeypatch)
    calls, transport = _success_calls()
    boundary = Boundary()
    evidence = run_offline_profile_shape(_client(), transport, boundary, boundary, boundary)

    assert evidence.profile_result == "GMAIL_OAUTH_PROFILE_SHAPE_PASS"
    assert evidence.token_exchange_result == "TOKEN_SHAPE_PASS"
    assert evidence.callback_result == "CALLBACK_SHAPE_PASS"
    assert evidence.scope_result == "SCOPE_EXACT"
    assert evidence.content_retained is False
    assert _methods(calls) == ["POST", "GET"]
    assert calls[0][1] == TOKEN
    assert calls[1][1] == PROFILE
    assert calls[1][2] == b""
    assert transport._access == []
    assert transport._posts == 1
    assert transport._profiles == 1
    assert ACCESS not in repr(evidence)
    assert REFRESH not in repr(evidence)
    assert EMAIL not in repr(evidence)


def test_token_diagnostic_http_200_missing_access_token(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    bodies = (
        {
            "scope": METADATA,
            "refresh_token": REFRESH,
            "error_description": "synthetic-error-description",
        },
        {"scope": METADATA, "access_token": "", "refresh_token": REFRESH},
        {"scope": METADATA, "access_token": 15, "refresh_token": REFRESH},
    )

    for body in bodies:
        error, calls, _boundary, transport = _reject_diagnostic((200, body), monkeypatch)
        rendered = f"{error} {error!r} {capsys.readouterr().out}"
        _assert_code(error, "GMAIL_OAUTH_TOKEN_MISSING_ACCESS_TOKEN")
        _assert_hidden(rendered)
        assert _methods(calls) == ["POST"]
        assert transport._access == []
        assert transport._profiles == 0


def test_token_diagnostic_http_400(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _assert_http_status(400, "GMAIL_OAUTH_TOKEN_HTTP_4XX", monkeypatch, capsys)


def test_token_diagnostic_http_401(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _assert_http_status(401, "GMAIL_OAUTH_TOKEN_HTTP_4XX", monkeypatch, capsys)


def test_token_diagnostic_http_403(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _assert_http_status(403, "GMAIL_OAUTH_TOKEN_HTTP_4XX", monkeypatch, capsys)


def test_token_diagnostic_http_500(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _assert_http_status(500, "GMAIL_OAUTH_TOKEN_HTTP_5XX", monkeypatch, capsys)


def test_token_diagnostic_transport_failure(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    error, calls, _boundary, transport = _reject_diagnostic(
        urllib_error.URLError("synthetic-transport-failure"),
        monkeypatch,
    )
    rendered = f"{error} {error!r} {capsys.readouterr().out}"

    _assert_code(error, "GMAIL_OAUTH_TOKEN_TRANSPORT_UNKNOWN")
    assert error.__suppress_context__ is True
    _assert_hidden(rendered)
    _assert_not_retried(transport, calls)
    assert transport._profiles == 0


def test_token_diagnostic_ambiguous_transport(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    error, calls, _boundary, transport = _reject_diagnostic(
        _AmbiguousSend("ambiguous-send"),
        monkeypatch,
    )
    rendered = f"{error} {error!r} {capsys.readouterr().out}"

    _assert_code(error, "GMAIL_OAUTH_TOKEN_TRANSPORT_UNKNOWN")
    assert error.__suppress_context__ is True
    _assert_hidden(rendered)
    _assert_not_retried(transport, calls)
    assert transport._profiles == 0
    assert calls[0][1] == TOKEN


def test_token_diagnostic_invalid_json(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    error, calls, _boundary, transport = _reject_diagnostic(
        json.JSONDecodeError("synthetic-invalid-json", "synthetic-doc", 0),
        monkeypatch,
    )
    rendered = f"{error} {error!r} {capsys.readouterr().out}"

    _assert_code(error, "GMAIL_OAUTH_TOKEN_RESPONSE_MALFORMED")
    assert error.__suppress_context__ is True
    _assert_hidden(rendered)
    assert _methods(calls) == ["POST"]
    assert transport._profiles == 0
    assert transport._access == []


def test_token_diagnostic_non_object_json(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    error, calls, _boundary, transport = _reject_diagnostic(
        (200, ["synthetic-non-object"]),
        monkeypatch,
    )
    rendered = f"{error} {error!r} {capsys.readouterr().out}"

    _assert_code(error, "GMAIL_OAUTH_TOKEN_RESPONSE_MALFORMED")
    _assert_hidden(rendered)
    assert _methods(calls) == ["POST"]
    assert transport._profiles == 0


def test_token_diagnostic_scope_mismatch(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    bodies = (
        {
            "access_token": ACCESS,
            "refresh_token": REFRESH,
            "scope": _READONLY,
            "error_description": "synthetic-error-description",
        },
        {"refresh_token": REFRESH, "error_description": "synthetic-error-description"},
    )

    for body in bodies:
        error, calls, _boundary, transport = _reject_diagnostic((200, body), monkeypatch)
        rendered = f"{error} {error!r} {capsys.readouterr().out}"
        _assert_code(error, "GMAIL_OAUTH_SCOPE_REJECTED")
        _assert_hidden(rendered)
        assert _READONLY not in rendered
        assert _methods(calls) == ["POST"]
        assert transport._profiles == 0
        assert transport._access == []


def test_token_diagnostic_duplicate_token_post_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    _block_providers(monkeypatch)
    calls, transport = _exchange_calls((200, {"access_token": ACCESS, "scope": METADATA}))
    accepted = transport.post_form(TOKEN, _direct_form())
    error = _reject(lambda: transport.post_form(TOKEN, _direct_form()))

    _assert_code(error, "GMAIL_OAUTH_ENDPOINT_REJECTED")
    assert _methods(calls) == ["POST"]
    assert calls[0][1] == TOKEN
    assert accepted["status"] == 200
    assert "refresh_token" not in accepted["body"]  # type: ignore[operator]


def test_token_diagnostic_unauthorized_endpoint_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    _block_providers(monkeypatch)
    calls, transport = _exchange_calls((200, {"access_token": ACCESS, "scope": METADATA}))
    messages = "https://gmail.googleapis.com/gmail/v1/users/me/messages"
    foreign = "https://example.invalid/token"
    message_error = _reject(lambda: transport.post_form(messages, _direct_form()))
    foreign_error = _reject(lambda: transport.post_form(foreign, _direct_form()))

    _assert_code(message_error, "GMAIL_OAUTH_ENDPOINT_REJECTED")
    _assert_code(foreign_error, "GMAIL_OAUTH_ENDPOINT_REJECTED")
    assert calls == []
    assert messages not in f"{message_error} {message_error!r}"
    assert "example.invalid" not in f"{foreign_error} {foreign_error!r}"


def test_token_diagnostic_no_profile_get_after_rejection(monkeypatch: pytest.MonkeyPatch) -> None:
    error, calls, boundary, transport = _reject_diagnostic(
        (401, _provider_error_body()),
        monkeypatch,
    )

    _assert_code(error, "GMAIL_OAUTH_TOKEN_HTTP_4XX")
    assert _methods(calls) == ["POST"]
    assert all(method != "GET" for method in _methods(calls))
    assert transport._profiles == 0
    assert boundary.closed == 1


def test_token_diagnostic_one_profile_get_after_acceptance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _block_providers(monkeypatch)
    calls, transport = _success_calls()
    boundary = Boundary()
    evidence = run_offline_profile_shape(_client(), transport, boundary, boundary, boundary)
    posts = [call for call in calls if call[0] == "POST"]
    gets = [call for call in calls if call[0] == "GET"]

    assert evidence.profile_result == "GMAIL_OAUTH_PROFILE_SHAPE_PASS"
    assert len(posts) == 1
    assert len(gets) == 1
    assert posts[0][1] == TOKEN
    assert gets[0][1] == PROFILE
    assert gets[0][2] == b""
    assert gets[0][3] == ACCESS
    assert transport._profiles == 1
    assert transport._posts == 1
    assert transport._access == []


def test_token_diagnostic_secret_bearing_bodies_absent_from_output(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    description = " ".join(
        (
            SECRET,
            ACCESS,
            REFRESH,
            EMAIL,
            CLIENT_ID,
            "synthetic-error-description",
            "mailbox@example.invalid",
            "synthetic-header",
        )
    )
    error, calls, boundary, _transport = _reject_diagnostic(
        (
            400,
            {
                "error": "invalid_grant",
                "error_description": description,
                "access_token": ACCESS,
                "refresh_token": REFRESH,
            },
        ),
        monkeypatch,
    )
    captured = capsys.readouterr()
    rendered = f"{error} {error!r} {captured.out}"
    form = dict(parse_qsl(calls[0][2].decode("ascii"), strict_parsing=True))
    state = dict(boundary.opens[0].parameters)["state"]  # type: ignore[attr-defined]

    _assert_code(error, "GMAIL_OAUTH_TOKEN_HTTP_4XX")
    assert captured.out == ""
    _assert_hidden(rendered)
    assert calls[0][2].decode("ascii") not in rendered
    assert form["code"] not in rendered
    assert form["code_verifier"] not in rendered
    assert form["client_id"] not in rendered
    assert state not in rendered
    _assert_module_prints_codes_only()


def test_token_diagnostic_existing_callback_protections(monkeypatch: pytest.MonkeyPatch) -> None:
    _block_providers(monkeypatch)
    cases = (
        ("mismatch", "GMAIL_OAUTH_STATE_REJECTED"),
        ("missing-state", "GMAIL_OAUTH_STATE_REJECTED"),
        ("duplicate-state", "GMAIL_OAUTH_STATE_REJECTED"),
        ("missing-code", "GMAIL_OAUTH_CALLBACK_REJECTED"),
        ("duplicate-code", "GMAIL_OAUTH_CALLBACK_REJECTED"),
        ("oauth-error", "GMAIL_OAUTH_CALLBACK_REJECTED"),
    )

    for mode, code in cases:
        boundary = Boundary()
        boundary.mode = mode
        error = _reject(lambda boundary=boundary: _run(boundary))
        _assert_code(error, code)
        assert boundary.posts == []
        assert boundary.gets == []
        assert boundary.closed == 1
    rejected = _reject(lambda: _client(redirect_uris=["https://example.invalid/callback"]))

    _assert_code(rejected, "GMAIL_OAUTH_REDIRECT_REJECTED")
    assert "example.invalid" not in f"{rejected} {rejected!r}"


def test_token_diagnostic_existing_failure_injection(monkeypatch: pytest.MonkeyPatch) -> None:
    _block_providers(monkeypatch)
    timeout = Boundary()
    timeout.mode = "timeout"
    bind = Boundary()
    bind.mode = "bind-fail"
    browser = Boundary()
    browser.mode = "browser"
    listener = Boundary()
    listener.mode = "listener-fail"
    timeout_error = _reject(lambda: _run(timeout))
    bind_error = _reject(lambda: _run(bind))
    browser_error = _reject(lambda: _run(browser))
    listener_error = _reject(lambda: _run(listener))

    _assert_code(timeout_error, "GMAIL_OAUTH_CALLBACK_REJECTED")
    _assert_code(bind_error, "GMAIL_OAUTH_REDIRECT_REJECTED")
    _assert_code(browser_error, "GMAIL_OAUTH_CALLBACK_REJECTED")
    _assert_code(listener_error, "GMAIL_OAUTH_CALLBACK_REJECTED")
    assert timeout.posts == []
    assert bind.posts == []
    assert browser.posts == []
    assert listener.posts == []
    assert timeout.closed == 1
    assert bind.closed == 1
    assert browser.closed == 1
    assert listener.closed == 1


def test_token_diagnostic_oauth_request_fields_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    _block_providers(monkeypatch)
    calls, transport = _success_calls()
    boundary = Boundary()
    evidence = run_offline_profile_shape(_client(), transport, boundary, boundary, boundary)
    form = dict(parse_qsl(calls[0][2].decode("ascii"), strict_parsing=True))
    opened = boundary.opens[0]
    parameters = dict(opened.parameters)  # type: ignore[attr-defined]
    source = MODULE.read_text(encoding="utf-8")

    assert evidence.profile_result == "GMAIL_OAUTH_PROFILE_SHAPE_PASS"
    assert list(form) == ["grant_type", "code", "code_verifier", "client_id", "redirect_uri"]
    assert form["grant_type"] == "authorization_code"
    assert form["code"] == "synthetic-code"
    assert form["client_id"] == CLIENT_ID
    assert form["redirect_uri"] == "http://127.0.0.1:43123/"
    assert "client_secret" not in form
    assert "refresh_token" not in form
    assert "access_type" not in form
    assert calls[0][1] == TOKEN
    assert calls[1][1] == PROFILE
    assert calls[0][3] is None
    assert opened.endpoint == AUTH  # type: ignore[attr-defined]
    assert parameters["response_type"] == "code"
    assert parameters["scope"] == METADATA
    assert parameters["code_challenge_method"] == "S256"
    assert parameters["redirect_uri"] == "http://127.0.0.1:43123/"
    assert parameters["code_challenge"] == pkce_s256_challenge(form["code_verifier"])
    assert "client_secret" not in parameters
    assert "access_type" not in parameters
    assert "prompt" not in parameters
    assert "Content-Type" not in source
    assert "content-type" not in source.lower()
    assert _request_header_names() == ["Authorization"]


def test_urllib_supplies_form_content_type_when_preparing_a_post() -> None:
    """A constructed token request has no content type until urllib prepares it.

    The historical GMAIL_OAUTH_TOKEN_REJECTED result remains unclassified.
    This does not show that Google received an untyped body, and it does not
    change the five-field token form.
    """

    from urllib.request import AbstractHTTPHandler, Request

    request = Request(TOKEN, data=b"grant_type=authorization_code", method="POST")
    handler = AbstractHTTPHandler()
    handler.parent = type("Parent", (), {"addheaders": []})()
    assert request.header_items() == []
    handler.do_request_(request)
    headers = dict(request.header_items())
    assert headers["Content-type"] == "application/x-www-form-urlencoded"


def test_readonly_selection_does_not_upgrade_a_metadata_client() -> None:
    metadata = desktop_client_from_document({"installed": {"client_id": CLIENT_ID}})
    readonly = desktop_client_from_document(
        {"installed": {"client_id": CLIENT_ID}},
        capability="readonly",
    )
    upgraded = _reject(
        lambda: desktop_client_from_document(
            {"installed": {"client_id": CLIENT_ID, "scopes": [METADATA]}},
            capability="readonly",
        )
    )

    assert metadata.scopes == (METADATA,)
    assert readonly.scopes == (_READONLY,)
    assert upgraded.code == "GMAIL_OAUTH_SCOPE_REJECTED"


def test_offline_readonly_acquisition_is_separate_from_the_windows_command() -> None:
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from swingtrade.group4_email.gmail_readonly_pilot import (
        DailyBudget,
        MemoryBudgetStore,
        seed_daily_budget,
    )

    tree = ast.parse(MODULE.read_text(encoding="utf-8"))
    windows = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "run_local_windows_profile_proof"
    )
    rendered = ast.dump(windows)
    assert "run_offline_readonly_acquisition" not in rendered
    assert "readonly" not in rendered

    class Transport:
        def __init__(self) -> None:
            self.calls: list[str] = []
            self.authenticated: list[bool] = []
            self._responses = [
                (
                    200,
                    json.dumps(
                        {"access_token": "connector-synthetic-access", "scope": _READONLY}
                    ).encode(),
                ),
                (
                    200,
                    json.dumps(
                        {
                            "emailAddress": EMAIL,
                            "messagesTotal": 1,
                            "threadsTotal": 1,
                            "historyId": "history-shape",
                        }
                    ).encode(),
                ),
                (200, json.dumps({"labels": []}).encode()),
                (200, json.dumps({"resultSizeEstimate": 0}).encode()),
            ]

        def exchange(
            self,
            method: str,
            url: str,
            body: bytes = b"",
            bearer: str | None = None,
        ) -> tuple[int, bytes]:
            self.calls.append(method)
            self.authenticated.append(bearer is not None)
            return self._responses.pop(0)

    now = int(datetime(2026, 11, 14, 12, tzinfo=ZoneInfo("America/New_York")).timestamp())
    store = MemoryBudgetStore()
    seed_daily_budget(store, now)
    transport = Transport()
    evidence = connect.run_offline_readonly_acquisition(
        {"installed": {"client_id": CLIENT_ID}},
        transport,
        redirect_uri="http://127.0.0.1:43123/",
        state="synthetic-state",
        code_verifier="b" * 43,
        selectors=("label:synthetic",),
        budget=DailyBudget(store, lambda: now),
        expected_mailbox=EMAIL,
        callback=(
            ("code", "synthetic-code"),
            ("state", "synthetic-state"),
            ("iss", "https://accounts.google.com"),
        ),
    )
    denied = _reject(
        lambda: connect.run_offline_readonly_acquisition(
            {"installed": {"client_id": CLIENT_ID, "scopes": [METADATA]}},
            Transport(),
            redirect_uri="http://127.0.0.1:43123/",
            state="synthetic-state",
            code_verifier="b" * 43,
            selectors=("label:synthetic",),
            budget=DailyBudget(store, lambda: now),
            expected_mailbox=EMAIL,
            callback=(("code", "synthetic-code"), ("state", "synthetic-state")),
        )
    )

    assert evidence.economic_dispatch is False
    assert evidence.durable_state == "UNAVAILABLE"
    assert evidence.messages == ()
    assert transport.calls == ["POST", "GET", "GET", "GET"]
    assert transport.authenticated == [False, True, True, True]
    assert "connector-synthetic-access" not in repr(evidence)
    assert denied.code == "GMAIL_OAUTH_SCOPE_REJECTED"


def test_inventory_and_mailbox_commitment_stay_non_identifying(tmp_path: Path) -> None:
    from swingtrade.gmail_local_connect import (
        format_runtime_inspection,
        mailbox_commitment,
        public_standing_authorization,
        write_operator_local_grant,
    )
    from swingtrade.group4_email.gmail_readonly_pilot import (
        RuntimeInspection,
        evaluate_canonical_authorization,
    )

    pepper = b"p" * 32
    mailbox = "operator@example.invalid"
    digest = mailbox_commitment(mailbox, pepper)
    inspection = RuntimeInspection(
        code="GMAIL_READONLY_SIGNAL_DISCOVERY_CONNECTED",
        profile_matched=True,
        message_count=1,
        classifications=("NON_ACTIONABLE",),
        dispositions=("QUARANTINE",),
        senders=("signals@example.invalid",),
        subjects=("Desk note",),
        received_at=("2026-11-14 12:00:00 EST",),
        reasons=("NON_FIXTURE_MESSAGE_ID",),
        provider_refs=("provider-1",),
        signal_hints=(False,),
        token_attempts=1,
        read_gets=4,
        transport_mode="injected",
        economic_dispatch=False,
    )
    rendered = format_runtime_inspection(inspection)
    public = public_standing_authorization(
        mailbox_commitment_hex=digest,
        selector="label:synthetic",
        not_before=1,
        expires_at=2,
        integrated_commit="a" * 40,
        integrated_tree="b" * 40,
        verifier="bc-415f255c-3372-486d-acce-0c987c86fe2b",
    )
    local = write_operator_local_grant(
        mailbox=mailbox,
        selector="label:synthetic",
        pepper=pepper,
        now=1,
        expires_at=2,
        grant_file=tmp_path / "standing-grant.json",
        key_file=tmp_path / "grant-key.bin",
    )
    facts = {
        "now": 1,
        "ancestor": True,
        "tree": "b" * 40,
        "source_blob": "c" * 40,
        "recorded_blob": "c" * 40,
    }

    assert digest != hashlib.sha256(mailbox.encode()).hexdigest()
    assert mailbox not in digest
    assert mailbox not in rendered
    assert "Desk note" in rendered
    assert "signal_hint=no" in rendered
    assert "remaining=19" in rendered
    assert "NO_ORDER_SIGNAL_CANDIDATES" not in rendered
    assert public["mailbox_hash"] == digest
    assert local["mailbox_hash"] == digest
    assert mailbox not in json.dumps(public)
    assert mailbox not in json.dumps(local)
    assert evaluate_canonical_authorization(public, **facts) == "GMAIL_CANONICAL_GRANT_SHAPE_PASS"
    assert "order_intent=NONE" in rendered
    assert "skipped_count=0" in rendered


def test_poll_once_entry_does_not_open_a_browser() -> None:
    source = MODULE.read_text(encoding="utf-8")
    assert 'sys.argv[1] == "poll-once"' in source
    assert "run_local_windows_readonly_poll" in source
    assert "attended_login=_attended_browser_login if attended else None" in source
    assert "raise SystemExit(1)" in source
    command = connect.windows_poll_scheduler_command(Path("D:/swing-trading-automation"))
    assert "/SC HOURLY /MO 4" in command
    assert "poll-once" in command
    assert "PYTHONPATH=src" in command
    assert "PYTHONUTF8=1" in command
    assert "webbrowser" not in command
    assert "attended_login" not in command
    assert 'sys.argv[1] == "recover-research"' in source
    assert "run_local_windows_research_recovery" in source
    assert "attended_login" not in source.split("def run_local_windows_research_recovery")[1][:800]
    assert 'sys.argv[1] == "correct-mrna-research"' in source
    assert "run_local_windows_mrna_correction" in source
    assert "attended_login" not in source.split("def run_local_windows_mrna_correction")[1][:800]


def test_targeted_research_recovery_rereads_checkpointed_mail_without_cursor_reset(
    tmp_path: Path,
) -> None:
    from email.message import EmailMessage

    from swingtrade.group4_email.gmail_readonly_pilot import (
        READONLY_SCOPE,
        PersistentCheckpoint,
        PilotRejected,
    )
    from swingtrade.group4_email.research_delivery import ResearchCandidateStore
    from tests.group4_email.test_gmail_readonly_pilot import (
        FIXED,
        Scripted,
        _json,
        _labels,
        _listed,
        _Port,
        _prepare,
        _profile,
        _rfc822,
        _seal,
    )

    body = (
        "Last night's free trade: PYPL did not fill. "
        "Tonight's free trade is Moderna (MRNA). A buy limit at $230.17, "
        "good for Monday only. Members-only details are below the "
        "subscription boundary."
    )
    message = EmailMessage()
    message["Message-ID"] = "<mrna-recovery@mail.example.com>"
    message["From"] = "Desk <signals@example.invalid>"
    message["Subject"] = "Evening Note: MRNA buy limit for Monday"
    message.set_content(body)
    raw = message.as_bytes()
    paths = _prepare(tmp_path / "recover")
    _seal(paths)
    prior = {f"oldid{index}" for index in range(10)}
    prior.add("mrna11")
    PersistentCheckpoint(paths.budget_dir, b"k" * 32).save(
        prior,
        status="CHECKPOINT",
        skipped=50,
        processed=11,
        resume_token="page-two",
    )
    transport = Scripted(
        [
            _json({"access_token": "synthetic-access", "scope": READONLY_SCOPE}),
            _profile(),
            _labels(),
            _listed("mrna11"),
            _rfc822("mrna11", raw),
        ]
    )
    inspected = connect.execute_targeted_research_recovery(
        paths,
        now=FIXED,
        transport=transport,
        custody_factory=lambda: _Port(),
    )
    checkpoint = PersistentCheckpoint(paths.budget_dir, b"k" * 32)
    ids, resume = checkpoint.load_state()
    store = ResearchCandidateStore(paths.budget_dir, b"k" * 32, now=lambda: FIXED)
    rendered = store.inspect()
    message_gets = [url for _, url in transport.calls if "format=full" in url]
    with pytest.raises(PilotRejected) as spent:
        connect.execute_targeted_research_recovery(
            paths,
            now=FIXED,
            transport=Scripted([]),
            custody_factory=lambda: _Port(),
        )

    assert inspected.economic_dispatch is False
    assert inspected.message_count == 1
    assert ids == prior
    assert resume == "page-two"
    assert len(message_gets) == 1
    assert "mentioned_symbols=MRNA,PYPL" in rendered
    assert "research_watchlist=PAYWALL_PREVIEW" in rendered
    assert "operator_research_class=PAYWALL_LIMITED_PREVIEW" in rendered
    assert "economic_dispatch=False" in rendered
    assert "order_intent=NONE" in rendered
    assert "mrna11" not in rendered
    assert spent.value.code == "GMAIL_RESEARCH_RECOVERY_SPENT"
    assert (paths.budget_dir / "research-recovery.spent").is_file()


def _correction_mime(body: str, subject: str, message_id: str) -> bytes:
    from email.message import EmailMessage

    message = EmailMessage()
    message["Message-ID"] = message_id
    message["From"] = "Desk <signals@example.invalid>"
    message["Subject"] = subject
    message["Date"] = "Fri, 11 Dec 2026 21:00:00 -0500"
    message.set_content(body)
    return message.as_bytes()


def test_mrna_correction_supersedes_one_keyed_record_without_adding_others(
    tmp_path: Path,
) -> None:
    from swingtrade.group4_email.gmail_readonly_pilot import (
        READONLY_SCOPE,
        PersistentCheckpoint,
        PilotRejected,
    )
    from swingtrade.group4_email.parse import parse_email
    from swingtrade.group4_email.research_delivery import ResearchCandidateStore
    from tests.group4_email.test_gmail_readonly_pilot import (
        FIXED,
        Scripted,
        _json,
        _labels,
        _listed,
        _Port,
        _prepare,
        _profile,
        _rfc822,
        _seal,
    )

    mrna_body = (
        "Last night's free trade: PYPL did not fill. Friday's low was $54.51, "
        "above our $53.97 limit, so there was no trade. "
        "Tonight's free trade is Moderna (MRNA). A buy limit at $230.17, "
        "good for Monday only. Chart caption includes $188.98 as a stop "
        "annotation. Members-only details are below the subscription "
        "boundary. See the attached trade sheet (PDF) and workbook."
    )
    ntra_body = (
        "NTRA buy limit at $10.00 and another buy limit at $12.00. "
        "Members-only details are below the subscription boundary."
    )
    mrna_raw = _correction_mime(
        mrna_body, "Evening Note: MRNA buy limit for Monday", "<mrna-fix@mail.example.com>"
    )
    ntra_raw = _correction_mime(
        ntra_body, "Evening Note: NTRA", "<ntra-fix@mail.example.com>"
    )
    mrna_digest = parse_email(mrna_raw).content_digest
    ntra_digest = parse_email(ntra_raw).content_digest
    paths = _prepare(tmp_path / "correct")
    _seal(paths)
    store = ResearchCandidateStore(paths.budget_dir, b"k" * 32, now=lambda: FIXED)
    store.deliver(
        SimpleNamespace(
            duplicate=False,
            content_digest=mrna_digest,
            received_at="2026-12-11 21:00:00 EST",
            signal_category="UNSUPPORTED_OR_AMBIGUOUS",
            signal_relevant=False,
            completeness="INCOMPLETE",
            evidence_basis="FULL_VISIBLE_TEXT",
            rfc_recognized=True,
            source_authentication="AUTH_UNKNOWN",
            extracted_symbol="",
            missing_fields=("MULTIPLE_SYMBOLS", "ambiguous_selection"),
            trade_horizon="UNKNOWN",
            content_role="UNKNOWN",
            omit_reason="",
            timing_resolution="ABSENT",
            ambiguity="MULTIPLE_SYMBOLS",
            mentioned_symbols=("MRNA", "PDF", "PYPL"),
            validated_instrument="",
            instrument_confidence="AMBIGUOUS",
            article_access="PAYWALL_OR_PREVIEW",
            auth_trust_limitation="TRUSTED_RECEIVER_UNAVAILABLE",
            provider_message_id="mrna11",
        )
    )
    store.deliver(
        SimpleNamespace(
            duplicate=False,
            content_digest=ntra_digest,
            received_at="2026-12-09 21:00:00 EST",
            signal_category="UNSUPPORTED_OR_AMBIGUOUS",
            signal_relevant=False,
            completeness="INCOMPLETE",
            evidence_basis="FULL_VISIBLE_TEXT",
            rfc_recognized=True,
            source_authentication="AUTH_UNKNOWN",
            extracted_symbol="",
            missing_fields=("CONFLICTING_ENTRY_PRICES", "ambiguous_selection"),
            trade_horizon="UNKNOWN",
            content_role="UNKNOWN",
            omit_reason="",
            timing_resolution="WEEKDAY_UNRESOLVED",
            ambiguity="CONFLICTING_ENTRY_PRICES",
            mentioned_symbols=("NTRA",),
            validated_instrument="",
            instrument_confidence="EXPLICIT_TICKER",
            article_access="PAYWALL_OR_PREVIEW",
            auth_trust_limitation="TRUSTED_RECEIVER_UNAVAILABLE",
            provider_message_id="ntra09",
        )
    )
    (paths.budget_dir / "research-recovery.spent").write_text("old-recovery", encoding="utf-8")
    prior = {f"oldid{index}" for index in range(10)}
    prior.update({"mrna11", "ntra09"})
    PersistentCheckpoint(paths.budget_dir, b"k" * 32).save(
        prior,
        status="CHECKPOINT",
        skipped=50,
        processed=12,
        resume_token="page-two",
    )
    transport = Scripted(
        [
            _json({"access_token": "synthetic-access", "scope": READONLY_SCOPE}),
            _profile(),
            _labels(),
            _listed("mrna11", "ntra09"),
            _rfc822("mrna11", mrna_raw),
            _rfc822("ntra09", ntra_raw),
        ]
    )
    inspected = connect.execute_mrna_research_correction(
        paths,
        now=FIXED,
        transport=transport,
        custody_factory=lambda: _Port(),
    )
    checkpoint = PersistentCheckpoint(paths.budget_dir, b"k" * 32)
    ids, resume = checkpoint.load_state()
    rendered = store.inspect()
    recovery_marker = (paths.budget_dir / "research-recovery.spent").read_text(encoding="utf-8")
    with pytest.raises(PilotRejected) as spent:
        connect.execute_mrna_research_correction(
            paths,
            now=FIXED,
            transport=Scripted([]),
            custody_factory=lambda: _Port(),
        )

    assert inspected.economic_dispatch is False
    assert inspected.message_count == 2
    assert ids == prior
    assert resume == "page-two"
    assert rendered.count("item=") == 2
    assert "mentioned_symbols=MRNA,PYPL" in rendered
    assert "mentioned_symbols=MRNA,PDF,PYPL" not in rendered
    assert "mentioned_symbols=NTRA" in rendered
    assert "research_watchlist=PAYWALL_PREVIEW" in rendered
    assert "operator_research_class=PAYWALL_LIMITED_PREVIEW" in rendered
    assert "order_intent=NONE" in rendered
    assert "mrna11" not in rendered
    assert "ntra09" not in rendered
    assert recovery_marker == "old-recovery"
    assert (paths.budget_dir / "mrna-correction-20261214.spent").is_file()
    assert spent.value.code == "GMAIL_MRNA_CORRECTION_SPENT"


def test_mrna_correction_refuses_busy_lock_and_thin_budget(tmp_path: Path) -> None:
    from swingtrade.group4_email.gmail_readonly_pilot import (
        PilotRejected,
        ProtectedBudget,
        RuntimeLock,
        SealedFileStore,
    )
    from tests.group4_email.test_gmail_readonly_pilot import (
        FIXED,
        Scripted,
        _Port,
        _prepare,
        _seal,
    )

    busy = _prepare(tmp_path / "busy")
    _seal(busy)
    held = RuntimeLock(busy.grant_file.parent / "runtime.lock")
    held.acquire()
    try:
        with pytest.raises(PilotRejected) as locked:
            connect.execute_mrna_research_correction(
                busy,
                now=FIXED,
                transport=Scripted([]),
                custody_factory=lambda: _Port(),
            )
    finally:
        held.release()
    thin = _prepare(tmp_path / "thin")
    _seal(thin)
    budget = ProtectedBudget(SealedFileStore(thin.budget_dir), lambda: FIXED, b"k" * 32)
    for _count in range(48):
        budget.consume_get()
    with pytest.raises(PilotRejected) as deferred:
        connect.execute_mrna_research_correction(
            thin,
            now=FIXED,
            transport=Scripted([]),
            custody_factory=lambda: _Port(),
        )
    assert locked.value.code == "GMAIL_PILOT_RUNTIME_BUSY"
    assert deferred.value.code == "GMAIL_PILOT_BUDGET_INSUFFICIENT"
    assert not (busy.budget_dir / "mrna-correction-20261214.spent").is_file()
    assert not (thin.budget_dir / "mrna-correction-20261214.spent").is_file()
