"""Attended Windows-local Gmail profile command.

Offline tests exercise injected boundaries and never call
``run_local_windows_profile_proof``. ``GMAIL_OAUTH_PROFILE_SHAPE_PASS`` is an
in-process shape result. The real-connectivity token is printed only by the
Windows command after that shape result.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable, Mapping
from typing import Protocol

from swingtrade.group4_email.gmail_readonly_pilot import (
    DailyBudget,
    PilotEvidence,
    PilotTransport,
    RuntimeInspection,
    run_readonly_connection,
)
from swingtrade.group4_email.local_oauth_probe import (
    AuthorizationRequest,
    DesktopClientConfig,
    LocalOAuthProbeEvidence,
    LocalOAuthProbeRejected,
    ProbeBrowser,
    ProbeClock,
    ProbeHttp,
    build_scoped_authorization_request,
    loopback_redirect,
    new_oauth_state,
    new_pkce_verifier,
    oauth_capability_scope,
    orchestrate_profile_probe,
    pkce_s256_challenge,
    validate_desktop_client,
)

_METADATA_SCOPE = "https://www.googleapis.com/auth/gmail.metadata"
_AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
_LEGACY_AUTH_DECLARATION = "https://accounts.google.com/o/oauth2/auth"
_LOCALHOST_DECLARATIONS = frozenset({"http://localhost", "http://localhost/"})
_TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
_PROFILE_ENDPOINT = "https://gmail.googleapis.com/gmail/v1/users/me/profile"
_MAX_CALLBACK_WAIT = 120
_HTTP_TIMEOUT = 30
_MAX_CLIENT_BYTES = 8192
_SHAPE_PASS = "GMAIL_OAUTH_PROFILE_SHAPE_PASS"
_REAL_PASS = "GMAIL_GATE_C_REAL_CONNECTIVITY_PASS"
_REAL_BLOCKED = "GMAIL_GATE_C_REAL_CONNECTIVITY_BLOCKED"
_POLL_PASS = "GMAIL_READONLY_POLL_COMPLETE"
_RECOVERY_PASS = "GMAIL_READONLY_RESEARCH_RECOVERY_COMPLETE"
_RECOVERY_SPENT = "research-recovery.spent"
_RECOVERY_MARK = b"OPERATOR_LANE3_EXISTING_MAIL_RESEARCH_BACKFILL_20261214_AUTHORIZED"
_CORRECTION_PASS = "GMAIL_READONLY_MRNA_CORRECTION_COMPLETE"
_CORRECTION_SPENT = "mrna-correction-20261214.spent"
_CORRECTION_MARK = b"OPERATOR_LANE3_MRNA_CORRECTION_20261214_ONE_SHOT_AUTHORIZED"
_RECOVERY_LIMIT = 10
_POLL_INTERVAL_HOURS = 4
_POLL_PYTHON = r"C:\Users\AlphaDrip\AppData\Local\Programs\Python\Python313\python.exe"
_POLL_TASK = "swing-trading-lane3-gmail-poll"
_CUSTODY_KEYS = frozenset({"access_token", "refresh_token", "id_token", "private_key", "token"})
_OFFLINE_KEYS = frozenset({"access_type", "prompt"})


class ClosingListener(Protocol):
    """Loopback boundary that can be closed after the probe."""

    def bind(self) -> int:
        """Bind one loopback listener and return its port."""

    def wait(self, timeout_seconds: int) -> tuple[tuple[str, str], ...] | None:
        """Return one callback or None when the wait expires."""

    def close(self) -> None:
        """Release the listener."""


class _ClockSource(Protocol):
    def __call__(self) -> float:
        """Return a monotonic timestamp."""


class _BrowserModule(Protocol):
    def open(self, url: str) -> bool:
        """Open one local system browser."""


class _Exchange(Protocol):
    def __call__(
        self,
        method: str,
        endpoint: str,
        body: bytes,
        timeout_seconds: int,
        access_token: str | None,
    ) -> tuple[int, dict[str, object]]:
        """Perform one bounded HTTP exchange."""


class _Connection(Protocol):
    def recv(self, bufsize: int) -> bytes:
        """Read one chunk."""

    def sendall(self, data: bytes) -> None:
        """Write one response."""

    def close(self) -> None:
        """Close the accepted connection."""


class _BoundSocket(Protocol):
    def bind(self, address: tuple[str, int]) -> None:
        """Bind the socket."""

    def listen(self, backlog: int) -> None:
        """Accept one queued connection."""

    def getsockname(self) -> tuple[str, int]:
        """Return the bound address."""

    def settimeout(self, value: float | None) -> None:
        """Set the accept timeout."""

    def accept(self) -> tuple[_Connection, tuple[object, ...]]:
        """Accept one connection."""

    def close(self) -> None:
        """Close the listener."""


def desktop_client_from_document(
    document: object, *, capability: str = "metadata"
) -> DesktopClientConfig:
    """Build a Desktop config for one explicit capability.

    The default remains metadata. A metadata declaration is not upgraded.
    """

    expected = oauth_capability_scope(capability)
    if type(document) is not dict or set(document) != {"installed"}:
        raise LocalOAuthProbeRejected("GMAIL_OAUTH_TOKEN_PRE_EXCHANGE_REJECTED")
    installed = document["installed"]
    if type(installed) is not dict:
        raise LocalOAuthProbeRejected("GMAIL_OAUTH_TOKEN_PRE_EXCHANGE_REJECTED")
    if "network_permitted" in installed:
        raise LocalOAuthProbeRejected("GMAIL_OAUTH_LIVE_UNAUTHORIZED")
    if _CUSTODY_KEYS.intersection(installed):
        raise LocalOAuthProbeRejected("GMAIL_OAUTH_TOKEN_PRE_EXCHANGE_REJECTED")
    if _OFFLINE_KEYS.intersection(installed):
        raise LocalOAuthProbeRejected("GMAIL_OAUTH_SCOPE_REJECTED")
    if "client_secret" in installed and type(installed.get("client_secret")) is not str:
        raise LocalOAuthProbeRejected("GMAIL_OAUTH_TOKEN_PRE_EXCHANGE_REJECTED")
    if "scopes" in installed and not _declared_scope(installed.get("scopes"), expected):
        raise LocalOAuthProbeRejected("GMAIL_OAUTH_SCOPE_REJECTED")
    _reject_redirects(installed.get("redirect_uris"))
    _reject_auth_declaration(installed)
    _reject_declared_endpoint(installed, "token_uri", _TOKEN_ENDPOINT)
    client_id = installed.get("client_id")
    if type(client_id) is not str or client_id == "":
        raise LocalOAuthProbeRejected("GMAIL_OAUTH_TOKEN_PRE_EXCHANGE_REJECTED")
    client = DesktopClientConfig(
        client_type="installed",
        redirect_host="127.0.0.1",
        redirect_path="/",
        scopes=(expected,),
        network_permitted=False,
        client_id=client_id if type(client_id) is str else "",
    )
    validate_desktop_client(client, capability=capability)
    return client


def desktop_client_from_json_text(
    text: str, *, capability: str = "metadata"
) -> DesktopClientConfig:
    """Parse one in-memory Desktop client document."""

    if type(text) is not str or text.strip() == "" or len(text) > _MAX_CLIENT_BYTES:
        raise LocalOAuthProbeRejected("GMAIL_OAUTH_TOKEN_PRE_EXCHANGE_REJECTED")
    try:
        document = json.loads(text)
    except json.JSONDecodeError:
        raise LocalOAuthProbeRejected("GMAIL_OAUTH_TOKEN_PRE_EXCHANGE_REJECTED") from None
    return desktop_client_from_document(document, capability=capability)


def run_offline_readonly_acquisition(
    document: object,
    transport: PilotTransport,
    *,
    redirect_uri: str,
    state: str,
    code_verifier: str,
    selectors: tuple[str, ...],
    budget: DailyBudget,
    expected_mailbox: str,
    callback: tuple[tuple[str, str], ...] | None = None,
    refresh_token: str | None = None,
    limit: int = 10,
) -> PilotEvidence:
    """Run the readonly path with an injected transport and an in-memory client.

    The Windows command remains the metadata profile proof and does not call
    this function. No socket, browser, or credential file is opened here.
    """

    client = desktop_client_from_document(document, capability="readonly")
    return run_readonly_connection(
        transport,
        capability="readonly",
        client_id=client.client_id,
        redirect_uri=redirect_uri,
        state=state,
        code_verifier=code_verifier,
        selectors=selectors,
        budget=budget,
        expected_mailbox=expected_mailbox,
        callback=callback,
        refresh_token=refresh_token,
        limit=limit,
    )


class ReadonlyRuntimeRejected(Exception):
    """Sanitized readonly-runtime failure. The message is the stable code."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def run_local_windows_readonly_runtime() -> str:
    """Attended Windows readonly command. It takes no path, key, or mailbox.

    Canonical authorization is checked before any credential read or provider call.
    """

    return _run_local_windows_readonly(attended=True)


