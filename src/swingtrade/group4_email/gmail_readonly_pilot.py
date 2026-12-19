"""Injected-transport Gmail read-only acquisition.

Injected transports do not open a socket. A native credential read happens
only after a trusted local grant validates. Message bytes are parsed and
then dropped. Evidence keeps hashes, dispositions, and identities.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import sys
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import NoReturn, Protocol, cast
from zoneinfo import ZoneInfo

from swingtrade.group4_email.contract import EMAIL_RETENTION_POLICY
from swingtrade.group4_email.local_oauth_probe import (
    AuthorizationRequest,
    LocalOAuthProbeRejected,
    build_refresh_request,
    build_scoped_authorization_request,
    build_token_request,
    loopback_redirect,
    new_oauth_state,
    new_pkce_verifier,
    pkce_s256_challenge,
    require_exact_granted_scope,
    validate_callback,
    validate_redirect_uri,
)
from swingtrade.group4_email.normalize import inspect_visible_source, message_id_classification
from swingtrade.group4_email.parse import MessageIdentityRegistry, parse_email
from swingtrade.group4_email.signal_candidate import SignalCandidate, classify_signal
from swingtrade.group4_email.source_authentication import assess_source_authentication

READONLY_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
DURABLE_STATE = "UNAVAILABLE"
MAX_LIST_RESULTS = 10
_LIST_PAGES = 5
_POLL_MINIMUM_GETS = 3
_MAX_TOKEN_ATTEMPTS = 20
_MAX_READ_GETS = 50
_RETRYABLE_REASONS = frozenset(
    {
        "CONFLICTING_DUPLICATE",
        "GMAIL_PILOT_MESSAGE_OVERSIZED",
        "GMAIL_PILOT_PARTIAL",
    }
)
_MAX_RESPONSE_BYTES = 65536
_MAX_MESSAGE_BYTES = 524288
_METADATA_QUERY = (
    ("format", "metadata"),
    ("metadataHeaders", "From"),
    ("metadataHeaders", "Subject"),
    ("metadataHeaders", "Date"),
)
_TOKEN_URL = "https://oauth2.googleapis.com/token"
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_RETRY_STATUSES = frozenset({429, 500})
_GET_ATTEMPTS = 3
_API = "https://gmail.googleapis.com/gmail/v1/users/me/"
_PROFILE = _API + "profile"
_LABELS = _API + "labels"
_MESSAGES = _API + "messages"
_SELECTOR = re.compile(r"^(from|label):[A-Za-z0-9][A-Za-z0-9._+@-]{0,63}$")
_MESSAGE_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_PAGE_TOKEN = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_HEADER_NAME = re.compile(r"^[A-Za-z0-9-]{1,64}$")
_WINDOWS_ERROR_NOT_FOUND = 1168


class PilotRejected(Exception):
    """Fail-closed pilot error. The message is a stable code and nothing else."""

    def __init__(self, code: str) -> None:
        if type(code) is not str or code == "":
            code = "GMAIL_PILOT_TRANSPORT_REJECTED"
        super().__init__(code)
        self.code = code

    def __repr__(self) -> str:
        return f"PilotRejected({self.code!r})"

    def __str__(self) -> str:
        return self.code


class PilotTransport(Protocol):
    """One injected exchange. The bearer stays out of the URL and the body."""

    def exchange(
        self,
        method: str,
        url: str,
        body: bytes = b"",
        bearer: str | None = None,
    ) -> tuple[int, bytes]:
        """Return one HTTP status and raw body, or raise TimeoutError."""


@dataclass(frozen=True)
class AcquiredMessage:
    """One provider message after parsing. The MIME body is not retained."""

    provider_message_id: str
    disposition: str
    reasons: tuple[str, ...]
    instruction_ids: tuple[str, ...]
    content_digest: str
    provider_message_ref: str | None
    source_timestamp: str | None
    duplicate: bool
    rfc_message_id: str | None = None
    actionable: bool = False
    classification: str = "NON_ACTIONABLE"
    sender: str = ""
    subject: str = ""
    received_at: str = ""
    thread_id: str = ""
    rfc_recognized: bool = False
    source_authentication: str = "AUTH_UNKNOWN"
    signal_relevant: bool = False
    signal_category: str = "INSUFFICIENT_INFORMATION"
    completeness: str = "BODY_UNAVAILABLE"
    evidence_basis: str = "METADATA_ONLY"
    extracted_symbol: str = ""
    extracted_direction: str = ""
    entry_text: str = ""
    stop_text: str = ""
    target_text: str = ""
    timing_text: str = ""
    missing_fields: tuple[str, ...] = ()
    candidate_id: str = ""
    trade_horizon: str = "UNKNOWN"
    content_role: str = "UNKNOWN"
    mentioned_symbols: tuple[str, ...] = ()
    validated_instrument: str = ""
    trade_instrument: str = ""
    instrument_confidence: str = "NONE"
    instrument_evidence: str = ""
    article_access: str = "EMAIL_BODY_UNAVAILABLE"
    auth_trust_limitation: str = "TRUSTED_RECEIVER_UNAVAILABLE"
    supporting_spans: tuple[str, ...] = ()
    timing_resolution: str = "ABSENT"
    ambiguity: str = ""


@dataclass(frozen=True)
class PilotEvidence:
    """Offline acquisition result. It cannot become durable or economic."""

    durable_state: str
    economic_dispatch: bool
    scope: str
    retention_policy: str
    messages: tuple[AcquiredMessage, ...]
    content_retained: bool
    request_count: int
    ignored_attachment_count: int
    skipped_count: int = 0
    list_truncated: bool = False
    resume_token: str = field(default="", repr=False)
    clear_resume: bool = False

    def __post_init__(self) -> None:
        if self.durable_state != DURABLE_STATE or self.economic_dispatch is not False:
            raise RuntimeError("pilot evidence is non-durable and non-economic")
        if self.content_retained is not False:
            raise RuntimeError("pilot evidence retains no content")
        if self.scope != READONLY_SCOPE or self.retention_policy != EMAIL_RETENTION_POLICY:
            raise RuntimeError("pilot scope and retention are fixed")
        if self.request_count < 0 or self.request_count > _MAX_READ_GETS:
            raise RuntimeError("pilot request count is outside the offline cap")
        if len(self.messages) > MAX_LIST_RESULTS:
            raise RuntimeError("pilot message count is outside the offline cap")
        if self.list_truncated is not True and self.list_truncated is not False:
            raise RuntimeError("pilot list truncation flag is invalid")
        if self.clear_resume is not True and self.clear_resume is not False:
            raise RuntimeError("pilot resume flag is invalid")
        if type(self.resume_token) is not str:
            raise RuntimeError("pilot resume token is invalid")
        if self.resume_token != "" and _PAGE_TOKEN.fullmatch(self.resume_token) is None:
            raise RuntimeError("pilot resume token is invalid")


_BUDGET_KEYS = frozenset(
    {"version", "zone", "day", "recorded_at", "token_attempts", "read_gets"}
)
_NY = ZoneInfo("America/New_York")
_BUDGET_ZONE = "America/New_York"


class _IssuedGrant:
    """Private proof that a grant passed the token-response checks."""


_ISSUED = _IssuedGrant()


class BudgetStore(Protocol):
    """Persistent counts. A new client reads the same record."""

    def read(self) -> str | None:
        """Return the current record, or None when no record exists."""

    def update(self, mutate: Callable[[str | None], str]) -> None:
        """Replace the record only when ``mutate`` returns normally."""


class MemoryBudgetStore:
    """In-process record. Restart is a new budget object on this same store."""

    def __init__(self) -> None:
        self._payload: str | None = None
        self._lock = threading.Lock()

    def read(self) -> str | None:
        with self._lock:
            return self._payload

    def update(self, mutate: Callable[[str | None], str]) -> None:
        with self._lock:
            self._payload = _budget_text(mutate(self._payload))


class FileBudgetStore:
    """Local record. Two callers share the file through an exclusive lock."""

    def __init__(self, path: Path) -> None:
        if not isinstance(path, Path) or not path.is_absolute():
            raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")
        self._path = path
        self._lock_path = path.with_name(path.name + ".lock")

    def read(self) -> str | None:
        descriptor = self._acquire()
        try:
            return self._read()
        finally:
            self._release(descriptor)

    def update(self, mutate: Callable[[str | None], str]) -> None:
        descriptor = self._acquire()
        try:
            self._write(_budget_text(mutate(self._read())))
        finally:
            self._release(descriptor)

    def _read(self) -> str | None:
        if not self._path.exists():
            return None
        return self._path.read_text(encoding="utf-8")

    def _write(self, payload: str) -> None:
        temporary = self._path.with_name(self._path.name + ".tmp")
        temporary.write_text(payload, encoding="utf-8", newline="\n")
        os.replace(temporary, self._path)

    def _acquire(self) -> int:
        for _attempt in range(50):
            try:
                return os.open(self._lock_path, os.O_CREAT | os.O_EXCL | os.O_RDWR)
            except FileExistsError:
                time.sleep(0.01)
        raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")

    def _release(self, descriptor: int) -> None:
        os.close(descriptor)
        try:
            os.remove(self._lock_path)
        except OSError:
            return


class DailyBudget:
    """New York calendar-day counts loaded from a store before every attempt."""

    def __init__(self, store: BudgetStore, now: Callable[[], int]) -> None:
        if not callable(now):
            raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")
        self._store = store
        self._now = now

    def __repr__(self) -> str:
        return "DailyBudget"

    def consume_token(self) -> None:
        self._consume("token_attempts", _MAX_TOKEN_ATTEMPTS)

    def consume_get(self) -> None:
        self._consume("read_gets", _MAX_READ_GETS)

    def _consume(self, field: str, limit: int) -> None:
        moment = self._now()

        def mutate(current: str | None) -> str:
            state = _budget_for_moment(current, moment)
            count = state[field]
            if type(count) is not int or count >= limit:
                raise PilotRejected("GMAIL_PILOT_BUDGET_EXHAUSTED")
            state[field] = count + 1
            state["recorded_at"] = moment
            state["day"] = _ny_day(moment)
            return _dump_budget(state)

        self._store.update(mutate)


@dataclass
class TokenGrant:
    """Validated grant. Ordinary repr omits both token values and the proof."""

    scope: str
    access_token: str = field(repr=False)
    refresh_token: str | None = field(default=None, repr=False)
    proof: object = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.proof is not _ISSUED:
            raise PilotRejected("GMAIL_PILOT_GRANT_UNVERIFIED")
        if self.scope != READONLY_SCOPE:
            raise PilotRejected("GMAIL_PILOT_SCOPE_REJECTED")
        if not _printable_secret(self.access_token, 2048):
            raise PilotRejected("GMAIL_PILOT_TOKEN_REJECTED")
        if self.refresh_token is not None and not _printable_secret(self.refresh_token, 512):
            raise PilotRejected("GMAIL_PILOT_TOKEN_REJECTED")


def _budget(value: object) -> DailyBudget | ProtectedBudget:
    if type(value) is not DailyBudget and type(value) is not ProtectedBudget:
        raise PilotRejected("GMAIL_PILOT_BUDGET_UNAVAILABLE")
    assert isinstance(value, (DailyBudget, ProtectedBudget))
    return value


def acquire_readonly_messages(
    transport: PilotTransport,
    selectors: tuple[str, ...],
    *,
    grant: TokenGrant | None = None,
    budget: DailyBudget | ProtectedBudget | None = None,
    expected_mailbox: str | None = None,
    expected_mailbox_hash: str | None = None,
    mailbox_verifier: Callable[[str], bool] | None = None,
    limit: int = MAX_LIST_RESULTS,
    registry: MessageIdentityRegistry | None = None,
    seen_provider_ids: set[str] | None = None,
    not_before_ms: int | None = None,
    ledger: IngestionLedger | None = None,
    on_mailbox_verified: Callable[[], None] | None = None,
    on_completed: Callable[[str], None] | None = None,
    on_research: Callable[[AcquiredMessage], None] | None = None,
    list_resume_token: str | None = None,
) -> PilotEvidence:
    """Read at most ten messages through the injected transport.

    ``selectors`` may contain only local ``from:`` and ``label:`` terms.
    A provider message id is remembered in ``seen_provider_ids`` and is never
    used as an instruction id. The same MIME bytes stay subject to the parser
    registry when the caller supplies one. ``on_mailbox_verified`` runs after
    HMAC mailbox match and before labels or message reads.
    """

    if type(limit) is not int or limit < 1 or limit > MAX_LIST_RESULTS:
        raise PilotRejected("GMAIL_PILOT_LIMIT_REJECTED")
    if type(selectors) is not tuple or selectors == ():
        raise PilotRejected("GMAIL_PILOT_SELECTOR_REJECTED")
    if any(type(item) is not str or _SELECTOR.fullmatch(item) is None for item in selectors):
        raise PilotRejected("GMAIL_PILOT_SELECTOR_REJECTED")
    if registry is not None and type(registry) is not MessageIdentityRegistry:
        raise PilotRejected("GMAIL_PILOT_TRANSPORT_REJECTED")
    if seen_provider_ids is not None and type(seen_provider_ids) is not set:
        raise PilotRejected("GMAIL_PILOT_TRANSPORT_REJECTED")
    if type(grant) is not TokenGrant:
        raise PilotRejected("GMAIL_PILOT_SCOPE_REJECTED")
    active_budget = _budget(budget)
    assert isinstance(grant, TokenGrant)
    if mailbox_verifier is not None and not callable(mailbox_verifier):
        raise PilotRejected("GMAIL_PILOT_MAILBOX_REJECTED")
    if on_mailbox_verified is not None and not callable(on_mailbox_verified):
        raise PilotRejected("GMAIL_PILOT_TRANSPORT_REJECTED")
    if on_completed is not None and not callable(on_completed):
        raise PilotRejected("GMAIL_PILOT_TRANSPORT_REJECTED")
    if on_research is not None and not callable(on_research):
        raise PilotRejected("GMAIL_PILOT_TRANSPORT_REJECTED")
    if list_resume_token is not None:
        if type(list_resume_token) is not str or _PAGE_TOKEN.fullmatch(list_resume_token) is None:
            raise PilotRejected("GMAIL_PILOT_LIST_MALFORMED")
    if mailbox_verifier is None and expected_mailbox_hash is None:
        if type(expected_mailbox) is not str or expected_mailbox == "":
            raise PilotRejected("GMAIL_PILOT_MAILBOX_REJECTED")
    elif mailbox_verifier is None:
        if type(expected_mailbox_hash) is not str or len(expected_mailbox_hash) != 64:
            raise PilotRejected("GMAIL_PILOT_MAILBOX_REJECTED")
        if any(character not in "0123456789abcdef" for character in expected_mailbox_hash):
            raise PilotRejected("GMAIL_PILOT_MAILBOX_REJECTED")
    active_registry = MessageIdentityRegistry() if registry is None else registry
    skip = set() if seen_provider_ids is None else seen_provider_ids
    seen_rfc: dict[str, str] = {}
    session = _Session(transport, active_budget, grant.access_token)
    profile = session.get_object(_PROFILE)
    mailbox = profile.get("emailAddress")
    if type(mailbox) is not str or mailbox == "":
        raise PilotRejected("GMAIL_PILOT_PROFILE_MALFORMED")
    if mailbox_verifier is not None:
        matched = mailbox_verifier(mailbox) is True
    elif expected_mailbox_hash is None:
        matched = mailbox == expected_mailbox
    else:
        matched = hmac.compare_digest(mailbox_hash(mailbox), expected_mailbox_hash)
    if not matched:
        raise PilotRejected("GMAIL_PILOT_MAILBOX_REJECTED")
    if on_mailbox_verified is not None:
        on_mailbox_verified()
    labels = session.get_object(_LABELS)
    if type(labels.get("labels")) is not list:
        raise PilotRejected("GMAIL_PILOT_LABELS_MALFORMED")
    remaining = _MAX_CHECKPOINT_IDS - len(skip)
    if remaining <= 0:
        raise PilotRejected("GMAIL_PILOT_CHECKPOINT_FULL")
    rows, skipped_listed, resume_out, truncated, clear_resume = _collect_ids(
        session,
        selectors,
        limit,
        skip,
        list_resume_token,
    )
    if len(rows) > remaining:
        rows = rows[:remaining]
        truncated = True
        clear_resume = False
    messages: list[AcquiredMessage] = []
    ignored = 0
    in_run: set[str] = set()
    for provider_id in rows:
        if provider_id in skip or provider_id in in_run:
            messages.append(_duplicate(provider_id))
            continue
        in_run.add(provider_id)
        oversized = False
        try:
            fetched, payload, internal_ms = session.get_message(_message_url(provider_id))
        except PilotRejected as rejected:
            if rejected.code != "GMAIL_PILOT_RESPONSE_OVERSIZED":
                raise
            oversized = True
            fetched, payload, internal_ms = session.get_message(_metadata_url(provider_id))
        if ledger is not None:
            ledger.discover(provider_id, 0 if internal_ms is None else internal_ms)
        if (
            not_before_ms is not None
            and internal_ms is not None
            and internal_ms < not_before_ms
        ):
            acquired = _pre_cutover(provider_id)
            if ledger is not None:
                ledger.complete(provider_id)
            _remember_completed(acquired, on_completed, skip, on_research=on_research)
            messages.append(acquired)
            continue
        sender, subject, received_at = _payload_inventory(
            payload if type(payload) is dict else {}
        )
        thread_id = ""
        if type(payload) is dict:
            raw_thread = payload.get("threadId")
            if type(raw_thread) is str and _MESSAGE_ID.fullmatch(raw_thread) is not None:
                thread_id = raw_thread
        if internal_ms is not None:
            received_at = _eastern(internal_ms)
        if not fetched or payload is None:
            if ledger is not None:
                ledger.retryable(provider_id)
            messages.append(
                _partial(
                    provider_id,
                    sender=sender,
                    subject=subject,
                    received_at=received_at,
                )
            )
            continue
        mime, skipped = _mime_from_payload(payload)
        ignored += skipped
        if oversized or mime is None:
            if ledger is not None:
                ledger.retryable(provider_id)
            messages.append(
                _partial(
                    provider_id,
                    sender=sender,
                    subject=subject,
                    received_at=received_at,
                    reasons=(
                        ("GMAIL_PILOT_MESSAGE_OVERSIZED",)
                        if oversized
                        else ("GMAIL_PILOT_PARTIAL",)
                    ),
                )
            )
            continue
        outcome = parse_email(mime, active_registry)
        kind, rfc_message_id = message_id_classification(mime)
        visible = inspect_visible_source(mime)
        authentication = assess_source_authentication(mime)
        header_sender, header_subject, header_received = _header_inventory(mime)
        sender = sender or header_sender
        subject = subject or header_subject
        if internal_ms is None:
            received_at = received_at or header_received
        acquired = _acquired(
            provider_id,
            outcome,
            kind,
            rfc_message_id,
            sender=sender,
            subject=subject,
            received_at=received_at,
            thread_id=thread_id,
            candidate=classify_signal(
                subject=subject,
                visible=visible,
                authentication=authentication,
                provider_message_id=provider_id,
                thread_id=thread_id,
            ),
        )
        if rfc_message_id is not None:
            previous = seen_rfc.get(rfc_message_id)
            if previous is None:
                seen_rfc[rfc_message_id] = acquired.content_digest
            elif previous == acquired.content_digest:
                acquired = _duplicate(provider_id, rfc_message_id)
            else:
                acquired = _conflict(provider_id, rfc_message_id)
        if any(item == provider_id or item == rfc_message_id for item in acquired.instruction_ids):
            raise PilotRejected("GMAIL_PILOT_IDENTITY_REJECTED")
        if ledger is not None:
            ledger.complete(provider_id)
        _remember_completed(acquired, on_completed, skip, on_research=on_research)
        messages.append(acquired)
    return PilotEvidence(
        durable_state=DURABLE_STATE,
        economic_dispatch=False,
        scope=READONLY_SCOPE,
        retention_policy=EMAIL_RETENTION_POLICY,
        messages=tuple(messages),
        content_retained=False,
        request_count=session.request_count,
        ignored_attachment_count=ignored,
        skipped_count=skipped_listed,
        list_truncated=truncated,
        resume_token="" if resume_out is None else resume_out,
        clear_resume=clear_resume,
    )


class _Session:
    def __init__(
        self,
        transport: PilotTransport,
        budget: DailyBudget | ProtectedBudget,
        bearer: str,
    ) -> None:
        self._transport = transport
        self._budget = budget
        self._bearer = bearer
        self.request_count = 0

    def __repr__(self) -> str:
        return "_Session"

    def get_object(self, url: str) -> dict[str, object]:
        status, body = self._exchange(url)
        if status != 200 or body is None:
            raise PilotRejected("GMAIL_PILOT_PROVIDER_ERROR")
        return body

    def get_message(self, url: str) -> tuple[bool, dict[str, object] | None, int | None]:
        status, body = self._exchange(url)
        if status == 404:
            return False, None, None
        if status != 200 or body is None:
            raise PilotRejected("GMAIL_PILOT_PROVIDER_ERROR")
        payload = body.get("payload")
        internal_ms = _internal_ms(body.get("internalDate"))
        if type(payload) is not dict:
            return False, None, internal_ms
        copied = dict(payload)
        thread = body.get("threadId")
        if type(thread) is str:
            copied["threadId"] = thread
        return True, copied, internal_ms

    def _exchange(self, url: str) -> tuple[int, dict[str, object] | None]:
        _require_readonly_url(url)
        operation = _read_operation(url)
        for attempt in range(_GET_ATTEMPTS):
            self._consume_get()
            status, raw = self._call("GET", url, b"", "GMAIL_PILOT_TIMEOUT")
            if status in _REDIRECT_STATUSES:
                raise PilotRejected("GMAIL_PILOT_REDIRECT_REJECTED")
            if status in _RETRY_STATUSES and attempt + 1 < _GET_ATTEMPTS:
                _retry_wait(attempt)
                continue
            if status in _RETRY_STATUSES:
                if status == 429:
                    raise PilotRejected("GMAIL_PILOT_RATE_LIMITED")
                raise PilotRejected("GMAIL_PILOT_RETRY_EXHAUSTED")
            return _interpret_response(status, raw, operation=operation)
        raise PilotRejected("GMAIL_PILOT_RETRY_EXHAUSTED")

    def _consume_get(self) -> None:
        self._budget.consume_get()
        if self.request_count >= _MAX_READ_GETS:
            raise PilotRejected("GMAIL_PILOT_BUDGET_EXHAUSTED")
        self.request_count += 1

    def _call(self, method: str, url: str, body: bytes, timeout_code: str) -> tuple[int, bytes]:
        try:
            if method == "POST":
                status, raw = self._transport.exchange(method, url, body)
            else:
                status, raw = self._transport.exchange(method, url, bearer=self._bearer)
        except PilotRejected:
            raise
        except TimeoutError:
            raise PilotRejected(timeout_code) from None
        except Exception:
            if method == "POST":
                raise PilotRejected("GMAIL_PILOT_TOKEN_AMBIGUOUS") from None
            raise PilotRejected("GMAIL_PILOT_TRANSPORT_REJECTED") from None
        if type(status) is not int or type(raw) is not bytes:
            raise PilotRejected("GMAIL_PILOT_MALFORMED")
        return status, raw


def _interpret_response(
    status: int,
    raw: bytes,
    *,
    operation: str = "unknown",
) -> tuple[int, dict[str, object] | None]:
    if status in {401, 403}:
        raise PilotRejected(_gmail_denial(raw))
    if status not in {200, 404}:
        raise PilotRejected("GMAIL_PILOT_PROVIDER_ERROR")
    if status == 404:
        return status, None
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        raise PilotRejected(_stage_malformed(operation)) from None
    if type(parsed) is not dict:
        raise PilotRejected(_stage_malformed(operation))
    return status, dict(parsed)


def _read_operation(url: str) -> str:
    if not url.startswith(_API):
        return "unknown"
    path = url[len(_API) :].partition("?")[0]
    if path == "profile":
        return "profile"
    if path == "labels":
        return "labels"
    if path == "messages":
        return "list"
    if path.startswith("messages/"):
        return "message"
    return "unknown"


def _stage_malformed(operation: str) -> str:
    if operation == "profile":
        return "GMAIL_PILOT_PROFILE_MALFORMED"
    if operation == "labels":
        return "GMAIL_PILOT_LABELS_MALFORMED"
    if operation == "list":
        return "GMAIL_PILOT_LIST_MALFORMED"
    if operation == "message":
        return "GMAIL_PILOT_MESSAGE_MALFORMED"
    return "GMAIL_PILOT_MALFORMED"


def _response_limit(url: str) -> int:
    if _read_operation(url) == "message":
        return _MAX_MESSAGE_BYTES
    return _MAX_RESPONSE_BYTES


def _token_rejection(status: int, raw: bytes, *, refresh: bool) -> PilotRejected:
    error = _oauth_error_name(raw)
    if error == "invalid_client":
        return PilotRejected("GMAIL_OAUTH_INVALID_CLIENT")
    if error == "invalid_request":
        return PilotRejected(_invalid_request_code(raw))
    if error == "invalid_grant":
        code = "GMAIL_OAUTH_REFRESH_REVOKED" if refresh else "GMAIL_OAUTH_CODE_REJECTED"
        return PilotRejected(code)
    if error == "redirect_uri_mismatch":
        return PilotRejected("GMAIL_PILOT_REDIRECT_REJECTED")
    if status in {401, 403}:
        return PilotRejected("GMAIL_PILOT_DENIED")
    if status >= 500:
        return PilotRejected("GMAIL_OAUTH_TOKEN_HTTP_5XX")
    if status >= 400:
        return PilotRejected("GMAIL_OAUTH_TOKEN_HTTP_4XX")
    return PilotRejected("GMAIL_PILOT_TOKEN_REJECTED")


_SECRET_FIELD = "client_" "secret"
_INVALID_REQUEST_DETAILS = {
    _SECRET_FIELD + " is missing.": "GMAIL_OAUTH_CLIENT_AUTH_UNSUPPORTED",
    _SECRET_FIELD + " is missing": "GMAIL_OAUTH_CLIENT_AUTH_UNSUPPORTED",
    "missing required parameter: " + _SECRET_FIELD: "GMAIL_OAUTH_CLIENT_AUTH_UNSUPPORTED",
    "missing required parameter: code": "GMAIL_OAUTH_MISSING_FIELD",
    "missing required parameter: redirect_uri": "GMAIL_OAUTH_MISSING_FIELD",
    "missing required parameter: client_id": "GMAIL_OAUTH_MISSING_FIELD",
    "missing required parameter: grant_type": "GMAIL_OAUTH_MISSING_FIELD",
    "missing required parameter: code_verifier": "GMAIL_OAUTH_PKCE_FAILURE",
    "invalid code_verifier": "GMAIL_OAUTH_PKCE_FAILURE",
    "code_challenge_method is invalid": "GMAIL_OAUTH_PKCE_FAILURE",
    "redirect_uri mismatch": "GMAIL_PILOT_REDIRECT_REJECTED",
    "redirect_uri does not match": "GMAIL_PILOT_REDIRECT_REJECTED",
    "invalid encoding": "GMAIL_OAUTH_MALFORMED_REQUEST",
}


def _invalid_request_code(raw: bytes) -> str:
    detail = _oauth_error_detail(raw)
    return _INVALID_REQUEST_DETAILS.get(detail, "GMAIL_OAUTH_INVALID_REQUEST")


def _oauth_error_detail(raw: bytes) -> str:
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        return ""
    if type(parsed) is not dict:
        return ""
    detail = parsed.get("error_description")
    if type(detail) is not str or not detail.isascii() or len(detail) > 96:
        return ""
    return " ".join(detail.strip().lower().split())


def _oauth_error_name(raw: bytes) -> str:
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        return ""
    if type(parsed) is not dict:
        return ""
    error = parsed.get("error")
    if type(error) is not str or not error.isascii() or not error.isidentifier():
        return ""
    if len(error) > 40:
        return ""
    return error


def _gmail_denial(raw: bytes) -> str:
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        return "GMAIL_PILOT_DENIED"
    error = parsed.get("error") if type(parsed) is dict else None
    errors = error.get("errors") if type(error) is dict else None
    reason = ""
    if type(errors) is list and len(errors) == 1 and type(errors[0]) is dict:
        value = errors[0].get("reason")
        if type(value) is str:
            reason = value
    if reason in {"insufficientPermissions", "ACCESS_TOKEN_SCOPE_INSUFFICIENT"}:
        return "GMAIL_PILOT_SCOPE_REJECTED"
    return "GMAIL_PILOT_DENIED"


def _internal_ms(value: object) -> int | None:
    if type(value) is not str or not value.isdigit() or len(value) > 16:
        return None
    parsed = int(value)
    if parsed < 0:
        return None
    return parsed


def _eastern(millis: int) -> str:
    from datetime import UTC, datetime
    from zoneinfo import ZoneInfo

    moment = datetime.fromtimestamp(millis / 1000, tz=UTC).astimezone(
        ZoneInfo("America/New_York")
    )
    return moment.strftime("%Y-%m-%d %H:%M:%S %Z")


def _http_error_body(error: BaseException) -> tuple[int, bytes] | None:
    from urllib.error import HTTPError

    if not isinstance(error, HTTPError):
        return None
    status = error.code
    if type(status) is not int:
        return None
    loaded: object = b""
    try:
        loaded = error.read(_MAX_RESPONSE_BYTES + 1)
    except Exception:
        loaded = b""
    error.close()
    if type(loaded) is not bytes:
        loaded = b""
    return status, bounded_body(loaded)


def _reject_consent(callback: tuple[tuple[str, str], ...]) -> None:
    for key, value in callback:
        if key != "error":
            continue
        if value == "access_denied":
            raise PilotRejected("GMAIL_OAUTH_CONSENT_REJECTED")
        raise PilotRejected("GMAIL_OAUTH_CALLBACK_REJECTED")


class IngestionLedger:
    """Hash-only provider progress. It stores no body, header, or mailbox.

    ``snapshot`` and ``load`` are in-memory evidence. They are not wired to
    the production runtime and are not required for one attended connection.
    """

    def __init__(self) -> None:
        self._rows: dict[str, tuple[str, int]] = {}

    def discover(self, provider_id: str, internal_ms: int) -> None:
        if type(provider_id) is not str or provider_id == "" or type(internal_ms) is not int:
            raise PilotRejected("GMAIL_PILOT_MALFORMED")
        if internal_ms < 0:
            raise PilotRejected("GMAIL_PILOT_MALFORMED")
        key = _provider_ref(provider_id)
        current = self._rows.get(key)
        if current is None:
            self._rows[key] = ("DISCOVERED", internal_ms)
        elif current[0] != "COMPLETED":
            self._rows[key] = (current[0], internal_ms)

    def complete(self, provider_id: str) -> None:
        key = _provider_ref(provider_id)
        current = self._rows.get(key)
        if current is None:
            raise PilotRejected("GMAIL_PILOT_MALFORMED")
        self._rows[key] = ("COMPLETED", current[1])

    def retryable(self, provider_id: str) -> None:
        key = _provider_ref(provider_id)
        current = self._rows.get(key)
        if current is None or current[0] == "COMPLETED":
            return
        self._rows[key] = ("RETRYABLE_FAILURE", current[1])

    def watermark_ms(self) -> int | None:
        if not self._rows:
            return None
        advanced: int | None = None
        ordered = sorted(self._rows.values(), key=lambda item: (item[1], item[0]))
        for status, millis in ordered:
            if status != "COMPLETED":
                return advanced
            advanced = millis
        return advanced

    def snapshot(self) -> str:
        rows = [
            {"internal_ms": millis, "ref": key, "status": status}
            for key, (status, millis) in sorted(self._rows.items())
        ]
        return json.dumps(rows, separators=(",", ":"))

    @classmethod
    def load(cls, raw: str) -> IngestionLedger:
        if type(raw) is not str or len(raw) > 8192:
            raise PilotRejected("GMAIL_PILOT_MALFORMED")
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            raise PilotRejected("GMAIL_PILOT_MALFORMED") from None
        if type(parsed) is not list or len(parsed) > 10:
            raise PilotRejected("GMAIL_PILOT_MALFORMED")
        ledger = cls()
        allowed = {"DISCOVERED", "COMPLETED", "RETRYABLE_FAILURE"}
        for row in parsed:
            if type(row) is not dict or set(row) != {"internal_ms", "ref", "status"}:
                raise PilotRejected("GMAIL_PILOT_MALFORMED")
            ref = row["ref"]
            status = row["status"]
            millis = row["internal_ms"]
            if (
                type(ref) is not str
                or len(ref) != 24
                or not ref.isalnum()
                or status not in allowed
                or type(millis) is not int
                or millis < 0
            ):
                raise PilotRejected("GMAIL_PILOT_MALFORMED")
            ledger._rows[ref] = (status, millis)
        return ledger


_MAX_CHECKPOINT_IDS = 8192
_CHECKPOINT_VERSION = 2
_CHECKPOINT_FILE = "checkpoint.json"
_HEALTH_FILE = "health.json"
_RUNTIME_LOCK = "runtime.lock"


def _retry_wait(attempt: int) -> None:
    delay = min(2**attempt, 4) * 0.05
    if delay > 0:
        time.sleep(delay)


class RuntimeLock:
    """Exclusive local lock. A dead process does not keep the lock."""

    def __init__(self, path: Path) -> None:
        if not isinstance(path, Path) or not path.is_absolute():
            raise PilotRejected("GMAIL_PILOT_TRANSPORT_REJECTED")
        if path.name != _RUNTIME_LOCK:
            raise PilotRejected("GMAIL_PILOT_TRANSPORT_REJECTED")
        self._path = path
        self._handle: object | None = None

    def acquire(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(self._path, "a+b")
        try:
            handle.seek(0)
            if sys.platform == "win32":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            raise PilotRejected("GMAIL_PILOT_RUNTIME_BUSY") from None
        self._handle = handle

    def release(self) -> None:
        handle = self._handle
        self._handle = None
        if handle is None:
            return
        try:
            handle.seek(0)
            if sys.platform == "win32":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        handle.close()


class PersistentCheckpoint:
    """HMAC-sealed completed provider ids. Bodies and mailboxes are not stored."""

    def __init__(self, directory: Path, key: bytes) -> None:
        if not isinstance(directory, Path) or not directory.is_absolute():
            raise PilotRejected("GMAIL_PILOT_MALFORMED")
        if directory.name != READONLY_CAMPAIGN:
            raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")
        if type(key) is not bytes or len(key) < 32:
            raise PilotRejected("GMAIL_PILOT_GRANT_REJECTED")
        self._path = directory / _CHECKPOINT_FILE
        self._key = key

    def load(self) -> set[str]:
        return self.load_state()[0]

    def load_state(self) -> tuple[set[str], str | None]:
        if not self._path.is_file():
            return set(), None
        try:
            parsed = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            raise PilotRejected("GMAIL_PILOT_MALFORMED") from None
        if type(parsed) is not dict or set(parsed) != {"document", "mac"}:
            raise PilotRejected("GMAIL_PILOT_MALFORMED")
        document = parsed.get("document")
        mac = parsed.get("mac")
        if type(document) is not dict or type(mac) is not str:
            raise PilotRejected("GMAIL_PILOT_MALFORMED")
        allowed = {"ids", "processed", "skipped", "status", "resume_token", "version"}
        required = {"ids", "processed", "skipped", "status"}
        if set(document) - allowed or not required <= set(document):
            raise PilotRejected("GMAIL_PILOT_MALFORMED")
        version = document.get("version")
        if version is None:
            version = 1
        if type(version) is not int or version not in {1, 2}:
            raise PilotRejected("GMAIL_PILOT_MALFORMED")
        expected = hmac.new(self._key, _checkpoint_bytes(document), "sha256").hexdigest()
        if not hmac.compare_digest(mac, expected):
            raise PilotRejected("GMAIL_PILOT_MALFORMED")
        ids = document.get("ids")
        if type(ids) is not list or len(ids) > _MAX_CHECKPOINT_IDS:
            raise PilotRejected("GMAIL_PILOT_MALFORMED")
        seen: set[str] = set()
        for item in ids:
            if type(item) is not str or _MESSAGE_ID.fullmatch(item) is None:
                raise PilotRejected("GMAIL_PILOT_MALFORMED")
            seen.add(item)
        token = document.get("resume_token")
        if token is None or token == "":
            resume = None
        elif type(token) is str and _PAGE_TOKEN.fullmatch(token) is not None:
            resume = token
        else:
            raise PilotRejected("GMAIL_PILOT_MALFORMED")
        return seen, resume

    def save(
        self,
        ids: set[str],
        *,
        status: str,
        skipped: int,
        processed: int,
        resume_token: str | None = None,
    ) -> None:
        if type(status) is not str or status == "" or len(status) > 80:
            raise PilotRejected("GMAIL_PILOT_MALFORMED")
        if type(skipped) is not int or type(processed) is not int:
            raise PilotRejected("GMAIL_PILOT_MALFORMED")
        if skipped < 0 or processed < 0:
            raise PilotRejected("GMAIL_PILOT_MALFORMED")
        if resume_token is not None:
            if type(resume_token) is not str or _PAGE_TOKEN.fullmatch(resume_token) is None:
                raise PilotRejected("GMAIL_PILOT_MALFORMED")
        ordered = sorted(item for item in ids if _MESSAGE_ID.fullmatch(item) is not None)
        if len(ordered) > _MAX_CHECKPOINT_IDS:
            raise PilotRejected("GMAIL_PILOT_CHECKPOINT_FULL")
        document: dict[str, object] = {
            "ids": ordered,
            "processed": processed,
            "skipped": skipped,
            "status": status,
            "version": _CHECKPOINT_VERSION,
        }
        if resume_token is not None:
            document["resume_token"] = resume_token
        digest = hmac.new(self._key, _checkpoint_bytes(document), "sha256").hexdigest()
        payload = json.dumps(
            {"document": document, "mac": digest},
            separators=(",", ":"),
        )
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._path.with_name(self._path.name + ".tmp")
        temporary.write_text(payload, encoding="utf-8", newline="\n")
        os.replace(temporary, self._path)


def _checkpoint_bytes(document: Mapping[str, object]) -> bytes:
    return json.dumps(document, separators=(",", ":"), sort_keys=True).encode("utf-8")


def write_local_health(directory: Path, payload: Mapping[str, object]) -> None:
    """Write a local health record. Tokens and mailboxes are refused."""

    allowed = {
        "code",
        "economic_dispatch",
        "message_count",
        "order_intent",
        "read_gets",
        "skipped",
        "token_attempts",
    }
    if not isinstance(directory, Path) or not directory.is_absolute():
        raise PilotRejected("GMAIL_PILOT_MALFORMED")
    if set(payload) - allowed:
        raise PilotRejected("GMAIL_PILOT_MALFORMED")
    text = json.dumps(dict(payload), separators=(",", ":"))
    if "@" in text or "secret" in text.lower():
        raise PilotRejected("GMAIL_PILOT_MALFORMED")
    path = directory / _HEALTH_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text + "\n", encoding="utf-8", newline="\n")
    os.replace(temporary, path)


def _provider_ref(provider_id: str) -> str:
    import hashlib

    return hashlib.sha256(b"provider:" + provider_id.encode()).hexdigest()[:24]


def _classification(disposition: str, kind: str) -> str:
    if kind != "FIXTURE":
        return "NON_ACTIONABLE"
    if disposition == "ACCEPT":
        return "ACCEPT"
    if disposition == "REJECT":
        return "REJECT"
    return "QUARANTINE"


def _header_inventory(mime: bytes) -> tuple[str, str, str]:
    import email

    message = email.message_from_bytes(mime)

    def one(name: str) -> str:
        value = message.get(name, "")
        if type(value) is not str:
            return ""
        return " ".join(value.split())[:200]

    return one("From"), one("Subject"), one("Date")


def _payload_inventory(payload: Mapping[str, object]) -> tuple[str, str, str]:
    headers = payload.get("headers")
    if type(headers) is not list:
        return "", "", ""
    found = {"from": "", "subject": "", "date": ""}
    for item in headers:
        if type(item) is not dict:
            continue
        name = item.get("name")
        value = item.get("value")
        if type(name) is not str or type(value) is not str:
            continue
        key = name.lower()
        if key in found and found[key] == "":
            found[key] = " ".join(value.split())[:200]
    return found["from"], found["subject"], found["date"]


def _acquired(
    provider_id: str,
    outcome: object,
    kind: str,
    rfc_message_id: str | None,
    *,
    sender: str = "",
    subject: str = "",
    received_at: str = "",
    thread_id: str = "",
    candidate: SignalCandidate | None = None,
) -> AcquiredMessage:
    from swingtrade.group4_email.contract import Disposition, ParseOutcome

    if type(outcome) is not ParseOutcome:
        raise PilotRejected("GMAIL_PILOT_MALFORMED")
    disposition = outcome.disposition.value
    reasons = tuple(outcome.reasons)
    instruction_ids = tuple(item.instruction_id for item in outcome.instructions)
    actionable = outcome.disposition is Disposition.ACCEPT and kind == "FIXTURE"
    if kind != "FIXTURE":
        actionable = False
        instruction_ids = ()
        if outcome.disposition is Disposition.ACCEPT:
            disposition = "QUARANTINE"
            reasons = tuple(dict.fromkeys((*reasons, "NON_FIXTURE_MESSAGE_ID")))
    summary = candidate
    return AcquiredMessage(
        provider_message_id=provider_id,
        disposition=disposition,
        reasons=reasons,
        instruction_ids=instruction_ids,
        content_digest=outcome.content_digest,
        provider_message_ref=outcome.provenance.provider_message_ref,
        source_timestamp=outcome.provenance.source_timestamp,
        duplicate=False,
        rfc_message_id=rfc_message_id,
        actionable=actionable,
        classification=_classification(disposition, kind),
        sender=sender,
        subject=subject,
        received_at=received_at,
        thread_id=thread_id,
        rfc_recognized=False if summary is None else summary.rfc_recognized,
        source_authentication="AUTH_UNKNOWN"
        if summary is None
        else summary.source_authentication,
        signal_relevant=False if summary is None else summary.relevant,
        signal_category="INSUFFICIENT_INFORMATION" if summary is None else summary.category,
        completeness="BODY_UNAVAILABLE" if summary is None else summary.completeness,
        evidence_basis="METADATA_ONLY" if summary is None else summary.evidence_basis,
        extracted_symbol="" if summary is None else summary.symbol,
        extracted_direction="" if summary is None else summary.direction,
        entry_text="" if summary is None else summary.entry_text,
        stop_text="" if summary is None else summary.stop_text,
        target_text="" if summary is None else summary.target_text,
        timing_text="" if summary is None else summary.timing_text,
        missing_fields=() if summary is None else summary.missing_fields,
        candidate_id="" if summary is None else summary.candidate_id,
        trade_horizon="UNKNOWN" if summary is None else summary.trade_horizon,
        content_role="UNKNOWN" if summary is None else summary.content_role,
        mentioned_symbols=() if summary is None else summary.mentioned_symbols,
        validated_instrument="" if summary is None else summary.validated_instrument,
        trade_instrument="" if summary is None else summary.trade_instrument,
        instrument_confidence="NONE" if summary is None else summary.instrument_confidence,
        instrument_evidence="" if summary is None else summary.instrument_evidence,
        article_access="EMAIL_BODY_UNAVAILABLE"
        if summary is None
        else summary.article_access,
        auth_trust_limitation="TRUSTED_RECEIVER_UNAVAILABLE"
        if summary is None
        else summary.auth_trust_limitation,
        supporting_spans=() if summary is None else summary.supporting_spans,
        timing_resolution="ABSENT" if summary is None else summary.timing_resolution,
        ambiguity="" if summary is None else summary.ambiguity,
    )


def _conflict(provider_id: str, rfc_message_id: str) -> AcquiredMessage:
    return AcquiredMessage(
        provider_message_id=provider_id,
        disposition="QUARANTINE",
        reasons=("CONFLICTING_DUPLICATE",),
        instruction_ids=(),
        content_digest="",
        provider_message_ref=None,
        source_timestamp=None,
        duplicate=False,
        rfc_message_id=rfc_message_id,
        actionable=False,
    )


def _duplicate(provider_id: str, rfc_message_id: str | None = None) -> AcquiredMessage:
    return AcquiredMessage(
        provider_message_id=provider_id,
        disposition="DUPLICATE",
        reasons=("DUPLICATE_PROVIDER_MESSAGE",),
        instruction_ids=(),
        content_digest="",
        provider_message_ref=None,
        source_timestamp=None,
        duplicate=True,
        rfc_message_id=rfc_message_id,
        actionable=False,
    )


def _pre_cutover(provider_id: str) -> AcquiredMessage:
    return AcquiredMessage(
        provider_message_id=provider_id,
        disposition="QUARANTINE",
        reasons=("GMAIL_PILOT_BEFORE_CUTOFF",),
        instruction_ids=(),
        content_digest="",
        provider_message_ref=None,
        source_timestamp=None,
        duplicate=False,
        classification="QUARANTINE",
    )


def _partial(
    provider_id: str,
    *,
    sender: str = "",
    subject: str = "",
    received_at: str = "",
    reasons: tuple[str, ...] = ("GMAIL_PILOT_PARTIAL",),
) -> AcquiredMessage:
    return AcquiredMessage(
        provider_message_id=provider_id,
        disposition="QUARANTINE",
        reasons=reasons,
        instruction_ids=(),
        content_digest="",
        provider_message_ref=None,
        source_timestamp=None,
        duplicate=False,
        classification="QUARANTINE",
        sender=sender,
        subject=subject,
        received_at=received_at,
    )


def _checkpoint_complete(message: AcquiredMessage) -> bool:
    if message.duplicate:
        return True
    if "GMAIL_PILOT_BEFORE_CUTOFF" in message.reasons:
        return True
    if any(reason in _RETRYABLE_REASONS for reason in message.reasons):
        return False
    return message.content_digest != ""


def _remember_completed(
    message: AcquiredMessage,
    on_completed: Callable[[str], None] | None,
    skip: set[str],
    on_research: Callable[[AcquiredMessage], None] | None = None,
) -> None:
    if not _checkpoint_complete(message):
        return
    if on_research is not None:
        on_research(message)
    skip.add(message.provider_message_id)
    if on_completed is not None:
        on_completed(message.provider_message_id)


class _ResumeExpired(Exception):
    """A follow-on page token was rejected. Newest listing is retried."""


def _collect_ids(
    session: _Session,
    selectors: tuple[str, ...],
    limit: int,
    skip_ids: set[str],
    resume_token: str | None = None,
) -> tuple[list[str], int, str | None, bool, bool]:
    unseen: list[str] = []
    skipped = 0
    observed: set[str] = set()
    pages_used = 0

    def take_page(page_token: str | None, *, resume: bool) -> str | None:
        nonlocal skipped, pages_used
        try:
            payload = session.get_object(_list_url(selectors, limit, page_token))
        except PilotRejected as rejected:
            if resume and page_token is not None and rejected.code == "GMAIL_PILOT_PROVIDER_ERROR":
                raise _ResumeExpired from None
            raise
        pages_used += 1
        rows = payload.get("messages", [])
        if type(rows) is not list:
            raise PilotRejected("GMAIL_PILOT_LIST_MALFORMED")
        page_count = 0
        for row in rows:
            provider_id = row.get("id") if type(row) is dict else None
            if type(provider_id) is not str or _MESSAGE_ID.fullmatch(provider_id) is None:
                raise PilotRejected("GMAIL_PILOT_LIST_MALFORMED")
            page_count += 1
            if page_count > limit:
                raise PilotRejected("GMAIL_PILOT_LIST_MALFORMED")
            if provider_id in observed:
                continue
            observed.add(provider_id)
            if provider_id in skip_ids:
                skipped += 1
                continue
            unseen.append(provider_id)
        token = payload.get("nextPageToken")
        if token is None:
            return None
        if type(token) is not str or _PAGE_TOKEN.fullmatch(token) is None:
            raise PilotRejected("GMAIL_PILOT_LIST_MALFORMED")
        return token

    def walk(start_token: str | None, *, resume: bool) -> str | None:
        token = start_token
        while pages_used < _LIST_PAGES and token is not None and len(unseen) < limit:
            token = take_page(token, resume=resume)
        return token

    newest_next = take_page(None, resume=False)
    newest_found = bool(unseen)
    if newest_found:
        if len(unseen) < limit:
            walk(newest_next, resume=False)
        return unseen, skipped, None, False, False
    if newest_next is None:
        return unseen, skipped, None, False, True

    leftover = newest_next
    if resume_token is not None and pages_used < _LIST_PAGES:
        try:
            leftover = take_page(resume_token, resume=True)
            if len(unseen) < limit:
                leftover = walk(leftover, resume=True)
        except _ResumeExpired:
            leftover = walk(newest_next, resume=False)
    else:
        leftover = walk(newest_next, resume=False)

    if leftover is None:
        return unseen, skipped, None, False, True
    if unseen:
        return unseen, skipped, leftover, False, False
    return unseen, skipped, leftover, True, False


def _list_url(selectors: tuple[str, ...], limit: int, page_token: str | None = None) -> str:
    query = _quote(" ".join(selectors))
    url = f"{_MESSAGES}?maxResults={limit}&q={query}"
    if page_token is None:
        return url
    return url + "&pageToken=" + _quote(page_token)


def _message_url(provider_id: str) -> str:
    return f"{_MESSAGES}/{_quote(provider_id)}?format=full"


def _metadata_url(provider_id: str) -> str:
    headers = "&".join(f"metadataHeaders={name}" for _, name in _METADATA_QUERY[1:])
    return f"{_MESSAGES}/{_quote(provider_id)}?format=metadata&{headers}"


def _require_readonly_url(url: str) -> None:
    if not url.startswith(_API) or "#" in url or "\\" in url or " " in url:
        raise PilotRejected("GMAIL_PILOT_ENDPOINT_REJECTED")
    path, separator, query = url[len(_API) :].partition("?")
    pairs = _query(query) if separator else ()
    if pairs is None:
        raise PilotRejected("GMAIL_PILOT_ENDPOINT_REJECTED")
    if path == "profile" or path == "labels":
        allowed = not pairs
    elif path == "messages":
        allowed = _message_list_query(pairs)
    elif path.startswith("messages/"):
        message_id = path.removeprefix("messages/")
        allowed = (
            _MESSAGE_ID.fullmatch(message_id) is not None
            and (pairs == (("format", "full"),) or pairs == _METADATA_QUERY)
        )
    else:
        allowed = False
    if not allowed:
        raise PilotRejected("GMAIL_PILOT_ENDPOINT_REJECTED")


def _message_list_query(pairs: tuple[tuple[str, str], ...]) -> bool:
    if len(pairs) == 2:
        return pairs[0][0] == "maxResults" and pairs[1][0] == "q"
    if len(pairs) != 3:
        return False
    return (
        pairs[0][0] == "maxResults"
        and pairs[1][0] == "q"
        and pairs[2][0] == "pageToken"
        and _PAGE_TOKEN.fullmatch(pairs[2][1]) is not None
    )


def exchange_readonly_grant(
    transport: PilotTransport,
    form: tuple[tuple[str, str], ...],
    *,
    budget: DailyBudget | ProtectedBudget | None = None,
) -> TokenGrant:
    """Exchange or refresh one readonly grant. Ambiguous failures are not retried."""

    active_budget = _budget(budget)
    if type(form) is not tuple or any(type(item) is not tuple or len(item) != 2 for item in form):
        raise PilotRejected("GMAIL_PILOT_TOKEN_REJECTED")
    keys = tuple(key for key, _ in form)
    untyped = any(type(key) is not str or type(value) is not str for key, value in form)
    if untyped:
        raise PilotRejected("GMAIL_PILOT_TOKEN_REJECTED")
    code_keys = ("grant_type", "code", "code_verifier", "client_id", "redirect_uri")
    code_secret_keys = (
        "grant_type",
        "code",
        "code_verifier",
        "client_id",
        _SECRET_FIELD,
        "redirect_uri",
    )
    refresh_keys = ("grant_type", "refresh_token", "client_id")
    refresh_secret_keys = ("grant_type", "refresh_token", "client_id", _SECRET_FIELD)
    if keys not in {code_keys, code_secret_keys, refresh_keys, refresh_secret_keys}:
        raise PilotRejected("GMAIL_PILOT_TOKEN_REJECTED")
    if _SECRET_FIELD in keys and not _printable_secret(dict(form)[_SECRET_FIELD], 256):
        raise PilotRejected("GMAIL_PILOT_TOKEN_REJECTED")
    grant = form[0]
    code_grant = ("grant_type", "authorization_code")
    refresh_grant = ("grant_type", "refresh_token")
    if grant != code_grant and grant != refresh_grant:
        raise PilotRejected("GMAIL_PILOT_TOKEN_REJECTED")
    active_budget.consume_token()
    encoded = "&".join(f"{_quote(key)}={_quote(value)}" for key, value in form).encode("ascii")
    try:
        status, raw = transport.exchange("POST", _TOKEN_URL, encoded)
    except PilotRejected:
        raise
    except TimeoutError:
        raise PilotRejected("GMAIL_PILOT_TOKEN_AMBIGUOUS") from None
    except Exception:
        raise PilotRejected("GMAIL_PILOT_TOKEN_AMBIGUOUS") from None
    if type(status) is not int or type(raw) is not bytes:
        raise PilotRejected("GMAIL_PILOT_TOKEN_REJECTED")
    if status in _REDIRECT_STATUSES:
        raise PilotRejected("GMAIL_PILOT_REDIRECT_REJECTED")
    if status != 200:
        raise _token_rejection(status, raw, refresh=grant == refresh_grant)
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        raise PilotRejected("GMAIL_OAUTH_TOKEN_RESPONSE_MALFORMED") from None
    if type(parsed) is not dict:
        raise PilotRejected("GMAIL_OAUTH_TOKEN_RESPONSE_MALFORMED")
    try:
        require_exact_granted_scope(parsed.get("scope"), READONLY_SCOPE)
    except LocalOAuthProbeRejected:
        raise PilotRejected("GMAIL_PILOT_SCOPE_REJECTED") from None
    access_token = parsed.get("access_token")
    refresh_token = parsed.get("refresh_token")
    if type(access_token) is not str or access_token == "":
        raise PilotRejected("GMAIL_OAUTH_TOKEN_MISSING_ACCESS_TOKEN")
    if not _printable_secret(access_token, 2048):
        raise PilotRejected("GMAIL_PILOT_TOKEN_REJECTED")
    if refresh_token is None:
        issued_refresh: str | None = None
    elif type(refresh_token) is str and _printable_secret(refresh_token, 512):
        issued_refresh = refresh_token
    else:
        raise PilotRejected("GMAIL_PILOT_TOKEN_REJECTED")
    return TokenGrant(
        scope=READONLY_SCOPE,
        access_token=access_token,
        refresh_token=issued_refresh,
        proof=_ISSUED,
    )


def run_readonly_connection(
    transport: PilotTransport,
    *,
    capability: str,
    client_id: str,
    redirect_uri: str,
    state: str,
    code_verifier: str,
    selectors: tuple[str, ...],
    budget: DailyBudget | ProtectedBudget | None,
    expected_mailbox: str,
    callback: tuple[tuple[str, str], ...] | None = None,
    refresh_token: str | None = None,
    limit: int = MAX_LIST_RESULTS,
    expected_mailbox_hash: str | None = None,
    mailbox_verifier: Callable[[str], bool] | None = None,
    registry: MessageIdentityRegistry | None = None,
    seen_provider_ids: set[str] | None = None,
    refresh_sink: Callable[[str], None] | None = None,
    not_before_ms: int | None = None,
    ledger: IngestionLedger | None = None,
    desktop_secret: str | None = None,
    on_completed: Callable[[str], None] | None = None,
    on_research: Callable[[AcquiredMessage], None] | None = None,
    list_resume_token: str | None = None,
) -> PilotEvidence:
    """Connect one explicit readonly selection to injected Gmail reads.

    The capability string selects the authorization request. Message reads
    accept only the grant returned by the token endpoint.
    """

    if capability != "readonly":
        raise PilotRejected("GMAIL_PILOT_SCOPE_REJECTED")
    active_budget = _budget(budget)
    if type(client_id) is not str or client_id == "" or type(state) is not str or state == "":
        raise PilotRejected("GMAIL_PILOT_TOKEN_REJECTED")
    _require_loopback(redirect_uri)
    challenge = pkce_s256_challenge(code_verifier)
    authorization = build_scoped_authorization_request(
        capability="readonly",
        client_id=client_id,
        redirect_uri=redirect_uri,
        state=state,
        code_challenge=challenge,
    )
    _require_readonly_authorization(
        authorization,
        client_id=client_id,
        redirect_uri=redirect_uri,
        state=state,
        challenge=challenge,
    )
    if (callback is None) == (refresh_token is None):
        raise PilotRejected("GMAIL_PILOT_TOKEN_REJECTED")
    extra: dict[str, str] = {} if desktop_secret is None else {_SECRET_FIELD: desktop_secret}
    if refresh_token is not None:
        token_request = build_refresh_request(
            refresh_token=refresh_token,
            client_id=client_id,
            **extra,
        )
    elif callback is not None:
        _reject_consent(callback)
        code = validate_callback(callback, state)
        token_request = build_token_request(
            code=code,
            code_verifier=code_verifier,
            client_id=client_id,
            redirect_uri=redirect_uri,
            **extra,
        )
    else:
        raise PilotRejected("GMAIL_PILOT_TOKEN_REJECTED")
    if token_request.endpoint != _TOKEN_URL:
        raise PilotRejected("GMAIL_PILOT_ENDPOINT_REJECTED")
    issued = exchange_readonly_grant(transport, token_request.form, budget=active_budget)

    def retain() -> None:
        if refresh_sink is not None and type(issued.refresh_token) is str:
            refresh_sink(issued.refresh_token)

    return acquire_readonly_messages(
        transport,
        selectors,
        grant=issued,
        budget=active_budget,
        expected_mailbox=expected_mailbox,
        expected_mailbox_hash=expected_mailbox_hash,
        mailbox_verifier=mailbox_verifier,
        limit=limit,
        registry=registry,
        seen_provider_ids=seen_provider_ids,
        not_before_ms=not_before_ms,
        ledger=ledger,
        on_mailbox_verified=retain,
        on_completed=on_completed,
        on_research=on_research,
        list_resume_token=list_resume_token,
    )


def seed_daily_budget(
    store: BudgetStore,
    now: int,
    *,
    token_attempts: int = 0,
    read_gets: int = 0,
) -> None:
    """Create the first daily record. An existing record is not replaced."""

    if type(now) is not int or type(token_attempts) is not int or type(read_gets) is not int:
        raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")
    payload = _dump_budget(
        {
            "version": 1,
            "zone": _BUDGET_ZONE,
            "day": _ny_day(now),
            "recorded_at": now,
            "token_attempts": token_attempts,
            "read_gets": read_gets,
        }
    )
    _parse_budget(payload)

    def mutate(current: str | None) -> str:
        if current is not None:
            raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")
        return payload

    store.update(mutate)


def _printable_secret(value: object, limit: int) -> bool:
    if type(value) is not str or value == "" or len(value) > limit:
        return False
    return all(33 <= ord(char) <= 126 for char in value)


def _budget_text(payload: object) -> str:
    if type(payload) is not str or payload == "" or "\x00" in payload or len(payload) > 512:
        raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")
    _parse_budget(payload)
    return payload


def _budget_for_moment(current: str | None, now: object) -> dict[str, object]:
    if current is None:
        raise PilotRejected("GMAIL_PILOT_BUDGET_MISSING")
    if type(now) is not int:
        raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")
    state = _parse_budget(current)
    recorded = state["recorded_at"]
    if type(recorded) is not int or now < recorded:
        raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")
    if _ny_day(now) != state["day"]:
        state["token_attempts"] = 0
        state["read_gets"] = 0
    return state


def _parse_budget(current: str) -> dict[str, object]:
    try:
        parsed = json.loads(current)
    except json.JSONDecodeError:
        raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID") from None
    if type(parsed) is not dict or set(parsed) != _BUDGET_KEYS:
        raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")
    version = parsed.get("version")
    zone = parsed.get("zone")
    day = parsed.get("day")
    recorded = parsed.get("recorded_at")
    tokens = parsed.get("token_attempts")
    gets = parsed.get("read_gets")
    counts_ok = (
        type(tokens) is int
        and type(gets) is int
        and 0 <= tokens <= _MAX_TOKEN_ATTEMPTS
        and 0 <= gets <= _MAX_READ_GETS
    )
    identity_ok = (
        type(version) is int
        and version == 1
        and zone == _BUDGET_ZONE
        and type(day) is str
        and type(recorded) is int
        and counts_ok
    )
    if not identity_ok or type(recorded) is not int or _ny_day(recorded) != day:
        raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")
    return {
        "version": version,
        "zone": zone,
        "day": day,
        "recorded_at": recorded,
        "token_attempts": tokens,
        "read_gets": gets,
    }


def _dump_budget(state: Mapping[str, object]) -> str:
    if set(state) != _BUDGET_KEYS:
        raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")
    return json.dumps({key: state[key] for key in sorted(_BUDGET_KEYS)}, separators=(",", ":"))


def _ny_day(epoch: int) -> str:
    if epoch < 0 or epoch > 4_102_444_800:
        raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")
    try:
        zoned = datetime.fromtimestamp(epoch, tz=_NY)
    except (OverflowError, OSError, ValueError):
        raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID") from None
    return zoned.date().isoformat()


def _require_loopback(uri: object) -> None:
    if type(uri) is not str or not uri.startswith("http://127.0.0.1:"):
        raise LocalOAuthProbeRejected("GMAIL_OAUTH_REDIRECT_REJECTED")
    port_text, slash, tail = uri.removeprefix("http://127.0.0.1:").partition("/")
    if slash != "/" or tail != "" or not port_text.isdigit() or port_text.startswith("0"):
        raise LocalOAuthProbeRejected("GMAIL_OAUTH_REDIRECT_REJECTED")
    validate_redirect_uri(uri, int(port_text))


def _require_readonly_authorization(
    request: AuthorizationRequest,
    *,
    client_id: str,
    redirect_uri: str,
    state: str,
    challenge: str,
) -> None:
    if request.endpoint != "https://accounts.google.com/o/oauth2/v2/auth":
        raise PilotRejected("GMAIL_PILOT_ENDPOINT_REJECTED")
    expected = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "scope": READONLY_SCOPE,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": state,
    }
    if dict(request.parameters) != expected:
        raise PilotRejected("GMAIL_PILOT_SCOPE_REJECTED")


def _query(query: str) -> tuple[tuple[str, str], ...] | None:
    if query == "":
        return ()
    pairs: list[tuple[str, str]] = []
    for part in query.split("&"):
        key, separator, value = part.partition("=")
        if separator != "=" or key == "" or value == "":
            return None
        pairs.append((key, value))
    return tuple(pairs)


def _quote(value: str) -> str:
    encoded: list[str] = []
    for char in value:
        if char.isalnum() or char in "-._~":
            encoded.append(char)
        else:
            encoded.append(f"%{ord(char):02X}")
    return "".join(encoded)


def _mime_from_payload(payload: Mapping[str, object]) -> tuple[bytes | None, int]:
    mime_type = payload.get("mimeType")
    if mime_type == "message/rfc822":
        return _decode_body(payload), 0
    if mime_type in {"text/plain", "text/html"}:
        text = _text_part(payload)
        if text is None:
            return None, 0
        return _single_part(payload, mime_type, text), 0
    if type(mime_type) is str and mime_type.startswith("multipart/"):
        return _multipart(payload)
    return None, 0


def _multipart(payload: Mapping[str, object]) -> tuple[bytes | None, int]:
    parts = payload.get("parts")
    if type(parts) is not list:
        return None, 0
    plain: str | None = None
    html: str | None = None
    ignored = 0
    for part in parts:
        if type(part) is not dict:
            return None, ignored
        if _attachment(part):
            ignored += 1
            continue
        kind = part.get("mimeType")
        text = _text_part(part)
        if text is None or kind not in {"text/plain", "text/html"}:
            return None, ignored
        if kind == "text/plain":
            plain = text if plain is None else plain + "\n" + text
        else:
            html = text if html is None else html + "\n" + text
    if plain is None and html is None:
        return None, ignored
    lines = _header_lines(payload)
    if lines is None:
        return None, ignored
    boundary = "pilot-boundary"
    chunks = [
        "\r\n".join(lines),
        "MIME-Version: 1.0",
        f'Content-Type: multipart/alternative; boundary="{boundary}"',
        "",
    ]
    if plain is not None:
        chunks.extend(("", f"--{boundary}", "Content-Type: text/plain; charset=utf-8", "", plain))
    if html is not None:
        chunks.extend(("", f"--{boundary}", "Content-Type: text/html; charset=utf-8", "", html))
    chunks.extend(("", f"--{boundary}--", ""))
    return "\r\n".join(chunks).encode("utf-8"), ignored


def _single_part(payload: Mapping[str, object], mime_type: str, text: str) -> bytes | None:
    lines = _header_lines(payload)
    if lines is None:
        return None
    subtype = "plain" if mime_type == "text/plain" else "html"
    header = "\r\n".join(lines)
    body = (
        f"{header}\r\nMIME-Version: 1.0\r\n"
        f"Content-Type: text/{subtype}; charset=utf-8\r\n\r\n{text}"
    )
    return body.encode("utf-8")


def _header_lines(payload: Mapping[str, object]) -> list[str] | None:
    if "headers" not in payload:
        return []
    headers = payload.get("headers")
    if type(headers) is not list:
        return None
    lines: list[str] = []
    for item in headers:
        if type(item) is not dict:
            return None
        name = item.get("name")
        value = item.get("value")
        if type(name) is not str or type(value) is not str:
            return None
        if _HEADER_NAME.fullmatch(name) is None or "\r" in value or "\n" in value:
            return None
        if name.lower() in {"mime-version", "content-type", "content-transfer-encoding"}:
            continue
        lines.append(f"{name}: {value}")
    return lines


def _text_part(payload: Mapping[str, object]) -> str | None:
    raw = _decode_body(payload)
    if raw is None:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeError:
        return None


def _decode_body(payload: Mapping[str, object]) -> bytes | None:
    body = payload.get("body")
    if type(body) is not dict or "attachmentId" in body:
        return None
    data = body.get("data")
    if data is None:
        return b""
    if type(data) is not str:
        return None
    try:
        return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
    except ValueError:
        return None


def _attachment(part: Mapping[str, object]) -> bool:
    filename = part.get("filename")
    body = part.get("body")
    if type(filename) is str and filename != "":
        return True
    return type(body) is dict and "attachmentId" in body


READONLY_CAMPAIGN = "GMAIL-READONLY-SIGNAL-DISCOVERY-20261114-R1"
STANDING_DECISION = "LANE1_GMAIL_STANDING_READONLY_CONNECTION_AUTHORIZED"
_GRANT_KEYS = frozenset(
    {
        "budget_id",
        "campaign",
        "capability",
        "custody_target",
        "decision",
        "endpoints",
        "expires_at",
        "mailbox_hash",
        "methods",
        "not_before",
        "revoked",
        "runtime",
        "scope",
        "selector",
    }
)
_GRANT_ENDPOINTS = [
    "https://oauth2.googleapis.com/token",
    "https://gmail.googleapis.com/gmail/v1/users/me/",
]
_GRANT_METHODS = ["GET", "POST"]
_PROTECTED_KEYS = frozenset(
    {"budget_id", "day", "read_gets", "recorded_at", "token_attempts", "version", "zone"}
)
_PRIOR_KEYS = frozenset(
    {"prior_day", "prior_read_gets", "prior_recorded_at", "prior_token_attempts"}
)
_PROTECTED_KEY_SETS = frozenset(
    {frozenset(_PROTECTED_KEYS), frozenset(_PROTECTED_KEYS | _PRIOR_KEYS)}
)


class _Authorized:
    """Private proof that a grant passed the local authenticator."""


_AUTHORIZED = _Authorized()


class _Trusted:
    """Private proof that the local grant file authenticated."""


_TRUSTED = _Trusted()


@dataclass(frozen=True)
class TrustedRuntime:
    """Grant proof held only by the runtime. A caller cannot supply it."""

    campaign: str
    proof: object = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.proof is not _TRUSTED or self.campaign != READONLY_CAMPAIGN:
            raise PilotRejected("GMAIL_PILOT_GRANT_UNVERIFIED")


def standing_network_allowed(grant: object) -> bool:
    """A caller flag or an in-memory grant object does not enable the network."""

    if type(grant) is not TrustedRuntime:
        return False
    return grant.proof is _TRUSTED


@dataclass(frozen=True)
class OperatorGrant:
    """Locally checked readonly grant. It does not enable the network by itself."""

    capability: str
    campaign: str
    mailbox_hash: str = field(repr=False)
    expires_at: int
    proof: object = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.proof is not _AUTHORIZED:
            raise PilotRejected("GMAIL_PILOT_GRANT_UNVERIFIED")
        if self.capability != "readonly" or self.campaign != READONLY_CAMPAIGN:
            raise PilotRejected("GMAIL_PILOT_GRANT_REJECTED")


@dataclass(frozen=True)
class AcquisitionAudit:
    """Sanitized handoff record. It has no body, token, or mailbox address."""

    campaign: str
    provider_message_id: str
    content_digest: str
    classification: str
    reasons: tuple[str, ...]
    receipt_key: str | None
    replay_kind: str | None
    correlation_id: str
    source_timestamp: str | None

    def __post_init__(self) -> None:
        if self.campaign != READONLY_CAMPAIGN or self.classification not in {
            "ACCEPT",
            "REJECT",
            "QUARANTINE",
            "NON_ACTIONABLE",
        }:
            raise PilotRejected("GMAIL_PILOT_MALFORMED")
        if len(self.correlation_id) != 64 or any(
            character not in "0123456789abcdef" for character in self.correlation_id
        ):
            raise PilotRejected("GMAIL_PILOT_MALFORMED")


def mailbox_hash(mailbox: str) -> str:
    if type(mailbox) is not str or mailbox == "" or any(ord(char) < 33 for char in mailbox):
        raise PilotRejected("GMAIL_PILOT_MAILBOX_REJECTED")
    return hashlib.sha256(mailbox.encode("utf-8")).hexdigest()


def mailbox_commitment(mailbox: str, pepper: bytes) -> str:
    """Return the keyed mailbox binding used by the attended runtime."""

    if type(mailbox) is not str or mailbox == "" or any(ord(char) < 33 for char in mailbox):
        raise PilotRejected("GMAIL_PILOT_MAILBOX_REJECTED")
    if type(pepper) is not bytes or len(pepper) < 32 or len(pepper) > 256:
        raise PilotRejected("GMAIL_PILOT_GRANT_REJECTED")
    return hmac.new(pepper, b"mailbox-v1:" + mailbox.encode("utf-8"), "sha256").hexdigest()


def verify_mailbox_commitment(mailbox: str, commitment: object, pepper: bytes) -> bool:
    """Compare one profile address to the stored HMAC. The address is not logged."""

    if type(commitment) is not str or len(commitment) != 64:
        return False
    try:
        expected = mailbox_commitment(mailbox, pepper)
    except PilotRejected:
        return False
    return hmac.compare_digest(expected, commitment)


def grant_mac(document: Mapping[str, object], key: bytes) -> str:
    return hmac.new(key, _grant_bytes(document), hashlib.sha256).hexdigest()


@dataclass(frozen=True)
class RenewalEvidence:
    """HMAC-authenticated local envelope. It is not provider-access authority."""

    mailbox_hash: str = field(repr=False)
    selector: str
    not_before: int
    expires_at: int
    expired: bool
    campaign: str
    scope: str


def validate_operator_grant(
    document: object,
    mac: object,
    key: object,
    now: object,
) -> OperatorGrant:
    """Accept one canonical grant. A caller flag is not a signature."""

    if type(key) is not bytes or len(key) < 32 or type(mac) is not str or type(now) is not int:
        raise PilotRejected("GMAIL_PILOT_GRANT_REJECTED")
    payload = _grant_bytes(document)
    expected = hmac.new(key, payload, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, mac):
        raise PilotRejected("GMAIL_PILOT_GRANT_REJECTED")
    if type(document) is not dict:
        raise PilotRejected("GMAIL_PILOT_GRANT_REJECTED")
    _require_grant_fields(document, now)
    return OperatorGrant(
        capability="readonly",
        campaign=READONLY_CAMPAIGN,
        mailbox_hash=str(document["mailbox_hash"]),
        expires_at=int(document["expires_at"]),
        proof=_AUTHORIZED,
    )


def authenticate_local_grant_evidence(
    document: object,
    mac: object,
    key: object,
    now: object,
) -> RenewalEvidence:
    """Authenticate an envelope for renewal. Expiry does not confer access."""

    if type(key) is not bytes or len(key) < 32 or type(mac) is not str or type(now) is not int:
        raise PilotRejected("GMAIL_PILOT_GRANT_REJECTED")
    payload = _grant_bytes(document)
    expected = hmac.new(key, payload, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, mac):
        raise PilotRejected("GMAIL_PILOT_GRANT_REJECTED")
    if type(document) is not dict:
        raise PilotRejected("GMAIL_PILOT_GRANT_REJECTED")
    _require_grant_identity(document)
    starts = document["not_before"]
    ends = document["expires_at"]
    if type(starts) is not int or type(ends) is not int or starts > now:
        raise PilotRejected("GMAIL_PILOT_GRANT_REJECTED")
    return RenewalEvidence(
        mailbox_hash=str(document["mailbox_hash"]),
        selector=str(document["selector"]),
        not_before=int(starts),
        expires_at=int(ends),
        expired=now >= int(ends),
        campaign=READONLY_CAMPAIGN,
        scope=READONLY_SCOPE,
    )


def assess_readonly_runtime(
    document: object,
    mac: object,
    *,
    key: object,
    now: object,
) -> str:
    """Report the runtime gate. A valid grant still does not open the network."""

    if standing_network_allowed(document) is not False or key is None:
        return "GMAIL_OAUTH_LIVE_UNAUTHORIZED"
    try:
        validate_operator_grant(document, mac, key, now)
    except PilotRejected as rejected:
        return rejected.code
    return "GMAIL_OAUTH_LIVE_UNAUTHORIZED"


@dataclass(frozen=True)
class RuntimePaths:
    """Fixed local files. The Windows command does not accept these as arguments."""

    grant_file: Path
    key_file: Path
    budget_dir: Path
    client_file: Path

    def __post_init__(self) -> None:
        paths = (self.grant_file, self.key_file, self.budget_dir, self.client_file)
        if any(not isinstance(path, Path) for path in paths):
            raise PilotRejected("GMAIL_PILOT_GRANT_REJECTED")
        if self.budget_dir.name != READONLY_CAMPAIGN:
            raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")


@dataclass(frozen=True)
class RuntimeInspection:
    """Sanitized runtime result. It has no mailbox, body, or token."""

    code: str
    profile_matched: bool
    message_count: int
    classifications: tuple[str, ...]
    dispositions: tuple[str, ...]
    senders: tuple[str, ...]
    subjects: tuple[str, ...]
    received_at: tuple[str, ...]
    reasons: tuple[str, ...]
    provider_refs: tuple[str, ...]
    signal_hints: tuple[bool, ...]
    token_attempts: int
    read_gets: int
    transport_mode: str
    economic_dispatch: bool
    signal_categories: tuple[str, ...] = ()
    evidence_bases: tuple[str, ...] = ()
    completeness: tuple[str, ...] = ()
    rfc_recognized: tuple[bool, ...] = ()
    source_auth: tuple[str, ...] = ()
    extracted_symbols: tuple[str, ...] = ()
    no_order_report: str = ""
    skipped_count: int = 0
    forward_handoff: str = ""

    def __post_init__(self) -> None:
        if self.economic_dispatch is not False or self.transport_mode not in {"injected", "live"}:
            raise PilotRejected("GMAIL_PILOT_MALFORMED")


class _HttpResponse(Protocol):
    status: int

    def read(self, size: int) -> bytes: ...

    def close(self) -> None: ...


class _HttpOpener(Protocol):
    def open(self, request: object, timeout: int = 0) -> _HttpResponse: ...


class BoundOpenerTransport:
    """One exchange through the pinned opener. Ambiguous token posts are not retried."""

    def __init__(self, opener: _HttpOpener) -> None:
        self._opener = opener

    def exchange(
        self,
        method: str,
        url: str,
        body: bytes = b"",
        bearer: str | None = None,
    ) -> tuple[int, bytes]:
        import ssl
        from urllib.request import Request

        if method not in {"GET", "POST"}:
            raise PilotRejected("GMAIL_PILOT_ENDPOINT_REJECTED")
        if method == "GET":
            _require_readonly_url(url)
        elif url != _TOKEN_URL:
            raise PilotRejected("GMAIL_PILOT_ENDPOINT_REJECTED")
        request = Request(url, data=body if method == "POST" else None, method=method)
        if bearer is not None:
            request.add_header("Authorization", "Bearer " + bearer)
        try:
            response = self._opener.open(request, timeout=30)
        except PilotRejected:
            raise
        except ssl.SSLError:
            raise PilotRejected("GMAIL_PILOT_TLS_REJECTED") from None
        except TimeoutError:
            self._transport_error(method)
        except Exception as error:
            recovered = _http_error_body(error)
            if recovered is not None:
                return recovered
            self._transport_error(method)
        else:
            try:
                status = int(response.status)
                limit = _response_limit(url) if method == "GET" else _MAX_RESPONSE_BYTES
                raw = response.read(limit + 1)
            finally:
                response.close()
            return status, bounded_body(raw, limit=limit)

    def _transport_error(self, method: str) -> NoReturn:
        if method == "POST":
            raise PilotRejected("GMAIL_PILOT_TOKEN_AMBIGUOUS")
        raise PilotRejected("GMAIL_PILOT_TRANSPORT_REJECTED")


_ANCHOR_PATH = "docs/connectivity/gmail-standing-authorization.json"
_PILOT_PATH = "src/swingtrade/group4_email/gmail_readonly_pilot.py"
_ANCHOR_KEYS = frozenset(
    {
        "campaign",
        "custody_target",
        "decision",
        "expires_at",
        "integrated_commit",
        "integrated_tree",
        "mailbox_hash",
        "not_before",
        "revoked",
        "runtime",
        "scope",
        "selector",
        "verifier",
    }
)
_MAX_GRANT_WINDOW = 366 * 24 * 60 * 60
_VERIFIER = re.compile(r"^bc-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_SHA = re.compile(r"^[0-9a-f]{40}$")


def evaluate_canonical_authorization(
    document: object,
    *,
    now: object,
    ancestor: bool,
    tree: object,
    source_blob: object,
    recorded_blob: object,
) -> str:
    """Judge one canonical decision. A passing shape does not open the network."""

    from swingtrade.gmail_credential.identity import CANONICAL_TARGET

    if document is None:
        return "GMAIL_PROVIDER_AUTHORIZATION_NOT_YET_EFFECTIVE"
    if type(document) is not dict or set(document) != _ANCHOR_KEYS:
        return "GMAIL_PILOT_GRANT_REJECTED"
    selector = document.get("selector")
    mailbox = document.get("mailbox_hash")
    verifier = document.get("verifier")
    commit = document.get("integrated_commit")
    recorded_tree = document.get("integrated_tree")
    starts = document.get("not_before")
    ends = document.get("expires_at")
    window = ends - starts if type(ends) is int and type(starts) is int else 0
    identity_ok = (
        document.get("decision") == STANDING_DECISION
        and document.get("campaign") == READONLY_CAMPAIGN
        and document.get("scope") == READONLY_SCOPE
        and document.get("runtime") == "win32"
        and document.get("custody_target") == CANONICAL_TARGET
        and document.get("revoked") is False
        and type(selector) is str
        and _SELECTOR.fullmatch(selector) is not None
        and type(mailbox) is str
        and len(mailbox) == 64
        and all(character in "0123456789abcdef" for character in mailbox)
        and type(verifier) is str
        and _VERIFIER.fullmatch(verifier) is not None
        and type(commit) is str
        and _SHA.fullmatch(commit) is not None
        and type(recorded_tree) is str
        and _SHA.fullmatch(recorded_tree) is not None
        and type(starts) is int
        and type(ends) is int
        and type(now) is int
        and 1 <= window <= _MAX_GRANT_WINDOW
        and starts <= now < ends
    )
    if not identity_ok:
        return "GMAIL_PILOT_GRANT_REJECTED"
    blobs_ok = (
        ancestor is True
        and tree == recorded_tree
        and type(source_blob) is str
        and type(recorded_blob) is str
        and _SHA.fullmatch(source_blob) is not None
        and source_blob == recorded_blob
    )
    if not blobs_ok:
        return "GMAIL_PILOT_CANONICAL_MISMATCH"
    return "GMAIL_CANONICAL_GRANT_SHAPE_PASS"


def canonical_standing_access_effective(record: object = None) -> bool:
    """Return whether origin/main carries a valid standing decision.

    A caller object, repository prose, and a local MAC file do not count.
    This function does not issue the Operator decision.
    """

    if record is not None:
        return False
    try:
        _require_live_anchor(int(time.time()))
    except PilotRejected:
        return False
    return True


def _require_live_anchor(now: int) -> dict[str, object]:
    if type(now) is not int:
        raise PilotRejected("GMAIL_PILOT_GRANT_REJECTED")
    document = _load_main_anchor()
    if document is None:
        raise PilotRejected("GMAIL_PROVIDER_AUTHORIZATION_NOT_YET_EFFECTIVE")
    commit = document.get("integrated_commit")
    if type(commit) is not str or _SHA.fullmatch(commit) is None:
        raise PilotRejected("GMAIL_PILOT_CANONICAL_MISMATCH")
    code = evaluate_canonical_authorization(
        document,
        now=now,
        ancestor=_git_ancestor(commit),
        tree=_git_text(["rev-parse", f"{commit}^{{tree}}"]),
        source_blob=_git_text(["rev-parse", f"HEAD:{_PILOT_PATH}"]),
        recorded_blob=_git_text(["rev-parse", f"{commit}:{_PILOT_PATH}"]),
    )
    if code != "GMAIL_CANONICAL_GRANT_SHAPE_PASS":
        raise PilotRejected(code)
    return document


def _match_grant_to_anchor(document: dict[str, object], anchor: dict[str, object]) -> None:
    if document.get("mailbox_hash") != anchor.get("mailbox_hash"):
        raise PilotRejected("GMAIL_PILOT_MAILBOX_REJECTED")
    same = (
        document.get("selector") == anchor.get("selector")
        and document.get("campaign") == anchor.get("campaign")
        and document.get("scope") == anchor.get("scope")
        and document.get("runtime") == anchor.get("runtime")
        and document.get("custody_target") == anchor.get("custody_target")
        and document.get("decision") == anchor.get("decision")
    )
    local_start = document.get("not_before")
    local_end = document.get("expires_at")
    anchor_start = anchor.get("not_before")
    anchor_end = anchor.get("expires_at")
    inside = (
        type(local_start) is int
        and type(local_end) is int
        and type(anchor_start) is int
        and type(anchor_end) is int
        and local_start >= anchor_start
        and local_end <= anchor_end
    )
    if not same or not inside:
        raise PilotRejected("GMAIL_PILOT_GRANT_REJECTED")


def _load_main_anchor() -> dict[str, object] | None:
    raw = _git_text(["show", f"origin/main:{_ANCHOR_PATH}"])
    if raw is None:
        return None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if type(parsed) is not dict:
        return None
    return parsed


def _git_ancestor(commit: str) -> bool:
    import subprocess

    try:
        completed = subprocess.run(
            ["git", "merge-base", "--is-ancestor", commit, "origin/main"],
            cwd=_repo_root(),
            capture_output=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return completed.returncode == 0


def _git_text(args: list[str]) -> str | None:
    import subprocess

    try:
        completed = subprocess.run(
            ["git", *args],
            cwd=_repo_root(),
            capture_output=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if completed.returncode != 0 or completed.stdout == b"":
        return None
    try:
        text = completed.stdout.decode("utf-8").strip()
    except UnicodeError:
        return None
    return text or None


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def production_runtime_paths() -> RuntimePaths:
    """Return the attended Windows paths. This does not create or read them."""

    root = Path.home() / "AppData" / "Local" / "swing-trading" / "lane3" / "gmail"
    return RuntimePaths(
        grant_file=root / "standing-grant.json",
        key_file=root / "grant-key.bin",
        budget_dir=root / READONLY_CAMPAIGN,
        client_file=root / "desktop-client.json",
    )


def initialize_protected_runtime_budget(paths: RuntimePaths, *, now: int) -> None:
    """Create the first sealed budget after the grant authenticates. No provider call."""

    _document, key = _authenticated_key(paths, now)
    try:
        store = SealedFileStore(paths.budget_dir)
        if store.read() is not None:
            raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")
        establish_protected_budget(store, now, bytes(key))
    finally:
        _wipe(key)


def execute_trusted_runtime(
    paths: RuntimePaths,
    *,
    now: int,
    transport: PilotTransport | None = None,
    custody_factory: Callable[[], object] | None = None,
    attended_login: Callable[..., PilotEvidence] | None = None,
) -> RuntimeInspection:
    """Run one readonly refresh or first login. A local MAC cannot open the network."""

    import sys

    anchor: dict[str, object] | None = None
    if transport is None:
        anchor = _require_live_anchor(now)
    document, key = _authenticated_key(paths, now)
    lock = RuntimeLock(paths.grant_file.parent / _RUNTIME_LOCK)
    lock.acquire()
    try:
        if anchor is not None:
            _match_grant_to_anchor(document, anchor)
        client_id, desktop_secret = _desktop_client_material(
            paths.client_file,
            required=transport is None,
        )
        if transport is None:
            if paths != production_runtime_paths() or sys.platform != "win32":
                raise PilotRejected("GMAIL_OAUTH_LIVE_UNAUTHORIZED")
            active: PilotTransport = BoundOpenerTransport(cast(_HttpOpener, readonly_opener()))
            mode = "live"
        else:
            active = transport
            mode = "injected"
        store = SealedFileStore(paths.budget_dir)
        current = store.read()
        if current is None:
            raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")
        opened = _open_budget(current, bytes(key), now)
        if attended_login is None:
            gets = opened.get("read_gets")
            tokens = opened.get("token_attempts")
            if type(gets) is not int or type(tokens) is not int:
                raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")
            if gets > _MAX_READ_GETS - _POLL_MINIMUM_GETS or tokens >= _MAX_TOKEN_ATTEMPTS:
                raise PilotRejected("GMAIL_PILOT_BUDGET_INSUFFICIENT")
        trusted = TrustedRuntime(campaign=READONLY_CAMPAIGN, proof=_TRUSTED)
        if not standing_network_allowed(trusted):
            raise PilotRejected("GMAIL_OAUTH_LIVE_UNAUTHORIZED")
        port = _custody_port(paths, trusted, custody_factory, mode)
        pepper = bytes(key)
        commitment = str(document["mailbox_hash"])
        checkpoint = PersistentCheckpoint(paths.budget_dir, pepper)
        prior, prior_resume = checkpoint.load_state()
        completed = set(prior)
        from swingtrade.group4_email.research_delivery import (
            ResearchCandidateStore,
            ResearchDeliveryRejected,
            protect_user_file,
        )

        research_store = ResearchCandidateStore(
            paths.budget_dir,
            bytes(key),
            now=lambda: now,
            protect=protect_user_file,
        )
        try:
            research_store.maintain()
        except ResearchDeliveryRejected as rejected:
            raise PilotRejected(rejected.code) from None

        def _bound(address: str) -> bool:
            return verify_mailbox_commitment(address, commitment, pepper)

        def _research(message: AcquiredMessage) -> None:
            try:
                research_store.deliver(message)
            except ResearchDeliveryRejected as rejected:
                raise PilotRejected(rejected.code) from None

        def _remember(provider_id: str) -> None:
            completed.add(provider_id)
            checkpoint.save(
                completed,
                status="CHECKPOINT",
                skipped=0,
                processed=len(completed),
                resume_token=prior_resume,
            )

        budget = ProtectedBudget(store, lambda: now, bytes(key))
        material = bytearray()
        try:
            try:
                material.extend(_custody_bytes(port))
            except PilotRejected as rejected:
                if rejected.code != "GMAIL_PILOT_CUSTODY_ABSENT" or attended_login is None:
                    raise
                evidence = attended_login(
                    active,
                    budget,
                    client_id,
                    str(document["selector"]),
                    _bound,
                    port,
                    desktop_secret,
                )
            else:
                refresh = material.decode("ascii")
                evidence = run_readonly_connection(
                    active,
                    capability="readonly",
                    client_id=client_id,
                    redirect_uri=loopback_redirect(1),
                    state=new_oauth_state(),
                    code_verifier=new_pkce_verifier(),
                    selectors=(str(document["selector"]),),
                    budget=budget,
                    expected_mailbox="bound-by-hash",
                    mailbox_verifier=_bound,
                    refresh_token=refresh,
                    desktop_secret=desktop_secret,
                    seen_provider_ids=prior,
                    on_completed=_remember,
                    on_research=_research,
                    list_resume_token=prior_resume,
                )
        finally:
            _wipe(material)
            _release_port(port)
        opened = _open_budget(store.read() or "", bytes(key), now)
        inspected = _inspection(evidence, opened, mode)
        for message in evidence.messages:
            if _checkpoint_complete(message):
                completed.add(message.provider_message_id)
        skipped = inspected.skipped_count
        if evidence.clear_resume:
            next_resume = None
        elif evidence.resume_token:
            next_resume = evidence.resume_token
        else:
            next_resume = prior_resume
        checkpoint.save(
            completed,
            status=inspected.code,
            skipped=skipped,
            processed=inspected.message_count,
            resume_token=next_resume,
        )
        write_local_health(
            paths.grant_file.parent,
            {
                "code": inspected.code,
                "message_count": inspected.message_count,
                "skipped": skipped,
                "token_attempts": inspected.token_attempts,
                "read_gets": inspected.read_gets,
                "economic_dispatch": False,
                "order_intent": "NONE",
            },
        )
        return inspected
    except PilotRejected as rejected:
        write_local_health(
            paths.grant_file.parent,
            {
                "code": rejected.code,
                "message_count": 0,
                "skipped": 0,
                "economic_dispatch": False,
                "order_intent": "NONE",
            },
        )
        raise
    finally:
        lock.release()
        _wipe(key)


def _authenticated_key(paths: RuntimePaths, now: int) -> tuple[dict[str, object], bytearray]:
    loaded = _load_grant_envelope(paths.grant_file)
    if loaded is None:
        raise PilotRejected("GMAIL_OAUTH_LIVE_UNAUTHORIZED")
    document, mac = loaded
    if type(now) is not int:
        raise PilotRejected("GMAIL_PILOT_GRANT_REJECTED")
    _require_grant_fields(document, now)
    if not paths.key_file.is_file():
        raise PilotRejected("GMAIL_OAUTH_LIVE_UNAUTHORIZED")
    key = bytearray(paths.key_file.read_bytes())
    try:
        if len(key) < 32 or len(key) > 256:
            raise PilotRejected("GMAIL_PILOT_GRANT_REJECTED")
        validate_operator_grant(document, mac, bytes(key), now)
    except BaseException:
        _wipe(key)
        raise
    return document, key


def _load_grant_envelope(path: Path) -> tuple[dict[str, object], str] | None:
    if not path.is_file():
        return None
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise PilotRejected("GMAIL_PILOT_GRANT_REJECTED") from None
    if type(parsed) is not dict or set(parsed) != {"document", "mac"}:
        raise PilotRejected("GMAIL_PILOT_GRANT_REJECTED")
    document = parsed.get("document")
    mac = parsed.get("mac")
    if type(document) is not dict or type(mac) is not str:
        raise PilotRejected("GMAIL_PILOT_GRANT_REJECTED")
    return document, mac


def _desktop_client_id(path: Path) -> str:
    client_id, _secret = _desktop_client_material(path, required=False)
    return client_id


def _desktop_client_material(path: Path, *, required: bool) -> tuple[str, str | None]:
    if not path.is_file():
        raise PilotRejected("GMAIL_OAUTH_CLIENT_REJECTED")
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise PilotRejected("GMAIL_OAUTH_CLIENT_REJECTED") from None
    installed = parsed.get("installed") if type(parsed) is dict else None
    client_id = installed.get("client_id") if type(installed) is dict else None
    secret = installed.get(_SECRET_FIELD) if type(installed) is dict else None
    if type(client_id) is not str or client_id == "" or len(client_id) > 256:
        raise PilotRejected("GMAIL_OAUTH_CLIENT_REJECTED")
    if secret is None:
        if required:
            raise PilotRejected("GMAIL_OAUTH_CLIENT_REJECTED")
        return client_id, None
    if not _printable_secret(secret, 256):
        raise PilotRejected("GMAIL_OAUTH_CLIENT_REJECTED")
    return client_id, secret


def _custody_port(
    paths: RuntimePaths,
    trusted: TrustedRuntime,
    factory: Callable[[], object] | None,
    mode: str,
) -> object:
    if factory is not None:
        return factory()
    if mode == "live" and paths == production_runtime_paths():
        return WindowsCredentialApi(trusted)
    raise PilotRejected("GMAIL_OAUTH_LIVE_UNAUTHORIZED")


def _custody_bytes(port: object) -> bytes:
    reader = getattr(port, "read", None)
    if reader is None:
        raise PilotRejected("GMAIL_PILOT_CUSTODY_REJECTED")
    material = reader()
    if type(material) is not bytes or material == b"" or len(material) > 4096:
        raise PilotRejected("GMAIL_PILOT_CUSTODY_REJECTED")
    if any(byte < 33 or byte > 126 for byte in material):
        raise PilotRejected("GMAIL_PILOT_CUSTODY_REJECTED")
    return bytes(material)


def _release_port(port: object) -> None:
    release = getattr(port, "release", None)
    if release is None:
        raise PilotRejected("GMAIL_PILOT_CUSTODY_REJECTED")
    release()


def _inspection(
    evidence: PilotEvidence,
    opened: Mapping[str, object],
    mode: str,
) -> RuntimeInspection:
    tokens = opened.get("token_attempts")
    gets = opened.get("read_gets")
    if type(tokens) is not int or type(gets) is not int:
        raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")
    skipped = evidence.skipped_count + sum(1 for message in evidence.messages if message.duplicate)
    if evidence.list_truncated and not evidence.messages:
        code = "GMAIL_READONLY_LIST_WINDOW_EXHAUSTED"
    elif mode == "live":
        if evidence.messages:
            code = "GMAIL_READONLY_SIGNAL_DISCOVERY_CONNECTED"
        elif skipped > 0:
            code = "GMAIL_IDEMPOTENT_REPLAY_PASS"
        else:
            code = "GMAIL_READONLY_CONNECTED_NO_MATCHING_SIGNALS"
    else:
        code = "READONLY_RUNTIME_INJECTED_PASS"
    try:
        handoff = _runtime_forward_handoff()
    except Exception:
        handoff = ""
    return RuntimeInspection(
        code=code,
        profile_matched=True,
        message_count=len(evidence.messages),
        classifications=tuple(message.classification for message in evidence.messages),
        dispositions=tuple(message.disposition for message in evidence.messages),
        senders=tuple(message.sender for message in evidence.messages),
        subjects=tuple(message.subject for message in evidence.messages),
        received_at=tuple(message.received_at for message in evidence.messages),
        reasons=tuple(",".join(message.reasons) for message in evidence.messages),
        provider_refs=tuple(message.provider_message_id for message in evidence.messages),
        signal_hints=tuple(
            message.actionable or message.signal_relevant for message in evidence.messages
        ),
        token_attempts=tokens,
        read_gets=gets,
        transport_mode=mode,
        economic_dispatch=evidence.economic_dispatch,
        signal_categories=tuple(message.signal_category for message in evidence.messages),
        evidence_bases=tuple(message.evidence_basis for message in evidence.messages),
        completeness=tuple(message.completeness for message in evidence.messages),
        rfc_recognized=tuple(message.rfc_recognized for message in evidence.messages),
        source_auth=tuple(message.source_authentication for message in evidence.messages),
        extracted_symbols=tuple(message.extracted_symbol for message in evidence.messages),
        no_order_report=_runtime_no_order_report(evidence.messages),
        skipped_count=skipped,
        forward_handoff=handoff,
    )


def _runtime_forward_handoff() -> str:
    """Attach ephemeral Test B packets. Reporting faults do not raise."""

    try:
        from swingtrade.group4_email.signal_eligibility import drain_forward_handoffs

        packets = drain_forward_handoffs()
    except Exception:
        return ""
    if type(packets) is not tuple or not packets:
        return ""
    text = "\n".join(item for item in packets if type(item) is str)
    if text == "" or "@" in text or "secret" in text.lower():
        return ""
    if "refresh-token" in text.lower() or "page_token" in text.lower():
        return ""
    return text


def _runtime_no_order_report(messages: tuple[AcquiredMessage, ...]) -> str:
    from swingtrade.group4_email.no_order_report import ReportRow, render_no_order_report
    from swingtrade.group4_email.signal_candidate import SignalCandidate

    rows: list[ReportRow] = []
    for message in messages:
        candidate = SignalCandidate(
            category=message.signal_category,
            relevant=message.signal_relevant,
            completeness=message.completeness,
            evidence_basis=message.evidence_basis,
            rfc_recognized=message.rfc_recognized,
            source_authentication=message.source_authentication,
            symbol=message.extracted_symbol,
            asset_class="",
            direction=message.extracted_direction,
            entry_text=message.entry_text,
            stop_text=message.stop_text,
            target_text=message.target_text,
            timing_text=message.timing_text,
            missing_fields=message.missing_fields,
            candidate_id=message.candidate_id,
            trade_horizon=message.trade_horizon,
            content_role=message.content_role,
            mime_bytes=0,
            visible_text_bytes=0,
            omitted=False,
            omit_reason="",
            supporting_spans=message.supporting_spans,
            receipt_id="UNAVAILABLE",
            timing_resolution=message.timing_resolution,
            ambiguity=message.ambiguity,
            mentioned_symbols=message.mentioned_symbols,
            validated_instrument=message.validated_instrument,
            trade_instrument=message.trade_instrument,
            instrument_confidence=message.instrument_confidence,
            instrument_evidence=message.instrument_evidence,
            article_access=message.article_access,
            auth_trust_limitation=message.auth_trust_limitation,
        )
        rows.append(
            ReportRow(
                subject=message.subject,
                received_at=message.received_at,
                candidate=candidate,
                disposition="NO_ORDER",
                duplicate=message.duplicate,
                content_digest=message.content_digest,
                provider_ref=message.provider_message_id,
            )
        )
    return render_no_order_report(tuple(rows))


def _wipe(buffer: bytearray) -> None:
    for index in range(len(buffer)):
        buffer[index] = 0


class WindowsCredentialApi:
    """Approved custody target. Constructed only after the local grant authenticates."""

    def __init__(self, trusted: TrustedRuntime) -> None:
        if type(trusted) is not TrustedRuntime or not standing_network_allowed(trusted):
            raise PilotRejected("GMAIL_OAUTH_LIVE_UNAUTHORIZED")
        self._trusted = trusted

    def read(self) -> bytes:
        return native_credential_read(self._trusted)

    def store(self, secret: str) -> None:
        from swingtrade.gmail_credential.identity import CANONICAL_TARGET

        _windows_cred_write(CANONICAL_TARGET, secret)

    def release(self) -> None:
        return None


def establish_protected_budget(store: BudgetStore, now: int, key: bytes) -> None:
    """Write the first sealed record. An existing or deleted-and-reused store is refused."""

    if type(now) is not int or type(key) is not bytes or len(key) < 32:
        raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")
    payload = _seal_budget(_protected_state(now, 0, 0), key)

    def mutate_pair(current: str | None, highwater: str | None) -> tuple[str, str]:
        if current is not None or highwater is not None:
            raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")
        return payload, payload

    updater = getattr(store, "update_with_highwater", None)
    if callable(updater):
        updater(mutate_pair)
        return

    def mutate(current: str | None) -> str:
        if current is not None:
            raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")
        return payload

    store.update(mutate)


class SealedMemoryStore:
    """Process-local sealed record. It does not interpret or reset counts."""

    def __init__(self) -> None:
        self._payload: str | None = None
        self._highwater: str | None = None
        self._lock = threading.Lock()

    def read(self) -> str | None:
        with self._lock:
            return self._payload

    def update(self, mutate: Callable[[str | None], str]) -> None:
        with self._lock:
            replacement = mutate(self._payload)
            self._payload = _sealed_text(replacement)

    def update_with_highwater(
        self, mutate: Callable[[str | None, str | None], tuple[str, str]]
    ) -> None:
        with self._lock:
            payload, highwater = mutate(self._payload, self._highwater)
            self._payload = _sealed_text(payload)
            self._highwater = _sealed_text(highwater)


class SealedFileStore:
    """Cross-process sealed record. The caller does not choose the file name."""

    def __init__(self, directory: Path) -> None:
        self._path = protected_budget_file(directory)
        self._highwater_path = protected_highwater_file(directory)
        self._lock_path = self._path.with_name(self._path.name + ".lock")

    def read(self) -> str | None:
        descriptor = self._acquire()
        try:
            if not self._path.exists():
                return None
            return self._path.read_text(encoding="utf-8")
        finally:
            self._release(descriptor)

    def update(self, mutate: Callable[[str | None], str]) -> None:
        descriptor = self._acquire()
        try:
            current = self._path.read_text(encoding="utf-8") if self._path.exists() else None
            payload = _sealed_text(mutate(current))
            self._replace(self._path, payload)
        finally:
            self._release(descriptor)

    def update_with_highwater(
        self, mutate: Callable[[str | None, str | None], tuple[str, str]]
    ) -> None:
        descriptor = self._acquire()
        try:
            current = self._path.read_text(encoding="utf-8") if self._path.exists() else None
            highwater = (
                self._highwater_path.read_text(encoding="utf-8")
                if self._highwater_path.exists()
                else None
            )
            payload, next_highwater = mutate(current, highwater)
            self._replace(self._path, _sealed_text(payload))
            self._replace(self._highwater_path, _sealed_text(next_highwater))
        finally:
            self._release(descriptor)

    def _replace(self, path: Path, payload: str) -> None:
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(payload, encoding="utf-8", newline="\n")
        os.replace(temporary, path)

    def _acquire(self) -> int:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        for _attempt in range(50):
            try:
                return os.open(self._lock_path, os.O_CREAT | os.O_EXCL | os.O_RDWR)
            except FileExistsError:
                time.sleep(0.01)
        raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")

    def _release(self, descriptor: int) -> None:
        os.close(descriptor)
        try:
            os.remove(self._lock_path)
        except OSError:
            return


def _sealed_text(payload: object) -> str:
    if type(payload) is not str or payload == "" or "\x00" in payload or len(payload) > 2048:
        raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")
    return payload


class ProtectedBudget:
    """Sealed New York counts. A clock change cannot restore allowance."""

    def __init__(self, store: BudgetStore, now: Callable[[], int], key: bytes) -> None:
        if type(key) is not bytes or len(key) < 32 or not callable(now):
            raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")
        self._store = store
        self._now = now
        self._key = key

    def __repr__(self) -> str:
        return "ProtectedBudget"

    def consume_token(self) -> None:
        self._consume("token_attempts", _MAX_TOKEN_ATTEMPTS)

    def consume_get(self) -> None:
        self._consume("read_gets", _MAX_READ_GETS)

    def _consume(self, field: str, limit: int) -> None:
        moment = self._now()
        key = self._key

        def mutate_pair(current: str | None, highwater: str | None) -> tuple[str, str]:
            if current is None:
                raise PilotRejected("GMAIL_PILOT_BUDGET_MISSING")
            state = _open_budget(current, key, moment)
            _reconcile_highwater(state, highwater, key)
            count = state[field]
            if type(count) is not int or count >= limit:
                raise PilotRejected("GMAIL_PILOT_BUDGET_EXHAUSTED")
            state[field] = count + 1
            state["recorded_at"] = moment
            sealed = _seal_budget(state, key)
            return sealed, _seal_budget(_highwater_from(state), key)

        updater = getattr(self._store, "update_with_highwater", None)
        if callable(updater):
            updater(mutate_pair)
            return

        def mutate(current: str | None) -> str:
            sealed, _highwater = mutate_pair(current, None)
            return sealed

        self._store.update(mutate)


def protected_budget_file(directory: Path) -> Path:
    """Return the one filename used inside an approved directory."""

    if not isinstance(directory, Path) or not directory.is_absolute():
        raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")
    if directory.name != READONLY_CAMPAIGN:
        raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")
    return directory / "budget.json"


def protected_highwater_file(directory: Path) -> Path:
    """Return the monotonic high-water sibling used inside an approved directory."""

    return protected_budget_file(directory).with_name("budget.highwater.json")


def readonly_opener() -> object:
    """Build an opener that ignores environment proxies and verifies TLS."""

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
        raise PilotRejected("GMAIL_PILOT_TRANSPORT_REJECTED")

    class _NoEnvironmentProxy(ProxyHandler):
        def __init__(self) -> None:
            super().__init__(proxies={})

    class _RefusePlain(HTTPHandler):
        def http_open(self, req: Request) -> HTTPResponse:
            raise PilotRejected("GMAIL_PILOT_ENDPOINT_REJECTED")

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
            raise PilotRejected("GMAIL_PILOT_REDIRECT_REJECTED")

    class _PinnedHttps(HTTPSHandler):
        def https_open(self, req: Request) -> HTTPResponse:
            full_url = req.full_url
            allowed = (
                "https://gmail.googleapis.com/",
                "https://oauth2.googleapis.com/",
                "https://accounts.google.com/",
            )
            if not full_url.startswith(allowed):
                raise PilotRejected("GMAIL_PILOT_ENDPOINT_REJECTED")
            return super().https_open(req)

    return build_opener(
        _NoEnvironmentProxy(),
        _RefusePlain(),
        _RefuseRedirect(),
        _PinnedHttps(context=context),
    )


def bounded_body(raw: object, *, limit: int = _MAX_RESPONSE_BYTES) -> bytes:
    if type(raw) is not bytes or type(limit) is not int or limit < 1:
        raise PilotRejected("GMAIL_PILOT_MALFORMED")
    if len(raw) > limit:
        raise PilotRejected("GMAIL_PILOT_RESPONSE_OVERSIZED")
    return raw


def retry_class(status: object) -> str:
    if type(status) is not int:
        return "NO_RETRY"
    if status in _RETRY_STATUSES:
        return "RETRYABLE_GET"
    if status in {401, 403}:
        return "DENIED"
    if status in _REDIRECT_STATUSES:
        return "REDIRECT_REJECTED"
    return "NO_RETRY"


def handoff_mime(raw: bytes, provider_id: str, store: object) -> AcquisitionAudit:
    """Project one parsed message. Non-fixture mail is not admitted."""

    from swingtrade.instruction_receipt import InMemoryReceiptStore, admit_instruction_receipt

    if type(raw) is not bytes or type(provider_id) is not str or provider_id == "":
        raise PilotRejected("GMAIL_PILOT_MALFORMED")
    if type(store) is not InMemoryReceiptStore:
        raise PilotRejected("GMAIL_PILOT_TRANSPORT_REJECTED")
    outcome = parse_email(raw, MessageIdentityRegistry())
    kind, _rfc = message_id_classification(raw)
    classification = _classification(outcome.disposition.value, kind)
    receipt_key = None
    replay_kind = None
    if classification == "ACCEPT":
        decision = admit_instruction_receipt(outcome, store)
        receipt_key = decision.receipt.receipt_key
        replay_kind = decision.kind.value
    digest = outcome.content_digest
    return AcquisitionAudit(
        campaign=READONLY_CAMPAIGN,
        provider_message_id=provider_id,
        content_digest=digest,
        classification=classification,
        reasons=tuple(outcome.reasons),
        receipt_key=receipt_key,
        replay_kind=replay_kind,
        correlation_id=_correlation(provider_id, digest),
        source_timestamp=outcome.provenance.source_timestamp,
    )


def exercise_mock_custody(secret: object, port: object) -> str:
    """Store and retrieve one synthetic secret. Native reads stay closed."""

    from swingtrade.gmail_credential.adapter import GmailCredentialAdapter
    from swingtrade.gmail_credential.identity import NATIVE_BACKEND_ENABLED
    from swingtrade.gmail_credential.mock_port import MockCredentialPort
    from swingtrade.gmail_credential.secret import SyntheticSecret

    if NATIVE_BACKEND_ENABLED is not False or standing_network_allowed(None) is not False:
        raise PilotRejected("GMAIL_OAUTH_LIVE_UNAUTHORIZED")
    if type(secret) is not SyntheticSecret or type(port) is not MockCredentialPort:
        raise PilotRejected("GMAIL_PILOT_CUSTODY_REJECTED")
    adapter = GmailCredentialAdapter(port)
    adapter.store(secret)
    view = adapter.retrieve()
    if not view.matches(secret) or port.live_allocation_count() != 0:
        raise PilotRejected("GMAIL_PILOT_CUSTODY_REJECTED")
    return "CUSTODY_SHAPE_PASS"


def native_credential_read(trusted: object = None, bindings: object = None) -> bytes:
    """Read the approved target only after the local grant authenticates."""

    from swingtrade.gmail_credential.identity import CANONICAL_TARGET, NATIVE_BACKEND_ENABLED

    if NATIVE_BACKEND_ENABLED is not False or type(trusted) is not TrustedRuntime:
        raise PilotRejected("GMAIL_OAUTH_LIVE_UNAUTHORIZED")
    if not standing_network_allowed(trusted):
        raise PilotRejected("GMAIL_OAUTH_LIVE_UNAUTHORIZED")
    if bindings is None:
        return _windows_cred_read(CANONICAL_TARGET)
    return read_native_credential(CANONICAL_TARGET, cast(_NativeBindings, bindings))


class _NativeBindings(Protocol):
    def cred_read(self, target: str, pointer: list[object]) -> bool: ...

    def copy_blob(self, pointer: list[object]) -> bytes: ...

    def cred_free(self, pointer: list[object]) -> None: ...


def read_native_credential(target: str, bindings: _NativeBindings) -> bytes:
    """Copy one credential blob and always release the native buffer."""

    from swingtrade.gmail_credential.identity import CANONICAL_TARGET

    if target != CANONICAL_TARGET:
        raise PilotRejected("GMAIL_PILOT_CUSTODY_REJECTED")
    pointer: list[object] = [None]
    copied: bytes | None = None
    failed = False
    try:
        if bindings.cred_read(target, pointer) is not True:
            failed = True
        else:
            blob = bindings.copy_blob(pointer)
            if type(blob) is not bytes or blob == b"" or len(blob) > 4096:
                failed = True
            elif any(byte < 33 or byte > 126 for byte in blob):
                failed = True
            else:
                copied = bytes(blob)
    except Exception:
        failed = True
    finally:
        try:
            bindings.cred_free(pointer)
        except Exception:
            failed = True
            copied = None
    if failed or copied is None:
        raise PilotRejected("GMAIL_PILOT_CUSTODY_REJECTED")
    return copied


def _raise_credential_read_failure(error: object) -> NoReturn:
    if error == _WINDOWS_ERROR_NOT_FOUND:
        raise PilotRejected("GMAIL_PILOT_CUSTODY_ABSENT")
    raise PilotRejected("GMAIL_PILOT_CUSTODY_REJECTED")


def _windows_cred_read(target: str) -> bytes:
    import ctypes
    import sys

    from swingtrade.gmail_credential.identity import CANONICAL_TARGET

    if target != CANONICAL_TARGET or sys.platform != "win32":
        raise PilotRejected("GMAIL_PILOT_CUSTODY_REJECTED")

    class _FileTime(ctypes.Structure):
        _fields_ = [("low", ctypes.c_uint32), ("high", ctypes.c_uint32)]

    class _Credential(ctypes.Structure):
        _fields_ = [
            ("flags", ctypes.c_uint32),
            ("type", ctypes.c_uint32),
            ("target_name", ctypes.c_wchar_p),
            ("comment", ctypes.c_wchar_p),
            ("last_written", _FileTime),
            ("blob_size", ctypes.c_uint32),
            ("blob", ctypes.POINTER(ctypes.c_ubyte)),
            ("persist", ctypes.c_uint32),
            ("attribute_count", ctypes.c_uint32),
            ("attributes", ctypes.c_void_p),
            ("target_alias", ctypes.c_wchar_p),
            ("user_name", ctypes.c_wchar_p),
        ]

    library = ctypes.WinDLL("advapi32", use_last_error=True)
    cred_read = library.CredReadW
    cred_read.argtypes = [
        ctypes.c_wchar_p,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.POINTER(_Credential)),
    ]
    cred_read.restype = ctypes.c_int
    cred_free = library.CredFree
    cred_free.argtypes = [ctypes.c_void_p]
    cred_free.restype = None
    holder = ctypes.POINTER(_Credential)()
    copied: bytes | None = None
    try:
        if cred_read(target, 1, 0, ctypes.byref(holder)) == 0 or not holder:
            _raise_credential_read_failure(ctypes.get_last_error())
        size = int(holder.contents.blob_size)
        if size < 1 or size > 4096 or not holder.contents.blob:
            raise PilotRejected("GMAIL_PILOT_CUSTODY_REJECTED")
        raw = ctypes.string_at(holder.contents.blob, size)
        if any(byte < 33 or byte > 126 for byte in raw):
            raise PilotRejected("GMAIL_PILOT_CUSTODY_REJECTED")
        copied = bytes(raw)
        return copied
    finally:
        if holder:
            cred_free(holder)


def inspect_local_refresh_custody(paths: RuntimePaths, now: int) -> str:
    """Return CRED_PRESENT or CRED_ABSENT. The secret is not copied or printed."""

    import sys

    _document, key = _authenticated_key(paths, now)
    try:
        if sys.platform != "win32":
            raise PilotRejected("GMAIL_OAUTH_LIVE_UNAUTHORIZED")
        trusted = TrustedRuntime(campaign=READONLY_CAMPAIGN, proof=_TRUSTED)
        if standing_network_allowed(trusted) is not True:
            raise PilotRejected("GMAIL_OAUTH_LIVE_UNAUTHORIZED")
        return _windows_cred_present()
    finally:
        _wipe(key)


def refresh_token_presence_from_port(port: object) -> str:
    """Read-only presence through an injected custody port. The secret is discarded."""

    reader = getattr(port, "read", None)
    if reader is None:
        raise PilotRejected("GMAIL_PILOT_CUSTODY_REJECTED")
    try:
        material = reader()
    except PilotRejected as rejected:
        if rejected.code == "GMAIL_PILOT_CUSTODY_ABSENT":
            return "CRED_ABSENT"
        raise
    present = type(material) is bytes and material != b"" and len(material) <= 4096
    if type(material) is bytes:
        buffer = bytearray(material)
        _wipe(buffer)
    if present:
        return "CRED_PRESENT"
    return "CRED_ABSENT"


def _windows_cred_present() -> str:
    import ctypes
    import sys

    from swingtrade.gmail_credential.identity import CANONICAL_TARGET

    if sys.platform != "win32":
        raise PilotRejected("GMAIL_OAUTH_LIVE_UNAUTHORIZED")

    class _FileTime(ctypes.Structure):
        _fields_ = [("low", ctypes.c_uint32), ("high", ctypes.c_uint32)]

    class _Credential(ctypes.Structure):
        _fields_ = [
            ("flags", ctypes.c_uint32),
            ("type", ctypes.c_uint32),
            ("target_name", ctypes.c_wchar_p),
            ("comment", ctypes.c_wchar_p),
            ("last_written", _FileTime),
            ("blob_size", ctypes.c_uint32),
            ("blob", ctypes.POINTER(ctypes.c_ubyte)),
            ("persist", ctypes.c_uint32),
            ("attribute_count", ctypes.c_uint32),
            ("attributes", ctypes.c_void_p),
            ("target_alias", ctypes.c_wchar_p),
            ("user_name", ctypes.c_wchar_p),
        ]

    library = ctypes.WinDLL("advapi32", use_last_error=True)
    cred_read = library.CredReadW
    cred_read.argtypes = [
        ctypes.c_wchar_p,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.POINTER(_Credential)),
    ]
    cred_read.restype = ctypes.c_int
    cred_free = library.CredFree
    cred_free.argtypes = [ctypes.c_void_p]
    cred_free.restype = None
    holder = ctypes.POINTER(_Credential)()
    try:
        if cred_read(CANONICAL_TARGET, 1, 0, ctypes.byref(holder)) == 0 or not holder:
            error = ctypes.get_last_error()
            if error == _WINDOWS_ERROR_NOT_FOUND:
                return "CRED_ABSENT"
            raise PilotRejected("GMAIL_PILOT_CUSTODY_REJECTED")
        size = int(holder.contents.blob_size)
        if size < 1 or size > 4096 or not holder.contents.blob:
            raise PilotRejected("GMAIL_PILOT_CUSTODY_REJECTED")
        return "CRED_PRESENT"
    finally:
        if holder:
            cred_free(holder)


def _windows_cred_write(target: str, secret: str) -> None:
    import ctypes
    import sys

    from swingtrade.gmail_credential.identity import CANONICAL_TARGET, CRED_PERSIST_LOCAL_MACHINE

    if target != CANONICAL_TARGET or sys.platform != "win32":
        raise PilotRejected("GMAIL_PILOT_CUSTODY_REJECTED")
    if type(secret) is not str or secret == "" or len(secret) > 512:
        raise PilotRejected("GMAIL_PILOT_CUSTODY_REJECTED")
    if any(ord(char) < 33 or ord(char) > 126 for char in secret):
        raise PilotRejected("GMAIL_PILOT_CUSTODY_REJECTED")

    class _FileTime(ctypes.Structure):
        _fields_ = [("low", ctypes.c_uint32), ("high", ctypes.c_uint32)]

    class _Credential(ctypes.Structure):
        _fields_ = [
            ("flags", ctypes.c_uint32),
            ("type", ctypes.c_uint32),
            ("target_name", ctypes.c_wchar_p),
            ("comment", ctypes.c_wchar_p),
            ("last_written", _FileTime),
            ("blob_size", ctypes.c_uint32),
            ("blob", ctypes.POINTER(ctypes.c_ubyte)),
            ("persist", ctypes.c_uint32),
            ("attribute_count", ctypes.c_uint32),
            ("attributes", ctypes.c_void_p),
            ("target_alias", ctypes.c_wchar_p),
            ("user_name", ctypes.c_wchar_p),
        ]

    raw = secret.encode("ascii")
    buffer = ctypes.create_string_buffer(raw)
    credential = _Credential()
    credential.type = 1
    credential.target_name = target
    credential.blob_size = len(raw)
    credential.blob = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte))
    credential.persist = CRED_PERSIST_LOCAL_MACHINE
    library = ctypes.WinDLL("advapi32")
    cred_write = library.CredWriteW
    cred_write.argtypes = [ctypes.POINTER(_Credential), ctypes.c_uint32]
    cred_write.restype = ctypes.c_int
    if cred_write(ctypes.byref(credential), 0) == 0:
        raise PilotRejected("GMAIL_PILOT_CUSTODY_REJECTED")


def _grant_bytes(document: object) -> bytes:
    if type(document) is not dict or set(document) != _GRANT_KEYS:
        raise PilotRejected("GMAIL_PILOT_GRANT_REJECTED")
    ordered = {key: document[key] for key in sorted(_GRANT_KEYS)}
    return json.dumps(ordered, separators=(",", ":")).encode("utf-8")


def _require_grant_identity(document: dict[str, object]) -> None:
    from swingtrade.gmail_credential.identity import CANONICAL_TARGET

    if (
        document.get("decision") != STANDING_DECISION
        or document.get("scope") != READONLY_SCOPE
        or document.get("capability") != "readonly"
        or document.get("campaign") != READONLY_CAMPAIGN
        or document.get("budget_id") != READONLY_CAMPAIGN
        or document.get("runtime") != "win32"
        or document.get("revoked") is not False
        or document.get("custody_target") != CANONICAL_TARGET
        or document.get("endpoints") != _GRANT_ENDPOINTS
        or document.get("methods") != _GRANT_METHODS
        or type(document.get("selector")) is not str
        or _SELECTOR.fullmatch(str(document.get("selector"))) is None
    ):
        raise PilotRejected("GMAIL_PILOT_GRANT_REJECTED")
    digest = document.get("mailbox_hash")
    if (
        type(digest) is not str
        or len(digest) != 64
        or any(character not in "0123456789abcdef" for character in digest)
    ):
        raise PilotRejected("GMAIL_PILOT_GRANT_REJECTED")


def _require_grant_fields(document: dict[str, object], now: int) -> None:
    _require_grant_identity(document)
    starts = document.get("not_before")
    ends = document.get("expires_at")
    if type(starts) is not int or type(ends) is not int or starts > now or now >= ends:
        raise PilotRejected("GMAIL_PILOT_GRANT_REJECTED")


def _protected_state(now: int, tokens: int, gets: int) -> dict[str, object]:
    return {
        "version": 1,
        "zone": _BUDGET_ZONE,
        "day": _ny_day(now),
        "recorded_at": now,
        "token_attempts": tokens,
        "read_gets": gets,
        "budget_id": READONLY_CAMPAIGN,
    }


def _seal_budget(state: Mapping[str, object], key: bytes) -> str:
    names = frozenset(state)
    if names not in _PROTECTED_KEY_SETS:
        raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")
    ordered = {name: state[name] for name in sorted(names)}
    raw = json.dumps(ordered, separators=(",", ":")).encode("utf-8")
    sealed = dict(ordered)
    sealed["seal"] = hmac.new(key, raw, hashlib.sha256).hexdigest()
    return json.dumps(sealed, separators=(",", ":"), sort_keys=True)


def _open_budget(current: str, key: bytes, now: object) -> dict[str, object]:
    body = _authenticate_sealed_counts(current, key)
    if type(now) is not int:
        raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")
    recorded = body["recorded_at"]
    day = body["day"]
    tokens = body["token_attempts"]
    gets = body["read_gets"]
    if now < recorded or _ny_day(recorded) != day:
        raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")
    if "prior_day" in body:
        prior_day = body["prior_day"]
        prior_recorded = body["prior_recorded_at"]
        prior_tokens = body["prior_token_attempts"]
        prior_gets = body["prior_read_gets"]
        if (
            type(prior_day) is not str
            or type(prior_recorded) is not int
            or type(prior_tokens) is not int
            or type(prior_gets) is not int
            or prior_day >= day
            or prior_tokens < 0
            or prior_gets < 0
            or prior_tokens > _MAX_TOKEN_ATTEMPTS
            or prior_gets > _MAX_READ_GETS
            or prior_recorded > recorded
        ):
            raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")
    today = _ny_day(now)
    if today == day:
        return body
    if today < day:
        raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")
    return {
        "budget_id": body["budget_id"],
        "day": today,
        "read_gets": 0,
        "recorded_at": recorded,
        "token_attempts": 0,
        "version": 1,
        "zone": body["zone"],
        "prior_day": day,
        "prior_read_gets": gets,
        "prior_recorded_at": recorded,
        "prior_token_attempts": tokens,
    }


def _authenticate_sealed_counts(current: str, key: bytes) -> dict[str, object]:
    try:
        parsed = json.loads(current)
    except json.JSONDecodeError:
        raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID") from None
    if type(parsed) is not dict or "seal" not in parsed:
        raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")
    seal = parsed.get("seal")
    names = frozenset(parsed) - {"seal"}
    if names not in _PROTECTED_KEY_SETS:
        raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")
    body = {name: parsed[name] for name in sorted(names)}
    raw = json.dumps(body, separators=(",", ":")).encode("utf-8")
    expected = hmac.new(key, raw, hashlib.sha256).hexdigest()
    if type(seal) is not str or not hmac.compare_digest(expected, seal):
        raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")
    recorded = body["recorded_at"]
    day = body["day"]
    tokens = body["token_attempts"]
    gets = body["read_gets"]
    if (
        body.get("budget_id") != READONLY_CAMPAIGN
        or body.get("zone") != _BUDGET_ZONE
        or body.get("version") != 1
        or type(recorded) is not int
        or type(day) is not str
        or type(tokens) is not int
        or type(gets) is not int
        or tokens < 0
        or gets < 0
        or tokens > _MAX_TOKEN_ATTEMPTS
        or gets > _MAX_READ_GETS
    ):
        raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")
    return body


def _highwater_from(state: Mapping[str, object]) -> dict[str, object]:
    return {
        "budget_id": state["budget_id"],
        "day": state["day"],
        "read_gets": state["read_gets"],
        "recorded_at": state["recorded_at"],
        "token_attempts": state["token_attempts"],
        "version": 1,
        "zone": state["zone"],
    }


def _reconcile_highwater(state: dict[str, object], highwater: str | None, key: bytes) -> None:
    if highwater is None:
        return
    recorded = _authenticate_sealed_counts(highwater, key)
    if "prior_day" in recorded:
        raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")
    if recorded["budget_id"] != state["budget_id"] or recorded["zone"] != state["zone"]:
        raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")
    high_day = recorded["day"]
    today = state["day"]
    if type(high_day) is not str or type(today) is not str:
        raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")
    if high_day > today:
        raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")
    if high_day != today:
        return
    if (
        recorded["token_attempts"] > state["token_attempts"]
        or recorded["read_gets"] > state["read_gets"]
    ):
        raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")


def _correlation(provider_id: str, digest: str) -> str:
    material = f"{READONLY_CAMPAIGN}:{provider_id}:{digest}".encode()
    return hashlib.sha256(material).hexdigest()
