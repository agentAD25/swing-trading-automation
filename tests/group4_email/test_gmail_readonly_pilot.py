"""Mocked read-only Gmail acquisition. No provider call is made."""

from __future__ import annotations

import base64
import hashlib
import json
import threading
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from swingtrade.group4_email.gmail_readonly_pilot import (
    READONLY_SCOPE,
    BoundOpenerTransport,
    DailyBudget,
    FileBudgetStore,
    IngestionLedger,
    MemoryBudgetStore,
    PilotRejected,
    TokenGrant,
    _match_grant_to_anchor,
    _require_readonly_url,
    acquire_readonly_messages,
    canonical_standing_access_effective,
    evaluate_canonical_authorization,
    exchange_readonly_grant,
    run_readonly_connection,
    seed_daily_budget,
)
from swingtrade.group4_email.local_oauth_probe import (
    LocalOAuthProbeRejected,
    build_refresh_request,
    build_token_request,
)
from swingtrade.group4_email.parse import MessageIdentityRegistry
from tests.group4_email.conftest import body, plain_message

MODULE = Path("src/swingtrade/group4_email/gmail_readonly_pilot.py")
SELECTORS = ("from:signals@example.invalid", "label:synthetic")
API = "https://gmail.googleapis.com/gmail/v1/users/me"


class Scripted:
    def __init__(self, responses: list[tuple[int, bytes]]) -> None:
        self.responses = list(responses)
        self.calls: list[tuple[str, str]] = []
        self.body = b""
        self.bodies: list[bytes] = []
        self.digests: list[str | None] = []

    def exchange(
        self,
        method: str,
        url: str,
        body: bytes = b"",
        bearer: str | None = None,
    ) -> tuple[int, bytes]:
        self.calls.append((method, url))
        self.body = body
        self.bodies.append(body)
        if bearer is None:
            self.digests.append(None)
        else:
            self.digests.append(hashlib.sha256(bearer.encode("utf-8")).hexdigest())
        if not self.responses:
            raise AssertionError("unexpected request")
        return self.responses.pop(0)


class TimeoutAt(Scripted):
    def __init__(self, index: int, responses: list[tuple[int, bytes]]) -> None:
        super().__init__(responses)
        self.index = index
        self._seen = 0

    def exchange(
        self,
        method: str,
        url: str,
        body: bytes = b"",
        bearer: str | None = None,
    ) -> tuple[int, bytes]:
        current = self._seen
        self._seen += 1
        if current == self.index:
            self.calls.append((method, url))
            raise TimeoutError
        return super().exchange(method, url, body, bearer)


def _json(payload: object, status: int = 200) -> tuple[int, bytes]:
    return status, json.dumps(payload).encode("utf-8")


