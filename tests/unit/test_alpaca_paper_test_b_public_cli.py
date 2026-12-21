"""Track B public CLI consumer checks with synthetic authority only."""

from __future__ import annotations

from decimal import Decimal

import pytest

from swingtrade.alpaca_paper_acceptance_cli import classify_operational_sitting, main
from swingtrade.alpaca_paper_dispatch import SyntheticPaperTransport
from swingtrade.alpaca_paper_lifecycle import approved_test_order, identities
from swingtrade.alpaca_paper_release_consume import MemoryReleaseStore
from tests.unit.test_alpaca_paper_final_combined_acceptance import _cli_env, _statsedge
from tests.unit.test_alpaca_paper_lifecycle import _NOW, Connections, MemoryLedger
from tests.unit.test_alpaca_paper_public_cli_e2e import _bind_positive_path
from tests.unit.test_alpaca_paper_statsedge_consumer import _packet


def test_track_b_consumer_packet_reaches_public_cli_once(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)
    calls = _bind_positive_path(monkeypatch, ledger=ledger, store=store, links=links)
    monkeypatch.setenv("LANE2_TRACK", "B")
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_statsedge_consumer.economic_admission_accepted",
        lambda: True,
    )
    monkeypatch.setattr(
        "swingtrade.group4_email.signal_eligibility.drain_forward_handoffs",
        lambda: (_packet(),),
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_operational_release.load_published_release",
        lambda: ({"instruction_id": "statsedge_instruction_01"}, "a" * 64),
    )
    code = main()
    text = capsys.readouterr().out
    assert "TEST_B_HANDOFF_LOADED" in text
    assert "TEST_B_SYNTHETIC_INSTRUCTION_CONSUMED" in text
    assert "LIFECYCLE=ACKNOWLEDGED" in text
    assert "SUBMIT_CALLS=1" in text
    assert code == 0
    assert len(calls) == 1
    replay = main()
    replay_text = capsys.readouterr().out
    assert replay == 2
    assert "SUBMIT_CALLS=0" in replay_text
    assert len(calls) == 1
    track_a = identities(
        approved_test_order(
            limit_price=Decimal("10"),
            campaign_id="camp",
            account_id="acct",
            session_id="sess",
        ),
        observed_at=_NOW,
    )
    from swingtrade.alpaca_paper_lifecycle import consume_executable_statsedge

    track_b_order = identities(
        consume_executable_statsedge(
            _statsedge(),
            campaign_id="camp",
            account_id="acct",
            session_id="sess",
        ),
        observed_at=_NOW,
    )
    assert track_a[0].intent_id != track_b_order[0].intent_id
    assert track_a[2] != track_b_order[2]


def test_track_b_invalid_release_submits_zero(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _cli_env(monkeypatch, track="B")
    ledger = MemoryLedger()
    links = Connections(ledger)
    code, lines = classify_operational_sitting(
        now=_NOW,
        ledger=ledger,
        open_writer=links.open,
        open_reader=links.open,
        commit=links.commit,
        close=links.close,
        synthetic=object(),
        statsedge=_statsedge(completeness="INCOMPLETE"),
    )
    text = "\n".join(lines)
    assert code == 1
    assert "INSTRUCTION_INCOMPLETE" in text
    assert "SUBMIT_CALLS=0" in text


def test_track_a_position_blocks_track_b_without_closing_capacity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _cli_env(monkeypatch, track="B")
    monkeypatch.setenv("LANE2_POSITION", "1")
    monkeypatch.setenv("LANE2_DAY_COUNT", "1")
    monkeypatch.setenv("LANE2_CAMPAIGN_COUNT", "1")
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_acceptance_cli.application_role_certified",
        lambda: True,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.application_role_certified",
        lambda: True,
    )
    ledger = MemoryLedger()
    links = Connections(ledger)
    transport = SyntheticPaperTransport(lambda _request: {"status": "accepted"})
    code, lines = classify_operational_sitting(
        now=_NOW,
        ledger=ledger,
        open_writer=links.open,
        open_reader=links.open,
        commit=links.commit,
        close=links.close,
        synthetic=transport,
        statsedge=_statsedge(),
    )
    text = "\n".join(lines)
    assert code != 0
    assert "POSITION_LIMIT" in text or "LIFECYCLE=POSITION_LIMIT" in text
    assert "SUBMIT_CALLS=0" in text
    assert transport.calls == []


def test_open_order_blocks_track_b(monkeypatch: pytest.MonkeyPatch) -> None:
    _cli_env(monkeypatch, track="B")
    monkeypatch.setenv("LANE2_OPEN_ORDERS", "1")
    monkeypatch.setenv("LANE2_DAY_COUNT", "1")
    monkeypatch.setenv("LANE2_CAMPAIGN_COUNT", "1")
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_acceptance_cli.application_role_certified",
        lambda: True,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.application_role_certified",
        lambda: True,
    )
    ledger = MemoryLedger()
    links = Connections(ledger)
    transport = SyntheticPaperTransport(lambda _request: {"status": "accepted"})
    code, lines = classify_operational_sitting(
        now=_NOW,
        ledger=ledger,
        open_writer=links.open,
        open_reader=links.open,
        commit=links.commit,
        close=links.close,
        synthetic=transport,
        statsedge=_statsedge(),
    )
    text = "\n".join(lines)
    assert "OPEN_ORDER_LIMIT" in text
    assert "SUBMIT_CALLS=0" in text
    del code
