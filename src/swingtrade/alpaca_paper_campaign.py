"""Signed PAPER campaign envelope. Production access stays closed.

The pinned public modulus is the grant module constant. This module does not
accept a caller-supplied key and does not contain a private key. Lane 4's
outbox has no client-order column, so order submission stays unavailable.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from swingtrade.alpaca_paper_grant import (
    PRODUCTION_PUBLIC_EXPONENT,
    PRODUCTION_PUBLIC_MODULUS,
    SUPERSEDED_PUBLIC_MODULUS,
    GrantError,
    program_data_directory,
    split_bundle,
    verify_pkcs1_sha256,
)

CAMPAIGN_NAME = "OPERATOR_LANE2_ALPACA_PAPER_VALIDATION_CAMPAIGN_AUTHORIZED"
PAPER_HOST = "paper-api.alpaca.markets"
LIVE_HOST = "api.alpaca.markets"
ACCOUNT_GET_CEILING = 30
BROKER_GET_CEILING = 100
ACCOUNT_LEDGER_ID = "acctget0001"
MAX_CAMPAIGN_DAYS = 14
MAX_SESSION_HOURS = 2
DURABLE_FIELDS = ("intent_id", "idempotency_key", "client_order_id")
DURABLE_OUTBOX_READY = False
READ_PATHS = (
    "/v2/account",
    "/v2/assets/AAPL",
    "/v2/calendar",
    "/v2/clock",
    "/v2/orders",
    "/v2/positions",
)
_ORDER_PATH = "/v2/orders/"
_LOOKUP = "/v2/orders:by_client_order_id"


class _Issue:
    pass


_ISSUE = _Issue()


class VerifiedCampaign:
    """One checked campaign. Construction from outside verification is refused."""

    __slots__ = (
        "_campaign_sha256",
        "_fields",
        "_issue",
        "_revocation_sha256",
        "account_id",
        "activated_at",
        "daily_ceiling",
        "expires_at",
        "generation",
        "grant_id",
        "ledger_genesis",
        "ledger_id",
        "session_id",
        "session_started",
        "windows_sid",
    )

    def __init__(self, fields: dict[str, object], issue: _Issue) -> None:
        if issue is not _ISSUE:
            raise GrantError("CAMPAIGN_UNVERIFIED")
        account_id = fields.get("account_id")
        grant_id = fields.get("grant_id")
        windows_sid = fields.get("windows_sid")
        if (
            type(account_id) is not str
            or account_id == ""
            or type(grant_id) is not str
            or grant_id == ""
            or type(windows_sid) is not str
            or windows_sid == ""
        ):
            raise GrantError("CAMPAIGN_UNVERIFIED")
        generation = fields.get("revocation_generation")
        if type(generation) is not int or isinstance(generation, bool) or generation < 1:
            raise GrantError("CAMPAIGN_UNVERIFIED")
        self._fields = fields
        self._issue = issue
        self._campaign_sha256: str | None = None
        self._revocation_sha256: str | None = None
        self.generation = generation
        self.account_id = account_id
        self.grant_id = grant_id
        self.windows_sid = windows_sid
        self.daily_ceiling = ACCOUNT_GET_CEILING
        self.ledger_id = ACCOUNT_LEDGER_ID
        self.ledger_genesis = hashlib.sha256(
            f"{grant_id}\n{account_id}\n{ACCOUNT_LEDGER_ID}".encode()
        ).hexdigest()
        self.activated_at = _moment(str(fields.get("activated_at")))
        self.expires_at = _moment(str(fields.get("expires_at")))
        self.session_started: datetime | None = None
        self.session_id: str | None = None

    def ensure(self) -> None:
        if self._issue is not _ISSUE:
            raise GrantError("CAMPAIGN_UNVERIFIED")

    def bind_publication(self, campaign: bytes, revocation: bytes) -> None:
        """Remember the bundle bytes this grant was published from."""
        self.ensure()
        self._campaign_sha256 = hashlib.sha256(campaign).hexdigest()
        self._revocation_sha256 = hashlib.sha256(revocation).hexdigest()

    def bind_attended_session(self, started: datetime, now: datetime) -> None:
        """Keep the session start already checked for this grant.

        The id is the start timestamp, not the time of a later GET. A second
        call with a different start is refused. This does not read a file.
        """
        self.ensure()
        require_attended_session(started, now)
        session_id = started.strftime("%Y-%m-%dT%H:%M:%SZ")
        if self.session_started is not None and (
            self.session_started != started or self.session_id != session_id
        ):
            raise GrantError("SESSION_MISMATCH")
        self.session_started = started
        self.session_id = session_id

    def __repr__(self) -> str:
        return "VerifiedCampaign()"


def authorize_campaign() -> VerifiedCampaign:
    """Return the grant bound to one published snapshot.

    The linearization point is the last byte-identical read of the campaign
    bundle, revocation bundle, seal, generation record, and session file,
    after Windows ACLs are restricted. The grant id and generation come from
    those bytes. A changed read fails closed. A new privileged request calls
    this function again. An in-flight request is not cancelled.
    """
    modulus = PRODUCTION_PUBLIC_MODULUS
    if modulus is None:
        raise GrantError("CAMPAIGN_ANCHOR_ABSENT")
    if sys.platform != "win32":
        raise GrantError("RUNTIME_PLATFORM_DENIED")
    root = program_data_directory() / "swing-trading" / "alpaca-paper-account-read"
    return _authorize_published(
        root,
        modulus=modulus,
        exponent=PRODUCTION_PUBLIC_EXPONENT,
        observed_sid=None,
        now=datetime.now(UTC),
    )


def load_verified_campaign(
    grant_blob: bytes,
    revocation_blob: bytes,
    modulus: int,
    exponent: int,
    *,
    observed_sid: str,
    now: datetime,
) -> VerifiedCampaign:
    """Verify two bundles. Production code does not let the caller choose the path."""
    payload, signature = split_bundle(grant_blob)
    revocation_payload, revocation_signature = split_bundle(revocation_blob)
    return verify_campaign(
        payload,
        signature,
        modulus,
        exponent,
        observed_sid=observed_sid,
        now=now,
        revocation_payload=revocation_payload,
        revocation_signature=revocation_signature,
    )


def verify_campaign(
    payload: bytes,
    signature: bytes,
    modulus: int,
    exponent: int,
    *,
    observed_sid: str,
    now: datetime,
    revocation_payload: bytes,
    revocation_signature: bytes,
) -> VerifiedCampaign:
    """Check one campaign grant. A test modulus is not the production anchor."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise GrantError("GRANT_CLOCK_DENIED")
    if not verify_pkcs1_sha256(payload, signature, modulus, exponent):
        raise GrantError("GRANT_SIGNATURE_INVALID")
    if not verify_pkcs1_sha256(revocation_payload, revocation_signature, modulus, exponent):
        raise GrantError("REVOCATION_SIGNATURE_INVALID")
    fields = _object(payload)
    revocation = _object(revocation_payload)
    _require_terms(fields)
    if payload != canonical_campaign(fields):
        raise GrantError("GRANT_MALFORMED")
    if fields["windows_sid"] != observed_sid:
        raise GrantError("IDENTITY_MISMATCH")
    _window(str(fields["activated_at"]), str(fields["expires_at"]), now)
    generation = fields["revocation_generation"]
    if revocation.get("generation") != generation:
        raise GrantError("GRANT_REVOCATION_MISMATCH")
    revoked = revocation.get("revoked_grant_ids")
    if type(revoked) is not list or any(type(item) is not str for item in revoked):
        raise GrantError("GRANT_REVOCATION_MISMATCH")
    if fields["grant_id"] in revoked:
        raise GrantError("GRANT_REVOKED")
    return VerifiedCampaign(fields, _ISSUE)


