"""No-order StatsEdge classification, visible-text, and provenance tests."""

from __future__ import annotations

from email.message import EmailMessage

from swingtrade.group4_email.contract import MAX_EMAIL_BYTES, Disposition
from swingtrade.group4_email.no_order_report import (
    REPORT_BANNER,
    commentary_not_new_entry,
    render_no_order_report,
    report_from_mime,
    subject_only_baseline_report,
)
from swingtrade.group4_email.normalize import (
    NEWSLETTER_MIME_OVERSIZED,
    VISIBLE_TEXT_OVERSIZED,
    inspect_visible_source,
)
from swingtrade.group4_email.parse import parse_email
from swingtrade.group4_email.signal_candidate import (
    classify_signal,
    no_order_handoff,
    operator_research_class,
    research_watchlist,
)
from swingtrade.group4_email.signal_taxonomy import (
    Completeness,
    EvidenceBasis,
    SignalCategory,
)
from swingtrade.group4_email.source_authentication import assess_source_authentication


def _mime(
    text: str,
    message_id: str,
    *,
    html: str | None = None,
    auth: str = "",
    sender: str = "Desk <signals@example.invalid>",
    extra_headers: tuple[tuple[str, str], ...] = (),
) -> bytes:
    message = EmailMessage()
    message["Message-ID"] = message_id
    message["From"] = sender
    message["Subject"] = "fixture"
    if auth:
        message["Authentication-Results"] = auth
    for name, value in extra_headers:
        message.add_header(name, value)
    if html is None:
        message.set_content(text)
    else:
        message.set_content(text)
        message.add_alternative(html, subtype="html")
    return message.as_bytes()


def test_economic_parser_still_rejects_over_parser_limit() -> None:
    raw = _mime("Symbol: TDAY\n" + ("A" * 70_000), "<big@example.invalid>")
    outcome = parse_email(raw)
    assert len(raw) > MAX_EMAIL_BYTES
    assert outcome.disposition is Disposition.REJECT
    assert outcome.reasons == ("OVERSIZED_INPUT",)
    assert outcome.instructions == ()


def test_html_padding_yields_visible_text_without_silent_price_truncation() -> None:
    visible = "Bitcoin market plan for Monday. This is commentary, not an order."
    padding = "<div style=\"display:none\">" + ("Z" * 80_000) + "</div>"
    html = padding + "<p>" + visible + "</p>"
    raw = _mime("plan", "<news@mail.example.com>", html=html)
    source = inspect_visible_source(raw)
    parsed = parse_email(raw)
    candidate = classify_signal(
        subject="Bitcoin market plan for Monday",
        visible=source,
        authentication=assess_source_authentication(raw),
        provider_message_id="provider-news",
    )

    assert parsed.reasons == ("OVERSIZED_INPUT",)
    assert source.omitted is False
    assert source.visible_text is not None
    assert "Bitcoin market plan" in source.visible_text
    assert "Buy stop $" not in source.visible_text
    assert candidate.category == SignalCategory.MARKET_COMMENTARY.value
    assert candidate.relevant is False
    assert candidate.evidence_basis == EvidenceBasis.FULL_VISIBLE_TEXT.value


def test_visible_text_over_limit_is_omitted_not_truncated() -> None:
    html = "<p>" + ("A" * 70_000) + " buy $RBRK at $12.00 stop $10.00</p>"
    raw = _mime("pad", "<huge@mail.example.com>", html=html)
    source = inspect_visible_source(raw)
    candidate = classify_signal(
        subject="Rubrik exact buy",
        visible=source,
        authentication=assess_source_authentication(raw),
        provider_message_id="provider-huge",
    )
    assert source.omitted is True
    assert source.omit_reason == VISIBLE_TEXT_OVERSIZED
    assert source.visible_text is None
    assert candidate.relevant is False
    assert "entry_price_or_trigger" not in candidate.entry_text
    assert candidate.completeness == Completeness.UNSAFE_TO_EXTRACT.value


def test_mime_above_newsletter_cap_is_omitted() -> None:
    raw = b"A" * (524288 + 1)
    source = inspect_visible_source(raw)
    assert source.omitted is True
    assert source.omit_reason == NEWSLETTER_MIME_OVERSIZED
    assert source.visible_text is None


def test_exact_buy_without_price_is_incomplete_and_not_an_order() -> None:
    body = "Here's my exact buy in $RBRK. I like the product cycle."
    raw = _mime(body, "<rbrk@mail.example.com>")
    row = report_from_mime(
        subject="Rubrik exact buy",
        received_at="2026-12-06",
        mime=raw,
        provider_message_id="provider-rbrk",
        disposition="QUARANTINE",
    )
    parsed = parse_email(raw)
    assert parsed.instructions == ()
    assert row.candidate.category == SignalCategory.NEW_ENTRY_CANDIDATE.value
    assert row.candidate.relevant is True
    assert row.candidate.symbol == "RBRK"
    assert row.candidate.entry_text == ""
    assert "entry_price_or_trigger" in row.candidate.missing_fields
    assert row.candidate.completeness == Completeness.INCOMPLETE.value
    assert row.candidate.receipt_id == "UNAVAILABLE"


