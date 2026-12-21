"""Authenticated Test B handoff checks. Injected only; no broker or mailbox."""

from __future__ import annotations

from pathlib import Path

import pytest

from swingtrade.group4_email.signal_eligibility import FORWARD_HANDOFF_BANNER
from swingtrade.statsedge_authenticated_handoff import (
    ExecutionPolicy,
    HandoffRejected,
    SourceInstruction,
    materialize_verified_packet,
    publish_authenticated_handoff,
    refuse_grant_key_access,
    render_economic_packet,
    source_fingerprint,
    verify_envelope,
)
from swingtrade.statsedge_economic_admission import ADMISSION_DECISION, PAPER_HOST
from swingtrade.statsedge_instruction_grant import INSTRUCTION_DECISION
from tests.unit.test_statsedge_economic_admission import BLOB, _admission

DIGEST = "b" * 64
NOW = 1_000
POLICY = ExecutionPolicy(
    quantity="1",
    order_type="LIMIT",
    time_in_force="DAY",
    host=PAPER_HOST,
)


def _source(**overrides: object) -> SourceInstruction:
    instruction_id = str(overrides.get("instruction_id", "statsedge_instruction_01"))
    digest = str(overrides.get("content_digest", DIGEST))
    instrument = str(overrides.get("instrument", "AAPL"))
    side = str(overrides.get("side", "BUY"))
    entry = str(overrides.get("entry", "10"))
    fingerprint = source_fingerprint(instruction_id, digest, instrument, side, entry)
    payload: dict[str, object] = {
        "instruction_id": instruction_id,
        "content_digest": digest,
        "source_fingerprint": fingerprint,
        "instrument": instrument,
        "side": side,
        "entry": entry,
        "authenticated": True,
        "incomplete": False,
        "historical": False,
        "current": True,
        "amended": False,
        "replay": "NEW",
        "received_at": 900,
        "signal_at": 800,
    }
    payload.update(overrides)
    if "source_fingerprint" not in overrides:
        payload["source_fingerprint"] = source_fingerprint(
            str(payload["instruction_id"]),
            str(payload["content_digest"]),
            str(payload["instrument"]),
            str(payload["side"]),
            str(payload["entry"]),
        )
    return SourceInstruction(**payload)  # type: ignore[arg-type]


