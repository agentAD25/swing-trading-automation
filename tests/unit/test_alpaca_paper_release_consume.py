"""Offline durable-release consume-once checks. Not PostgreSQL certification."""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from swingtrade.alpaca_paper_dispatch import SyntheticPaperTransport
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import (
    RELEASE_REPLAY_CERTIFIED,
    economic_identity,
    identities,
    release_replay_certified,
    run_lifecycle,
)
from swingtrade.alpaca_paper_release_consume import (
    MemoryReleaseStore,
    ReleaseBinding,
    campaign_capacity_blocks_new_admission,
    classify_stored_binding,
    confirm_release,
    consume_release,
    release_record_key,
)
from swingtrade.alpaca_paper_runtime_db import (
    open_runtime_application_connection,
    runtime_target,
)
from swingtrade.execution_ledger_paper import AUTHORIZED_ENVIRONMENT
from tests.unit.test_alpaca_paper_lifecycle import Connections, MemoryLedger, _order

_NOW = datetime(2026, 12, 21, 15, 0, tzinfo=UTC)
_DIGEST = "a" * 64


def _binding(**overrides: str) -> ReleaseBinding:
    values = {
        "release_id": "release-bound-1",
        "environment": AUTHORIZED_ENVIRONMENT,
        "account_namespace": "acct",
        "campaign_id": "camp",
        "instruction_id": "direct_aapl_test_a",
        "economic_digest": _DIGEST,
        "intent_id": "intent1",
        "client_order_id": "client1",
        "attempt_id": "claim1",
    }
    values.update(overrides)
    return ReleaseBinding(**values)


def _session():
    from swingtrade.alpaca_paper_lifecycle import SessionFacts

    return SessionFacts(
        attested=True,
        windows_identity_ok=True,
        signed_campaign_ok=True,
        started_at=_NOW - timedelta(minutes=10),
        runtime_role_certified=True,
    )


def _observed():
    from swingtrade.alpaca_paper_lifecycle import ObservationSet

    return ObservationSet(
        account_id="acct",
        clock_open=True,
        asset_tradable=True,
        position=Decimal("0"),
        open_orders=0,
        day_count=0,
        campaign_count=0,
        observed_at=_NOW,
    )


def _ack(request: dict[str, str]) -> dict[str, str]:
    return {
        "status": "accepted",
        "client_order_id": request["client_order_id"],
        "symbol": "AAPL",
        "id": "paper-rel-1",
    }


def test_first_release_consumption_commits_and_confirms() -> None:
    store = MemoryReleaseStore()
    writer = object()
    binding = _binding()
    first = store.consume(writer, binding)
    assert first.inserted is True
    assert first.reason == "RELEASE_CONSUMED"
    assert store.confirm(object(), binding) == "COMMIT_UNCONFIRMED"
    store.commit(writer)
    assert store.confirm(object(), binding) == "RELEASE_CONSUMED"
    assert release_replay_certified() is False
    assert RELEASE_REPLAY_CERTIFIED is False


def test_exact_replay_does_not_consume_again() -> None:
    store = MemoryReleaseStore()
    writer = object()
    binding = _binding()
    store.consume(writer, binding)
    store.commit(writer)
    replay = store.consume(object(), binding)
    assert replay.inserted is False
    assert replay.reason == "OPERATIONAL_RELEASE_REPLAYED"


def test_conflicting_instruction_is_rejected() -> None:
    store = MemoryReleaseStore()
    writer = object()
    store.consume(writer, _binding())
    store.commit(writer)
    conflict = store.consume(object(), _binding(instruction_id="other_instruction"))
    assert conflict.reason == "RELEASE_INSTRUCTION_MISMATCH"


def test_conflicting_economic_digest_is_rejected() -> None:
    store = MemoryReleaseStore()
    writer = object()
    store.consume(writer, _binding())
    store.commit(writer)
    conflict = store.consume(object(), _binding(economic_digest="b" * 64))
    assert conflict.reason == "RELEASE_ECONOMICS_MISMATCH"


def test_cross_account_reuse_is_rejected() -> None:
    store = MemoryReleaseStore()
    writer = object()
    store.consume(writer, _binding())
    store.commit(writer)
    conflict = store.consume(object(), _binding(account_namespace="other"))
    assert conflict.reason == "RELEASE_ACCOUNT_MISMATCH"


