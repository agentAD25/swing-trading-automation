"""Authenticated Lane 3 publication of a Lane 2 FORWARD_TEST_B_HANDOFF packet.

The sealed envelope is the authentic artifact. Plaintext materialization is a
derived projection after HMAC verification. This module does not read the
Gmail grant key, write PostgreSQL, or call Alpaca.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo

from swingtrade.group4_email.signal_eligibility import FORWARD_HANDOFF_BANNER
from swingtrade.statsedge_economic_admission import (
    ADMISSION_DECISION,
    LIVE_HOST,
    PAPER_HOST,
    PAPER_INSTRUMENT,
    PAPER_ORDER_TYPE,
    PAPER_QUANTITY,
    PAPER_SIDE,
    PAPER_TIME_IN_FORCE,
    evaluate_economic_admission,
)
from swingtrade.statsedge_instruction_grant import evaluate_instruction_grant

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_PACKET_KEYS = (
    "authenticated",
    "unauthenticated",
    "incomplete",
    "historical",
    "current",
    "amended",
    "instrument",
    "side",
    "entry",
    "quantity",
    "order_type",
    "time_in_force",
    "candidate_id",
    "content_digest",
    "replay",
    "economic_admission",
    "broker_submission",
    "executable",
    "order_intent",
)
_ENVELOPE_KEYS = frozenset(
    {
        "campaign_id",
        "content_digest",
        "economic_policy",
        "expires_at",
        "instruction_id",
        "kind",
        "packet",
        "published_at",
        "replay_id",
        "source_fingerprint",
    }
)
_FORBIDDEN_NAMES = frozenset({"grant-key.bin", "standing-grant.json", "desktop-client.json"})
_TRACK_A_PREFIX = "direct_aapl"
_DIRECTION_TO_SIDE = {"LONG": "BUY", "SHORT": "SELL", "BUY": "BUY", "SELL": "SELL"}
_PRICE = re.compile(r"\$?(\d+(?:\.\d+)?)")
_SKIP_CODES = frozenset(
    {
        "AMENDMENT_RELATION_UNRESOLVED",
        "CAMPAIGN_EXTENSION_REQUIRED",
        "ECONOMIC_ADMISSION_DENIED",
        "ECONOMIC_REPLAY",
        "INSTRUCTION_GRANT_DENIED",
        "INSTRUCTION_INCOMPLETE",
        "INSTRUCTION_NOT_CURRENT",
        "INSTRUCTION_UNAUTHENTICATED",
        "PROVENANCE_REJECTED",
        "PUBLICATION_CONTEXT_ABSENT",
        "PUBLICATION_KEY_ABSENT",
        "SIDE_REJECTED",
        "SOURCE_FINGERPRINT_MISMATCH",
        "TEST_A_IDENTITY_REJECTED",
    }
)
_NY = ZoneInfo("America/New_York")
_PUBLISH_CONTEXT: PublishContext | None = None


class HandoffRejected(Exception):
    """Fail-closed publication or verification error. Not an order."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class SourceInstruction:
    """Privacy-minimized authentic instruction. Provider IDs are refused."""

    instruction_id: str
    content_digest: str
    source_fingerprint: str
    instrument: str
    side: str
    entry: str
    authenticated: bool
    incomplete: bool
    historical: bool
    current: bool
    amended: bool
    replay: str
    received_at: int
    signal_at: int


@dataclass(frozen=True)
class ExecutionPolicy:
    """Operator-supplied PAPER fields. These are never StatsEdge body text."""

    quantity: str
    order_type: str
    time_in_force: str
    host: str
    source: str = "OPERATOR_SUPPLIED"


@dataclass(frozen=True)
class PublishContext:
    """Injected publication paths and grants. Production remains inert without these."""

    now: int
    admission: Mapping[str, object]
    instruction_grant: Mapping[str, object]
    key: bytes
    ledger_path: Path
    envelope_path: Path
    plaintext_path: Path
    pending_path: Path
    source_blob: str
    recorded_blob: str
    ancestor: bool = True
    admission_effective: bool = False
    policy: ExecutionPolicy = field(
        default_factory=lambda: ExecutionPolicy(
            quantity=PAPER_QUANTITY,
            order_type=PAPER_ORDER_TYPE,
            time_in_force=PAPER_TIME_IN_FORCE,
            host=PAPER_HOST,
        )
    )


