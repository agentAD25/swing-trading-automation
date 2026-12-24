"""Lane 2A contract compatibility checks. Lane 3A runtime is not imported."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest

from swingtrade.lane2a.capability import classify_protection
from swingtrade.lane2a.contract import (
    SCHEMA_VERSION,
    ProfitTarget,
    allocate_target_quantities,
    validate_handoff,
)
from swingtrade.lane2a.errors import Lane2ARejected
from tests.unit.lane2a_support import NOW, production_handoff, protected_handoff


def test_schema_version_is_lane2a_consumer() -> None:
    assert SCHEMA_VERSION == "lane2a.approved_trade.1"
    admitted = validate_handoff(production_handoff(), now=NOW)
    assert admitted.economics_digest()


def test_lane3a_schema_label_is_accepted_without_importing_lane3a() -> None:
    admitted = validate_handoff(production_handoff(schema_version="lane3a.completion.1"), now=NOW)
    assert admitted.schema_version == "lane3a.completion.1"
    import sys

    assert "swingtrade.lane3a" not in sys.modules


def test_missing_durable_admission_rejected() -> None:
    with pytest.raises(Lane2ARejected) as caught:
        validate_handoff(production_handoff(durable_admission_id=""), now=NOW)
    assert caught.value.reason == "DURABLE_ADMISSION_REQUIRED"


def test_native_bracket_selected_for_single_target() -> None:
    plan = classify_protection(protected_handoff())
    assert plan.model == "BRACKET"
    assert plan.native is True
    assert plan.children_after_full_fill is True


def test_multi_target_is_not_native_bracket() -> None:
    item = protected_handoff(
        quantity=Decimal("2"),
        take_profit_targets=(
            ProfitTarget(rank=1, price=Decimal("12"), quantity=Decimal("1"), percent=None),
            ProfitTarget(rank=2, price=Decimal("13"), quantity=Decimal("1"), percent=None),
        ),
    )
    plan = classify_protection(item)
    assert plan.model == "SEQUENTIAL_OCO_AFTER_FILL"
    assert plan.native is False
    allocated = allocate_target_quantities(item.quantity, item.take_profit_targets)
    assert allocated == (Decimal("1"), Decimal("1"))


def test_percent_allocation_must_round_to_whole_shares() -> None:
    item = protected_handoff(
        take_profit_targets=(
            ProfitTarget(rank=1, price=Decimal("12"), quantity=None, percent=Decimal("50")),
        )
    )
    with pytest.raises(Lane2ARejected) as caught:
        allocate_target_quantities(item.quantity, item.take_profit_targets)
    assert caught.value.reason == "TARGET_ROUNDING_UNRESOLVED"


def test_unauthenticated_handoff_rejected() -> None:
    with pytest.raises(Lane2ARejected) as caught:
        validate_handoff(production_handoff(authenticated=False), now=NOW)
    assert caught.value.reason == "INSTRUCTION_UNAUTHENTICATED"


def test_entry_expiry_rejected() -> None:
    with pytest.raises(Lane2ARejected) as caught:
        validate_handoff(production_handoff(entry_valid_until=NOW - timedelta(seconds=1)), now=NOW)
    assert caught.value.reason == "ENTRY_EXPIRED"
