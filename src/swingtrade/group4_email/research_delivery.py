"""HMAC-sealed no-order research records. This is not an execution ticket."""

from __future__ import annotations

import hmac
import json
import os
import sys
from collections.abc import Callable, Mapping
from pathlib import Path

from swingtrade.group4_email.arrival_metadata import (
    ArrivalMetadataRejected,
    ArrivalMetadataStore,
)
from swingtrade.group4_email.signal_candidate import (
    SignalCandidate,
    operator_research_class,
    research_watchlist,
)
from swingtrade.group4_email.signal_eligibility import (
    eligibility_from_acquired,
    forward_intake_poll_armed,
    inspect_acquired_if_enabled,
)
from swingtrade.group4_email.signal_taxonomy import Completeness

RECORD_TYPE = "NO_ORDER_RESEARCH_CANDIDATE"
SCHEMA_VERSION = "lane3.research.1"
RETENTION_SECONDS = 30 * 24 * 60 * 60
MAX_ACTIVE_RECORDS = 2048
STORE_FILE = "research-candidates.json"
SEAL_FILE = "research-candidates.seal"
INSPECT_BANNER = "NO_ORDER_RESEARCH_CANDIDATES"
_SYSTEM_SID = "S-1-5-18"
_ADMIN_SID = "S-1-5-32-544"

_PERSIST_WATCHLIST = frozenset(
    {
        "PARTIAL_SUPPORTED",
        "PAYWALL_PREVIEW",
        "CONFLICTING_EVIDENCE",
        "UNSAFE_BODY",
    }
)
_RECORD_KEYS = (
    "record_id",
    "record_type",
    "schema_version",
    "processed_at_unix",
    "received_date",
    "mentioned_symbols",
    "research_watchlist",
    "operator_research_class",
    "signal_category",
    "completeness",
    "article_access",
    "instrument_confidence",
    "missing_fields",
    "ambiguity",
    "handoff",
    "economic_dispatch",
    "order_intent",
)
_HEX = frozenset("0123456789abcdef")


class ResearchDeliveryRejected(Exception):
    """Fail-closed research-store error. The message is a stable code."""

    def __init__(self, code: str) -> None:
        if type(code) is not str or code == "":
            code = "RESEARCH_DELIVERY_FAILED"
        super().__init__(code)
        self.code = code

    def __str__(self) -> str:
        return self.code


def research_should_persist(candidate: SignalCandidate) -> bool:
    """Return whether a classified candidate is durable research output."""

    watch = research_watchlist(candidate)
    klass = operator_research_class(candidate)
    if klass == "COMPLETE_FOR_HUMAN_REVIEW":
        return True
    return watch in _PERSIST_WATCHLIST


def candidate_from_acquired(message: object) -> SignalCandidate:
    """Project allowlisted classification fields. Private spans are dropped."""

    omitted = str(getattr(message, "completeness", "")) == Completeness.UNSAFE_TO_EXTRACT.value
    return SignalCandidate(
        category=str(getattr(message, "signal_category", "")),
        relevant=bool(getattr(message, "signal_relevant", False)),
        completeness=str(getattr(message, "completeness", "")),
        evidence_basis=str(getattr(message, "evidence_basis", "")),
        rfc_recognized=bool(getattr(message, "rfc_recognized", False)),
        source_authentication=str(getattr(message, "source_authentication", "")),
        symbol=str(getattr(message, "extracted_symbol", "")),
        asset_class="",
        direction="",
        entry_text="",
        stop_text="",
        target_text="",
        timing_text="",
        missing_fields=tuple(getattr(message, "missing_fields", ())),
        candidate_id="",
        trade_horizon=str(getattr(message, "trade_horizon", "")),
        content_role=str(getattr(message, "content_role", "")),
        mime_bytes=0,
        visible_text_bytes=0,
        omitted=omitted,
        omit_reason=str(getattr(message, "omit_reason", "")) if omitted else "",
        supporting_spans=(),
        receipt_id="UNAVAILABLE",
        timing_resolution=str(getattr(message, "timing_resolution", "ABSENT")),
        ambiguity=str(getattr(message, "ambiguity", "")),
        mentioned_symbols=tuple(getattr(message, "mentioned_symbols", ())),
        validated_instrument=str(getattr(message, "validated_instrument", "")),
        trade_instrument="",
        instrument_confidence=str(getattr(message, "instrument_confidence", "NONE")),
        instrument_evidence="",
        article_access=str(getattr(message, "article_access", "")),
        auth_trust_limitation=str(getattr(message, "auth_trust_limitation", "")),
    )


