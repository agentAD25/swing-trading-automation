"""Scheduled Gmail acquisition wiring. Substituted provider only. No live Gmail."""

from __future__ import annotations

from email.message import EmailMessage
from pathlib import Path

from swingtrade.group4_email.gmail_readonly_pilot import run_readonly_connection
from swingtrade.lane3a.gate import disable_offline_test_workflow, enable_offline_test_workflow
from swingtrade.lane3a.scheduled_intake import (
    poll_once_research_hook_is_primary_only,
    retain_scheduled_acquired,
    wrap_research_hook,
)
from swingtrade.lane3a.transport import MockEmailTransport
from tests.group4_email.test_gmail_readonly_pilot import (
    Scripted,
    _callback,
    _connection_args,
    _grant_body,
    _listed,
    _open_budget,
    _ready,
    _rfc822,
)
from tests.unit.lane3a_support import context
from tests.unit.test_lane3a_uso_incomplete import AUTH, SUBJECT, USO_PREVIEW

CONNECT = Path("src/swingtrade/gmail_local_connect.py")
PILOT = Path("src/swingtrade/group4_email/gmail_readonly_pilot.py")


def setup_function() -> None:
    disable_offline_test_workflow()


def _uso_mime() -> bytes:
    message = EmailMessage()
    message["Message-ID"] = "<uso-sched@example.invalid>"
    message["From"] = "Desk <research@statsedge.example>"
    message["To"] = "signals@example.invalid"
    message["Subject"] = SUBJECT
    message["Authentication-Results"] = AUTH
    message.set_content(USO_PREVIEW)
    return message.as_bytes()


def test_poll_once_source_does_not_call_lane3a() -> None:
    source = CONNECT.read_text(encoding="utf-8")
    assert "poll-once" in source
    assert "run_local_windows_readonly_poll" in source
    assert poll_once_research_hook_is_primary_only(source) is True
    assert "retain_scheduled_acquired" not in source
    pilot = PILOT.read_text(encoding="utf-8")
    assert "on_research(message)" in pilot
    assert "on_completed(message.provider_message_id)" in pilot


def test_readonly_connection_reaches_lane3a_retention_before_checkpoint() -> None:
    enable_offline_test_workflow()
    raw = _uso_mime()
    transport = Scripted(
        [(200, _grant_body()), *_ready(_listed("provider-uso"), _rfc822("provider-uso", raw))]
    )
    budget, _store = _open_budget()
    ctx = context()
    completed: list[str] = []
    retained: list[str] = []

    def _primary(message: object) -> None:
        retained.append("research")

    def _supplemental(message: object) -> None:
        result = retain_scheduled_acquired(
            message,
            ctx,
            sender="lane3a-sender@example.invalid",
            raw_mime=raw,
        )
        retained.append(result.idea.classification if result.idea is not None else "NONE")
        if result.retained and result.intake is not None and result.intake.prepared:
            retained.append(result.intake.prepared.record.request_id)

    evidence = run_readonly_connection(
        transport,
        callback=_callback(),
        on_research=wrap_research_hook(_primary, _supplemental),
        on_completed=completed.append,
        **_connection_args(budget),
    )
    assert evidence.messages[0].provider_message_id == "provider-uso"
    assert retained[0] == "research"
    assert "TRADE_IDEA_NEEDS_COMPLETION" in retained
    assert completed == ["provider-uso"]
    assert ctx.store.get_by_idea("provider-uso") is not None


