"""Track B public CLI consumer checks with synthetic authority only."""

from __future__ import annotations

import tempfile
from decimal import Decimal
from pathlib import Path

import pytest

from swingtrade.alpaca_paper_acceptance_cli import classify_operational_sitting, main
from swingtrade.alpaca_paper_dispatch import SyntheticPaperTransport
from swingtrade.alpaca_paper_lifecycle import approved_test_order, identities
from swingtrade.alpaca_paper_release_consume import MemoryReleaseStore
from tests.unit.test_alpaca_paper_final_combined_acceptance import _cli_env, _statsedge
from tests.unit.test_alpaca_paper_lifecycle import _NOW, Connections, MemoryLedger
from tests.unit.test_alpaca_paper_public_cli_e2e import _bind_positive_path
from tests.unit.test_alpaca_paper_statsedge_consumer import _packet, _write_grant


def _install_synthetic_grant(monkeypatch: pytest.MonkeyPatch) -> Path:
    root = Path(tempfile.mkdtemp())
    monkeypatch.setenv("LANE3_STATSEDGE_HANDOFF_ROOT", str(root))
    monkeypatch.delenv("LANE2_STATSEDGE_HANDOFF_PATH", raising=False)
    _write_grant(root)
    return root


def _bind_track_b_positive(
    monkeypatch: pytest.MonkeyPatch,
    *,
    ledger: MemoryLedger,
    store: MemoryReleaseStore,
    links: Connections,
    packet: str | None = None,
    release_status: str = "OPERATIONAL_RELEASE_VERIFIED",
    counts: tuple[int, int] = (0, 0),
    dispatch=None,
) -> list[dict[str, str]]:
    calls = _bind_positive_path(
        monkeypatch,
        ledger=ledger,
        store=store,
        links=links,
        release_status=release_status,
        counts=counts,
        dispatch=dispatch,
    )
    monkeypatch.setenv("LANE2_TRACK", "B")
    _install_synthetic_grant(monkeypatch)
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_statsedge_consumer.economic_admission_accepted",
        lambda: True,
    )
    monkeypatch.setattr(
        "swingtrade.group4_email.signal_eligibility.drain_forward_handoffs",
        lambda: ((_packet() if packet is None else packet),),
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_operational_release.load_published_release",
        lambda: ({"instruction_id": "statsedge_instruction_01"}, "a" * 64),
    )
    return calls


def test_track_b_consumer_packet_reaches_public_cli_once(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)
    calls = _bind_positive_path(monkeypatch, ledger=ledger, store=store, links=links)
    monkeypatch.setenv("LANE2_TRACK", "B")
    _install_synthetic_grant(monkeypatch)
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


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"authenticated": "False", "unauthenticated": "True"}, "INSTRUCTION_UNAUTHENTICATED"),
        ({"historical": "True", "current": "False"}, "INSTRUCTION_NOT_CURRENT"),
        (
            {"quantity": "NONE", "order_type": "NONE", "time_in_force": "NONE"},
            "INSTRUCTION_INCOMPLETE",
        ),
        ({"instrument": "MRNA"}, "CAMPAIGN_EXTENSION_REQUIRED"),
        ({"replay": "DUPLICATE"}, "ECONOMIC_REPLAY"),
        ({"amended": "True"}, "AMENDMENT_RELATION_UNRESOLVED"),
        ({"incomplete": "True"}, "INSTRUCTION_INCOMPLETE"),
    ],
)
def test_track_b_denied_packets_submit_zero(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    overrides: dict[str, str],
    reason: str,
) -> None:
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)
    calls = _bind_track_b_positive(
        monkeypatch,
        ledger=ledger,
        store=store,
        links=links,
        packet=_packet(**overrides),
    )
    code = main()
    text = capsys.readouterr().out
    assert code == 1
    assert reason in text
    assert "SUBMIT_CALLS=0" in text
    assert calls == []


def test_track_b_invalid_operational_release_submits_zero(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)
    calls = _bind_track_b_positive(
        monkeypatch,
        ledger=ledger,
        store=store,
        links=links,
        release_status="OPERATIONAL_RELEASE_UNVERIFIED",
    )
    code = main()
    text = capsys.readouterr().out
    assert code == 2
    assert "SUBMIT_CALLS=0" in text
    assert calls == []