@dataclass(frozen=True)
class PublishOutcome:
    """Privacy-minimized publication result. Not an order."""

    status: str
    code: str
    instruction_id: str = ""


def source_fingerprint(
    instruction_id: str, content_digest: str, instrument: str, side: str, entry: str
) -> str:
    """Stable fingerprint with no provider identifier or mailbox text."""

    material = "|".join((instruction_id, content_digest, instrument, side, entry))
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def render_economic_packet(
    source: SourceInstruction,
    policy: ExecutionPolicy,
    *,
    economic_admission: bool,
    broker_submission: bool,
) -> str:
    """Render the accepted Lane 2 packet. Missing economics stay missing."""

    executable = (
        source.authenticated
        and not source.incomplete
        and source.current
        and not source.historical
        and not source.amended
        and economic_admission
        and broker_submission
        and policy.quantity not in {"", "NONE"}
        and policy.order_type not in {"", "NONE"}
        and policy.time_in_force not in {"", "NONE"}
        and source.entry not in {"", "NONE"}
        and source.side not in {"", "NONE"}
        and source.instrument not in {"", "NONE"}
    )
    fields = {
        "authenticated": str(source.authenticated),
        "unauthenticated": str(not source.authenticated),
        "incomplete": str(source.incomplete),
        "historical": str(source.historical),
        "current": str(source.current),
        "amended": str(source.amended),
        "instrument": source.instrument or "NONE",
        "side": source.side or "NONE",
        "entry": source.entry or "NONE",
        "quantity": policy.quantity or "NONE",
        "order_type": policy.order_type or "NONE",
        "time_in_force": policy.time_in_force or "NONE",
        "candidate_id": source.instruction_id or "NONE",
        "content_digest": source.content_digest or "UNAVAILABLE",
        "replay": source.replay,
        "economic_admission": str(economic_admission),
        "broker_submission": str(broker_submission),
        "executable": str(executable),
        "order_intent": "NONE",
        "execution_policy_source": policy.source,
        "source_fingerprint": source.source_fingerprint,
        "received_at": str(source.received_at),
        "signal_at": str(source.signal_at),
        "paper_host": policy.host,
    }
    lines = [FORWARD_HANDOFF_BANNER]
    for key in _PACKET_KEYS:
        lines.append(f"{key}={fields[key]}")
    lines.append(f"execution_policy_source={fields['execution_policy_source']}")
    lines.append(f"source_fingerprint={fields['source_fingerprint']}")
    lines.append(f"received_at={fields['received_at']}")
    lines.append(f"signal_at={fields['signal_at']}")
    lines.append(f"paper_host={fields['paper_host']}")
    lines.append(FORWARD_HANDOFF_BANNER)
    return "\n".join(lines)