class ResearchCandidateStore:
    """HMAC-sealed local records. Provider identities are not stored."""

    def __init__(
        self,
        directory: Path,
        key: bytes,
        *,
        now: Callable[[], int],
        protect: Callable[[Path], None] | None = None,
    ) -> None:
        if not isinstance(directory, Path) or not directory.is_absolute():
            raise ResearchDeliveryRejected("RESEARCH_STORE_MALFORMED")
        if type(key) is not bytes or len(key) < 32:
            raise ResearchDeliveryRejected("RESEARCH_DELIVERY_FAILED")
        if not callable(now):
            raise ResearchDeliveryRejected("RESEARCH_DELIVERY_FAILED")
        self._path = directory / STORE_FILE
        self._seal = directory / SEAL_FILE
        self._tmp = self._path.with_name(self._path.name + ".tmp")
        self._key = key
        self._now = now
        self._protect = protect
        self._arrival = ArrivalMetadataStore(
            directory, key, now=now, protect=protect
        )

    def deliver(self, message: object) -> str:
        """Persist one eligible candidate. Idempotent. Not a checkpoint."""

        replay = bool(getattr(message, "duplicate", False))
        if forward_intake_poll_armed() and not replay:
            digest = getattr(message, "content_digest", "")
            if type(digest) is str and len(digest) == 64 and not (set(digest) - _HEX):
                replay = len(self.records_matching_digest(digest)) > 0
        try:
            self._arrival.record(message)
        except ArrivalMetadataRejected as rejected:
            raise ResearchDeliveryRejected(rejected.code) from rejected
        packet = inspect_acquired_if_enabled(message, replay=replay)
        if packet is not None:
            from swingtrade.statsedge_authenticated_handoff import (
                HandoffRejected,
                publish_from_acquired,
            )

            try:
                publish_from_acquired(
                    eligibility_from_acquired(message), message=message
                )
            except HandoffRejected as rejected:
                raise ResearchDeliveryRejected(rejected.code) from rejected
        if replay or bool(getattr(message, "duplicate", False)):
            return "SKIPPED"
        candidate = candidate_from_acquired(message)
        if not research_should_persist(candidate):
            return "SKIPPED"
        digest = getattr(message, "content_digest", "")
        if type(digest) is not str or len(digest) != 64 or set(digest) - _HEX:
            raise ResearchDeliveryRejected("RESEARCH_DELIVERY_FAILED")
        record = self._record(candidate, digest, str(getattr(message, "received_at", "")))
        self._upsert(record)
        return "DELIVERED"

    def records_matching_digest(self, digest: str) -> tuple[dict[str, object], ...]:
        """Return stored rows whose HMAC identity includes this in-memory digest.

        The digest is not persisted. Ticker and received-date guesses are not used.
        """

        if type(digest) is not str or len(digest) != 64 or set(digest) - _HEX:
            raise ResearchDeliveryRejected("RESEARCH_DELIVERY_FAILED")
        self._recover_tmp()
        records, _purged = self._load()
        matched = [item for item in records if _identity_matches(self._key, item, digest)]
        return tuple(matched)

    def supersede_matched(self, message: object) -> str:
        """Replace exactly one HMAC-correlated row. Retention start is preserved."""

        if bool(getattr(message, "duplicate", False)):
            raise ResearchDeliveryRejected("RESEARCH_CORRECTION_REFUSED")
        candidate = candidate_from_acquired(message)
        if not research_should_persist(candidate):
            raise ResearchDeliveryRejected("RESEARCH_CORRECTION_REFUSED")
        digest = getattr(message, "content_digest", "")
        if type(digest) is not str or len(digest) != 64 or set(digest) - _HEX:
            raise ResearchDeliveryRejected("RESEARCH_DELIVERY_FAILED")
        replacement = self._record(
            candidate, digest, str(getattr(message, "received_at", ""))
        )
        self._recover_tmp()
        records, purged = self._load()
        indexes = [
            index
            for index, item in enumerate(records)
            if _identity_matches(self._key, item, digest)
        ]
        if len(indexes) != 1:
            raise ResearchDeliveryRejected("RESEARCH_CORRECTION_REFUSED")
        index = indexes[0]
        prior = records[index]
        processed = prior.get("processed_at_unix")
        received = prior.get("received_date")
        if type(processed) is not int:
            raise ResearchDeliveryRejected("RESEARCH_STORE_TAMPERED")
        if type(received) is not str:
            raise ResearchDeliveryRejected("RESEARCH_STORE_TAMPERED")
        replacement["processed_at_unix"] = processed
        replacement["received_date"] = received
        self._reject_private(replacement)
        if replacement["record_id"] == prior["record_id"]:
            return "UNCHANGED"
        unrelated_before = [
            json.dumps(item, separators=(",", ":"))
            for i, item in enumerate(records)
            if i != index
        ]
        updated = list(records)
        updated[index] = replacement
        self._save(updated, purged)
        loaded, _unused = self._load()
        identities = [item.get("record_id") for item in loaded]
        if identities.count(replacement["record_id"]) != 1:
            raise ResearchDeliveryRejected("RESEARCH_DELIVERY_FAILED")
        if prior["record_id"] in identities:
            raise ResearchDeliveryRejected("RESEARCH_DELIVERY_FAILED")
        unrelated_after = [
            json.dumps(item, separators=(",", ":"))
            for item in loaded
            if item.get("record_id") != replacement["record_id"]
        ]
        if unrelated_after != unrelated_before:
            raise ResearchDeliveryRejected("RESEARCH_DELIVERY_FAILED")
        return "SUPERSEDED"

    def inspect(self) -> str:
        """Render allowlisted records. Private email content is refused."""

        active, purged, removed = self.maintain()
        lines = [
            INSPECT_BANNER,
            "economic_dispatch=False",
            "order_intent=NONE",
            f"active_count={len(active)}",
            f"expired_removed={removed}",
            f"expired_purged={purged}",
            f"retention_seconds={RETENTION_SECONDS}",
            f"capacity={MAX_ACTIVE_RECORDS}",
        ]
        current = self._now()
        for index, item in enumerate(active, start=1):
            age = current - int(item["processed_at_unix"])
            symbols = ",".join(item["mentioned_symbols"]) or "NONE"
            missing = ",".join(item["missing_fields"]) or "NONE"
            lines.extend(
                [
                    f"item={index}",
                    f"record_id={item['record_id']}",
                    f"processed_at_unix={item['processed_at_unix']}",
                    f"age_seconds={age}",
                    f"received_date={item['received_date'] or 'NONE'}",
                    f"mentioned_symbols={symbols}",
                    f"research_watchlist={item['research_watchlist']}",
                    f"operator_research_class={item['operator_research_class']}",
                    f"signal_category={item['signal_category']}",
                    f"completeness={item['completeness']}",
                    f"article_access={item['article_access']}",
                    f"instrument_confidence={item['instrument_confidence']}",
                    f"missing={missing}",
                    f"ambiguity={item['ambiguity'] or 'NONE'}",
                    f"handoff={'yes' if item['handoff'] else 'no'}",
                    "order_intent=NONE",
                ]
            )
        lines.append(INSPECT_BANNER)
        return "\n".join(lines)

    def maintain(self) -> tuple[list[dict[str, object]], int, int]:
        """Physically purge expired rows. This is not a provider call."""

        try:
            self._arrival.maintain()
        except ArrivalMetadataRejected as rejected:
            raise ResearchDeliveryRejected(rejected.code) from rejected
        self._recover_tmp()
        records, purged = self._load()
        current = self._now()
        kept: list[dict[str, object]] = []
        expired = 0
        for item in records:
            processed = item.get("processed_at_unix")
            if type(processed) is not int:
                raise ResearchDeliveryRejected("RESEARCH_STORE_TAMPERED")
            if current - processed > RETENTION_SECONDS:
                expired += 1
                continue
            kept.append(item)
        if expired:
            try:
                self._save(kept, purged + expired)
            except ResearchDeliveryRejected:
                raise ResearchDeliveryRejected("RESEARCH_RETENTION_FAILED") from None
            loaded, purged = self._load()
            if len(loaded) != len(kept):
                raise ResearchDeliveryRejected("RESEARCH_RETENTION_FAILED")
            if any(current - int(item["processed_at_unix"]) > RETENTION_SECONDS for item in loaded):
                raise ResearchDeliveryRejected("RESEARCH_RETENTION_FAILED")
        elif self._path.is_file():
            self._ensure_seal()
        return kept, purged, expired

    def _record(
        self, candidate: SignalCandidate, digest: str, received_at: str
    ) -> dict[str, object]:
        watch = research_watchlist(candidate)
        klass = operator_research_class(candidate)
        symbols = list(candidate.mentioned_symbols)
        payload = {
            "article_access": candidate.article_access,
            "completeness": candidate.completeness,
            "content_digest": digest,
            "mentioned_symbols": symbols,
            "operator_research_class": klass,
            "research_watchlist": watch,
            "signal_category": candidate.category,
            "ambiguity": candidate.ambiguity,
        }
        record_id = hmac.new(self._key, _canonical(payload), "sha256").hexdigest()
        handoff = klass == "COMPLETE_FOR_HUMAN_REVIEW"
        record: dict[str, object] = {
            "record_id": record_id,
            "record_type": RECORD_TYPE,
            "schema_version": SCHEMA_VERSION,
            "processed_at_unix": self._now(),
            "received_date": _coarsen_date(received_at),
            "mentioned_symbols": symbols,
            "research_watchlist": watch,
            "operator_research_class": klass,
            "signal_category": candidate.category,
            "completeness": candidate.completeness,
            "article_access": candidate.article_access,
            "instrument_confidence": candidate.instrument_confidence,
            "missing_fields": list(candidate.missing_fields),
            "ambiguity": candidate.ambiguity,
            "handoff": handoff,
            "economic_dispatch": False,
            "order_intent": "NONE",
        }
        self._reject_private(record)
        return record

    def _upsert(self, record: dict[str, object]) -> None:
        self._recover_tmp()
        records, purged = self._load()
        current = self._now()
        kept: list[dict[str, object]] = []
        expired = 0
        for item in records:
            processed = item.get("processed_at_unix")
            if type(processed) is not int:
                raise ResearchDeliveryRejected("RESEARCH_STORE_TAMPERED")
            if current - processed > RETENTION_SECONDS:
                expired += 1
                continue
            kept.append(item)
        identity = record["record_id"]
        if any(item.get("record_id") == identity for item in kept):
            self._save(kept, purged + expired)
            loaded, _unused = self._load()
            if not any(item.get("record_id") == identity for item in loaded):
                raise ResearchDeliveryRejected("RESEARCH_DELIVERY_FAILED")
            return
        if len(kept) >= MAX_ACTIVE_RECORDS:
            raise ResearchDeliveryRejected("RESEARCH_STORE_CAPACITY_EXHAUSTED")
        kept.append(record)
        self._save(kept, purged + expired)
        loaded, _unused = self._load()
        if not any(item.get("record_id") == identity for item in loaded):
            raise ResearchDeliveryRejected("RESEARCH_DELIVERY_FAILED")

    def _load(self) -> tuple[list[dict[str, object]], int]:
        if not self._path.is_file():
            if self._seal.is_file():
                raise ResearchDeliveryRejected("RESEARCH_STORE_MISSING")
            return [], 0
        document = self._read_sealed(self._path)
        rows = document.get("records")
        purged = document.get("purged_expired")
        if type(rows) is not list or type(purged) is not int or purged < 0:
            raise ResearchDeliveryRejected("RESEARCH_STORE_TAMPERED")
        records: list[dict[str, object]] = []
        for item in rows:
            if type(item) is not dict or tuple(item) != _RECORD_KEYS:
                raise ResearchDeliveryRejected("RESEARCH_STORE_TAMPERED")
            self._reject_private(item)
            records.append(item)
        return records, purged

    def _save(self, records: list[dict[str, object]], purged: int) -> None:
        document = {"purged_expired": purged, "records": records, "version": 1}
        digest = hmac.new(self._key, _canonical(document), "sha256").hexdigest()
        payload = json.dumps({"document": document, "mac": digest}, separators=(",", ":"))
        self._reject_private_text(payload)
        self._atomic_publish(self._path, payload)
        self._write_seal()

    def _recover_tmp(self) -> None:
        if self._path.is_file() or not self._tmp.is_file():
            return
        try:
            document = self._read_sealed(self._tmp)
        except ResearchDeliveryRejected:
            try:
                self._tmp.unlink()
            except OSError:
                raise ResearchDeliveryRejected("RESEARCH_DELIVERY_FAILED") from None
            return
        rows = document.get("records")
        if type(rows) is not list:
            try:
                self._tmp.unlink()
            except OSError:
                raise ResearchDeliveryRejected("RESEARCH_DELIVERY_FAILED") from None
            return
        try:
            self._apply_protect(self._tmp)
            os.replace(self._tmp, self._path)
            self._apply_protect(self._path)
            self._write_seal()
        except OSError:
            raise ResearchDeliveryRejected("RESEARCH_DELIVERY_FAILED") from None

    def _read_sealed(self, path: Path) -> dict[str, object]:
        try:
            parsed = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            raise ResearchDeliveryRejected("RESEARCH_STORE_TAMPERED") from None
        if type(parsed) is not dict or set(parsed) != {"document", "mac"}:
            raise ResearchDeliveryRejected("RESEARCH_STORE_TAMPERED")
        document = parsed.get("document")
        mac = parsed.get("mac")
        if type(document) is not dict or type(mac) is not str:
            raise ResearchDeliveryRejected("RESEARCH_STORE_TAMPERED")
        expected = hmac.new(self._key, _canonical(document), "sha256").hexdigest()
        if not hmac.compare_digest(mac, expected):
            raise ResearchDeliveryRejected("RESEARCH_STORE_TAMPERED")
        return document

    def _atomic_publish(self, path: Path, payload: str) -> None:
        parent = path.parent
        temporary = path.with_name(path.name + ".tmp")
        try:
            parent.mkdir(parents=True, exist_ok=True)
            self._apply_protect(parent)
            if temporary.is_file():
                temporary.unlink()
            handle = os.open(str(temporary), os.O_WRONLY | os.O_CREAT | os.O_EXCL)
            os.close(handle)
            self._apply_protect(temporary)
            temporary.write_text(payload, encoding="utf-8", newline="\n")
            self._apply_protect(temporary)
            os.replace(temporary, path)
            self._apply_protect(path)
        except OSError:
            raise ResearchDeliveryRejected("RESEARCH_DELIVERY_FAILED") from None

    def _write_seal(self) -> None:
        document = {"kind": "NO_ORDER_RESEARCH_SEAL", "schema_version": SCHEMA_VERSION}
        digest = hmac.new(self._key, _canonical(document), "sha256").hexdigest()
        payload = json.dumps({"document": document, "mac": digest}, separators=(",", ":"))
        self._reject_private_text(payload)
        self._atomic_publish(self._seal, payload)

    def _ensure_seal(self) -> None:
        if self._seal.is_file():
            document = self._read_sealed(self._seal)
            if document.get("kind") != "NO_ORDER_RESEARCH_SEAL":
                raise ResearchDeliveryRejected("RESEARCH_STORE_TAMPERED")
            return
        self._write_seal()

    def _apply_protect(self, path: Path) -> None:
        if self._protect is not None:
            self._protect(path)

    def _reject_private(self, record: Mapping[str, object]) -> None:
        text = json.dumps(record, separators=(",", ":"))
        self._reject_private_text(text)
        if record.get("economic_dispatch") is not False:
            raise ResearchDeliveryRejected("RESEARCH_STORE_MALFORMED")
        if record.get("order_intent") != "NONE":
            raise ResearchDeliveryRejected("RESEARCH_STORE_MALFORMED")
        if record.get("record_type") != RECORD_TYPE:
            raise ResearchDeliveryRejected("RESEARCH_STORE_MALFORMED")

    def _reject_private_text(self, text: str) -> None:
        lowered = text.lower()
        if "content_digest" in lowered:
            raise ResearchDeliveryRejected("RESEARCH_STORE_MALFORMED")
        if "@" in text:
            raise ResearchDeliveryRejected("RESEARCH_STORE_MALFORMED")
        for banned in ("refresh-token", "page_token", "supporting_span"):
            if banned in lowered:
                raise ResearchDeliveryRejected("RESEARCH_STORE_MALFORMED")