def test_unavailable_transport_does_not_discard_retained_idea() -> None:
    enable_offline_test_workflow()
    raw = _uso_mime()
    ctx = context(transport=MockEmailTransport(fail_next=True))
    transport = Scripted(
        [
            (200, _grant_body()),
            *_ready(
                _listed("provider-uso-fail"),
                _rfc822("provider-uso-fail", raw),
            ),
        ]
    )
    budget, _store = _open_budget()

    def _supplemental(message: object) -> None:
        result = retain_scheduled_acquired(
            message,
            ctx,
            sender="lane3a-sender@example.invalid",
            raw_mime=raw,
        )
        assert result.retained is True
        assert result.intake is not None and result.intake.prepared is not None
        from swingtrade.lane3a.errors import TradeCompletionRejected
        from swingtrade.lane3a.production_path import send_bounded_request

        try:
            send_bounded_request(result.intake.prepared, ctx)
        except TradeCompletionRejected as rejected:
            assert rejected.code == "SEND_FAILED"
        stored = ctx.store.get_by_idea("provider-uso-fail")
        assert stored is not None
        assert stored.request_id == result.intake.prepared.record.request_id

    run_readonly_connection(
        transport,
        callback=_callback(),
        on_research=_supplemental,
        **_connection_args(budget),
    )
    stored = ctx.store.get_by_idea("provider-uso-fail")
    assert stored is not None
    assert stored.source_content_digest != ""


def test_checkpoint_does_not_advance_when_supplemental_retention_fails() -> None:
    enable_offline_test_workflow()
    raw = _uso_mime()
    transport = Scripted(
        [
            (200, _grant_body()),
            *_ready(
                _listed("provider-uso-crash"),
                _rfc822("provider-uso-crash", raw),
            ),
        ]
    )
    budget, _store = _open_budget()
    completed: list[str] = []

    def _boom(message: object) -> None:
        del message
        raise RuntimeError("SUPPLEMENTAL_RETENTION_FAILED")

    try:
        run_readonly_connection(
            transport,
            callback=_callback(),
            on_research=_boom,
            on_completed=completed.append,
            **_connection_args(budget),
        )
    except RuntimeError as error:
        assert str(error) == "SUPPLEMENTAL_RETENTION_FAILED"
    assert completed == []


def test_complete_instruction_bypasses_scheduled_supplemental_retention() -> None:
    enable_offline_test_workflow()
    message = EmailMessage()
    message["Message-ID"] = "<aapl-complete-sched@example.invalid>"
    message["From"] = "Desk <research@statsedge.example>"
    message["Subject"] = "AAPL exact buy"
    message["Authentication-Results"] = AUTH
    message.set_content(
        "Here's my exact buy in $AAPL. Buy $10.00. Stop-loss $9.00. Target $12.00.\n"
    )
    raw = message.as_bytes()
    ctx = context()
    transport = Scripted(
        [
            (200, _grant_body()),
            *_ready(
                _listed("provider-complete"),
                _rfc822("provider-complete", raw),
            ),
        ]
    )
    budget, _store = _open_budget()
    seen: list[str] = []

    def _supplemental(acquired: object) -> None:
        result = retain_scheduled_acquired(
            acquired,
            ctx,
            sender="lane3a-sender@example.invalid",
            raw_mime=raw,
        )
        seen.append("bypass" if result.bypass_primary else "retain")

    run_readonly_connection(
        transport,
        callback=_callback(),
        on_research=_supplemental,
        **_connection_args(budget),
    )
    assert seen == ["bypass"]
    assert ctx.store.get_by_idea("provider-complete") is None


def test_acquired_message_without_mime_cannot_invent_uso_body() -> None:
    enable_offline_test_workflow()
    raw = _uso_mime()
    transport = Scripted(
        [
            (200, _grant_body()),
            *_ready(
                _listed("provider-uso-nomime"),
                _rfc822("provider-uso-nomime", raw),
            ),
        ]
    )
    budget, _store = _open_budget()
    evidence = run_readonly_connection(
        transport, callback=_callback(), **_connection_args(budget)
    )
    acquired = evidence.messages[0]
    ctx = context()
    result = retain_scheduled_acquired(
        acquired, ctx, sender="lane3a-sender@example.invalid"
    )
    assert acquired.content_digest != ""
    assert acquired.subject == SUBJECT
    assert acquired.mentioned_symbols == ()
    assert result.retained is False
    assert result.idea is None or result.idea.instrument.value != "USO"
    assert ctx.store.get_by_idea("provider-uso-nomime") is None
