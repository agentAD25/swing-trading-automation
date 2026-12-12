"""HMAC-sealed no-order research records. This is not an execution ticket."""

from __future__ import annotations

import hmac
import json
import os
import sys
from collections.abc import Callable, Mapping
from pathlib import Path

from swingtrade.group4_email.signal_candidate import (
    SignalCandidate,
    operator_research_class,
    research_watchlist,
)
from swingtrade.group4_email.signal_taxonomy import Completeness

RECORD_TYPE = "NO_ORDER_RESEARCH_CANDIDATE"
SCHEMA_VERSION = "lane3.research.1"
RETENTION_SECONDS = 30 * 24 * 60 * 60
MAX_ACTIVE_RECORDS = 2048
STORE_FILE = "research-candidates.json"
INSPECT_BANNER = "NO_ORDER_RESEARCH_CANDIDATES"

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
        self._key = key
        self._now = now
        self._protect = protect

    def deliver(self, message: object) -> str:
        """Persist one eligible candidate. Idempotent. Not a checkpoint."""

        if bool(getattr(message, "duplicate", False)):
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

    def inspect(self) -> str:
        """Render allowlisted records. Private email content is refused."""

        current = self._now()
        records, purged = self._load()
        active = [
            item
            for item in records
            if current - int(item["processed_at_unix"]) <= RETENTION_SECONDS
        ]
        lines = [
            INSPECT_BANNER,
            "economic_dispatch=False",
            "order_intent=NONE",
            f"active_count={len(active)}",
            f"expired_purged={purged}",
            f"retention_seconds={RETENTION_SECONDS}",
            f"capacity={MAX_ACTIVE_RECORDS}",
        ]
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
            return [], 0
        try:
            parsed = json.loads(self._path.read_text(encoding="utf-8"))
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
        temporary = self._path.with_name(self._path.name + ".tmp")
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(payload, encoding="utf-8", newline="\n")
            os.replace(temporary, self._path)
        except OSError:
            raise ResearchDeliveryRejected("RESEARCH_DELIVERY_FAILED") from None
        if self._protect is not None:
            self._protect(self._path)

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
    """Restrict the file to the current Windows user. Fail closed on error."""

    if invoke is None and sys.platform != "win32":
        return
    if not isinstance(path, Path) or not path.is_file():
        raise ResearchDeliveryRejected("RESEARCH_ACL_REJECTED")
    sid = (account or _current_user_sid)()
    if type(sid) is not str or not sid.startswith("S-1-5-"):
        raise ResearchDeliveryRejected("RESEARCH_ACL_REJECTED")
    runner = invoke or _run_acl
    grant = ["icacls", str(path), "/inheritance:r", "/grant:r", f"*{sid}:(F)"]
    owner = ["icacls", str(path), "/setowner", f"*{sid}"]
    if runner(grant) != 0 or runner(owner) != 0:
        raise ResearchDeliveryRejected("RESEARCH_ACL_REJECTED")
    if invoke is None:
        listing = _acl_text(path).lower()
        if "everyone" in listing or "authenticated users" in listing:
            raise ResearchDeliveryRejected("RESEARCH_ACL_REJECTED")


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


def _coarsen_date(value: str) -> str:
    if type(value) is not str or len(value) < 10:
        return ""
    stamp = value[:10]
    if stamp[4] != "-" or stamp[7] != "-":
        return ""
    if not stamp.replace("-", "").isdigit():
        return ""
    return stamp