def test_quoted_price_is_not_an_entry_order() -> None:
    body = "NPK free pick. The stock was quoted at $12.40 in the note."
    raw = _mime(body, "<npk@mail.example.com>")
    candidate = classify_signal(
        subject="NPK free pick with a quoted price",
        visible=inspect_visible_source(raw),
        authentication=assess_source_authentication(raw),
        provider_message_id="provider-npk",
    )
    assert candidate.category == SignalCategory.SUBSCRIPTION_PREVIEW.value
    assert candidate.entry_text == ""
    assert candidate.relevant is False


def test_completed_trade_is_not_a_new_entry() -> None:
    body = "I sold $XYZ today and booked +36%. The trade is closed."
    raw = _mime(body, "<done@mail.example.com>")
    candidate = classify_signal(
        subject="Completed sell order reporting +36%",
        visible=inspect_visible_source(raw),
        authentication=assess_source_authentication(raw),
        provider_message_id="provider-done",
    )
    assert candidate.category == SignalCategory.COMPLETED_HISTORICAL_TRADE.value
    assert candidate.trade_horizon == "COMPLETED"
    assert candidate.relevant is False
    assert commentary_not_new_entry(candidate) is True


def test_display_name_is_not_authentication() -> None:
    raw = _mime("Evening note.", "<note@mail.example.com>")
    assessment = assess_source_authentication(raw)
    assert assessment.from_display_trusted is False
    assert assessment.assessment == "AUTH_UNKNOWN"


def test_forged_passing_headers_are_untrusted() -> None:
    raw = _mime(
        "Evening note.",
        "<forge@mail.example.com>",
        auth=(
            "evil.example; dkim=pass header.i=@example.invalid; "
            "spf=pass; dmarc=pass header.from=example.invalid"
        ),
    )
    assessment = assess_source_authentication(raw)
    assert assessment.assessment == "AUTH_UNTRUSTED_HEADERS"
    assert assessment.from_display_trusted is False
    assert assessment.aligned is False


def test_display_name_spoof_is_never_trusted() -> None:
    raw = _mime(
        "Exact buy copy.",
        "<spoof@mail.example.com>",
        sender='"Michael Nauss" <attacker@evil.example>',
        auth=(
            "evil.example; dkim=pass header.i=@statsedge.example; "
            "dmarc=pass header.from=statsedge.example"
        ),
    )
    assessment = assess_source_authentication(raw)
    assert assessment.from_display_trusted is False
    assert assessment.assessment == "AUTH_UNTRUSTED_HEADERS"


def test_dkim_fail_is_auth_fail() -> None:
    raw = _mime(
        "Evening note.",
        "<fail@mail.example.com>",
        auth=(
            "mx.google.com; dkim=fail header.i=@evil.example; "
            "spf=fail; dmarc=fail header.from=evil.example"
        ),
    )
    assessment = assess_source_authentication(raw)
    assert assessment.assessment == "AUTH_FAIL"
    assert assessment.from_display_trusted is False


def test_conflicting_trusted_results_are_not_alignment() -> None:
    raw = _mime(
        "Evening note.",
        "<conflict@mail.example.com>",
        auth=(
            "mx.google.com; dkim=pass header.i=@example.invalid; "
            "dmarc=pass header.from=example.invalid"
        ),
        extra_headers=(
            (
                "Authentication-Results",
                "mx.google.com; dkim=fail header.i=@example.invalid; "
                "dmarc=fail header.from=example.invalid",
            ),
        ),
    )
    assessment = assess_source_authentication(raw)
    assert assessment.assessment == "AUTH_CONFLICT"


def test_forwarded_untrusted_inner_headers_do_not_authenticate() -> None:
    raw = _mime(
        "Forwarded commentary.",
        "<fwd@mail.example.com>",
        extra_headers=(
            (
                "Authentication-Results",
                "forwarder.example; dkim=pass header.i=@example.invalid; "
                "dmarc=pass header.from=example.invalid",
            ),
            (
                "ARC-Authentication-Results",
                "i=1; mx.google.com; dkim=fail header.i=@example.invalid; "
                "dmarc=fail header.from=example.invalid",
            ),
        ),
    )
    assessment = assess_source_authentication(raw)
    assert assessment.assessment == "AUTH_FAIL"
    assert assessment.authserv_id == "mx.google.com"