def canonical_campaign(fields: dict[str, object]) -> bytes:
    """Canonical campaign bytes. The signature input must equal this encoding."""
    body = {key: fields.get(key) for key in _KEYS}
    return json.dumps(body, separators=(",", ":"), sort_keys=True).encode("utf-8")


def classify_route(method: str, url: str) -> str:
    """Return READ or ORDER. Every other route is refused."""
    if type(method) is not str or type(url) is not str:
        raise GrantError("ROUTE_DENIED")
    host, separator, remainder = url.removeprefix("https://").partition("/")
    if separator != "/" or host == LIVE_HOST:
        raise GrantError("LIVE_HOST_DENIED" if host == LIVE_HOST else "ROUTE_DENIED")
    if host != PAPER_HOST:
        raise GrantError("HOST_DENIED")
    path_and_query = f"/{remainder}"
    if "#" in path_and_query or ".." in path_and_query:
        raise GrantError("ROUTE_DENIED")
    path, question, query = path_and_query.partition("?")
    if question == "?" and not (
        _client_order_query(path, query) or _nested_order_query(path, query)
    ):
        raise GrantError("ROUTE_DENIED")
    if method == "GET" and (path in READ_PATHS or path == _LOOKUP or _order_lookup(path)):
        return "READ"
    if method in {"POST", "PATCH", "DELETE"} and _order_mutation(method, path):
        raise GrantError("ORDER_DURABILITY_UNAVAILABLE")
    raise GrantError("ROUTE_DENIED")


