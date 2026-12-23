"""StatsEdge public-CLI consumer checks. Research records are never orders."""

from __future__ import annotations

import json
import time
from decimal import Decimal
from pathlib import Path

import pytest

from swingtrade.alpaca_paper_acceptance_cli import classify_operational_sitting
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import (
    approved_test_order,
    consume_executable_statsedge,
    instruction_identity,
)
from swingtrade.alpaca_paper_statsedge_consumer import (
    classify_retained_research_text,
    discover_retained_research,
    instruction_from_forward_handoff,
    load_captured_handoff_file,
    load_statsedge_for_public_cli,
    parse_forward_handoff_packet,
)
from swingtrade.group4_email.signal_eligibility import FORWARD_HANDOFF_BANNER
from tests.unit.test_alpaca_paper_final_combined_acceptance import _cli_env
from tests.unit.test_alpaca_paper_lifecycle import _NOW


def _packet(**overrides: str) -> str:
    fields = {
        "authenticated": "True",
        "unauthenticated": "False",
        "incomplete": "False",
        "historical": "False",
        "current": "True",
        "amended": "False",
        "instrument": "AAPL",
        "side": "BUY",
        "entry": "10",
        "quantity": "1",
        "order_type": "LIMIT",
        "time_in_force": "DAY",
        "candidate_id": "statsedge_instruction_01",
        "content_digest": "b" * 64,
        "replay": "NEW",
        "economic_admission": "True",
        "broker_submission": "True",
        "executable": "True",
        "order_intent": "NONE",
        "source_fingerprint": "c" * 64,
    }
    fields.update(overrides)
    lines = [FORWARD_HANDOFF_BANNER]
    lines.extend(f"{key}={value}" for key, value in fields.items())
    lines.append(FORWARD_HANDOFF_BANNER)
    return "\n".join(lines)


def _write_grant(directory: Path, **overrides: object) -> Path:
    now = int(time.time())
    document: dict[str, object] = {
        "campaign_id": "OPERATOR_LANE2_ALPACA_PAPER_VALIDATION_CAMPAIGN_AUTHORIZED",
        "content_digest": "b" * 64,
        "decision": "OPERATOR_LANE3_STATSEDGE_PAPER_INSTRUCTION_AUTHORIZED",
        "direction": "BUY",
        "economic_policy": "OPERATOR_LANE3_STATSEDGE_PAPER_ECONOMIC_ADMISSION_AUTHORIZED",
        "entry": "10",
        "expires_at": now + 3600,
        "instrument": "AAPL",
        "instruction_id": "statsedge_instruction_01",
        "max_notional": "500",
        "order_type": "LIMIT",
        "quantity": "1",
        "received_at": now - 10,
        "revoked": False,
        "signal_at": now - 20,
        "source_fingerprint": "c" * 64,
        "time_in_force": "DAY",
    }
    document.update(overrides)
    path = directory / "instruction-grant.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def test_missing_handoff_is_absent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("LANE3_STATSEDGE_HANDOFF_ROOT", str(tmp_path))
    monkeypatch.delenv("LANE2_STATSEDGE_HANDOFF_PATH", raising=False)
    assert load_statsedge_for_public_cli() is None


def test_captured_handoff_file_is_loaded(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "authentic-forward-handoff.txt"
    path.write_text(_packet(), encoding="utf-8")
    _write_grant(tmp_path)
    monkeypatch.setenv("LANE2_STATSEDGE_HANDOFF_PATH", str(path))
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_statsedge_consumer.economic_admission_accepted",
        lambda: True,
    )
    instruction = load_statsedge_for_public_cli()
    assert instruction is not None
    assert instruction.instruction_id == "statsedge_instruction_01"
    assert instruction.symbol == "AAPL"


def test_captured_handoff_without_grant_is_denied(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "authentic-forward-handoff.txt"
    path.write_text(_packet(), encoding="utf-8")
    monkeypatch.setenv("LANE2_STATSEDGE_HANDOFF_PATH", str(path))
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_statsedge_consumer.economic_admission_accepted",
        lambda: True,
    )
    with pytest.raises(GrantError) as caught:
        load_statsedge_for_public_cli()
    assert caught.value.reason == "INSTRUCTION_GRANT_DENIED"