def test_dkim_dmarc_pass_is_alignment_not_an_order() -> None:
    raw = _mime(
        "Santa Claus Rally commentary. No trade.",
        "<pass@mail.example.com>",
        auth=(
            "mx.google.com; dkim=pass header.i=@example.invalid; "
            "spf=pass; dmarc=pass header.from=example.invalid"
        ),
    )
    assessment = assess_source_authentication(raw)
    candidate = classify_signal(
        subject="Santa Claus Rally commentary",
        visible=inspect_visible_source(raw),
        authentication=assessment,
        provider_message_id="provider-pass",
    )
    assert assessment.assessment == "HEADER_REPORTED_ALIGNMENT"
    assert assessment.trusted_receiver is False
    assert assessment.trust_limitation == "MIME_AUTHSERV_ID_IS_NOT_RECEIVING_PROOF"
    assert candidate.category == SignalCategory.MARKET_COMMENTARY.value
    assert candidate.relevant is False
    assert candidate.auth_trust_limitation == "MIME_AUTHSERV_ID_IS_NOT_RECEIVING_PROOF"


def test_replay_keeps_candidate_id_stable() -> None:
    raw = _mime("Here's my exact buy in $EBAY.", "<ebay@mail.example.com>")
    first = classify_signal(
        subject="eBay exact buy",
        visible=inspect_visible_source(raw),
        authentication=assess_source_authentication(raw),
        provider_message_id="provider-ebay",
    )
    second = classify_signal(
        subject="eBay exact buy",
        visible=inspect_visible_source(raw),
        authentication=assess_source_authentication(raw),
        provider_message_id="provider-ebay",
    )
    assert first.candidate_id == second.candidate_id
    assert first.candidate_id != "provider-ebay"
    assert first.receipt_id == "UNAVAILABLE"


def test_subject_only_baseline_is_no_order() -> None:
    rendered = subject_only_baseline_report()
    assert rendered.startswith(REPORT_BANNER)
    assert rendered.endswith(REPORT_BANNER)
    assert "economic_dispatch=False" in rendered
    assert "evidence_basis=SUBJECT_ONLY" in rendered
    assert "COMPLETED_HISTORICAL_TRADE" in rendered
    assert "MARKET_COMMENTARY" in rendered
    assert "SUBSCRIPTION_PREVIEW" in rendered
    assert rendered.count("signal_relevant=true") == 0
    assert "OrderIntent" not in rendered


def test_hidden_html_and_scripts_are_not_authority() -> None:
    html = (
        "<script>buy $HACK at $1.00</script>"
        "<img src=\"https://example.invalid/pixel.png\">"
        "<p>Hedge-fund market commentary only.</p>"
    )
    raw = _mime("note", "<hide@mail.example.com>", html=html)
    source = inspect_visible_source(raw)
    candidate = classify_signal(
        subject="Hedge-fund market commentary",
        visible=source,
        authentication=assess_source_authentication(raw),
        provider_message_id="provider-hide",
    )
    assert source.visible_text is not None
    assert "HACK" not in (source.visible_text or "")
    assert source.ignored_remote_references >= 1
    assert candidate.category == SignalCategory.MARKET_COMMENTARY.value
    assert candidate.symbol == ""


def test_conditional_monday_plan_is_not_complete() -> None:
    body = "National Presto plan for Monday. Only if it holds $80. Watch $NPK."
    raw = _mime(body, "<npk-plan@mail.example.com>")
    candidate = classify_signal(
        subject="National Presto conditional Monday plan",
        visible=inspect_visible_source(raw),
        authentication=assess_source_authentication(raw),
        provider_message_id="provider-plan",
    )
    assert candidate.category == SignalCategory.CONDITIONAL_ENTRY.value
    assert candidate.trade_horizon == "FUTURE"
    assert candidate.completeness == Completeness.INCOMPLETE.value
    assert candidate.timing_resolution == "WEEKDAY_UNRESOLVED"
    assert candidate.receipt_id == "UNAVAILABLE"
    assert no_order_handoff(candidate, "digest") is None


def test_mixed_historical_and_prospective_is_ambiguous() -> None:
    body = "I sold $RBRK today and booked +36%. Here's my exact buy in $RBRK at $12.00 stop $10.00."
    raw = _mime(body, "<mixed@mail.example.com>")
    candidate = classify_signal(
        subject="Completed sell and new buy",
        visible=inspect_visible_source(raw),
        authentication=assess_source_authentication(raw),
        provider_message_id="provider-mixed",
    )
    assert candidate.category == SignalCategory.UNSUPPORTED_OR_AMBIGUOUS.value
    assert candidate.relevant is False
    assert candidate.entry_text == ""


def test_multiple_tickers_are_ambiguous() -> None:
    body = "Here's my exact buy in $RBRK at $12.00 stop $10.00 and $EBAY at $80.00 stop $70.00."
    raw = _mime(body, "<multi@mail.example.com>")
    candidate = classify_signal(
        subject="Two tickers",
        visible=inspect_visible_source(raw),
        authentication=assess_source_authentication(raw),
        provider_message_id="provider-multi",
    )
    assert candidate.category == SignalCategory.UNSUPPORTED_OR_AMBIGUOUS.value
    assert "MULTIPLE_SYMBOLS" in candidate.ambiguity
    assert candidate.symbol == ""
    assert no_order_handoff(candidate, "digest") is None