def require_same_account(granted: str, observed: str) -> None:
    """Refuse an account that does not match the signed grant. Ids are not echoed."""
    if (
        type(granted) is not str
        or type(observed) is not str
        or granted == ""
        or granted != observed
    ):
        raise GrantError("ACCOUNT_MISMATCH")


def publication_seal(generation: int, campaign: bytes, revocation: bytes) -> bytes:
    """Bind a generation to the exact bundle bytes. This is not a second signature."""
    digest_campaign = hashlib.sha256(campaign).hexdigest()
    digest_revocation = hashlib.sha256(revocation).hexdigest()
    return f"{generation}\n{digest_campaign}\n{digest_revocation}\n".encode("ascii")


def publication_high(generation: int) -> bytes:
    """Monotonic generation record. A same-user rewrite can still replace it."""
    return f"{generation}\n".encode("ascii")


class _Commitment:
    """One read of the published files. Session bytes are optional."""

    __slots__ = ("campaign", "high", "revocation", "seal", "session")

    def __init__(
        self,
        campaign: bytes,
        revocation: bytes,
        seal: bytes,
        high: bytes,
        session: bytes | None,
    ) -> None:
        self.campaign = campaign
        self.revocation = revocation
        self.seal = seal
        self.high = high
        self.session = session

    def matches(self, other: object) -> bool:
        return (
            type(other) is _Commitment
            and self.campaign == other.campaign
            and self.revocation == other.revocation
            and self.seal == other.seal
            and self.high == other.high
            and self.session == other.session
        )


def confirm_campaign(grant: VerifiedCampaign) -> None:
    """Fail a new request when publication no longer matches this grant.

    This does not cancel a request that has already started provider I/O.
    """
    grant.ensure()
    if sys.platform != "win32":
        raise GrantError("RUNTIME_PLATFORM_DENIED")
    if PRODUCTION_PUBLIC_MODULUS is None:
        raise GrantError("CAMPAIGN_ANCHOR_ABSENT")
    root = program_data_directory() / "swing-trading" / "alpaca-paper-account-read"
    _confirm_bound(grant, root, now=datetime.now(UTC))
    if _observed_sid() != grant.windows_sid:
        raise GrantError("IDENTITY_MISMATCH")


def _authorize_published(
    root: Path,
    *,
    modulus: int,
    exponent: int,
    observed_sid: str | None,
    now: datetime,
) -> VerifiedCampaign:
    """Accept one grant only when every publication read is identical."""
    first = _read_commitment(root, session=True)
    generation, grant_id = _committed_identity(first)
    if first.session is None:
        raise GrantError("SESSION_UNATTESTED")
    sid = _observed_sid() if observed_sid is None else observed_sid
    verified = load_verified_campaign(
        first.campaign,
        first.revocation,
        modulus,
        exponent,
        observed_sid=sid,
        now=now,
    )
    if verified.grant_id != grant_id or verified.generation != generation:
        raise GrantError("AUTHORIZATION_NOT_COMMITTED")
    started = _session_moment(first.session)
    require_attended_session(started, now)
    second = _read_commitment(root, session=True)
    if not first.matches(second):
        raise GrantError("AUTHORIZATION_NOT_COMMITTED")
    _require_restricted(root)
    third = _read_commitment(root, session=True)
    if not first.matches(third):
        raise GrantError("AUTHORIZATION_NOT_COMMITTED")
    verified.bind_publication(first.campaign, first.revocation)
    verified.bind_attended_session(started, now)
    return verified