def test_track_b_replayed_release_submits_zero(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)
    calls = _bind_track_b_positive(
        monkeypatch, ledger=ledger, store=store, links=links
    )
    assert main() == 0
    capsys.readouterr()
    ledger.rows.clear()
    ledger.clients.clear()
    replay = main()
    text = capsys.readouterr().out
    assert replay == 2
    assert "SUBMIT_CALLS=0" in text
    assert len(calls) == 1


def test_track_b_risk_ceiling_submits_zero(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)
    calls = _bind_track_b_positive(
        monkeypatch, ledger=ledger, store=store, links=links, counts=(3, 0)
    )
    code = main()
    text = capsys.readouterr().out
    assert code == 2
    assert "RISK_LIMIT_EXHAUSTED" in text
    assert "SUBMIT_CALLS=0" in text
    assert calls == []


def test_track_b_failed_confirmation_submits_zero(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)
    calls = _bind_track_b_positive(
        monkeypatch, ledger=ledger, store=store, links=links
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_release_consume.confirm_release",
        lambda _connection, _binding: "COMMIT_UNCONFIRMED",
    )
    code = main()
    text = capsys.readouterr().out
    assert code == 2
    assert "COMMIT_UNCONFIRMED" in text
    assert "SUBMIT_CALLS=0" in text
    assert calls == []


def test_track_b_failed_exclusive_claim_submits_zero(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)
    calls = _bind_track_b_positive(
        monkeypatch, ledger=ledger, store=store, links=links
    )

    def denied_claim(connection: object, intent_id: str, *, event_id: str):
        del connection, event_id
        from swingtrade.execution_ledger_paper import PaperAdmission

        return PaperAdmission(
            intent_id=intent_id,
            idempotency_key=intent_id,
            client_order_id="denied",
            digest="0" * 64,
            inserted=False,
            attempt_state="EXCLUSIVE",
            outcome="NONE",
            admissions=1,
            exclusive_attempts=1,
            authorizes_submission=False,
        )

    monkeypatch.setattr(ledger, "claim_attempt", denied_claim)
    code = main()
    text = capsys.readouterr().out
    assert code == 2
    assert "EXCLUSIVE_ATTEMPT_COLLISION" in text
    assert "SUBMIT_CALLS=0" in text
    assert calls == []


def test_track_b_unknown_outcome_does_not_resubmit(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)

    def timeout(_request: dict[str, str]) -> dict[str, object]:
        raise TimeoutError

    calls = _bind_track_b_positive(
        monkeypatch, ledger=ledger, store=store, links=links, dispatch=timeout
    )
    first = main()
    first_text = capsys.readouterr().out
    assert first == 2
    assert "BROKER_OUTCOME_UNKNOWN" in first_text
    assert "SUBMIT_CALLS=1" in first_text
    second = main()
    second_text = capsys.readouterr().out
    assert second == 2
    assert "SUBMIT_CALLS=0" in second_text
    assert len(calls) == 1


def test_track_a_and_track_b_keep_independent_release_and_attempt_identities(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)
    calls = _bind_positive_path(monkeypatch, ledger=ledger, store=store, links=links)
    assert main() == 0
    first = capsys.readouterr().out
    assert "SUBMIT_CALLS=1" in first
    track_a_intent = next(iter(ledger.rows))
    track_a_release = next(iter(store.rows))
    ledger.rows.clear()
    ledger.clients.clear()
    store.rows.clear()
    _bind_track_b_positive(monkeypatch, ledger=ledger, store=store, links=links)
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_operational_release.load_published_release",
        lambda: ({"instruction_id": "statsedge_instruction_01"}, "b" * 64),
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_operational_observations.collect_operational_observations",
        lambda **_kwargs: __import__(
            "tests.unit.test_alpaca_paper_public_cli_e2e", fromlist=["_observed"]
        )._observed(day_count=1, campaign_count=1),
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_acceptance_cli.production_admission_counts",
        lambda _order, _observed_at: (1, 1),
    )
    code = main()
    second = capsys.readouterr().out
    assert code == 0
    assert "TEST_B_HANDOFF_LOADED" in second
    assert "SUBMIT_CALLS=1" in second
    track_b_intent = next(iter(ledger.rows))
    track_b_release = next(iter(store.rows))
    assert track_a_intent != track_b_intent
    assert track_a_release != track_b_release
    assert len(calls) == 1
    del calls