def test_conflicting_entry_prices_are_ambiguous() -> None:
    body = "Here's my exact buy in $RBRK. Buy $12.00. Buy $14.50. Stop-loss $10.00."
    raw = _mime(body, "<prices@mail.example.com>")
    candidate = classify_signal(
        subject="Conflicting prices",
        visible=inspect_visible_source(raw),
        authentication=assess_source_authentication(raw),
        provider_message_id="provider-prices",
    )
    assert candidate.category == SignalCategory.UNSUPPORTED_OR_AMBIGUOUS.value
    assert "CONFLICTING_ENTRY_PRICES" in candidate.ambiguity
    assert candidate.entry_text == ""


def test_complete_body_handoff_is_not_an_order() -> None:
    body = "Here's my exact buy in $RBRK. Buy $12.00. Stop-loss $10.00. Target $16.00."
    raw = _mime(
        body,
        "<complete@mail.example.com>",
        auth=(
            "mx.google.com; dkim=pass header.i=@example.invalid; "
            "spf=pass; dmarc=pass header.from=example.invalid"
        ),
    )
    visible = inspect_visible_source(raw)
    candidate = classify_signal(
        subject="Rubrik exact buy",
        visible=visible,
        authentication=assess_source_authentication(raw),
        provider_message_id="provider-complete",
    )
    handoff = no_order_handoff(candidate, visible.content_digest)
    assert candidate.category == SignalCategory.NEW_ENTRY_CANDIDATE.value
    assert candidate.completeness == Completeness.COMPLETE_FOR_REVIEW.value
    assert handoff is not None
    assert handoff.executable is False
    assert handoff.order_intent is None
    assert handoff.symbol == "RBRK"
    assert "OrderIntent" not in str(handoff)
    assert no_order_handoff(candidate, "") is None
    assert no_order_handoff(candidate, "digest") is None


def test_unprefixed_tickers_need_context_and_are_not_orders() -> None:
    rxst = classify_signal(
        subject="Evening Note: free pick RXST",
        visible=inspect_visible_source(
            _mime("Evening Note: free pick RXST. Chart attached.", "<rxst@mail.example.com>")
        ),
        authentication=assess_source_authentication(b""),
        provider_message_id="provider-rxst",
    )
    npk = classify_signal(
        subject="Free pick NPK at $155.92",
        visible=inspect_visible_source(
            _mime("Free pick NPK at $155.92. Upgrade for the full note.", "<npk2@mail.example.com>")
        ),
        authentication=assess_source_authentication(b""),
        provider_message_id="provider-npk-price",
    )
    noise = classify_signal(
        subject="Market note",
        visible=inspect_visible_source(
            _mime("THE OPEN IS WEAK AND THE CLOSE WAS FIRM.", "<noise@mail.example.com>")
        ),
        authentication=assess_source_authentication(b""),
        provider_message_id="provider-noise",
    )
    assert rxst.mentioned_symbols == ("RXST",)
    assert rxst.validated_instrument == "RXST"
    assert rxst.trade_instrument == ""
    assert rxst.category == SignalCategory.SUBSCRIPTION_PREVIEW.value
    assert rxst.entry_text == ""
    assert npk.mentioned_symbols == ("NPK",)
    assert npk.entry_text == ""
    assert npk.category == SignalCategory.SUBSCRIPTION_PREVIEW.value
    assert noise.mentioned_symbols == ()
    assert noise.symbol == ""


def test_company_names_are_not_inferred_tickers() -> None:
    rubrik = classify_signal(
        subject="Rubrik: Here's my exact buy",
        visible=inspect_visible_source(
            _mime("Here's my exact buy. I like the product cycle.", "<name@mail.example.com>")
        ),
        authentication=assess_source_authentication(b""),
        provider_message_id="provider-name",
    )
    assert rubrik.mentioned_symbols == ()
    assert rubrik.validated_instrument == ""
    assert rubrik.category == SignalCategory.NEW_ENTRY_CANDIDATE.value
    assert rubrik.completeness == Completeness.INCOMPLETE.value
    assert "symbol" in rubrik.missing_fields


