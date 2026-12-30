"""HMAC-sealed StatsEdge arrival metadata. This is not an execution ticket."""

from __future__ import annotations

import hmac
import json
import os
import re
from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from swingtrade.group4_email.signal_candidate import (
    SignalCandidate,
    operator_research_class,
)
from swingtrade.group4_email.signal_taxonomy import Completeness, SignalCategory

RECORD_TYPE = "NO_ORDER_ARRIVAL_METADATA"
GAP_RECORD_TYPE = "NO_ORDER_ARRIVAL_GAP"
SCHEMA_VERSION = "lane3.arrival.1"
RETENTION_SECONDS = 90 * 24 * 60 * 60
MAX_ACTIVE_RECORDS = 4096
MAX_GAP_RECORDS = 256
STORE_FILE = "arrival-metadata.json"
SEAL_FILE = "arrival-metadata.seal"
GAP_FILE = "arrival-metadata.gap.json"
STATUS_RECORDED = "RECORDED"
STATUS_SKIPPED = "SKIPPED"
STATUS_GAPPED = "GAPPED"
GAP_KIND = "TELEMETRY_GAP"
EASTERN = ZoneInfo("America/New_York")
PRESENCE_PRESENT = "PRESENT"
PRESENCE_ABSENT = "ABSENT"
PRESENCE_UNOBSERVED = "UNOBSERVED"
ARRIVAL_GMAIL_INTERNAL = "GMAIL_INTERNAL_DATE"
ARRIVAL_UNOBSERVED = "UNOBSERVED"
SUBJECT_EVENING_NOTE = "EVENING_NOTE"
SUBJECT_INTRADAY_ALERT = "INTRADAY_ALERT"
SUBJECT_OTHER = "OTHER"
SUBJECT_UNKNOWN = "UNKNOWN"
AMENDMENT_AMENDED = "AMENDED"
AMENDMENT_NOT_AMENDED = "NOT_AMENDED"
AMENDMENT_UNOBSERVED = "UNOBSERVED"
WEEKDAYS = (
    "MONDAY",
    "TUESDAY",
    "WEDNESDAY",
    "THURSDAY",
    "FRIDAY",
    "SATURDAY",
    "SUNDAY",
)
_RECORD_KEYS = (
    "record_id",
    "record_type",
    "schema_version",
    "parser_version",
    "processed_at_unix",
    "internal_arrival_unix",
    "arrival_eastern",
    "arrival_weekday",
    "arrival_source",
    "subject_class",
    "trade_idea_class",
    "entry",
    "stop",
    "target",
    "amendment",
    "economic_dispatch",
    "order_intent",
)
_HEX = frozenset("0123456789abcdef")
_EASTERN_STAMP = re.compile(
    r"^(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2}) (EST|EDT)$"
)
_EVENING_NOTE = re.compile(r"(?i)\bevening\s+note\b")
_INTRADAY_ALERT = re.compile(r"(?i)\bintraday\s+alert\b")
_GAP_KEYS = (
    "record_type",
    "schema_version",
    "processed_at_unix",
    "code",
    "gap_kind",
    "persisted",
    "economic_dispatch",
    "order_intent",
)
_BANNED = (
    "content_digest",
    "refresh-token",
    "page_token",
    "supporting_span",
    "subject=",
    "http://",
    "https://",
)
_ALLOWED_GAP_CODES = frozenset(
    {
        "ARRIVAL_METADATA_FAILED",
        "ARRIVAL_STORE_MALFORMED",
        "ARRIVAL_STORE_TAMPERED",
        "ARRIVAL_STORE_MISSING",
        "ARRIVAL_STORE_CAPACITY_EXHAUSTED",
        "ARRIVAL_RETENTION_FAILED",
        "ARRIVAL_GAP_STORE_TAMPERED",
    }
)


class ArrivalMetadataRejected(Exception):
    """Fail-closed arrival-metadata error. The message is a stable code."""

    def __init__(self, code: str) -> None:
        if type(code) is not str or code == "":
            code = "ARRIVAL_METADATA_FAILED"
        super().__init__(code)
        self.code = code

    def __str__(self) -> str:
        return self.code