def _confirm_bound(grant: VerifiedCampaign, root: Path, *, now: datetime) -> None:
    """Re-read one publication and refuse a stale, expired, or unattended grant."""
    grant.ensure()
    if grant._campaign_sha256 is None or grant._revocation_sha256 is None:
        raise GrantError("AUTHORIZATION_NOT_COMMITTED")
    if now.tzinfo is None or now.utcoffset() is None:
        raise GrantError("GRANT_CLOCK_DENIED")
    first = _read_commitment(root, session=True)
    generation, grant_id = _committed_identity(first)
    second = _read_commitment(root, session=True)
    if not first.matches(second):
        raise GrantError("AUTHORIZATION_NOT_COMMITTED")
    if grant.grant_id != grant_id or grant.generation != generation:
        raise GrantError("AUTHORIZATION_NOT_COMMITTED")
    campaign_digest = hashlib.sha256(first.campaign).hexdigest()
    revocation_digest = hashlib.sha256(first.revocation).hexdigest()
    if campaign_digest != grant._campaign_sha256 or revocation_digest != grant._revocation_sha256:
        raise GrantError("AUTHORIZATION_NOT_COMMITTED")
    _require_restricted(root)
    third = _read_commitment(root, session=True)
    if not first.matches(third):
        raise GrantError("AUTHORIZATION_NOT_COMMITTED")
    _require_current(grant, third, now)


def _require_restricted(root: Path) -> None:
    """Restrict the publication tree on Windows before authorization succeeds."""
    if sys.platform != "win32":
        return
    from swingtrade.alpaca_paper_campaign_sign import SignError, protect_authorization_tree

    try:
        protect_authorization_tree(root)
    except SignError:
        raise GrantError("ACL_REJECTED") from None


def _read_commitment(root: Path, *, session: bool) -> _Commitment:
    _reject_link(root)
    campaign = _read_exact(root / "campaign.bundle")
    revocation = _read_exact(root / "campaign-revocation.bundle")
    seal = _read_named(root / "authorization.seal", "AUTHORIZATION_NOT_COMMITTED")
    high = _read_named(root / "revocation.high", "AUTHORIZATION_NOT_COMMITTED")
    attended = _read_named(root / "attended-session.txt", "SESSION_UNATTESTED") if session else None
    return _Commitment(campaign, revocation, seal, high, attended)


def _committed_identity(publication: _Commitment) -> tuple[int, str]:
    payload, _signature = split_bundle(publication.campaign)
    fields = _object(payload)
    generation = fields.get("revocation_generation")
    grant_id = fields.get("grant_id")
    if type(generation) is not int or isinstance(generation, bool) or generation < 1:
        raise GrantError("AUTHORIZATION_NOT_COMMITTED")
    if type(grant_id) is not str or grant_id == "":
        raise GrantError("AUTHORIZATION_NOT_COMMITTED")
    expected = publication_seal(generation, publication.campaign, publication.revocation)
    if publication.seal != expected:
        raise GrantError("AUTHORIZATION_NOT_COMMITTED")
    recorded = _parse_high_bytes(publication.high)
    if recorded > generation:
        raise GrantError("REVOCATION_ROLLBACK")
    if recorded != generation:
        raise GrantError("AUTHORIZATION_NOT_COMMITTED")
    return generation, grant_id


