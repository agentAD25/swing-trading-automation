"""Characterize and remediate Gmail listing bounds. No provider call is made.

The first eleven tests keep the original characterization names. Later tests
cover HMAC resume continuation, page-six discovery, expired tokens, versioned
8192-ID capacity, and fail-closed overflow. This file does not call Gmail.
"""

from __future__ import annotations

import hmac
import json
from pathlib import Path

import pytest

from swingtrade.group4_email.contract import EMAIL_RETENTION_POLICY
from swingtrade.group4_email.gmail_readonly_pilot import (
    _LIST_PAGES,
    _MAX_CHECKPOINT_IDS,
    DURABLE_STATE,
    MAX_LIST_RESULTS,
    READONLY_CAMPAIGN,
    READONLY_SCOPE,
    PersistentCheckpoint,
    PilotEvidence,
    PilotRejected,
    ProtectedBudget,
    SealedFileStore,
    _inspection,
    acquire_readonly_messages,
    execute_trusted_runtime,
)
from tests.group4_email.test_gmail_readonly_pilot import (
    FIXED,
    MAILBOX,
    Scripted,
    TimeoutAt,
    _acquire,
    _counts,
    _issued_grant,
    _labels,
    _listed,
    _note_raw,
    _open_budget,
    _Port,
    _prepare,
    _profile,
    _ready,
    _rfc822,
    _seal,
)

SELECTORS = ("label:synthetic",)
WINDOW = _LIST_PAGES * MAX_LIST_RESULTS
_TOKEN = (
    200,
    json.dumps({"access_token": "synthetic-access", "scope": READONLY_SCOPE}).encode("utf-8"),
)


def _ids(prefix: str, count: int) -> list[str]:
    return [f"{prefix}{index:02d}" for index in range(count)]


def _pages(ids: list[str], *, extra_token: str = "page06") -> list[tuple[int, bytes]]:
    responses: list[tuple[int, bytes]] = []
    for index in range(_LIST_PAGES):
        start = index * MAX_LIST_RESULTS
        chunk = ids[start : start + MAX_LIST_RESULTS]
        token = extra_token if index + 1 == _LIST_PAGES else f"page{index + 2:02d}"
        responses.append(_listed(*chunk, next_page=token))
    return responses


def _list_calls(transport: Scripted) -> list[str]:
    return [url for method, url in transport.calls if method == "GET" and "/messages?" in url]


def _message_calls(transport: Scripted) -> list[str]:
    return [
        url
        for method, url in transport.calls
        if method == "GET" and "/messages/" in url and "format=" in url
    ]


def _runtime_envelope(*messages: tuple[int, bytes]) -> list[tuple[int, bytes]]:
    return [_TOKEN, _profile(), _labels(), *messages]


def test_certified_listing_window_is_five_pages_of_ten() -> None:
    assert MAX_LIST_RESULTS == 10
    assert _LIST_PAGES == 5
    assert WINDOW == 50
    assert _MAX_CHECKPOINT_IDS == 8192


def test_fifty_checkpointed_newest_starves_unseen_on_page_six() -> None:
    newest = _ids("seen", WINDOW)
    transport = Scripted(_ready(*_pages(newest)))
    budget, store = _open_budget()

    evidence = acquire_readonly_messages(
        transport,
        SELECTORS,
        grant=_issued_grant(),
        budget=budget,
        expected_mailbox=MAILBOX,
        seen_provider_ids=set(newest),
    )

    assert evidence.messages == ()
    assert evidence.skipped_count == WINDOW
    assert evidence.economic_dispatch is False
    assert len(_list_calls(transport)) == _LIST_PAGES
    assert all("page06" not in url for url in _list_calls(transport))
    assert _message_calls(transport) == []
    assert "olderunseen1" not in " ".join(url for _, url in transport.calls)
    assert _counts(store)[1] == 2 + _LIST_PAGES


def test_new_unread_is_fetched_while_page_six_backlog_stays_unreached() -> None:
    historical = _ids("hist", WINDOW)
    fresh = "freshunread1"
    listed = [fresh, *historical[: WINDOW - 1]]
    transport = Scripted(_ready(*_pages(listed), _rfc822(fresh, _note_raw())))

    evidence = _acquire(
        transport,
        SELECTORS,
        seen_provider_ids=set(historical),
        limit=MAX_LIST_RESULTS,
    )

    assert [item.provider_message_id for item in evidence.messages] == [fresh]
    assert evidence.skipped_count == WINDOW - 1
    assert evidence.economic_dispatch is False
    assert all("page06" not in url for url in _list_calls(transport))
    assert len(_message_calls(transport)) == 1


