"""December 28 USO incomplete-trade classification. Sanitized evidence only."""

from __future__ import annotations

from datetime import UTC, datetime
from email.message import EmailMessage

from swingtrade.lane3a.gate import disable_offline_test_workflow
from swingtrade.lane3a.production_path import classify_authenticated_message
from swingtrade.lane3a.types import IdeaClassification

AUTH = (
    "mx.google.com; dkim=pass header.i=@statsedge.example; "
    "spf=pass smtp.mailfrom=statsedge.example; dmarc=pass header.from=statsedge.example"
)
SUBJECT = "Oil Just Hit Its 200-Week Average (Here Is What 26 Years of Data Says)"
RECEIVED = datetime(2026, 12, 28, 18, 0, tzinfo=UTC)
FINGERPRINT = "b" * 64
USO_PREVIEW = (
    "Preview / incomplete trade plan.\n"
    "Instrument discussed: USO\n"
    "Research underlying: WTI crude oil\n"
    "A volatility-based protective stop is described.\n"
    "An overbought momentum exit is described.\n"
    "A maximum holding period is described.\n"
    "An entry rule is described.\n"
    "Position sizing is described.\n"
    "Exact economic rules are withheld.\n"
    "Historical USO reference 136.02 is not an entry limit.\n"
    "WTI moving-average reference 75.59 is not a USO stop.\n"
    "Prior crude-oil close 80.93 is not a target.\n"
    "Average holding period 44 trading days is not a time exit.\n"
)


def setup_function() -> None:
    disable_offline_test_workflow()


def _mime(subject: str, body: str, message_id: str) -> bytes:
    message = EmailMessage()
    message["Message-ID"] = message_id
    message["From"] = "Michael Nauss CMT <research@statsedge.example>"
    message["Subject"] = subject
    message["Authentication-Results"] = AUTH
    message.set_content(body)
    return message.as_bytes()


def test_december_28_uso_preview_needs_completion_without_invented_economics() -> None:
    raw = _mime(SUBJECT, USO_PREVIEW, "<uso-preview@example.invalid>")
    candidate, idea = classify_authenticated_message(
        raw,
        source_instruction_id="uso_20261228",
        source_fingerprint=FINGERPRINT,
        source_received_at=RECEIVED,
    )
    assert candidate.category == "MARKET_COMMENTARY"
    assert candidate.symbol == ""
    assert idea.classification == IdeaClassification.TRADE_IDEA_NEEDS_COMPLETION.value
    assert idea.instrument.value == "USO"
    assert idea.entry.present() is False
    assert idea.stop.present() is False
    assert idea.targets.present() is False
    assert idea.quantity.present() is False
    assert "136.02" not in idea.entry.value
    assert "75.59" not in idea.stop.value
    assert "80.93" not in idea.targets.value
    assert idea.executable is False
    assert "entry_limit_price" in idea.missing_fields
    assert "stop_loss_price" in idea.missing_fields
    assert "take_profit_targets" in idea.missing_fields
    assert "quantity" in idea.missing_fields


def test_dollar_uso_preview_is_incomplete_not_not_a_trade() -> None:
    raw = _mime(
        SUBJECT,
        "Preview / incomplete trade plan for $USO.\n"
        "Research underlying: WTI crude oil.\n"
        "Exact entry, stop, target, quantity, and validity are withheld.\n",
        "<uso-dollar@example.invalid>",
    )
    candidate, idea = classify_authenticated_message(
        raw,
        source_instruction_id="uso_dollar",
        source_fingerprint=FINGERPRINT,
        source_received_at=RECEIVED,
    )
    assert candidate.mentioned_symbols == ("USO",)
    assert idea.classification == IdeaClassification.TRADE_IDEA_NEEDS_COMPLETION.value
    assert idea.instrument.value == "USO"


def test_complete_authenticated_instruction_bypasses_supplemental_workflow() -> None:
    raw = _mime(
        "AAPL exact buy",
        "Here's my exact buy in $AAPL. Buy $10.00. Stop-loss $9.00. Target $12.00.\n",
        "<aapl-complete@example.invalid>",
    )
    candidate, idea = classify_authenticated_message(
        raw,
        source_instruction_id="aapl_complete",
        source_fingerprint=FINGERPRINT,
        source_received_at=RECEIVED,
    )
    assert candidate.completeness == "COMPLETE_FOR_REVIEW"
    assert idea.classification == IdeaClassification.COMPLETE_INSTRUCTION_CANDIDATE.value
    assert idea.reasons[0] == "COMPLETE_PRIMARY_LANE3_PATH"
    assert idea.executable is False


def test_commentary_without_incomplete_plan_stays_not_a_trade() -> None:
    raw = _mime(
        "Oil outlook",
        "WTI crude oil market commentary. Outlook for energy prices. No trade plan.\n",
        "<commentary@example.invalid>",
    )
    _, idea = classify_authenticated_message(
        raw,
        source_instruction_id="commentary",
        source_fingerprint=FINGERPRINT,
        source_received_at=RECEIVED,
    )
    assert idea.classification == IdeaClassification.NOT_A_TRADE.value


def test_unauthenticated_uso_preview_is_rejected() -> None:
    message = EmailMessage()
    message["Message-ID"] = "<uso-unauth@example.invalid>"
    message["From"] = "Michael Nauss CMT <research@statsedge.example>"
    message["Subject"] = SUBJECT
    message.set_content(USO_PREVIEW)
    _, idea = classify_authenticated_message(
        message.as_bytes(),
        source_instruction_id="uso_unauth",
        source_fingerprint=FINGERPRINT,
        source_received_at=RECEIVED,
    )
    assert idea.classification == IdeaClassification.REJECTED_UNAUTHENTICATED.value


def test_historical_reference_prices_are_not_source_economics() -> None:
    raw = _mime(SUBJECT, USO_PREVIEW, "<uso-hist@example.invalid>")
    _, idea = classify_authenticated_message(
        raw,
        source_instruction_id="uso_hist",
        source_fingerprint=FINGERPRINT,
        source_received_at=RECEIVED,
    )
    assert idea.entry.present() is False
    assert idea.stop.present() is False
    assert idea.targets.present() is False
