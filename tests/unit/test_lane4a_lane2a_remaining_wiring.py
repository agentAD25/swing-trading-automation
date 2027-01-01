"""Read-only Lane 2A adapter compatibility against the Lane 4A successor.

The certified Lane 2A consumer remains pinned to v5. Current Lane 2A
still pins v7. Combined adapter execution is remaining Lane 2A-owned wiring.
"""

from __future__ import annotations

from pathlib import Path

from swingtrade.lane4a.consumer import consumer_contract
from swingtrade.lane4a.types import CONTRACT_VERSION

ROOT = Path(__file__).resolve().parents[2]


def test_successor_contract_is_v8_and_submission_denied() -> None:
    contract = consumer_contract()
    assert CONTRACT_VERSION == "lane4a.trade_completion.8"
    assert contract.contract_version == CONTRACT_VERSION
    assert contract.authorizes_submission is False


def test_certified_lane2a_adapter_still_pins_v5() -> None:
    certified = Path(r"D:\SwingTrade\lane2a-indep-verify-1291924")
    adapter = (certified / "src" / "swingtrade" / "lane2a" / "lane4a_adapter.py").read_text(
        encoding="utf-8"
    )
    consumer = (certified / "src" / "swingtrade" / "lane2a" / "lane4a_consumer.py").read_text(
        encoding="utf-8"
    )
    assert 'LANE4A_CONTRACT_VERSION = "lane4a.trade_completion.5"' in adapter
    assert "lane4a_broker_order_accounting" in consumer
    assert "RECOVERED_DURABLE_ADMISSION" in consumer
    in_tree = (ROOT / "src" / "swingtrade" / "lane2a" / "lane4a_adapter.py").read_text(
        encoding="utf-8"
    )
    assert 'LANE4A_CONTRACT_VERSION = "lane4a.trade_completion.5"' in in_tree
    successor = Path(r"D:\SwingTrade\lane2a-approved-trade-lifecycle")
    successor_adapter = (
        successor / "src" / "swingtrade" / "lane2a" / "lane4a_adapter.py"
    ).read_text(encoding="utf-8")
    assert 'LANE4A_CONTRACT_VERSION = "lane4a.trade_completion.7"' in successor_adapter
    assert 'LANE4A_CONTRACT_VERSION = "lane4a.trade_completion.8"' not in successor_adapter
