"""Real HTTPServer loopback callback regression. No Google provider calls."""

from __future__ import annotations

import socket
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import parse_qsl, quote, urlencode

import pytest

from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.gmail_driver import _wait_for_loopback_code
from swingtrade.lane3a.gmail_grant import READONLY_SCOPE, SEND_SCOPE
from swingtrade.lane3a.gmail_oauth import accept_lane3a_callback

STATE = "loopback-state-value"
CODE = "4/0AeanS0b+url encoded/code="
SCOPE = f"{READONLY_SCOPE} {SEND_SCOPE}"
ISSUER = "https://accounts.google.com"


def _free_port() -> int:
    holder = socket.socket()
    holder.bind(("127.0.0.1", 0))
    port = int(holder.getsockname()[1])
    holder.close()
    return port


def _query(**fields: str) -> str:
    return urlencode(fields, quote_via=quote)


def _start_waiter(
    port: int,
    *,
    timeout_seconds: float = 5,
) -> tuple[threading.Thread, dict[str, object]]:
    result: dict[str, object] = {"code": None, "error": None}

    def waiter() -> None:
        try:
            result["code"] = _wait_for_loopback_code(
                STATE,
                port,
                timeout_seconds=timeout_seconds,
            )
        except TradeCompletionRejected as error:
            result["error"] = error.code
        except Exception as error:  # pragma: no cover - unexpected waiter failure
            result["error"] = type(error).__name__

    thread = threading.Thread(target=waiter, daemon=True)
    thread.start()
    time.sleep(0.25)
    return thread, result


def _get(url: str) -> tuple[int, str]:
    try:
        with urllib.request.urlopen(url, timeout=3) as response:
            body = response.read().decode("utf-8", errors="replace")
            return int(response.status), body
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", errors="replace")
        return int(error.code), body


def test_parse_qsl_list_is_accepted_by_lane3a_callback() -> None:
    pairs = parse_qsl(
        _query(state=STATE, code="auth-code", iss=ISSUER, scope=SCOPE),
        keep_blank_values=True,
    )
    assert type(pairs) is list
    assert accept_lane3a_callback(pairs, STATE) == "auth-code"
    assert accept_lane3a_callback(tuple(pairs), STATE) == "auth-code"


def test_valid_callback_over_real_httpserver() -> None:
    port = _free_port()
    thread, result = _start_waiter(port)
    status, body = _get(
        f"http://127.0.0.1:{port}/?"
        + _query(state=STATE, code=CODE, iss=ISSUER, scope=SCOPE)
    )
    thread.join(timeout=5)
    assert status == 200
    assert CODE not in body
    assert result["code"] == CODE
    assert result["error"] is None


def test_reordered_and_urlencoded_callback() -> None:
    port = _free_port()
    thread, result = _start_waiter(port)
    query = (
        f"scope={quote(SCOPE)}&iss={quote(ISSUER)}"
        f"&code={quote(CODE)}&state={quote(STATE)}"
    )
    status, body = _get(f"http://127.0.0.1:{port}/?{query}")
    thread.join(timeout=5)
    assert status == 200
    assert CODE not in body
    assert result["code"] == CODE


