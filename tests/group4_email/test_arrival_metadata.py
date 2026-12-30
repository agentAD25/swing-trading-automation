"""Offline StatsEdge arrival metadata. No provider call is made."""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from swingtrade.group4_email.arrival_metadata import (
    ARRIVAL_GMAIL_INTERNAL,
    ARRIVAL_UNOBSERVED,
    GAP_FILE,
    PRESENCE_ABSENT,
    PRESENCE_PRESENT,
    PRESENCE_UNOBSERVED,
    SCHEMA_VERSION,
    SEAL_FILE,
    STATUS_GAPPED,
    STORE_FILE,
    SUBJECT_EVENING_NOTE,
    SUBJECT_INTRADAY_ALERT,
    SUBJECT_OTHER,
    SUBJECT_UNKNOWN,
    ArrivalMetadataRejected,
    ArrivalMetadataStore,
    classify_subject_class,
    parse_gmail_internal_arrival,
)
from swingtrade.group4_email.gmail_readonly_pilot import (
    READONLY_SCOPE,
    AcquiredMessage,
    PersistentCheckpoint,
    PilotRejected,
    _eastern,
    _remember_completed,
    execute_trusted_runtime,
)
from swingtrade.group4_email.research_delivery import (
    STORE_FILE as RESEARCH_STORE_FILE,
)
from swingtrade.group4_email.research_delivery import (
    ResearchCandidateStore,
    ResearchDeliveryRejected,
)
from swingtrade.group4_email.signal_eligibility import (
    arm_forward_intake_poll,
    disarm_forward_intake_poll,
    drain_forward_handoffs,
)
from tests.group4_email.test_gmail_readonly_pilot import (
    FIXED,
    Scripted,
    _json,
    _labels,
    _listed,
    _Port,
    _prepare,
    _profile,
    _rfc822,
    _seal,
)
from tests.group4_email.test_research_delivery import _exact_buy_raw


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _store(root: Path, now: int = FIXED) -> ArrivalMetadataStore:
    clock = {"value": now}

    def current() -> int:
        return clock["value"]

    store = ArrivalMetadataStore(root, b"k" * 32, now=current)
    store.clock = clock  # type: ignore[attr-defined]
    return store


def _message(
    *,
    digest: str,
    subject: str = "Evening Note: MRNA buy limit for Monday",
    received: str = "2026-12-11 21:07:11 EST",
    category: str = "CONDITIONAL_ENTRY",
    completeness: str = "INCOMPLETE",
    entry: str = "$230.17",
    stop: str = "",
    target: str = "",
    duplicate: bool = False,
    provider_id: str = "provider-arrival-1",
) -> SimpleNamespace:
    return SimpleNamespace(
        duplicate=duplicate,
        content_digest=digest,
        received_at=received,
        subject=subject,
        signal_category=category,
        signal_relevant=True,
        completeness=completeness,
        evidence_basis="FULL_VISIBLE_TEXT",
        rfc_recognized=True,
        source_authentication="AUTH_UNKNOWN",
        extracted_symbol="MRNA",
        extracted_direction="LONG",
        entry_text=entry,
        stop_text=stop,
        target_text=target,
        missing_fields=("stop_or_invalidation",),
        trade_horizon="FUTURE",
        content_role="RECOMMENDATION",
        omit_reason="",
        timing_resolution="WEEKDAY_NAMED",
        ambiguity="",
        mentioned_symbols=("MRNA",),
        validated_instrument="MRNA",
        instrument_confidence="EXPLICIT_TICKER",
        article_access="PAYWALL_OR_PREVIEW",
        auth_trust_limitation="TRUSTED_RECEIVER_UNAVAILABLE",
        provider_message_id=provider_id,
    )