def _require_current(grant: VerifiedCampaign, publication: _Commitment, now: datetime) -> None:
    """Check revocation, campaign expiry, and the attended session on one snapshot."""
    payload, _signature = split_bundle(publication.campaign)
    revocation_payload, _revocation_signature = split_bundle(publication.revocation)
    fields = _object(payload)
    revocation = _object(revocation_payload)
    revoked = revocation.get("revoked_grant_ids")
    if type(revoked) is not list or grant.grant_id in revoked:
        raise GrantError("GRANT_REVOKED")
    _window(str(fields.get("activated_at")), str(fields.get("expires_at")), now)
    if publication.session is None:
        raise GrantError("SESSION_UNATTESTED")
    require_attended_session(_session_moment(publication.session), now)


def _read_named(path: Path, missing: str) -> bytes:
    try:
        return _read_exact(path)
    except GrantError as error:
        if error.reason == "CAMPAIGN_NOT_INSTALLED":
            raise GrantError(missing) from None
        raise


def _parse_high_bytes(blob: bytes) -> int:
    if not blob.endswith(b"\n"):
        raise GrantError("AUTHORIZATION_NOT_COMMITTED")
    try:
        text = blob[:-1].decode("ascii")
    except UnicodeError:
        raise GrantError("AUTHORIZATION_NOT_COMMITTED") from None
    if text == "" or not text.isdigit() or (len(text) > 1 and text.startswith("0")):
        raise GrantError("AUTHORIZATION_NOT_COMMITTED")
    return int(text)


ATTENDED_CONFIRMATION = "BEGIN ATTENDED PAPER READ"


def publication_root() -> Path:
    """Fixed installed campaign directory. Callers cannot choose another path."""

    return program_data_directory() / "swing-trading" / "alpaca-paper-account-read"


def verify_historical_campaign(
    grant_blob: bytes,
    revocation_blob: bytes,
    *,
    observed_sid: str,
    now: datetime,
) -> VerifiedCampaign:
    """Verify one historically signed campaign against the superseded root."""

    return load_verified_campaign(
        grant_blob,
        revocation_blob,
        SUPERSEDED_PUBLIC_MODULUS,
        PRODUCTION_PUBLIC_EXPONENT,
        observed_sid=observed_sid,
        now=now,
    )


def inspect_installed_publication() -> tuple[str, str]:
    """Classify the installed publication and session. This does not write or connect."""

    try:
        root = publication_root()
        _reject_link(root)
        _verify_unattended_publication(_read_commitment(root, session=False))
    except GrantError as error:
        return error.reason, "NOT_CONFIRMED"
    return "PUBLICATION_VERIFIED", _session_classification(root)


def begin_attended_session() -> str:
    """Publish one attended start after an interactive confirmation.

    The clock is the current UTC time. Campaign and revocation bytes, the seal,
    the generation record, and request ledgers are not replaced. A current
    session is not moved forward.
    """

    if sys.platform != "win32":
        raise GrantError("RUNTIME_PLATFORM_DENIED")
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise GrantError("SESSION_NOT_ATTENDED")
    _require_integrated_source()
    if not _attended_deployment_authorized():
        typed = input("Attended PAPER read confirmation: ")
        if typed != ATTENDED_CONFIRMATION:
            raise GrantError("SESSION_NOT_ATTENDED")
    root = publication_root()
    _reject_link(root)
    before = _read_commitment(root, session=False)
    _verify_unattended_publication(before)
    _require_restricted(root)
    after = _read_commitment(root, session=False)
    if not _same_publication_bytes(before, after):
        raise GrantError("AUTHORIZATION_NOT_COMMITTED")
    session_path = root / "attended-session.txt"
    incoming = root / "attended-session.txt.incoming"
    _reject_session_substitute(session_path)
    _reject_session_substitute(incoming)
    if incoming.exists():
        raise GrantError("PARTIAL_PUBLICATION")
    if _session_is_current(session_path):
        return "SESSION_ALREADY_CURRENT"
    started = datetime.now(UTC).replace(microsecond=0)
    stamp = started.strftime("%Y-%m-%dT%H:%M:%SZ").encode("ascii") + b"\n"
    _exclusive_replace(incoming, session_path, stamp)
    try:
        grant = authorize_campaign()
        confirm_campaign(grant)
    except GrantError:
        if session_path.is_file() and session_path.read_bytes() == stamp:
            session_path.unlink()
        raise
    return "SESSION_PUBLISHED"