def test_budget_exhaustion_during_skip_pagination_does_not_fetch_bodies() -> None:
    newest = _ids("seen", WINDOW)
    budget, store = _open_budget(gets=47)
    transport = Scripted(_ready(*_pages(newest)))

    with pytest.raises(PilotRejected) as rejected:
        acquire_readonly_messages(
            transport,
            SELECTORS,
            grant=_issued_grant(),
            budget=budget,
            expected_mailbox=MAILBOX,
            seen_provider_ids=set(newest),
        )

    assert rejected.value.code == "GMAIL_PILOT_BUDGET_EXHAUSTED"
    assert _message_calls(transport) == []
    assert _counts(store) == (0, 50)
    assert len(_list_calls(transport)) == 1


def test_trusted_runtime_defers_when_remaining_gets_cannot_cover_minimum(
    tmp_path: Path,
) -> None:
    thin = _prepare(tmp_path / "thin")
    _seal(thin)
    budget = ProtectedBudget(SealedFileStore(thin.budget_dir), lambda: FIXED, b"k" * 32)
    for _count in range(48):
        budget.consume_get()
    with pytest.raises(PilotRejected) as deferred:
        execute_trusted_runtime(
            thin,
            now=FIXED,
            transport=Scripted([]),
            custody_factory=lambda: _Port(),
        )
    assert deferred.value.code == "GMAIL_PILOT_BUDGET_INSUFFICIENT"


def test_listing_failure_mid_sweep_does_not_checkpoint_unseen(tmp_path: Path) -> None:
    newest = _ids("seen", 20)
    unseen = "unseenmid01"
    listed = [*newest, unseen, *_ids("pad", 29)]
    paths = _prepare(tmp_path / "list-fail")
    _seal(paths)
    PersistentCheckpoint(paths.budget_dir, b"k" * 32).save(
        set(newest),
        status="CHECKPOINT",
        skipped=0,
        processed=len(newest),
    )
    scripted = Scripted(
        [
            *_runtime_envelope(
                _listed(*listed[:10], next_page="page02"),
                _listed(*listed[10:20], next_page="page03"),
            ),
            (500, b"{}"),
            (500, b"{}"),
            (500, b"{}"),
        ]
    )
    with pytest.raises(PilotRejected) as failed:
        execute_trusted_runtime(
            paths,
            now=FIXED,
            transport=scripted,
            custody_factory=lambda: _Port(),
        )
    saved = PersistentCheckpoint(paths.budget_dir, b"k" * 32).load()
    assert failed.value.code == "GMAIL_PILOT_RETRY_EXHAUSTED"
    assert unseen not in saved
    assert set(newest) <= saved
    assert _message_calls(scripted) == []


def test_restart_after_prefix_checkpoint_retries_unfinished_only(tmp_path: Path) -> None:
    raw = _note_raw()
    paths = _prepare(tmp_path / "prefix")
    _seal(paths)
    first_id = "prefixkept01"
    lost_id = "prefixlost01"
    with pytest.raises(PilotRejected) as timeout:
        execute_trusted_runtime(
            paths,
            now=FIXED,
            transport=TimeoutAt(
                5,
                _runtime_envelope(
                    _listed(first_id, lost_id),
                    _rfc822(first_id, raw),
                    _rfc822(lost_id, raw),
                ),
            ),
            custody_factory=lambda: _Port(),
        )
    saved = PersistentCheckpoint(paths.budget_dir, b"k" * 32)
    assert timeout.value.code == "GMAIL_PILOT_TIMEOUT"
    assert first_id in saved.load()
    assert lost_id not in saved.load()
    recovered = execute_trusted_runtime(
        paths,
        now=FIXED,
        transport=Scripted(_runtime_envelope(_listed(first_id, lost_id), _rfc822(lost_id, raw))),
        custody_factory=lambda: _Port(),
    )
    assert recovered.message_count == 1
    assert recovered.skipped_count == 1
    assert {first_id, lost_id} <= saved.load()