def test_disclaimer_does_not_reclassify_a_completed_or_exact_buy() -> None:
    completed = classify_signal(
        subject="Completed sell order reporting +36%",
        visible=inspect_visible_source(
            _mime(
                "I sold $XYZ today and booked +36%. The trade is closed.\n"
                "This is not trade advice. Past performance is not indicative.\n"
                "Unsubscribe here.",
                "<disc-done@mail.example.com>",
            )
        ),
        authentication=assess_source_authentication(b""),
        provider_message_id="provider-disc-done",
    )
    exact = classify_signal(
        subject="Rubrik exact buy",
        visible=inspect_visible_source(
            _mime(
                "Here's my exact buy in $RBRK. Buy $12.00. Stop-loss $10.00.\n"
                "This is not investment advice.\n"
                "Manage subscription.",
                "<disc-buy@mail.example.com>",
            )
        ),
        authentication=assess_source_authentication(b""),
        provider_message_id="provider-disc-buy",
    )
    hypothetical = classify_signal(
        subject="Teaching note",
        visible=inspect_visible_source(
            _mime(
                "This is a hypothetical example of buying $RBRK at $12.00.",
                "<hyp@mail.example.com>",
            )
        ),
        authentication=assess_source_authentication(b""),
        provider_message_id="provider-hyp",
    )
    assert completed.category == SignalCategory.COMPLETED_HISTORICAL_TRADE.value
    assert completed.mentioned_symbols == ("XYZ",)
    assert exact.category == SignalCategory.NEW_ENTRY_CANDIDATE.value
    assert exact.symbol == "RBRK"
    assert exact.completeness == Completeness.COMPLETE_FOR_REVIEW.value
    assert hypothetical.category == SignalCategory.EDUCATIONAL_EXAMPLE.value
    assert hypothetical.relevant is False


def test_same_subject_splits_by_body_evidence() -> None:
    subject = "Rubrik: Here's my exact buy"
    preview = classify_signal(
        subject=subject,
        visible=inspect_visible_source(
            _mime(
                "Here's my exact buy. Subscribers only. Continue reading the full article.",
                "<preview@mail.example.com>",
            )
        ),
        authentication=assess_source_authentication(b""),
        provider_message_id="provider-preview",
    )
    priced = classify_signal(
        subject=subject,
        visible=inspect_visible_source(
            _mime(
                "Here's my exact buy in $RBRK. Buy $12.00. Stop-loss $10.00. Target $16.00.",
                "<priced@mail.example.com>",
            )
        ),
        authentication=assess_source_authentication(b""),
        provider_message_id="provider-priced",
    )
    assert preview.article_access == "PAYWALL_OR_PREVIEW"
    assert preview.completeness == Completeness.INCOMPLETE.value
    assert priced.article_access == "EMAIL_BODY_ONLY"
    assert priced.symbol == "RBRK"
    assert priced.completeness == Completeness.COMPLETE_FOR_REVIEW.value


def test_report_does_not_advertise_handoff_on_empty_digest() -> None:
    rendered = subject_only_baseline_report()
    assert rendered.startswith(REPORT_BANNER)
    assert "order_intent=NONE" in rendered
    assert "handoff=yes" not in rendered
    assert "mentioned_symbols=RXST" in rendered
    assert "mentioned_symbols=NPK" in rendered
    assert "content_digest=NONE" in rendered
    assert "economic_dispatch=False" in rendered
    assert "research_watchlist=PARTIAL_SUPPORTED" in rendered