def test_expired_instruction_grant_is_denied(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "authentic-forward-handoff.txt"
    path.write_text(_packet(), encoding="utf-8")
    _write_grant(tmp_path, expires_at=int(time.time()) - 1)
    monkeypatch.setenv("LANE2_STATSEDGE_HANDOFF_PATH", str(path))
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_statsedge_consumer.economic_admission_accepted",
        lambda: True,
    )
    with pytest.raises(GrantError) as caught:
        load_statsedge_for_public_cli()
    assert caught.value.reason == "INSTRUCTION_GRANT_DENIED"


def test_instruction_identity_mismatch_is_denied(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "authentic-forward-handoff.txt"
    path.write_text(_packet(), encoding="utf-8")
    _write_grant(tmp_path, instruction_id="other_instruction")
    monkeypatch.setenv("LANE2_STATSEDGE_HANDOFF_PATH", str(path))
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_statsedge_consumer.economic_admission_accepted",
        lambda: True,
    )
    with pytest.raises(GrantError) as caught:
        load_statsedge_for_public_cli()
    assert caught.value.reason == "INSTRUCTION_GRANT_DENIED"


def test_missing_captured_handoff_file_is_absent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv(
        "LANE2_STATSEDGE_HANDOFF_PATH", str(tmp_path / "absent-handoff.txt")
    )
    with pytest.raises(GrantError) as caught:
        load_statsedge_for_public_cli()
    assert caught.value.reason == "STATSEDGE_EXECUTABLE_HANDOFF_ABSENT"


def test_captured_file_without_banner_is_absent(tmp_path: Path) -> None:
    path = tmp_path / "not-a-handoff.txt"
    path.write_text("instrument=AAPL\n", encoding="utf-8")
    with pytest.raises(GrantError) as caught:
        load_captured_handoff_file(str(path))
    assert caught.value.reason == "STATSEDGE_EXECUTABLE_HANDOFF_ABSENT"


def test_discovery_ignores_header_and_does_not_assume_aapl() -> None:
    rendered = "\n".join(
        [
            "NO_ORDER_RESEARCH_CANDIDATES",
            "economic_dispatch=False",
            "order_intent=NONE",
            "active_count=2",
            "item=1",
            "record_id=aaa",
            "mentioned_symbols=MRNA,PDF,PYPL",
            "completeness=INCOMPLETE",
            "handoff=no",
            "order_intent=NONE",
            "item=2",
            "record_id=bbb",
            "mentioned_symbols=NTRA",
            "completeness=INCOMPLETE",
            "handoff=no",
            "order_intent=NONE",
            "NO_ORDER_RESEARCH_CANDIDATES",
        ]
    )
    discovery = classify_retained_research_text(rendered)
    assert discovery["records"] == 2
    assert discovery["symbols"] == ["MRNA", "PDF", "PYPL", "NTRA"]
    assert discovery["executable_count"] == 0
    assert "AAPL" not in discovery["symbols"]


def test_production_discovery_does_not_read_gmail_grant_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def denied() -> str:
        raise AssertionError("GMAIL_GRANT_KEY_READ")

    monkeypatch.setattr(
        "swingtrade.gmail_local_connect.inspect_local_research_records",
        denied,
    )
    discovery = discover_retained_research()
    assert discovery["discovery"] == "RETAINED_RESEARCH_INSPECTION_REQUIRES_LANE3"
    assert discovery["executable_count"] == 0
    assert discovery["symbols"] == []


def test_incomplete_packet_is_rejected() -> None:
    with pytest.raises(GrantError) as caught:
        parse_forward_handoff_packet(FORWARD_HANDOFF_BANNER + "\ninstrument=AAPL\n")
    assert caught.value.reason == "INSTRUCTION_INCOMPLETE"


def test_unauthenticated_packet_is_rejected() -> None:
    with pytest.raises(GrantError) as caught:
        instruction_from_forward_handoff(_packet(authenticated="False", unauthenticated="True"))
    assert caught.value.reason == "INSTRUCTION_UNAUTHENTICATED"