def protect_user_file(
    path: Path,
    invoke: Callable[[list[str]], int] | None = None,
    account: Callable[[], str] | None = None,
) -> None:
    """Restrict a file or directory to the current Windows user. Fail closed."""

    if invoke is None and sys.platform != "win32":
        return
    if not isinstance(path, Path) or path.is_symlink():
        raise ResearchDeliveryRejected("RESEARCH_ACL_REJECTED")
    if not path.is_file() and not path.is_dir():
        raise ResearchDeliveryRejected("RESEARCH_ACL_REJECTED")
    sid = (account or _current_user_sid)()
    if type(sid) is not str or not sid.startswith("S-1-5-"):
        raise ResearchDeliveryRejected("RESEARCH_ACL_REJECTED")
    runner = invoke or _run_acl
    inherited = "(OI)(CI)" if path.is_dir() else ""
    user_grant = f"*{sid}:{inherited}(F)"
    system_grant = f"*{_SYSTEM_SID}:{inherited}(F)"
    admin_grant = f"*{_ADMIN_SID}:{inherited}(F)"
    required = [
        ["icacls", str(path), "/inheritance:r"],
        ["icacls", str(path), "/grant:r", user_grant],
        ["icacls", str(path), "/grant:r", system_grant],
        ["icacls", str(path), "/grant:r", admin_grant],
        ["icacls", str(path), "/setowner", f"*{sid}"],
    ]
    for argv in required:
        if runner(argv) != 0:
            raise ResearchDeliveryRejected("RESEARCH_ACL_REJECTED")
    for principal in ("Everyone", "BUILTIN\\Users", "NT AUTHORITY\\Authenticated Users"):
        runner(["icacls", str(path), "/remove:g", principal])
    if invoke is None:
        listing = _acl_text(path)
        if _acl_disallowed(listing, sid):
            raise ResearchDeliveryRejected("RESEARCH_ACL_REJECTED")


