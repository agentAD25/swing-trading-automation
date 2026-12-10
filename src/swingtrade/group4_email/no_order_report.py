"""Local no-order candidate report. This is not an execution ticket."""

from __future__ import annotations

from dataclasses import dataclass

from swingtrade.group4_email.normalize import inspect_visible_source
from swingtrade.group4_email.signal_candidate import (
    SignalCandidate,
    classify_signal,
    no_order_handoff,
    operator_research_class,
    research_watchlist,
)
from swingtrade.group4_email.signal_taxonomy import SignalCategory
from swingtrade.group4_email.source_authentication import assess_source_authentication

REPORT_BANNER = "NO_ORDER_SIGNAL_CANDIDATES"

SUBJECT_ONLY_BASELINE: tuple[tuple[str, str], ...] = (
    ("bitcoin-plan", "Bitcoin market plan for Monday"),
    ("santa-rally", "Santa Claus Rally commentary"),
    ("palo-alto", "Palo Alto evening note"),
    ("rxst-pick", "Evening Note: free pick RXST"),
    ("npk-pick", "Free pick NPK at $155.92"),
    ("rubrik-buy", "Rubrik: Here's my exact buy"),
    ("ebay-buy", "eBay: Here's my exact buy"),
    ("hedge-fund", "Hedge-fund market commentary"),
    ("completed-sell", "Completed sell order reporting +36%"),
    ("npk-monday", "National Presto plan for Monday"),
)


@dataclass(frozen=True)
class ReportRow:
    subject: str
    received_at: str
    candidate: SignalCandidate
    disposition: str
    duplicate: bool
    content_digest: str = ""
    provider_ref: str = ""


def render_no_order_report(rows: tuple[ReportRow, ...]) -> str:
    lines = [
        REPORT_BANNER,
        "economic_dispatch=False",
        "order_intent=NONE",
        "actionable_orders=0",
        f"row_count={len(rows)}",
    ]
    for index, row in enumerate(rows, start=1):
        candidate = row.candidate
        digest = row.content_digest
        handoff = no_order_handoff(candidate, digest)
        mentions = ",".join(candidate.mentioned_symbols) or "NONE"
        spans = " | ".join(candidate.supporting_spans) or "NONE"
        lines.extend(
            [
                f"item={index}",
                f"provider_ref={row.provider_ref or 'NONE'}",
                f"subject={row.subject}",
                f"received={row.received_at}",
                f"content_digest={digest or 'NONE'}",
                f"evidence_basis={candidate.evidence_basis}",
                f"article_access={candidate.article_access}",
                f"mentioned_symbols={mentions}",
                f"validated_instrument={candidate.validated_instrument or 'NONE'}",
                f"trade_instrument={candidate.trade_instrument or 'NONE'}",
                f"instrument_confidence={candidate.instrument_confidence}",
                f"instrument_evidence={candidate.instrument_evidence or 'NONE'}",
                f"signal_category={candidate.category}",
                f"trade_horizon={candidate.trade_horizon}",
                f"content_role={candidate.content_role}",
                f"extracted_symbol={candidate.symbol or 'NONE'}",
                f"direction={candidate.direction or 'NONE'}",
                f"entry={candidate.entry_text or 'NONE'}",
                f"stop={candidate.stop_text or 'NONE'}",
                f"target={candidate.target_text or 'NONE'}",
                f"timing={candidate.timing_text or 'NONE'}",
                f"timing_resolution={candidate.timing_resolution}",
                f"completeness={candidate.completeness}",
                f"missing={','.join(candidate.missing_fields) or 'NONE'}",
                f"ambiguity={candidate.ambiguity or 'NONE'}",
                f"research_watchlist={research_watchlist(candidate)}",
                f"operator_research_class={operator_research_class(candidate)}",
                f"source_authentication={candidate.source_authentication}",
                f"auth_trust_limitation={candidate.auth_trust_limitation}",
                f"supporting_spans={spans}",
                f"candidate_id={candidate.candidate_id or 'NONE'}",
                f"duplicate={str(row.duplicate).lower()}",
                f"disposition={row.disposition}",
                f"signal_relevant={str(candidate.relevant).lower()}",
                f"handoff={'yes' if handoff is not None else 'no'}",
                "order_intent=NONE",
            ]
        )
    lines.append(REPORT_BANNER)
    return "\n".join(lines)


def subject_only_baseline_report() -> str:
    """Classify Operator subject descriptions. These are not inspected bodies."""

    rows: list[ReportRow] = []
    for provider_id, subject in SUBJECT_ONLY_BASELINE:
        candidate = classify_signal(
            subject=subject,
            visible=None,
            authentication=assess_source_authentication(b""),
            provider_message_id=provider_id,
        )
        rows.append(
            ReportRow(
                subject=subject,
                received_at="SUBJECT_ONLY",
                candidate=candidate,
                disposition="NO_ORDER",
                duplicate=False,
                content_digest="",
                provider_ref=provider_id,
            )
        )
    return render_no_order_report(tuple(rows))


def report_from_mime(
    *,
    subject: str,
    received_at: str,
    mime: bytes,
    provider_message_id: str,
    disposition: str,
    duplicate: bool = False,
) -> ReportRow:
    visible = inspect_visible_source(mime)
    candidate = classify_signal(
        subject=subject,
        visible=visible,
        authentication=assess_source_authentication(mime),
        provider_message_id=provider_message_id,
    )
    return ReportRow(
        subject=subject,
        received_at=received_at,
        candidate=candidate,
        disposition=disposition,
        duplicate=duplicate,
        content_digest=visible.content_digest,
        provider_ref=provider_message_id,
    )


def commentary_not_new_entry(candidate: SignalCandidate) -> bool:
    return candidate.category in {
        SignalCategory.MARKET_COMMENTARY.value,
        SignalCategory.COMPLETED_HISTORICAL_TRADE.value,
        SignalCategory.EDUCATIONAL_EXAMPLE.value,
        SignalCategory.SUBSCRIPTION_PREVIEW.value,
        SignalCategory.INSUFFICIENT_INFORMATION.value,
    }