def _attended_deployment_authorized() -> bool:
    """Accept one recorded attended packet decision. This does not invent attendance."""

    path = (
        program_data_directory()
        / "swing-trading"
        / "lane2-paper-standing"
        / "attended-deployment-decision.json"
    )
    if path.is_symlink() or not path.is_file():
        return False
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return False
    if type(parsed) is not dict:
        return False
    from swingtrade.alpaca_paper_m13_acceptance import checkout_identity

    identity = checkout_identity()
    return (
        parsed.get("decision") == "OPERATOR_LANE2_MONDAY_PAPER_DEPLOYMENT_PACKET_AUTHORIZED"
        and parsed.get("campaign_id") == "paper-campaign-1"
        and parsed.get("generation") == 2
        and parsed.get("live") == "DENIED"
        and parsed.get("source_commit") == identity.get("commit")
        and parsed.get("source_tree") == identity.get("tree")
        and identity.get("status") == "VERIFIED"
    )


def renew_unattended_session() -> str:
    """Renew the short-lived session under effective standing authority.

    This path never prompts. LIVE remains denied. A current session is not
    moved forward.
    """

    if sys.platform != "win32":
        raise GrantError("RUNTIME_PLATFORM_DENIED")
    from swingtrade.alpaca_paper_standing_authorization import load_standing_authorization

    load_standing_authorization()
    _require_integrated_source()
    root = publication_root()
    _reject_link(root)
    before = _read_commitment(root, session=False)
    _verify_unattended_publication(before)
    _require_restricted(root)
    after = _read_commitment(root, session=False)
    if not _same_publication_bytes(before, after):
        raise GrantError("AUTHORIZATION_NOT_COMMITTED")
    session_path = root / "attended-session.txt"
    incoming = root / "attended-session.txt.incoming"
    _reject_session_substitute(session_path)
    _reject_session_substitute(incoming)
    if incoming.exists():
        raise GrantError("PARTIAL_PUBLICATION")
    if _session_is_current(session_path):
        return "SESSION_ALREADY_CURRENT"
    started = datetime.now(UTC).replace(microsecond=0)
    stamp = started.strftime("%Y-%m-%dT%H:%M:%SZ").encode("ascii") + b"\n"
    _exclusive_replace(incoming, session_path, stamp)
    try:
        grant = authorize_campaign()
        confirm_campaign(grant)
    except GrantError:
        if session_path.is_file() and session_path.read_bytes() == stamp:
            session_path.unlink()
        raise
    return "RUNTIME_SESSION_RENEWED"


def _require_integrated_source() -> None:
    """Refuse a session write until GitHub main contains this checkout."""

    from swingtrade.alpaca_paper_m13_acceptance import artifact_authorization

    authorized = artifact_authorization()
    if authorized != "AUTHORIZED":
        raise GrantError(authorized)


def _verify_unattended_publication(publication: _Commitment) -> None:
    """Verify bundles, seal, generation, signature, and SID without a session file."""

    if PRODUCTION_PUBLIC_MODULUS is None:
        raise GrantError("CAMPAIGN_ANCHOR_ABSENT")
    generation, grant_id = _committed_identity(publication)
    verified = load_verified_campaign(
        publication.campaign,
        publication.revocation,
        PRODUCTION_PUBLIC_MODULUS,
        PRODUCTION_PUBLIC_EXPONENT,
        observed_sid=_observed_sid(),
        now=datetime.now(UTC),
    )
    if verified.grant_id != grant_id or verified.generation != generation:
        raise GrantError("AUTHORIZATION_NOT_COMMITTED")


def _same_publication_bytes(left: _Commitment, right: _Commitment) -> bool:
    return (
        left.campaign == right.campaign
        and left.revocation == right.revocation
        and left.seal == right.seal
        and left.high == right.high
    )


def _session_classification(root: Path) -> str:
    path = root / "attended-session.txt"
    if not path.exists() and not path.is_symlink():
        return "SESSION_UNATTESTED"
    try:
        _reject_session_substitute(path)
        require_attended_session(_session_moment(path.read_bytes()), datetime.now(UTC))
    except GrantError as error:
        return error.reason
    return "CURRENT"


