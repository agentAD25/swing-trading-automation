"""Lane 2A typed mapping against the observed Lane 4A consumer contract.

These tests inspect published Lane 4A source read-only. They do not import
Lane 4A into the Lane 2A runtime, open PostgreSQL, or submit a broker order.
The recorded observed commit is attested by exact object identity. A later
moving branch head is recorded separately and is not treated as a finalized
certified source.
"""

from __future__ import annotations

import ast
import subprocess
from decimal import Decimal
from pathlib import Path

import pytest

from swingtrade.lane2a.accounting import PositionAccounting
from swingtrade.lane2a.errors import Lane2ARejected
from swingtrade.lane2a.lane4a_adapter import (
    LANE4A_CONTRACT_VERSION,
    LANE4A_HISTORICAL_V4_COMMIT,
    LANE4A_HISTORICAL_V4_TREE,
    LANE4A_INDEPENDENT_CERTIFICATION,
    LANE4A_OBSERVED_COMMIT,
    LANE4A_OBSERVED_TREE,
    REQUIRED_CONSUMER_SIGNATURE_TOKENS,
    REQUIRED_LANE4A_APIS,
    fill_event_identity,
    inspect_published_contract,
    map_durability_port_method,
    map_fill_event,
    require_exit_reservation_identity,
    require_native_oco_evidence,
    require_release_observation,
)

_REPO_ROOT = Path(__file__).resolve().parents[2]
_ACCOUNT = "d" * 64


