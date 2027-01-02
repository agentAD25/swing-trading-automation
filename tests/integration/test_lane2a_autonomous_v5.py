"""Durable v5 proofs for autonomous lifecycle boundaries. Disposable PostgreSQL only."""

from __future__ import annotations

from decimal import Decimal

import pytest
from swingtrade.lane4a.errors import (
    TradeCompletionDurabilityConflict,
    TradeCompletionDurabilityRejected,
)

from swingtrade.alpaca_paper_campaign import LIVE_HOST
from swingtrade.lane2a.authority import CURRENT_PRODUCTION_GRANT
from swingtrade.lane2a.autonomous import (
    production_autonomous_route_enabled,
    run_autonomous_protected_lifecycle,
)
from swingtrade.lane2a.broker import SyntheticLane2ABroker
from swingtrade.lane2a.errors import Lane2ARejected
from swingtrade.lane2a.lane4a_consumer import Lane4ADurabilityAdapter
from swingtrade.lane2a.lifecycle import run_approved_trade_lifecycle
from tests.integration.lane2a_v5_support import (
    NOW,
    admit_fixture,
    binding,
    bound_handoff,
    engine,
    prepare,
    seed_approved,
    stored_admission,
    truncate_lane4a,
)
from tests.unit.lane2a_support import engineering_grant


@pytest.fixture(scope="module")
def pg_engine():
    eng = engine()
    prepare(eng)
    yield eng
    eng.dispose()


@pytest.fixture(autouse=True)
def _isolate_rows(pg_engine):
    truncate_lane4a(pg_engine)
    yield


def _adapter(pg_engine) -> Lane4ADurabilityAdapter:
    return Lane4ADurabilityAdapter(
        pg_engine,
        binding=binding(),
        lease_owner="lane2a-consumer",
        now=lambda: NOW,
    )


def _grant(**overrides: object):
    values: dict[str, object] = {
        "grant_id": "CURRENT_AAPL_BUY_1_LIMIT_DAY",
        "max_notional": Decimal("500"),
    }
    values.update(overrides)
    return engineering_grant(**values)


def test_10_fresh_adapter_restart_does_not_resubmit(pg_engine) -> None:
    handoff = bound_handoff(pg_engine, "auto00010")
    adapter = _adapter(pg_engine)
    broker = SyntheticLane2ABroker()
    first = run_approved_trade_lifecycle(
        handoff,
        now=NOW,
        durability=adapter,
        broker=broker,
        grant=_grant(),
    )
    calls = len(broker.calls)
    fresh = _adapter(pg_engine)
    recovered = fresh.recover_durable(handoff.source_instruction_id)
    replay = run_approved_trade_lifecycle(
        handoff,
        now=NOW,
        durability=fresh,
        broker=broker,
        grant=_grant(),
    )
    assert first.client_order_id == recovered.client_order_id
    assert replay.resubmit_permitted is False
    assert len(broker.calls) == calls


def test_11_unknown_v5_submission_does_not_resubmit(pg_engine) -> None:
    handoff = bound_handoff(pg_engine, "auto00011")
    adapter = _adapter(pg_engine)
    broker = SyntheticLane2ABroker(fault="unknown")
    unknown = run_approved_trade_lifecycle(
        handoff,
        now=NOW,
        durability=adapter,
        broker=broker,
        grant=_grant(),
    )
    assert unknown.entry_state == "UNKNOWN"
    calls = len(broker.calls)
    replay = run_approved_trade_lifecycle(
        handoff,
        now=NOW,
        durability=_adapter(pg_engine),
        broker=broker,
        grant=_grant(),
    )
    assert replay.resubmit_permitted is False
    assert len(broker.calls) == calls


def test_12_duplicate_release_does_not_create_admission(pg_engine) -> None:
    handoff = bound_handoff(pg_engine, "auto00012")
    adapter = _adapter(pg_engine)
    first = adapter.require_admitted_handoff(handoff)
    replay = adapter.require_admitted_handoff(handoff)
    assert first.admission_id == replay.admission_id
    stored = stored_admission(pg_engine, handoff.approval_request_id)
    assert stored is not None
    assert stored["handoff_id"] == handoff.durable_admission_id