def test_list_mutation_does_not_refetch_duplicate_page_ids() -> None:
    raw = _note_raw()
    first = "mutatedid001"
    shifted = "mutatedid002"
    transport = Scripted(
        [
            _profile(),
            _labels(),
            _listed(first, next_page="page02"),
            _listed(first, shifted),
            _rfc822(first, raw),
            _rfc822(shifted, raw.replace(b"outside@", b"later@")),
        ]
    )
    evidence = _acquire(transport, SELECTORS, limit=2)
    bodies = _message_calls(transport)
    # Repeated page ids occupy one unseen slot. The later distinct id is collected
    # and the repeated id is not fetched twice.
    assert [item.provider_message_id for item in evidence.messages] == [first, shifted]
    assert len(bodies) == 2
    assert len([url for url in bodies if first in url]) == 1
    assert evidence.economic_dispatch is False


def test_checkpoint_truncates_to_512_and_dropped_id_is_fetched_again(tmp_path: Path) -> None:
    campaign = tmp_path / READONLY_CAMPAIGN
    campaign.mkdir()
    checkpoint = PersistentCheckpoint(campaign, b"k" * 32)
    preserved = {f"id{index:04d}" for index in range(_MAX_CHECKPOINT_IDS)}
    checkpoint.save(preserved, status="CHECKPOINT", skipped=0, processed=len(preserved))
    overflow = preserved | {f"id{_MAX_CHECKPOINT_IDS:04d}"}
    with pytest.raises(PilotRejected) as rejected:
        checkpoint.save(overflow, status="CHECKPOINT", skipped=0, processed=len(overflow))
    loaded = checkpoint.load()
    assert rejected.value.code == "GMAIL_PILOT_CHECKPOINT_FULL"
    assert loaded == preserved
    assert "id0000" in loaded
    assert len(loaded) == _MAX_CHECKPOINT_IDS


def test_repeated_poll_skips_completed_ids_without_body_fetch(tmp_path: Path) -> None:
    raw = _note_raw()
    paths = _prepare(tmp_path / "replay")
    _seal(paths)
    first = execute_trusted_runtime(
        paths,
        now=FIXED,
        transport=Scripted(_runtime_envelope(_listed("provider-1"), _rfc822("provider-1", raw))),
        custody_factory=lambda: _Port(),
    )
    replay = Scripted(_runtime_envelope(_listed("provider-1")))
    second = execute_trusted_runtime(
        paths,
        now=FIXED,
        transport=replay,
        custody_factory=lambda: _Port(),
    )
    assert first.message_count == 1
    assert second.message_count == 0
    assert second.skipped_count == 1
    assert _message_calls(replay) == []
    assert second.economic_dispatch is False


def test_skip_only_window_is_classified_as_replay_pass_not_backlog_exhausted() -> None:
    evidence = PilotEvidence(
        durable_state=DURABLE_STATE,
        economic_dispatch=False,
        scope=READONLY_SCOPE,
        retention_policy=EMAIL_RETENTION_POLICY,
        messages=(),
        content_retained=False,
        request_count=7,
        ignored_attachment_count=0,
        skipped_count=WINDOW,
    )
    inspected = _inspection(evidence, {"token_attempts": 1, "read_gets": 7}, "live")
    assert inspected.code == "GMAIL_IDEMPOTENT_REPLAY_PASS"
    assert inspected.message_count == 0
    assert inspected.skipped_count == WINDOW
    assert inspected.economic_dispatch is False


def test_truncated_skip_window_is_not_classified_as_mailbox_exhaustion() -> None:
    evidence = PilotEvidence(
        durable_state=DURABLE_STATE,
        economic_dispatch=False,
        scope=READONLY_SCOPE,
        retention_policy=EMAIL_RETENTION_POLICY,
        messages=(),
        content_retained=False,
        request_count=7,
        ignored_attachment_count=0,
        skipped_count=WINDOW,
        list_truncated=True,
        resume_token="page06",
    )
    inspected = _inspection(evidence, {"token_attempts": 1, "read_gets": 7}, "live")
    assert inspected.code == "GMAIL_READONLY_LIST_WINDOW_EXHAUSTED"
    assert inspected.economic_dispatch is False