def _git(*args: str) -> str:
    completed = subprocess.run(
        ["git", *args],
        cwd=str(_REPO_ROOT),
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr
    return completed.stdout.strip()


def _published(path: str) -> str:
    return _git("show", f"{LANE4A_OBSERVED_COMMIT}:{path}")


def _function_args(source: str) -> dict[str, set[str]]:
    tree = ast.parse(source)
    found: dict[str, set[str]] = {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            names = {arg.arg for arg in node.args.args}
            names.update(arg.arg for arg in node.args.kwonlyargs)
            found[node.name] = names
    return found


def test_observed_lane4a_published_identity_is_attested() -> None:
    tree = _git("rev-parse", f"{LANE4A_OBSERVED_COMMIT}^{{tree}}")
    v4_tree = _git("rev-parse", f"{LANE4A_HISTORICAL_V4_COMMIT}^{{tree}}")
    current_head = _git("rev-parse", "origin/cursor/db-lane4a-trade-completion-durability")
    assert tree == LANE4A_OBSERVED_TREE
    assert v4_tree == LANE4A_HISTORICAL_V4_TREE
    types_src = _published("src/swingtrade/lane4a/types.py")
    assert 'CONTRACT_VERSION = "lane4a.trade_completion.8"' in types_src
    current = _published("docs/CURRENT_STATE.md").splitlines()[1]
    assert "Independent exact-tree verification of this descendant is not claimed" in current
    v5_types = _git(
        "show",
        "d047a300a5b57b27b9e8938143351689a4d3ddb8:src/swingtrade/lane4a/types.py",
    )
    assert 'CONTRACT_VERSION = "lane4a.trade_completion.5"' in v5_types
    v4_types = _git("show", f"{LANE4A_HISTORICAL_V4_COMMIT}:src/swingtrade/lane4a/types.py")
    assert 'CONTRACT_VERSION = "lane4a.trade_completion.4"' in v4_types
    assert current_head != ""


def test_published_consumer_signatures_match_adapter() -> None:
    consumer = _published("src/swingtrade/lane4a/consumer.py")
    functions = _function_args(consumer)
    for name in REQUIRED_LANE4A_APIS:
        assert name in functions
    for name, tokens in REQUIRED_CONSUMER_SIGNATURE_TOKENS.items():
        for token in tokens:
            assert token in functions[name]
    snapshot = inspect_published_contract()
    assert snapshot.contract_version == LANE4A_CONTRACT_VERSION
    assert snapshot.published_commit == LANE4A_OBSERVED_COMMIT
    assert snapshot.published_tree == LANE4A_OBSERVED_TREE
    assert snapshot.authorizes_submission is False
    assert snapshot.production_adapter_wired is False
    assert snapshot.independent_certification == LANE4A_INDEPENDENT_CERTIFICATION
    assert snapshot.missing_accounting_fields == ()
    assert all("v4 successor" not in item for item in snapshot.remaining_dependencies)
    assert "persist_native_oco_evidence" in snapshot.required_apis
    assert map_durability_port_method("restart_view") == (
        "reconstruct_fresh_process_lifecycle_view",
        "read_per_order_accounting",
    )
    assert "require_existing_admission" in snapshot.required_apis
    assert "persist_native_oco_evidence" in map_durability_port_method("record_exit_intent")


def test_lane2a_runtime_does_not_import_lane4a() -> None:
    runtime_root = _REPO_ROOT / "src" / "swingtrade"
    for path in runtime_root.rglob("*.py"):
        if "lane2a" in path.parts or "lane4a" in path.parts:
            continue
        text = path.read_text(encoding="utf-8")
        assert "swingtrade.lane4a" not in text
        if path.name == "alpaca_paper_production_runtime.py":
            assert "run_approved_trade_lifecycle" not in text
            continue
        assert "swingtrade.lane2a" not in text
    adapter = (_REPO_ROOT / "src" / "swingtrade" / "lane2a" / "lane4a_adapter.py").read_text(
        encoding="utf-8"
    )
    consumer = (_REPO_ROOT / "src" / "swingtrade" / "lane2a" / "lane4a_consumer.py").read_text(
        encoding="utf-8"
    )
    assert "import swingtrade.lane4a" not in adapter
    assert "from swingtrade.lane4a" not in adapter
    assert "import swingtrade.lane4a" not in consumer
    assert "from swingtrade.lane4a" not in consumer


def test_fill_identity_is_scoped_to_broker_order_and_role() -> None:
    first = fill_event_identity("broker-a", "fill-1", "EXIT")
    second = fill_event_identity("broker-b", "fill-1", "EXIT")
    assert first != second
    mapped = map_fill_event(
        fill_event_id="fill-1",
        broker_order_id="broker-a",
        client_order_id="client-a",
        role="ENTRY",
        cumulative_qty=Decimal("1"),
        account_binding=_ACCOUNT,
    )
    assert mapped.identity == "broker-a|fill-1|ENTRY"
    assert mapped.broker_fill_id == "fill-1"


def test_exit_fill_requires_reservation_bound_to_same_orders() -> None:
    with pytest.raises(Lane2ARejected) as missing:
        map_fill_event(
            fill_event_id="fill-x",
            broker_order_id="broker-x",
            client_order_id="client-x",
            role="EXIT",
            cumulative_qty=Decimal("1"),
            account_binding=_ACCOUNT,
        )
    assert missing.value.reason == "EXIT_RESERVATION_REQUIRED"
    with pytest.raises(Lane2ARejected) as mismatch:
        map_fill_event(
            fill_event_id="fill-x",
            broker_order_id="broker-x",
            client_order_id="client-x",
            role="EXIT",
            cumulative_qty=Decimal("1"),
            account_binding=_ACCOUNT,
            reservation_id="res-1",
            bound_client_order_id="client-other",
            bound_broker_order_id="broker-x",
        )
    assert mismatch.value.reason == "EXIT_ORDER_IDENTITY_MISMATCH"
    mapped = map_fill_event(
        fill_event_id="fill-x",
        broker_order_id="broker-x",
        client_order_id="client-x",
        role="EXIT",
        cumulative_qty=Decimal("1"),
        account_binding=_ACCOUNT,
        reservation_id="res-1",
        bound_client_order_id="client-x",
        bound_broker_order_id="broker-x",
    )
    assert mapped.reservation_id == "res-1"


def test_exit_reservation_release_and_native_oco_require_bound_identities() -> None:
    with pytest.raises(Lane2ARejected) as missing_client:
        require_exit_reservation_identity(client_order_id="")
    assert missing_client.value.reason == "EXIT_ORDER_IDENTITY_REQUIRED"
    with pytest.raises(Lane2ARejected) as missing_obs:
        require_release_observation(None)
    assert missing_obs.value.reason == "RELEASE_EVIDENCE_REQUIRED"
    with pytest.raises(Lane2ARejected) as missing_oco:
        require_native_oco_evidence(
            client_order_id_a="client-a",
            client_order_id_b="client-a",
            broker_order_id_a="broker-a",
            broker_order_id_b="broker-b",
        )
    assert missing_oco.value.reason == "NATIVE_OCO_EVIDENCE_REQUIRED"
    require_exit_reservation_identity(client_order_id="client-x")
    require_release_observation("obs-1")
    require_native_oco_evidence(
        client_order_id_a="client-a",
        client_order_id_b="client-b",
        broker_order_id_a="broker-a",
        broker_order_id_b="broker-b",
    )


def test_oversell_reservation_is_refused() -> None:
    accounting = PositionAccounting(requested_entry_qty=Decimal("1"))
    accounting.apply_entry_fill("entry-1", Decimal("1"))
    accounting.reserve_exit(Decimal("1"))
    with pytest.raises(Lane2ARejected) as caught:
        accounting.reserve_exit(Decimal("1"))
    assert caught.value.reason == "OVERFILL_DENIED"
    with pytest.raises(Lane2ARejected) as overfill:
        accounting.apply_exit_fill("exit-1", Decimal("2"))
    assert overfill.value.reason == "OVERFILL_DENIED"


def test_unfilled_entry_is_not_an_open_position() -> None:
    accounting = PositionAccounting(requested_entry_qty=Decimal("2"))
    accounting.apply_entry_fill("entry-partial", Decimal("1"))
    snapshot = accounting.snapshot()
    assert snapshot["unfilled_entry_qty"] == Decimal("1")
    assert snapshot["open_position"] == Decimal("1")
    empty = PositionAccounting(requested_entry_qty=Decimal("1"))
    assert empty.snapshot()["open_position"] == Decimal("0")
    assert empty.snapshot()["unfilled_entry_qty"] == Decimal("1")


def test_duplicate_fill_replay_has_no_additional_effect() -> None:
    accounting = PositionAccounting(requested_entry_qty=Decimal("1"))
    first = accounting.apply_entry_fill("broker-a|fill-1|ENTRY", Decimal("1"))
    replay = accounting.apply_entry_fill("broker-a|fill-1|ENTRY", Decimal("1"))
    assert first == Decimal("1")
    assert replay == Decimal("0")
    assert accounting.open_position == Decimal("1")