def test_evening_note_class_and_presence_flags(tmp_path: Path) -> None:
    store = _store(tmp_path)
    assert classify_subject_class("Evening Note: MRNA buy limit for Monday") == (
        SUBJECT_EVENING_NOTE
    )
    assert store.record(_message(digest=_digest("evening"))) == "RECORDED"
    row = store.records()[0]
    assert row["subject_class"] == SUBJECT_EVENING_NOTE
    assert row["entry"] == PRESENCE_PRESENT
    assert row["stop"] == PRESENCE_ABSENT
    assert row["target"] == PRESENCE_ABSENT
    assert row["amendment"] == "NOT_AMENDED"
    assert row["arrival_source"] == ARRIVAL_GMAIL_INTERNAL
    assert row["arrival_weekday"] == "FRIDAY"
    assert row["parser_version"] == SCHEMA_VERSION
    assert row["economic_dispatch"] is False
    assert row["order_intent"] == "NONE"
    raw = (tmp_path / STORE_FILE).read_text(encoding="utf-8")
    assert "Evening Note" not in raw
    assert "$230.17" not in raw
    assert "content_digest" not in raw
    assert "provider-arrival-1" not in raw
    assert "MRNA" not in raw


def test_unknown_and_other_subject_classes() -> None:
    assert classify_subject_class("") == SUBJECT_UNKNOWN
    assert classify_subject_class("   ") == SUBJECT_UNKNOWN
    assert classify_subject_class("Intraday Alert: TAP") == SUBJECT_INTRADAY_ALERT
    assert classify_subject_class("Santa Claus Rally commentary") == SUBJECT_OTHER


def test_missing_arrival_timestamp_is_unobserved(tmp_path: Path) -> None:
    store = _store(tmp_path)
    unix, eastern, weekday, source = parse_gmail_internal_arrival("")
    assert unix is None
    assert eastern == ""
    assert weekday == "UNOBSERVED"
    assert source == ARRIVAL_UNOBSERVED
    assert parse_gmail_internal_arrival("Thu, 11 Dec 2026 23:42:11 +0000")[3] == (
        ARRIVAL_UNOBSERVED
    )
    store.record(
        _message(digest=_digest("header-date"), received="Thu, 11 Dec 2026 23:42:11 +0000")
    )
    row = store.records()[0]
    assert row["internal_arrival_unix"] is None
    assert row["arrival_eastern"] == ""
    assert row["arrival_weekday"] == "UNOBSERVED"
    assert row["arrival_source"] == ARRIVAL_UNOBSERVED
    raw = (tmp_path / STORE_FILE).read_text(encoding="utf-8")
    assert "Thu, 11 Dec 2026" not in raw


def test_dst_spring_and_fall_round_trip() -> None:
    eastern = ZoneInfo("America/New_York")
    spring = datetime(2026, 3, 8, 3, 30, tzinfo=eastern)
    fall = datetime(2026, 11, 1, 3, 0, tzinfo=eastern)
    assert spring.tzname() == "EDT"
    assert fall.tzname() == "EST"
    spring_ms = int(spring.timestamp()) * 1000
    fall_ms = int(fall.timestamp()) * 1000
    spring_stamp = _eastern(spring_ms)
    fall_stamp = _eastern(fall_ms)
    unix, rendered, weekday, source = parse_gmail_internal_arrival(spring_stamp)
    assert source == ARRIVAL_GMAIL_INTERNAL
    assert rendered == spring_stamp
    assert unix == spring_ms // 1000
    assert weekday == "SUNDAY"
    unix, rendered, weekday, source = parse_gmail_internal_arrival(fall_stamp)
    assert source == ARRIVAL_GMAIL_INTERNAL
    assert rendered == fall_stamp
    assert unix == fall_ms // 1000
    assert weekday == "SUNDAY"


def test_duplicate_and_replay_are_idempotent(tmp_path: Path) -> None:
    store = _store(tmp_path)
    first = _message(digest=_digest("same"), provider_id="one")
    second = _message(digest=_digest("same"), provider_id="two")
    assert store.record(first) == "RECORDED"
    assert store.record(second) == "RECORDED"
    assert len(store.records()) == 1
    assert store.record(_message(digest=_digest("same"), duplicate=True)) == "SKIPPED"
    assert len(store.records()) == 1


def test_restart_recovers_tmp_then_replays(tmp_path: Path) -> None:
    store = _store(tmp_path)
    digest = _digest("restart")
    assert store.record(_message(digest=digest)) == "RECORDED"
    payload = (tmp_path / STORE_FILE).read_text(encoding="utf-8")
    (tmp_path / STORE_FILE).unlink()
    (tmp_path / f"{STORE_FILE}.tmp").write_text(payload, encoding="utf-8")
    restarted = _store(tmp_path)
    assert restarted.record(_message(digest=digest)) == "RECORDED"
    assert len(restarted.records()) == 1
    assert not (tmp_path / f"{STORE_FILE}.tmp").is_file()