def run_local_windows_readonly_poll() -> str:
    """Scheduled Windows readonly poll. It never opens a browser."""

    return _run_local_windows_readonly(attended=False)


def inspect_local_research_records() -> str:
    """Read HMAC-sealed local research records. This does not call a provider."""

    import time

    from swingtrade.group4_email.gmail_readonly_pilot import (
        PilotRejected,
        _authenticated_key,
        production_runtime_paths,
    )
    from swingtrade.group4_email.research_delivery import (
        ResearchCandidateStore,
        ResearchDeliveryRejected,
        protect_user_file,
    )

    if sys.platform != "win32":
        raise LocalOAuthProbeRejected("GMAIL_OAUTH_LIVE_UNAUTHORIZED")
    paths = production_runtime_paths()
    try:
        _document, key = _authenticated_key(paths, int(time.time()))
    except PilotRejected as rejected:
        raise ReadonlyRuntimeRejected(str(rejected)) from None
    try:
        store = ResearchCandidateStore(
            paths.budget_dir,
            bytes(key),
            now=lambda: int(time.time()),
            protect=protect_user_file,
        )
        return store.inspect()
    except (PilotRejected, ResearchDeliveryRejected) as rejected:
        raise ReadonlyRuntimeRejected(str(rejected)) from None
    finally:
        for index in range(len(key)):
            key[index] = 0


def run_local_windows_research_recovery() -> str:
    """One-time bounded newest-page reread. It never opens a browser."""

    if sys.platform != "win32":
        raise LocalOAuthProbeRejected("GMAIL_OAUTH_LIVE_UNAUTHORIZED")
    import time

    from swingtrade.group4_email.gmail_readonly_pilot import (
        PilotRejected,
        canonical_standing_access_effective,
        production_runtime_paths,
        write_local_health,
    )

    paths = production_runtime_paths()
    if not canonical_standing_access_effective():
        write_local_health(
            paths.grant_file.parent,
            {
                "code": "GMAIL_PROVIDER_AUTHORIZATION_NOT_YET_EFFECTIVE",
                "message_count": 0,
                "skipped": 0,
                "economic_dispatch": False,
                "order_intent": "NONE",
            },
        )
        raise ReadonlyRuntimeRejected("GMAIL_PROVIDER_AUTHORIZATION_NOT_YET_EFFECTIVE")
    try:
        result = execute_targeted_research_recovery(paths, now=int(time.time()))
    except PilotRejected as rejected:
        if rejected.code == "GMAIL_OAUTH_LIVE_UNAUTHORIZED":
            raise LocalOAuthProbeRejected(rejected.code) from None
        raise ReadonlyRuntimeRejected(rejected.code) from None
    return format_runtime_inspection(result)