def _session_is_current(path: Path) -> bool:
    if path.is_symlink() or getattr(path, "is_junction", lambda: False)() or not path.is_file():
        return False
    try:
        require_attended_session(_session_moment(path.read_bytes()), datetime.now(UTC))
    except GrantError:
        return False
    return True


def _reject_session_substitute(path: Path) -> None:
    if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
        raise GrantError("PATH_SUBSTITUTE")
    if _is_reparse(path):
        raise GrantError("PATH_SUBSTITUTE")


def _is_reparse(path: Path) -> bool:
    if not path.exists() or sys.platform != "win32":
        return False
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetFileAttributesW.argtypes = (wintypes.LPCWSTR,)
    kernel.GetFileAttributesW.restype = wintypes.DWORD
    attributes = int(kernel.GetFileAttributesW(os.fspath(path)))
    return attributes != 0xFFFFFFFF and bool(attributes & 0x400)


def _exclusive_replace(incoming: Path, destination: Path, payload: bytes) -> None:
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    binary = getattr(os, "O_BINARY", 0)
    flags |= binary
    descriptor = os.open(incoming, flags)
    try:
        os.write(descriptor, payload)
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    os.replace(incoming, destination)
    if destination.read_bytes() != payload:
        raise GrantError("PARTIAL_PUBLICATION")


def require_published(root: Path) -> None:
    """Refuse a partial, substituted, or rolled-back publication.

    Restoring every publication file, including the generation record, is a
    same-user rewrite. ADR-0011 requires that limit to be stated. The files
    are not tamper-proof. An older bundle set with a newer generation record
    is refused. Removing the seal stops a new request. It does not cancel an
    in-flight request or an existing broker order.
    """
    _committed_identity(_read_commitment(root, session=False))


def require_attended_session(started: datetime, now: datetime) -> None:
    """Refuse a session outside the two-hour attended window.

    A local timestamp can be rewritten by the same user. It records the
    claimed start of an attended session. It is not proof of physical presence.
    """
    if (
        type(started) is not datetime
        or started.tzinfo is None
        or started.utcoffset() is None
        or now.tzinfo is None
        or now.utcoffset() is None
        or now < started
    ):
        raise GrantError("SESSION_UNATTESTED")
    if now - started > timedelta(hours=MAX_SESSION_HOURS):
        raise GrantError("SESSION_EXPIRED")


def read_budget_allowed(kind: str, spent: int) -> None:
    """Refuse a read past the campaign ceiling. This does not create a ledger."""
    if kind == "account":
        ceiling = ACCOUNT_GET_CEILING
    elif kind == "broker":
        ceiling = BROKER_GET_CEILING
    else:
        raise GrantError("READ_BUDGET_EXHAUSTED")
    if type(spent) is not int or isinstance(spent, bool) or spent < 0 or spent >= ceiling:
        raise GrantError("READ_BUDGET_EXHAUSTED")


def _client_order_query(path: str, query: str) -> bool:
    """Allow only the one client-order lookup parameter. Every other query is refused."""
    if path != _LOOKUP or "&" in query or "%" in query or "#" in query:
        return False
    key, separator, value = query.partition("=")
    if separator != "=" or key != "client_order_id" or value == "" or not value.isascii():
        return False
    if not value.startswith("lane2") or len(value) > 105:
        return False
    suffix = value[5:]
    if suffix == "" or len(suffix) > 100:
        return False
    return all(character.isalnum() or character in {"-", "_"} for character in suffix)


def _nested_order_query(path: str, query: str) -> bool:
    """Allow only nested=true on one order-id lookup. Every other query is refused."""

    return _order_lookup(path) and query == "nested=true"


def _order_lookup(path: str) -> bool:
    if not path.startswith(_ORDER_PATH) or path == "/v2/orders/":
        return False
    segment = path[len(_ORDER_PATH) :]
    return segment != "" and "/" not in segment and segment != "by_client_order_id"


def _order_mutation(method: str, path: str) -> bool:
    if method == "POST":
        return path == "/v2/orders"
    return method in {"PATCH", "DELETE"} and _order_lookup(path)