def _encoded(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _profile() -> tuple[int, bytes]:
    return _json(
        {
            "emailAddress": "signals@example.invalid",
            "messagesTotal": 1,
            "threadsTotal": 1,
            "historyId": "history-shape",
        }
    )


def _labels() -> tuple[int, bytes]:
    return _json({"labels": [{"id": "LABEL_1", "name": "synthetic"}]})


def _listed(*ids: str, next_page: str | None = None) -> tuple[int, bytes]:
    payload: dict[str, object] = {"messages": [{"id": item} for item in ids]}
    if next_page is not None:
        payload["nextPageToken"] = next_page
    return _json(payload)


def _rfc822(provider_id: str, raw: bytes) -> tuple[int, bytes]:
    return _json(
        {
            "id": provider_id,
            "payload": {"mimeType": "message/rfc822", "body": {"data": _encoded(raw)}},
        }
    )


def _ready(*messages: tuple[int, bytes]) -> list[tuple[int, bytes]]:
    return [_profile(), _labels(), *messages]


def test_mocked_success_keeps_provider_identity_distinct_from_instruction() -> None:
    raw = plain_message(body("tday_dated.txt"), "<pilot-success@example.invalid>")
    transport = Scripted(_ready(_listed("provider-success"), _rfc822("provider-success", raw)))

    evidence = _acquire(transport, SELECTORS, limit=1)
    repeated = _acquire(
        Scripted(_ready(_listed("provider-success"), _rfc822("provider-success", raw))),
        SELECTORS,
        limit=1,
    )

    assert evidence == repeated
    assert evidence.durable_state == "UNAVAILABLE"
    assert evidence.economic_dispatch is False
    assert evidence.scope == READONLY_SCOPE
    assert evidence.retention_policy == "HASH_PROVIDER_REF_FIELD_EVIDENCE"
    assert evidence.content_retained is False
    assert evidence.request_count == 4
    message = evidence.messages[0]
    assert message.disposition == "ACCEPT"
    assert message.provider_message_id == "provider-success"
    assert message.instruction_ids
    assert message.provider_message_id not in message.instruction_ids
    assert message.provider_message_ref == "<pilot-success@example.invalid>"
    assert message.instruction_ids[0] != message.provider_message_ref
    assert message.source_timestamp is None
    assert "emailAddress" not in repr(evidence)
    assert [method for method, _ in transport.calls] == ["GET", "GET", "GET", "GET"]
    assert transport.calls[2][1] == (
        API + "/messages?maxResults=1&q="
        "from%3Asignals%40example.invalid%20label%3Asynthetic"
    )
    assert transport.calls[3][1] == API + "/messages/provider-success?format=full"
    assert all("attachments" not in url and "format=raw" not in url for _, url in transport.calls)


def test_empty_mailbox_performs_no_message_read() -> None:
    transport = Scripted(_ready(_json({"resultSizeEstimate": 0})))

    evidence = _acquire(transport, ("label:synthetic",))

    assert evidence.messages == ()
    assert evidence.request_count == 3
    assert len(transport.calls) == 3


def test_malformed_mime_is_rejected_by_the_existing_parser() -> None:
    malformed = (
        b"Message-ID: <bad-pilot@example.invalid>\r\n"
        b"MIME-Version: 1.0\r\n"
        b'Content-Type: multipart/mixed; boundary="abc"\r\n'
        b"\r\n--abc\r\nContent-Type: text/plain\r\n\r\nhello\r\n"
    )
    transport = Scripted(_ready(_listed("provider-bad"), _rfc822("provider-bad", malformed)))

    evidence = _acquire(transport, ("label:synthetic",), limit=1)

    assert evidence.messages[0].disposition == "REJECT"
    assert evidence.messages[0].reasons == ("MALFORMED_MIME",)
    assert evidence.messages[0].instruction_ids == ()


def test_bad_timestamp_and_non_trading_text_do_not_become_instructions() -> None:
    incomplete = plain_message(
        "Entry: Buy stop $7.23.\n",
        "<pilot-note@example.invalid>",
    ).replace(b"Subject: fixture", b"Date: not-a-timestamp\r\nSubject: fixture")
    note = plain_message("Hello from the fixture list.\n", "<pilot-hello@example.invalid>")
    incomplete_transport = Scripted(
        _ready(_listed("provider-note"), _rfc822("provider-note", incomplete))
    )
    note_transport = Scripted(_ready(_listed("provider-hello"), _rfc822("provider-hello", note)))

    incomplete_evidence = _acquire(
        incomplete_transport, ("label:synthetic",), limit=1
    )
    note_evidence = _acquire(note_transport, ("label:synthetic",), limit=1)
    message = incomplete_evidence.messages[0]

    assert message.disposition == "QUARANTINE"
    assert message.instruction_ids == ()
    assert message.source_timestamp is None
    assert "INCOMPLETE_TRADE" in message.reasons
    assert note_evidence.messages[0].disposition == "ACCEPT"
    assert note_evidence.messages[0].instruction_ids == ()


def test_partial_message_is_quarantined_and_the_complete_message_is_kept() -> None:
    raw = plain_message("Entry: Buy stop $7.23.\n", "<pilot-partial@example.invalid>")
    transport = Scripted(
        _ready(
            _listed("provider-whole", "provider-missing"),
            _rfc822("provider-whole", raw),
            (404, b""),
        )
    )

    evidence = _acquire(transport, ("label:synthetic",), limit=2)

    assert [item.provider_message_id for item in evidence.messages] == [
        "provider-whole",
        "provider-missing",
    ]
    assert "INCOMPLETE_TRADE" in evidence.messages[0].reasons
    assert evidence.messages[1].reasons == ("GMAIL_PILOT_PARTIAL",)
    assert evidence.messages[1].instruction_ids == ()


def test_timeout_and_provider_denial_fail_closed() -> None:
    timeout = TimeoutAt(2, _ready(_listed("provider-late")))
    denied = Scripted([(403, b"{}")])

    with pytest.raises(PilotRejected) as timed:
        _acquire(timeout, ("label:synthetic",))
    with pytest.raises(PilotRejected) as blocked:
        _acquire(denied, ("label:synthetic",))

    assert timed.value.code == "GMAIL_PILOT_TIMEOUT"
    assert blocked.value.code == "GMAIL_PILOT_DENIED"
    assert len(denied.calls) == 1


def test_duplicate_provider_id_is_not_fetched_twice_and_replay_is_stable() -> None:
    raw = plain_message(body("tday_dated.txt"), "<pilot-replay@example.invalid>")
    seen: set[str] = set()
    registry = MessageIdentityRegistry()
    first = Scripted(
        _ready(_listed("provider-replay", "provider-replay"), _rfc822("provider-replay", raw))
    )
    second_raw = plain_message(body("tday_dated.txt"), "<pilot-replay@example.invalid>")
    second = Scripted(_ready(_listed("provider-other"), _rfc822("provider-other", second_raw)))

    original = _acquire(
        first,
        ("label:synthetic",),
        limit=2,
        registry=registry,
        seen_provider_ids=seen,
    )
    replay = _acquire(
        second,
        ("label:synthetic",),
        limit=1,
        registry=registry,
        seen_provider_ids=seen,
    )

    assert len(original.messages) == 1
    assert original.messages[0].duplicate is False
    assert [url for _, url in first.calls if "/messages/provider-replay?" in url]
    assert len([url for _, url in first.calls if "provider-replay?format=full" in url]) == 1
    assert replay.messages[0].disposition == "ACCEPT"
    assert replay.messages[0].instruction_ids == original.messages[0].instruction_ids
    assert "provider-replay" in seen
    assert "provider-other" in seen


def test_malformed_list_selector_and_limit_are_rejected() -> None:
    malformed = Scripted(_ready((200, b"[]")))
    with pytest.raises(PilotRejected) as listed:
        _acquire(malformed, ("label:synthetic",))
    with pytest.raises(PilotRejected) as selected:
        _acquire(Scripted([]), ("subject:trade",))
    with pytest.raises(PilotRejected) as limited:
        _acquire(Scripted([]), ("label:synthetic",), limit=11)

    assert listed.value.code == "GMAIL_PILOT_LIST_MALFORMED"
    assert selected.value.code == "GMAIL_PILOT_SELECTOR_REJECTED"
    assert limited.value.code == "GMAIL_PILOT_LIMIT_REJECTED"
    assert selected.value.code != "" and Scripted([]).calls == []


def test_staged_malformed_codes_name_the_failed_operation() -> None:
    with pytest.raises(PilotRejected) as profile:
        _acquire(Scripted([(200, b"{}")]), ("label:synthetic",))
    with pytest.raises(PilotRejected) as labels:
        _acquire(Scripted([_profile(), (200, b"{}")]), ("label:synthetic",))
    with pytest.raises(PilotRejected) as listed:
        _acquire(Scripted(_ready((200, b"[]"))), ("label:synthetic",))
    with pytest.raises(PilotRejected) as message:
        _acquire(
            Scripted(_ready(_listed("provider-bad"), (200, b"[]"))),
            ("label:synthetic",),
            limit=1,
        )

    assert profile.value.code == "GMAIL_PILOT_PROFILE_MALFORMED"
    assert labels.value.code == "GMAIL_PILOT_LABELS_MALFORMED"
    assert listed.value.code == "GMAIL_PILOT_LIST_MALFORMED"
    assert message.value.code == "GMAIL_PILOT_MESSAGE_MALFORMED"


def test_oversized_full_message_falls_back_to_metadata_and_keeps_refresh() -> None:
    class OversizeFull(Scripted):
        def exchange(
            self,
            method: str,
            url: str,
            body: bytes = b"",
            bearer: str | None = None,
        ) -> tuple[int, bytes]:
            if "format=full" in url:
                self.calls.append((method, url))
                raise PilotRejected("GMAIL_PILOT_RESPONSE_OVERSIZED")
            return super().exchange(method, url, body, bearer)

    metadata = _json(
        {
            "id": "provider-news",
            "internalDate": "1760000000000",
            "payload": {
                "mimeType": "text/html",
                "headers": [
                    {"name": "From", "value": "signals@example.invalid"},
                    {"name": "Subject", "value": "Stats Edge"},
                    {"name": "Date", "value": "Sat, 6 Dec 2026 12:00:00 -0500"},
                ],
            },
        }
    )
    transport = OversizeFull(
        [
            (200, _grant_body(refresh=True)),
            *_ready(_listed("provider-news"), metadata),
        ]
    )
    stored: list[str] = []
    budget, store = _open_budget()
    evidence = run_readonly_connection(
        transport,
        callback=_callback(),
        refresh_sink=stored.append,
        **_connection_args(budget),
    )

    assert stored == ["synthetic-refresh"]
    assert evidence.messages[0].reasons == ("GMAIL_PILOT_MESSAGE_OVERSIZED",)
    assert evidence.messages[0].sender == "signals@example.invalid"
    assert evidence.messages[0].subject == "Stats Edge"
    assert evidence.messages[0].disposition == "QUARANTINE"
    assert evidence.request_count == 5
    assert any("format=metadata" in url for _, url in transport.calls)
    assert all("format=raw" not in url and "attachments" not in url for _, url in transport.calls)
    assert _counts(store) == (1, 5)


def test_refresh_is_kept_when_a_later_list_read_is_malformed() -> None:
    stored: list[str] = []
    budget, _store = _open_budget()
    with pytest.raises(PilotRejected) as listed:
        run_readonly_connection(
            Scripted([(200, _grant_body(refresh=True)), _profile(), _labels(), (200, b"[]")]),
            callback=_callback(),
            refresh_sink=stored.append,
            **_connection_args(budget),
        )

    assert listed.value.code == "GMAIL_PILOT_LIST_MALFORMED"
    assert stored == ["synthetic-refresh"]


def test_newsletter_payload_under_message_cap_is_accepted() -> None:
    html = ("<html><body>" + ("newsletter " * 8000) + "</body></html>").encode("utf-8")
    raw = (
        b"Message-ID: <pilot-news@example.invalid>\r\n"
        b"From: signals@example.invalid\r\n"
        b"Subject: Stats Edge\r\n"
        b"MIME-Version: 1.0\r\n"
        b"Content-Type: text/html; charset=utf-8\r\n\r\n"
        + html
    )
    payload, encoded = _rfc822("provider-news", raw)
    assert 65536 < len(encoded) < 524288
    transport = Scripted(_ready(_listed("provider-news"), (payload, encoded)))
    evidence = _acquire(transport, ("label:synthetic",), limit=1)

    assert evidence.messages[0].provider_message_id == "provider-news"
    assert evidence.messages[0].disposition in {"ACCEPT", "REJECT", "QUARANTINE"}
    assert evidence.request_count == 4
    assert all("format=metadata" not in url for _, url in transport.calls)


def test_attachment_part_is_not_fetched() -> None:
    payload = {
        "id": "provider-file",
        "payload": {
            "mimeType": "multipart/mixed",
            "headers": [
                {"name": "Message-ID", "value": "<pilot-file@example.invalid>"},
                {"name": "From", "value": "signals@example.invalid"},
                {"name": "To", "value": "signals@example.invalid"},
            ],
            "parts": [
                {
                    "mimeType": "text/plain",
                    "body": {"data": _encoded(b"Entry: Buy stop $7.23.\n")},
                },
                {
                    "mimeType": "application/octet-stream",
                    "filename": "note.bin",
                    "body": {"attachmentId": "attachment-1", "size": 4},
                },
            ],
        },
    }
    transport = Scripted(_ready(_listed("provider-file"), _json(payload)))

    evidence = _acquire(transport, ("label:synthetic",), limit=1)

    assert evidence.ignored_attachment_count == 1
    assert evidence.messages[0].disposition == "QUARANTINE"
    assert all("attachments" not in url for _, url in transport.calls)


def test_pilot_source_has_no_live_or_economic_path() -> None:
    source = MODULE.read_text(encoding="utf-8")

    assert "deliver_synthetic_fixtures" not in source
    assert "record_synthetic_ingestion" not in source
    assert "OrderIntent" not in source
    assert "client_secret" not in source
    assert "import socket" not in source
    assert "urlopen" not in source
    assert READONLY_SCOPE in source
    assert "gmail.metadata" not in source
    assert "hash-object" not in source
    assert "HEAD:{_PILOT_PATH}" in source


def _token_form() -> tuple[tuple[str, str], ...]:
    request = build_token_request(
        code="synthetic-code",
        code_verifier="a" * 43,
        client_id="synthetic-client",
        redirect_uri="http://127.0.0.1:43123/",
    )
    return request.form


def _grant_body(scope: str = READONLY_SCOPE, refresh: bool = False) -> bytes:
    payload: dict[str, object] = {"access_token": "synthetic-access", "scope": scope}
    if refresh:
        payload["refresh_token"] = "synthetic-refresh"
    return json.dumps(payload).encode("utf-8")


NY = ZoneInfo("America/New_York")
FIXED = int(datetime(2026, 11, 14, 12, 0, tzinfo=NY).timestamp())
MAILBOX = "signals@example.invalid"
REDIRECT = "http://127.0.0.1:43123/"
VERIFIER = "a" * 43
STATE = "synthetic-state"


def _open_budget(
    now: int = FIXED,
    *,
    tokens: int = 0,
    gets: int = 0,
    clock: list[int] | None = None,
) -> tuple[DailyBudget, MemoryBudgetStore]:
    store = MemoryBudgetStore()
    seed_daily_budget(store, now, token_attempts=tokens, read_gets=gets)
    source = [now] if clock is None else clock
    return DailyBudget(store, lambda: source[0]), store


def _issued_grant() -> TokenGrant:
    budget, _store = _open_budget()
    return exchange_readonly_grant(Scripted([(200, _grant_body())]), _token_form(), budget=budget)


def _acquire(transport: Scripted, selectors: tuple[str, ...], **kwargs: object) -> object:
    if "grant" not in kwargs:
        kwargs["grant"] = _issued_grant()
    if "budget" not in kwargs:
        kwargs["budget"], _store = _open_budget()
    kwargs.setdefault("expected_mailbox", MAILBOX)
    return acquire_readonly_messages(transport, selectors, **kwargs)  # type: ignore[arg-type]


def _counts(store: MemoryBudgetStore) -> tuple[int, int]:
    raw = store.read()
    assert raw is not None
    payload = json.loads(raw)
    return payload["token_attempts"], payload["read_gets"]


def _callback(state: str = STATE, code: str = "synthetic-code") -> tuple[tuple[str, str], ...]:
    return (("code", code), ("state", state), ("iss", "https://accounts.google.com"))


def test_token_exchange_and_refresh_hide_tokens_and_reject_bad_results() -> None:
    budget, store = _open_budget()
    success = Scripted([(200, _grant_body(refresh=True))])
    grant = exchange_readonly_grant(success, _token_form(), budget=budget)
    refresh = build_refresh_request(refresh_token="synthetic-refresh", client_id="synthetic-client")
    refreshed = exchange_readonly_grant(
        Scripted([(200, _grant_body())]),
        refresh.form,
        budget=budget,
    )
    denied = Scripted([(401, b"{}")])
    rejected = Scripted([(500, b"{}"), (200, _grant_body())])
    timed = TimeoutAt(0, [(200, _grant_body())])
    redirected = Scripted([(302, b"")])
    metadata = Scripted([(200, _grant_body("https://www.googleapis.com/auth/gmail.metadata"))])

    with pytest.raises(PilotRejected) as denial:
        exchange_readonly_grant(denied, _token_form(), budget=budget)
    with pytest.raises(PilotRejected) as server:
        exchange_readonly_grant(rejected, _token_form(), budget=budget)
    with pytest.raises(PilotRejected) as ambiguous:
        exchange_readonly_grant(timed, _token_form(), budget=budget)
    with pytest.raises(PilotRejected) as redirect:
        exchange_readonly_grant(redirected, _token_form(), budget=budget)
    with pytest.raises(PilotRejected) as scope:
        exchange_readonly_grant(metadata, _token_form(), budget=budget)

    assert grant.scope == READONLY_SCOPE
    assert refreshed.scope == READONLY_SCOPE
    assert "synthetic-access" not in repr(grant)
    assert "synthetic-refresh" not in repr(grant)
    assert b"client_secret" not in success.body
    assert success.calls == [("POST", "https://oauth2.googleapis.com/token")]
    assert len(rejected.calls) == 1
    assert denial.value.code == "GMAIL_PILOT_DENIED"
    assert server.value.code == "GMAIL_OAUTH_TOKEN_HTTP_5XX"
    assert ambiguous.value.code == "GMAIL_PILOT_TOKEN_AMBIGUOUS"
    assert redirect.value.code == "GMAIL_PILOT_REDIRECT_REJECTED"
    assert scope.value.code == "GMAIL_PILOT_SCOPE_REJECTED"
    assert _counts(store) == (7, 0)
    capped, capped_store = _open_budget(tokens=20)
    with pytest.raises(PilotRejected) as stopped:
        exchange_readonly_grant(Scripted([]), _token_form(), budget=capped)
    assert stopped.value.code == "GMAIL_PILOT_BUDGET_EXHAUSTED"
    assert _counts(capped_store) == (20, 0)


def test_metadata_scope_cannot_acquire_messages_and_budget_survives_restart() -> None:
    budget, store = _open_budget(gets=50)
    grant = _issued_grant()
    transport = Scripted([])
    before = store.read()

    with pytest.raises(PilotRejected) as scope:
        acquire_readonly_messages(
            Scripted([]),
            ("label:synthetic",),
            grant=READONLY_SCOPE,  # type: ignore[arg-type]
            budget=budget,
            expected_mailbox=MAILBOX,
        )
    with pytest.raises(PilotRejected) as exhausted:
        acquire_readonly_messages(
            transport,
            ("label:synthetic",),
            grant=grant,
            budget=budget,
            expected_mailbox=MAILBOX,
        )
    restarted = DailyBudget(store, lambda: FIXED)

    with pytest.raises(PilotRejected) as again:
        acquire_readonly_messages(
            transport,
            ("label:synthetic",),
            grant=grant,
            budget=restarted,
            expected_mailbox=MAILBOX,
        )

    assert scope.value.code == "GMAIL_PILOT_SCOPE_REJECTED"
    assert exhausted.value.code == "GMAIL_PILOT_BUDGET_EXHAUSTED"
    assert again.value.code == "GMAIL_PILOT_BUDGET_EXHAUSTED"
    assert transport.calls == []
    assert store.read() == before
    assert _counts(store) == (0, 50)


def test_retry_redirect_and_pagination_stay_inside_the_cap() -> None:
    raw = plain_message("Entry: Buy stop $7.23.\n", "<pilot-page@example.invalid>")
    retry = Scripted(
        [
            _profile(),
            _labels(),
            (429, b"{}"),
            (200, _listed("provider-retry")[1]),
            _rfc822("provider-retry", raw),
        ]
    )
    evidence = _acquire(retry, ("label:synthetic",), limit=1)
    redirected = Scripted([(302, b"https://evil.example/")])
    with pytest.raises(PilotRejected) as redirect:
        _acquire(redirected, ("label:synthetic",))
    hostile = _reject_url("https://evil.example/gmail/v1/users/me/profile")
    first, second = "provider-one", "provider-two"
    pages = Scripted(
        [
            _profile(),
            _labels(),
            _json({"messages": [{"id": first}], "nextPageToken": "page-two"}),
            _json({"messages": [{"id": second}], "nextPageToken": "page-three"}),
            _rfc822(first, raw),
            _rfc822(second, raw.replace(b"pilot-page", b"pilot-next")),
        ]
    )
    paged = _acquire(pages, ("label:synthetic",), limit=2)
    repeated = Scripted([(500, b"{}"), (500, b"{}"), (500, b"{}")])
    with pytest.raises(PilotRejected) as failed:
        _acquire(repeated, ("label:synthetic",))

    assert evidence.messages[0].provider_message_id == "provider-retry"
    assert evidence.request_count == 5
    assert redirect.value.code == "GMAIL_PILOT_REDIRECT_REJECTED"
    assert hostile == "GMAIL_PILOT_ENDPOINT_REJECTED"
    assert [item.provider_message_id for item in paged.messages] == [first, second]
    assert len([url for _, url in pages.calls if "pageToken=" in url]) == 1
    assert "page-three" not in " ".join(url for _, url in pages.calls)
    assert failed.value.code == "GMAIL_PILOT_RETRY_EXHAUSTED"
    assert len(repeated.calls) == 3


def test_realistic_message_id_stays_distinct_and_non_actionable() -> None:
    raw = plain_message(body("tday_dated.txt"), "<abc123+tag@mail.example.com>")
    changed = plain_message("Entry: Buy stop $7.23.\n", "<abc123+tag@mail.example.com>")
    transport = Scripted(
        _ready(
            _listed("provider-real", "provider-copy"),
            _rfc822("provider-real", raw),
            _rfc822("provider-copy", changed),
        )
    )
    evidence = _acquire(transport, ("label:synthetic",), limit=2)
    first, second = evidence.messages

    assert first.rfc_message_id == "<abc123+tag@mail.example.com>"
    assert first.provider_message_id == "provider-real"
    assert first.rfc_message_id not in first.instruction_ids
    assert first.provider_message_id not in first.instruction_ids
    assert first.actionable is False
    assert first.disposition == "QUARANTINE"
    assert "NON_FIXTURE_MESSAGE_ID" in first.reasons
    assert second.reasons == ("CONFLICTING_DUPLICATE",)
    assert second.instruction_ids == ()


def _reject_url(url: str) -> str:
    try:
        _require_readonly_url(url)
    except PilotRejected as rejected:
        return rejected.code
    return ""


def _connection_args(budget: DailyBudget) -> dict[str, object]:
    return {
        "capability": "readonly",
        "client_id": "synthetic-client",
        "redirect_uri": REDIRECT,
        "state": STATE,
        "code_verifier": VERIFIER,
        "selectors": ("label:synthetic",),
        "budget": budget,
        "expected_mailbox": MAILBOX,
        "limit": 1,
    }


def test_readonly_connection_uses_the_validated_grant_for_every_get() -> None:
    raw = plain_message(body("tday_dated.txt"), "<pilot-success@example.invalid>")
    responses = [(200, _grant_body())]
    responses.extend(_ready(_listed("provider-success"), _rfc822("provider-success", raw)))
    transport = Scripted(responses)
    budget, store = _open_budget()
    evidence = run_readonly_connection(transport, callback=_callback(), **_connection_args(budget))
    digest = hashlib.sha256(b"synthetic-access").hexdigest()

    assert evidence.durable_state == "UNAVAILABLE"
    assert evidence.economic_dispatch is False
    assert evidence.messages[0].disposition == "ACCEPT"
    assert evidence.messages[0].actionable is True
    assert transport.calls[0] == ("POST", "https://oauth2.googleapis.com/token")
    assert transport.digests[0] is None
    assert transport.digests[1:] == [digest, digest, digest, digest]
    assert b"grant_type=authorization_code" in transport.bodies[0]
    assert b"code_verifier=" in transport.bodies[0]
    assert b"client_secret" not in b"".join(transport.bodies)
    assert "synthetic-access" not in repr(evidence)
    assert _counts(store) == (1, 4)


def test_connection_rejects_metadata_callback_and_redirect_before_http() -> None:
    budget, store = _open_budget()
    transport = Scripted([(200, _grant_body())])
    metadata = dict(_connection_args(budget), capability="metadata")
    bad_state = _callback(state="other-state")
    with pytest.raises(PilotRejected) as scope:
        run_readonly_connection(transport, callback=_callback(), **metadata)
    with pytest.raises(LocalOAuthProbeRejected) as state:
        run_readonly_connection(
            transport,
            callback=bad_state,
            **_connection_args(budget),
        )
    with pytest.raises(LocalOAuthProbeRejected) as redirect:
        run_readonly_connection(
            transport,
            callback=_callback(),
            **dict(_connection_args(budget), redirect_uri="https://evil.example/callback"),
        )
    with pytest.raises(LocalOAuthProbeRejected) as verifier:
        run_readonly_connection(
            transport,
            callback=_callback(),
            **dict(_connection_args(budget), code_verifier="short"),
        )

    assert scope.value.code == "GMAIL_PILOT_SCOPE_REJECTED"
    assert state.value.code == "GMAIL_OAUTH_STATE_REJECTED"
    assert redirect.value.code == "GMAIL_OAUTH_REDIRECT_REJECTED"
    assert verifier.value.code == "GMAIL_OAUTH_PKCE_REJECTED"
    assert transport.calls == []
    assert _counts(store) == (0, 0)


def test_connection_rejects_bad_token_results_without_a_message_read() -> None:
    budget, store = _open_budget()
    missing = Scripted([(200, b'{"scope":"https://www.googleapis.com/auth/gmail.readonly"}')])
    broader = Scripted(
        [(200, _grant_body(READONLY_SCOPE + " https://www.googleapis.com/auth/gmail.modify"))]
    )
    metadata = Scripted([(200, _grant_body("https://www.googleapis.com/auth/gmail.metadata"))])
    denied = Scripted([(403, b"{}")])
    timed = TimeoutAt(0, [(200, _grant_body())])
    injected = json.dumps(
        {"access_token": "synthetic\r\nhidden-value", "scope": READONLY_SCOPE}
    ).encode()
    hostile = Scripted([(200, injected)])

    with pytest.raises(PilotRejected) as absent:
        run_readonly_connection(missing, callback=_callback(), **_connection_args(budget))
    with pytest.raises(PilotRejected) as wide:
        run_readonly_connection(broader, callback=_callback(), **_connection_args(budget))
    with pytest.raises(PilotRejected) as wrong:
        run_readonly_connection(metadata, callback=_callback(), **_connection_args(budget))
    with pytest.raises(PilotRejected) as blocked:
        run_readonly_connection(denied, callback=_callback(), **_connection_args(budget))
    with pytest.raises(PilotRejected) as ambiguous:
        run_readonly_connection(timed, callback=_callback(), **_connection_args(budget))
    with pytest.raises(PilotRejected) as leaked:
        run_readonly_connection(hostile, callback=_callback(), **_connection_args(budget))

    assert absent.value.code == "GMAIL_OAUTH_TOKEN_MISSING_ACCESS_TOKEN"
    assert wide.value.code == "GMAIL_PILOT_SCOPE_REJECTED"
    assert wrong.value.code == "GMAIL_PILOT_SCOPE_REJECTED"
    assert blocked.value.code == "GMAIL_PILOT_DENIED"
    assert ambiguous.value.code == "GMAIL_PILOT_TOKEN_AMBIGUOUS"
    assert leaked.value.code == "GMAIL_PILOT_TOKEN_REJECTED"
    assert "hidden-value" not in f"{leaked.value} {leaked.value!r}"
    assert len(timed.calls) == 1
    assert all(call[0] == "POST" for call in missing.calls + broader.calls + metadata.calls)
    assert _counts(store) == (6, 0)


def test_refresh_connection_and_mailbox_mismatch_stop_at_the_right_request() -> None:
    raw = plain_message("Entry: Buy stop $7.23.\n", "<pilot-refresh@example.invalid>")
    responses = [(200, _grant_body())]
    responses.extend(_ready(_listed("provider-refresh"), _rfc822("provider-refresh", raw)))
    transport = Scripted(responses)
    budget, _store = _open_budget()
    evidence = run_readonly_connection(
        transport,
        refresh_token="synthetic-refresh",
        **_connection_args(budget),
    )
    mismatch = Scripted([(200, _grant_body()), _profile()])
    mismatch_budget, mismatch_store = _open_budget()
    with pytest.raises(PilotRejected) as rejected:
        run_readonly_connection(
            mismatch,
            callback=_callback(),
            **dict(_connection_args(mismatch_budget), expected_mailbox="other@example.invalid"),
        )

    assert evidence.messages[0].provider_message_id == "provider-refresh"
    assert evidence.economic_dispatch is False
    assert b"grant_type=refresh_token" in transport.bodies[0]
    assert b"grant_type=authorization_code" not in transport.bodies[0]
    assert "synthetic-refresh" not in repr(evidence)
    assert rejected.value.code == "GMAIL_PILOT_MAILBOX_REJECTED"
    assert [method for method, _url in mismatch.calls] == ["POST", "GET"]
    assert "/messages" not in mismatch.calls[1][1]
    assert _counts(mismatch_store) == (1, 1)


def test_hand_built_grant_and_missing_budget_do_not_dispatch() -> None:
    transport = Scripted([_profile()])
    with pytest.raises(PilotRejected) as unverified:
        TokenGrant(scope=READONLY_SCOPE, access_token="synthetic-access")
    with pytest.raises(PilotRejected) as missing:
        acquire_readonly_messages(
            transport,
            ("label:synthetic",),
            grant=_issued_grant(),
            expected_mailbox=MAILBOX,
        )

    assert unverified.value.code == "GMAIL_PILOT_GRANT_UNVERIFIED"
    assert "synthetic-access" not in f"{unverified.value} {unverified.value!r}"
    assert missing.value.code == "GMAIL_PILOT_BUDGET_UNAVAILABLE"
    assert transport.calls == []


def test_daily_budget_is_restart_safe_and_fail_closed(tmp_path: Path) -> None:
    budget, store = _open_budget()
    observed = store.read()
    DailyBudget(store, lambda: FIXED)
    assert store.read() == observed
    budget.consume_token()
    fresh = DailyBudget(store, lambda: FIXED)
    fresh.consume_get()
    with pytest.raises(PilotRejected) as seeded:
        seed_daily_budget(store, FIXED)
    path = tmp_path / "budget.json"
    file_store = FileBudgetStore(path)
    seed_daily_budget(file_store, FIXED)
    DailyBudget(file_store, lambda: FIXED).consume_get()
    recorded = path.read_text(encoding="utf-8")
    reopened = FileBudgetStore(path)
    assert reopened.read() == recorded
    DailyBudget(reopened, lambda: FIXED).consume_get()
    missing = tmp_path / "missing.json"
    corrupt = tmp_path / "corrupt.json"
    corrupt.write_text("{", encoding="utf-8")
    with pytest.raises(PilotRejected) as absent:
        DailyBudget(FileBudgetStore(missing), lambda: FIXED).consume_token()
    with pytest.raises(PilotRejected) as broken:
        DailyBudget(FileBudgetStore(corrupt), lambda: FIXED).consume_get()
    rolled = DailyBudget(store, lambda: FIXED - 60)
    with pytest.raises(PilotRejected) as rollback:
        rolled.consume_token()

    assert _counts(store) == (1, 1)
    assert seeded.value.code == "GMAIL_PILOT_BUDGET_INVALID"
    assert json.loads(path.read_text(encoding="utf-8"))["read_gets"] == 2
    assert absent.value.code == "GMAIL_PILOT_BUDGET_MISSING"
    assert missing.exists() is False
    assert broken.value.code == "GMAIL_PILOT_BUDGET_INVALID"
    assert corrupt.read_text(encoding="utf-8") == "{"
    assert rollback.value.code == "GMAIL_PILOT_BUDGET_INVALID"


def test_budget_day_boundary_daylight_saving_and_concurrency(tmp_path: Path) -> None:
    start = int(datetime(2026, 11, 14, 23, 30, tzinfo=NY).timestamp())
    later = int(datetime(2026, 11, 15, 0, 30, tzinfo=NY).timestamp())
    clock = [start]
    budget, store = _open_budget(start, tokens=20, clock=clock)
    with pytest.raises(PilotRejected) as exhausted:
        budget.consume_token()
    clock[0] = later
    budget.consume_token()
    early = int(datetime(2026, 3, 8, 1, 30, tzinfo=NY).timestamp())
    sprung = int(datetime(2026, 3, 8, 3, 30, tzinfo=NY).timestamp())
    spring_clock = [early]
    spring, spring_store = _open_budget(early, gets=4, clock=spring_clock)
    spring_clock[0] = sprung
    spring.consume_get()
    first = int(datetime(2026, 11, 1, 1, 30, tzinfo=NY, fold=0).timestamp())
    second = int(datetime(2026, 11, 1, 1, 30, tzinfo=NY, fold=1).timestamp())
    fall_clock = [first]
    fall, fall_store = _open_budget(first, gets=3, clock=fall_clock)
    fall_clock[0] = second
    fall.consume_get()
    shared = MemoryBudgetStore()
    seed_daily_budget(shared, FIXED)
    ok: list[int] = []
    bad: list[str] = []
    guard = threading.Lock()

    def worker() -> None:
        try:
            DailyBudget(shared, lambda: FIXED).consume_token()
        except PilotRejected as exc:
            with guard:
                bad.append(exc.code)
        else:
            with guard:
                ok.append(1)

    threads = [threading.Thread(target=worker) for _index in range(30)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    file_store = FileBudgetStore(tmp_path / "shared.json")
    seed_daily_budget(file_store, FIXED)
    file_ok: list[int] = []

    def file_worker() -> None:
        DailyBudget(FileBudgetStore(tmp_path / "shared.json"), lambda: FIXED).consume_get()
        with guard:
            file_ok.append(1)

    file_threads = [threading.Thread(target=file_worker) for _index in range(8)]
    for thread in file_threads:
        thread.start()
    for thread in file_threads:
        thread.join()
    rolled = json.loads(store.read() or "")
    spring_payload = json.loads(spring_store.read() or "")
    fall_payload = json.loads(fall_store.read() or "")

    assert exhausted.value.code == "GMAIL_PILOT_BUDGET_EXHAUSTED"
    assert rolled["day"] == "2026-11-15"
    assert rolled["token_attempts"] == 1
    assert spring_payload["day"] == "2026-03-08"
    assert spring_payload["read_gets"] == 5
    assert second > first
    assert fall_payload["day"] == "2026-11-01"
    assert fall_payload["read_gets"] == 4
    assert len(ok) == 20
    assert bad == ["GMAIL_PILOT_BUDGET_EXHAUSTED"] * 10
    assert len(file_ok) == 8
    assert json.loads((tmp_path / "shared.json").read_text(encoding="utf-8"))["read_gets"] == 8


def test_operator_grant_rejects_forgeries_and_cannot_enable_the_network(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from swingtrade.gmail_local_connect import (
        ReadonlyRuntimeRejected,
        run_local_windows_readonly_runtime,
    )
    from swingtrade.group4_email.gmail_readonly_pilot import (
        READONLY_CAMPAIGN,
        OperatorGrant,
        RuntimePaths,
        assess_readonly_runtime,
        authenticate_local_grant_evidence,
        grant_mac,
        mailbox_hash,
        standing_network_allowed,
        validate_operator_grant,
    )

    key = b"k" * 32
    document = _grant_document()
    mac = grant_mac(document, key)
    grant = validate_operator_grant(document, mac, key, FIXED)
    forged = dict(document)
    forged["effective"] = True
    forged["attended"] = True
    revoked = dict(document)
    revoked["revoked"] = True
    expired = dict(document)
    expired["expires_at"] = FIXED - 1

    with pytest.raises(PilotRejected) as unverified:
        OperatorGrant(
            capability="readonly",
            campaign=READONLY_CAMPAIGN,
            mailbox_hash=mailbox_hash(MAILBOX),
            expires_at=FIXED + 60,
        )
    with pytest.raises(PilotRejected) as extra:
        validate_operator_grant(forged, grant_mac(forged, key), key, FIXED)
    with pytest.raises(PilotRejected) as edited:
        validate_operator_grant(revoked, mac, key, FIXED)
    with pytest.raises(PilotRejected) as late:
        validate_operator_grant(expired, grant_mac(expired, key), key, FIXED)
    evidence = authenticate_local_grant_evidence(
        expired,
        grant_mac(expired, key),
        key,
        FIXED,
    )

    assert grant.capability == "readonly"
    assert evidence.expired is True
    assert evidence.mailbox_hash == document["mailbox_hash"]
    assert standing_network_allowed(evidence) is False
    assert MAILBOX not in repr(grant)
    assert unverified.value.code == "GMAIL_PILOT_GRANT_UNVERIFIED"
    assert extra.value.code == "GMAIL_PILOT_GRANT_REJECTED"
    assert edited.value.code == "GMAIL_PILOT_GRANT_REJECTED"
    assert late.value.code == "GMAIL_PILOT_GRANT_REJECTED"
    assert standing_network_allowed({"effective": True, "attended": True}) is False
    assert standing_network_allowed(grant) is False
    assert assess_readonly_runtime(document, mac, key=key, now=FIXED) == (
        "GMAIL_OAUTH_LIVE_UNAUTHORIZED"
    )
    assert assess_readonly_runtime(forged, mac, key=None, now=FIXED) == (
        "GMAIL_OAUTH_LIVE_UNAUTHORIZED"
    )
    empty = tmp_path / "empty"
    budget = empty / READONLY_CAMPAIGN
    budget.mkdir(parents=True)
    monkeypatch.setattr(
        "swingtrade.group4_email.gmail_readonly_pilot.production_runtime_paths",
        lambda: RuntimePaths(
            empty / "standing-grant.json",
            empty / "grant-key.bin",
            budget,
            empty / "desktop-client.json",
        ),
    )

    with pytest.raises((LocalOAuthProbeRejected, ReadonlyRuntimeRejected)) as blocked:
        run_local_windows_readonly_runtime()
    assert blocked.value.code in {
        "GMAIL_OAUTH_LIVE_UNAUTHORIZED",
        "GMAIL_PROVIDER_AUTHORIZATION_NOT_YET_EFFECTIVE",
    }


def test_protected_budget_survives_restart_and_rejects_resets(tmp_path: Path) -> None:
    from swingtrade.group4_email.gmail_readonly_pilot import (
        ProtectedBudget,
        SealedFileStore,
        SealedMemoryStore,
        establish_protected_budget,
        protected_budget_file,
    )

    key = b"b" * 32
    directory = tmp_path / "GMAIL-READONLY-SIGNAL-DISCOVERY-20261114-R1"
    store = SealedFileStore(directory)
    establish_protected_budget(store, FIXED, key)
    ProtectedBudget(store, lambda: FIXED, key).consume_token()
    recorded = protected_budget_file(directory).read_text(encoding="utf-8")
    restarted = ProtectedBudget(SealedFileStore(directory), lambda: FIXED, key)
    restarted.consume_get()
    later = int(datetime(2026, 11, 15, 0, 30, tzinfo=NY).timestamp())
    ProtectedBudget(store, lambda: later, key).consume_token()
    rolled_state = json.loads(protected_budget_file(directory).read_text(encoding="utf-8"))
    with pytest.raises(PilotRejected) as rolled:
        ProtectedBudget(store, lambda: FIXED - 60, key).consume_get()
    path = protected_budget_file(directory)
    path.unlink()
    with pytest.raises(PilotRejected) as missing:
        ProtectedBudget(SealedFileStore(directory), lambda: FIXED, key).consume_token()
    other = tmp_path / "other-budget.json"
    other.write_text(recorded, encoding="utf-8")
    with pytest.raises(PilotRejected) as caller_path:
        protected_budget_file(tmp_path)
    memory = SealedMemoryStore()
    establish_protected_budget(memory, FIXED, key)
    ProtectedBudget(memory, lambda: FIXED, key).consume_token()
    tampered = json.loads(memory.read() or "")
    tampered["token_attempts"] = 0
    memory.update(lambda _current: json.dumps(tampered))
    with pytest.raises(PilotRejected) as seal:
        ProtectedBudget(memory, lambda: FIXED, key).consume_token()

    assert json.loads(path.read_text(encoding="utf-8") if path.exists() else "{}") == {}
    assert missing.value.code == "GMAIL_PILOT_BUDGET_MISSING"
    assert path.exists() is False
    assert rolled_state["day"] == "2026-11-15"
    assert rolled_state["token_attempts"] == 1
    assert rolled_state["prior_day"] == "2026-11-14"
    assert rolled_state["prior_token_attempts"] == 1
    assert rolled.value.code == "GMAIL_PILOT_BUDGET_INVALID"
    assert caller_path.value.code == "GMAIL_PILOT_BUDGET_INVALID"
    assert seal.value.code == "GMAIL_PILOT_BUDGET_INVALID"
    assert other.read_text(encoding="utf-8") == recorded
    assert "token_attempts" in recorded


def test_protected_budget_rollover_highwater_concurrency_and_dst(tmp_path: Path) -> None:
    import os
    import subprocess
    import sys

    from swingtrade.group4_email.gmail_readonly_pilot import (
        ProtectedBudget,
        SealedFileStore,
        SealedMemoryStore,
        establish_protected_budget,
        protected_budget_file,
        protected_highwater_file,
    )

    key = b"c" * 32
    restore_dir = tmp_path / "restore" / "GMAIL-READONLY-SIGNAL-DISCOVERY-20261114-R1"
    restore_store = SealedFileStore(restore_dir)
    establish_protected_budget(restore_store, FIXED, key)
    for _index in range(3):
        ProtectedBudget(restore_store, lambda: FIXED, key).consume_token()
    snapshot = protected_budget_file(restore_dir).read_text(encoding="utf-8")
    ProtectedBudget(restore_store, lambda: FIXED, key).consume_token()
    protected_budget_file(restore_dir).write_text(snapshot, encoding="utf-8")
    with pytest.raises(PilotRejected) as restored:
        ProtectedBudget(restore_store, lambda: FIXED, key).consume_token()
    later = int(datetime(2026, 11, 15, 0, 5, tzinfo=NY).timestamp())
    roll_dir = tmp_path / "roll" / "GMAIL-READONLY-SIGNAL-DISCOVERY-20261114-R1"
    roll_store = SealedFileStore(roll_dir)
    establish_protected_budget(roll_store, FIXED, key)
    for _index in range(4):
        ProtectedBudget(roll_store, lambda: FIXED, key).consume_token()
    ProtectedBudget(SealedFileStore(roll_dir), lambda: later, key).consume_get()
    rolled = json.loads(protected_budget_file(roll_dir).read_text(encoding="utf-8"))
    highwater = json.loads(protected_highwater_file(roll_dir).read_text(encoding="utf-8"))
    protected_budget_file(restore_dir).unlink()
    with pytest.raises(PilotRejected) as missing:
        ProtectedBudget(SealedFileStore(restore_dir), lambda: later, key).consume_token()
    with pytest.raises(PilotRejected) as reused:
        establish_protected_budget(SealedFileStore(restore_dir), later, key)

    early = int(datetime(2026, 3, 8, 1, 30, tzinfo=NY).timestamp())
    sprung = int(datetime(2026, 3, 8, 3, 30, tzinfo=NY).timestamp())
    spring_dir = tmp_path / "spring" / "GMAIL-READONLY-SIGNAL-DISCOVERY-20261114-R1"
    spring_store = SealedFileStore(spring_dir)
    establish_protected_budget(spring_store, early, key)
    ProtectedBudget(spring_store, lambda: early, key).consume_get()
    ProtectedBudget(spring_store, lambda: sprung, key).consume_get()
    spring_state = json.loads(protected_budget_file(spring_dir).read_text(encoding="utf-8"))

    first = int(datetime(2026, 11, 1, 1, 30, tzinfo=NY, fold=0).timestamp())
    second = int(datetime(2026, 11, 1, 1, 30, tzinfo=NY, fold=1).timestamp())
    fall_dir = tmp_path / "fall" / "GMAIL-READONLY-SIGNAL-DISCOVERY-20261114-R1"
    fall_store = SealedFileStore(fall_dir)
    establish_protected_budget(fall_store, first, key)
    ProtectedBudget(fall_store, lambda: first, key).consume_get()
    ProtectedBudget(fall_store, lambda: second, key).consume_get()
    fall_state = json.loads(protected_budget_file(fall_dir).read_text(encoding="utf-8"))

    memory = SealedMemoryStore()
    establish_protected_budget(memory, FIXED, key)
    ok: list[int] = []
    bad: list[str] = []
    guard = threading.Lock()

    def worker() -> None:
        try:
            ProtectedBudget(memory, lambda: FIXED, key).consume_token()
        except PilotRejected as exc:
            with guard:
                bad.append(exc.code)
        else:
            with guard:
                ok.append(1)

    threads = [threading.Thread(target=worker) for _index in range(30)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    child_dir = tmp_path / "child" / "GMAIL-READONLY-SIGNAL-DISCOVERY-20261114-R1"
    child_store = SealedFileStore(child_dir)
    establish_protected_budget(child_store, FIXED, key)
    env = os.environ.copy()
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[2] / "src")
    env["PYTHONUTF8"] = "1"
    script = (
        "from datetime import datetime\n"
        "from pathlib import Path\n"
        "from zoneinfo import ZoneInfo\n"
        "from swingtrade.group4_email.gmail_readonly_pilot import (\n"
        "    ProtectedBudget, SealedFileStore,\n"
        ")\n"
        f"directory = Path(r'{child_dir}')\n"
        "zone = ZoneInfo('America/New_York')\n"
        "now = int(datetime(2026, 11, 14, 12, 0, tzinfo=zone).timestamp())\n"
        "ProtectedBudget(SealedFileStore(directory), lambda: now, b'c' * 32).consume_token()\n"
    )
    first_child = subprocess.run(
        [sys.executable, "-c", script],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )
    second_child = subprocess.run(
        [sys.executable, "-c", script],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )
    child_state = json.loads(protected_budget_file(child_dir).read_text(encoding="utf-8"))

    assert restored.value.code == "GMAIL_PILOT_BUDGET_INVALID"
    assert missing.value.code == "GMAIL_PILOT_BUDGET_MISSING"
    assert reused.value.code == "GMAIL_PILOT_BUDGET_INVALID"
    assert rolled["day"] == "2026-11-15"
    assert rolled["read_gets"] == 1
    assert rolled["token_attempts"] == 0
    assert rolled["prior_token_attempts"] == 4
    assert highwater["day"] == "2026-11-15"
    assert highwater["read_gets"] == 1
    assert spring_state["day"] == "2026-03-08"
    assert spring_state["read_gets"] == 2
    assert second > first
    assert fall_state["day"] == "2026-11-01"
    assert fall_state["read_gets"] == 2
    assert len(ok) == 20
    assert bad == ["GMAIL_PILOT_BUDGET_EXHAUSTED"] * 10
    assert first_child.returncode == 0
    assert second_child.returncode == 0
    assert child_state["token_attempts"] == 2


def test_readonly_transport_ignores_proxies_and_verifies_tls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import ssl
    from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request

    from swingtrade.group4_email.gmail_readonly_pilot import (
        bounded_body,
        readonly_opener,
        retry_class,
    )

    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
    opener = readonly_opener()
    rendered = " ".join(type(item).__name__ for item in opener.handlers)
    https = [item for item in opener.handlers if isinstance(item, HTTPSHandler)]
    redirects = [item for item in opener.handlers if isinstance(item, HTTPRedirectHandler)]
    hostile = Request("https://evil.example/path")

    assert "127.0.0.1:9" not in rendered
    assert "ProxyHandler" not in rendered
    assert https[0]._context is not None
    assert https[0]._context.check_hostname is True
    assert https[0]._context.verify_mode == ssl.CERT_REQUIRED
    with pytest.raises(PilotRejected) as wrong_host:
        https[0].https_open(hostile)
    with pytest.raises(PilotRejected) as redirect:
        redirects[0].redirect_request(hostile, None, 302, "moved", {}, "https://evil.example/")
    assert wrong_host.value.code == "GMAIL_PILOT_ENDPOINT_REJECTED"
    assert redirect.value.code == "GMAIL_PILOT_REDIRECT_REJECTED"
    assert retry_class(429) == "RETRYABLE_GET"
    assert retry_class(401) == "DENIED"
    assert retry_class(302) == "REDIRECT_REJECTED"
    with pytest.raises(PilotRejected) as oversized:
        bounded_body(b"x" * 65537)
    assert oversized.value.code == "GMAIL_PILOT_RESPONSE_OVERSIZED"
    assert bounded_body(b"x" * 80000, limit=524288) == b"x" * 80000
    with pytest.raises(PilotRejected) as message_cap:
        bounded_body(b"x" * 524289, limit=524288)
    assert message_cap.value.code == "GMAIL_PILOT_RESPONSE_OVERSIZED"
    assert "urlopen" not in MODULE.read_text(encoding="utf-8")


def test_bound_transport_uses_a_higher_cap_only_for_message_gets() -> None:
    class _Body:
        def __init__(self, raw: bytes) -> None:
            self.status = 200
            self.raw = raw

        def read(self, size: int) -> bytes:
            return self.raw[:size]

        def close(self) -> None:
            return None

    class _Opener:
        def __init__(self, raw: bytes) -> None:
            self.raw = raw

        def open(self, request: object, timeout: int = 0) -> object:
            return _Body(self.raw)

    newsletter = b'{"id":"provider-news","payload":{"mimeType":"text/plain"}}' + (
        b" " * 80000
    )
    message_url = API + "/messages/provider-news?format=full"
    profile_url = API + "/profile"
    BoundOpenerTransport(_Opener(newsletter)).exchange("GET", message_url)  # type: ignore[arg-type]
    with pytest.raises(PilotRejected) as profile:
        BoundOpenerTransport(_Opener(b"x" * 65537)).exchange(  # type: ignore[arg-type]
            "GET",
            profile_url,
        )
    metadata = (
        API
        + "/messages/provider-news?format=metadata&metadataHeaders=From"
        + "&metadataHeaders=Subject&metadataHeaders=Date"
    )

    assert profile.value.code == "GMAIL_PILOT_RESPONSE_OVERSIZED"
    assert _reject_url(metadata) == ""
    assert _reject_url(API + "/messages/provider-news?format=raw") == (
        "GMAIL_PILOT_ENDPOINT_REJECTED"
    )


def test_mock_custody_releases_and_native_read_stays_closed() -> None:
    from swingtrade.gmail_credential.errors import CredentialOperationError
    from swingtrade.gmail_credential.mock_port import MockCredentialPort
    from swingtrade.gmail_credential.secret import synthetic_fixture
    from swingtrade.group4_email.gmail_readonly_pilot import (
        exercise_mock_custody,
        native_credential_read,
    )

    secret = synthetic_fixture(b"synthetic-refresh-material")
    port = MockCredentialPort()
    assert exercise_mock_custody(secret, port) == "CUSTODY_SHAPE_PASS"
    assert port.live_allocation_count() == 0
    assert port.release_count >= 1
    port.raise_after_read = True
    with pytest.raises(CredentialOperationError) as failed:
        port.read_attempts = port.read_attempts
        from swingtrade.gmail_credential.adapter import GmailCredentialAdapter

        GmailCredentialAdapter(port).retrieve()
    with pytest.raises(PilotRejected) as native:
        native_credential_read()

    assert failed.value.code == "read_consumer_failed"
    assert "synthetic-refresh-material" not in f"{failed.value} {failed.value!r}"
    assert native.value.code == "GMAIL_OAUTH_LIVE_UNAUTHORIZED"
    assert port.live_allocation_count() == 0


def test_fixture_receipt_handoff_does_not_admit_real_message_ids() -> None:
    from swingtrade.group4_email.gmail_readonly_pilot import READONLY_CAMPAIGN, handoff_mime
    from swingtrade.instruction_receipt import InMemoryReceiptStore

    store = InMemoryReceiptStore()
    accepted = plain_message(body("tday_dated.txt"), "<pilot-success@example.invalid>")
    first = handoff_mime(accepted, "provider-success", store)
    replay = handoff_mime(accepted, "provider-success", store)
    recognized = plain_message(body("tday_dated.txt"), "<abc123+tag@mail.example.com>")
    held = handoff_mime(recognized, "provider-real", store)
    forwarded = plain_message(
        "---------- Forwarded message ---------\n" + body("tday_undated.txt"),
        "<forward@example.invalid>",
    )
    quarantine = handoff_mime(forwarded, "provider-forward", store)

    assert first.classification == "ACCEPT"
    assert first.replay_kind == "NEW"
    assert first.campaign == READONLY_CAMPAIGN
    assert replay.replay_kind == "REPLAY"
    assert replay.receipt_key == first.receipt_key
    assert held.classification == "NON_ACTIONABLE"
    assert held.receipt_key is None
    assert held.replay_kind is None
    assert quarantine.classification == "QUARANTINE"
    assert quarantine.receipt_key is None
    assert len(store) == 1
    assert MAILBOX not in repr(first)
    assert "synthetic-access" not in repr(first)


_GRANT_KEY = b"k" * 32


def _grant_document() -> dict[str, object]:
    from swingtrade.group4_email.gmail_readonly_pilot import (
        READONLY_CAMPAIGN,
        mailbox_commitment,
    )

    return {
        "budget_id": READONLY_CAMPAIGN,
        "campaign": READONLY_CAMPAIGN,
        "capability": "readonly",
        "custody_target": "swing-trading/lane3/gmail/dev/refresh-token",
        "decision": "LANE1_GMAIL_STANDING_READONLY_CONNECTION_AUTHORIZED",
        "scope": "https://www.googleapis.com/auth/gmail.readonly",
        "selector": "from:signals@example.invalid",
        "endpoints": [
            "https://oauth2.googleapis.com/token",
            "https://gmail.googleapis.com/gmail/v1/users/me/",
        ],
        "expires_at": FIXED + 3600,
        "mailbox_hash": mailbox_commitment(MAILBOX, _GRANT_KEY),
        "methods": ["GET", "POST"],
        "not_before": FIXED - 10,
        "revoked": False,
        "runtime": "win32",
    }


class _Port:
    def __init__(self, material: bytes = b"synthetic-refresh", fail: str | None = None) -> None:
        self.material = bytearray(material)
        self.fail = fail
        self.reads = 0
        self.releases = 0

    def read(self) -> bytes:
        self.reads += 1
        if self.fail is not None:
            raise PilotRejected(self.fail)
        return bytes(self.material)

    def release(self) -> None:
        self.releases += 1
        self.material = bytearray(b"\x00" * len(self.material))


class _Bindings:
    def __init__(
        self,
        blob: bytes = b"synthetic-refresh",
        *,
        fail_copy: bool = False,
        fail_free: bool = False,
    ) -> None:
        self.blob = blob
        self.fail_copy = fail_copy
        self.fail_free = fail_free
        self.reads = 0
        self.frees = 0

    def cred_read(self, _target: str, pointer: list[object]) -> bool:
        self.reads += 1
        pointer[0] = object()
        return True

    def copy_blob(self, _pointer: list[object]) -> bytes:
        if self.fail_copy:
            raise RuntimeError("copy failed")
        return self.blob

    def cred_free(self, pointer: list[object]) -> None:
        self.frees += 1
        pointer[0] = None
        if self.fail_free:
            raise RuntimeError("free failed")


def _prepare(
    root: Path,
    document: dict[str, object] | None = None,
    *,
    mac: str | None = None,
    key: bytes = b"k" * 32,
    write_grant: bool = True,
) -> object:
    from swingtrade.group4_email.gmail_readonly_pilot import (
        READONLY_CAMPAIGN,
        RuntimePaths,
        grant_mac,
    )

    budget = root / READONLY_CAMPAIGN
    budget.mkdir(parents=True)
    (root / "grant-key.bin").write_bytes(key)
    if write_grant:
        chosen = _grant_document() if document is None else document
        signature = grant_mac(chosen, key) if mac is None else mac
        (root / "standing-grant.json").write_text(
            json.dumps({"document": chosen, "mac": signature}),
            encoding="utf-8",
        )
    (root / "desktop-client.json").write_text(
        json.dumps({"installed": {"client_id": "synthetic-client"}}),
        encoding="utf-8",
    )
    return RuntimePaths(
        root / "standing-grant.json",
        root / "grant-key.bin",
        budget,
        root / "desktop-client.json",
    )


def _seal(paths: object, key: bytes = b"k" * 32) -> None:
    from swingtrade.group4_email.gmail_readonly_pilot import (
        SealedFileStore,
        establish_protected_budget,
    )

    establish_protected_budget(SealedFileStore(paths.budget_dir), FIXED, key)  # type: ignore[attr-defined]


def test_authorized_runtime_fails_closed_until_a_real_grant(tmp_path: Path) -> None:
    import ssl

    from swingtrade.group4_email.gmail_readonly_pilot import (
        BoundOpenerTransport,
        PilotRejected,
        execute_trusted_runtime,
        native_credential_read,
        read_native_credential,
        readonly_opener,
    )

    def run(
        name: str,
        document: dict[str, object] | None = None,
        *,
        mac: str | None = None,
        key: bytes = b"k" * 32,
        write_grant: bool = True,
        seal: bool = False,
        transport: Scripted | None = None,
        port: _Port | None = None,
        live: bool = False,
    ) -> object:
        paths = _prepare(
            tmp_path / name,
            document,
            mac=mac,
            key=key,
            write_grant=write_grant,
        )
        if seal:
            _seal(paths, key)
        holder = port or _Port()
        calls = {"count": 0}

        def factory() -> _Port:
            calls["count"] += 1
            return holder

        if live:
            return execute_trusted_runtime(paths, now=FIXED, transport=None)  # type: ignore[arg-type]
        try:
            result = execute_trusted_runtime(
                paths,  # type: ignore[arg-type]
                now=FIXED,
                transport=transport or Scripted([]),
                custody_factory=factory,
            )
        except PilotRejected as rejected:
            assert calls["count"] == 0 or holder.reads == holder.releases
            return rejected
        assert calls["count"] == 1
        assert holder.reads == 1
        assert holder.releases == 1
        return result

    missing = run("missing", write_grant=False, key=b"x")
    forged = run("forged", mac="ab" * 32)
    expired = dict(_grant_document())
    expired["expires_at"] = FIXED
    late = run("expired", expired)
    revoked = dict(_grant_document())
    revoked["revoked"] = True
    stopped = run("revoked", revoked)
    wrong_box = dict(_grant_document())
    wrong_box["mailbox_hash"] = "ab" * 32
    mailbox = run(
        "mailbox",
        wrong_box,
        seal=True,
        transport=Scripted(
            [
                _json({"access_token": "synthetic-access", "scope": READONLY_SCOPE}),
                _profile(),
            ]
        ),
    )
    campaign = dict(_grant_document())
    campaign["campaign"] = "OTHER-CAMPAIGN"
    campaign["budget_id"] = "OTHER-CAMPAIGN"
    other = run("campaign", campaign)
    scope = dict(_grant_document())
    scope["scope"] = "https://www.googleapis.com/auth/gmail.metadata"
    metadata = run("scope", scope)
    runtime = dict(_grant_document())
    runtime["runtime"] = "linux"
    platform = run("runtime", runtime)
    custody = dict(_grant_document())
    custody["custody_target"] = "swing-trading/other"
    target = run("custody", custody)
    budget = run("budget", seal=False)
    corrupt_paths = _prepare(tmp_path / "corrupt")
    _seal(corrupt_paths)
    budget_file = corrupt_paths.budget_dir / "budget.json"  # type: ignore[attr-defined]
    budget_file.write_text(
        "deleted",
        encoding="utf-8",
    )
    corrupt_port = _Port()
    with pytest.raises(PilotRejected) as corrupt:
        execute_trusted_runtime(
            corrupt_paths,  # type: ignore[arg-type]
            now=FIXED,
            transport=Scripted([]),
            custody_factory=lambda: corrupt_port,
        )
    with pytest.raises(PilotRejected) as blocked_live:
        run("live", seal=True, live=True)

    opener = readonly_opener()
    names = ",".join(type(handler).__name__ for handler in opener.handlers)
    hostile = BoundOpenerTransport(opener)

    class _Redirect:
        def open(self, _request: object, timeout: int = 0) -> object:
            raise PilotRejected("GMAIL_PILOT_REDIRECT_REJECTED")

    class _Tls:
        def open(self, _request: object, timeout: int = 0) -> object:
            raise ssl.SSLError("synthetic")

    with pytest.raises(PilotRejected) as wrong_host:
        hostile.exchange("GET", "https://evil.example/messages")
    with pytest.raises(PilotRejected) as redirect:
        BoundOpenerTransport(_Redirect()).exchange(
            "GET",
            "https://gmail.googleapis.com/gmail/v1/users/me/profile",
        )
    with pytest.raises(PilotRejected) as tls:
        BoundOpenerTransport(_Tls()).exchange(
            "GET",
            "https://gmail.googleapis.com/gmail/v1/users/me/profile",
        )
    native = _Bindings()
    with pytest.raises(PilotRejected) as unread:
        native_credential_read()
    with pytest.raises(PilotRejected) as wrong_native:
        read_native_credential("swing-trading/other", native)
    failed_copy = _Bindings(fail_copy=True)
    with pytest.raises(PilotRejected):
        read_native_credential(
            "swing-trading/lane3/gmail/dev/refresh-token",
            failed_copy,
        )
    failed_free = _Bindings(fail_free=True)
    with pytest.raises(PilotRejected):
        read_native_credential(
            "swing-trading/lane3/gmail/dev/refresh-token",
            failed_free,
        )
    raw = (
        b"Message-ID: <outside@signals.example>\r\n"
        b"From: signals@example.invalid\r\n"
        b"Subject: Desk note\r\n"
        b"Date: Sat, 14 Nov 2026 17:00:00 +0000\r\n"
        b"\r\n"
        b"not a signal\r\n"
    )
    scripted = Scripted(
        [
            _json({"access_token": "synthetic-access", "scope": READONLY_SCOPE}),
            _profile(),
            _labels(),
            _listed("provider-1"),
            _rfc822("provider-1", raw),
        ]
    )
    inspected = run("connected", seal=True, transport=scripted)
    empty = Scripted(
        [
            _json({"access_token": "synthetic-access", "scope": READONLY_SCOPE}),
            _profile(),
            _labels(),
            _json({"messages": []}),
        ]
    )
    quiet = run("quiet", seal=True, transport=empty)
    mismatched = Scripted(
        [
            _json({"access_token": "synthetic-access", "scope": READONLY_SCOPE}),
            _json({"emailAddress": "other@example.invalid", "messagesTotal": 1, "threadsTotal": 1}),
        ]
    )
    rejected_box = run("profile", seal=True, transport=mismatched)
    malformed = run("token", seal=True, transport=Scripted([(200, b"{")]))
    denied = run(
        "denied",
        seal=True,
        transport=Scripted(
            [
                _json({"access_token": "synthetic-access", "scope": READONLY_SCOPE}),
                (403, b"{}"),
            ]
        ),
    )
    failed_port = run("credential", seal=True, port=_Port(fail="GMAIL_PILOT_CUSTODY_REJECTED"))

    assert missing.code == "GMAIL_OAUTH_LIVE_UNAUTHORIZED"  # type: ignore[attr-defined]
    assert forged.code == "GMAIL_PILOT_GRANT_REJECTED"  # type: ignore[attr-defined]
    assert late.code == "GMAIL_PILOT_GRANT_REJECTED"  # type: ignore[attr-defined]
    assert stopped.code == "GMAIL_PILOT_GRANT_REJECTED"  # type: ignore[attr-defined]
    assert mailbox.code == "GMAIL_PILOT_MAILBOX_REJECTED"  # type: ignore[attr-defined]
    assert other.code == "GMAIL_PILOT_GRANT_REJECTED"  # type: ignore[attr-defined]
    assert metadata.code == "GMAIL_PILOT_GRANT_REJECTED"  # type: ignore[attr-defined]
    assert platform.code == "GMAIL_PILOT_GRANT_REJECTED"  # type: ignore[attr-defined]
    assert target.code == "GMAIL_PILOT_GRANT_REJECTED"  # type: ignore[attr-defined]
    assert budget.code == "GMAIL_PILOT_BUDGET_INVALID"  # type: ignore[attr-defined]
    assert corrupt.value.code == "GMAIL_PILOT_BUDGET_INVALID"
    assert corrupt_port.reads == 0
    assert blocked_live.value.code == "GMAIL_PILOT_GRANT_REJECTED"
    assert "ProxyHandler" not in names
    assert wrong_host.value.code == "GMAIL_PILOT_ENDPOINT_REJECTED"
    assert redirect.value.code == "GMAIL_PILOT_REDIRECT_REJECTED"
    assert tls.value.code == "GMAIL_PILOT_TLS_REJECTED"
    assert unread.value.code == "GMAIL_OAUTH_LIVE_UNAUTHORIZED"
    assert wrong_native.value.code == "GMAIL_PILOT_CUSTODY_REJECTED"
    assert native.reads == 0
    assert failed_copy.frees == 1
    assert failed_free.frees == 1
    assert inspected.code == "READONLY_RUNTIME_INJECTED_PASS"  # type: ignore[attr-defined]
    assert inspected.transport_mode == "injected"  # type: ignore[attr-defined]
    assert inspected.economic_dispatch is False  # type: ignore[attr-defined]
    assert inspected.profile_matched is True  # type: ignore[attr-defined]
    assert inspected.message_count == 1  # type: ignore[attr-defined]
    assert inspected.classifications == ("NON_ACTIONABLE",)  # type: ignore[attr-defined]
    assert inspected.senders == ("signals@example.invalid",)  # type: ignore[attr-defined]
    assert inspected.provider_refs == ("provider-1",)  # type: ignore[attr-defined]
    assert inspected.signal_hints == (False,)  # type: ignore[attr-defined]
    assert inspected.signal_categories == ("MARKET_COMMENTARY",)  # type: ignore[attr-defined]
    assert inspected.rfc_recognized == (True,)  # type: ignore[attr-defined]
    assert inspected.subjects == ("Desk note",)  # type: ignore[attr-defined]
    received = ("Sat, 14 Nov 2026 17:00:00 +0000",)
    assert inspected.received_at == received  # type: ignore[attr-defined]
    assert "not a signal" not in repr(inspected)
    assert inspected.token_attempts == 1  # type: ignore[attr-defined]
    assert inspected.read_gets == 4  # type: ignore[attr-defined]
    assert quiet.message_count == 0  # type: ignore[attr-defined]
    assert quiet.read_gets == 3  # type: ignore[attr-defined]
    assert rejected_box.code == "GMAIL_PILOT_MAILBOX_REJECTED"  # type: ignore[attr-defined]
    assert malformed.code == "GMAIL_OAUTH_TOKEN_RESPONSE_MALFORMED"  # type: ignore[attr-defined]
    assert denied.code == "GMAIL_PILOT_DENIED"  # type: ignore[attr-defined]
    assert failed_port.code == "GMAIL_PILOT_CUSTODY_REJECTED"  # type: ignore[attr-defined]
    rendered = repr(inspected)
    assert inspected.senders == (MAILBOX,)  # type: ignore[attr-defined]
    assert "synthetic-access" not in rendered
    assert "synthetic-refresh" not in rendered
    assert all("attachments" not in url for _method, url in scripted.calls)
    assert scripted.calls[0][0] == "POST"
    assert [method for method, _url in scripted.calls].count("GET") == 4


def test_attended_login_exchanges_once_without_canonical_access() -> None:
    from swingtrade.gmail_local_connect import attend_readonly_login
    from swingtrade.group4_email.gmail_readonly_pilot import (
        DailyBudget,
        MemoryBudgetStore,
        mailbox_hash,
        seed_daily_budget,
    )

    class _Browser:
        def __init__(self) -> None:
            self.requests: list[object] = []

        def open(self, request: object) -> None:
            self.requests.append(request)

    class _Listener:
        def __init__(self, browser: _Browser, *, mismatch: bool = False) -> None:
            self.browser = browser
            self.mismatch = mismatch

        def bind(self) -> int:
            return 8765

        def wait(self, _timeout: int) -> tuple[tuple[str, str], ...]:
            if self.mismatch:
                return (("code", "synthetic-code"), ("state", "not-the-state"))
            request = self.browser.requests[0]
            state = dict(request.parameters)["state"]  # type: ignore[attr-defined]
            return (("code", "synthetic-code"), ("state", state))

        def close(self) -> None:
            return None

    class _Once(Scripted):
        def exchange(
            self,
            method: str,
            url: str,
            body: bytes = b"",
            bearer: str | None = None,
        ) -> tuple[int, bytes]:
            self.calls.append((method, url))
            raise TimeoutError

    stored: list[str] = []
    browser = _Browser()
    store = MemoryBudgetStore()
    seed_daily_budget(store, FIXED)
    budget = DailyBudget(store, lambda: FIXED)
    scripted = Scripted(
        [
            _json(
                {
                    "access_token": "synthetic-access",
                    "refresh_token": "synthetic-refresh",
                    "scope": READONLY_SCOPE,
                }
            ),
            _profile(),
            _labels(),
            _json({"messages": []}),
        ]
    )
    evidence = attend_readonly_login(
        client_id="synthetic-client",
        listener=_Listener(browser),  # type: ignore[arg-type]
        browser=browser,  # type: ignore[arg-type]
        transport=scripted,
        budget=budget,
        selectors=("from:signals@example.invalid",),
        expected_mailbox_hash=mailbox_hash(MAILBOX),
        store_refresh=stored.append,
    )
    scope = dict(browser.requests[0].parameters)["scope"]  # type: ignore[attr-defined]
    posts = [call for call in scripted.calls if call[0] == "POST"]
    boom = _Once([])
    browser_two = _Browser()
    with pytest.raises(PilotRejected) as timed:
        attend_readonly_login(
            client_id="synthetic-client",
            listener=_Listener(browser_two),  # type: ignore[arg-type]
            browser=browser_two,  # type: ignore[arg-type]
            transport=boom,
            budget=budget,
            selectors=("from:signals@example.invalid",),
            expected_mailbox_hash=mailbox_hash(MAILBOX),
            store_refresh=stored.append,
        )
    browser_three = _Browser()
    quiet = Scripted([])
    with pytest.raises(LocalOAuthProbeRejected):
        attend_readonly_login(
            client_id="synthetic-client",
            listener=_Listener(browser_three, mismatch=True),  # type: ignore[arg-type]
            browser=browser_three,  # type: ignore[arg-type]
            transport=quiet,
            budget=budget,
            selectors=("from:signals@example.invalid",),
            expected_mailbox_hash=mailbox_hash(MAILBOX),
            store_refresh=stored.append,
        )

    assert scope == READONLY_SCOPE
    assert len(posts) == 1
    assert stored == ["synthetic-refresh"]
    assert evidence.economic_dispatch is False
    assert "synthetic-refresh" not in repr(evidence)
    assert timed.value.code == "GMAIL_PILOT_TOKEN_AMBIGUOUS"
    assert len(boom.calls) == 1
    assert quiet.calls == []


def test_oauth_and_gmail_denials_are_distinct_and_sanitized() -> None:
    from io import BytesIO
    from urllib.error import HTTPError

    class _Opener:
        def open(self, request: object, timeout: int = 0) -> object:
            del request, timeout
            raise HTTPError(
                "https://oauth2.googleapis.com/token",
                401,
                "hidden detail",
                hdrs=None,
                fp=BytesIO(b'{"error":"invalid_client","error_description":"secret-detail"}'),
            )

    status, raw = BoundOpenerTransport(_Opener()).exchange(  # type: ignore[arg-type]
        "POST",
        "https://oauth2.googleapis.com/token",
        b"grant_type=refresh_token",
    )
    budget, _store = _open_budget()
    refresh = build_refresh_request(
        refresh_token="synthetic-refresh",
        client_id="synthetic-client",
    ).form
    with pytest.raises(PilotRejected) as client:
        exchange_readonly_grant(Scripted([(status, raw)]), refresh, budget=budget)
    with pytest.raises(PilotRejected) as reused:
        exchange_readonly_grant(
            Scripted([(400, b'{"error":"invalid_grant"}')]),
            _token_form(),
            budget=budget,
        )
    with pytest.raises(PilotRejected) as revoked:
        exchange_readonly_grant(
            Scripted([(400, b'{"error":"invalid_grant","error_description":"revoked-secret"}')]),
            refresh,
            budget=budget,
        )
    scope_body = b'{"error":{"errors":[{"reason":"insufficientPermissions"}]}}'
    with pytest.raises(PilotRejected) as scope:
        _acquire(Scripted([(403, scope_body)]), ("label:synthetic",))
    with pytest.raises(PilotRejected) as generic:
        _acquire(
            Scripted([(403, b'{"error":{"errors":[{"reason":"forbidden"}]}}')]),
            ("label:synthetic",),
        )

    assert status == 401
    assert client.value.code == "GMAIL_OAUTH_INVALID_CLIENT"
    assert reused.value.code == "GMAIL_OAUTH_CODE_REJECTED"
    assert revoked.value.code == "GMAIL_OAUTH_REFRESH_REVOKED"
    assert scope.value.code == "GMAIL_PILOT_SCOPE_REJECTED"
    assert generic.value.code == "GMAIL_PILOT_DENIED"
    rendered = f"{client.value} {reused.value} {revoked.value}"
    assert "secret-detail" not in rendered
    assert "revoked-secret" not in rendered
    assert "hidden detail" not in rendered
    marker = (
        "LANE1_GMAIL_STANDING_READONLY_CONNECTION_AUTHORIZED "
        "EFFECTIVE campaign=GMAIL-READONLY-SIGNAL-DISCOVERY-20261114-R1"
    )
    assert canonical_standing_access_effective(marker) is False


def test_cutoff_ledger_and_failed_refresh_keep_the_prior_token() -> None:
    raw = plain_message(body("tday_dated.txt"), "<pilot-cutoff@example.invalid>")
    old = _json(
        {
            "id": "provider-old",
            "internalDate": "1700000000000",
            "payload": {"mimeType": "message/rfc822", "body": {"data": _encoded(raw)}},
        }
    )
    new = _json(
        {
            "id": "provider-new",
            "internalDate": "1760000000000",
            "payload": {"mimeType": "message/rfc822", "body": {"data": _encoded(raw)}},
        }
    )
    ledger = IngestionLedger()
    evidence = _acquire(
        Scripted([*_ready(_listed("provider-old", "provider-new"), old, new)]),
        ("label:synthetic",),
        limit=2,
        not_before_ms=1750000000000,
        ledger=ledger,
    )
    stored: list[str] = []
    budget, _store = _open_budget()
    args = _connection_args(budget)
    args["expected_mailbox"] = "other@example.invalid"
    with pytest.raises(PilotRejected) as mismatch:
        run_readonly_connection(
            Scripted([(200, _grant_body(refresh=True)), _profile()]),
            refresh_token="synthetic-refresh",
            refresh_sink=stored.append,
            **args,
        )
    with pytest.raises(PilotRejected) as consent:
        run_readonly_connection(
            Scripted([(200, _grant_body())]),
            callback=(("error", "access_denied"), ("state", STATE)),
            **_connection_args(_open_budget()[0]),
        )

    assert evidence.messages[0].reasons == ("GMAIL_PILOT_BEFORE_CUTOFF",)
    eastern = evidence.messages[1].received_at
    assert eastern.endswith("EDT") or eastern.endswith("EST")
    assert "provider-old" not in ledger.snapshot()
    assert ledger.watermark_ms() == 1760000000000
    restored = IngestionLedger.load(ledger.snapshot())
    restored.discover("provider-gap", 1690000000000)
    restored.retryable("provider-gap")
    assert restored.watermark_ms() is None
    later = IngestionLedger.load(ledger.snapshot())
    later.discover("provider-later", 1760000001000)
    later.retryable("provider-later")
    assert later.watermark_ms() == 1760000000000
    assert mismatch.value.code == "GMAIL_PILOT_MAILBOX_REJECTED"
    assert stored == []
    assert consent.value.code == "GMAIL_OAUTH_CONSENT_REJECTED"


def test_canonical_decision_rejects_forged_grants_and_does_not_open_network() -> None:
    blob = "a" * 40
    tree = "b" * 40
    now = FIXED
    local_grant = _grant_document()
    anchor = {
        "campaign": local_grant["campaign"],
        "custody_target": "swing-trading/lane3/gmail/dev/refresh-token",
        "decision": "LANE1_GMAIL_STANDING_READONLY_CONNECTION_AUTHORIZED",
        "expires_at": now + 3600,
        "integrated_commit": "c" * 40,
        "integrated_tree": tree,
        "mailbox_hash": local_grant["mailbox_hash"],
        "not_before": now - 10,
        "revoked": False,
        "runtime": "win32",
        "scope": READONLY_SCOPE,
        "selector": "from:signals@example.invalid",
        "verifier": "bc-3fc54c7b-8f8e-4f41-8e2c-c3fd1f5906f7",
    }
    facts = {
        "now": now,
        "ancestor": True,
        "tree": tree,
        "source_blob": blob,
        "recorded_blob": blob,
    }
    assert evaluate_canonical_authorization(anchor, **facts) == "GMAIL_CANONICAL_GRANT_SHAPE_PASS"
    assert evaluate_canonical_authorization(None, **facts) == (
        "GMAIL_PROVIDER_AUTHORIZATION_NOT_YET_EFFECTIVE"
    )
    forged = dict(anchor, decision="SELF_ISSUED")
    expired = dict(anchor, expires_at=now - 1)
    revoked = dict(anchor, revoked=True)
    wrong_scope = dict(anchor, scope=READONLY_SCOPE + ".extra")
    wrong_campaign = dict(anchor, campaign="OTHER-CAMPAIGN")
    wrong_runtime = dict(anchor, runtime="linux")
    wrong_custody = dict(anchor, custody_target="other/target")
    assert evaluate_canonical_authorization(forged, **facts) == "GMAIL_PILOT_GRANT_REJECTED"
    assert evaluate_canonical_authorization(expired, **facts) == "GMAIL_PILOT_GRANT_REJECTED"
    assert evaluate_canonical_authorization(revoked, **facts) == "GMAIL_PILOT_GRANT_REJECTED"
    assert evaluate_canonical_authorization(wrong_scope, **facts) == "GMAIL_PILOT_GRANT_REJECTED"
    assert evaluate_canonical_authorization(wrong_campaign, **facts) == "GMAIL_PILOT_GRANT_REJECTED"
    assert evaluate_canonical_authorization(wrong_runtime, **facts) == "GMAIL_PILOT_GRANT_REJECTED"
    assert evaluate_canonical_authorization(wrong_custody, **facts) == "GMAIL_PILOT_GRANT_REJECTED"
    assert evaluate_canonical_authorization(anchor, **dict(facts, ancestor=False)) == (
        "GMAIL_PILOT_CANONICAL_MISMATCH"
    )
    assert evaluate_canonical_authorization(anchor, **dict(facts, tree="d" * 40)) == (
        "GMAIL_PILOT_CANONICAL_MISMATCH"
    )
    assert evaluate_canonical_authorization(anchor, **dict(facts, source_blob="e" * 40)) == (
        "GMAIL_PILOT_CANONICAL_MISMATCH"
    )
    assert canonical_standing_access_effective(anchor) is False
    _match_grant_to_anchor(local_grant, anchor)
    other = dict(local_grant, mailbox_hash="ab" * 32)
    with pytest.raises(PilotRejected) as mismatch:
        _match_grant_to_anchor(other, anchor)
    assert mismatch.value.code == "GMAIL_PILOT_MAILBOX_REJECTED"


def test_hmac_profile_binding_rejects_sha256_and_wrong_keys() -> None:
    from swingtrade.group4_email.gmail_readonly_pilot import (
        mailbox_commitment,
        mailbox_hash,
        verify_mailbox_commitment,
    )

    pepper = _GRANT_KEY
    other = b"o" * 32
    bound = mailbox_commitment(MAILBOX, pepper)
    raw = plain_message(body("tday_dated.txt"), "<pilot-hmac@example.invalid>")

    def accept(address: str) -> bool:
        return verify_mailbox_commitment(address, bound, pepper)

    def wrong_key(address: str) -> bool:
        return verify_mailbox_commitment(address, bound, other)

    def missing_key(address: str) -> bool:
        return verify_mailbox_commitment(address, bound, b"short")

    def foreign(address: str) -> bool:
        return verify_mailbox_commitment(
            address,
            mailbox_commitment("other@example.invalid", pepper),
            pepper,
        )

    evidence = _acquire(
        Scripted([*_ready(_listed("provider-hmac"), _rfc822("provider-hmac", raw))]),
        ("label:synthetic",),
        mailbox_verifier=accept,
    )
    with pytest.raises(PilotRejected) as wrong_box:
        _acquire(
            Scripted([*_ready(_listed("provider-hmac"), _rfc822("provider-hmac", raw))]),
            ("label:synthetic",),
            mailbox_verifier=foreign,
        )
    with pytest.raises(PilotRejected) as bad_key:
        _acquire(
            Scripted([*_ready(_listed("provider-hmac"), _rfc822("provider-hmac", raw))]),
            ("label:synthetic",),
            mailbox_verifier=wrong_key,
        )
    with pytest.raises(PilotRejected) as missing:
        _acquire(
            Scripted([*_ready(_listed("provider-hmac"), _rfc822("provider-hmac", raw))]),
            ("label:synthetic",),
            mailbox_verifier=missing_key,
        )
    legacy = _acquire(
        Scripted([*_ready(_listed("provider-hmac"), _rfc822("provider-hmac", raw))]),
        ("label:synthetic",),
        expected_mailbox_hash=mailbox_hash(MAILBOX),
    )

    assert evidence.messages[0].provider_message_id == "provider-hmac"
    assert bound != mailbox_hash(MAILBOX)
    assert verify_mailbox_commitment(MAILBOX, bound, pepper) is True
    assert verify_mailbox_commitment(MAILBOX, bound, other) is False
    assert verify_mailbox_commitment(MAILBOX, mailbox_hash(MAILBOX), pepper) is False
    assert wrong_box.value.code == "GMAIL_PILOT_MAILBOX_REJECTED"
    assert bad_key.value.code == "GMAIL_PILOT_MAILBOX_REJECTED"
    assert missing.value.code == "GMAIL_PILOT_MAILBOX_REJECTED"
    assert MAILBOX not in f"{wrong_box.value} {bad_key.value} {missing.value}"
    assert "synthetic-access" not in f"{wrong_box.value} {evidence!r}"
    assert legacy.messages[0].provider_message_id == "provider-hmac"


def test_trusted_runtime_hmac_happy_path_rejects_legacy_sha256(tmp_path: Path) -> None:
    import inspect

    from swingtrade.group4_email.gmail_readonly_pilot import (
        execute_trusted_runtime,
        mailbox_hash,
        verify_mailbox_commitment,
    )

    raw = (
        b"Message-ID: <outside@signals.example>\r\n"
        b"From: signals@example.invalid\r\n"
        b"Subject: Desk note\r\n"
        b"Date: Sat, 14 Nov 2026 17:00:00 +0000\r\n"
        b"\r\n"
        b"not a signal\r\n"
    )
    hmac_paths = _prepare(tmp_path / "hmac")
    _seal(hmac_paths)
    inspected = execute_trusted_runtime(
        hmac_paths,  # type: ignore[arg-type]
        now=FIXED,
        transport=Scripted(
            [
                _json({"access_token": "synthetic-access", "scope": READONLY_SCOPE}),
                _profile(),
                _labels(),
                _listed("provider-1"),
                _rfc822("provider-1", raw),
            ]
        ),
        custody_factory=lambda: _Port(),
    )
    sha_doc = _grant_document()
    sha_doc["mailbox_hash"] = mailbox_hash(MAILBOX)
    sha_paths = _prepare(tmp_path / "sha", sha_doc)
    _seal(sha_paths)
    with pytest.raises(PilotRejected) as legacy:
        execute_trusted_runtime(
            sha_paths,  # type: ignore[arg-type]
            now=FIXED,
            transport=Scripted(
                [
                    _json({"access_token": "synthetic-access", "scope": READONLY_SCOPE}),
                    _profile(),
                ]
            ),
            custody_factory=lambda: _Port(),
        )
    parameters = inspect.signature(execute_trusted_runtime).parameters

    assert inspected.code == "READONLY_RUNTIME_INJECTED_PASS"  # type: ignore[attr-defined]
    assert inspected.profile_matched is True  # type: ignore[attr-defined]
    assert inspected.message_count == 1  # type: ignore[attr-defined]
    assert legacy.value.code == "GMAIL_PILOT_MAILBOX_REJECTED"
    assert "mailbox_verifier" not in parameters
    assert MAILBOX not in str(legacy.value)
    assert "synthetic-access" not in f"{legacy.value} {inspected!r}"
    digest = str(_grant_document()["mailbox_hash"])
    assert verify_mailbox_commitment(MAILBOX, digest, _GRANT_KEY) is True


def test_missing_refresh_token_starts_login_without_custody_or_grant_loop(
    tmp_path: Path,
) -> None:
    from swingtrade.group4_email.contract import EMAIL_RETENTION_POLICY
    from swingtrade.group4_email.gmail_readonly_pilot import (
        DURABLE_STATE,
        PilotEvidence,
        _raise_credential_read_failure,
        execute_trusted_runtime,
    )

    empty = PilotEvidence(
        durable_state=DURABLE_STATE,
        economic_dispatch=False,
        scope=READONLY_SCOPE,
        retention_policy=EMAIL_RETENTION_POLICY,
        messages=(),
        content_retained=False,
        request_count=0,
        ignored_attachment_count=0,
    )
    logins: list[str] = []

    def login(*_args: object) -> PilotEvidence:
        logins.append("login")
        return empty

    absent_paths = _prepare(tmp_path / "absent")
    _seal(absent_paths)
    inspected = execute_trusted_runtime(
        absent_paths,  # type: ignore[arg-type]
        now=FIXED,
        transport=Scripted([]),
        custody_factory=lambda: _Port(fail="GMAIL_PILOT_CUSTODY_ABSENT"),
        attended_login=login,
    )
    custody_paths = _prepare(tmp_path / "custody")
    _seal(custody_paths)
    with pytest.raises(PilotRejected) as custody:
        execute_trusted_runtime(
            custody_paths,  # type: ignore[arg-type]
            now=FIXED,
            transport=Scripted([]),
            custody_factory=lambda: _Port(fail="GMAIL_PILOT_CUSTODY_REJECTED"),
            attended_login=login,
        )
    revoked_paths = _prepare(tmp_path / "revoked")
    _seal(revoked_paths)
    with pytest.raises(PilotRejected) as revoked:
        execute_trusted_runtime(
            revoked_paths,  # type: ignore[arg-type]
            now=FIXED,
            transport=Scripted([(400, b'{"error":"invalid_grant"}')]),
            custody_factory=lambda: _Port(),
            attended_login=login,
        )
    with pytest.raises(PilotRejected) as missing:
        _raise_credential_read_failure(1168)
    with pytest.raises(PilotRejected) as failed:
        _raise_credential_read_failure(5)

    assert inspected.code == "READONLY_RUNTIME_INJECTED_PASS"
    assert logins == ["login"]
    assert custody.value.code == "GMAIL_PILOT_CUSTODY_REJECTED"
    assert revoked.value.code == "GMAIL_OAUTH_REFRESH_REVOKED"
    assert missing.value.code == "GMAIL_PILOT_CUSTODY_ABSENT"
    assert failed.value.code == "GMAIL_PILOT_CUSTODY_REJECTED"
    assert "synthetic-refresh" not in f"{custody.value} {revoked.value} {inspected!r}"


def test_invalid_request_is_classified_without_leaking_provider_text() -> None:
    budget, store = _open_budget()
    secret = "synthetic-desktop-secret"
    form = build_token_request(
        code="synthetic-code",
        code_verifier="a" * 43,
        client_id="synthetic-client",
        redirect_uri="http://127.0.0.1:43123/",
        client_secret=secret,
    ).form
    posted = Scripted([(200, _grant_body(refresh=True))])
    issued = exchange_readonly_grant(posted, form, budget=budget)
    missing = Scripted(
        [(400, b'{"error":"invalid_request","error_description":"client_secret is missing."}')]
    )
    unknown = Scripted(
        [(400, b'{"error":"invalid_request","error_description":"unpublished-provider-detail"}')]
    )
    missing_code = (
        b'{"error":"invalid_request",'
        b'"error_description":"Missing required parameter: code"}'
    )
    field = Scripted([(400, missing_code)])
    pkce = Scripted(
        [(400, b'{"error":"invalid_request","error_description":"Invalid code_verifier"}')]
    )

    with pytest.raises(PilotRejected) as classified:
        exchange_readonly_grant(missing, _token_form(), budget=budget)
    with pytest.raises(PilotRejected) as leftover:
        exchange_readonly_grant(unknown, _token_form(), budget=budget)
    with pytest.raises(PilotRejected) as required:
        exchange_readonly_grant(field, _token_form(), budget=budget)
    with pytest.raises(PilotRejected) as verifier:
        exchange_readonly_grant(pkce, _token_form(), budget=budget)

    assert issued.refresh_token == "synthetic-refresh"
    assert secret.encode("ascii") in posted.body
    assert classified.value.code == "GMAIL_OAUTH_CLIENT_AUTH_UNSUPPORTED"
    assert leftover.value.code == "GMAIL_OAUTH_INVALID_REQUEST"
    assert required.value.code == "GMAIL_OAUTH_MISSING_FIELD"
    assert verifier.value.code == "GMAIL_OAUTH_PKCE_FAILURE"
    rendered = f"{classified.value} {leftover.value} {required.value} {verifier.value}"
    assert secret not in rendered
    assert "unpublished-provider-detail" not in rendered
    assert "client_secret is missing" not in rendered
    assert _counts(store) == (5, 0)
    source = MODULE.read_text(encoding="utf-8")
    assert "client_secret" not in source


def test_refresh_token_presence_discards_secret_and_does_not_reset_budget() -> None:
    from swingtrade.group4_email.gmail_readonly_pilot import refresh_token_presence_from_port

    present = refresh_token_presence_from_port(_Port())
    missing = refresh_token_presence_from_port(_Port(fail="GMAIL_PILOT_CUSTODY_ABSENT"))
    assert present == "CRED_PRESENT"
    assert missing == "CRED_ABSENT"
    assert "synthetic-refresh" not in present


def test_checkpoint_skips_repeat_fetch_and_lock_rejects_overlap(tmp_path: Path) -> None:
    from swingtrade.group4_email.gmail_readonly_pilot import (
        PersistentCheckpoint,
        RuntimeLock,
        execute_trusted_runtime,
    )

    raw = (
        b"Message-ID: <outside@signals.example>\r\n"
        b"From: signals@example.invalid\r\n"
        b"Subject: Desk note\r\n"
        b"Date: Sat, 14 Nov 2026 17:00:00 +0000\r\n"
        b"\r\n"
        b"not a signal\r\n"
    )
    paths = _prepare(tmp_path / "repeat")
    _seal(paths)
    first = execute_trusted_runtime(
        paths,  # type: ignore[arg-type]
        now=FIXED,
        transport=Scripted(
            [
                _json({"access_token": "synthetic-access", "scope": READONLY_SCOPE}),
                _profile(),
                _labels(),
                _listed("provider-1"),
                _rfc822("provider-1", raw),
            ]
        ),
        custody_factory=lambda: _Port(),
    )
    second = execute_trusted_runtime(
        paths,  # type: ignore[arg-type]
        now=FIXED,
        transport=Scripted(
            [
                _json({"access_token": "synthetic-access", "scope": READONLY_SCOPE}),
                _profile(),
                _labels(),
                _listed("provider-1"),
            ]
        ),
        custody_factory=lambda: _Port(),
    )
    held = RuntimeLock(paths.grant_file.parent / "runtime.lock")  # type: ignore[attr-defined]
    held.acquire()
    try:
        with pytest.raises(PilotRejected) as busy:
            execute_trusted_runtime(
                paths,  # type: ignore[arg-type]
                now=FIXED,
                transport=Scripted([]),
                custody_factory=lambda: _Port(),
            )
    finally:
        held.release()
    checkpoint = PersistentCheckpoint(paths.budget_dir, b"k" * 32)  # type: ignore[attr-defined]
    health = (paths.grant_file.parent / "health.json").read_text(encoding="utf-8")  # type: ignore[attr-defined]
    assert first.message_count == 1
    assert first.skipped_count == 0
    assert second.message_count == 0
    assert second.skipped_count == 1
    assert "provider-1" in checkpoint.load()
    assert busy.value.code == "GMAIL_PILOT_RUNTIME_BUSY"
    assert '"economic_dispatch":false' in health
    assert "order_intent" in health
    assert "synthetic-access" not in health
    assert "synthetic-refresh" not in health


def _note_raw() -> bytes:
    return (
        b"Message-ID: <outside@signals.example>\r\n"
        b"From: signals@example.invalid\r\n"
        b"Subject: Desk note\r\n"
        b"Date: Sat, 14 Nov 2026 17:00:00 +0000\r\n"
        b"\r\n"
        b"not a signal\r\n"
    )


def test_checkpoint_omits_partials_and_retries_after_crash(tmp_path: Path) -> None:
    from swingtrade.group4_email.gmail_readonly_pilot import (
        PersistentCheckpoint,
        execute_trusted_runtime,
    )

    raw = _note_raw()
    missing = _prepare(tmp_path / "partial")
    _seal(missing)
    first = execute_trusted_runtime(
        missing,  # type: ignore[arg-type]
        now=FIXED,
        transport=Scripted(
            [
                _json({"access_token": "synthetic-access", "scope": READONLY_SCOPE}),
                _profile(),
                _labels(),
                _listed("provider-partial"),
                (404, b"{}"),
            ]
        ),
        custody_factory=lambda: _Port(),
    )
    checkpoint = PersistentCheckpoint(missing.budget_dir, b"k" * 32)  # type: ignore[attr-defined]
    assert first.message_count == 1
    assert first.dispositions == ("QUARANTINE",)
    assert "provider-partial" not in checkpoint.load()
    recovered = execute_trusted_runtime(
        missing,  # type: ignore[arg-type]
        now=FIXED,
        transport=Scripted(
            [
                _json({"access_token": "synthetic-access", "scope": READONLY_SCOPE}),
                _profile(),
                _labels(),
                _listed("provider-partial"),
                _rfc822("provider-partial", raw),
            ]
        ),
        custody_factory=lambda: _Port(),
    )
    assert recovered.message_count == 1
    assert "provider-partial" in checkpoint.load()
    crashed = _prepare(tmp_path / "crash")
    _seal(crashed)
    with pytest.raises(PilotRejected) as timeout:
        execute_trusted_runtime(
            crashed,  # type: ignore[arg-type]
            now=FIXED,
            transport=TimeoutAt(
                5,
                [
                    _json({"access_token": "synthetic-access", "scope": READONLY_SCOPE}),
                    _profile(),
                    _labels(),
                    _listed("provider-kept", "provider-lost"),
                    _rfc822("provider-kept", raw),
                    _rfc822("provider-lost", raw),
                ],
            ),
            custody_factory=lambda: _Port(),
        )
    saved = PersistentCheckpoint(crashed.budget_dir, b"k" * 32)  # type: ignore[attr-defined]
    assert timeout.value.code == "GMAIL_PILOT_TIMEOUT"
    assert "provider-kept" in saved.load()
    assert "provider-lost" not in saved.load()


def test_checkpoint_pages_past_seen_ids_and_defers_thin_budget(tmp_path: Path) -> None:
    from swingtrade.group4_email.gmail_readonly_pilot import (
        PersistentCheckpoint,
        ProtectedBudget,
        SealedFileStore,
        execute_trusted_runtime,
    )

    first_raw = _note_raw()
    second_raw = first_raw.replace(b"outside@signals.example", b"later@signals.example")
    paged = _prepare(tmp_path / "paged")
    _seal(paged)
    older = [f"oldid{index}" for index in range(10)]
    PersistentCheckpoint(paged.budget_dir, b"k" * 32).save(  # type: ignore[attr-defined]
        set(older),
        status="CHECKPOINT",
        skipped=0,
        processed=10,
    )
    inspected = execute_trusted_runtime(
        paged,  # type: ignore[arg-type]
        now=FIXED,
        transport=Scripted(
            [
                _json({"access_token": "synthetic-access", "scope": READONLY_SCOPE}),
                _profile(),
                _labels(),
                _listed(*older, next_page="page-two"),
                _listed("provider-new", "provider-next"),
                _rfc822("provider-new", first_raw),
                _rfc822("provider-next", second_raw),
            ]
        ),
        custody_factory=lambda: _Port(),
    )
    checkpoint = PersistentCheckpoint(paged.budget_dir, b"k" * 32)  # type: ignore[attr-defined]
    assert inspected.message_count == 2
    assert inspected.skipped_count == 10
    assert "provider-new" in checkpoint.load()
    assert "provider-next" in checkpoint.load()
    thin = _prepare(tmp_path / "thin")
    _seal(thin)
    budget = ProtectedBudget(SealedFileStore(thin.budget_dir), lambda: FIXED, b"k" * 32)  # type: ignore[arg-type]
    for _count in range(48):
        budget.consume_get()
    with pytest.raises(PilotRejected) as deferred:
        execute_trusted_runtime(
            thin,  # type: ignore[arg-type]
            now=FIXED,
            transport=Scripted([]),
            custody_factory=lambda: _Port(),
        )
    assert deferred.value.code == "GMAIL_PILOT_BUDGET_INSUFFICIENT"