def test_research_watchlist_keeps_partial_evidence_without_inventing_fields() -> None:
    incomplete = report_from_mime(
        subject="Rubrik exact buy",
        received_at="2026-12-07",
        mime=_mime(
            "Here's my exact buy in $RBRK. I like the product cycle.",
            "<rbrk2@mail.example.com>",
        ),
        provider_message_id="provider-watch-rbrk",
        disposition="NO_ORDER",
    )
    paywall = classify_signal(
        subject="Evening Note: free pick RXST",
        visible=inspect_visible_source(
            _mime(
                "Evening Note: free pick RXST. Subscribers only. Continue reading.",
                "<rxst-pay@mail.example.com>",
            )
        ),
        authentication=assess_source_authentication(b""),
        provider_message_id="provider-watch-paywall",
    )
    conflict = classify_signal(
        subject="Conflicting prices",
        visible=inspect_visible_source(
            _mime(
                "Here's my exact buy in $RBRK. Buy $12.00. Buy $14.50. Stop-loss $10.00.",
                "<prices2@mail.example.com>",
            )
        ),
        authentication=assess_source_authentication(b""),
        provider_message_id="provider-watch-prices",
    )
    mixed = classify_signal(
        subject="Completed sell and new buy",
        visible=inspect_visible_source(
            _mime(
                "I sold $RBRK today and booked +36%. "
                "Here's my exact buy in $RBRK at $12.00 stop $10.00.",
                "<mixed2@mail.example.com>",
            )
        ),
        authentication=assess_source_authentication(b""),
        provider_message_id="provider-watch-mixed",
    )
    company = classify_signal(
        subject="Rubrik: Here's my exact buy",
        visible=inspect_visible_source(
            _mime("Here's my exact buy. I like the product cycle.", "<name2@mail.example.com>")
        ),
        authentication=assess_source_authentication(b""),
        provider_message_id="provider-watch-name",
    )
    completed = classify_signal(
        subject="Completed sell order reporting +36%",
        visible=inspect_visible_source(
            _mime(
                "I sold $XYZ today and booked +36%. The trade is closed.",
                "<done2@mail.example.com>",
            )
        ),
        authentication=assess_source_authentication(b""),
        provider_message_id="provider-watch-done",
    )
    oversized = classify_signal(
        subject="Exact buy $RBRK",
        visible=inspect_visible_source(
            _mime(
                "pad",
                "<huge2@mail.example.com>",
                html="<p>" + ("A" * 70_000) + " buy $RBRK at $12.00 stop $10.00</p>",
            )
        ),
        authentication=assess_source_authentication(b""),
        provider_message_id="provider-watch-huge",
    )
    complete = classify_signal(
        subject="Rubrik exact buy",
        visible=inspect_visible_source(
            _mime(
                "Here's my exact buy in $RBRK. Buy $12.00. Stop-loss $10.00. Target $16.00.",
                "<complete2@mail.example.com>",
            )
        ),
        authentication=assess_source_authentication(b""),
        provider_message_id="provider-watch-complete",
    )

    assert research_watchlist(incomplete.candidate) == "PARTIAL_SUPPORTED"
    assert operator_research_class(incomplete.candidate) == "INCOMPLETE_RECOMMENDATION"
    assert incomplete.candidate.entry_text == ""
    assert incomplete.candidate.symbol == "RBRK"
    assert no_order_handoff(incomplete.candidate, incomplete.content_digest) is None
    assert research_watchlist(paywall) == "PAYWALL_PREVIEW"
    assert operator_research_class(paywall) == "PAYWALL_LIMITED_PREVIEW"
    assert paywall.entry_text == ""
    assert research_watchlist(conflict) == "CONFLICTING_EVIDENCE"
    assert operator_research_class(conflict) == "CONFLICTING_OR_AMBIGUOUS"
    assert conflict.entry_text == ""
    assert any("12.00" in span for span in conflict.supporting_spans)
    assert any("14.50" in span for span in conflict.supporting_spans)
    assert research_watchlist(mixed) == "CONFLICTING_EVIDENCE"
    assert operator_research_class(mixed) == "CONFLICTING_OR_AMBIGUOUS"
    assert mixed.entry_text == ""
    assert mixed.mentioned_symbols == ("RBRK",)
    assert research_watchlist(company) == "NONE"
    assert operator_research_class(company) == "NONE"
    assert company.symbol == ""
    assert research_watchlist(completed) == "NONE"
    assert operator_research_class(completed) == "HISTORICAL_NON_ACTIONABLE"
    assert completed.entry_text == ""
    assert research_watchlist(oversized) == "UNSAFE_BODY"
    assert operator_research_class(oversized) == "UNSAFE_OMITTED_BODY"
    assert oversized.entry_text == ""
    assert oversized.omitted is True
    assert oversized.symbol == ""
    assert research_watchlist(complete) == "NONE"
    assert operator_research_class(complete) == "COMPLETE_FOR_HUMAN_REVIEW"
    assert complete.entry_text != ""
    rendered = subject_only_baseline_report()
    assert "research_watchlist=NONE" in rendered
    assert "operator_research_class=" in rendered
    assert "order_intent=NONE" in rendered
    assert "economic_dispatch=False" in rendered


def test_operator_research_class_separates_new_research_from_incomplete_buy() -> None:
    free_pick = classify_signal(
        subject="Evening Note: free pick RXST",
        visible=inspect_visible_source(
            _mime("Evening Note: free pick RXST.", "<rxst-free@mail.example.com>")
        ),
        authentication=assess_source_authentication(b""),
        provider_message_id="provider-watch-free",
    )
    assert research_watchlist(free_pick) == "PARTIAL_SUPPORTED"
    assert operator_research_class(free_pick) == "POTENTIAL_NEW_RESEARCH"
    assert free_pick.entry_text == ""
    assert free_pick.direction in {"", "LONG"}
    assert no_order_handoff(free_pick, "a" * 64) is None