def test_second_poll_fetches_unseen_id_on_page_six(tmp_path: Path) -> None:
    newest = _ids("seen", WINDOW)
    older = "olderunseen1"
    paths = _prepare(tmp_path / "page-six")
    _seal(paths)
    PersistentCheckpoint(paths.budget_dir, b"k" * 32).save(
        set(newest),
        status="CHECKPOINT",
        skipped=0,
        processed=len(newest),
    )
    first = execute_trusted_runtime(
        paths,
        now=FIXED,
        transport=Scripted(_runtime_envelope(*_pages(newest))),
        custody_factory=lambda: _Port(),
    )
    ids, resume = PersistentCheckpoint(paths.budget_dir, b"k" * 32).load_state()
    assert first.code == "GMAIL_READONLY_LIST_WINDOW_EXHAUSTED"
    assert first.message_count == 0
    assert first.economic_dispatch is False
    assert set(newest) <= ids
    assert resume == "page06"
    second_transport = Scripted(
        _runtime_envelope(
            _listed(*newest[:10], next_page="page02"),
            _listed(older),
            _rfc822(older, _note_raw()),
        )
    )
    second = execute_trusted_runtime(
        paths,
        now=FIXED,
        transport=second_transport,
        custody_factory=lambda: _Port(),
    )
    assert second.message_count == 1
    assert older in PersistentCheckpoint(paths.budget_dir, b"k" * 32).load()
    assert any(older in url for url in _message_calls(second_transport))
    assert second.economic_dispatch is False


def test_expired_resume_token_clears_cursor_and_does_not_fetch_bodies(
    tmp_path: Path,
) -> None:
    newest = _ids("seen", WINDOW)
    paths = _prepare(tmp_path / "expired")
    _seal(paths)
    PersistentCheckpoint(paths.budget_dir, b"k" * 32).save(
        set(newest),
        status="CHECKPOINT",
        skipped=0,
        processed=len(newest),
        resume_token="page06",
    )
    transport = Scripted(
        _runtime_envelope(
            _listed(*newest[:10], next_page="page02"),
            (400, b"{}"),
            *_pages(newest)[1:],
        )
    )
    inspected = execute_trusted_runtime(
        paths,
        now=FIXED,
        transport=transport,
        custody_factory=lambda: _Port(),
    )
    _ids_after, resume = PersistentCheckpoint(paths.budget_dir, b"k" * 32).load_state()
    assert inspected.economic_dispatch is False
    assert inspected.code == "GMAIL_READONLY_LIST_WINDOW_EXHAUSTED"
    assert _message_calls(transport) == []
    assert set(newest) <= _ids_after
    assert resume == "page06"


def test_legacy_four_key_checkpoint_loads_without_resume(tmp_path: Path) -> None:
    from swingtrade.group4_email.gmail_readonly_pilot import _checkpoint_bytes

    campaign = tmp_path / READONLY_CAMPAIGN
    campaign.mkdir()
    key = b"k" * 32
    document = {
        "ids": ["legacyid00000001"],
        "processed": 1,
        "skipped": 0,
        "status": "CHECKPOINT",
    }
    mac = hmac.new(key, _checkpoint_bytes(document), "sha256").hexdigest()
    (campaign / "checkpoint.json").write_text(
        json.dumps({"document": document, "mac": mac}, separators=(",", ":")),
        encoding="utf-8",
        newline="\n",
    )
    loaded, resume = PersistentCheckpoint(campaign, key).load_state()
    assert loaded == {"legacyid00000001"}
    assert resume is None


def test_true_list_end_clears_resume_and_is_replay_pass(tmp_path: Path) -> None:
    paths = _prepare(tmp_path / "complete")
    _seal(paths)
    PersistentCheckpoint(paths.budget_dir, b"k" * 32).save(
        {"provider-1"},
        status="CHECKPOINT",
        skipped=0,
        processed=1,
        resume_token="page06",
    )
    inspected = execute_trusted_runtime(
        paths,
        now=FIXED,
        transport=Scripted(_runtime_envelope(_listed("provider-1"))),
        custody_factory=lambda: _Port(),
    )
    _ids_after, resume = PersistentCheckpoint(paths.budget_dir, b"k" * 32).load_state()
    assert inspected.code == "READONLY_RUNTIME_INJECTED_PASS"
    assert inspected.message_count == 0
    assert inspected.skipped_count == 1
    assert resume is None
    assert "provider-1" in _ids_after
    assert inspected.economic_dispatch is False