def _grant(**overrides: object) -> dict[str, object]:
    source = _source()
    document: dict[str, object] = {
        "campaign_id": "paper-validation",
        "content_digest": source.content_digest,
        "decision": INSTRUCTION_DECISION,
        "direction": source.side,
        "economic_policy": ADMISSION_DECISION,
        "entry": source.entry,
        "expires_at": 2_000,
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
    document.update(overrides)
    return document


def _publish(tmp_path: Path, source: SourceInstruction | None = None, **kwargs: object) -> str:
    active = _source() if source is None else source
    grant = kwargs.pop("instruction_grant", _grant())
    admission = kwargs.pop("admission", _admission())
    return publish_authenticated_handoff(
        source=active,
        policy=kwargs.pop("policy", POLICY),
        admission=admission,  # type: ignore[arg-type]
        instruction_grant=grant,  # type: ignore[arg-type]
        key=kwargs.pop("key", b"k" * 32),  # type: ignore[arg-type]
        now=kwargs.pop("now", NOW),  # type: ignore[arg-type]
        ledger_path=tmp_path / "ledger.json",
        envelope_path=tmp_path / "envelope.json",
        source_blob=kwargs.pop("source_blob", BLOB),  # type: ignore[arg-type]
        recorded_blob=kwargs.pop("recorded_blob", BLOB),  # type: ignore[arg-type]
        ancestor=kwargs.pop("ancestor", True),  # type: ignore[arg-type]
    )


def _pr169_fields(packet: str) -> dict[str, str]:
    if FORWARD_HANDOFF_BANNER not in packet:
        raise AssertionError("missing banner")
    fields: dict[str, str] = {}
    for raw in packet.splitlines():
        line = raw.strip()
        if line == "" or line == FORWARD_HANDOFF_BANNER or "=" not in line:
            continue
        key, value = line.split("=", 1)
        fields[key] = value
    required = (
        "authenticated",
        "incomplete",
        "historical",
        "current",
        "amended",
        "instrument",
        "side",
        "entry",
        "quantity",
        "order_type",
        "time_in_force",
        "candidate_id",
        "content_digest",
        "replay",
        "economic_admission",
        "broker_submission",
        "executable",
        "order_intent",
    )
    for name in required:
        assert name in fields
        assert fields[name] != ""
    return fields


def test_synthetic_complete_instruction_publishes_pr169_packet(tmp_path: Path) -> None:
    envelope = _publish(tmp_path)
    document = verify_envelope(envelope, b"k" * 32, now=NOW)
    packet = str(document["packet"])
    fields = _pr169_fields(packet)
    assert fields["authenticated"] == "True"
    assert fields["quantity"] == "1"
    assert fields["order_type"] == "LIMIT"
    assert fields["time_in_force"] == "DAY"
    assert fields["economic_admission"] == "True"
    assert fields["broker_submission"] == "True"
    assert fields["executable"] == "True"
    assert fields["order_intent"] == "NONE"
    assert "execution_policy_source=OPERATOR_SUPPLIED" in packet
    materialized = materialize_verified_packet(
        envelope, b"k" * 32, tmp_path / "forward-test-b-handoff.txt", now=NOW
    )
    assert FORWARD_HANDOFF_BANNER in materialized
    assert (tmp_path / "forward-test-b-handoff.txt").read_text(encoding="utf-8") == materialized


def test_duplicate_publication_does_not_create_another_attempt(tmp_path: Path) -> None:
    _publish(tmp_path)
    with pytest.raises(HandoffRejected) as caught:
        _publish(tmp_path)
    assert caught.value.code == "HANDOFF_DUPLICATE"


def test_restart_replays_the_same_envelope_without_a_second_seal(tmp_path: Path) -> None:
    first = _publish(tmp_path)
    again = verify_envelope(first, b"k" * 32, now=NOW)
    assert again["replay_id"] == verify_envelope(first, b"k" * 32, now=NOW)["replay_id"]
    with pytest.raises(HandoffRejected) as caught:
        _publish(tmp_path)
    assert caught.value.code == "HANDOFF_DUPLICATE"


def test_test_a_identity_cannot_be_reused(tmp_path: Path) -> None:
    with pytest.raises(HandoffRejected) as caught:
        _publish(tmp_path, source=_source(instruction_id="direct_aapl_test_a"))
    assert caught.value.code == "TEST_A_IDENTITY_REJECTED"


def test_tampered_envelope_is_rejected(tmp_path: Path) -> None:
    envelope = _publish(tmp_path)
    tampered = envelope.replace("statsedge_instruction_01", "forged_instruction_01", 1)
    with pytest.raises(HandoffRejected) as caught:
        verify_envelope(tampered, b"k" * 32, now=NOW)
    assert caught.value.code == "HANDOFF_TAMPERED"


def test_forged_and_revoked_admission_cannot_publish(tmp_path: Path) -> None:
    with pytest.raises(HandoffRejected) as caught:
        _publish(tmp_path, admission=_admission(decision="OPERATOR_ACCEPTED"))
    assert caught.value.code == "ECONOMIC_ADMISSION_DENIED"
    with pytest.raises(HandoffRejected) as revoked:
        _publish(tmp_path, admission=_admission(revoked=True))
    assert revoked.value.code == "ECONOMIC_ADMISSION_DENIED"


def test_wrong_commit_blob_cannot_publish(tmp_path: Path) -> None:
    with pytest.raises(HandoffRejected) as caught:
        _publish(tmp_path, recorded_blob="d" * 40)
    assert caught.value.code == "ECONOMIC_ADMISSION_DENIED"


def test_live_host_cannot_publish(tmp_path: Path) -> None:
    live = ExecutionPolicy(
        quantity="1",
        order_type="LIMIT",
        time_in_force="DAY",
        host="api.alpaca.markets",
    )
    with pytest.raises(HandoffRejected) as caught:
        _publish(tmp_path, policy=live)
    assert caught.value.code == "LIVE_REJECTED"


def test_missing_and_unauthenticated_sources_fail(tmp_path: Path) -> None:
    with pytest.raises(HandoffRejected) as unauth:
        _publish(tmp_path, source=_source(authenticated=False))
    assert unauth.value.code == "INSTRUCTION_UNAUTHENTICATED"
    with pytest.raises(HandoffRejected) as incomplete:
        _publish(tmp_path, source=_source(incomplete=True, entry="NONE"))
    assert incomplete.value.code == "INSTRUCTION_INCOMPLETE"


def test_preview_expired_amended_and_duplicate_events_fail(tmp_path: Path) -> None:
    with pytest.raises(HandoffRejected) as historical:
        _publish(tmp_path, source=_source(historical=True, current=False))
    assert historical.value.code == "INSTRUCTION_NOT_CURRENT"
    with pytest.raises(HandoffRejected) as amended:
        _publish(tmp_path, source=_source(amended=True))
    assert amended.value.code == "AMENDMENT_RELATION_UNRESOLVED"
    with pytest.raises(HandoffRejected) as replay:
        _publish(tmp_path, source=_source(replay="DUPLICATE"))
    assert replay.value.code == "ECONOMIC_REPLAY"
    with pytest.raises(HandoffRejected) as expired:
        _publish(tmp_path, now=3_000)
    assert expired.value.code in {
        "INSTRUCTION_GRANT_DENIED",
        "INSTRUCTION_EXPIRED",
        "ECONOMIC_ADMISSION_DENIED",
    }


def test_unauthorized_instrument_and_missing_grant_fail(tmp_path: Path) -> None:
    with pytest.raises(HandoffRejected) as campaign:
        _publish(tmp_path, source=_source(instrument="MRNA"))
    assert campaign.value.code == "CAMPAIGN_EXTENSION_REQUIRED"
    with pytest.raises(HandoffRejected) as grant:
        _publish(tmp_path, instruction_grant=_grant(instruction_id="other"))
    assert grant.value.code == "INSTRUCTION_GRANT_DENIED"


def test_closed_admission_cannot_mark_executable() -> None:
    packet = render_economic_packet(
        _source(),
        POLICY,
        economic_admission=False,
        broker_submission=False,
    )
    fields = _pr169_fields(packet)
    assert fields["economic_admission"] == "False"
    assert fields["executable"] == "False"
    assert fields["quantity"] == "1"


def test_grant_key_paths_are_refused(tmp_path: Path) -> None:
    with pytest.raises(HandoffRejected) as caught:
        refuse_grant_key_access(tmp_path / "grant-key.bin")
    assert caught.value.code == "GRANT_KEY_ACCESS_DENIED"
    with pytest.raises(HandoffRejected) as standing:
        refuse_grant_key_access(tmp_path / "standing-grant.json")
    assert standing.value.code == "GRANT_KEY_ACCESS_DENIED"


def test_operator_fields_are_not_labeled_as_source_content() -> None:
    packet = render_economic_packet(
        _source(),
        POLICY,
        economic_admission=True,
        broker_submission=True,
    )
    assert "execution_policy_source=OPERATOR_SUPPLIED" in packet
    assert "quantity=1" in packet
    assert "order_intent=NONE" in packet


def test_pr169_required_keys_match_consumer_contract() -> None:
    packet = render_economic_packet(
        _source(),
        POLICY,
        economic_admission=True,
        broker_submission=True,
    )
    fields = _pr169_fields(packet)
    assert fields["candidate_id"] == "statsedge_instruction_01"
    assert fields["content_digest"] == DIGEST
    assert fields["instrument"] == "AAPL"
    assert fields["side"] == "BUY"
    assert fields["entry"] == "10"
