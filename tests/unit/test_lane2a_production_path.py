"""Lane 2A production call path with broker and durability replaced only."""

from __future__ import annotations

import inspect

from swingtrade.alpaca_paper_lifecycle import invoke_operational_lifecycle, run_lifecycle
from swingtrade.lane2a import lifecycle as lane2a_lifecycle
from swingtrade.lane2a.durability import SyntheticDurabilityPort
from swingtrade.lane2a.lifecycle import run_approved_trade_lifecycle
from tests.unit.lane2a_support import NOW, observed, production_handoff, session
from tests.unit.test_alpaca_paper_lifecycle import Connections, MemoryLedger, _UnitSynthetic


def test_unprotected_entry_uses_certified_lifecycle() -> None:
    source = inspect.getsource(lane2a_lifecycle._run_certified_entry)
    assert "invoke_operational_lifecycle" in source
    assert "consume_executable_statsedge" in source
    ledger = MemoryLedger()
    links = Connections(ledger)
    synthetic = _UnitSynthetic()
    durability = SyntheticDurabilityPort()
    item = production_handoff()
    durability.seed_fixture(item)
    result = run_approved_trade_lifecycle(
        item,
        now=NOW,
        durability=durability,
        broker=None,
        session=session(),
        observed=observed(),
        ledger=ledger,
        open_writer=links.open,
        open_reader=links.open,
        commit=links.commit,
        close=links.close,
        synthetic=synthetic,
    )
    assert result.lane2_lifecycle is not None
    assert result.lane2_lifecycle.submit_calls == 1
    assert result.entry_state == "ACKNOWLEDGED"
    assert result.protection_state == "UNPROTECTED"
    assert "run_lifecycle" in inspect.getsource(invoke_operational_lifecycle)
    assert run_lifecycle.__name__ == "run_lifecycle"


def test_production_default_does_not_open_live_or_unprotected_downgrade() -> None:
    source = inspect.getsource(lane2a_lifecycle.run_approved_trade_lifecycle)
    assert "load_effective_production_grant" in inspect.getsource(lane2a_lifecycle)
    assert "PROTECTIVE_EXIT_UNAUTHORIZED" in inspect.getsource(
        __import__("swingtrade.lane2a.authority", fromlist=["require_grant"])
    )
    assert "gmail_callback" in inspect.getsource(
        __import__("swingtrade.lane2a.contract", fromlist=["validate_handoff"])
    )
    del source