def test_malformed_and_tampered_records_fail_closed(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.record(_message(digest=_digest("tamper")))
    path = tmp_path / STORE_FILE
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["mac"] = "ab" * 32
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ArrivalMetadataRejected) as rejected:
        store.records()
    assert rejected.value.code == "ARRIVAL_STORE_TAMPERED"
    payload["document"]["records"][0]["subject"] = "Evening Note: leaked"
    path.write_text(
        json.dumps({"document": payload["document"], "mac": "cd" * 32}),
        encoding="utf-8",
    )
    with pytest.raises(ArrivalMetadataRejected):
        _store(tmp_path).records()


def test_privacy_rejection_blocks_subject_and_digest(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.record(_message(digest=_digest("private")))
    path = tmp_path / STORE_FILE
    parsed = json.loads(path.read_text(encoding="utf-8"))
    parsed["document"]["records"][0]["subject"] = "Evening Note: MRNA"
    path.write_text(json.dumps(parsed, separators=(",", ":")), encoding="utf-8")
    with pytest.raises(ArrivalMetadataRejected) as rejected:
        store.records()
    assert rejected.value.code == "ARRIVAL_STORE_TAMPERED"


def test_atomic_replace_failure_is_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store(tmp_path)

    def boom(*_args: object, **_kwargs: object) -> None:
        raise OSError("injected")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(ArrivalMetadataRejected) as rejected:
        store.record(_message(digest=_digest("write-fail")))
    assert rejected.value.code == "ARRIVAL_METADATA_FAILED"
    assert not (tmp_path / STORE_FILE).is_file()


def test_capacity_exhaustion_is_telemetry_gap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "swingtrade.group4_email.arrival_metadata.MAX_ACTIVE_RECORDS", 1
    )
    store = _store(tmp_path)
    assert store.record(_message(digest=_digest("first"))) == "RECORDED"
    assert store.observe(_message(digest=_digest("second"))) == STATUS_GAPPED
    assert len(store.records()) == 1
    gap = store.gaps()[-1]
    assert gap["code"] == "ARRIVAL_STORE_CAPACITY_EXHAUSTED"
    assert gap["gap_kind"] == "TELEMETRY_GAP"
    assert gap["economic_dispatch"] is False
    assert gap["order_intent"] == "NONE"
    dumped = json.dumps(gap)
    assert "Evening Note" not in dumped
    assert "@" not in dumped


def test_observe_tamper_leaves_files_and_records_gap(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.record(_message(digest=_digest("keep")))
    path = tmp_path / STORE_FILE
    original = path.read_text(encoding="utf-8")
    payload = json.loads(original)
    payload["mac"] = "ab" * 32
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ArrivalMetadataRejected) as rejected:
        store.records()
    assert rejected.value.code == "ARRIVAL_STORE_TAMPERED"
    assert store.observe(_message(digest=_digest("after-tamper"))) == STATUS_GAPPED
    assert path.read_text(encoding="utf-8") == json.dumps(payload)
    assert (tmp_path / SEAL_FILE).is_file()
    codes = [item["code"] for item in store.gaps()]
    assert "ARRIVAL_STORE_TAMPERED" in codes
    gap_text = json.dumps(list(store.gaps()))
    assert "Evening Note" not in gap_text
    assert "content_digest" not in gap_text


