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
_FREE_PICK = re.compile(r"(?i)\bfree\s+pick\b")
_CONDITIONAL = re.compile(
    r"(?i)\b(?:only\s+if|if\s+it\s+|watch(?:ing)?\s+for|plan\s+for\s+"
    r"(?:monday|tuesday|wednesday|thursday|friday)|conditional|wait\s+for|"
    r"good\s+for\s+(?:monday|tuesday|wednesday|thursday|friday)(?:\s+only)?|"
    r"(?:monday|tuesday|wednesday|thursday|friday)(?:-|\s+)only)\b"
)
_COMMENTARY = re.compile(
    r"(?i)\b(?:market\s+plan|rally|commentary|evening\s+note|hedge\s*fund|"
    r"outlook|what\s+i['\u2019]?m\s+watching|santa\s+claus)\b"
)
_EDUCATIONAL = re.compile(
    r"(?i)\b(?:for\s+illustration|hypothetical(?:\s+example)?|"
    r"educational\s+example|this\s+is\s+an\s+example)\b"
)
_HYPOTHETICAL = re.compile(
    r"(?i)\b(?:hypothetical(?:\s+example)?|for\s+illustration|this\s+is\s+an\s+example)\b"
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
    r"(?i)\b(?:buy|sell|sold|short)\s+(?:(?:the|my|an?)\s+)?\$([A-Z]{2,5})\b"
)
_TICKER_CONTEXT = re.compile(
    r"(?i)\b(?:free\s+pick|exact\s+buy(?:\s+in)?|ticker|symbol)\s+\$?([A-Z]{2,5})\b"
)
_TICKER_LEADING = re.compile(
    r"\b([A-Z]{2,5})\s+(?:free\s+pick|exact\s+buy|buy\s+limit)\b"
)
_TICKER_PAREN = re.compile(r"\(([A-Z]{2,5})\)")
_TICKER_UNFILLED = re.compile(r"\b([A-Z]{2,5})\s+did\s+not\s+fill\b")
_FILE_EXTENSIONS = frozenset(
    {
        "PDF",
        "CSV",
        "XLS",
        "XLSX",
        "XLSM",
        "DOCX",
        "PPTX",
        "HTML",
        "XML",
        "TXT",
        "JPEG",
        "JPG",
        "PNG",
        "GIF",
    }
)
_PAREN_DOCUMENT_LABELS = _FILE_EXTENSIONS | frozenset({"DOC", "PPT"})
_DOCUMENT_PREFIX = re.compile(
    r"(?i)\b(?:trade\s+sheet|sheet|workbook|attachment|file|document|"
    r"report|brochure|presentation|export)\s*$"
)
_PERFORMANCE_STAT = re.compile(
    r"(?i)\b(?:win\s+rate|backtest(?:ed|ing)?|historical\s+(?:win|performance))\b"
)
_TICKER_STOPWORDS = frozenset(
    {
        "THE",
        "FOR",
        "AND",
        "THIS",
        "THAT",
        "WITH",
        "FROM",
        "IN",
        "AT",
        "ON",
        "TO",
        "OF",
        "UP",
        "IT",
        "IS",
        "TODAY",
        "WEEK",
        "OPEN",
        "ONLY",
        "HALF",
        "STOP",
        "NOTE",
        "PLAN",
        "BUY",
        "SELL",
        "FREE",
        "PICK",
        "LONG",
        "CALL",
        "PUTS",
        "PUT",
        "HERE",
        "MY",
        "EXACT",
    }
)
_BOILERPLATE = re.compile(
    r"(?i)(?:unsubscribe|manage\s+subscription|view\s+in\s+browser|"
    r"all\s+rights\s+reserved|privacy\s+policy|"
    r"forward[- ]looking\s+statements)"
)
_PAYWALL = re.compile(
    r"(?i)\b(?:subscribers?\s+only|members?[- ]only|upgrade\s+to|paywall|"
    r"full\s+article|continue\s+reading|view\s+the\s+full|"
    r"subscription\s+boundary)\b"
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
_WATCHLIST_NONE = "NONE"
_WATCHLIST_PARTIAL = "PARTIAL_SUPPORTED"
_WATCHLIST_PAYWALL = "PAYWALL_PREVIEW"
_WATCHLIST_CONFLICT = "CONFLICTING_EVIDENCE"
_WATCHLIST_UNSAFE = "UNSAFE_BODY"
_SUPPORTED_INSTRUMENT = frozenset({"EXPLICIT_TICKER", "CONTEXT_TICKER", "AMBIGUOUS"})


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
    timing_resolution: str
    ambiguity: str
    mentioned_symbols: tuple[str, ...] = ()
    validated_instrument: str = ""
    trade_instrument: str = ""
    instrument_confidence: str = "NONE"
    instrument_evidence: str = ""
    article_access: str = "EMAIL_BODY_UNAVAILABLE"
    auth_trust_limitation: str = "TRUSTED_RECEIVER_UNAVAILABLE"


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
    trust_limit = authentication.trust_limitation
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
        mentions, confidence, evidence = _instrument_mentions(subject_text)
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
            timing_resolution="ABSENT",
            ambiguity="",
            trade_horizon=horizon,
            content_role=role,
            mime_bytes=mime_bytes,
            visible_text_bytes=visible_bytes,
            omitted=True,
            omit_reason=omit_reason,
            supporting_spans=(subject_text,) if subject_text else (),
            mentioned_symbols=mentions,
            validated_instrument="",
            trade_instrument="",
            instrument_confidence=confidence,
            instrument_evidence=evidence,
            article_access="EMAIL_BODY_UNAVAILABLE",
            auth_trust_limitation=trust_limit,
        )

    text = visible.visible_text
    haystack = f"{subject_text}\n{text}"
    main_text = _main_article(haystack)
    mentions, confidence, evidence = _instrument_mentions(main_text)
    symbol = "" if confidence == "AMBIGUOUS" or not mentions else mentions[0]
    unique_entries = _unique_entry_spans(main_text)
    entry = unique_entries[0] if len(unique_entries) == 1 else ""
    quoted = _span(_QUOTED_PRICE, main_text)
    if quoted and not entry:
        entry = ""
    if _FREE_PICK.search(main_text) and not _EXACT_BUY.search(main_text):
        entry = ""
    stop = _span(_STOP, main_text)
    target = _span(_TARGET, main_text)
    ambiguity = _ambiguity(confidence, unique_entries)
    category, horizon, role, direction = _from_body(main_text, symbol, entry)
    if category == SignalCategory.UNSUPPORTED_OR_AMBIGUOUS and not ambiguity:
        ambiguity = "MIXED_OR_CONFLICTING_STATEMENTS"
    selected_entry = entry
    if ambiguity:
        category = SignalCategory.UNSUPPORTED_OR_AMBIGUOUS
        horizon = TradeHorizon.UNKNOWN.value
        role = ContentRole.UNKNOWN.value
        direction = ""
        symbol = ""
        selected_entry = ""
    timing_text, timing_resolution = _timing_status(main_text)
    missing = _missing(category, symbol, direction, selected_entry, stop)
    if ambiguity:
        missing = tuple(dict.fromkeys((*missing, *ambiguity.split("+"), "ambiguous_selection")))
    complete = (
        category in RELEVANT_CATEGORIES
        and not missing
        and not ambiguity
        and bool(symbol)
        and bool(selected_entry or category is not SignalCategory.NEW_ENTRY_CANDIDATE)
    )
    if category == SignalCategory.NEW_ENTRY_CANDIDATE and not selected_entry:
        complete = False
        if "entry_price_or_trigger" not in missing:
            missing = (*missing, "entry_price_or_trigger")
    completeness = (
        Completeness.COMPLETE_FOR_REVIEW.value if complete else Completeness.INCOMPLETE.value
    )
    relevant = category in RELEVANT_CATEGORIES and not ambiguity
    trade_instrument = symbol if relevant and not ambiguity else ""
    article_access = (
        "PAYWALL_OR_PREVIEW" if _PAYWALL.search(haystack) else "EMAIL_BODY_ONLY"
    )
    if len(unique_entries) > 1:
        entry_spans = unique_entries
    elif selected_entry:
        entry_spans = (selected_entry,)
    else:
        entry_spans = ()
    spans = tuple(
        dict.fromkeys(
            item
            for item in (
                subject_text,
                _clip(evidence),
                *(_clip(item) for item in entry_spans),
                _clip(stop),
                _clip(target),
            )
            if item
        )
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
        entry_text=_clip(selected_entry),
        stop_text=_clip(stop),
        target_text=_clip(target),
        timing_text=_clip(timing_text),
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
        timing_resolution=timing_resolution,
        ambiguity=ambiguity,
        mentioned_symbols=mentions,
        validated_instrument=symbol,
        trade_instrument=trade_instrument,
        instrument_confidence=confidence,
        instrument_evidence=evidence,
        article_access=article_access,
        auth_trust_limitation=trust_limit,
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
    completed = bool(
        _COMPLETED.search(text)
        or (
            _GAIN.search(text)
            and not _EXACT_BUY.search(text)
            and not _PERFORMANCE_STAT.search(text)
        )
    )
    prospective = bool(_EXACT_BUY.search(text) or _CONDITIONAL.search(text) or (symbol and entry))
    if completed and prospective:
        return (
            SignalCategory.UNSUPPORTED_OR_AMBIGUOUS,
            TradeHorizon.UNKNOWN.value,
            ContentRole.UNKNOWN.value,
            "",
        )
    if completed:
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
    if _HYPOTHETICAL.search(text) and not completed:
        return (
            SignalCategory.EDUCATIONAL_EXAMPLE,
            TradeHorizon.UNKNOWN.value,
            ContentRole.EXAMPLE.value,
            "",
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
    if _FREE_PICK.search(text) and not entry:
        return (
            SignalCategory.SUBSCRIPTION_PREVIEW,
            TradeHorizon.UNKNOWN.value,
            ContentRole.RECOMMENDATION.value,
            "LONG" if symbol else "",
        )
    if _EDUCATIONAL.search(text) and not prospective and not completed:
        return (
            SignalCategory.EDUCATIONAL_EXAMPLE,
            TradeHorizon.UNKNOWN.value,
            ContentRole.EXAMPLE.value,
            "",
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


def _instrument_mentions(text: str) -> tuple[tuple[str, ...], str, str]:
    found: list[str] = []
    evidence: list[str] = []
    confidence = "NONE"
    for pattern, label in (
        (_TICKER_LABEL, "EXPLICIT_TICKER"),
        (_TICKER_PAREN, "EXPLICIT_TICKER"),
        (_TICKER_DOLLAR, "EXPLICIT_TICKER"),
        (_TICKER_LEADING, "CONTEXT_TICKER"),
        (_TICKER_CONTEXT, "CONTEXT_TICKER"),
        (_TICKER_NEAR_VERB, "CONTEXT_TICKER"),
    ):
        for match in pattern.finditer(text):
            token = match.group(1).upper()
            if token in _TICKER_STOPWORDS or not token.isalpha() or not match.group(1).isupper():
                continue
            if _document_label(text, match, token, parenthetical=pattern is _TICKER_PAREN):
                continue
            symbol = _ascii_symbol(token)
            if not symbol:
                continue
            if symbol not in found:
                found.append(symbol)
                evidence.append(_clip(match.group(0)))
            if confidence == "NONE" or label == "EXPLICIT_TICKER":
                confidence = label
    historical: list[str] = []
    for match in _TICKER_UNFILLED.finditer(text):
        token = match.group(1).upper()
        if token in _TICKER_STOPWORDS or not token.isalpha() or not match.group(1).isupper():
            continue
        if token in _FILE_EXTENSIONS:
            continue
        symbol = _ascii_symbol(token)
        if not symbol or symbol in found or symbol in historical:
            continue
        historical.append(symbol)
        evidence.append(_clip(match.group(0)))
    if len(found) > 1:
        confidence = "AMBIGUOUS"
    return tuple(dict.fromkeys((*found, *historical))), confidence, "; ".join(evidence)


def _unique_entry_spans(text: str) -> tuple[str, ...]:
    spans: list[str] = []
    seen: list[str] = []
    for match in _ENTRY_PRICE.finditer(text):
        price = match.group(1)
        if price in seen:
            continue
        seen.append(price)
        spans.append(_clip(match.group(0)))
    return tuple(spans)


def _main_article(text: str) -> str:
    kept: list[str] = []
    for line in text.splitlines():
        if _BOILERPLATE.search(line):
            continue
        kept.append(line)
    return "\n".join(kept) if kept else text


def _ambiguity(confidence: str, entries: tuple[str, ...]) -> str:
    parts: list[str] = []
    if confidence == "AMBIGUOUS":
        parts.append("MULTIPLE_SYMBOLS")
    if len(entries) > 1:
        parts.append("CONFLICTING_ENTRY_PRICES")
    return "+".join(parts)


def _ascii_symbol(token: str) -> str:
    if any(ord(character) > 127 for character in token):
        return ""
    return token


def _document_label(
    text: str, match: re.Match[str], token: str, *, parenthetical: bool
) -> bool:
    """Reject file-format labels. Genuine parenthetical tickers stay eligible."""

    if token in _FILE_EXTENSIONS:
        return True
    if parenthetical and token in _PAREN_DOCUMENT_LABELS:
        return True
    if parenthetical and _DOCUMENT_PREFIX.search(text[: match.start()]):
        return token in _PAREN_DOCUMENT_LABELS
    return False


def _span(pattern: re.Pattern[str], text: str) -> str:
    match = pattern.search(text)
    if match is None:
        return ""
    return _clip(match.group(0))


def _timing_status(text: str) -> tuple[str, str]:
    match = re.search(
        r"(?i)\b(?:monday|tuesday|wednesday|thursday|friday|at\s+the\s+open|after\s+hours)\b",
        text,
    )
    if match is None:
        return "", "ABSENT"
    cue = match.group(0)
    if re.search(r"(?i)\b(?:monday|tuesday|wednesday|thursday|friday)\b", cue):
        return cue, "WEEKDAY_UNRESOLVED"
    return cue, "SESSION_CUE_UNRESOLVED"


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
    timing_resolution: str = "ABSENT",
    ambiguity: str = "",
    mentioned_symbols: tuple[str, ...] = (),
    validated_instrument: str = "",
    trade_instrument: str = "",
    instrument_confidence: str = "NONE",
    instrument_evidence: str = "",
    article_access: str = "EMAIL_BODY_UNAVAILABLE",
    auth_trust_limitation: str = "TRUSTED_RECEIVER_UNAVAILABLE",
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
        timing_resolution=timing_resolution,
        ambiguity=ambiguity,
        mentioned_symbols=mentioned_symbols,
        validated_instrument=validated_instrument,
        trade_instrument=trade_instrument,
        instrument_confidence=instrument_confidence,
        instrument_evidence=instrument_evidence,
        article_access=article_access,
        auth_trust_limitation=auth_trust_limitation,
    )


@dataclass(frozen=True)
class NoOrderHandoff:
    """Structured non-executable review record. This is not an OrderIntent."""

    symbol: str
    instrument_type: str
    direction: str
    entry_trigger: str
    timing: str
    timing_resolution: str
    stop_or_invalidation: str
    target: str
    signal_expiration: str
    source_authentication: str
    content_digest: str
    candidate_id: str
    missing_fields: tuple[str, ...]
    ambiguity: str
    evidence_basis: str
    executable: bool = False
    order_intent: None = None


def research_watchlist(candidate: SignalCandidate) -> str:
    """Mark partial supported evidence for research. This is not an order."""

    if candidate.completeness == Completeness.COMPLETE_FOR_REVIEW.value:
        return _WATCHLIST_NONE
    if candidate.category == SignalCategory.COMPLETED_HISTORICAL_TRADE.value:
        if "MIXED_OR_CONFLICTING_STATEMENTS" not in candidate.ambiguity:
            return _WATCHLIST_NONE
    supported = bool(candidate.mentioned_symbols) and (
        candidate.instrument_confidence in _SUPPORTED_INSTRUMENT
    )
    if candidate.completeness == Completeness.UNSAFE_TO_EXTRACT.value:
        return _WATCHLIST_UNSAFE if supported else _WATCHLIST_NONE
    if not supported:
        return _WATCHLIST_NONE
    if candidate.ambiguity:
        return _WATCHLIST_CONFLICT
    if candidate.article_access == "PAYWALL_OR_PREVIEW":
        return _WATCHLIST_PAYWALL
    if candidate.category in {
        SignalCategory.NEW_ENTRY_CANDIDATE.value,
        SignalCategory.CONDITIONAL_ENTRY.value,
        SignalCategory.SUBSCRIPTION_PREVIEW.value,
        SignalCategory.INSUFFICIENT_INFORMATION.value,
    }:
        return _WATCHLIST_PARTIAL
    return _WATCHLIST_NONE


def operator_research_class(candidate: SignalCandidate) -> str:
    """Operator-facing A-F class. This does not invent trade fields or orders."""

    watch = research_watchlist(candidate)
    if candidate.completeness == Completeness.COMPLETE_FOR_REVIEW.value:
        return "COMPLETE_FOR_HUMAN_REVIEW"
    if watch == _WATCHLIST_PAYWALL:
        return "PAYWALL_LIMITED_PREVIEW"
    if watch == _WATCHLIST_CONFLICT:
        return "CONFLICTING_OR_AMBIGUOUS"
    if watch == _WATCHLIST_UNSAFE:
        return "UNSAFE_OMITTED_BODY"
    if watch == _WATCHLIST_PARTIAL:
        if candidate.category in {
            SignalCategory.NEW_ENTRY_CANDIDATE.value,
            SignalCategory.CONDITIONAL_ENTRY.value,
        }:
            return "INCOMPLETE_RECOMMENDATION"
        return "POTENTIAL_NEW_RESEARCH"
    if candidate.category in {
        SignalCategory.COMPLETED_HISTORICAL_TRADE.value,
        SignalCategory.MARKET_COMMENTARY.value,
        SignalCategory.EDUCATIONAL_EXAMPLE.value,
    }:
        return "HISTORICAL_NON_ACTIONABLE"
    return "NONE"


def no_order_handoff(candidate: SignalCandidate, content_digest: str) -> NoOrderHandoff | None:
    """Return a handoff only for a complete, unambiguous no-order candidate."""

    if candidate.completeness != Completeness.COMPLETE_FOR_REVIEW.value:
        return None
    if candidate.ambiguity or candidate.omitted or not candidate.relevant:
        return None
    if type(content_digest) is not str or len(content_digest) != 64:
        return None
    if any(character not in "0123456789abcdef" for character in content_digest):
        return None
    return NoOrderHandoff(
        symbol=candidate.symbol,
        instrument_type=candidate.asset_class,
        direction=candidate.direction,
        entry_trigger=candidate.entry_text,
        timing=candidate.timing_text,
        timing_resolution=candidate.timing_resolution,
        stop_or_invalidation=candidate.stop_text,
        target=candidate.target_text,
        signal_expiration="",
        source_authentication=candidate.source_authentication,
        content_digest=content_digest,
        candidate_id=candidate.candidate_id,
        missing_fields=candidate.missing_fields,
        ambiguity=candidate.ambiguity,
        evidence_basis=candidate.evidence_basis,
        executable=False,
        order_intent=None,
    )