def test_synthetic_watchlist_report_distinguishes_operator_classes() -> None:
    rows = (
        report_from_mime(
            subject="Evening Note: free pick RXST",
            received_at="SYNTHETIC",
            mime=_mime("Evening Note: free pick RXST.", "<syn-a@mail.example.com>"),
            provider_message_id="synthetic-a",
            disposition="NO_ORDER",
        ),
        report_from_mime(
            subject="Rubrik exact buy",
            received_at="SYNTHETIC",
            mime=_mime(
                "Here's my exact buy in $RBRK. I like the product cycle.",
                "<syn-b@mail.example.com>",
            ),
            provider_message_id="synthetic-b",
            disposition="NO_ORDER",
        ),
        report_from_mime(
            subject="Evening Note: free pick RXST",
            received_at="SYNTHETIC",
            mime=_mime(
                "Evening Note: free pick RXST. Subscribers only. Continue reading.",
                "<syn-c@mail.example.com>",
            ),
            provider_message_id="synthetic-c",
            disposition="NO_ORDER",
        ),
        report_from_mime(
            subject="Conflicting prices",
            received_at="SYNTHETIC",
            mime=_mime(
                "Here's my exact buy in $RBRK. Buy $12.00. Buy $14.50. Stop-loss $10.00.",
                "<syn-d@mail.example.com>",
            ),
            provider_message_id="synthetic-d",
            disposition="NO_ORDER",
        ),
        report_from_mime(
            subject="Completed sell order reporting +36%",
            received_at="SYNTHETIC",
            mime=_mime(
                "I sold $XYZ today and booked +36%. The trade is closed.",
                "<syn-e@mail.example.com>",
            ),
            provider_message_id="synthetic-e",
            disposition="NO_ORDER",
        ),
        report_from_mime(
            subject="Rubrik exact buy",
            received_at="SYNTHETIC",
            mime=_mime(
                "Here's my exact buy in $RBRK. Buy $12.00. Stop-loss $10.00. Target $16.00.",
                "<syn-f@mail.example.com>",
            ),
            provider_message_id="synthetic-f",
            disposition="NO_ORDER",
        ),
    )
    rendered = render_no_order_report(rows)
    assert rendered.startswith(REPORT_BANNER)
    assert "economic_dispatch=False" in rendered
    assert "order_intent=NONE" in rendered
    assert "operator_research_class=POTENTIAL_NEW_RESEARCH" in rendered
    assert "operator_research_class=INCOMPLETE_RECOMMENDATION" in rendered
    assert "operator_research_class=PAYWALL_LIMITED_PREVIEW" in rendered
    assert "operator_research_class=CONFLICTING_OR_AMBIGUOUS" in rendered
    assert "operator_research_class=HISTORICAL_NON_ACTIONABLE" in rendered
    assert "operator_research_class=COMPLETE_FOR_HUMAN_REVIEW" in rendered
    assert "research_watchlist=PARTIAL_SUPPORTED" in rendered
    assert "research_watchlist=PAYWALL_PREVIEW" in rendered
    assert "research_watchlist=CONFLICTING_EVIDENCE" in rendered
    assert "handoff=yes" in rendered
    assert "handoff=no" in rendered
    assert rows[5].candidate.entry_text != ""
    assert rows[1].candidate.entry_text == ""
    assert rows[3].candidate.entry_text == ""
    assert any("12.00" in span for span in rows[3].candidate.supporting_spans)


_MRNA_EVENING_NOTE = (
    "Evening Note\n"
    "Michael Nauss CMT\n"
    "Friday, December 11, 2026.\n\n"
    "Last night's free trade: PYPL did not fill. Friday's low was $54.51, "
    "above our $53.97 limit, so there was no trade.\n\n"
    "Tonight's free trade is Moderna (MRNA). A buy limit at $230.17, "
    "good for Monday only.\n\n"
    "Friday closing price: $235.11.\n"
    "Friday low: $233.06.\n"
    "Proposed Monday buy limit: $230.17.\n"
    "Chart caption includes $188.98 as a stop annotation.\n\n"
    "The complete stop, bounce exit, time exit and additional members-only "
    "details are below the subscription boundary.\n\n"
    "See the attached trade sheet (PDF) and workbook for members.\n\n"
    "Monday-only validity refers to December 14, 2026.\n\n"
    "Two additional swing setups and 21 day-trade setups are mentioned; "
    "their actual instructions are not visible.\n\n"
    "Historical win rates and backtest statistics are not executable "
    "recommendations.\n"
)


def _classify_fixture(subject: str, body: str, provider_id: str) -> object:
    raw = _mime(body, f"<{provider_id}@mail.example.com>")
    return classify_signal(
        subject=subject,
        visible=inspect_visible_source(raw),
        authentication=assess_source_authentication(raw),
        provider_message_id=provider_id,
    )


def test_mrna_evening_note_is_prospective_monday_limit_not_an_order() -> None:
    candidate = _classify_fixture(
        "Evening Note: MRNA buy limit for Monday",
        _MRNA_EVENING_NOTE,
        "provider-mrna-20261211",
    )
    assert candidate.symbol == "MRNA"
    assert "MRNA" in candidate.mentioned_symbols
    assert "PYPL" in candidate.mentioned_symbols
    assert candidate.instrument_confidence == "EXPLICIT_TICKER"
    assert candidate.category == SignalCategory.CONDITIONAL_ENTRY.value
    assert candidate.trade_horizon == "FUTURE"
    assert "230.17" in candidate.entry_text
    assert "53.97" not in candidate.entry_text
    assert candidate.stop_text == ""
    assert candidate.timing_resolution == "WEEKDAY_UNRESOLVED"
    assert "Monday" in candidate.timing_text
    assert candidate.article_access == "PAYWALL_OR_PREVIEW"
    assert candidate.completeness == Completeness.INCOMPLETE.value
    assert candidate.ambiguity == ""
    assert research_watchlist(candidate) == "PAYWALL_PREVIEW"
    assert operator_research_class(candidate) == "PAYWALL_LIMITED_PREVIEW"
    assert no_order_handoff(candidate, "a" * 64) is None
    assert candidate.direction == "LONG"
    assert "RXST" not in candidate.mentioned_symbols
    assert "188.98" not in candidate.stop_text
    assert candidate.relevant is True