def test_disk_error_does_not_suppress_checkpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = ResearchCandidateStore(tmp_path, b"k" * 32, now=lambda: FIXED)
    acquired = AcquiredMessage(
        provider_message_id="failmeta0001",
        disposition="QUARANTINE",
        reasons=("NON_FIXTURE_MESSAGE_ID",),
        instruction_ids=(),
        content_digest=_digest("fail-meta"),
        provider_message_ref=None,
        source_timestamp=None,
        duplicate=False,
        subject="Evening Note: MRNA",
        completeness="INCOMPLETE",
        signal_category="MARKET_COMMENTARY",
        mentioned_symbols=(),
        instrument_confidence="NONE",
        article_access="EMAIL_BODY_ONLY",
        extracted_symbol="",
        entry_text="",
        received_at="2026-12-11 21:07:11 EST",
        signal_relevant=False,
    )
    real_replace = os.replace

    def boom(src: object, dst: object) -> None:
        if "arrival-metadata" in str(dst):
            raise OSError("injected-acl")
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", boom)
    skip: set[str] = set()
    events: list[str] = []

    def research(message: AcquiredMessage) -> None:
        events.append("research")
        assert store.deliver(message) == "SKIPPED"

    def completed(_provider_id: str) -> None:
        events.append("checkpoint")

    _remember_completed(acquired, completed, skip, on_research=research)
    assert events == ["research", "checkpoint"]
    assert "failmeta0001" in skip
    assert store._arrival.gaps()[-1]["code"] == "ARRIVAL_METADATA_FAILED"
    assert not (tmp_path / STORE_FILE).is_file() or "mac" in (
        tmp_path / STORE_FILE
    ).read_text(encoding="utf-8")


def test_research_failure_still_blocks_checkpoint(tmp_path: Path) -> None:
    acquired = AcquiredMessage(
        provider_message_id="researchfail0001",
        disposition="QUARANTINE",
        reasons=("NON_FIXTURE_MESSAGE_ID",),
        instruction_ids=(),
        content_digest=_digest("research-fail"),
        provider_message_ref=None,
        source_timestamp=None,
        duplicate=False,
        subject="Evening Note: MRNA",
        completeness="INCOMPLETE",
        signal_category="NEW_ENTRY_CANDIDATE",
        mentioned_symbols=("MRNA",),
        instrument_confidence="EXPLICIT_TICKER",
        article_access="PAYWALL_OR_PREVIEW",
        extracted_symbol="MRNA",
        entry_text="$230.17",
        received_at="2026-12-11 21:07:11 EST",
    )
    skip: set[str] = set()
    events: list[str] = []

    def research(_message: AcquiredMessage) -> None:
        events.append("research")
        raise PilotRejected("RESEARCH_DELIVERY_FAILED")

    def completed(_provider_id: str) -> None:
        events.append("checkpoint")

    with pytest.raises(PilotRejected) as rejected:
        _remember_completed(acquired, completed, skip, on_research=research)
    assert rejected.value.code == "RESEARCH_DELIVERY_FAILED"
    assert events == ["research"]
    assert skip == set()


def test_research_delivery_records_arrival_without_subject(
    tmp_path: Path,
) -> None:
    clock = {"value": FIXED}

    store = ResearchCandidateStore(
        tmp_path, b"k" * 32, now=lambda: clock["value"]
    )
    commentary = _message(
        digest=_digest("research-hook"),
        category="MARKET_COMMENTARY",
        completeness="INCOMPLETE",
        entry="",
        stop="",
        target="",
    )
    commentary.mentioned_symbols = ()
    commentary.instrument_confidence = "NONE"
    commentary.article_access = "EMAIL_BODY_ONLY"
    commentary.signal_relevant = False
    assert store.deliver(commentary) == "SKIPPED"
    assert not (tmp_path / RESEARCH_STORE_FILE).is_file()
    rows = json.loads((tmp_path / STORE_FILE).read_text(encoding="utf-8"))
    assert rows["document"]["records"][0]["subject_class"] == SUBJECT_EVENING_NOTE
    assert "Evening Note" not in json.dumps(rows)


