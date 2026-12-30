"""Lane 2A contract compatibility checks. Lane 3A runtime is not imported."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import types
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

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

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SRC_ROOT = _REPO_ROOT / "src"
_CONTRACT_FILE = (_SRC_ROOT / "swingtrade" / "lane2a" / "contract.py").resolve()

_ISOLATION_CHILD = r"""
import json
import sys
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

src = Path(sys.argv[1]).resolve()
expected_contract = Path(sys.argv[2]).resolve()
sys.path.insert(0, str(src))

from swingtrade.alpaca_paper_campaign import PAPER_HOST
from swingtrade.lane2a.contract import (
    ApprovedTradeHandoff,
    lane3a_economics_digest,
    validate_handoff,
)
import swingtrade.lane2a.contract as contract_module

now = datetime(2026, 12, 21, 15, 0, tzinfo=UTC)
handoff = ApprovedTradeHandoff(
    schema_version="lane3a.completion.1",
    source_instruction_id="lane2a_aapl_01",
    source_content_digest="a" * 64,
    source_fingerprint="b" * 64,
    completion_revision=1,
    approval_request_id="req-1",
    approval_identity="approval-1",
    approval_receipt_digest="c" * 64,
    approval_expiration=now + timedelta(hours=4),
    campaign_id="camp",
    account_id="acct",
    durable_admission_id="adm-1",
    outbox_delivery_id="out-1",
    instrument="AAPL",
    side="BUY",
    quantity=Decimal("1"),
    entry_order_type="LIMIT",
    entry_limit_price=Decimal("10"),
    time_in_force="DAY",
    entry_valid_until=now + timedelta(hours=3),
    max_notional=Decimal("500"),
    stop_loss_price=None,
    stop_trigger_type=None,
    take_profit_targets=(),
    time_rules=(),
    host=PAPER_HOST,
    economic_authorization_ref="CURRENT_AAPL_BUY_1_LIMIT_DAY",
    broker_idempotency_identity="idem-1",
    entry_eligible=True,
    exit_eligible=True,
    attended_confirmation=True,
    durable_approval=True,
    authenticated=True,
    gmail_callback=False,
    instruction_status="APPROVED_DURABLY_ADMITTED",
)
handoff = replace(handoff, upstream_approval_digest=lane3a_economics_digest(handoff))
admitted = validate_handoff(handoff, now=now)
loaded = sorted(
    name
    for name in sys.modules
    if name == "swingtrade.lane3a" or name.startswith("swingtrade.lane3a.")
)
contract_file = Path(contract_module.__file__).resolve()
print(
    json.dumps(
        {
            "schema_version": admitted.schema_version,
            "contract_file": str(contract_file),
            "expected_contract": str(expected_contract),
            "lane3a_modules": loaded,
            "contract_under_src": str(contract_file).startswith(str(src)),
        }
    )
)
"""


def test_schema_version_is_lane2a_consumer() -> None:
    assert SCHEMA_VERSION == "lane2a.approved_trade.1"
    admitted = validate_handoff(production_handoff(), now=NOW)
    assert admitted.economics_digest()


def _run_fresh_lane2a_isolation_probe() -> dict[str, object]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(_SRC_ROOT)
    completed = subprocess.run(
        [
            sys.executable,
            "-c",
            _ISOLATION_CHILD,
            str(_SRC_ROOT),
            str(_CONTRACT_FILE),
        ],
        check=False,
        capture_output=True,
        text=True,
        cwd=str(_REPO_ROOT),
        env=env,
    )
    assert completed.returncode == 0, completed.stderr
    payload = json.loads(completed.stdout)
    assert isinstance(payload, dict)
    return payload


def test_lane3a_schema_label_is_accepted_without_importing_lane3a() -> None:
    admitted = validate_handoff(production_handoff(schema_version="lane3a.completion.1"), now=NOW)
    assert admitted.schema_version == "lane3a.completion.1"
    payload = _run_fresh_lane2a_isolation_probe()
    assert payload["schema_version"] == "lane3a.completion.1"
    assert payload["lane3a_modules"] == []
    assert Path(str(payload["contract_file"])).resolve() == _CONTRACT_FILE
    assert payload["contract_under_src"] is True


def test_lane3a_isolation_holds_when_parent_session_already_imported_lane3a() -> None:
    sys.modules.setdefault("swingtrade.lane3a", types.ModuleType("swingtrade.lane3a"))
    payload = _run_fresh_lane2a_isolation_probe()
    assert payload["schema_version"] == "lane3a.completion.1"
    assert payload["lane3a_modules"] == []
    assert Path(str(payload["contract_file"])).resolve() == _CONTRACT_FILE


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
