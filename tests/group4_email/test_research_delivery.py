"""Offline research-candidate delivery. No provider call is made."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
from email.message import EmailMessage
from pathlib import Path
from types import SimpleNamespace

import pytest

from swingtrade.gmail_local_connect import format_runtime_inspection
from swingtrade.group4_email.gmail_readonly_pilot import (
    READONLY_SCOPE,
    AcquiredMessage,
    PersistentCheckpoint,
    PilotRejected,
    _remember_completed,
    execute_trusted_runtime,
)
from swingtrade.group4_email.research_delivery import (
    INSPECT_BANNER,
    MAX_ACTIVE_RECORDS,
    RECORD_TYPE,
    RETENTION_SECONDS,
    SEAL_FILE,
    STORE_FILE,
    ResearchCandidateStore,
    ResearchDeliveryRejected,
    candidate_from_acquired,
    protect_user_file,
    research_should_persist,
)
from swingtrade.group4_email.signal_candidate import (
    operator_research_class,
    research_watchlist,
)
from swingtrade.group4_email.signal_eligibility import (
    FORWARD_HANDOFF_BANNER,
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


def _mime(text: str, message_id: str) -> bytes:
    message = EmailMessage()
    message["Message-ID"] = message_id
    message["From"] = "Desk <signals@example.invalid>"
    message["Subject"] = "fixture"
    message.set_content(text)
    return message.as_bytes()


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _message(
    *,
    digest: str,
    category: str,
    completeness: str,
    symbols: tuple[str, ...] = ("RBRK",),
    access: str = "EMAIL_BODY_ONLY",
    confidence: str = "EXPLICIT_TICKER",
    ambiguity: str = "",
    missing: tuple[str, ...] = ("entry_price_or_trigger",),
    received: str = "2026-12-12 09:00:00 EST",
    duplicate: bool = False,
    provider_id: str = "provider-research-1",
) -> SimpleNamespace:
    return SimpleNamespace(
        duplicate=duplicate,
        content_digest=digest,
        received_at=received,
        signal_category=category,
        signal_relevant=True,
        completeness=completeness,
        evidence_basis="FULL_VISIBLE_TEXT",
        rfc_recognized=True,
        source_authentication="AUTH_UNKNOWN",
        extracted_symbol=symbols[0] if len(symbols) == 1 else "",
        missing_fields=missing,
        trade_horizon="CURRENT",
        content_role="RECOMMENDATION",
        omit_reason="",
        timing_resolution="ABSENT",
        ambiguity=ambiguity,
        mentioned_symbols=symbols,
        validated_instrument=symbols[0] if len(symbols) == 1 else "",
        instrument_confidence=confidence,
        article_access=access,
        auth_trust_limitation="TRUSTED_RECEIVER_UNAVAILABLE",
        provider_message_id=provider_id,
    )


def _store(root: Path, now: int = FIXED) -> ResearchCandidateStore:
    clock = {"value": now}

    def current() -> int:
        return clock["value"]

    store = ResearchCandidateStore(
        root,
        b"k" * 32,
        now=current,
        protect=lambda _path: None,
    )
    store.clock = clock  # type: ignore[attr-defined]
    return store


def test_incomplete_candidate_is_persisted(tmp_path: Path) -> None:
    store = _store(tmp_path)
    message = _message(
        digest=_digest("incomplete"),
        category="NEW_ENTRY_CANDIDATE",
        completeness="INCOMPLETE",
    )
    assert store.deliver(message) == "DELIVERED"
    rendered = store.inspect()
    assert INSPECT_BANNER in rendered
    assert "research_watchlist=PARTIAL_SUPPORTED" in rendered
    assert "operator_research_class=INCOMPLETE_RECOMMENDATION" in rendered
    assert "mentioned_symbols=RBRK" in rendered
    assert "handoff=no" in rendered
    assert "order_intent=NONE" in rendered
    assert "economic_dispatch=False" in rendered
    raw = (tmp_path / STORE_FILE).read_text(encoding="utf-8")
    assert "provider-research-1" not in raw
    assert "@" not in raw
    assert "content_digest" not in raw
    assert "subject" not in raw.lower()
    assert "supporting_span" not in raw


def test_paywall_preview_is_represented(tmp_path: Path) -> None:
    store = _store(tmp_path)
    message = _message(
        digest=_digest("paywall"),
        category="SUBSCRIPTION_PREVIEW",
        completeness="INCOMPLETE",
        symbols=("RXST",),
        access="PAYWALL_OR_PREVIEW",
        confidence="CONTEXT_TICKER",
        missing=(),
    )
    assert store.deliver(message) == "DELIVERED"
    assert "research_watchlist=PAYWALL_PREVIEW" in store.inspect()
    assert "operator_research_class=PAYWALL_LIMITED_PREVIEW" in store.inspect()


def test_conflicting_prices_do_not_become_executable_entry(tmp_path: Path) -> None:
    store = _store(tmp_path)
    message = _message(
        digest=_digest("conflict"),
        category="UNSUPPORTED_OR_AMBIGUOUS",
        completeness="INCOMPLETE",
        ambiguity="CONFLICTING_ENTRY_PRICES",
        missing=("CONFLICTING_ENTRY_PRICES", "ambiguous_selection"),
    )
    assert store.deliver(message) == "DELIVERED"
    rendered = store.inspect()
    assert "research_watchlist=CONFLICTING_EVIDENCE" in rendered
    assert "handoff=no" in rendered
    raw = (tmp_path / STORE_FILE).read_text(encoding="utf-8")
    assert "12.00" not in raw
    assert "entry" not in raw


def test_historical_commentary_is_not_persisted(tmp_path: Path) -> None:
    store = _store(tmp_path)
    message = _message(
        digest=_digest("sold"),
        category="COMPLETED_HISTORICAL_TRADE",
        completeness="INCOMPLETE",
        symbols=("XYZ",),
        missing=(),
    )
    assert research_watchlist(candidate_from_acquired(message)) == "NONE"
    assert operator_research_class(candidate_from_acquired(message)) == "HISTORICAL_NON_ACTIONABLE"
    assert research_should_persist(candidate_from_acquired(message)) is False
    assert store.deliver(message) == "SKIPPED"
    assert not (tmp_path / STORE_FILE).is_file()


def test_unsafe_body_is_persisted_without_private_spans(tmp_path: Path) -> None:
    store = _store(tmp_path)
    message = _message(
        digest=_digest("unsafe"),
        category="NEW_ENTRY_CANDIDATE",
        completeness="UNSAFE_TO_EXTRACT",
        symbols=("RBRK",),
        missing=(),
    )
    assert research_watchlist(candidate_from_acquired(message)) == "UNSAFE_BODY"
    assert store.deliver(message) == "DELIVERED"
    rendered = store.inspect()
    assert "research_watchlist=UNSAFE_BODY" in rendered
    raw = (tmp_path / STORE_FILE).read_text(encoding="utf-8")
    assert "supporting_span" not in raw
    assert "unsafe body text" not in raw


def test_complete_human_review_is_preserved(tmp_path: Path) -> None:
    store = _store(tmp_path)
    message = _message(
        digest=_digest("complete"),
        category="NEW_ENTRY_CANDIDATE",
        completeness="COMPLETE_FOR_REVIEW",
        missing=(),
    )
    assert store.deliver(message) == "DELIVERED"
    rendered = store.inspect()
    assert "operator_research_class=COMPLETE_FOR_HUMAN_REVIEW" in rendered
    assert "research_watchlist=NONE" in rendered
    assert "handoff=yes" in rendered
    raw = (tmp_path / STORE_FILE).read_text(encoding="utf-8")
    assert "Buy $12.00" not in raw
    assert "stop" not in raw.lower()


def test_duplicate_identity_does_not_create_second_record(tmp_path: Path) -> None:
    store = _store(tmp_path)
    first = _message(
        digest=_digest("same"),
        category="NEW_ENTRY_CANDIDATE",
        completeness="INCOMPLETE",
    )
    second = _message(
        digest=_digest("same"),
        category="NEW_ENTRY_CANDIDATE",
        completeness="INCOMPLETE",
        provider_id="provider-research-2",
    )
    assert store.deliver(first) == "DELIVERED"
    assert store.deliver(second) == "DELIVERED"
    assert store.inspect().count("item=") == 1


def test_crash_after_delivery_before_checkpoint_is_idempotent(tmp_path: Path) -> None:
    events: list[str] = []
    digest = _digest("crash")
    acquired = AcquiredMessage(
        provider_message_id="crashid0001",
        disposition="QUARANTINE",
        reasons=("NON_FIXTURE_MESSAGE_ID",),
        instruction_ids=(),
        content_digest=digest,
        provider_message_ref=None,
        source_timestamp=None,
        duplicate=False,
        completeness="INCOMPLETE",
        signal_category="NEW_ENTRY_CANDIDATE",
        mentioned_symbols=("RBRK",),
        instrument_confidence="EXPLICIT_TICKER",
        article_access="EMAIL_BODY_ONLY",
        missing_fields=("entry_price_or_trigger",),
        evidence_basis="FULL_VISIBLE_TEXT",
        extracted_symbol="RBRK",
        received_at="2026-12-12 09:00:00 EST",
    )
    store = _store(tmp_path)
    skip: set[str] = set()

    def research(message: AcquiredMessage) -> None:
        events.append("research")
        store.deliver(message)

    def completed(_provider_id: str) -> None:
        events.append("checkpoint")
        raise PilotRejected("INJECTED_CHECKPOINT_FAIL")

    with pytest.raises(PilotRejected) as rejected:
        _remember_completed(acquired, completed, skip, on_research=research)
    assert rejected.value.code == "INJECTED_CHECKPOINT_FAIL"
    assert events == ["research", "checkpoint"]
    assert "crashid0001" in skip
    assert store.inspect().count("item=") == 1
    skip.clear()
    events.clear()
    _remember_completed(
        acquired,
        lambda _pid: events.append("checkpoint"),
        skip,
        on_research=research,
    )
    assert events == ["research", "checkpoint"]
    assert store.inspect().count("item=") == 1


def test_delivery_write_failure_prevents_checkpoint(tmp_path: Path) -> None:
    acquired = AcquiredMessage(
        provider_message_id="failwrite001",
        disposition="QUARANTINE",
        reasons=("NON_FIXTURE_MESSAGE_ID",),
        instruction_ids=(),
        content_digest=_digest("fail-write"),
        provider_message_ref=None,
        source_timestamp=None,
        duplicate=False,
        completeness="INCOMPLETE",
        signal_category="NEW_ENTRY_CANDIDATE",
        mentioned_symbols=("RBRK",),
        instrument_confidence="EXPLICIT_TICKER",
        article_access="EMAIL_BODY_ONLY",
        missing_fields=("entry_price_or_trigger",),
        extracted_symbol="RBRK",
        received_at="2026-12-12 09:00:00 EST",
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


def test_atomic_replace_failure_is_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store(tmp_path)

    def boom(*_args: object, **_kwargs: object) -> None:
        raise OSError("injected")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(ResearchDeliveryRejected) as rejected:
        store.deliver(
            _message(
                digest=_digest("write-fail"),
                category="NEW_ENTRY_CANDIDATE",
                completeness="INCOMPLETE",
            )
        )
    assert rejected.value.code in {"RESEARCH_DELIVERY_FAILED", "ARRIVAL_METADATA_FAILED"}
    assert not (tmp_path / STORE_FILE).is_file()


def test_hmac_tamper_fails_closed(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.deliver(
        _message(
            digest=_digest("tamper"),
            category="NEW_ENTRY_CANDIDATE",
            completeness="INCOMPLETE",
        )
    )
    path = tmp_path / STORE_FILE
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["mac"] = "ab" * 32
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ResearchDeliveryRejected) as rejected:
        store.inspect()
    assert rejected.value.code == "RESEARCH_STORE_TAMPERED"


def test_expiration_and_capacity_rules(tmp_path: Path) -> None:
    store = _store(tmp_path, now=FIXED)
    first = _message(
        digest=_digest("old"),
        category="NEW_ENTRY_CANDIDATE",
        completeness="INCOMPLETE",
    )
    assert store.deliver(first) == "DELIVERED"
    store.clock["value"] = FIXED + RETENTION_SECONDS + 1  # type: ignore[index]
    later = _message(
        digest=_digest("new"),
        category="NEW_ENTRY_CANDIDATE",
        completeness="INCOMPLETE",
        provider_id="provider-research-new",
    )
    assert store.deliver(later) == "DELIVERED"
    rendered = store.inspect()
    assert rendered.count("item=") == 1
    assert "expired_purged=1" in rendered
    filled = _store(tmp_path / "cap", now=FIXED)
    for index in range(MAX_ACTIVE_RECORDS):
        filled.deliver(
            _message(
                digest=_digest(f"cap-{index}"),
                category="NEW_ENTRY_CANDIDATE",
                completeness="INCOMPLETE",
                provider_id=f"cap{index:04d}",
            )
        )
    with pytest.raises(ResearchDeliveryRejected) as rejected:
        filled.deliver(
            _message(
                digest=_digest("overflow"),
                category="NEW_ENTRY_CANDIDATE",
                completeness="INCOMPLETE",
                provider_id="overflow0001",
            )
        )
    assert rejected.value.code == "RESEARCH_STORE_CAPACITY_EXHAUSTED"
    assert filled.inspect().count("item=") == MAX_ACTIVE_RECORDS


def test_acl_rejects_world_readable_listing(tmp_path: Path) -> None:
    path = tmp_path / STORE_FILE
    path.write_text("{}", encoding="utf-8")
    calls: list[list[str]] = []

    def invoke(argv: list[str]) -> int:
        calls.append(argv)
        return 0

    protect_user_file(path, invoke=invoke, account=lambda: "S-1-5-21-1-2-3-1001")
    assert any("/inheritance:r" in argv for argv in calls)
    assert any(any(part.startswith("*S-1-5-21-") for part in argv) for argv in calls)

    def denied(_argv: list[str]) -> int:
        return 1

    with pytest.raises(ResearchDeliveryRejected) as rejected:
        protect_user_file(path, invoke=denied, account=lambda: "S-1-5-21-1-2-3-1001")
    assert rejected.value.code == "RESEARCH_ACL_REJECTED"


def test_windows_acl_denies_everyone(tmp_path: Path) -> None:
    if __import__("sys").platform != "win32":
        pytest.skip("Windows ACL")
    store = ResearchCandidateStore(
        tmp_path,
        b"k" * 32,
        now=lambda: FIXED,
        protect=protect_user_file,
    )
    store.deliver(
        _message(digest=_digest("acl"), category="NEW_ENTRY_CANDIDATE", completeness="INCOMPLETE")
    )
    import subprocess

    listing = subprocess.run(
        ["icacls", str(tmp_path / STORE_FILE)],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.lower()
    assert "everyone" not in listing
    assert "authenticated users" not in listing


def test_runtime_delivers_before_checkpoint_and_does_not_reread(
    tmp_path: Path,
) -> None:
    raw = (
        b"Message-ID: <rbrk@signals.example>\r\n"
        b"From: signals@example.invalid\r\n"
        b"Subject: Rubrik exact buy\r\n"
        b"Date: Sat, 12 Dec 2026 14:00:00 +0000\r\n"
        b"\r\n"
        b"Here's my exact buy in $RBRK. I like the product cycle.\r\n"
    )
    paths = _prepare(tmp_path / "runtime")
    _seal(paths)
    first = execute_trusted_runtime(
        paths,
        now=FIXED,
        transport=Scripted(
            [
                _json({"access_token": "synthetic-access", "scope": READONLY_SCOPE}),
                _profile(),
                _labels(),
                _listed("rbrkmsg0001"),
                _rfc822("rbrkmsg0001", raw),
            ]
        ),
        custody_factory=lambda: _Port(),
    )
    assert first.message_count == 1
    store = ResearchCandidateStore(
        paths.budget_dir,
        b"k" * 32,
        now=lambda: FIXED,
        protect=lambda _path: None,
    )
    assert "PARTIAL_SUPPORTED" in store.inspect()
    saved = PersistentCheckpoint(paths.budget_dir, b"k" * 32).load()
    assert "rbrkmsg0001" in saved
    second = execute_trusted_runtime(
        paths,
        now=FIXED,
        transport=Scripted(
            [
                _json({"access_token": "synthetic-access", "scope": READONLY_SCOPE}),
                _profile(),
                _labels(),
                _listed("rbrkmsg0001"),
            ]
        ),
        custody_factory=lambda: _Port(),
    )
    assert second.skipped_count >= 1
    assert second.message_count == 0
    assert store.inspect().count("item=") == 1


def test_version2_checkpoint_still_loads_with_research_store(tmp_path: Path) -> None:
    paths = _prepare(tmp_path / "legacy")
    _seal(paths)
    PersistentCheckpoint(paths.budget_dir, b"k" * 32).save(
        {"legacyid0001"},
        status="CHECKPOINT",
        skipped=0,
        processed=1,
    )
    loaded, resume = PersistentCheckpoint(paths.budget_dir, b"k" * 32).load_state()
    assert loaded == {"legacyid0001"}
    assert resume is None


def test_no_order_intent_or_network_in_store(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.deliver(
        _message(digest=_digest("safe"), category="NEW_ENTRY_CANDIDATE", completeness="INCOMPLETE")
    )
    payload = (tmp_path / STORE_FILE).read_text(encoding="utf-8")
    parsed = json.loads(payload)
    record = parsed["document"]["records"][0]
    assert record["economic_dispatch"] is False
    assert record["order_intent"] == "NONE"
    assert record["record_type"] == RECORD_TYPE
    assert "https://" not in payload
    expected = hmac.new(
        b"k" * 32,
        json.dumps(parsed["document"], separators=(",", ":"), sort_keys=True).encode(),
        "sha256",
    ).hexdigest()
    assert hmac.compare_digest(parsed["mac"], expected)


def test_inspect_physically_purges_expired_without_new_delivery(tmp_path: Path) -> None:
    store = _store(tmp_path, now=FIXED)
    assert store.deliver(
        _message(
            digest=_digest("aging"),
            category="NEW_ENTRY_CANDIDATE",
            completeness="INCOMPLETE",
        )
    ) == "DELIVERED"
    raw = json.loads((tmp_path / STORE_FILE).read_text(encoding="utf-8"))
    assert len(raw["document"]["records"]) == 1
    store.clock["value"] = FIXED + RETENTION_SECONDS + 1  # type: ignore[index]
    rendered = store.inspect()
    assert "item=" not in rendered
    assert "expired_removed=1" in rendered
    assert "expired_purged=1" in rendered
    durable = json.loads((tmp_path / STORE_FILE).read_text(encoding="utf-8"))
    assert durable["document"]["records"] == []
    assert durable["document"]["purged_expired"] == 1


def test_retention_save_failure_is_not_successful_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store(tmp_path, now=FIXED)
    store.deliver(
        _message(
            digest=_digest("stuck"),
            category="NEW_ENTRY_CANDIDATE",
            completeness="INCOMPLETE",
        )
    )
    store.clock["value"] = FIXED + RETENTION_SECONDS + 1  # type: ignore[index]

    def boom(*_args: object, **_kwargs: object) -> None:
        raise OSError("injected")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(ResearchDeliveryRejected) as rejected:
        store.inspect()
    assert rejected.value.code == "RESEARCH_RETENTION_FAILED"
    durable = json.loads((tmp_path / STORE_FILE).read_text(encoding="utf-8"))
    assert len(durable["document"]["records"]) == 1


def test_content_identity_collapses_distinct_provider_ids(tmp_path: Path) -> None:
    store = _store(tmp_path)
    digest = _digest("same-body")
    first = _message(
        digest=digest,
        category="NEW_ENTRY_CANDIDATE",
        completeness="INCOMPLETE",
        received="2026-12-01 09:00:00 EST",
        provider_id="provider-a",
    )
    second = _message(
        digest=digest,
        category="NEW_ENTRY_CANDIDATE",
        completeness="INCOMPLETE",
        received="2026-12-12 09:00:00 EST",
        provider_id="provider-b",
    )
    assert store.deliver(first) == "DELIVERED"
    assert store.deliver(second) == "DELIVERED"
    rendered = store.inspect()
    assert rendered.count("item=") == 1
    assert "received_date=2026-12-01" in rendered
    raw = (tmp_path / STORE_FILE).read_text(encoding="utf-8")
    assert "provider-a" not in raw
    assert "provider-b" not in raw


def test_first_run_missing_store_is_empty(tmp_path: Path) -> None:
    store = _store(tmp_path)
    rendered = store.inspect()
    assert "active_count=0" in rendered
    assert not (tmp_path / STORE_FILE).is_file()
    assert not (tmp_path / SEAL_FILE).is_file()


def test_deleted_store_with_seal_fails_closed(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.deliver(
        _message(
            digest=_digest("sealed"),
            category="NEW_ENTRY_CANDIDATE",
            completeness="INCOMPLETE",
        )
    )
    assert (tmp_path / SEAL_FILE).is_file()
    (tmp_path / STORE_FILE).unlink()
    with pytest.raises(ResearchDeliveryRejected) as rejected:
        store.inspect()
    assert rejected.value.code == "RESEARCH_STORE_MISSING"


def test_deleted_store_and_seal_is_first_run_and_does_not_reread(
    tmp_path: Path,
) -> None:
    raw = (
        b"Message-ID: <rbrk@signals.example>\r\n"
        b"From: signals@example.invalid\r\n"
        b"Subject: Rubrik exact buy\r\n"
        b"Date: Sat, 12 Dec 2026 14:00:00 +0000\r\n"
        b"\r\n"
        b"Here's my exact buy in $RBRK. I like the product cycle.\r\n"
    )
    paths = _prepare(tmp_path / "loss")
    _seal(paths)
    first = execute_trusted_runtime(
        paths,
        now=FIXED,
        transport=Scripted(
            [
                _json({"access_token": "synthetic-access", "scope": READONLY_SCOPE}),
                _profile(),
                _labels(),
                _listed("rbrkmsg0001"),
                _rfc822("rbrkmsg0001", raw),
            ]
        ),
        custody_factory=lambda: _Port(),
    )
    assert first.message_count == 1
    (paths.budget_dir / STORE_FILE).unlink()
    (paths.budget_dir / SEAL_FILE).unlink()
    listed = Scripted(
        [
            _json({"access_token": "synthetic-access", "scope": READONLY_SCOPE}),
            _profile(),
            _labels(),
            _listed("rbrkmsg0001"),
        ]
    )
    second = execute_trusted_runtime(
        paths,
        now=FIXED,
        transport=listed,
        custody_factory=lambda: _Port(),
    )
    assert second.message_count == 0
    assert second.skipped_count >= 1
    assert not any("rbrkmsg0001?format=full" in url for _method, url in listed.calls)
    store = ResearchCandidateStore(
        paths.budget_dir,
        b"k" * 32,
        now=lambda: FIXED,
        protect=lambda _path: None,
    )
    assert "active_count=0" in store.inspect()


def test_valid_tmp_is_promoted_when_destination_missing(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.deliver(
        _message(
            digest=_digest("promote"),
            category="NEW_ENTRY_CANDIDATE",
            completeness="INCOMPLETE",
        )
    )
    dest = tmp_path / STORE_FILE
    temporary = dest.with_name(dest.name + ".tmp")
    dest.replace(temporary)
    (tmp_path / SEAL_FILE).unlink()
    assert "PARTIAL_SUPPORTED" in store.inspect()
    assert dest.is_file()
    assert not temporary.is_file()


def test_invalid_tmp_is_discarded_not_loaded(tmp_path: Path) -> None:
    store = _store(tmp_path)
    temporary = tmp_path / f"{STORE_FILE}.tmp"
    temporary.write_text("{", encoding="utf-8")
    rendered = store.inspect()
    assert "active_count=0" in rendered
    assert not temporary.is_file()
    assert not (tmp_path / STORE_FILE).is_file()


def test_acl_protects_directory_and_empty_tmp_before_payload(tmp_path: Path) -> None:
    order: list[str] = []

    def protect(path: Path) -> None:
        size = path.stat().st_size if path.is_file() else -1
        order.append(f"{path.name}:{size}")

    store = ResearchCandidateStore(
        tmp_path,
        b"k" * 32,
        now=lambda: FIXED,
        protect=protect,
    )
    store.deliver(
        _message(
            digest=_digest("acl-order"),
            category="NEW_ENTRY_CANDIDATE",
            completeness="INCOMPLETE",
        )
    )
    names = [item.split(":", 1)[0] for item in order]
    assert names[0] == tmp_path.name
    assert f"{STORE_FILE}.tmp:0" in order
    tmp_prefix = f"{STORE_FILE}.tmp:"
    tmp_with_payload = [
        item for item in order if item.startswith(tmp_prefix) and item != f"{STORE_FILE}.tmp:0"
    ]
    assert tmp_with_payload
    published = names.index(STORE_FILE)
    empty_tmp = order.index(f"{STORE_FILE}.tmp:0")
    assert empty_tmp < published


def test_acl_failure_before_replace_does_not_publish(tmp_path: Path) -> None:
    def protect(path: Path) -> None:
        if path.name.endswith(".tmp") and path.is_file() and path.stat().st_size > 0:
            raise ResearchDeliveryRejected("RESEARCH_ACL_REJECTED")

    store = ResearchCandidateStore(
        tmp_path,
        b"k" * 32,
        now=lambda: FIXED,
        protect=protect,
    )
    with pytest.raises(ResearchDeliveryRejected) as rejected:
        store.deliver(
            _message(
                digest=_digest("acl-fail"),
                category="NEW_ENTRY_CANDIDATE",
                completeness="INCOMPLETE",
            )
        )
    assert rejected.value.code == "RESEARCH_ACL_REJECTED"
    assert not (tmp_path / STORE_FILE).is_file()


def test_windows_acl_strips_inherited_and_explicit_broad_aces(tmp_path: Path) -> None:
    if __import__("sys").platform != "win32":
        pytest.skip("Windows ACL")
    import subprocess

    parent = tmp_path / "inherited"
    parent.mkdir()
    subprocess.run(
        ["icacls", str(parent), "/grant", "Everyone:(OI)(CI)(F)"],
        check=False,
        capture_output=True,
    )
    store_dir = parent / "store"
    store_dir.mkdir()
    store = ResearchCandidateStore(
        store_dir,
        b"k" * 32,
        now=lambda: FIXED,
        protect=protect_user_file,
    )
    store.deliver(
        _message(
            digest=_digest("inherit"),
            category="NEW_ENTRY_CANDIDATE",
            completeness="INCOMPLETE",
        )
    )
    published = store_dir / STORE_FILE
    subprocess.run(
        ["icacls", str(published), "/grant", "Everyone:F"],
        check=False,
        capture_output=True,
    )
    store.deliver(
        _message(
            digest=_digest("inherit-2"),
            category="NEW_ENTRY_CANDIDATE",
            completeness="INCOMPLETE",
            provider_id="second",
        )
    )
    listing = subprocess.run(
        ["icacls", str(published)],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.lower()
    assert "everyone" not in listing
    assert "authenticated users" not in listing
    assert "builtin\\users" not in listing


def test_canonical_blob_mismatch_still_fails_closed() -> None:
    from swingtrade.group4_email.gmail_readonly_pilot import evaluate_canonical_authorization

    document = {
        "campaign": "GMAIL-READONLY-SIGNAL-DISCOVERY-20261114-R1",
        "custody_target": "swing-trading/lane3/gmail/dev/refresh-token",
        "decision": "LANE1_GMAIL_STANDING_READONLY_CONNECTION_AUTHORIZED",
        "expires_at": FIXED + 1000,
        "integrated_commit": "a" * 40,
        "integrated_tree": "b" * 40,
        "mailbox_hash": "c" * 64,
        "not_before": FIXED,
        "revoked": False,
        "runtime": "win32",
        "scope": READONLY_SCOPE,
        "selector": "label:synthetic",
        "verifier": "bc-dddddddd-dddd-dddd-dddd-dddddddddddd",
    }
    code = evaluate_canonical_authorization(
        document,
        now=FIXED,
        ancestor=True,
        tree="b" * 40,
        source_blob="e" * 40,
        recorded_blob="f" * 40,
    )
    assert code == "GMAIL_PILOT_CANONICAL_MISMATCH"


def test_supersede_replaces_one_hmac_matched_record_and_keeps_retention(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path, now=FIXED)
    digest = _digest("mrna-pdf-body")
    other = _digest("ntra-body")
    original = _message(
        digest=digest,
        category="UNSUPPORTED_OR_AMBIGUOUS",
        completeness="INCOMPLETE",
        symbols=("MRNA", "PDF", "PYPL"),
        access="PAYWALL_OR_PREVIEW",
        confidence="AMBIGUOUS",
        ambiguity="MULTIPLE_SYMBOLS",
        missing=("MULTIPLE_SYMBOLS", "ambiguous_selection"),
        received="2026-12-11 21:00:00 EST",
        provider_id="provider-mrna",
    )
    unrelated = _message(
        digest=other,
        category="UNSUPPORTED_OR_AMBIGUOUS",
        completeness="INCOMPLETE",
        symbols=("NTRA",),
        access="PAYWALL_OR_PREVIEW",
        confidence="EXPLICIT_TICKER",
        ambiguity="CONFLICTING_ENTRY_PRICES",
        missing=("CONFLICTING_ENTRY_PRICES", "ambiguous_selection"),
        received="2026-12-09 21:00:00 EST",
        provider_id="provider-ntra",
    )
    assert store.deliver(original) == "DELIVERED"
    assert store.deliver(unrelated) == "DELIVERED"
    before = json.loads((tmp_path / STORE_FILE).read_text(encoding="utf-8"))
    unrelated_row = before["document"]["records"][1]
    store.clock["value"] = FIXED + 3600  # type: ignore[attr-defined]
    corrected = _message(
        digest=digest,
        category="CONDITIONAL_ENTRY",
        completeness="INCOMPLETE",
        symbols=("MRNA", "PYPL"),
        access="PAYWALL_OR_PREVIEW",
        confidence="EXPLICIT_TICKER",
        ambiguity="",
        missing=("stop_or_invalidation",),
        received="2026-12-11 21:00:00 EST",
        provider_id="provider-mrna",
    )
    assert store.supersede_matched(corrected) == "SUPERSEDED"
    assert store.supersede_matched(corrected) == "UNCHANGED"
    after = json.loads((tmp_path / STORE_FILE).read_text(encoding="utf-8"))
    rows = after["document"]["records"]
    assert len(rows) == 2
    assert rows[1] == unrelated_row
    assert rows[0]["mentioned_symbols"] == ["MRNA", "PYPL"]
    assert rows[0]["operator_research_class"] == "PAYWALL_LIMITED_PREVIEW"
    assert rows[0]["processed_at_unix"] == FIXED
    assert rows[0]["received_date"] == "2026-12-11"
    assert rows[0]["record_id"] != before["document"]["records"][0]["record_id"]
    assert "content_digest" not in json.dumps(after)
    assert "provider-mrna" not in json.dumps(after)
    assert store.records_matching_digest(digest)[0]["record_id"] == rows[0]["record_id"]
    assert len(store.records_matching_digest(other)) == 1


def test_supersede_refuses_without_unique_digest_match(tmp_path: Path) -> None:
    store = _store(tmp_path)
    stored = _message(
        digest=_digest("stored"),
        category="NEW_ENTRY_CANDIDATE",
        completeness="INCOMPLETE",
    )
    assert store.deliver(stored) == "DELIVERED"
    missing = _message(
        digest=_digest("other"),
        category="CONDITIONAL_ENTRY",
        completeness="INCOMPLETE",
        symbols=("MRNA", "PYPL"),
        access="PAYWALL_OR_PREVIEW",
        confidence="EXPLICIT_TICKER",
        missing=("stop_or_invalidation",),
    )
    with pytest.raises(ResearchDeliveryRejected) as rejected:
        store.supersede_matched(missing)
    assert rejected.value.code == "RESEARCH_CORRECTION_REFUSED"
    assert "mentioned_symbols=RBRK" in store.inspect()


def test_supersede_crash_before_replace_keeps_original(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store(tmp_path)
    digest = _digest("crash-before")
    original = _message(
        digest=digest,
        category="UNSUPPORTED_OR_AMBIGUOUS",
        completeness="INCOMPLETE",
        symbols=("MRNA", "PDF", "PYPL"),
        access="PAYWALL_OR_PREVIEW",
        confidence="AMBIGUOUS",
        ambiguity="MULTIPLE_SYMBOLS",
        missing=("MULTIPLE_SYMBOLS", "ambiguous_selection"),
    )
    assert store.deliver(original) == "DELIVERED"
    before = (tmp_path / STORE_FILE).read_text(encoding="utf-8")

    def boom(*_args: object, **_kwargs: object) -> None:
        raise OSError("injected")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(ResearchDeliveryRejected) as rejected:
        store.supersede_matched(
            _message(
                digest=digest,
                category="CONDITIONAL_ENTRY",
                completeness="INCOMPLETE",
                symbols=("MRNA", "PYPL"),
                access="PAYWALL_OR_PREVIEW",
                confidence="EXPLICIT_TICKER",
                missing=("stop_or_invalidation",),
            )
        )
    monkeypatch.undo()
    assert rejected.value.code == "RESEARCH_DELIVERY_FAILED"
    assert (tmp_path / STORE_FILE).read_text(encoding="utf-8") == before
    assert "PDF" in store.inspect()


def _exact_buy_raw() -> bytes:
    return (
        b"Message-ID: <rbrk@signals.example>\r\n"
        b"From: signals@example.invalid\r\n"
        b"Authentication-Results: mx.google.com; dkim=pass header.d=example.invalid; "
        b"spf=pass smtp.mailfrom=example.invalid; dmarc=pass header.from=example.invalid\r\n"
        b"Subject: Rubrik exact buy\r\n"
        b"Date: Sat, 12 Dec 2026 14:00:00 +0000\r\n"
        b"\r\n"
        b"Here's my exact buy in $RBRK. Buy $12.00. Stop-loss $10.00.\r\n"
    )


def test_disabled_runtime_report_has_no_forward_handoff(tmp_path: Path) -> None:
    paths = _prepare(tmp_path / "disabled-report")
    _seal(paths)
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
    rendered = format_runtime_inspection(result)
    health = (paths.grant_file.parent / "health.json").read_text(encoding="utf-8")

    assert result.forward_handoff == ""
    assert FORWARD_HANDOFF_BANNER not in rendered
    assert FORWARD_HANDOFF_BANNER not in health
    assert result.economic_dispatch is False
    assert "rbrkmsg0001" in PersistentCheckpoint(paths.budget_dir, b"k" * 32).load()


def test_enabled_runtime_attaches_sanitized_handoff(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = _prepare(tmp_path / "enabled-report")
    _seal(paths)
    monkeypatch.setattr(
        "swingtrade.group4_email.signal_eligibility.production_forward_intake_enabled",
        lambda: True,
    )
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
    rendered = format_runtime_inspection(result)
    health = (paths.grant_file.parent / "health.json").read_text(encoding="utf-8")

    assert FORWARD_HANDOFF_BANNER in result.forward_handoff
    assert "status=NON_AAPL_EXTENSION_REQUIRED" in result.forward_handoff
    assert "executable=False" in result.forward_handoff
    assert "order_intent=NONE" in result.forward_handoff
    assert "rbrkmsg0001" not in result.forward_handoff
    assert "@" not in result.forward_handoff
    assert FORWARD_HANDOFF_BANNER in rendered
    assert FORWARD_HANDOFF_BANNER not in health
    assert "rbrkmsg0001" not in health
    assert result.economic_dispatch is False
    assert "rbrkmsg0001" in PersistentCheckpoint(paths.budget_dir, b"k" * 32).load()


def test_forward_handoff_fault_does_not_block_checkpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = _prepare(tmp_path / "report-fault")
    _seal(paths)

    def boom() -> tuple[str, ...]:
        raise RuntimeError("report-fault")

    monkeypatch.setattr(
        "swingtrade.group4_email.signal_eligibility.drain_forward_handoffs",
        boom,
    )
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

    assert result.forward_handoff == ""
    assert result.message_count == 1
    assert result.economic_dispatch is False
    assert "rbrkmsg0001" in PersistentCheckpoint(paths.budget_dir, b"k" * 32).load()


def test_environment_does_not_attach_forward_handoff(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STATSEDGE_INSPECTION", "1")
    monkeypatch.setenv("FORWARD_INTAKE", "true")
    paths = _prepare(tmp_path / "env-report")
    _seal(paths)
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
    rendered = format_runtime_inspection(result)

    assert os.environ["STATSEDGE_INSPECTION"] == "1"
    assert result.forward_handoff == ""
    assert FORWARD_HANDOFF_BANNER not in rendered
    assert result.economic_dispatch is False
    assert "order_intent=NONE" in rendered
    assert "rbrkmsg0001" in PersistentCheckpoint(paths.budget_dir, b"k" * 32).load()


def test_disabled_inspection_uses_existing_injected_gets_only(tmp_path: Path) -> None:
    paths = _prepare(tmp_path / "no-extra-get")
    _seal(paths)
    transport = Scripted(
        [
            _json({"access_token": "synthetic-access", "scope": READONLY_SCOPE}),
            _profile(),
            _labels(),
            _listed("rbrkmsg0001"),
            _rfc822("rbrkmsg0001", _exact_buy_raw()),
        ]
    )
    result = execute_trusted_runtime(
        paths,
        now=FIXED,
        transport=transport,
        custody_factory=lambda: _Port(),
    )

    assert result.forward_handoff == ""
    assert result.read_gets == 4
    assert result.economic_dispatch is False
    assert transport.responses == []
    assert len(transport.calls) == 5