def test_newest_unseen_keeps_existing_resume_token(tmp_path: Path) -> None:
    raw = _note_raw()
    paths = _prepare(tmp_path / "keep-resume")
    _seal(paths)
    PersistentCheckpoint(paths.budget_dir, b"k" * 32).save(
        {"hist00"},
        status="CHECKPOINT",
        skipped=0,
        processed=1,
        resume_token="page06",
    )
    inspected = execute_trusted_runtime(
        paths,
        now=FIXED,
        transport=Scripted(
            _runtime_envelope(_listed("freshunread1", "hist00"), _rfc822("freshunread1", raw))
        ),
        custody_factory=lambda: _Port(),
    )
    loaded, resume = PersistentCheckpoint(paths.budget_dir, b"k" * 32).load_state()
    assert inspected.message_count == 1
    assert "freshunread1" in loaded
    assert "hist00" in loaded
    assert resume == "page06"
    assert inspected.economic_dispatch is False


def test_legacy_checkpoint_save_migrates_to_version_two(tmp_path: Path) -> None:
    from swingtrade.group4_email.gmail_readonly_pilot import (
        _CHECKPOINT_VERSION,
        _checkpoint_bytes,
    )

    campaign = tmp_path / READONLY_CAMPAIGN
    campaign.mkdir()
    key = b"k" * 32
    document = {
        "ids": ["legacyid00000001"],
        "processed": 1,
        "skipped": 0,
        "status": "CHECKPOINT",
    }
    mac = hmac.new(key, _checkpoint_bytes(document), "sha256").hexdigest()
    (campaign / "checkpoint.json").write_text(
        json.dumps({"document": document, "mac": mac}, separators=(",", ":")),
        encoding="utf-8",
        newline="\n",
    )
    checkpoint = PersistentCheckpoint(campaign, key)
    loaded, resume = checkpoint.load_state()
    checkpoint.save(loaded, status="CHECKPOINT", skipped=0, processed=1, resume_token=resume)
    parsed = json.loads((campaign / "checkpoint.json").read_text(encoding="utf-8"))
    assert parsed["document"]["version"] == _CHECKPOINT_VERSION
    assert parsed["document"]["ids"] == ["legacyid00000001"]
    assert "legacyid00000001" in checkpoint.load()


def test_full_checkpoint_rejects_before_body_get(monkeypatch: pytest.MonkeyPatch) -> None:
    import swingtrade.group4_email.gmail_readonly_pilot as pilot

    monkeypatch.setattr(pilot, "_MAX_CHECKPOINT_IDS", 1)
    transport = Scripted(_ready(_listed("unseenfull01"), _rfc822("unseenfull01", _note_raw())))
    budget, store = _open_budget()
    with pytest.raises(PilotRejected) as rejected:
        acquire_readonly_messages(
            transport,
            SELECTORS,
            grant=_issued_grant(),
            budget=budget,
            expected_mailbox=MAILBOX,
            seen_provider_ids={"already01"},
        )
    assert rejected.value.code == "GMAIL_PILOT_CHECKPOINT_FULL"
    assert _message_calls(transport) == []
    assert _list_calls(transport) == []
    assert _counts(store)[1] == 2


def test_repeated_expired_resume_does_not_fetch_bodies(tmp_path: Path) -> None:
    newest = _ids("seen", WINDOW)
    paths = _prepare(tmp_path / "expired-repeat")
    _seal(paths)
    PersistentCheckpoint(paths.budget_dir, b"k" * 32).save(
        set(newest),
        status="CHECKPOINT",
        skipped=0,
        processed=len(newest),
        resume_token="page06",
    )
    payload = _runtime_envelope(
        _listed(*newest[:10], next_page="page02"),
        (400, b"{}"),
        *_pages(newest)[1:],
    )
    first = execute_trusted_runtime(
        paths,
        now=FIXED,
        transport=Scripted(payload),
        custody_factory=lambda: _Port(),
    )
    second = execute_trusted_runtime(
        paths,
        now=FIXED,
        transport=Scripted(
            _runtime_envelope(
                _listed(*newest[:10], next_page="page02"),
                (400, b"{}"),
                *_pages(newest)[1:],
            )
        ),
        custody_factory=lambda: _Port(),
    )
    assert first.economic_dispatch is False
    assert second.economic_dispatch is False
    assert first.message_count == 0
    assert second.message_count == 0
    assert set(newest) <= PersistentCheckpoint(paths.budget_dir, b"k" * 32).load()