def classify_subject_class(subject: str) -> str:
    """Map an in-memory subject to a coarse class. The subject is not stored."""

    if type(subject) is not str:
        return SUBJECT_UNKNOWN
    text = subject.strip()
    if text == "":
        return SUBJECT_UNKNOWN
    if _EVENING_NOTE.search(text) is not None:
        return SUBJECT_EVENING_NOTE
    if _INTRADAY_ALERT.search(text) is not None:
        return SUBJECT_INTRADAY_ALERT
    return SUBJECT_OTHER


def parse_gmail_internal_arrival(received_at: str) -> tuple[int | None, str, str, str]:
    """Return unix, eastern stamp, weekday, and source from a Gmail internal stamp.

    Header Date strings and empty values are UNOBSERVED. Values are not invented.
    """

    if type(received_at) is not str:
        return None, "", "UNOBSERVED", ARRIVAL_UNOBSERVED
    matched = _EASTERN_STAMP.fullmatch(received_at.strip())
    if matched is None:
        return None, "", "UNOBSERVED", ARRIVAL_UNOBSERVED
    local = datetime.strptime(
        f"{matched.group(1)} {matched.group(2)}", "%Y-%m-%d %H:%M:%S"
    )
    zone_name = matched.group(3)
    for fold in (0, 1):
        aware = local.replace(tzinfo=EASTERN, fold=fold)
        if aware.tzname() != zone_name:
            continue
        eastern = aware.strftime("%Y-%m-%d %H:%M:%S %Z")
        if eastern != received_at.strip():
            continue
        weekday = WEEKDAYS[aware.weekday()]
        return int(aware.timestamp()), eastern, weekday, ARRIVAL_GMAIL_INTERNAL
    return None, "", "UNOBSERVED", ARRIVAL_UNOBSERVED


def _presence(observed: bool, value: object) -> str:
    if not observed:
        return PRESENCE_UNOBSERVED
    if type(value) is not str:
        return PRESENCE_UNOBSERVED
    if value.strip() == "":
        return PRESENCE_ABSENT
    return PRESENCE_PRESENT


def _amendment(observed: bool, category: object) -> str:
    if not observed or type(category) is not str or category == "":
        return AMENDMENT_UNOBSERVED
    if category == SignalCategory.AMENDMENT_OR_CANCELLATION.value:
        return AMENDMENT_AMENDED
    return AMENDMENT_NOT_AMENDED


def _trade_idea_class(observed: bool, candidate: SignalCandidate) -> str:
    if not observed:
        return "UNOBSERVED"
    klass = operator_research_class(candidate)
    if type(klass) is not str or klass == "":
        return "UNOBSERVED"
    return klass