def test_unobserved_body_fields_are_not_absences(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.record(
        _message(
            digest=_digest("nobody"),
            completeness="BODY_UNAVAILABLE",
            entry="",
            stop="",
            target="",
            category="",
        )
    )
    row = store.records()[0]
    assert row["entry"] == PRESENCE_UNOBSERVED
    assert row["stop"] == PRESENCE_UNOBSERVED
    assert row["target"] == PRESENCE_UNOBSERVED
    assert row["amendment"] == "UNOBSERVED"
    assert row["trade_idea_class"] == "UNOBSERVED"


def _evening_raw() -> bytes:
    message = EmailMessage()
    message["Message-ID"] = "<mrna@signals.example>"
    message["From"] = "signals@example.invalid"
    message["Subject"] = "Evening Note: MRNA buy limit for Monday"
    message["Date"] = "Fri, 11 Dec 2026 02:07:11 +0000"
    message.set_content("MRNA buy limit $230.17. Stop not stated.")
    return message.as_bytes()


def _rfc822_internal(provider_id: str, raw: bytes, internal_ms: int) -> tuple[int, bytes]:
    encoded = json.loads(_rfc822(provider_id, raw)[1].decode())
    encoded["internalDate"] = str(internal_ms)
    return _json(encoded)


def test_injected_runtime_uses_existing_gets_only(tmp_path: Path) -> None:
    paths = _prepare(tmp_path / "no-extra-get")
    _seal(paths)
    internal_ms = (
        int(
            datetime(2026, 12, 11, 21, 7, 11, tzinfo=ZoneInfo("America/New_York")).timestamp()
        )
        * 1000
    )
    transport = Scripted(
        [
            _json({"access_token": "synthetic-access", "scope": READONLY_SCOPE}),
            _profile(),
            _labels(),
            _listed("mnamsg0001"),
            _rfc822_internal("mnamsg0001", _evening_raw(), internal_ms),
        ]
    )
    result = execute_trusted_runtime(
        paths,
        now=FIXED,
        transport=transport,
        custody_factory=lambda: _Port(),
    )
    assert result.read_gets == 4
    assert result.economic_dispatch is False
    assert transport.responses == []
    assert len(transport.calls) == 5
    assert "mnamsg0001" in PersistentCheckpoint(paths.budget_dir, b"k" * 32).load()
    payload = json.loads((paths.budget_dir / STORE_FILE).read_text(encoding="utf-8"))
    row = payload["document"]["records"][0]
    assert row["subject_class"] == SUBJECT_EVENING_NOTE
    assert row["arrival_source"] == ARRIVAL_GMAIL_INTERNAL
    assert row["internal_arrival_unix"] == internal_ms // 1000
    dumped = json.dumps(payload)
    assert "Evening Note" not in dumped
    assert "mnamsg0001" not in dumped
    assert (paths.budget_dir / SEAL_FILE).is_file()


def test_tampered_store_does_not_block_runtime_checkpoint_or_extra_get(
    tmp_path: Path,
) -> None:
    paths = _prepare(tmp_path / "tamper-poll")
    _seal(paths)
    bogus = {"document": {"records": [], "purged_expired": 0, "version": 1}, "mac": "ab" * 32}
    (paths.budget_dir / STORE_FILE).write_text(json.dumps(bogus), encoding="utf-8")
    (paths.budget_dir / SEAL_FILE).write_text("seal", encoding="utf-8")
    internal_ms = (
        int(
            datetime(2026, 12, 11, 21, 7, 11, tzinfo=ZoneInfo("America/New_York")).timestamp()
        )
        * 1000
    )
    transport = Scripted(
        [
            _json({"access_token": "synthetic-access", "scope": READONLY_SCOPE}),
            _profile(),
            _labels(),
            _listed("mnamsg0002"),
            _rfc822_internal("mnamsg0002", _evening_raw(), internal_ms),
        ]
    )
    result = execute_trusted_runtime(
        paths,
        now=FIXED,
        transport=transport,
        custody_factory=lambda: _Port(),
    )
    assert result.read_gets == 4
    assert result.economic_dispatch is False
    assert "mnamsg0002" in PersistentCheckpoint(paths.budget_dir, b"k" * 32).load()
    assert json.loads((paths.budget_dir / STORE_FILE).read_text(encoding="utf-8")) == bogus
    arrival = ArrivalMetadataStore(
        paths.budget_dir, b"k" * 32, now=lambda: FIXED, protect=lambda _path: None
    )
    assert any(item["code"] == "ARRIVAL_STORE_TAMPERED" for item in arrival.gaps())
    gap_dump = json.dumps(list(arrival.gaps()))
    assert "Evening Note" not in gap_dump
    assert "mnamsg0002" not in gap_dump
    assert "@" not in gap_dump


def test_arrival_gap_does_not_suppress_handoff_packet(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = _prepare(tmp_path / "handoff-gap")
    _seal(paths)
    monkeypatch.setattr(
        "swingtrade.group4_email.signal_eligibility.production_forward_intake_enabled",
        lambda: True,
    )

    def boom(self: ArrivalMetadataStore, message: object) -> str:
        raise ArrivalMetadataRejected("ARRIVAL_METADATA_FAILED")

    monkeypatch.setattr(ArrivalMetadataStore, "record", boom)
    arm_forward_intake_poll()
    try:
        result = execute_trusted_runtime(
            paths,
            now=FIXED,
            transport=Scripted(
                [
                    _json({"access_token": "synthetic-access", "scope": READONLY_SCOPE}),
                    _profile(),
                    _labels(),
                    _listed("rbrkmsg0001"),
                    _rfc822("rbrkmsg0001", _exact_buy_raw()),
                ]
            ),
            custody_factory=lambda: _Port(),
        )
    finally:
        disarm_forward_intake_poll()
        drain_forward_handoffs()
    assert "rbrkmsg0001" in PersistentCheckpoint(paths.budget_dir, b"k" * 32).load()
    assert result.economic_dispatch is False
    assert result.forward_handoff != ""
    assert "executable=False" in result.forward_handoff
    assert "order_intent=NONE" in result.forward_handoff


def test_lane2_handoff_survives_arrival_gap(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from swingtrade.alpaca_paper_lifecycle import consume_executable_statsedge
    from swingtrade.alpaca_paper_statsedge_consumer import load_statsedge_for_public_cli
    from swingtrade.statsedge_authenticated_handoff import (
        clear_publish_context,
        install_publish_context,
    )
    from tests.group4_email.test_signal_eligibility import _enable_poll
    from tests.unit.test_statsedge_poll_handoff_e2e import (
        DurableTestReceipt,
        InjectedPaperTransport,
        _consume,
        _context,
        _deliver,
        _grant_for,
        _message,
        _source_of,
    )

    def boom(self: ArrivalMetadataStore, message: object) -> str:
        raise ArrivalMetadataRejected("ARRIVAL_STORE_CAPACITY_EXHAUSTED")

    monkeypatch.setattr(ArrivalMetadataStore, "record", boom)
    message = _message()
    source = _source_of(message)
    grant = _grant_for(source)
    install_publish_context(_context(tmp_path, grant))
    try:
        _enable_poll(monkeypatch)
        assert _deliver(tmp_path, message) in {"DELIVERED", "SKIPPED"}
        plaintext = tmp_path / "forward-test-b-handoff.txt"
        assert plaintext.is_file()
        transport = InjectedPaperTransport()
        receipts = DurableTestReceipt()
        order = _consume(monkeypatch, plaintext, transport)
        assert order.host == "paper-api.alpaca.markets"
        assert order.instruction_id == source.instruction_id
        assert receipts.admit(order.instruction_id, order.provenance_id) == "INSERTED"
        instruction = load_statsedge_for_public_cli()
        assert instruction is not None
        replay = consume_executable_statsedge(
            instruction,
            campaign_id="camp",
            account_id="acct",
            session_id="sess",
        )
        assert receipts.admit(replay.instruction_id, replay.provenance_id) == "REPLAY"
    finally:
        clear_publish_context()
        disarm_forward_intake_poll()
        drain_forward_handoffs()


def test_research_tamper_still_fail_closed(tmp_path: Path) -> None:
    store = ResearchCandidateStore(tmp_path, b"k" * 32, now=lambda: FIXED)
    assert store.deliver(
        _message(
            digest=_digest("research-keep"),
            category="NEW_ENTRY_CANDIDATE",
            completeness="INCOMPLETE",
        )
    ) == "DELIVERED"
    path = tmp_path / RESEARCH_STORE_FILE
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["mac"] = "ab" * 32
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ResearchDeliveryRejected) as rejected:
        store.deliver(
            _message(
                digest=_digest("research-next"),
                category="NEW_ENTRY_CANDIDATE",
                completeness="INCOMPLETE",
            )
        )
    assert rejected.value.code == "RESEARCH_STORE_TAMPERED"


def test_arrival_module_has_no_publisher_or_broker_import() -> None:
    source = Path("src/swingtrade/group4_email/arrival_metadata.py").read_text(
        encoding="utf-8"
    )
    assert "statsedge_authenticated_handoff" not in source
    assert "alpaca" not in source
    assert "gmail.googleapis.com" not in source
    assert "lane3a" not in source
    assert GAP_FILE == "arrival-metadata.gap.json"