def execute_targeted_research_recovery(
    paths: object,
    *,
    now: int,
    transport: PilotTransport | None = None,
    custody_factory: Callable[[], object] | None = None,
) -> RuntimeInspection:
    """Reread at most ten newest labeled messages without mutating cursor history.

    Completed provider identities are unioned, never removed. The stored list
    resume token is preserved. This is not a bulk checkpoint replay.
    """

    import hmac
    import sys as runtime_sys
    from typing import cast

    from swingtrade.group4_email.gmail_readonly_pilot import (
        _MAX_READ_GETS,
        _MAX_TOKEN_ATTEMPTS,
        _POLL_MINIMUM_GETS,
        _RUNTIME_LOCK,
        _TRUSTED,
        READONLY_CAMPAIGN,
        BoundOpenerTransport,
        PersistentCheckpoint,
        PilotRejected,
        ProtectedBudget,
        RuntimeLock,
        SealedFileStore,
        TrustedRuntime,
        _authenticated_key,
        _checkpoint_complete,
        _custody_bytes,
        _custody_port,
        _desktop_client_material,
        _HttpOpener,
        _inspection,
        _match_grant_to_anchor,
        _open_budget,
        _release_port,
        _require_live_anchor,
        _wipe,
        loopback_redirect,
        new_oauth_state,
        new_pkce_verifier,
        production_runtime_paths,
        readonly_opener,
        run_readonly_connection,
        standing_network_allowed,
        verify_mailbox_commitment,
        write_local_health,
    )
    from swingtrade.group4_email.research_delivery import (
        ResearchCandidateStore,
        ResearchDeliveryRejected,
        protect_user_file,
    )
    anchor: dict[str, object] | None = None
    if transport is None:
        anchor = _require_live_anchor(now)
    document, key = _authenticated_key(paths, now)  # type: ignore[arg-type]
    lock = RuntimeLock(paths.grant_file.parent / _RUNTIME_LOCK)  # type: ignore[attr-defined]
    lock.acquire()
    try:
        if anchor is not None:
            _match_grant_to_anchor(document, anchor)
        spent = paths.budget_dir / _RECOVERY_SPENT  # type: ignore[attr-defined]
        expected = hmac.new(bytes(key), _RECOVERY_MARK, "sha256").hexdigest()
        if spent.is_file():
            try:
                stored = spent.read_text(encoding="utf-8").strip()
            except OSError:
                raise PilotRejected("GMAIL_PILOT_MALFORMED") from None
            if not hmac.compare_digest(stored, expected):
                raise PilotRejected("GMAIL_PILOT_MALFORMED")
            raise PilotRejected("GMAIL_RESEARCH_RECOVERY_SPENT")
        client_id, desktop_secret = _desktop_client_material(
            paths.client_file,  # type: ignore[attr-defined]
            required=transport is None,
        )
        if transport is None:
            if paths != production_runtime_paths() or runtime_sys.platform != "win32":
                raise PilotRejected("GMAIL_OAUTH_LIVE_UNAUTHORIZED")
            active: PilotTransport = BoundOpenerTransport(cast(_HttpOpener, readonly_opener()))
            mode = "live"
        else:
            active = transport
            mode = "injected"
        store = SealedFileStore(paths.budget_dir)  # type: ignore[attr-defined]
        current = store.read()
        if current is None:
            raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")
        opened = _open_budget(current, bytes(key), now)
        gets = opened.get("read_gets")
        tokens = opened.get("token_attempts")
        if type(gets) is not int or type(tokens) is not int:
            raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")
        if gets > _MAX_READ_GETS - _POLL_MINIMUM_GETS or tokens >= _MAX_TOKEN_ATTEMPTS:
            raise PilotRejected("GMAIL_PILOT_BUDGET_INSUFFICIENT")
        trusted = TrustedRuntime(campaign=READONLY_CAMPAIGN, proof=_TRUSTED)
        if not standing_network_allowed(trusted):
            raise PilotRejected("GMAIL_OAUTH_LIVE_UNAUTHORIZED")
        port = _custody_port(paths, trusted, custody_factory, mode)  # type: ignore[arg-type]
        pepper = bytes(key)
        commitment = str(document["mailbox_hash"])
        checkpoint = PersistentCheckpoint(paths.budget_dir, pepper)  # type: ignore[attr-defined]
        prior, prior_resume = checkpoint.load_state()
        completed = set(prior)
        research_store = ResearchCandidateStore(
            paths.budget_dir,  # type: ignore[attr-defined]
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

        def _research(message: object) -> None:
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
            material.extend(_custody_bytes(port))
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
                limit=_RECOVERY_LIMIT,
                seen_provider_ids=set(),
                on_completed=_remember,
                on_research=_research,
                list_resume_token=None,
            )
        finally:
            _wipe(material)
            _release_port(port)
        opened = _open_budget(store.read() or "", bytes(key), now)
        inspected = _inspection(evidence, opened, mode)
        for message in evidence.messages:
            if _checkpoint_complete(message):
                completed.add(message.provider_message_id)
        checkpoint.save(
            completed,
            status=inspected.code,
            skipped=inspected.skipped_count,
            processed=inspected.message_count,
            resume_token=prior_resume,
        )
        try:
            spent.write_text(expected, encoding="utf-8")
            protect_user_file(spent)
        except (OSError, ResearchDeliveryRejected):
            raise PilotRejected("GMAIL_PILOT_MALFORMED") from None
        write_local_health(
            paths.grant_file.parent,  # type: ignore[attr-defined]
            {
                "code": inspected.code,
                "message_count": inspected.message_count,
                "skipped": inspected.skipped_count,
                "token_attempts": inspected.token_attempts,
                "read_gets": inspected.read_gets,
                "economic_dispatch": False,
                "order_intent": "NONE",
            },
        )
        return inspected
    except PilotRejected as rejected:
        write_local_health(
            paths.grant_file.parent,  # type: ignore[attr-defined]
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


def run_local_windows_mrna_correction() -> str:
    """One-time keyed MRNA research correction. It never opens a browser."""

    if sys.platform != "win32":
        raise LocalOAuthProbeRejected("GMAIL_OAUTH_LIVE_UNAUTHORIZED")
    import time

    from swingtrade.group4_email.gmail_readonly_pilot import (
        PilotRejected,
        canonical_standing_access_effective,
        production_runtime_paths,
        write_local_health,
    )

    paths = production_runtime_paths()
    if not canonical_standing_access_effective():
        write_local_health(
            paths.grant_file.parent,
            {
                "code": "GMAIL_PROVIDER_AUTHORIZATION_NOT_YET_EFFECTIVE",
                "message_count": 0,
                "skipped": 0,
                "economic_dispatch": False,
                "order_intent": "NONE",
            },
        )
        raise ReadonlyRuntimeRejected("GMAIL_PROVIDER_AUTHORIZATION_NOT_YET_EFFECTIVE")
    try:
        result = execute_mrna_research_correction(paths, now=int(time.time()))
    except PilotRejected as rejected:
        if rejected.code == "GMAIL_OAUTH_LIVE_UNAUTHORIZED":
            raise LocalOAuthProbeRejected(rejected.code) from None
        raise ReadonlyRuntimeRejected(rejected.code) from None
    return format_runtime_inspection(result)


def execute_mrna_research_correction(
    paths: object,
    *,
    now: int,
    transport: PilotTransport | None = None,
    custody_factory: Callable[[], object] | None = None,
) -> RuntimeInspection:
    """Reread at most ten newest labeled messages and supersede one keyed row.

    The spent recover-research marker is not read or rewritten. Completed
    provider identities and the stored resume token are left unchanged.
    """

    import hmac
    import sys as runtime_sys
    from typing import cast

    from swingtrade.group4_email.gmail_readonly_pilot import (
        _MAX_READ_GETS,
        _MAX_TOKEN_ATTEMPTS,
        _POLL_MINIMUM_GETS,
        _RUNTIME_LOCK,
        _TRUSTED,
        READONLY_CAMPAIGN,
        BoundOpenerTransport,
        PersistentCheckpoint,
        PilotRejected,
        ProtectedBudget,
        RuntimeLock,
        SealedFileStore,
        TrustedRuntime,
        _authenticated_key,
        _custody_bytes,
        _custody_port,
        _desktop_client_material,
        _HttpOpener,
        _inspection,
        _match_grant_to_anchor,
        _open_budget,
        _release_port,
        _require_live_anchor,
        _wipe,
        loopback_redirect,
        new_oauth_state,
        new_pkce_verifier,
        production_runtime_paths,
        readonly_opener,
        run_readonly_connection,
        standing_network_allowed,
        verify_mailbox_commitment,
        write_local_health,
    )
    from swingtrade.group4_email.research_delivery import (
        ResearchCandidateStore,
        ResearchDeliveryRejected,
        candidate_from_acquired,
        protect_user_file,
    )

    anchor: dict[str, object] | None = None
    if transport is None:
        anchor = _require_live_anchor(now)
    document, key = _authenticated_key(paths, now)  # type: ignore[arg-type]
    lock = RuntimeLock(paths.grant_file.parent / _RUNTIME_LOCK)  # type: ignore[attr-defined]
    lock.acquire()
    try:
        if anchor is not None:
            _match_grant_to_anchor(document, anchor)
        spent = paths.budget_dir / _CORRECTION_SPENT  # type: ignore[attr-defined]
        expected = hmac.new(bytes(key), _CORRECTION_MARK, "sha256").hexdigest()
        if spent.is_file():
            try:
                stored = spent.read_text(encoding="utf-8").strip()
            except OSError:
                raise PilotRejected("GMAIL_PILOT_MALFORMED") from None
            if not hmac.compare_digest(stored, expected):
                raise PilotRejected("GMAIL_PILOT_MALFORMED")
            raise PilotRejected("GMAIL_MRNA_CORRECTION_SPENT")
        client_id, desktop_secret = _desktop_client_material(
            paths.client_file,  # type: ignore[attr-defined]
            required=transport is None,
        )
        if transport is None:
            if paths != production_runtime_paths() or runtime_sys.platform != "win32":
                raise PilotRejected("GMAIL_OAUTH_LIVE_UNAUTHORIZED")
            active: PilotTransport = BoundOpenerTransport(cast(_HttpOpener, readonly_opener()))
            mode = "live"
        else:
            active = transport
            mode = "injected"
        store = SealedFileStore(paths.budget_dir)  # type: ignore[attr-defined]
        current = store.read()
        if current is None:
            raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")
        opened = _open_budget(current, bytes(key), now)
        gets = opened.get("read_gets")
        tokens = opened.get("token_attempts")
        if type(gets) is not int or type(tokens) is not int:
            raise PilotRejected("GMAIL_PILOT_BUDGET_INVALID")
        if gets > _MAX_READ_GETS - _POLL_MINIMUM_GETS or tokens >= _MAX_TOKEN_ATTEMPTS:
            raise PilotRejected("GMAIL_PILOT_BUDGET_INSUFFICIENT")
        trusted = TrustedRuntime(campaign=READONLY_CAMPAIGN, proof=_TRUSTED)
        if not standing_network_allowed(trusted):
            raise PilotRejected("GMAIL_OAUTH_LIVE_UNAUTHORIZED")
        port = _custody_port(paths, trusted, custody_factory, mode)  # type: ignore[arg-type]
        pepper = bytes(key)
        commitment = str(document["mailbox_hash"])
        checkpoint = PersistentCheckpoint(paths.budget_dir, pepper)  # type: ignore[attr-defined]
        prior, prior_resume = checkpoint.load_state()
        research_store = ResearchCandidateStore(
            paths.budget_dir,  # type: ignore[attr-defined]
            bytes(key),
            now=lambda: now,
            protect=protect_user_file,
        )
        try:
            research_store.maintain()
        except ResearchDeliveryRejected as rejected:
            raise PilotRejected(rejected.code) from None
        acquired: list[object] = []

        def _bound(address: str) -> bool:
            return verify_mailbox_commitment(address, commitment, pepper)

        def _research(message: object) -> None:
            acquired.append(message)

        budget = ProtectedBudget(store, lambda: now, bytes(key))
        material = bytearray()
        try:
            material.extend(_custody_bytes(port))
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
                limit=_RECOVERY_LIMIT,
                seen_provider_ids=set(),
                on_completed=None,
                on_research=_research,
                list_resume_token=None,
            )
        finally:
            _wipe(material)
            _release_port(port)
        after_ids, after_resume = checkpoint.load_state()
        if after_ids != prior or after_resume != prior_resume:
            raise PilotRejected("GMAIL_PILOT_MALFORMED")
        try:
            spent.write_text(expected, encoding="utf-8")
            protect_user_file(spent)
        except (OSError, ResearchDeliveryRejected):
            raise PilotRejected("GMAIL_PILOT_MALFORMED") from None
        eligible: list[object] = []
        for message in acquired:
            digest = getattr(message, "content_digest", "")
            if bool(getattr(message, "duplicate", False)):
                continue
            try:
                matches = research_store.records_matching_digest(digest)
            except ResearchDeliveryRejected as rejected:
                raise PilotRejected(rejected.code) from None
            if len(matches) != 1:
                continue
            candidate = candidate_from_acquired(message)
            if not _mrna_preview_class(candidate):
                continue
            eligible.append(message)
        if len(eligible) != 1:
            opened = _open_budget(store.read() or "", bytes(key), now)
            inspected = _inspection(evidence, opened, mode)
            write_local_health(
                paths.grant_file.parent,  # type: ignore[attr-defined]
                {
                    "code": "GMAIL_MRNA_CORRECTION_TARGET_ABSENT",
                    "message_count": inspected.message_count,
                    "skipped": inspected.skipped_count,
                    "token_attempts": inspected.token_attempts,
                    "read_gets": inspected.read_gets,
                    "economic_dispatch": False,
                    "order_intent": "NONE",
                },
            )
            raise PilotRejected("GMAIL_MRNA_CORRECTION_TARGET_ABSENT")
        try:
            research_store.supersede_matched(eligible[0])
        except ResearchDeliveryRejected as rejected:
            raise PilotRejected(rejected.code) from None
        opened = _open_budget(store.read() or "", bytes(key), now)
        inspected = _inspection(evidence, opened, mode)
        write_local_health(
            paths.grant_file.parent,  # type: ignore[attr-defined]
            {
                "code": inspected.code,
                "message_count": inspected.message_count,
                "skipped": inspected.skipped_count,
                "token_attempts": inspected.token_attempts,
                "read_gets": inspected.read_gets,
                "economic_dispatch": False,
                "order_intent": "NONE",
            },
        )
        return inspected
    except PilotRejected as rejected:
        if rejected.code != "GMAIL_MRNA_CORRECTION_TARGET_ABSENT":
            write_local_health(
                paths.grant_file.parent,  # type: ignore[attr-defined]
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


def _mrna_preview_class(candidate: object) -> bool:
    from swingtrade.group4_email.signal_candidate import (
        operator_research_class,
        research_watchlist,
    )

    symbols = tuple(getattr(candidate, "mentioned_symbols", ()))
    return (
        str(getattr(candidate, "symbol", "")) == "MRNA"
        and "MRNA" in symbols
        and "PYPL" in symbols
        and "PDF" not in symbols
        and len(symbols) == 2
        and str(getattr(candidate, "category", "")) == "CONDITIONAL_ENTRY"
        and str(getattr(candidate, "trade_horizon", "")) == "FUTURE"
        and str(getattr(candidate, "article_access", "")) == "PAYWALL_OR_PREVIEW"
        and research_watchlist(candidate) == "PAYWALL_PREVIEW"  # type: ignore[arg-type]
        and operator_research_class(candidate) == "PAYWALL_LIMITED_PREVIEW"  # type: ignore[arg-type]
    )


def windows_poll_scheduler_command(repo_root: object) -> str:
    """Return the four-hour Task Scheduler command. It does not create the task."""

    from pathlib import Path

    if not isinstance(repo_root, Path) or not repo_root.is_absolute():
        raise LocalOAuthProbeRejected("GMAIL_OAUTH_LIVE_UNAUTHORIZED")
    root = str(repo_root)
    if any(marker in root for marker in {'"', "&", "|", "^", "%"}):
        raise LocalOAuthProbeRejected("GMAIL_OAUTH_LIVE_UNAUTHORIZED")
    inner = (
        f"cd /d {root} && set PYTHONPATH=src&& set PYTHONUTF8=1&& "
        f"{_POLL_PYTHON} -m swingtrade.gmail_local_connect poll-once"
    )
    return (
        f'schtasks /Create /TN "{_POLL_TASK}" /SC HOURLY /MO {_POLL_INTERVAL_HOURS} '
        f'/RL LIMITED /F /TR "cmd.exe /c {inner}"'
    )


def _run_local_windows_readonly(*, attended: bool) -> str:
    if sys.platform != "win32":
        raise LocalOAuthProbeRejected("GMAIL_OAUTH_LIVE_UNAUTHORIZED")
    import time

    from swingtrade.group4_email.gmail_readonly_pilot import (
        PilotRejected,
        canonical_standing_access_effective,
        execute_trusted_runtime,
        production_runtime_paths,
        write_local_health,
    )

    paths = production_runtime_paths()
    if not canonical_standing_access_effective():
        write_local_health(
            paths.grant_file.parent,
            {
                "code": "GMAIL_PROVIDER_AUTHORIZATION_NOT_YET_EFFECTIVE",
                "message_count": 0,
                "skipped": 0,
                "economic_dispatch": False,
                "order_intent": "NONE",
            },
        )
        raise ReadonlyRuntimeRejected("GMAIL_PROVIDER_AUTHORIZATION_NOT_YET_EFFECTIVE")
    from swingtrade.group4_email.signal_eligibility import (
        append_forward_handoffs,
        arm_forward_intake_poll,
        disarm_forward_intake_poll,
        drain_forward_handoffs,
    )
    from swingtrade.statsedge_authenticated_handoff import (
        HandoffRejected,
        flush_pending_publications,
    )

    try:
        flush_pending_publications()
    except HandoffRejected as rejected:
        raise ReadonlyRuntimeRejected(rejected.code) from None
    arm_forward_intake_poll()
    try:
        result = execute_trusted_runtime(
            paths,
            now=int(time.time()),
            attended_login=_attended_browser_login if attended else None,
        )
        return append_forward_handoffs(format_runtime_inspection(result))
    except PilotRejected as rejected:
        if rejected.code == "GMAIL_OAUTH_LIVE_UNAUTHORIZED":
            raise LocalOAuthProbeRejected(rejected.code) from None
        raise ReadonlyRuntimeRejected(rejected.code) from None
    finally:
        disarm_forward_intake_poll()
        drain_forward_handoffs()


def format_runtime_inspection(result: RuntimeInspection) -> str:
    """Render one local inventory. It is not a GitHub or cloud log line."""

    remaining_tokens = 20 - result.token_attempts
    remaining_gets = 50 - result.read_gets
    lines = [
        result.code,
        f"profile_matched={result.profile_matched}",
        f"message_count={result.message_count}",
        f"token_attempts={result.token_attempts} remaining={remaining_tokens}",
        f"read_gets={result.read_gets} remaining={remaining_gets}",
        f"economic_dispatch={result.economic_dispatch}",
        "order_intent=NONE",
        f"skipped_count={result.skipped_count}",
    ]
    count = result.message_count
    for index in range(count):
        hint = "yes" if result.signal_hints[index] else "no"
        lines.extend(
            [
                f"item={index + 1}",
                f"sender={result.senders[index]}",
                f"subject={result.subjects[index]}",
                f"received={result.received_at[index]}",
                "selector_match=yes",
                f"ref={result.provider_refs[index]}",
                f"classification={result.classifications[index]}",
                f"disposition={result.dispositions[index]}",
                f"reasons={result.reasons[index]}",
                f"signal_hint={hint}",
            ]
        )
        if index < len(result.signal_categories):
            lines.append(f"signal_category={result.signal_categories[index]}")
        if index < len(result.evidence_bases):
            lines.append(f"evidence_basis={result.evidence_bases[index]}")
        if index < len(result.completeness):
            lines.append(f"completeness={result.completeness[index]}")
        if index < len(result.rfc_recognized):
            recognized = "yes" if result.rfc_recognized[index] else "no"
            lines.append(f"rfc_recognized={recognized}")
        if index < len(result.source_auth):
            lines.append(f"source_auth={result.source_auth[index]}")
        if index < len(result.extracted_symbols):
            symbol = result.extracted_symbols[index] or "NONE"
            lines.append(f"extracted_symbol={symbol}")
    if result.no_order_report:
        lines.append(result.no_order_report)
    if result.forward_handoff:
        lines.append(result.forward_handoff)
    return "\n".join(lines)


def report_refresh_token_presence() -> str:
    """Local custody presence. This does not call Google or print a token."""

    import time

    from swingtrade.group4_email.gmail_readonly_pilot import (
        PilotRejected,
        inspect_local_refresh_custody,
        production_runtime_paths,
    )

    if sys.platform != "win32":
        raise LocalOAuthProbeRejected("GMAIL_OAUTH_LIVE_UNAUTHORIZED")
    try:
        code = inspect_local_refresh_custody(production_runtime_paths(), int(time.time()))
    except PilotRejected as rejected:
        raise ReadonlyRuntimeRejected(rejected.code) from None
    return f"refresh_token_custody={code}"


def mailbox_commitment(mailbox: str, pepper: bytes) -> str:
    """Return a non-identifying mailbox binding. It is not a raw address hash."""

    from swingtrade.group4_email import gmail_readonly_pilot as pilot

    try:
        return pilot.mailbox_commitment(mailbox, pepper)
    except pilot.PilotRejected as rejected:
        raise LocalOAuthProbeRejected(rejected.code) from None


def public_standing_authorization(
    *,
    mailbox_commitment_hex: str,
    selector: str,
    not_before: int,
    expires_at: int,
    integrated_commit: str,
    integrated_tree: str,
    verifier: str,
) -> dict[str, object]:
    """Build the public record. It contains no mailbox, token, or key."""

    from swingtrade.gmail_credential.identity import CANONICAL_TARGET
    from swingtrade.group4_email.gmail_readonly_pilot import (
        READONLY_CAMPAIGN,
        READONLY_SCOPE,
        STANDING_DECISION,
    )

    return {
        "campaign": READONLY_CAMPAIGN,
        "custody_target": CANONICAL_TARGET,
        "decision": STANDING_DECISION,
        "expires_at": expires_at,
        "integrated_commit": integrated_commit,
        "integrated_tree": integrated_tree,
        "mailbox_hash": mailbox_commitment_hex,
        "not_before": not_before,
        "revoked": False,
        "runtime": "win32",
        "scope": READONLY_SCOPE,
        "selector": selector,
        "verifier": verifier,
    }


def write_operator_local_grant(
    *,
    mailbox: str,
    selector: str,
    pepper: bytes,
    now: int,
    expires_at: int,
    grant_file: object,
    key_file: object,
) -> dict[str, object]:
    """Write the local grant. The returned document has no mailbox address."""

    from pathlib import Path

    from swingtrade.gmail_credential.identity import CANONICAL_TARGET
    from swingtrade.group4_email.gmail_readonly_pilot import (
        READONLY_CAMPAIGN,
        READONLY_SCOPE,
        STANDING_DECISION,
        grant_mac,
    )

    if not isinstance(grant_file, Path) or not isinstance(key_file, Path):
        raise LocalOAuthProbeRejected("GMAIL_OAUTH_LIVE_UNAUTHORIZED")
    digest = mailbox_commitment(mailbox, pepper)
    document = {
        "budget_id": READONLY_CAMPAIGN,
        "campaign": READONLY_CAMPAIGN,
        "capability": "readonly",
        "custody_target": CANONICAL_TARGET,
        "decision": STANDING_DECISION,
        "endpoints": [
            "https://oauth2.googleapis.com/token",
            "https://gmail.googleapis.com/gmail/v1/users/me/",
        ],
        "expires_at": expires_at,
        "mailbox_hash": digest,
        "methods": ["GET", "POST"],
        "not_before": now,
        "revoked": False,
        "runtime": "win32",
        "scope": READONLY_SCOPE,
        "selector": selector,
    }
    envelope = {"document": document, "mac": grant_mac(document, pepper)}
    grant_file.parent.mkdir(parents=True, exist_ok=True)
    key_file.write_bytes(pepper)
    grant_file.write_text(json.dumps(envelope, separators=(",", ":")), encoding="utf-8")
    return document


def initialize_windows_readonly_budget() -> str:
    """Create the sealed budget after canonical authorization. No provider call."""

    if sys.platform != "win32":
        raise LocalOAuthProbeRejected("GMAIL_OAUTH_LIVE_UNAUTHORIZED")
    from swingtrade.group4_email.gmail_readonly_pilot import canonical_standing_access_effective

    if not canonical_standing_access_effective():
        raise ReadonlyRuntimeRejected("GMAIL_PROVIDER_AUTHORIZATION_NOT_YET_EFFECTIVE")
    import time

    from swingtrade.group4_email.gmail_readonly_pilot import (
        PilotRejected,
        initialize_protected_runtime_budget,
        production_runtime_paths,
    )

    try:
        initialize_protected_runtime_budget(production_runtime_paths(), now=int(time.time()))
    except PilotRejected as rejected:
        if rejected.code == "GMAIL_OAUTH_LIVE_UNAUTHORIZED":
            raise LocalOAuthProbeRejected(rejected.code) from None
        raise ReadonlyRuntimeRejected(rejected.code) from None
    return "READONLY_BUDGET_INITIALIZED"


def attend_readonly_login(
    *,
    client_id: str,
    listener: ClosingListener,
    browser: CommandBrowser,
    transport: object,
    budget: object,
    selectors: tuple[str, ...],
    expected_mailbox_hash: str | None = None,
    mailbox_verifier: Callable[[str], bool] | None = None,
    store_refresh: Callable[[str], None] | None = None,
    client_secret: str | None = None,
) -> PilotEvidence:
    """Open one readonly consent flow and exchange the callback once."""

    state = new_oauth_state()
    verifier = new_pkce_verifier()
    redirect_uri = loopback_redirect(listener.bind())
    challenge = pkce_s256_challenge(verifier)
    request = build_scoped_authorization_request(
        capability="readonly",
        client_id=client_id,
        redirect_uri=redirect_uri,
        state=state,
        code_challenge=challenge,
    )
    browser.open(request)
    callback = listener.wait(_MAX_CALLBACK_WAIT)
    if callback is None:
        raise LocalOAuthProbeRejected("GMAIL_OAUTH_CALLBACK_REJECTED")
    return run_readonly_connection(
        transport,  # type: ignore[arg-type]
        capability="readonly",
        client_id=client_id,
        redirect_uri=redirect_uri,
        state=state,
        code_verifier=verifier,
        selectors=selectors,
        budget=budget,  # type: ignore[arg-type]
        expected_mailbox="bound-by-hash",
        expected_mailbox_hash=expected_mailbox_hash,
        mailbox_verifier=mailbox_verifier,
        callback=callback,
        refresh_sink=store_refresh,
        desktop_secret=client_secret,
    )


def _attended_browser_login(
    transport: PilotTransport,
    budget: object,
    client_id: str,
    selector: str,
    mailbox_verifier: Callable[[str], bool],
    port: object,
    client_secret: str | None = None,
) -> PilotEvidence:
    import socket
    import webbrowser

    listener = LoopbackListener(lambda: socket.socket(socket.AF_INET, socket.SOCK_STREAM))
    try:
        return attend_readonly_login(
            client_id=client_id,
            listener=listener,
            browser=CommandBrowser(webbrowser),
            transport=transport,
            budget=budget,
            selectors=(selector,),
            mailbox_verifier=mailbox_verifier,
            store_refresh=lambda token: _store_refresh(port, token),
            client_secret=client_secret,
        )
    finally:
        listener.close()


def _store_refresh(port: object, token: str) -> None:
    from swingtrade.group4_email.gmail_readonly_pilot import PilotRejected

    store = getattr(port, "store", None)
    if store is None:
        raise PilotRejected("GMAIL_PILOT_CUSTODY_REJECTED")
    store(token)


def run_offline_profile_shape(
    client: DesktopClientConfig,
    http: ProbeHttp,
    listener: ClosingListener,
    clock: ProbeClock,
    browser: ProbeBrowser,
) -> LocalOAuthProbeEvidence:
    """Run the certified orchestrator and always close the listener.

    This wrapper does not print a real-connectivity result.
    """

    try:
        return orchestrate_profile_probe(client, http, listener, clock, browser)
    finally:
        listener.close()


class MonotonicClock:
    """Clock boundary. The Windows command supplies ``time.monotonic``."""

    def __init__(self, now: _ClockSource) -> None:
        self._now = now

    def monotonic(self) -> float:
        value = self._now()
        if type(value) not in {int, float}:
            raise LocalOAuthProbeRejected("GMAIL_OAUTH_CALLBACK_REJECTED")
        return float(value)


class CommandBrowser:
    """System-browser boundary. The launcher is injected."""

    def __init__(self, browser: _BrowserModule) -> None:
        self._browser = browser

    def __repr__(self) -> str:
        return "CommandBrowser"

    def open(self, request: AuthorizationRequest) -> None:
        if request.endpoint != _AUTH_ENDPOINT:
            raise LocalOAuthProbeRejected("GMAIL_OAUTH_ENDPOINT_REJECTED")
        keys = {key for key, _ in request.parameters}
        if _OFFLINE_KEYS.intersection(keys) or "client_secret" in keys:
            raise LocalOAuthProbeRejected("GMAIL_OAUTH_SCOPE_REJECTED")
        from urllib.parse import urlencode

        target = request.endpoint + "?" + urlencode(request.parameters)
        if self._browser.open(target) is False:
            raise LocalOAuthProbeRejected("GMAIL_OAUTH_CALLBACK_REJECTED")


def _token_stage_error(method: str, exc: BaseException, code: str) -> LocalOAuthProbeRejected:
    """Map a failure after the request is handed to urllib.

    A POST exception, including one whose send state is ambiguous, is
    fail-closed and is not retryable.
    """

    if method != "POST":
        return LocalOAuthProbeRejected(code)
    if isinstance(exc, (json.JSONDecodeError, UnicodeError)):
        return LocalOAuthProbeRejected("GMAIL_OAUTH_TOKEN_RESPONSE_MALFORMED")
    return LocalOAuthProbeRejected("GMAIL_OAUTH_TOKEN_TRANSPORT_UNKNOWN")


def _accepted_token_response(status: int, body: Mapping[str, object]) -> dict[str, object]:
    """Return an accepted token body, or raise before the probe sees a rejection."""

    if status in {400, 401, 403}:
        raise LocalOAuthProbeRejected("GMAIL_OAUTH_TOKEN_HTTP_4XX")
    if status == 500:
        raise LocalOAuthProbeRejected("GMAIL_OAUTH_TOKEN_HTTP_5XX")
    if status != 200:
        raise LocalOAuthProbeRejected("GMAIL_OAUTH_TOKEN_REJECTED")
    if body.get("scope") != _METADATA_SCOPE:
        raise LocalOAuthProbeRejected("GMAIL_OAUTH_SCOPE_REJECTED")
    access_token = body.get("access_token")
    if type(access_token) is not str or access_token == "":
        raise LocalOAuthProbeRejected("GMAIL_OAUTH_TOKEN_MISSING_ACCESS_TOKEN")
    retained = {key: value for key, value in body.items() if key != "refresh_token"}
    return {"status": status, "body": retained}


class ProfileTransport:
    """One token POST and one profile GET. The access token is not retained."""

    def __init__(self, exchange: _Exchange) -> None:
        self._exchange = exchange
        self._access: list[str] = []
        self._posts = 0
        self._profiles = 0

    def __repr__(self) -> str:
        return "ProfileTransport"

    def post_form(self, endpoint: str, form: Mapping[str, str]) -> Mapping[str, object]:
        if self._posts or endpoint != _TOKEN_ENDPOINT:
            raise LocalOAuthProbeRejected("GMAIL_OAUTH_ENDPOINT_REJECTED")
        if "client_secret" in form or "refresh_token" in form or "access_type" in form:
            raise LocalOAuthProbeRejected("GMAIL_OAUTH_TOKEN_REJECTED")
        self._posts += 1
        from urllib.parse import urlencode

        encoded = urlencode(list(form.items())).encode("ascii")
        status, body = self._call(
            "POST",
            endpoint,
            encoded,
            None,
            "GMAIL_OAUTH_TOKEN_TRANSPORT_UNKNOWN",
        )
        access_token = body.get("access_token")
        response = _accepted_token_response(status, body)
        if type(access_token) is str and access_token != "":
            self._access = [access_token]
        return response

    def get_profile(self, endpoint: str, body: bytes) -> Mapping[str, object]:
        access_token = self._access[0] if self._access else None
        self._access = []
        if self._profiles or endpoint != _PROFILE_ENDPOINT or body != b"":
            raise LocalOAuthProbeRejected("GMAIL_OAUTH_ENDPOINT_REJECTED")
        self._profiles += 1
        if type(access_token) is not str or access_token == "":
            raise LocalOAuthProbeRejected("GMAIL_OAUTH_TOKEN_REJECTED")
        status, payload = self._call(
            "GET",
            endpoint,
            b"",
            access_token,
            "GMAIL_OAUTH_PROFILE_REJECTED",
        )
        return {"status": status, "body": payload}

    def _call(
        self,
        method: str,
        endpoint: str,
        body: bytes,
        access_token: str | None,
        code: str,
    ) -> tuple[int, dict[str, object]]:
        try:
            status, payload = self._exchange(method, endpoint, body, _HTTP_TIMEOUT, access_token)
        except LocalOAuthProbeRejected:
            raise
        except Exception as exc:
            raise _token_stage_error(method, exc, code) from None
        if type(status) is not int or type(payload) is not dict:
            if method == "POST":
                raise LocalOAuthProbeRejected("GMAIL_OAUTH_TOKEN_RESPONSE_MALFORMED")
            raise LocalOAuthProbeRejected(code)
        self._access = [] if method == "GET" else self._access
        return status, dict(payload)


class LoopbackListener:
    """One ``127.0.0.1`` listener on an operating-system-assigned port."""

    def __init__(self, open_socket: Callable[[], _BoundSocket]) -> None:
        self._open_socket = open_socket
        self._sock: _BoundSocket | None = None

    def __repr__(self) -> str:
        return "LoopbackListener"

    def bind(self) -> int:
        if self._sock is not None:
            raise LocalOAuthProbeRejected("GMAIL_OAUTH_REDIRECT_REJECTED")
        sock = self._open_socket()
        try:
            sock.bind(("127.0.0.1", 0))
            sock.listen(1)
            address = sock.getsockname()
        except LocalOAuthProbeRejected:
            sock.close()
            raise
        except Exception:
            sock.close()
            raise LocalOAuthProbeRejected("GMAIL_OAUTH_REDIRECT_REJECTED") from None
        if address[0] != "127.0.0.1" or type(address[1]) is not int:
            sock.close()
            raise LocalOAuthProbeRejected("GMAIL_OAUTH_REDIRECT_REJECTED")
        self._sock = sock
        return address[1]

    def wait(self, timeout_seconds: int) -> tuple[tuple[str, str], ...] | None:
        if type(timeout_seconds) is not int or timeout_seconds < 1:
            raise LocalOAuthProbeRejected("GMAIL_OAUTH_CALLBACK_REJECTED")
        sock = self._sock
        if sock is None:
            raise LocalOAuthProbeRejected("GMAIL_OAUTH_REDIRECT_REJECTED")
        limit = _MAX_CALLBACK_WAIT if timeout_seconds > _MAX_CALLBACK_WAIT else timeout_seconds
        sock.settimeout(float(limit))
        try:
            connection, address = sock.accept()
        except TimeoutError:
            return None
        except LocalOAuthProbeRejected:
            raise
        except Exception:
            raise LocalOAuthProbeRejected("GMAIL_OAUTH_CALLBACK_REJECTED") from None
        try:
            if not address or address[0] != "127.0.0.1":
                raise LocalOAuthProbeRejected("GMAIL_OAUTH_REDIRECT_REJECTED")
            pairs = _pairs_from_request(_read_request(connection))
            connection.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            return pairs
        finally:
            connection.close()

    def close(self) -> None:
        sock = self._sock
        self._sock = None
        if sock is None:
            return
        try:
            sock.close()
        except OSError:
            return


def _path_argument(argv: list[str]) -> str:
    if len(argv) != 2 or type(argv[1]) is not str or argv[1] == "":
        raise LocalOAuthProbeRejected("GMAIL_OAUTH_TOKEN_REJECTED")
    return argv[1]


def _load_client_path(path: str) -> DesktopClientConfig:
    if type(path) is not str or path == "" or "\x00" in path:
        raise LocalOAuthProbeRejected("GMAIL_OAUTH_TOKEN_PRE_EXCHANGE_REJECTED")
    try:
        with open(path, encoding="utf-8") as handle:
            text = handle.read(_MAX_CLIENT_BYTES + 1)
    except OSError:
        raise LocalOAuthProbeRejected("GMAIL_OAUTH_TOKEN_PRE_EXCHANGE_REJECTED") from None
    return desktop_client_from_json_text(text)


def run_local_windows_profile_proof(client_json_path: str) -> str:
    """Run one attended local proof. Non-Windows refuses before any socket."""

    if sys.platform != "win32":
        raise LocalOAuthProbeRejected("GMAIL_OAUTH_LIVE_UNAUTHORIZED")
    client = _load_client_path(client_json_path)
    import socket
    import time
    import webbrowser
    from urllib import error as urllib_error
    from urllib import request as urllib_request

    def exchange(
        method: str,
        endpoint: str,
        body: bytes,
        timeout_seconds: int,
        access_token: str | None,
    ) -> tuple[int, dict[str, object]]:
        class _NoRedirect(urllib_request.HTTPRedirectHandler):
            def redirect_request(
                self,
                req: object,
                fp: object,
                code: int,
                msg: str,
                headers: object,
                newurl: str,
            ) -> None:
                raise LocalOAuthProbeRejected("GMAIL_OAUTH_ENDPOINT_REJECTED")

        opener = urllib_request.build_opener(urllib_request.ProxyHandler({}), _NoRedirect)
        data = None if method == "GET" else body
        request = urllib_request.Request(endpoint, data=data, method=method)
        if access_token is not None:
            request.add_header("Authorization", "Bearer " + access_token)
        fallback = "GMAIL_OAUTH_PROFILE_REJECTED"
        try:
            with opener.open(request, timeout=timeout_seconds) as response:
                status = response.status
                raw = response.read(65536)
        except urllib_error.HTTPError as error:
            status = error.code
            raw = error.read(65536)
        except LocalOAuthProbeRejected:
            raise
        except Exception as exc:
            raise _token_stage_error(method, exc, fallback) from None
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise _token_stage_error(method, exc, fallback) from None
        if type(parsed) is not dict or type(status) is not int:
            if method == "POST":
                raise LocalOAuthProbeRejected("GMAIL_OAUTH_TOKEN_RESPONSE_MALFORMED")
            raise LocalOAuthProbeRejected(fallback)
        return status, dict(parsed)

    def open_socket() -> _BoundSocket:
        return socket.socket(socket.AF_INET, socket.SOCK_STREAM)

    listener = LoopbackListener(open_socket)
    try:
        evidence = run_offline_profile_shape(
            client,
            ProfileTransport(exchange),
            listener,
            MonotonicClock(time.monotonic),
            CommandBrowser(webbrowser),
        )
    except LocalOAuthProbeRejected as rejected:
        print(rejected.code)
        return rejected.code
    if evidence.profile_result != _SHAPE_PASS or evidence.content_retained is not False:
        print(_REAL_BLOCKED)
        return _REAL_BLOCKED
    print(_REAL_PASS)
    return _REAL_PASS


def _declared_scope(value: object, expected: str) -> bool:
    if value == expected or value == (expected,):
        return True
    return type(value) is list and value == [expected]


def _scope_declaration(value: object) -> bool:
    return _declared_scope(value, _METADATA_SCOPE)


def _accepted_redirect_declaration(item: object) -> bool:
    return _declared_loopback(item) or (type(item) is str and item in _LOCALHOST_DECLARATIONS)


def _reject_redirects(value: object) -> None:
    if value is None:
        return
    if type(value) is not list or any(not _accepted_redirect_declaration(item) for item in value):
        raise LocalOAuthProbeRejected("GMAIL_OAUTH_REDIRECT_REJECTED")


def _reject_auth_declaration(installed: Mapping[str, object]) -> None:
    if "auth_uri" not in installed:
        return
    declared = installed["auth_uri"]
    if declared != _AUTH_ENDPOINT and declared != _LEGACY_AUTH_DECLARATION:
        raise LocalOAuthProbeRejected("GMAIL_OAUTH_ENDPOINT_REJECTED")


def _declared_loopback(item: object) -> bool:
    return type(item) is str and _loopback(item)


def _loopback(uri: str) -> bool:
    if uri in {"http://127.0.0.1", "http://127.0.0.1/"}:
        return True
    prefix = "http://127.0.0.1:"
    if not uri.startswith(prefix):
        return False
    rest = uri[len(prefix) :]
    if rest.endswith("/"):
        rest = rest[:-1]
    if not rest.isdigit() or rest.startswith("0"):
        return False
    port = int(rest)
    return 1 <= port <= 65535


def _reject_declared_endpoint(installed: Mapping[str, object], key: str, expected: str) -> None:
    if key in installed and installed[key] != expected:
        raise LocalOAuthProbeRejected("GMAIL_OAUTH_ENDPOINT_REJECTED")


def _read_request(connection: _Connection) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while total < 8192:
        piece = connection.recv(8192 - total)
        if piece == b"":
            break
        chunks.append(piece)
        total += len(piece)
        if b"\r\n\r\n" in b"".join(chunks):
            break
    return b"".join(chunks)


def _pairs_from_request(raw: bytes) -> tuple[tuple[str, str], ...]:
    from urllib.parse import parse_qsl, urlsplit

    try:
        line = raw.split(b"\r\n", 1)[0].decode("ascii")
        parts = line.split(" ")
        if len(parts) != 3 or parts[0] != "GET":
            raise LocalOAuthProbeRejected("GMAIL_OAUTH_CALLBACK_REJECTED")
        split = urlsplit(parts[1])
        if split.scheme or split.netloc or split.path != "/":
            raise LocalOAuthProbeRejected("GMAIL_OAUTH_REDIRECT_REJECTED")
        parsed = parse_qsl(split.query, keep_blank_values=True, strict_parsing=True)
    except LocalOAuthProbeRejected:
        raise
    except Exception:
        raise LocalOAuthProbeRejected("GMAIL_OAUTH_CALLBACK_REJECTED") from None
    return tuple((key, value) for key, value in parsed)


if __name__ == "__main__":
    poll = len(sys.argv) > 1 and sys.argv[1] == "poll-once"
    status = len(sys.argv) > 1 and sys.argv[1] == "research-status"
    recovery = len(sys.argv) > 1 and sys.argv[1] == "recover-research"
    correction = len(sys.argv) > 1 and sys.argv[1] == "correct-mrna-research"
    try:
        if poll:
            run_local_windows_readonly_poll()
            print(_POLL_PASS)
        elif status:
            print(inspect_local_research_records())
        elif recovery:
            run_local_windows_research_recovery()
            print(_RECOVERY_PASS)
        elif correction:
            run_local_windows_mrna_correction()
            print(_CORRECTION_PASS)
        else:
            run_local_windows_profile_proof(_path_argument(sys.argv))
    except KeyboardInterrupt:
        print(_REAL_BLOCKED)
        raise
    except (LocalOAuthProbeRejected, ReadonlyRuntimeRejected) as rejected:
        print(rejected.code)
        if poll or status or recovery or correction:
            raise SystemExit(1) from None