def test_13_campaign_ceiling_exhaustion_does_not_admit(pg_engine) -> None:
    suffixes = ("auto00013a", "auto00013b", "auto00013c")
    for suffix in suffixes:
        bound_handoff(pg_engine, suffix)
    with pg_engine.begin() as connection:
        request = seed_approved(connection, "auto00013d")
    with pytest.raises(
        (TradeCompletionDurabilityRejected, TradeCompletionDurabilityConflict)
    ) as caught:
        admit_fixture(pg_engine, request, "auto00013d")
    assert caught.value.code in {"ADMISSION_REJECTED", "ADMISSION_CONFLICT"}
    assert stored_admission(pg_engine, request) is None
    missing = bound_handoff(pg_engine, "auto00013e", admit=False)
    broker = SyntheticLane2ABroker()
    with pytest.raises(Lane2ARejected) as denied:
        run_approved_trade_lifecycle(
            missing,
            now=NOW,
            durability=_adapter(pg_engine),
            broker=broker,
            grant=_grant(),
        )
    assert denied.value.reason == "DURABLE_ADMISSION_REQUIRED"
    assert broker.calls == []


def test_14_existing_admission_absent(pg_engine) -> None:
    handoff = bound_handoff(pg_engine, "auto00014", admit=False)
    broker = SyntheticLane2ABroker()
    with pytest.raises(Lane2ARejected) as caught:
        run_approved_trade_lifecycle(
            handoff,
            now=NOW,
            durability=_adapter(pg_engine),
            broker=broker,
            grant=_grant(),
        )
    assert caught.value.reason == "DURABLE_ADMISSION_REQUIRED"
    assert stored_admission(pg_engine, handoff.approval_request_id) is None
    assert broker.calls == []


def test_16_wrong_account_fails_closed(pg_engine) -> None:
    from dataclasses import replace

    from swingtrade.lane2a.contract import lane3a_economics_digest

    handoff = bound_handoff(pg_engine, "auto00016")
    adapter = _adapter(pg_engine)
    broker = SyntheticLane2ABroker()
    wrong = replace(handoff, account_id="other_account")
    wrong = replace(wrong, upstream_approval_digest=lane3a_economics_digest(wrong))
    with pytest.raises(Lane2ARejected) as caught:
        run_approved_trade_lifecycle(
            wrong,
            now=NOW,
            durability=adapter,
            broker=broker,
            grant=_grant(),
        )
    assert caught.value.reason in {
        "ACCOUNT_IDENTITY_MISMATCH",
        "CAMPAIGN_IDENTITY_REQUIRED",
        "APPROVAL_REVISION_CONFLICT",
    }
    assert broker.calls == []


def test_17_protected_v5_admission_and_grant_remain_closed(pg_engine) -> None:
    handoff = bound_handoff(pg_engine, "auto00017", protected=True, admit=False)
    with pytest.raises(TradeCompletionDurabilityRejected) as caught:
        admit_fixture(pg_engine, handoff.approval_request_id, "auto00017")
    assert caught.value.code == "PROTECTION_UNSUPPORTED"
    broker = SyntheticLane2ABroker()
    with pytest.raises(Lane2ARejected) as denied:
        run_autonomous_protected_lifecycle(
            handoff,
            now=NOW,
            durability=_adapter(pg_engine),
            broker=broker,
            grant=CURRENT_PRODUCTION_GRANT,
        )
    assert denied.value.reason in {
        "PROTECTIVE_EXIT_UNAUTHORIZED",
        "DURABLE_ADMISSION_REQUIRED",
    }
    assert broker.calls == []
    assert production_autonomous_route_enabled() is False


def test_18_live_denied_on_v5_path(pg_engine) -> None:
    handoff = bound_handoff(pg_engine, "auto00018")
    from dataclasses import replace

    live = replace(handoff, host=LIVE_HOST)
    broker = SyntheticLane2ABroker()
    with pytest.raises(Lane2ARejected) as caught:
        run_approved_trade_lifecycle(
            live,
            now=NOW,
            durability=_adapter(pg_engine),
            broker=broker,
            grant=_grant(),
        )
    assert caught.value.reason in {
        "LIVE_HOST_DENIED",
        "HOST_DENIED",
        "APPROVAL_REVISION_CONFLICT",
        "ECONOMICS_MISMATCH",
    }
    assert broker.calls == []