def test_release_key_depends_only_on_release_id() -> None:
    first = release_record_key("release-bound-1")
    second = release_record_key("release-bound-1")
    other = release_record_key("release-bound-2")
    assert first == second
    assert first != other
    store = MemoryReleaseStore()
    writer = object()
    store.consume(writer, _binding())
    store.commit(writer)
    mutated = store.consume(
        object(),
        _binding(
            account_namespace="other",
            campaign_id="other",
            instruction_id="other",
            economic_digest="b" * 64,
            intent_id="intent2",
            client_order_id="client2",
            attempt_id="claim2",
        ),
    )
    assert mutated.inserted is False
    assert mutated.reason != "RELEASE_CONSUMED"


def test_conflicting_attempt_identity_is_rejected() -> None:
    store = MemoryReleaseStore()
    writer = object()
    store.consume(writer, _binding())
    store.commit(writer)
    conflict = store.consume(object(), _binding(attempt_id="claim2"))
    assert conflict.reason == "RELEASE_ATTEMPT_MISMATCH"


def test_cross_campaign_reuse_is_rejected() -> None:
    store = MemoryReleaseStore()
    writer = object()
    store.consume(writer, _binding())
    store.commit(writer)
    conflict = store.consume(object(), _binding(campaign_id="other"))
    assert conflict.reason == "RELEASE_CAMPAIGN_MISMATCH"


def test_concurrent_consumption_allows_only_one_insert() -> None:
    store = MemoryReleaseStore()
    results: list[str] = []

    def worker() -> None:
        connection = object()
        outcome = store.consume(connection, _binding())
        if outcome.inserted:
            store.commit(connection)
        results.append(outcome.reason)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results.count("RELEASE_CONSUMED") == 1
    assert set(results) <= {
        "RELEASE_CONSUMED",
        "OPERATIONAL_RELEASE_REPLAYED",
        "COMMIT_UNCONFIRMED",
    }


def test_transaction_rollback_does_not_consume() -> None:
    store = MemoryReleaseStore()
    writer = object()
    binding = _binding()
    store.consume(writer, binding)
    store.rollback(writer)
    assert store.confirm(object(), binding) == "COMMIT_UNCONFIRMED"
    retry = store.consume(object(), binding)
    assert retry.inserted is True


def test_uncertain_commit_cannot_restore_authority() -> None:
    store = MemoryReleaseStore()
    writer = object()
    binding = _binding()
    store.consume(writer, binding)
    assert store.confirm(object(), binding) == "COMMIT_UNCONFIRMED"


def test_restart_cannot_restore_consumed_authority() -> None:
    store = MemoryReleaseStore()
    writer = object()
    binding = _binding()
    store.consume(writer, binding)
    store.commit(writer)
    restarted = store
    replay = restarted.consume(object(), binding)
    assert replay.reason == "OPERATIONAL_RELEASE_REPLAYED"
    assert restarted.confirm(object(), binding) == "RELEASE_CONSUMED"


def test_campaign_capacity_blocks_new_admission_on_replay() -> None:
    assert campaign_capacity_blocks_new_admission(8) is True
    assert campaign_capacity_blocks_new_admission(7) is False


def test_sql_helpers_require_complete_binding() -> None:
    with pytest.raises(GrantError) as caught:
        consume_release(object(), _binding(release_id=""))
    assert caught.value.reason == "RELEASE_BINDING_INCOMPLETE"
    assert release_record_key("release-bound-1").startswith("v1:paper_release:")
    stored = _binding().document()
    assert classify_stored_binding(stored, _binding()) == "OPERATIONAL_RELEASE_REPLAYED"
    assert callable(confirm_release)


def test_runtime_target_is_application_role_and_connection_stays_closed() -> None:
    target = runtime_target()
    assert target["database"] == "swingtrade_receipt_dev"
    assert target["role"] == "swingtrade_app"
    with pytest.raises(GrantError) as caught:
        open_runtime_application_connection()
    assert caught.value.reason == "RUNTIME_ROLE_UNCERTIFIED"


