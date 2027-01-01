"""Lane 2 StatsEdge public-CLI consumer. Research records are never orders.

Discovery is symbol-independent. Execution remains bound to the accepted
campaign instrument and to a later Operator economic-admission decision.
This module does not poll Gmail, invent missing economics, or modify Lane 3
ingestion.
"""

from __future__ import annotations

import os
import time
from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from pathlib import Path

from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import (
    ExecutableStatsEdgeInstruction,
    classify_statsedge_handoff,
)
from swingtrade.alpaca_paper_order_sim import MAX_QTY, SYMBOL
from swingtrade.group4_email.signal_eligibility import (
    FORWARD_HANDOFF_BANNER,
    economic_admission_accepted,
)
from swingtrade.statsedge_instruction_grant import (
    evaluate_instruction_grant,
    load_instruction_grant,
)

_PACKET_REQUIRED = (
    "authenticated",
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


def classify_retained_research_text(rendered: str) -> dict[str, object]:
    """Classify already-rendered research text. This never reads a grant key."""

    records: list[Mapping[str, object]] = []
    symbols: list[str] = []
    current: dict[str, str] = {}
    in_record = False
    for raw in rendered.splitlines():
        line = raw.strip()
        if line.startswith("item="):
            if in_record and current:
                records.append(current)
            current = {}
            in_record = True
            continue
        if not in_record or "=" not in line:
            continue
        key, value = line.split("=", 1)
        current[key] = value
        if key == "mentioned_symbols":
            for symbol in value.split(","):
                token = symbol.strip()
                if token and token not in symbols:
                    symbols.append(token)
    if in_record and current:
        records.append(current)
    executable = 0
    for record in records:
        mapped = {
            "record_id": record.get("record_id"),
            "mentioned_symbols": [
                item.strip()
                for item in str(record.get("mentioned_symbols", "")).split(",")
                if item.strip()
            ],
            "completeness": record.get("completeness"),
            "handoff": record.get("handoff") == "yes",
            "economic_dispatch": False,
            "order_intent": record.get("order_intent", "NONE"),
            "article_access": record.get("article_access"),
        }
        decision = classify_statsedge_handoff(mapped)
        if decision.get("eligible_for_paper_campaign") is True:
            executable += 1
    return {
        "discovery": "RETAINED_RESEARCH_CLASSIFIED",
        "symbols": symbols,
        "executable_count": executable,
        "records": len(records),
    }


def discover_retained_research() -> dict[str, object]:
    """Discover retained research without reading Gmail grant-key bytes.

    HMAC inspection belongs to Lane 3 and requires the local grant key.
    Lane 2 records that dependency and does not open the key file.
    """

    return {
        "discovery": "RETAINED_RESEARCH_INSPECTION_REQUIRES_LANE3",
        "symbols": [],
        "executable_count": 0,
        "records": 0,
    }


def parse_forward_handoff_packet(packet: str) -> dict[str, str]:
    """Parse one accepted Lane 3 forward-handoff packet. Missing fields stay missing."""

    if type(packet) is not str or FORWARD_HANDOFF_BANNER not in packet:
        raise GrantError("STATSEDGE_EXECUTABLE_HANDOFF_ABSENT")
    fields: dict[str, str] = {}
    for raw in packet.splitlines():
        line = raw.strip()
        if line == "" or line == FORWARD_HANDOFF_BANNER or "=" not in line:
            continue
        key, value = line.split("=", 1)
        fields[key] = value
    for name in _PACKET_REQUIRED:
        if name not in fields or fields[name] == "":
            raise GrantError("INSTRUCTION_INCOMPLETE")
    return fields


def instruction_from_forward_handoff(packet: str) -> ExecutableStatsEdgeInstruction:
    """Admit only a complete authenticated packet. Economics are never inferred."""

    fields = parse_forward_handoff_packet(packet)
    if fields["authenticated"] != "True" or fields.get("unauthenticated") == "True":
        raise GrantError("INSTRUCTION_UNAUTHENTICATED")
    if fields["incomplete"] == "True":
        raise GrantError("INSTRUCTION_INCOMPLETE")
    if fields["historical"] == "True" or fields["current"] != "True":
        raise GrantError("INSTRUCTION_NOT_CURRENT")
    if fields["amended"] == "True":
        raise GrantError("AMENDMENT_RELATION_UNRESOLVED")
    if fields["replay"] not in {"NEW", "MATCHING", "NONE"}:
        raise GrantError("ECONOMIC_REPLAY")
    instrument = fields["instrument"]
    if instrument in {"", "NONE"}:
        raise GrantError("INSTRUCTION_INCOMPLETE")
    if fields["side"] in {"", "NONE"} or fields["entry"] in {"", "NONE"}:
        raise GrantError("INSTRUCTION_INCOMPLETE")
    if fields["quantity"] in {"", "NONE"}:
        raise GrantError("INSTRUCTION_INCOMPLETE")
    if fields["order_type"] in {"", "NONE"} or fields["time_in_force"] in {"", "NONE"}:
        raise GrantError("INSTRUCTION_INCOMPLETE")
    if fields["candidate_id"] in {"", "NONE"} or fields["content_digest"] in {
        "",
        "NONE",
        "UNAVAILABLE",
    }:
        raise GrantError("PROVENANCE_REJECTED")
    try:
        quantity = Decimal(fields["quantity"])
        limit_price = Decimal(fields["entry"])
    except (InvalidOperation, ValueError):
        raise GrantError("INSTRUCTION_INCOMPLETE") from None
    if quantity != MAX_QTY:
        raise GrantError("QUANTITY_REJECTED")
    if instrument != SYMBOL:
        raise GrantError("CAMPAIGN_EXTENSION_REQUIRED")
    if fields["order_intent"] != "NONE" and fields["executable"] != "True":
        raise GrantError("RESEARCH_CANDIDATE_NOT_EXECUTABLE")
    if fields["executable"] != "True":
        raise GrantError("RESEARCH_CANDIDATE_NOT_EXECUTABLE")
    if not economic_admission_accepted() or fields["economic_admission"] != "True":
        raise GrantError("ECONOMIC_ADMISSION_DENIED")
    if fields["broker_submission"] != "True":
        raise GrantError("BROKER_SUBMISSION_DENIED")
    stop_price, take_profit_limit = _authenticated_protection(fields)
    time_exit = _authenticated_time_exit(fields)
    return ExecutableStatsEdgeInstruction(
        instruction_id=fields["candidate_id"],
        provenance_id=fields["content_digest"],
        authenticity="AUTHENTICATED",
        completeness="COMPLETE",
        current_validity="CURRENT",
        historical_replay=False,
        symbol=instrument,
        side=fields["side"],
        quantity=quantity,
        limit_price=limit_price,
        order_type=fields["order_type"],
        time_in_force=fields["time_in_force"],
        amendment_of=None,
        campaign_eligible=True,
        stop_price=stop_price,
        take_profit_limit=take_profit_limit,
        time_exit=time_exit,
    )


def _authenticated_protection(
    fields: dict[str, str],
) -> tuple[Decimal | None, Decimal | None]:
    """Retain authenticated stop and target. Missing values are never invented."""

    stop_raw = fields.get("stop_loss", "")
    targets_raw = fields.get("targets", "")
    stop_present = stop_raw not in {"", "NONE", "UNAVAILABLE"}
    targets_present = targets_raw not in {"", "NONE", "UNAVAILABLE"}
    if not stop_present and not targets_present:
        return None, None
    if not stop_present or not targets_present:
        raise GrantError("PROTECTION_INCOMPLETE")
    targets = [item.strip() for item in targets_raw.split(",") if item.strip()]
    if len(targets) != 1:
        raise GrantError("MULTIPLE_TARGETS_UNSUPPORTED")
    try:
        stop_price = Decimal(stop_raw)
        take_profit_limit = Decimal(targets[0])
    except (InvalidOperation, ValueError):
        raise GrantError("PROTECTION_INCOMPLETE") from None
    if stop_price <= 0 or take_profit_limit <= 0:
        raise GrantError("PROTECTION_INCOMPLETE")
    return stop_price, take_profit_limit


def _authenticated_time_exit(fields: dict[str, str]) -> str | None:
    raw = fields.get("time_exit", fields.get("time_rules", ""))
    if raw in {"", "NONE", "UNAVAILABLE"}:
        return None
    return raw


def load_captured_handoff_file(path: str) -> str:
    """Read one operator-captured Lane 3 packet. This does not poll Gmail."""

    if type(path) is not str or path == "":
        raise GrantError("STATSEDGE_EXECUTABLE_HANDOFF_ABSENT")
    target = Path(path)
    if target.is_symlink() or not target.is_file():
        raise GrantError("STATSEDGE_EXECUTABLE_HANDOFF_ABSENT")
    try:
        packet = target.read_text(encoding="utf-8")
    except OSError:
        raise GrantError("STATSEDGE_EXECUTABLE_HANDOFF_ABSENT") from None
    if FORWARD_HANDOFF_BANNER not in packet:
        raise GrantError("STATSEDGE_EXECUTABLE_HANDOFF_ABSENT")
    return packet


def published_handoff_path() -> str:
    """Return the established Lane 3 plaintext handoff path. Never polls Gmail."""

    captured = os.environ.get("LANE2_STATSEDGE_HANDOFF_PATH", "")
    if type(captured) is str and captured != "":
        return captured
    try:
        from swingtrade.statsedge_authenticated_handoff import default_handoff_root

        candidate = default_handoff_root() / "forward-test-b-handoff.txt"
    except Exception:
        return ""
    if candidate.is_symlink() or not candidate.is_file():
        return ""
    return str(candidate)


def _instruction_grant_path(handoff_path: str) -> Path:
    named = os.environ.get("LANE3_STATSEDGE_INSTRUCTION_GRANT_PATH", "")
    if type(named) is str and named != "":
        return Path(named)
    if handoff_path:
        return Path(handoff_path).parent / "instruction-grant.json"
    from swingtrade.statsedge_authenticated_handoff import default_handoff_root

    return default_handoff_root() / "instruction-grant.json"


def require_published_instruction_grant(
    packet: str,
    instruction: ExecutableStatsEdgeInstruction,
    *,
    handoff_path: str = "",
    now: int | None = None,
) -> None:
    """Refuse a packet that is not bound to one current instruction grant."""

    fields = parse_forward_handoff_packet(packet)
    fingerprint = fields.get("source_fingerprint", "")
    path = _instruction_grant_path(handoff_path)
    if path.is_symlink() or not path.is_file():
        raise GrantError("INSTRUCTION_GRANT_DENIED")
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        raise GrantError("INSTRUCTION_GRANT_DENIED") from None
    document = load_instruction_grant(raw)
    current = int(time.time()) if now is None else now
    if not evaluate_instruction_grant(
        document,
        now=current,
        instruction_id=instruction.instruction_id,
        content_digest=instruction.provenance_id,
        source_fingerprint=fingerprint,
        instrument=instruction.symbol,
        direction=instruction.side,
        entry=fields.get("entry", ""),
    ):
        raise GrantError("INSTRUCTION_GRANT_DENIED")


def load_statsedge_for_public_cli(
    packet: str | None = None,
) -> ExecutableStatsEdgeInstruction | None:
    """Load one authentic executable instruction for the public CLI.

    Production discovery never converts retained research into an order.
    Absent executable packets stay absent. Economic admission stays closed
    until the accepted Operator decision exists. A captured packet file is
    the cross-process handoff. In-process drain remains the same-run path.
    Instruction-specific grant mismatch fails closed.
    """

    handoff_path = ""
    if packet is None:
        captured = os.environ.get("LANE2_STATSEDGE_HANDOFF_PATH", "")
        if type(captured) is str and captured != "":
            handoff_path = captured
            packet = load_captured_handoff_file(captured)
        else:
            published = published_handoff_path()
            if published:
                handoff_path = published
                packet = load_captured_handoff_file(published)
            else:
                packets: tuple[str, ...] = ()
                try:
                    from swingtrade.group4_email.signal_eligibility import (
                        drain_forward_handoffs,
                    )

                    packets = drain_forward_handoffs()
                except Exception:
                    packets = ()
                if not packets:
                    return None
                if len(packets) != 1:
                    raise GrantError("INSTRUCTION_INCOMPLETE")
                packet = packets[0]
    instruction = instruction_from_forward_handoff(packet)
    require_published_instruction_grant(
        packet,
        instruction,
        handoff_path=handoff_path,
    )
    return instruction