def _acl_disallowed(listing: str, sid: str) -> bool:
    lowered = listing.lower()
    if "everyone" in lowered or "authenticated users" in lowered:
        return True
    if "builtin\\users" in lowered:
        return True
    account = _account_name().lower()
    for raw in listing.splitlines():
        line = raw.strip().lower()
        if ":(" not in line or "successfully processed" in line:
            continue
        allowed = (
            sid.lower() in line
            or _SYSTEM_SID.lower() in line
            or _ADMIN_SID.lower() in line
            or "nt authority\\system" in line
            or "builtin\\administrators" in line
            or (account != "" and account in line)
        )
        if not allowed:
            return True
    return False


def _account_name() -> str:
    try:
        import getpass

        value = getpass.getuser()
    except Exception:
        return ""
    if type(value) is not str:
        return ""
    return value


def _current_user_sid() -> str:
    import ctypes
    from ctypes import wintypes

    if sys.platform != "win32":
        raise ResearchDeliveryRejected("RESEARCH_ACL_REJECTED")

    class _SidAndAttributes(ctypes.Structure):
        _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", wintypes.DWORD)]

    class _TokenUser(ctypes.Structure):
        _fields_ = [("User", _SidAndAttributes)]

    token_query = 0x0008
    token_user = 1
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    open_token = advapi32.OpenProcessToken
    open_token.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    open_token.restype = wintypes.BOOL
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    convert = advapi32.ConvertSidToStringSidW
    convert.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    convert.restype = wintypes.BOOL
    token = wintypes.HANDLE()
    value: str | None = None
    if not open_token(kernel32.GetCurrentProcess(), token_query, ctypes.byref(token)):
        raise ResearchDeliveryRejected("RESEARCH_ACL_REJECTED")
    try:
        size = wintypes.DWORD()
        advapi32.GetTokenInformation(token, token_user, None, 0, ctypes.byref(size))
        if size.value < ctypes.sizeof(_TokenUser):
            raise ResearchDeliveryRejected("RESEARCH_ACL_REJECTED")
        buffer = ctypes.create_string_buffer(size.value)
        if not advapi32.GetTokenInformation(token, token_user, buffer, size, ctypes.byref(size)):
            raise ResearchDeliveryRejected("RESEARCH_ACL_REJECTED")
        sid = ctypes.cast(buffer, ctypes.POINTER(_TokenUser)).contents.User.Sid
        rendered = wintypes.LPWSTR()
        if not convert(sid, ctypes.byref(rendered)):
            raise ResearchDeliveryRejected("RESEARCH_ACL_REJECTED")
        try:
            value = rendered.value
        finally:
            kernel32.LocalFree(rendered)
    finally:
        kernel32.CloseHandle(token)
    if type(value) is not str or not value.startswith("S-1-5-"):
        raise ResearchDeliveryRejected("RESEARCH_ACL_REJECTED")
    return value