def test_moderna_company_name_without_ticker_is_rejected() -> None:
    candidate = _classify_fixture(
        "Evening Note: buy limit for Monday",
        "Tonight's free trade is Moderna. A buy limit at $230.17, good for Monday only.",
        "provider-moderna-name",
    )
    assert candidate.symbol == ""
    assert candidate.mentioned_symbols == ()
    assert candidate.instrument_confidence == "NONE"
    assert research_watchlist(candidate) == "NONE"
    assert no_order_handoff(candidate, "a" * 64) is None


def test_historical_unfilled_ticker_does_not_override_prospective_ticker() -> None:
    candidate = _classify_fixture(
        "Evening Note: MRNA buy limit for Monday",
        "Last night's free trade: PYPL did not fill. "
        "Tonight's free trade is Moderna (MRNA). A buy limit at $230.17, "
        "good for Monday only.",
        "provider-pypl-unfilled",
    )
    assert candidate.symbol == "MRNA"
    assert candidate.mentioned_symbols[0] == "MRNA"
    assert "PYPL" in candidate.mentioned_symbols
    assert candidate.ambiguity == ""
    assert candidate.category != SignalCategory.COMPLETED_HISTORICAL_TRADE.value


def test_backtest_win_rate_does_not_convert_prospective_limit_into_history() -> None:
    candidate = _classify_fixture(
        "Evening Note: MRNA buy limit for Monday",
        "Historical win rate +62% on the backtest. "
        "Tonight's free trade is Moderna (MRNA). A buy limit at $230.17, "
        "good for Monday only. Members-only exits are below the "
        "subscription boundary.",
        "provider-winrate",
    )
    assert candidate.symbol == "MRNA"
    assert candidate.category == SignalCategory.CONDITIONAL_ENTRY.value
    assert candidate.category != SignalCategory.COMPLETED_HISTORICAL_TRADE.value
    assert "230.17" in candidate.entry_text
    assert research_watchlist(candidate) == "PAYWALL_PREVIEW"


def test_trade_sheet_pdf_is_not_a_ticker() -> None:
    candidate = _classify_fixture(
        "Evening Note: MRNA buy limit for Monday",
        _MRNA_EVENING_NOTE,
        "provider-pdf-label",
    )
    assert candidate.symbol == "MRNA"
    assert candidate.mentioned_symbols == ("MRNA", "PYPL")
    assert "PDF" not in candidate.mentioned_symbols
    assert candidate.instrument_confidence == "EXPLICIT_TICKER"
    assert candidate.category == SignalCategory.CONDITIONAL_ENTRY.value
    assert candidate.trade_horizon == "FUTURE"
    assert "230.17" in candidate.entry_text
    assert "53.97" not in candidate.entry_text
    assert candidate.stop_text == ""
    assert "Monday" in candidate.timing_text
    assert candidate.timing_resolution == "WEEKDAY_UNRESOLVED"
    assert candidate.article_access == "PAYWALL_OR_PREVIEW"
    assert research_watchlist(candidate) == "PAYWALL_PREVIEW"
    assert operator_research_class(candidate) == "PAYWALL_LIMITED_PREVIEW"
    assert no_order_handoff(candidate, "a" * 64) is None
    assert candidate.ambiguity == ""


def test_parenthetical_mrna_is_not_suppressed_by_nearby_document_words() -> None:
    candidate = _classify_fixture(
        "Evening Note",
        "See the file. Tonight's free trade is Moderna (MRNA). "
        "A buy limit at $230.17, good for Monday only.",
        "provider-file-mrna",
    )
    assert candidate.symbol == "MRNA"
    assert candidate.mentioned_symbols == ("MRNA",)


def test_two_genuine_parenthetical_tickers_stay_ambiguous() -> None:
    candidate = _classify_fixture(
        "Desk note",
        "Watch (AAPL) and (MSFT) for separate buy limits at $10.00 and $20.00.",
        "provider-two-tickers",
    )
    assert candidate.symbol == ""
    assert "AAPL" in candidate.mentioned_symbols
    assert "MSFT" in candidate.mentioned_symbols
    assert candidate.instrument_confidence == "AMBIGUOUS"
    assert "MULTIPLE_SYMBOLS" in candidate.ambiguity
    assert no_order_handoff(candidate, "a" * 64) is None


def test_csv_attachment_label_is_not_a_ticker() -> None:
    candidate = _classify_fixture(
        "Evening Note: MRNA buy limit for Monday",
        "Tonight's free trade is Moderna (MRNA). A buy limit at $230.17, "
        "good for Monday only. Download the workbook (CSV) if needed.",
        "provider-csv-label",
    )
    assert candidate.symbol == "MRNA"
    assert "CSV" not in candidate.mentioned_symbols
    assert "MRNA" in candidate.mentioned_symbols