def test_deleted_listed_ids_are_not_refetched(tmp_path: Path) -> None:
    raw = _note_raw()
    paths = _prepare(tmp_path / "deleted")
    _seal(paths)
    PersistentCheckpoint(paths.budget_dir, b"k" * 32).save(
        {"kept01", "deleted01"},
        status="CHECKPOINT",
        skipped=0,
        processed=2,
    )
    transport = Scripted(
        _runtime_envelope(_listed("kept01", "freshunread1"), _rfc822("freshunread1", raw))
    )
    inspected = execute_trusted_runtime(
        paths,
        now=FIXED,
        transport=transport,
        custody_factory=lambda: _Port(),
    )
    loaded = PersistentCheckpoint(paths.budget_dir, b"k" * 32).load()
    assert inspected.message_count == 1
    assert "freshunread1" in loaded
    assert "deleted01" in loaded
    assert all("deleted01" not in url for url in _message_calls(transport))
    assert inspected.economic_dispatch is False


def test_reordered_checkpointed_ids_are_not_refetched() -> None:
    raw = _note_raw()
    transport = Scripted(
        _ready(
            _listed("kept02", "kept01", "freshunread1"),
            _rfc822("freshunread1", raw),
        )
    )
    budget, store = _open_budget()
    evidence = acquire_readonly_messages(
        transport,
        SELECTORS,
        grant=_issued_grant(),
        budget=budget,
        expected_mailbox=MAILBOX,
        seen_provider_ids={"kept01", "kept02"},
    )
    bodies = _message_calls(transport)
    assert [item.provider_message_id for item in evidence.messages] == ["freshunread1"]
    assert len(bodies) == 1
    assert all("kept01" not in url and "kept02" not in url for url in bodies)
    assert evidence.economic_dispatch is False
    assert _counts(store)[1] >= 3


def test_tampered_versioned_checkpoint_is_rejected(tmp_path: Path) -> None:
    campaign = tmp_path / READONLY_CAMPAIGN
    campaign.mkdir()
    checkpoint = PersistentCheckpoint(campaign, b"k" * 32)
    checkpoint.save({"kept01"}, status="CHECKPOINT", skipped=0, processed=1)
    parsed = json.loads((campaign / "checkpoint.json").read_text(encoding="utf-8"))
    parsed["document"]["ids"] = ["forgedid000001"]
    (campaign / "checkpoint.json").write_text(
        json.dumps(parsed, separators=(",", ":")),
        encoding="utf-8",
        newline="\n",
    )
    with pytest.raises(PilotRejected) as rejected:
        checkpoint.load_state()
    assert rejected.value.code == "GMAIL_PILOT_MALFORMED"


def test_near_capacity_keeps_list_page_size_and_fetches_only_remaining(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import swingtrade.group4_email.gmail_readonly_pilot as pilot

    monkeypatch.setattr(pilot, "_MAX_CHECKPOINT_IDS", 2)
    raw = _note_raw()
    transport = Scripted(_ready(_listed("fresh01", "fresh02", "fresh03"), _rfc822("fresh01", raw)))
    budget, store = _open_budget()
    evidence = acquire_readonly_messages(
        transport,
        SELECTORS,
        grant=_issued_grant(),
        budget=budget,
        expected_mailbox=MAILBOX,
        seen_provider_ids={"already01"},
    )
    listed = _list_calls(transport)
    bodies = _message_calls(transport)
    assert listed and "maxResults=10" in listed[0]
    assert len(evidence.messages) == 1
    assert evidence.messages[0].provider_message_id == "fresh01"
    assert len(bodies) == 1
    assert all("fresh02" not in url and "fresh03" not in url for url in bodies)
    assert evidence.economic_dispatch is False
    assert _counts(store)[1] >= 3


def test_runtime_full_checkpoint_rejects_before_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import swingtrade.group4_email.gmail_readonly_pilot as pilot

    monkeypatch.setattr(pilot, "_MAX_CHECKPOINT_IDS", 1)
    paths = _prepare(tmp_path / "runtime-full")
    _seal(paths)
    PersistentCheckpoint(paths.budget_dir, b"k" * 32).save(
        {"already01"},
        status="CHECKPOINT",
        skipped=0,
        processed=1,
    )
    transport = Scripted(
        _runtime_envelope(_listed("unseenfull01"), _rfc822("unseenfull01", _note_raw()))
    )
    with pytest.raises(PilotRejected) as rejected:
        execute_trusted_runtime(
            paths,
            now=FIXED,
            transport=transport,
            custody_factory=lambda: _Port(),
        )
    assert rejected.value.code == "GMAIL_PILOT_CHECKPOINT_FULL"
    assert _list_calls(transport) == []
    assert _message_calls(transport) == []
    loaded = PersistentCheckpoint(paths.budget_dir, b"k" * 32).load()
    assert loaded == {"already01"}