def publish_authenticated_handoff(
    *,
    source: SourceInstruction,
    policy: ExecutionPolicy,
    admission: Mapping[str, object],
    instruction_grant: Mapping[str, object],
    key: bytes,
    now: int,
    ledger_path: Path,
    envelope_path: Path,
    source_blob: str,
    recorded_blob: str,
    ancestor: bool = True,
) -> str:
    """Seal one verified packet. Production remains inert without effective grants."""

    _reject_forbidden_path(ledger_path)
    _reject_forbidden_path(envelope_path)
    _reject_live(policy.host)
    if source.instruction_id.lower().startswith(_TRACK_A_PREFIX):
        raise HandoffRejected("TEST_A_IDENTITY_REJECTED")
    if not source.authenticated:
        raise HandoffRejected("INSTRUCTION_UNAUTHENTICATED")
    if source.incomplete or source.entry in {"", "NONE"} or source.side in {"", "NONE"}:
        raise HandoffRejected("INSTRUCTION_INCOMPLETE")
    if source.historical or not source.current:
        raise HandoffRejected("INSTRUCTION_NOT_CURRENT")
    if source.amended:
        raise HandoffRejected("AMENDMENT_RELATION_UNRESOLVED")
    if source.replay not in {"NEW", "MATCHING", "NONE"}:
        raise HandoffRejected("ECONOMIC_REPLAY")
    if type(source.content_digest) is not str or _SHA256.fullmatch(source.content_digest) is None:
        raise HandoffRejected("PROVENANCE_REJECTED")
    expected_fingerprint = source_fingerprint(
        source.instruction_id,
        source.content_digest,
        source.instrument,
        source.side,
        source.entry,
    )
    if source.source_fingerprint != expected_fingerprint:
        raise HandoffRejected("SOURCE_FINGERPRINT_MISMATCH")
    if policy.quantity != PAPER_QUANTITY:
        raise HandoffRejected("QUANTITY_REJECTED")
    if policy.order_type != PAPER_ORDER_TYPE or policy.time_in_force != PAPER_TIME_IN_FORCE:
        raise HandoffRejected("EXECUTION_POLICY_REJECTED")
    if policy.source != "OPERATOR_SUPPLIED":
        raise HandoffRejected("EXECUTION_POLICY_MISATTRIBUTED")
    if source.instrument != PAPER_INSTRUMENT:
        raise HandoffRejected("CAMPAIGN_EXTENSION_REQUIRED")
    if source.side != PAPER_SIDE:
        raise HandoffRejected("SIDE_REJECTED")
    if not evaluate_economic_admission(
        dict(admission),
        now=now,
        ancestor=ancestor,
        tree=str(admission.get("integrated_tree", "")),
        source_blob=source_blob,
        recorded_blob=recorded_blob,
    ):
        raise HandoffRejected("ECONOMIC_ADMISSION_DENIED")
    if not evaluate_instruction_grant(
        dict(instruction_grant),
        now=now,
        instruction_id=source.instruction_id,
        content_digest=source.content_digest,
        source_fingerprint=source.source_fingerprint,
        instrument=source.instrument,
        direction=source.side,
        entry=source.entry,
    ):
        raise HandoffRejected("INSTRUCTION_GRANT_DENIED")
    expires = instruction_grant.get("expires_at")
    if type(expires) is not int or now >= expires:
        raise HandoffRejected("INSTRUCTION_EXPIRED")
    packet = render_economic_packet(
        source,
        policy,
        economic_admission=True,
        broker_submission=True,
    )
    replay_id = hashlib.sha256(
        f"{source.instruction_id}|{source.content_digest}|{source.source_fingerprint}".encode()
    ).hexdigest()
    document = {
        "campaign_id": str(instruction_grant.get("campaign_id")),
        "content_digest": source.content_digest,
        "economic_policy": ADMISSION_DECISION,
        "expires_at": expires,
        "instruction_id": source.instruction_id,
        "kind": FORWARD_HANDOFF_BANNER,
        "packet": packet,
        "published_at": now,
        "replay_id": replay_id,
        "source_fingerprint": source.source_fingerprint,
    }
    envelope = _seal(document, key)
    _reject_packet_conflict(envelope_path, replay_id, key, now)
    _atomic_write(envelope_path, envelope)
    _record_replay(ledger_path, replay_id, key)
    return envelope


def verify_envelope(raw: str, key: bytes, *, now: int) -> dict[str, object]:
    """Authenticate one sealed envelope. Tamper and expiry fail closed."""

    if type(raw) is not str or raw == "":
        raise HandoffRejected("HANDOFF_ABSENT")
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise HandoffRejected("HANDOFF_MALFORMED") from exc
    if type(parsed) is not dict or set(parsed) != {"document", "mac"}:
        raise HandoffRejected("HANDOFF_MALFORMED")
    document = parsed.get("document")
    mac = parsed.get("mac")
    if type(document) is not dict or type(mac) is not str:
        raise HandoffRejected("HANDOFF_MALFORMED")
    if set(document) != _ENVELOPE_KEYS:
        raise HandoffRejected("HANDOFF_MALFORMED")
    expected = hmac.new(key, _canonical(document), "sha256").hexdigest()
    if not hmac.compare_digest(mac, expected):
        raise HandoffRejected("HANDOFF_TAMPERED")
    expires = document.get("expires_at")
    if type(expires) is not int or now >= expires:
        raise HandoffRejected("HANDOFF_EXPIRED")
    packet = document.get("packet")
    if type(packet) is not str or FORWARD_HANDOFF_BANNER not in packet:
        raise HandoffRejected("HANDOFF_MALFORMED")
    live_line = f"paper_host={LIVE_HOST}"
    if any(line.strip() == live_line for line in packet.splitlines()):
        raise HandoffRejected("LIVE_REJECTED")
    return document


def materialize_verified_packet(
    raw: str, key: bytes, destination: Path, *, now: int
) -> str:
    """Write the Lane 2 plaintext packet only after HMAC verification."""

    _reject_forbidden_path(destination)
    document = verify_envelope(raw, key, now=now)
    packet = str(document["packet"])
    _atomic_write(destination, packet)
    return packet


