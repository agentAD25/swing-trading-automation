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
from dataclasses import dataclass
from pathlib import Path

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
    _record_replay(ledger_path, replay_id, key)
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
    _atomic_write(envelope_path, envelope)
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