def _require_terms(fields: dict[str, object]) -> None:
    if (
        fields.get("campaign_id") != CAMPAIGN_NAME
        or fields.get("host") != PAPER_HOST
        or fields.get("attendance") != "attended"
        or fields.get("account_get_ceiling") != ACCOUNT_GET_CEILING
        or fields.get("broker_get_ceiling") != BROKER_GET_CEILING
        or fields.get("max_qty") != "1"
        or fields.get("max_notional") != "500"
        or fields.get("max_new_per_day") != 3
        or fields.get("max_new_campaign") != 8
        or fields.get("max_replace_per_day") != 4
        or fields.get("max_withdraw_per_day") != 8
        or fields.get("session_hours") != MAX_SESSION_HOURS
        or fields.get("read_paths") != list(READ_PATHS)
        or fields.get("durable_fields") != list(DURABLE_FIELDS)
        or type(fields.get("account_id")) is not str
        or fields.get("account_id") == ""
        or type(fields.get("windows_sid")) is not str
        or type(fields.get("grant_id")) is not str
        or type(fields.get("revocation_generation")) is not int
    ):
        raise GrantError("CAMPAIGN_TERMS_REJECTED")


def _window(activated: str, expires: str, now: datetime) -> None:
    start = _moment(activated)
    stop = _moment(expires)
    if stop <= start or stop - start > timedelta(days=MAX_CAMPAIGN_DAYS):
        raise GrantError("CAMPAIGN_WINDOW_REJECTED")
    if now < start:
        raise GrantError("GRANT_NOT_ACTIVE")
    if now >= stop:
        raise GrantError("GRANT_EXPIRED")


def _moment(value: str) -> datetime:
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        raise GrantError("GRANT_MALFORMED") from None


def _object(payload: bytes) -> dict[str, object]:
    try:
        parsed: Any = json.loads(payload.decode("utf-8"), object_pairs_hook=_pairs)
    except (UnicodeError, json.JSONDecodeError, ValueError):
        raise GrantError("GRANT_MALFORMED") from None
    if type(parsed) is not dict:
        raise GrantError("GRANT_MALFORMED")
    return parsed


def _pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    found: dict[str, object] = {}
    for key, value in pairs:
        if key in found:
            raise ValueError("duplicate")
        found[key] = value
    return found


def _read_exact(path: Path) -> bytes:
    _reject_link(path)
    try:
        payload = path.read_bytes()
    except OSError:
        raise GrantError("CAMPAIGN_NOT_INSTALLED") from None
    if not 0 < len(payload) <= 65536:
        raise GrantError("CAMPAIGN_NOT_INSTALLED")
    return payload


def _reject_link(path: Path) -> None:
    junction = getattr(path, "is_junction", None)
    if path.is_symlink() or (callable(junction) and junction()):
        raise GrantError("PATH_SUBSTITUTE")


def _session_start(root: Path) -> datetime:
    return _session_moment(_read_named(root / "attended-session.txt", "SESSION_UNATTESTED"))


def _session_moment(blob: bytes) -> datetime:
    if blob.endswith(b"\n"):
        blob = blob[:-1]
    try:
        text = blob.decode("ascii")
    except UnicodeError:
        raise GrantError("SESSION_UNATTESTED") from None
    try:
        return _moment(text)
    except GrantError as error:
        if error.reason == "GRANT_MALFORMED":
            raise GrantError("SESSION_UNATTESTED") from None
        raise


def _observed_sid() -> str:
    from swingtrade.alpaca_paper_grant import current_windows_sid

    return current_windows_sid()


_KEYS = (
    "account_get_ceiling",
    "account_id",
    "activated_at",
    "attendance",
    "broker_get_ceiling",
    "campaign_id",
    "durable_fields",
    "expires_at",
    "grant_id",
    "host",
    "max_new_campaign",
    "max_new_per_day",
    "max_notional",
    "max_qty",
    "max_replace_per_day",
    "max_withdraw_per_day",
    "read_paths",
    "revocation_generation",
    "session_hours",
    "windows_sid",
)