def refuse_grant_key_access(path: Path) -> None:
    """Public helper for tests. Grant-key paths are never opened."""

    _reject_forbidden_path(path)


def _reject_live(host: str) -> None:
    if host != PAPER_HOST or host == LIVE_HOST:
        raise HandoffRejected("LIVE_REJECTED")


def _reject_forbidden_path(path: Path) -> None:
    if path.name in _FORBIDDEN_NAMES:
        raise HandoffRejected("GRANT_KEY_ACCESS_DENIED")
    parts = {part.lower() for part in path.parts}
    if "gmail" in parts and path.name in _FORBIDDEN_NAMES:
        raise HandoffRejected("GRANT_KEY_ACCESS_DENIED")
    try:
        resolved = path.resolve()
    except OSError as exc:
        raise HandoffRejected("HANDOFF_PATH_REJECTED") from exc
    if resolved.name in _FORBIDDEN_NAMES:
        raise HandoffRejected("GRANT_KEY_ACCESS_DENIED")


def _record_replay(path: Path, replay_id: str, key: bytes) -> None:
    seen: set[str] = set()
    if path.is_file():
        raw = path.read_text(encoding="utf-8")
        parsed = json.loads(raw)
        if type(parsed) is not dict:
            raise HandoffRejected("REPLAY_LEDGER_MALFORMED")
        mac = parsed.get("mac")
        ids = parsed.get("ids")
        if type(ids) is not list or type(mac) is not str:
            raise HandoffRejected("REPLAY_LEDGER_MALFORMED")
        body = {"ids": ids}
        expected = hmac.new(key, _canonical(body), "sha256").hexdigest()
        if not hmac.compare_digest(mac, expected):
            raise HandoffRejected("REPLAY_LEDGER_TAMPERED")
        for item in ids:
            if type(item) is str:
                seen.add(item)
    if replay_id in seen:
        raise HandoffRejected("HANDOFF_DUPLICATE")
    seen.add(replay_id)
    ordered = sorted(seen)
    body = {"ids": ordered}
    payload = json.dumps(
        {"ids": ordered, "mac": hmac.new(key, _canonical(body), "sha256").hexdigest()},
        separators=(",", ":"),
    )
    _atomic_write(path, payload)


def _seal(document: Mapping[str, object], key: bytes) -> str:
    if len(key) < 32 or len(key) > 256:
        raise HandoffRejected("PUBLICATION_KEY_REJECTED")
    payload = dict(document)
    return json.dumps(
        {"document": payload, "mac": hmac.new(key, _canonical(payload), "sha256").hexdigest()},
        separators=(",", ":"),
        sort_keys=True,
    )


def _canonical(document: Mapping[str, object]) -> bytes:
    return json.dumps(document, separators=(",", ":"), sort_keys=True).encode("utf-8")