def test_historical_packet_is_rejected() -> None:
    with pytest.raises(GrantError) as caught:
        instruction_from_forward_handoff(_packet(historical="True", current="False"))
    assert caught.value.reason == "INSTRUCTION_NOT_CURRENT"


def test_missing_economics_are_not_inferred() -> None:
    with pytest.raises(GrantError) as caught:
        instruction_from_forward_handoff(_packet(quantity="NONE", order_type="NONE"))
    assert caught.value.reason == "INSTRUCTION_INCOMPLETE"


def test_non_aapl_discovery_requires_campaign_extension() -> None:
    with pytest.raises(GrantError) as caught:
        instruction_from_forward_handoff(_packet(instrument="MRNA"))
    assert caught.value.reason == "CAMPAIGN_EXTENSION_REQUIRED"


def test_closed_economic_admission_is_preserved(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_statsedge_consumer.economic_admission_accepted",
        lambda: False,
    )
    with pytest.raises(GrantError) as caught:
        instruction_from_forward_handoff(_packet())
    assert caught.value.reason == "ECONOMIC_ADMISSION_DENIED"


def test_amended_packet_is_rejected() -> None:
    with pytest.raises(GrantError) as caught:
        instruction_from_forward_handoff(_packet(amended="True"))
    assert caught.value.reason == "AMENDMENT_RELATION_UNRESOLVED"


def test_replayed_packet_is_rejected() -> None:
    with pytest.raises(GrantError) as caught:
        instruction_from_forward_handoff(_packet(replay="DUPLICATE"))
    assert caught.value.reason == "ECONOMIC_REPLAY"


def test_research_packet_is_not_executable() -> None:
    with pytest.raises(GrantError) as caught:
        instruction_from_forward_handoff(_packet(executable="False"))
    assert caught.value.reason == "RESEARCH_CANDIDATE_NOT_EXECUTABLE"


def test_synthetic_admission_can_build_existing_instruction_schema(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_statsedge_consumer.economic_admission_accepted",
        lambda: True,
    )
    instruction = instruction_from_forward_handoff(_packet())
    order = consume_executable_statsedge(
        instruction, campaign_id="camp", account_id="acct", session_id="sess"
    )
    assert order.instruction_id == "statsedge_instruction_01"
    assert order.limit_price == Decimal("10")
    direct = instruction_identity(
        approved_test_order(
            limit_price=Decimal("10"),
            campaign_id="camp",
            account_id="acct",
            session_id="sess",
        )
    )
    assert instruction_identity(order) != direct


def test_public_cli_track_b_without_handoff_submits_zero(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("LANE3_STATSEDGE_HANDOFF_ROOT", str(tmp_path))
    monkeypatch.delenv("LANE2_STATSEDGE_HANDOFF_PATH", raising=False)
    _cli_env(monkeypatch, track="B")
    code, lines = classify_operational_sitting(now=_NOW)
    text = "\n".join(lines)
    assert code == 2
    assert "STATSEDGE_EXECUTABLE_HANDOFF_ABSENT" in text
    assert "SUBMIT_CALLS=0" in text
    assert "TEST_B_DISCOVERED_SYMBOLS=" in text


def test_public_cli_closed_admission_packet_submits_zero(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("LANE3_STATSEDGE_HANDOFF_ROOT", str(tmp_path))
    monkeypatch.delenv("LANE2_STATSEDGE_HANDOFF_PATH", raising=False)
    _cli_env(monkeypatch, track="B")
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_statsedge_consumer.economic_admission_accepted",
        lambda: False,
    )
    monkeypatch.setattr(
        "swingtrade.group4_email.signal_eligibility.drain_forward_handoffs",
        lambda: (_packet(),),
    )
    code, lines = classify_operational_sitting(now=_NOW)
    text = "\n".join(lines)
    assert code == 1
    assert "ECONOMIC_ADMISSION_DENIED" in text
    assert "SUBMIT_CALLS=0" in text