def _run_acl(argv: list[str]) -> int:
    import subprocess

    completed = subprocess.run(argv, capture_output=True, timeout=10, check=False)
    return int(completed.returncode)


def _acl_text(path: Path) -> str:
    import subprocess

    completed = subprocess.run(
        ["icacls", str(path)],
        capture_output=True,
        timeout=10,
        check=False,
        text=True,
    )
    return completed.stdout or ""


def _canonical(document: Mapping[str, object]) -> bytes:
    return json.dumps(document, separators=(",", ":"), sort_keys=True).encode("utf-8")


def _identity_matches(key: bytes, record: Mapping[str, object], digest: str) -> bool:
    stored = record.get("record_id")
    if type(stored) is not str:
        return False
    payload = {
        "article_access": record.get("article_access"),
        "ambiguity": record.get("ambiguity"),
        "completeness": record.get("completeness"),
        "content_digest": digest,
        "mentioned_symbols": record.get("mentioned_symbols"),
        "operator_research_class": record.get("operator_research_class"),
        "research_watchlist": record.get("research_watchlist"),
        "signal_category": record.get("signal_category"),
    }
    computed = hmac.new(key, _canonical(payload), "sha256").hexdigest()
    return hmac.compare_digest(computed, stored)


def _coarsen_date(value: str) -> str:
    if type(value) is not str or len(value) < 10:
        return ""
    stamp = value[:10]
    if stamp[4] != "-" or stamp[7] != "-":
        return ""
    if not stamp.replace("-", "").isdigit():
        return ""
    return stamp
