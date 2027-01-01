"""Lane 3A adapter for scheduled Gmail acquisition.

The protected poll-once entrypoint currently delivers acquired messages only
to the research store. This module is the Lane 3A-owned hook for that
accepted ``on_research`` extension point. It does not poll Gmail, modify the
scheduler, or enable the production feature gate.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from sqlalchemy.engine import Engine

from swingtrade.group4_email.signal_candidate import SignalCandidate
from swingtrade.lane3a.classification import (
    ClassifiedTradeIdea,
    TradeIdeaObservation,
    classify_trade_idea,
    observation_from_authenticated_source,
)
from swingtrade.lane3a.durability import persist_completion_request
from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.gate import workflow_enabled
from swingtrade.lane3a.gmail_mime import build_request_mime
from swingtrade.lane3a.production_path import IntakeResult, intake_authenticated_instruction
from swingtrade.lane3a.types import IdeaClassification
from swingtrade.lane3a.workflow import WorkflowContext, detect_and_prepare

_EASTERN = ZoneInfo("America/New_York")


@dataclass(frozen=True)
class ScheduledRetention:
    """Durable supplemental outcome for one acquired message."""

    idea: ClassifiedTradeIdea | None
    intake: IntakeResult | None
    retained: bool
    bypass_primary: bool
    skipped_reason: str


def poll_once_research_hook_is_primary_only(source: str) -> bool:
    """True when scheduled poll-once still wires research delivery only."""

    return "on_research=_research" in source and "retain_scheduled_acquired" not in source


def wrap_research_hook(
    primary: Callable[[object], None],
    supplemental: Callable[[object], None],
) -> Callable[[object], None]:
    """Run primary research delivery, then Lane 3A retention, before checkpoint."""

    def _hook(message: object) -> None:
        primary(message)
        supplemental(message)

    return _hook


def observation_from_acquired(
    message: object,
    *,
    source_fingerprint: str | None = None,
) -> tuple[SignalCandidate, TradeIdeaObservation, ClassifiedTradeIdea]:
    """Classify one already-acquired scheduled message. MIME is not retained."""

    digest = str(getattr(message, "content_digest", ""))
    provider_id = str(getattr(message, "provider_message_id", ""))
    if len(digest) != 64:
        raise TradeCompletionRejected("PROVENANCE_REJECTED")
    fingerprint = source_fingerprint or hashlib.sha256(
        f"{digest}|{provider_id}".encode()
    ).hexdigest()
    candidate = _candidate_from_acquired_message(message)
    recovered = " ".join(
        (
            str(getattr(message, "subject", "")),
            " ".join(str(item) for item in getattr(message, "supporting_spans", ())),
            " ".join(str(item) for item in getattr(message, "mentioned_symbols", ())),
            str(getattr(message, "extracted_symbol", "")),
            str(getattr(message, "instrument_evidence", "")),
        )
    )
    observation = observation_from_authenticated_source(
        candidate,
        sanitized_text=recovered,
        source_instruction_id=provider_id or digest,
        source_content_digest=digest,
        source_fingerprint=fingerprint,
        source_received_at=_received_at(message),
        duplicate=bool(getattr(message, "duplicate", False)),
    )
    return candidate, observation, classify_trade_idea(observation)


def retain_scheduled_acquired(
    message: object,
    context: WorkflowContext,
    *,
    sender: str,
    engine: Engine | None = None,
    raw_mime: bytes | None = None,
) -> ScheduledRetention:
    """Retain an incomplete acquired idea before checkpoint advancement.

    When the production gate is closed, primary acquisition is unchanged.
    When the gate is open, retention failure prevents silent discard.
    """

    if not workflow_enabled():
        return ScheduledRetention(
            None, None, False, False, "TRADE_COMPLETION_EMAIL_WORKFLOW_DISABLED"
        )
    if raw_mime is not None:
        fingerprint = hashlib.sha256(
            str(getattr(message, "content_digest", "")).encode()
        ).hexdigest()
        intake = intake_authenticated_instruction(
            raw_mime,
            context,
            source_instruction_id=str(getattr(message, "provider_message_id", "")),
            source_fingerprint=fingerprint,
            source_received_at=_received_at(message),
            sender=sender,
            engine=engine,
        )
        return ScheduledRetention(
            intake.idea,
            intake,
            intake.prepared is not None,
            intake.primary_lane3_bypass,
            "",
        )
    _candidate, observation, idea = observation_from_acquired(message)
    if idea.classification == IdeaClassification.COMPLETE_INSTRUCTION_CANDIDATE.value:
        return ScheduledRetention(idea, None, False, True, "")
    if idea.classification != IdeaClassification.TRADE_IDEA_NEEDS_COMPLETION.value:
        return ScheduledRetention(idea, None, False, False, idea.classification)
    prepared = detect_and_prepare(observation, context)
    mime = build_request_mime(prepared.email, sender=sender, allow_synthetic=True)
    durable = None
    if engine is not None:
        durable = persist_completion_request(
            engine,
            source_instruction_id=idea.source_instruction_id,
            source_content_digest=idea.source_content_digest,
            source_fingerprint=idea.source_fingerprint,
            approval_request_id=prepared.record.request_id,
            campaign_id=context.campaign_id,
            completion_revision=prepared.record.completion_revision,
            expires_at=datetime.fromtimestamp(context.expires_at, tz=UTC),
            recorded_at=datetime.fromtimestamp(context.now, tz=UTC),
        )
    intake = IntakeResult(_candidate, idea, False, prepared, mime, durable)
    return ScheduledRetention(idea, intake, True, False, "")


def retain_scheduled_mime(
    raw: bytes,
    context: WorkflowContext,
    *,
    source_instruction_id: str,
    source_fingerprint: str,
    source_received_at: datetime,
    sender: str,
    engine: Engine | None = None,
) -> IntakeResult:
    """Classify and durably retain one scheduled MIME payload."""

    return intake_authenticated_instruction(
        raw,
        context,
        source_instruction_id=source_instruction_id,
        source_fingerprint=source_fingerprint,
        source_received_at=source_received_at,
        sender=sender,
        engine=engine,
    )


def _candidate_from_acquired_message(message: object) -> SignalCandidate:
    omitted = str(getattr(message, "completeness", "")) == "UNSAFE_TO_EXTRACT"
    return SignalCandidate(
        category=str(getattr(message, "signal_category", "")),
        relevant=bool(getattr(message, "signal_relevant", False)),
        completeness=str(getattr(message, "completeness", "")),
        evidence_basis=str(getattr(message, "evidence_basis", "")),
        rfc_recognized=bool(getattr(message, "rfc_recognized", False)),
        source_authentication=str(getattr(message, "source_authentication", "")),
        symbol=str(getattr(message, "extracted_symbol", "")),
        asset_class="",
        direction=str(getattr(message, "extracted_direction", "")),
        entry_text=str(getattr(message, "entry_text", "")),
        stop_text=str(getattr(message, "stop_text", "")),
        target_text=str(getattr(message, "target_text", "")),
        timing_text=str(getattr(message, "timing_text", "")),
        missing_fields=tuple(getattr(message, "missing_fields", ())),
        candidate_id=str(getattr(message, "candidate_id", "")),
        trade_horizon=str(getattr(message, "trade_horizon", "UNKNOWN")),
        content_role=str(getattr(message, "content_role", "UNKNOWN")),
        mime_bytes=0,
        visible_text_bytes=0,
        omitted=omitted,
        omit_reason="",
        supporting_spans=tuple(getattr(message, "supporting_spans", ())),
        receipt_id="UNAVAILABLE",
        timing_resolution=str(getattr(message, "timing_resolution", "ABSENT")),
        ambiguity=str(getattr(message, "ambiguity", "")),
        mentioned_symbols=tuple(getattr(message, "mentioned_symbols", ())),
        validated_instrument=str(getattr(message, "validated_instrument", "")),
        trade_instrument=str(getattr(message, "trade_instrument", "")),
        instrument_confidence=str(getattr(message, "instrument_confidence", "NONE")),
        instrument_evidence=str(getattr(message, "instrument_evidence", "")),
        article_access=str(getattr(message, "article_access", "")),
        auth_trust_limitation=str(getattr(message, "auth_trust_limitation", "")),
    )


def _received_at(message: object) -> datetime:
    raw = str(getattr(message, "received_at", "")).strip()
    if raw == "":
        return datetime.now(tz=UTC)
    try:
        parsed = datetime.fromisoformat(raw)
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=_EASTERN)
        return parsed
    except ValueError:
        pass
    try:
        naive = datetime.strptime(raw[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError as error:
        raise TradeCompletionRejected("NAIVE_TIMESTAMP_REJECTED") from error
    return naive.replace(tzinfo=_EASTERN)