def _atomic_write(path: Path, payload: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(payload, encoding="utf-8", newline="\n")
    os.replace(temporary, path)


def install_publish_context(context: PublishContext) -> None:
    """Arm one injected publication context. Production never uses this helper."""

    global _PUBLISH_CONTEXT
    _PUBLISH_CONTEXT = context


def clear_publish_context() -> None:
    """Clear the injected publication context."""

    global _PUBLISH_CONTEXT
    _PUBLISH_CONTEXT = None


def default_handoff_root() -> Path:
    """Lane 3 publication directory. Distinct from the Gmail grant-key path."""

    named = os.environ.get("LANE3_STATSEDGE_HANDOFF_ROOT", "")
    if type(named) is str and named != "":
        return Path(named)
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or ""
    if type(base) is not str or base == "":
        raise HandoffRejected("HANDOFF_PATH_REJECTED")
    return Path(base) / "swing-trading" / "lane3" / "handoff"


def source_from_eligibility(
    eligibility: object, *, received_at: int, signal_at: int
) -> SourceInstruction:
    """Project one inspection record. Direction LONG maps to BUY; prices are not invented."""

    instruction_id = str(getattr(eligibility, "candidate_id", "") or "")
    digest = str(getattr(eligibility, "content_digest", "") or "")
    instrument = str(getattr(eligibility, "instrument", "") or "")
    raw_direction = str(getattr(eligibility, "direction", "") or "")
    side = _DIRECTION_TO_SIDE.get(raw_direction, "")
    entry = _limit_price(str(getattr(eligibility, "entry_text", "") or ""))
    fingerprint = source_fingerprint(instruction_id, digest, instrument, side, entry)
    category = str(getattr(eligibility, "category", "") or "")
    outcome = str(getattr(eligibility, "inspection_outcome", "") or "")
    return SourceInstruction(
        instruction_id=instruction_id,
        content_digest=digest,
        source_fingerprint=fingerprint,
        instrument=instrument,
        side=side,
        entry=entry,
        authenticated=bool(getattr(eligibility, "source_authenticated", False)),
        incomplete=not bool(getattr(eligibility, "instruction_complete", False)),
        historical=outcome == "COMPLETE_STALE"
        or not bool(getattr(eligibility, "instruction_current", False)),
        current=bool(getattr(eligibility, "instruction_current", False)),
        amended=category == "AMENDMENT_OR_CANCELLATION",
        replay=str(getattr(eligibility, "replay", "") or "NONE"),
        received_at=received_at,
        signal_at=signal_at,
    )


def publish_from_acquired(
    eligibility: object, *, message: object | None = None
) -> PublishOutcome:
    """Publish one acquired inspection when grants are effective. Skips stay non-fatal."""

    context = _resolve_context()
    if context is None:
        return PublishOutcome("SKIPPED", "PUBLICATION_CONTEXT_ABSENT")
    received_at, signal_at = _event_times(message, context.now)
    source = source_from_eligibility(
        eligibility, received_at=received_at, signal_at=signal_at
    )
    if context.admission_effective is not True:
        if _retain_pending(source, context):
            _remember_pending(context, source)
        return PublishOutcome("SKIPPED", "ECONOMIC_ADMISSION_DENIED", source.instruction_id)
    return _publish_source(source, context)


def flush_pending_publications() -> PublishOutcome:
    """Retry sealed pending instructions after a later matching grant. Not a Gmail reread."""

    context = _resolve_context()
    if context is None:
        return PublishOutcome("SKIPPED", "PUBLICATION_CONTEXT_ABSENT")
    pending = _load_pending(context.pending_path, context.key)
    if not pending:
        return PublishOutcome("SKIPPED", "PENDING_ABSENT")
    keep: list[dict[str, object]] = []
    for record in pending:
        source = _source_from_pending(record)
        if source is None or not _retain_pending(source, context):
            continue
        keep.append(record)
    if context.admission_effective is not True:
        _store_pending(context.pending_path, keep, context.key)
        return PublishOutcome("SKIPPED", "ECONOMIC_ADMISSION_DENIED")
    last = PublishOutcome("SKIPPED", "PENDING_ABSENT")
    remaining: list[dict[str, object]] = []
    for record in keep:
        source = _source_from_pending(record)
        if source is None:
            continue
        outcome = _publish_source(source, context)
        if outcome.status in {"PUBLISHED", "DUPLICATE"}:
            last = outcome
            continue
        if outcome.code == "INSTRUCTION_GRANT_DENIED":
            remaining.append(record)
            last = outcome
            continue
        if outcome.status == "SKIPPED":
            remaining.append(record)
            last = outcome
            continue
        remaining.append(record)
        _store_pending(context.pending_path, remaining, context.key)
        raise HandoffRejected(outcome.code)
    _store_pending(context.pending_path, remaining, context.key)
    return last


def _publish_source(source: SourceInstruction, context: PublishContext) -> PublishOutcome:
    try:
        envelope = publish_authenticated_handoff(
            source=source,
            policy=context.policy,
            admission=context.admission,
            instruction_grant=context.instruction_grant,
            key=context.key,
            now=context.now,
            ledger_path=context.ledger_path,
            envelope_path=context.envelope_path,
            source_blob=context.source_blob,
            recorded_blob=context.recorded_blob,
            ancestor=context.ancestor,
        )
    except HandoffRejected as rejected:
        if rejected.code == "HANDOFF_DUPLICATE":
            materialize_verified_packet(
                context.envelope_path.read_text(encoding="utf-8"),
                context.key,
                context.plaintext_path,
                now=context.now,
            )
            _drop_pending(context, source.instruction_id)
            return PublishOutcome("DUPLICATE", "HANDOFF_DUPLICATE", source.instruction_id)
        if rejected.code in _SKIP_CODES:
            if rejected.code in {
                "INSTRUCTION_GRANT_DENIED",
                "ECONOMIC_ADMISSION_DENIED",
            } and _retain_pending(source, context):
                _remember_pending(context, source)
            return PublishOutcome("SKIPPED", rejected.code, source.instruction_id)
        raise
    materialize_verified_packet(
        envelope, context.key, context.plaintext_path, now=context.now
    )
    _drop_pending(context, source.instruction_id)
    return PublishOutcome("PUBLISHED", "HANDOFF_PUBLISHED", source.instruction_id)


def _resolve_context() -> PublishContext | None:
    if _PUBLISH_CONTEXT is not None:
        return _PUBLISH_CONTEXT
    return _try_production_context()


def _try_production_context() -> PublishContext | None:
    root = default_handoff_root()
    key_name = os.environ.get("LANE3_STATSEDGE_PUBLICATION_KEY_PATH", "")
    key_path = Path(key_name) if key_name else root / "publication-key.bin"
    _reject_forbidden_path(key_path)
    if not key_path.is_file():
        return None
    key = key_path.read_bytes()
    if len(key) < 32 or len(key) > 256:
        return None
    grant_name = os.environ.get("LANE3_STATSEDGE_INSTRUCTION_GRANT_PATH", "")
    grant_path = Path(grant_name) if grant_name else root / "instruction-grant.json"
    _reject_forbidden_path(grant_path)
    grant: Mapping[str, object] = {}
    if grant_path.is_file():
        loaded = json.loads(grant_path.read_text(encoding="utf-8"))
        if type(loaded) is dict:
            grant = loaded
    plaintext_name = os.environ.get("LANE2_STATSEDGE_HANDOFF_PATH", "")
    plaintext = Path(plaintext_name) if plaintext_name else root / "forward-test-b-handoff.txt"
    _reject_forbidden_path(plaintext)
    from swingtrade.statsedge_economic_admission import (
        ADMISSION_SOURCE_PATH,
        _git_ancestor,
        _git_text,
        _load_main_record,
    )

    admission: Mapping[str, object] = {}
    loaded_admission = _load_main_record()
    if type(loaded_admission) is dict:
        admission = loaded_admission
    commit = str(admission.get("integrated_commit", "") or "")
    source_blob = _git_text(["rev-parse", f"HEAD:{ADMISSION_SOURCE_PATH}"]) or ""
    recorded_blob = _git_text(["rev-parse", f"{commit}:{ADMISSION_SOURCE_PATH}"]) or ""
    ancestor = _git_ancestor(commit) if commit else False
    now = int(datetime.now(tz=_NY).timestamp())
    return PublishContext(
        now=now,
        admission=admission,
        instruction_grant=grant,
        key=key,
        ledger_path=root / "ledger.json",
        envelope_path=root / "envelope.json",
        plaintext_path=plaintext,
        pending_path=root / "pending.json",
        source_blob=source_blob,
        recorded_blob=recorded_blob,
        ancestor=ancestor,
        admission_effective=evaluate_economic_admission(
            dict(admission),
            now=now,
            ancestor=ancestor,
            tree=str(admission.get("integrated_tree", "")),
            source_blob=source_blob,
            recorded_blob=recorded_blob,
        ),
        policy=ExecutionPolicy(
            quantity=PAPER_QUANTITY,
            order_type=PAPER_ORDER_TYPE,
            time_in_force=PAPER_TIME_IN_FORCE,
            host=PAPER_HOST,
        ),
    )


def _event_times(message: object | None, now: int) -> tuple[int, int]:
    raw = None if message is None else getattr(message, "received_at", None)
    received = _unix_received(raw, now)
    return received, received


def _unix_received(raw: object, now: int) -> int:
    if type(raw) is int and raw > 0:
        return raw if raw <= now else now
    if type(raw) is not str or raw == "":
        return now
    token = raw.strip()
    if token.isdigit():
        value = int(token)
        return value if 0 < value <= now else now
    parts = token.split()
    if len(parts) < 2:
        return now
    stamp = f"{parts[0]} {parts[1]}"
    try:
        moment = datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S").replace(tzinfo=_NY)
    except ValueError:
        return now
    unix = int(moment.timestamp())
    return unix if unix <= now else now


def _limit_price(text: str) -> str:
    if type(text) is not str or text == "":
        return ""
    compact = text.replace(",", "")
    try:
        value = Decimal(compact)
    except (InvalidOperation, ValueError):
        found = _PRICE.findall(compact)
        if len(found) != 1:
            return ""
        try:
            value = Decimal(found[0])
        except (InvalidOperation, ValueError):
            return ""
    if value <= 0:
        return ""
    return format(value, "f")


def _reject_packet_conflict(path: Path, replay_id: str, key: bytes, now: int) -> None:
    if not path.is_file():
        return
    raw = path.read_text(encoding="utf-8")
    try:
        document = verify_envelope(raw, key, now=now)
    except HandoffRejected as rejected:
        if rejected.code == "HANDOFF_EXPIRED":
            raise HandoffRejected("PACKET_CONFLICT") from rejected
        raise HandoffRejected("PACKET_CONFLICT") from rejected
    if document.get("replay_id") != replay_id:
        raise HandoffRejected("PACKET_CONFLICT")


def _retain_pending(source: SourceInstruction, context: PublishContext) -> bool:
    if source.instruction_id.lower().startswith(_TRACK_A_PREFIX):
        return False
    if (
        not source.authenticated
        or source.incomplete
        or not source.current
        or source.historical
        or source.amended
    ):
        return False
    expires = context.admission.get("expires_at")
    if type(expires) is int and context.now >= expires:
        return False
    return True


def _remember_pending(context: PublishContext, source: SourceInstruction) -> None:
    records = _load_pending(context.pending_path, context.key)
    payload = {
        "instruction_id": source.instruction_id,
        "content_digest": source.content_digest,
        "source_fingerprint": source.source_fingerprint,
        "instrument": source.instrument,
        "side": source.side,
        "entry": source.entry,
        "authenticated": source.authenticated,
        "incomplete": source.incomplete,
        "historical": source.historical,
        "current": source.current,
        "amended": source.amended,
        "replay": source.replay,
        "received_at": source.received_at,
        "signal_at": source.signal_at,
    }
    kept = [
        item
        for item in records
        if item.get("instruction_id") != source.instruction_id
    ]
    kept.append(payload)
    _store_pending(context.pending_path, kept, context.key)


def _drop_pending(context: PublishContext, instruction_id: str) -> None:
    records = _load_pending(context.pending_path, context.key)
    kept = [item for item in records if item.get("instruction_id") != instruction_id]
    _store_pending(context.pending_path, kept, context.key)


def _load_pending(path: Path, key: bytes) -> list[dict[str, object]]:
    if not path.is_file():
        return []
    raw = path.read_text(encoding="utf-8")
    parsed = json.loads(raw)
    if type(parsed) is not dict:
        raise HandoffRejected("PENDING_MALFORMED")
    mac = parsed.get("mac")
    records = parsed.get("records")
    if type(records) is not list or type(mac) is not str:
        raise HandoffRejected("PENDING_MALFORMED")
    body = {"records": records}
    expected = hmac.new(key, _canonical(body), "sha256").hexdigest()
    if not hmac.compare_digest(mac, expected):
        raise HandoffRejected("PENDING_TAMPERED")
    cleaned: list[dict[str, object]] = []
    for item in records:
        if type(item) is dict:
            cleaned.append(item)
    return cleaned


def _store_pending(path: Path, records: list[dict[str, object]], key: bytes) -> None:
    body = {"records": records}
    payload = json.dumps(
        {
            "records": records,
            "mac": hmac.new(key, _canonical(body), "sha256").hexdigest(),
        },
        separators=(",", ":"),
        sort_keys=True,
    )
    _atomic_write(path, payload)


def _source_from_pending(record: Mapping[str, object]) -> SourceInstruction | None:
    try:
        return SourceInstruction(
            instruction_id=str(record["instruction_id"]),
            content_digest=str(record["content_digest"]),
            source_fingerprint=str(record["source_fingerprint"]),
            instrument=str(record["instrument"]),
            side=str(record["side"]),
            entry=str(record["entry"]),
            authenticated=bool(record["authenticated"]),
            incomplete=bool(record["incomplete"]),
            historical=bool(record["historical"]),
            current=bool(record["current"]),
            amended=bool(record["amended"]),
            replay=str(record["replay"]),
            received_at=_as_int(record["received_at"]),
            signal_at=_as_int(record["signal_at"]),
        )
    except (KeyError, TypeError, ValueError):
        return None


def _as_int(value: object) -> int:
    if type(value) is int:
        return value
    if type(value) is str and value.isdigit():
        return int(value)
    raise TypeError("pending integer field")