class ArrivalMetadataStore:
    """HMAC-sealed arrival rows. Provider identities and bodies are not stored."""

    def __init__(
        self,
        directory: Path,
        key: bytes,
        *,
        now: Callable[[], int],
        protect: Callable[[Path], None] | None = None,
    ) -> None:
        if not isinstance(directory, Path) or not directory.is_absolute():
            raise ArrivalMetadataRejected("ARRIVAL_STORE_MALFORMED")
        if type(key) is not bytes or len(key) < 32:
            raise ArrivalMetadataRejected("ARRIVAL_METADATA_FAILED")
        if not callable(now):
            raise ArrivalMetadataRejected("ARRIVAL_METADATA_FAILED")
        self._path = directory / STORE_FILE
        self._seal = directory / SEAL_FILE
        self._tmp = self._path.with_name(self._path.name + ".tmp")
        self._gap_path = directory / GAP_FILE
        self._key = key
        self._now = now
        self._protect = protect
        self._local_gaps: list[dict[str, object]] = []

    def observe(self, message: object) -> str:
        """Best-effort record. Isolated failures become telemetry gaps."""

        try:
            return self.record(message)
        except ArrivalMetadataRejected as rejected:
            self._note_gap(rejected.code)
            return STATUS_GAPPED

    def observe_maintain(self) -> str:
        """Best-effort retention. Isolated failures become telemetry gaps."""

        try:
            self.maintain()
            return "OK"
        except ArrivalMetadataRejected as rejected:
            self._note_gap(rejected.code)
            return STATUS_GAPPED

    def gaps(self) -> tuple[dict[str, object], ...]:
        """Return gap rows. A damaged gap file is left in place."""

        loaded = self._load_gaps_best_effort()
        merged = list(loaded)
        seen = {
            (item.get("processed_at_unix"), item.get("code"))
            for item in merged
            if type(item) is dict
        }
        for item in self._local_gaps:
            identity = (item.get("processed_at_unix"), item.get("code"))
            if identity in seen:
                continue
            merged.append(item)
            seen.add(identity)
        return tuple(merged)

    def record(self, message: object) -> str:
        """Persist one acquired-message row. Idempotent. Not a checkpoint."""

        if bool(getattr(message, "duplicate", False)):
            return STATUS_SKIPPED
        digest = getattr(message, "content_digest", "")
        if type(digest) is not str or len(digest) != 64 or set(digest) - _HEX:
            return STATUS_SKIPPED
        record = self._record(message, digest)
        self._upsert(record)
        return STATUS_RECORDED

    def maintain(self) -> tuple[list[dict[str, object]], int, int]:
        """Physically purge expired rows. This is not a provider call."""

        self._recover_tmp()
        records, purged = self._load()
        current = self._now()
        kept: list[dict[str, object]] = []
        expired = 0
        for item in records:
            processed = item.get("processed_at_unix")
            if type(processed) is not int:
                raise ArrivalMetadataRejected("ARRIVAL_STORE_TAMPERED")
            if current - processed > RETENTION_SECONDS:
                expired += 1
                continue
            kept.append(item)
        if expired:
            try:
                self._save(kept, purged + expired)
            except ArrivalMetadataRejected:
                raise ArrivalMetadataRejected("ARRIVAL_RETENTION_FAILED") from None
            loaded, purged = self._load()
            if len(loaded) != len(kept):
                raise ArrivalMetadataRejected("ARRIVAL_RETENTION_FAILED")
            for item in loaded:
                processed = item.get("processed_at_unix")
                if type(processed) is not int or current - processed > RETENTION_SECONDS:
                    raise ArrivalMetadataRejected("ARRIVAL_RETENTION_FAILED")
        elif self._path.is_file():
            self._ensure_seal()
        return kept, purged, expired

    def records(self) -> tuple[dict[str, object], ...]:
        """Return unexpired rows. Private content is refused before return."""

        kept, _purged, _expired = self.maintain()
        return tuple(kept)

    def _record(self, message: object, digest: str) -> dict[str, object]:
        completeness = str(getattr(message, "completeness", ""))
        observed = completeness != Completeness.BODY_UNAVAILABLE.value and completeness != ""
        candidate = SignalCandidate(
            category=str(getattr(message, "signal_category", "")),
            relevant=bool(getattr(message, "signal_relevant", False)),
            completeness=completeness,
            evidence_basis=str(getattr(message, "evidence_basis", "")),
            rfc_recognized=bool(getattr(message, "rfc_recognized", False)),
            source_authentication=str(getattr(message, "source_authentication", "")),
            symbol=str(getattr(message, "extracted_symbol", "")),
            asset_class="",
            direction=str(getattr(message, "extracted_direction", "")),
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
            omitted=completeness == Completeness.UNSAFE_TO_EXTRACT.value,
            omit_reason="",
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
        unix, eastern, weekday, source = parse_gmail_internal_arrival(
            str(getattr(message, "received_at", ""))
        )
        subject_class = classify_subject_class(str(getattr(message, "subject", "")))
        payload = {
            "amendment": _amendment(observed, candidate.category),
            "arrival_source": source,
            "content_digest": digest,
            "entry": _presence(observed, getattr(message, "entry_text", "")),
            "internal_arrival_unix": unix,
            "stop": _presence(observed, getattr(message, "stop_text", "")),
            "subject_class": subject_class,
            "target": _presence(observed, getattr(message, "target_text", "")),
            "trade_idea_class": _trade_idea_class(observed, candidate),
        }
        record_id = hmac.new(self._key, _canonical(payload), "sha256").hexdigest()
        record: dict[str, object] = {
            "record_id": record_id,
            "record_type": RECORD_TYPE,
            "schema_version": SCHEMA_VERSION,
            "parser_version": SCHEMA_VERSION,
            "processed_at_unix": self._now(),
            "internal_arrival_unix": unix,
            "arrival_eastern": eastern,
            "arrival_weekday": weekday,
            "arrival_source": source,
            "subject_class": subject_class,
            "trade_idea_class": payload["trade_idea_class"],
            "entry": payload["entry"],
            "stop": payload["stop"],
            "target": payload["target"],
            "amendment": payload["amendment"],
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
                raise ArrivalMetadataRejected("ARRIVAL_STORE_TAMPERED")
            if current - processed > RETENTION_SECONDS:
                expired += 1
                continue
            kept.append(item)
        identity = record["record_id"]
        if any(item.get("record_id") == identity for item in kept):
            self._save(kept, purged + expired)
            loaded, _unused = self._load()
            if not any(item.get("record_id") == identity for item in loaded):
                raise ArrivalMetadataRejected("ARRIVAL_METADATA_FAILED")
            return
        if len(kept) >= MAX_ACTIVE_RECORDS:
            raise ArrivalMetadataRejected("ARRIVAL_STORE_CAPACITY_EXHAUSTED")
        kept.append(record)
        self._save(kept, purged + expired)
        loaded, _unused = self._load()
        if not any(item.get("record_id") == identity for item in loaded):
            raise ArrivalMetadataRejected("ARRIVAL_METADATA_FAILED")

    def _load(self) -> tuple[list[dict[str, object]], int]:
        if not self._path.is_file():
            if self._seal.is_file():
                raise ArrivalMetadataRejected("ARRIVAL_STORE_MISSING")
            return [], 0
        document = self._read_sealed(self._path)
        rows = document.get("records")
        purged = document.get("purged_expired")
        if type(rows) is not list or type(purged) is not int or purged < 0:
            raise ArrivalMetadataRejected("ARRIVAL_STORE_TAMPERED")
        records: list[dict[str, object]] = []
        for item in rows:
            if type(item) is not dict or tuple(item) != _RECORD_KEYS:
                raise ArrivalMetadataRejected("ARRIVAL_STORE_TAMPERED")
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
        except ArrivalMetadataRejected:
            try:
                self._tmp.unlink()
            except OSError:
                raise ArrivalMetadataRejected("ARRIVAL_METADATA_FAILED") from None
            return
        rows = document.get("records")
        if type(rows) is not list:
            try:
                self._tmp.unlink()
            except OSError:
                raise ArrivalMetadataRejected("ARRIVAL_METADATA_FAILED") from None
            return
        try:
            self._apply_protect(self._tmp)
            os.replace(self._tmp, self._path)
            self._apply_protect(self._path)
            self._write_seal()
        except OSError:
            raise ArrivalMetadataRejected("ARRIVAL_METADATA_FAILED") from None

    def _read_sealed(self, path: Path) -> dict[str, object]:
        try:
            parsed = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            raise ArrivalMetadataRejected("ARRIVAL_STORE_TAMPERED") from None
        if type(parsed) is not dict or set(parsed) != {"document", "mac"}:
            raise ArrivalMetadataRejected("ARRIVAL_STORE_TAMPERED")
        document = parsed.get("document")
        mac = parsed.get("mac")
        if type(document) is not dict or type(mac) is not str:
            raise ArrivalMetadataRejected("ARRIVAL_STORE_TAMPERED")
        expected = hmac.new(self._key, _canonical(document), "sha256").hexdigest()
        if not hmac.compare_digest(mac, expected):
            raise ArrivalMetadataRejected("ARRIVAL_STORE_TAMPERED")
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
            raise ArrivalMetadataRejected("ARRIVAL_METADATA_FAILED") from None

    def _write_seal(self) -> None:
        document = {"kind": "NO_ORDER_ARRIVAL_SEAL", "schema_version": SCHEMA_VERSION}
        digest = hmac.new(self._key, _canonical(document), "sha256").hexdigest()
        payload = json.dumps({"document": document, "mac": digest}, separators=(",", ":"))
        self._reject_private_text(payload)
        self._atomic_publish(self._seal, payload)

    def _ensure_seal(self) -> None:
        if self._seal.is_file():
            document = self._read_sealed(self._seal)
            if document.get("kind") != "NO_ORDER_ARRIVAL_SEAL":
                raise ArrivalMetadataRejected("ARRIVAL_STORE_TAMPERED")
            return
        self._write_seal()

    def _apply_protect(self, path: Path) -> None:
        if self._protect is not None:
            self._protect(path)

    def _note_gap(self, code: str) -> None:
        if type(code) is not str or code not in _ALLOWED_GAP_CODES:
            code = "ARRIVAL_METADATA_FAILED"
        gap: dict[str, object] = {
            "record_type": GAP_RECORD_TYPE,
            "schema_version": SCHEMA_VERSION,
            "processed_at_unix": self._now(),
            "code": code,
            "gap_kind": GAP_KIND,
            "persisted": False,
            "economic_dispatch": False,
            "order_intent": "NONE",
        }
        try:
            self._reject_private_text(json.dumps(gap, separators=(",", ":")))
        except ArrivalMetadataRejected:
            gap["code"] = "ARRIVAL_STORE_MALFORMED"
        self._local_gaps.append(gap)
        self._persist_gap(gap)

    def _persist_gap(self, gap: dict[str, object]) -> None:
        try:
            rows = self._load_gaps_best_effort()
            current = self._now()
            kept: list[dict[str, object]] = []
            for item in rows:
                if type(item) is not dict or tuple(item) != _GAP_KEYS:
                    continue
                processed = item.get("processed_at_unix")
                if type(processed) is not int:
                    continue
                if current - processed > RETENTION_SECONDS:
                    continue
                kept.append(item)
            if len(kept) >= MAX_GAP_RECORDS:
                return
            written = dict(gap)
            written["persisted"] = True
            kept.append(written)
            document = {"purged_expired": 0, "records": kept, "version": 1}
            digest = hmac.new(self._key, _canonical(document), "sha256").hexdigest()
            payload = json.dumps(
                {"document": document, "mac": digest}, separators=(",", ":")
            )
            self._reject_private_text(payload)
            self._atomic_publish(self._gap_path, payload)
            gap["persisted"] = True
        except (ArrivalMetadataRejected, OSError):
            return

    def _load_gaps_best_effort(self) -> list[dict[str, object]]:
        if not self._gap_path.is_file():
            return []
        try:
            document = self._read_sealed(self._gap_path)
        except ArrivalMetadataRejected:
            return []
        rows = document.get("records")
        if type(rows) is not list:
            return []
        kept: list[dict[str, object]] = []
        for item in rows:
            if type(item) is not dict or tuple(item) != _GAP_KEYS:
                continue
            kept.append(item)
        return kept

    def _reject_private(self, record: Mapping[str, object]) -> None:
        text = json.dumps(record, separators=(",", ":"))
        self._reject_private_text(text)
        if record.get("economic_dispatch") is not False:
            raise ArrivalMetadataRejected("ARRIVAL_STORE_MALFORMED")
        if record.get("order_intent") != "NONE":
            raise ArrivalMetadataRejected("ARRIVAL_STORE_MALFORMED")
        if record.get("record_type") != RECORD_TYPE:
            raise ArrivalMetadataRejected("ARRIVAL_STORE_MALFORMED")
        if record.get("schema_version") != SCHEMA_VERSION:
            raise ArrivalMetadataRejected("ARRIVAL_STORE_MALFORMED")
        unix = record.get("internal_arrival_unix")
        if unix is not None and type(unix) is not int:
            raise ArrivalMetadataRejected("ARRIVAL_STORE_MALFORMED")

    def _reject_private_text(self, text: str) -> None:
        lowered = text.lower()
        if "@" in text:
            raise ArrivalMetadataRejected("ARRIVAL_STORE_MALFORMED")
        for banned in _BANNED:
            if banned in lowered:
                raise ArrivalMetadataRejected("ARRIVAL_STORE_MALFORMED")


def _canonical(document: Mapping[str, object]) -> bytes:
    return json.dumps(document, separators=(",", ":"), sort_keys=True).encode("utf-8")