def test_favicon_and_empty_requests_do_not_consume_callback() -> None:
    port = _free_port()
    thread, result = _start_waiter(port)
    favicon_status, _ = _get(f"http://127.0.0.1:{port}/favicon.ico")
    empty_status, _ = _get(f"http://127.0.0.1:{port}/")
    other_status, _ = _get(f"http://127.0.0.1:{port}/unexpected")
    status, body = _get(
        f"http://127.0.0.1:{port}/?"
        + _query(state=STATE, code=CODE, iss=ISSUER, scope=SCOPE)
    )
    thread.join(timeout=5)
    assert favicon_status == 404
    assert empty_status == 204
    assert other_status == 404
    assert status == 200
    assert CODE not in body
    assert result["code"] == CODE


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        (_query(state="wrong", code=CODE, iss=ISSUER), "GMAIL_OAUTH_STATE_REJECTED"),
        (_query(code=CODE, iss=ISSUER), "GMAIL_OAUTH_STATE_REJECTED"),
        (
            f"state={STATE}&state={STATE}&code={quote(CODE)}&iss={quote(ISSUER)}",
            "GMAIL_OAUTH_STATE_REJECTED",
        ),
        (_query(state=STATE, iss=ISSUER), "GMAIL_OAUTH_CALLBACK_REJECTED"),
        (
            f"state={STATE}&code={quote(CODE)}&code=other&iss={quote(ISSUER)}",
            "GMAIL_OAUTH_CALLBACK_REJECTED",
        ),
        (
            _query(state=STATE, code=CODE, iss="https://evil.example"),
            "GMAIL_OAUTH_CALLBACK_REJECTED",
        ),
        (
            _query(state=STATE, error="access_denied"),
            "GMAIL_OAUTH_CALLBACK_REJECTED",
        ),
    ],
)
def test_rejected_callbacks(query: str, expected: str) -> None:
    port = _free_port()
    thread, result = _start_waiter(port)
    status, body = _get(f"http://127.0.0.1:{port}/?{query}")
    thread.join(timeout=5)
    assert status == 400
    assert CODE not in body
    assert result["code"] is None
    assert result["error"] == expected


def test_callback_timeout() -> None:
    port = _free_port()
    thread, result = _start_waiter(port, timeout_seconds=0.6)
    thread.join(timeout=3)
    assert result["code"] is None
    assert result["error"] == "GMAIL_OAUTH_CALLBACK_TIMEOUT"


def test_port_collision() -> None:
    port = _free_port()
    holder = socket.socket()
    holder.bind(("127.0.0.1", port))
    holder.listen(1)
    try:
        with pytest.raises(TradeCompletionRejected) as collision:
            _wait_for_loopback_code(STATE, port, timeout_seconds=1)
        assert collision.value.code == "OAUTH_PORT_UNAVAILABLE"
    finally:
        holder.close()


def test_client_close_during_response_still_captures_code() -> None:
    port = _free_port()
    thread, result = _start_waiter(port)
    client = socket.create_connection(("127.0.0.1", port), timeout=3)
    request = (
        f"GET /?{_query(state=STATE, code=CODE, iss=ISSUER, scope=SCOPE)} HTTP/1.1\r\n"
        f"Host: 127.0.0.1:{port}\r\n"
        "Connection: close\r\n\r\n"
    )
    client.sendall(request.encode("ascii"))
    client.close()
    thread.join(timeout=5)
    assert result["code"] == CODE


def test_restart_after_failed_callback_then_success() -> None:
    port = _free_port()
    thread, result = _start_waiter(port)
    _get(f"http://127.0.0.1:{port}/?" + _query(state="wrong", code=CODE, iss=ISSUER))
    thread.join(timeout=5)
    assert result["error"] == "GMAIL_OAUTH_STATE_REJECTED"
    thread, result = _start_waiter(port)
    status, _ = _get(
        f"http://127.0.0.1:{port}/?"
        + _query(state=STATE, code=CODE, iss=ISSUER, scope=SCOPE)
    )
    thread.join(timeout=5)
    assert status == 200
    assert result["code"] == CODE


def test_duplicate_callback_after_success_does_not_replace_code() -> None:
    port = _free_port()
    thread, result = _start_waiter(port)
    first_status, first_body = _get(
        f"http://127.0.0.1:{port}/?"
        + _query(state=STATE, code=CODE, iss=ISSUER, scope=SCOPE)
    )
    second_status, second_body = _get(
        f"http://127.0.0.1:{port}/?"
        + _query(state=STATE, code="second-code", iss=ISSUER, scope=SCOPE)
    )
    thread.join(timeout=5)
    assert first_status == 200
    assert second_status == 409
    assert CODE not in first_body
    assert "second-code" not in second_body
    assert result["code"] == CODE
