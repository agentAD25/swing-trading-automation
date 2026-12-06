"""Read-only natural-language signal candidates. No OrderIntent is produced."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from swingtrade.group4_email.normalize import VisibleSource
from swingtrade.group4_email.signal_taxonomy import (
    RELEVANT_CATEGORIES,
    Completeness,
    ContentRole,
    EvidenceBasis,
    SignalCategory,
    SourceAuth,
    TradeHorizon,
)
from swingtrade.group4_email.source_authentication import SourceAssessment

_COMPLETED = re.compile(
    r"(?i)\b(?:sold|closed\s+the\s+trade|booked|already\s+sold|took\s+profit|"
    r"locked\s+in|completed\s+sell|exited|sell\s+order\s+filled)\b"
)
_GAIN = re.compile(r"(?i)(?:\+|up\s+)\d+(?:\.\d+)?\s*%")
_EXACT_BUY = re.compile(r"(?i)\b(?:here['\u2019]?s\s+my\s+exact\s+buy|exact\s+buy)\b")
_FREE_PICK = re.compile(r"(?i)\b(?:free\s+pick|subscribers?\s+only|upgrade\s+to)\b")
_CONDITIONAL = re.compile(
    r"(?i)\b(?:only\s+if|if\s+it\s+|watch(?:ing)?\s+for|plan\s+for\s+"
    r"(?:monday|tuesday|wednesday|thursday|friday)|conditional|wait\s+for)\b"
)
_COMMENTARY = re.compile(
    r"(?i)\b(?:market\s+plan|rally|commentary|evening\s+note|hedge\s*fund|"
    r"outlook|what\s+i['\u2019]?m\s+watching|santa\s+claus)\b"
)
_EDUCATIONAL = re.compile(
    r"(?i)\b(?:example|for\s+illustration|hypothetical|not\s+(?:a\s+)?(?:trade\s+)?advice)\b"
)
_EXIT = re.compile(
    r"(?i)\b(?:sell\s+half|trim|reduce|take\s+off|raise\s+the\s+stop|move\s+the\s+stop)\b"
)
_AMEND = re.compile(
    r"(?i)\b(?:amend(?:ment)?|cancel\s+the\s+(?:buy|order)|replace\s+the\s+(?:buy|order))\b"
)
_TICKER_DOLLAR = re.compile(r"\$([A-Z]{2,5})\b")
_TICKER_LABEL = re.compile(r"(?i)\b(?:ticker|symbol)\s*:\s*([A-Z]{1,5})\b")
_TICKER_NEAR_VERB = re.compile(
    r"(?i)\b(?:buy|sell|sold|short)\s+(?:(?:the|my|an?)\s+)?\$?([A-Z]{2,5})\b"
)
_ENTRY_PRICE = re.compile(
    r"(?i)\b(?:buy|entry|limit\s+buy|stop\s+buy)\b.{0,40}?\$(\d+(?:\.\d+)?)\b"
)
_QUOTED_PRICE = re.compile(
    r"(?i)\b(?:quoted|quote|last|trading(?:\s+at)?|closed\s+at|around)\b.{0,24}?\$(\d+(?:\.\d+)?)"
)
_STOP = re.compile(
    r"(?i)\b(?:stop(?:-|\s*)loss|invalidat(?:e|ion)|protective\s+stop)\b.{0,24}?\$(\d+(?:\.\d+)?)"
)
_TARGET = re.compile(r"(?i)\b(?:target|take\s+profit)\b.{0,24}?\$(\d+(?:\.\d+)?)")
_SPAN_LIMIT = 240


@dataclass(frozen=True)
class SignalCandidate:
    """Sanitized candidate. Supporting spans stay within the retention cap."""

    category: str
    relevant: bool
    completeness: str
    evidence_basis: str
    rfc_recognized: bool
    source_authentication: str
    symbol: str
    asset_class: str
    direction: str
    entry_text: str
    stop_text: str
    target_text: str
    timing_text: str
    missing_fields: tuple[str, ...]
    candidate_id: str
    trade_horizon: str
    content_role: str
    mime_bytes: int
    visible_text_bytes: int
    omitted: bool
    omit_reason: str
    supporting_spans: tuple[str, ...]
    receipt_id: str


def classify_signal(
    *,
    subject: str,
    visible: VisibleSource | None,
    authentication: SourceAssessment,
    provider_message_id: str,
    thread_id: str = "",
) -> SignalCandidate:
    """Classify one message from visible text. A subject is never an order."""

    subject_text = _clip(subject)
    rfc_recognized = bool(visible is not None and visible.rfc_kind == "RECOGNIZED")
    auth = authentication.assessment
    if authentication.from_display_trusted:
        auth = SourceAuth.DISPLAY_NAME_UNTRUSTED.value
    mime_bytes = 0 if visible is None else visible.mime_bytes
    visible_bytes = 0 if visible is None else visible.visible_text_bytes
    omitted = True if visible is None else visible.omitted
    omit_reason = "BODY_UNAVAILABLE" if visible is None else (visible.omit_reason or "")
    digest = "" if visible is None else visible.content_digest
    if visible is None or omitted or visible.visible_text is None:
        basis = (
            EvidenceBasis.SUBJECT_ONLY.value
            if subject_text
            else EvidenceBasis.METADATA_ONLY.value
        )
        if visible is not None and omitted:
            basis = EvidenceBasis.VISIBLE_TEXT_INCOMPLETE.value
        category, horizon, role = _from_subject(subject_text)
        missing: tuple[str, ...] = ("visible_body",)
        if omitted and omit_reason:
            missing = ("visible_body", omit_reason)
        return _candidate(
            category=category,
            relevant=False,
            completeness=Completeness.UNSAFE_TO_EXTRACT.value
            if omitted and visible is not None
            else Completeness.BODY_UNAVAILABLE.value,
            evidence_basis=basis,
            rfc_recognized=rfc_recognized,
            source_authentication=auth,
            symbol="",
            direction="",
            entry_text="",
            stop_text="",
            target_text="",
            timing_text="",
            missing_fields=missing,
            candidate_id=_candidate_id(provider_message_id, digest, category, ""),
            trade_horizon=horizon,
            content_role=role,
            mime_bytes=mime_bytes,
            visible_text_bytes=visible_bytes,
            omitted=True,
            omit_reason=omit_reason,
            supporting_spans=(subject_text,) if subject_text else (),
        )

    text = visible.visible_text
    haystack = f"{subject_text}\n{text}"
    symbol = _symbol(haystack)
    entry = _span(_ENTRY_PRICE, haystack)
    quoted = _span(_QUOTED_PRICE, haystack)
    if quoted and not entry:
        entry = ""
    stop = _span(_STOP, haystack)
    target = _span(_TARGET, haystack)
    category, horizon, role, direction = _from_body(haystack, symbol, entry)
    missing = _missing(category, symbol, direction, entry, stop)
    complete = (
        category in RELEVANT_CATEGORIES
        and not missing
        and bool(symbol)
        and bool(entry or category is not SignalCategory.NEW_ENTRY_CANDIDATE)
    )
    if category == SignalCategory.NEW_ENTRY_CANDIDATE and not entry:
        complete = False
        if "entry_price_or_trigger" not in missing:
            missing = (*missing, "entry_price_or_trigger")
    completeness = (
        Completeness.COMPLETE_FOR_REVIEW.value if complete else Completeness.INCOMPLETE.value
    )
    relevant = category in RELEVANT_CATEGORIES
    spans = tuple(
        item
        for item in (subject_text, _clip(symbol), _clip(entry), _clip(stop), _clip(target))
        if item
    )
    return _candidate(
        category=category.value if isinstance(category, SignalCategory) else category,
        relevant=relevant,
        completeness=completeness,
        evidence_basis=EvidenceBasis.FULL_VISIBLE_TEXT.value,
        rfc_recognized=rfc_recognized,
        source_authentication=auth,
        symbol=symbol,
        direction=direction,
        entry_text=_clip(entry),
        stop_text=_clip(stop),
        target_text=_clip(target),
        timing_text=_clip(_timing(haystack)),
        missing_fields=missing,
        candidate_id=_candidate_id(
            provider_message_id,
            digest,
            category.value if isinstance(category, SignalCategory) else category,
            symbol,
        ),
        trade_horizon=horizon,
        content_role=role,
        mime_bytes=mime_bytes,
        visible_text_bytes=visible_bytes,
        omitted=False,
        omit_reason="",
        supporting_spans=spans,
    )


def _from_subject(subject: str) -> tuple[str, str, str]:
    if not subject:
        return (
            SignalCategory.INSUFFICIENT_INFORMATION.value,
            TradeHorizon.UNKNOWN.value,
            ContentRole.UNKNOWN.value,
        )
    if _COMPLETED.search(subject) or _GAIN.search(subject):
        return (
            SignalCategory.COMPLETED_HISTORICAL_TRADE.value,
            TradeHorizon.COMPLETED.value,
            ContentRole.RETROSPECTIVE.value,
        )
    if _FREE_PICK.search(subject):
        return (
            SignalCategory.SUBSCRIPTION_PREVIEW.value,
            TradeHorizon.UNKNOWN.value,
            ContentRole.RECOMMENDATION.value,
        )
    if _EXACT_BUY.search(subject):
        return (
            SignalCategory.NEW_ENTRY_CANDIDATE.value,
            TradeHorizon.UNKNOWN.value,
            ContentRole.RECOMMENDATION.value,
        )
    if _COMMENTARY.search(subject) or _EDUCATIONAL.search(subject):
        role = (
            ContentRole.EXAMPLE.value
            if _EDUCATIONAL.search(subject)
            else ContentRole.OPINION.value
        )
        return SignalCategory.MARKET_COMMENTARY.value, TradeHorizon.UNKNOWN.value, role
    if _CONDITIONAL.search(subject):
        return (
            SignalCategory.CONDITIONAL_ENTRY.value,
            TradeHorizon.FUTURE.value,
            ContentRole.RECOMMENDATION.value,
        )
    return (
        SignalCategory.INSUFFICIENT_INFORMATION.value,
        TradeHorizon.UNKNOWN.value,
        ContentRole.UNKNOWN.value,
    )


def _from_body(
    text: str,
    symbol: str,
    entry: str,
) -> tuple[SignalCategory, str, str, str]:
    if _EDUCATIONAL.search(text):
        return (
            SignalCategory.EDUCATIONAL_EXAMPLE,
            TradeHorizon.UNKNOWN.value,
            ContentRole.EXAMPLE.value,
            "",
        )
    if _COMPLETED.search(text) or (_GAIN.search(text) and not _EXACT_BUY.search(text)):
        direction = "EXIT" if re.search(r"(?i)\bsold\b", text) else ""
        return (
            SignalCategory.COMPLETED_HISTORICAL_TRADE,
            TradeHorizon.COMPLETED.value,
            ContentRole.RETROSPECTIVE.value,
            direction,
        )
    if _AMEND.search(text):
        return (
            SignalCategory.AMENDMENT_OR_CANCELLATION,
            TradeHorizon.CURRENT.value,
            ContentRole.RECOMMENDATION.value,
            "",
        )
    if _EXIT.search(text) and not _EXACT_BUY.search(text):
        return (
            SignalCategory.EXIT_OR_REDUCTION,
            TradeHorizon.CURRENT.value,
            ContentRole.RECOMMENDATION.value,
            "EXIT",
        )
    if _FREE_PICK.search(text) and not entry:
        return (
            SignalCategory.SUBSCRIPTION_PREVIEW,
            TradeHorizon.UNKNOWN.value,
            ContentRole.RECOMMENDATION.value,
            "LONG" if symbol else "",
        )
    if _CONDITIONAL.search(text) and (symbol or _EXACT_BUY.search(text)):
        return (
            SignalCategory.CONDITIONAL_ENTRY,
            TradeHorizon.FUTURE.value,
            ContentRole.RECOMMENDATION.value,
            "LONG",
        )
    if _EXACT_BUY.search(text) or (symbol and entry):
        return (
            SignalCategory.NEW_ENTRY_CANDIDATE,
            TradeHorizon.CURRENT.value,
            ContentRole.RECOMMENDATION.value,
            "LONG",
        )
    if _COMMENTARY.search(text) or not symbol:
        return (
            SignalCategory.MARKET_COMMENTARY,
            TradeHorizon.UNKNOWN.value,
            ContentRole.OPINION.value,
            "",
        )
    return (
        SignalCategory.UNSUPPORTED_OR_AMBIGUOUS,
        TradeHorizon.UNKNOWN.value,
        ContentRole.UNKNOWN.value,
        "",
    )


def _symbol(text: str) -> str:
    labeled = _TICKER_LABEL.search(text)
    if labeled:
        return _ascii_symbol(labeled.group(1))
    dollar = _TICKER_DOLLAR.search(text)
    if dollar:
        return _ascii_symbol(dollar.group(1))
    near = _TICKER_NEAR_VERB.search(text)
    if near:
        token = near.group(1).upper()
        if token not in {"THE", "FOR", "AND", "THIS"}:
            return _ascii_symbol(token)
    return ""


def _ascii_symbol(token: str) -> str:
    if any(ord(character) > 127 for character in token):
        return ""
    return token


def _span(pattern: re.Pattern[str], text: str) -> str:
    match = pattern.search(text)
    if match is None:
        return ""
    return _clip(match.group(0))


def _timing(text: str) -> str:
    match = re.search(
        r"(?i)\b(?:monday|tuesday|wednesday|thursday|friday|at\s+the\s+open|after\s+hours)\b",
        text,
    )
    return match.group(0) if match else ""


def _missing(
    category: SignalCategory | str,
    symbol: str,
    direction: str,
    entry: str,
    stop: str,
) -> tuple[str, ...]:
    if category not in RELEVANT_CATEGORIES and category not in {
        SignalCategory.NEW_ENTRY_CANDIDATE,
        SignalCategory.CONDITIONAL_ENTRY,
    }:
        return ()
    missing: list[str] = []
    if not symbol:
        missing.append("symbol")
    if not direction:
        missing.append("direction")
    if category in {SignalCategory.NEW_ENTRY_CANDIDATE, SignalCategory.CONDITIONAL_ENTRY}:
        if not entry:
            missing.append("entry_price_or_trigger")
        if not stop:
            missing.append("stop_or_invalidation")
    return tuple(missing)


def _candidate_id(provider_id: str, digest: str, category: str, symbol: str) -> str:
    material = f"{provider_id}\n{digest}\n{category}\n{symbol}".encode()
    return hashlib.sha256(material).hexdigest()[:32]


def _clip(value: str) -> str:
    text = " ".join(value.split())
    if len(text) <= _SPAN_LIMIT:
        return text
    return text[:_SPAN_LIMIT]


def _candidate(
    *,
    category: str,
    relevant: bool,
    completeness: str,
    evidence_basis: str,
    rfc_recognized: bool,
    source_authentication: str,
    symbol: str,
    direction: str,
    entry_text: str,
    stop_text: str,
    target_text: str,
    timing_text: str,
    missing_fields: tuple[str, ...],
    candidate_id: str,
    trade_horizon: str,
    content_role: str,
    mime_bytes: int,
    visible_text_bytes: int,
    omitted: bool,
    omit_reason: str,
    supporting_spans: tuple[str, ...],
) -> SignalCandidate:
    asset = "EQUITY" if symbol and symbol.isalpha() else ("CRYPTO" if symbol == "BTC" else "")
    if re.search(r"(?i)\bbitcoin\b", " ".join(supporting_spans)):
        asset = "CRYPTO"
    return SignalCandidate(
        category=category,
        relevant=relevant,
        completeness=completeness,
        evidence_basis=evidence_basis,
        rfc_recognized=rfc_recognized,
        source_authentication=source_authentication,
        symbol=symbol,
        asset_class=asset,
        direction=direction,
        entry_text=entry_text,
        stop_text=stop_text,
        target_text=target_text,
        timing_text=timing_text,
        missing_fields=missing_fields,
        candidate_id=candidate_id,
        trade_horizon=trade_horizon,
        content_role=content_role,
        mime_bytes=mime_bytes,
        visible_text_bytes=visible_text_bytes,
        omitted=omitted,
        omit_reason=omit_reason,
        supporting_spans=supporting_spans,
        receipt_id="UNAVAILABLE",
    )
