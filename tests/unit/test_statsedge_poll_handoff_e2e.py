"""Injected poll-to-handoff-to-consumer path. No Gmail, broker, or database."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import consume_executable_statsedge
from swingtrade.alpaca_paper_statsedge_consumer import load_statsedge_for_public_cli
from swingtrade.group4_email.research_delivery import (
    ResearchCandidateStore,
    ResearchDeliveryRejected,
)
from swingtrade.group4_email.signal_eligibility import drain_forward_handoffs
from swingtrade.statsedge_authenticated_handoff import (
    ExecutionPolicy,
    PublishContext,
    clear_publish_context,
    flush_pending_publications,
    install_publish_context,
    source_from_eligibility,
)
from swingtrade.statsedge_economic_admission import LIVE_HOST, PAPER_HOST
from swingtrade.statsedge_instruction_grant import INSTRUCTION_DECISION
from tests.group4_email.test_signal_eligibility import _acquired, _classify, _enable_poll
from tests.unit.test_statsedge_authenticated_handoff import POLICY
from tests.unit.test_statsedge_economic_admission import BLOB, _admission

NOW = 1_766_145_600


class InjectedPaperTransport:
    """Test-owned PAPER sink. LIVE hosts and duplicate identities are refused."""

    def __init__(self) -> None:
        self.posts: list[object] = []

    def submit(self, order: object) -> dict[str, str]:
        host = str(getattr(order, "host", ""))
        if host != PAPER_HOST or host == LIVE_HOST:
            raise GrantError("LIVE_REJECTED")
        identity = (
            str(getattr(order, "instruction_id", "")),
            str(getattr(order, "provenance_id", "")),
        )
        seen = {
            (
                str(getattr(item, "instruction_id", "")),
                str(getattr(item, "provenance_id", "")),
            )
            for item in self.posts
        }
        if identity in seen:
            raise GrantError("DUPLICATE_SUBMISSION")
        self.posts.append(order)
        return {"status": "accepted", "id": "paper-injected-1"}


class DurableTestReceipt:
    """Isolated identity ledger. Not PostgreSQL and not a production writer."""

    def __init__(self) -> None:
        self.rows: dict[str, str] = {}

    def admit(self, instruction_id: str, digest: str) -> str:
        key = f"{instruction_id}|{digest}"
        if key in self.rows:
            return "REPLAY"
        self.rows[key] = "INSERTED"
        return "INSERTED"


def _message() -> object:
    candidate, digest = _classify(
        "AAPL exact buy",
        "Here's my exact buy in $AAPL. Buy $185.00. Stop-loss $180.00.",
        "provider-e2e",
        "<e2e@example.invalid>",
        aligned=True,
    )
    return _acquired(candidate, digest, received=str(NOW), provider="provider-e2e")


def _context(
    tmp_path: Path,
    grant: dict[str, object],
    *,
    admission_effective: bool = True,
    policy: ExecutionPolicy = POLICY,
    expires_at: int = NOW + 3_600,
) -> PublishContext:
    return PublishContext(
        now=NOW,
        admission=_admission(not_before=NOW - 60, expires_at=expires_at),
        instruction_grant=grant,
        key=b"k" * 32,
        ledger_path=tmp_path / "ledger.json",
        envelope_path=tmp_path / "envelope.json",
        plaintext_path=tmp_path / "forward-test-b-handoff.txt",
        pending_path=tmp_path / "pending.json",
        source_blob=BLOB,
        recorded_blob=BLOB,
        ancestor=True,
        admission_effective=admission_effective,
        policy=policy,
    )


def _grant_for(source: object) -> dict[str, object]:
    return {
        "campaign_id": "OPERATOR_LANE2_ALPACA_PAPER_VALIDATION_CAMPAIGN_AUTHORIZED",
        "content_digest": source.content_digest,
        "decision": INSTRUCTION_DECISION,
        "direction": source.side,
        "economic_policy": "OPERATOR_LANE3_STATSEDGE_PAPER_ECONOMIC_ADMISSION_AUTHORIZED",
        "entry": source.entry,
        "expires_at": NOW + 3_600,
        "instrument": source.instrument,
        "instruction_id": source.instruction_id,
        "max_notional": "500",
        "order_type": "LIMIT",
        "quantity": "1",
        "received_at": source.received_at,
        "revoked": False,
        "signal_at": source.signal_at,
        "source_fingerprint": source.source_fingerprint,
        "time_in_force": "DAY",
    }


def _deliver(tmp_path: Path, message: object) -> str:
    store = ResearchCandidateStore(
        tmp_path / "research",
        b"r" * 32,
        now=lambda: NOW,
        protect=lambda _path: None,
    )
    return store.deliver(message)


def _source_of(message: object) -> object:
    from swingtrade.group4_email.signal_eligibility import eligibility_from_acquired

    eligibility = eligibility_from_acquired(message)
    return source_from_eligibility(eligibility, received_at=NOW, signal_at=NOW)


def _consume(
    monkeypatch: pytest.MonkeyPatch, path: Path, transport: InjectedPaperTransport
) -> object:
    packet = path.read_text(encoding="utf-8")
    fields = dict(
        line.split("=", 1) for line in packet.splitlines() if "=" in line
    )
    now = int(time.time())
    grant = {
        "campaign_id": "OPERATOR_LANE2_ALPACA_PAPER_VALIDATION_CAMPAIGN_AUTHORIZED",
        "content_digest": fields["content_digest"],
        "decision": INSTRUCTION_DECISION,
        "direction": fields["side"],
        "economic_policy": "OPERATOR_LANE3_STATSEDGE_PAPER_ECONOMIC_ADMISSION_AUTHORIZED",
        "entry": fields["entry"],
        "expires_at": now + 3600,
        "instrument": fields["instrument"],
        "instruction_id": fields["candidate_id"],
        "max_notional": "500",
        "order_type": "LIMIT",
        "quantity": "1",
        "received_at": now - 10,
        "revoked": False,
        "signal_at": now - 20,
        "source_fingerprint": fields["source_fingerprint"],
        "time_in_force": "DAY",
    }
    (path.parent / "instruction-grant.json").write_text(
        json.dumps(grant), encoding="utf-8"
    )
    monkeypatch.setenv("LANE2_STATSEDGE_HANDOFF_PATH", str(path))
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_statsedge_consumer.economic_admission_accepted",
        lambda: True,
    )
    instruction = load_statsedge_for_public_cli()
    assert instruction is not None
    order = consume_executable_statsedge(
        instruction,
        campaign_id="camp",
        account_id="acct",
        session_id="sess",
    )
    transport.submit(order)
    return order


@pytest.fixture(autouse=True)
def _clear_context() -> None:
    clear_publish_context()
    drain_forward_handoffs()
    yield
    clear_publish_context()
    drain_forward_handoffs()


def test_scheduled_poll_source_invokes_pending_flush_and_inspect_publish() -> None:
    connect = Path("src/swingtrade/gmail_local_connect.py").read_text(encoding="utf-8")
    delivery = Path("src/swingtrade/group4_email/research_delivery.py").read_text(
        encoding="utf-8"
    )
    assert "flush_pending_publications" in connect
    assert "arm_forward_intake_poll" in connect
    assert "publish_from_acquired" in delivery
    assert "inspect_acquired_if_enabled" in delivery


def test_poll_entrypoint_publishes_then_lane2_consumes_injected_paper(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    message = _message()
    source = _source_of(message)
    assert source.authenticated is True
    assert source.incomplete is False
    assert source.current is True
    assert source.instrument == "AAPL"
    assert source.side == "BUY"
    assert source.entry == "185.00"
    grant = _grant_for(source)
    install_publish_context(_context(tmp_path, grant))
    _enable_poll(monkeypatch)
    assert _deliver(tmp_path, message) in {"DELIVERED", "SKIPPED"}
    plaintext = tmp_path / "forward-test-b-handoff.txt"
    assert plaintext.is_file()
    assert "quantity=1" in plaintext.read_text(encoding="utf-8")
    assert "economic_admission=True" in plaintext.read_text(encoding="utf-8")
    receipts = DurableTestReceipt()
    transport = InjectedPaperTransport()
    order = _consume(monkeypatch, plaintext, transport)
    assert order.instruction_id == source.instruction_id
    assert order.provenance_id == source.content_digest
    assert str(order.limit_price) in {"185.00", "185.0"}
    assert order.host == PAPER_HOST
    assert receipts.admit(order.instruction_id, order.provenance_id) == "INSERTED"
    assert _deliver(tmp_path, message) in {"DELIVERED", "SKIPPED"}
    replay_instruction = load_statsedge_for_public_cli()
    assert replay_instruction is not None
    replay_order = consume_executable_statsedge(
        replay_instruction,
        campaign_id="camp",
        account_id="acct",
        session_id="sess",
    )
    assert replay_order.instruction_id == source.instruction_id
    assert receipts.admit(replay_order.instruction_id, replay_order.provenance_id) == "REPLAY"
    with pytest.raises(GrantError) as caught:
        transport.submit(replay_order)
    assert caught.value.reason == "DUPLICATE_SUBMISSION"
    assert len(transport.posts) == 1


def test_pending_survives_restart_until_grant_then_publishes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    message = _message()
    source = _source_of(message)
    empty = _grant_for(source)
    empty["decision"] = "LANE3_STATSEDGE_PAPER_INSTRUCTION_NOT_YET_EFFECTIVE"
    install_publish_context(_context(tmp_path, empty))
    _enable_poll(monkeypatch)
    _deliver(tmp_path, message)
    plaintext = tmp_path / "forward-test-b-handoff.txt"
    assert plaintext.is_file() is False
    assert (tmp_path / "pending.json").is_file()
    clear_publish_context()
    drain_forward_handoffs()
    install_publish_context(_context(tmp_path, _grant_for(source)))
    outcome = flush_pending_publications()
    assert outcome.status == "PUBLISHED"
    assert plaintext.is_file()
    transport = InjectedPaperTransport()
    order = _consume(monkeypatch, plaintext, transport)
    assert order.instruction_id == source.instruction_id
    assert len(transport.posts) == 1


def test_missing_expired_and_live_authorization_block(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    message = _message()
    source = _source_of(message)
    _enable_poll(monkeypatch)
    closed = _context(tmp_path, _grant_for(source), admission_effective=False)
    install_publish_context(closed)
    _deliver(tmp_path, message)
    assert (tmp_path / "forward-test-b-handoff.txt").is_file() is False
    expired = _grant_for(source)
    expired["expires_at"] = NOW
    install_publish_context(_context(tmp_path, expired))
    _deliver(tmp_path, message)
    assert (tmp_path / "forward-test-b-handoff.txt").is_file() is False
    live = ExecutionPolicy(
        quantity="1",
        order_type="LIMIT",
        time_in_force="DAY",
        host=LIVE_HOST,
    )
    install_publish_context(_context(tmp_path, _grant_for(source), policy=live))
    with pytest.raises(ResearchDeliveryRejected) as caught:
        _deliver(tmp_path, message)
    assert caught.value.code == "LIVE_REJECTED"


def test_unauthenticated_message_does_not_publish(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    candidate, digest = _classify(
        "AAPL exact buy",
        "Here's my exact buy in $AAPL. Buy $185.00. Stop-loss $180.00.",
        "provider-unauth",
        "<unauth@example.invalid>",
        aligned=False,
    )
    message = _acquired(candidate, digest, received=str(NOW), provider="provider-unauth")
    source = _source_of(message)
    install_publish_context(_context(tmp_path, _grant_for(source)))
    _enable_poll(monkeypatch)
    _deliver(tmp_path, message)
    assert (tmp_path / "forward-test-b-handoff.txt").is_file() is False
    assert (tmp_path / "pending.json").is_file() is False


def test_instruction_acquired_before_economic_admission_is_recovered(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    message = _message()
    source = _source_of(message)
    install_publish_context(
        _context(tmp_path, _grant_for(source), admission_effective=False)
    )
    _enable_poll(monkeypatch)
    _deliver(tmp_path, message)
    plaintext = tmp_path / "forward-test-b-handoff.txt"
    assert plaintext.is_file() is False
    assert (tmp_path / "pending.json").is_file()
    clear_publish_context()
    install_publish_context(_context(tmp_path, _grant_for(source)))
    outcome = flush_pending_publications()
    assert outcome.status == "PUBLISHED"
    assert plaintext.is_file()
    transport = InjectedPaperTransport()
    order = _consume(monkeypatch, plaintext, transport)
    assert order.instruction_id == source.instruction_id
    assert len(transport.posts) == 1


def test_expired_pending_is_not_revived(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    message = _message()
    source = _source_of(message)
    _enable_poll(monkeypatch)
    install_publish_context(
        _context(tmp_path, _grant_for(source), admission_effective=False)
    )
    _deliver(tmp_path, message)
    assert (tmp_path / "pending.json").is_file()
    install_publish_context(
        _context(
            tmp_path,
            _grant_for(source),
            admission_effective=True,
            expires_at=NOW,
        )
    )
    outcome = flush_pending_publications()
    assert outcome.status == "SKIPPED"
    assert (tmp_path / "forward-test-b-handoff.txt").is_file() is False