def test_lifecycle_consumes_release_once_then_replays_without_second_post() -> None:
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)
    transport = SyntheticPaperTransport(_ack)
    first = run_lifecycle(
        _order(),
        _session(),
        _observed(),
        ledger,
        now=_NOW,
        open_writer=links.open,
        open_reader=links.open,
        commit=links.commit,
        close=links.close,
        synthetic=transport,
        release_id="release-bound-1",
        release_store=store,
    )
    assert first.reason == "ACKNOWLEDGED"
    assert first.submit_calls == 1
    assert len(transport.calls) == 1
    intent, _identity, _broker = identities(_order(), observed_at=_NOW)
    binding = ReleaseBinding(
        release_id="release-bound-1",
        environment=AUTHORIZED_ENVIRONMENT,
        account_namespace=intent.account_namespace,
        campaign_id=intent.campaign_id,
        instruction_id=_order().instruction_id,
        economic_digest=economic_identity(_order()),
        intent_id=intent.intent_id,
        client_order_id=intent.client_order_id,
        attempt_id="unused",
    )
    stored = store.rows[release_record_key("release-bound-1")]
    assert stored["intent_id"] == intent.intent_id
    assert stored["economic_digest"] == economic_identity(_order())
    assert stored["economic_digest"] != first.digest
    replay = run_lifecycle(
        _order(),
        _session(),
        _observed(),
        ledger,
        now=_NOW,
        open_writer=links.open,
        open_reader=links.open,
        commit=links.commit,
        close=links.close,
        synthetic=transport,
        release_id="release-bound-1",
        release_store=store,
    )
    assert replay.reason == "ECONOMIC_REPLAY"
    assert replay.submit_calls == 0
    assert len(transport.calls) == 1
    del binding


def test_unknown_ack_and_fill_do_not_submit_again() -> None:
    for status, expected in (
        ("accepted", "ACKNOWLEDGED"),
        ("filled", "FILL"),
    ):
        ledger = MemoryLedger()
        store = MemoryReleaseStore()
        links = Connections(ledger)
        transport = SyntheticPaperTransport(
            lambda request, current=status: {
                "status": current,
                "client_order_id": request["client_order_id"],
                "symbol": "AAPL",
                "id": "paper-rel-2",
                "filled_qty": "1" if current == "filled" else "0",
            }
        )
        first = run_lifecycle(
            _order(),
            _session(),
            _observed(),
            ledger,
            now=_NOW,
            open_writer=links.open,
            open_reader=links.open,
            commit=links.commit,
            close=links.close,
            synthetic=transport,
            release_id="release-status-1",
            release_store=store,
        )
        assert first.reason == expected
        second = run_lifecycle(
            _order(),
            _session(),
            _observed(),
            ledger,
            now=_NOW,
            open_writer=links.open,
            open_reader=links.open,
            commit=links.commit,
            close=links.close,
            synthetic=transport,
            prior_outcome=first.outcome,
            release_id="release-status-1",
            release_store=store,
        )
        assert second.submit_calls == 0
        assert len(transport.calls) == 1


def test_timeout_unknown_does_not_resubmit() -> None:
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)
    transport = SyntheticPaperTransport(_ack, fault="timeout")
    first = run_lifecycle(
        _order(),
        _session(),
        _observed(),
        ledger,
        now=_NOW,
        open_writer=links.open,
        open_reader=links.open,
        commit=links.commit,
        close=links.close,
        synthetic=transport,
        release_id="release-unknown-1",
        release_store=store,
    )
    assert first.outcome == "UNKNOWN"
    assert first.submit_calls == 1
    second = run_lifecycle(
        _order(),
        _session(),
        _observed(),
        ledger,
        now=_NOW,
        open_writer=links.open,
        open_reader=links.open,
        commit=links.commit,
        close=links.close,
        synthetic=transport,
        prior_outcome="UNKNOWN",
        release_id="release-unknown-1",
        release_store=store,
    )
    assert second.reason == "AMBIGUOUS_RESULT_NO_RESUBMIT"
    assert second.submit_calls == 0
    assert len(transport.calls) == 1


def test_release_cannot_authorize_two_tracks() -> None:
    store = MemoryReleaseStore()
    writer = object()
    first = _binding(instruction_id="direct_aapl_test_a")
    store.consume(writer, first)
    store.commit(writer)
    second = store.consume(
        object(),
        _binding(
            instruction_id="statsedge_track_b",
            intent_id="intent2",
            client_order_id="client2",
        ),
    )
    assert second.inserted is False
    assert second.reason == "RELEASE_INSTRUCTION_MISMATCH"
