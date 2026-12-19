"""Handoff text must match the accepted PAPER writer. No database socket."""

from __future__ import annotations

import inspect
from pathlib import Path

from swingtrade.execution_ledger_paper import (
    PaperIntent,
    PaperLifecycle,
    record_paper_outcome,
    recover_paper_lifecycle,
)

ROOT = Path(__file__).resolve().parents[2]
HANDOFF = ROOT / "docs" / "lane4" / "lane2_paper_writer_handoff.md"
WRITER = ROOT / "src" / "swingtrade" / "execution_ledger_paper.py"
WRITER_COMMIT = "9708acde9824343bbc823d28dc12fe40854e49d6"
WRITER_BLOB = "3f416c3945e72d12334bb8827e6a4f5a36a61b41"


def test_handoff_matches_writer_interfaces_and_capabilities() -> None:
    handoff = HANDOFF.read_text(encoding="utf-8")
    source = WRITER.read_text(encoding="utf-8")
    signature = inspect.signature(record_paper_outcome)
    recover = inspect.signature(recover_paper_lifecycle)
    fields = PaperIntent.__dataclass_fields__
    lifecycle = PaperLifecycle.__dataclass_fields__

    assert WRITER_COMMIT in handoff
    assert WRITER_BLOB in handoff
    assert "recover_paper_lifecycle" in handoff
    assert recover.parameters.keys() == {"connection", "intent_id", "digest"}
    assert "PaperLifecycle" in handoff
    assert "restart_class" in lifecycle
    assert "TERMINAL" in handoff
    assert "RECONCILE" in handoff
    assert "LOCAL_REPLAY" in handoff
    assert set(signature.parameters) >= {
        "connection",
        "intent_id",
        "outcome",
        "event_id",
        "fill_quantity",
        "broker_order_id",
        "broker_status",
        "observed_at",
    }
    assert "broker_order_id" in handoff
    assert "broker_status" in handoff
    assert "observed_at" in handoff
    assert "partially_filled" in handoff
    assert "order_type" in fields
    assert "time_in_force" in fields
    assert "source_fingerprint" in fields
    assert "source_fingerprint" in handoff
    assert 'outcome not in {"UNKNOWN", "ACKNOWLEDGED", "REJECTED", "FILL"}' in source
    assert "REJECTED" in handoff
    assert "cumulative" in handoff
    assert "Supersedes:" in handoff
    assert "7a0ec2b0f3d61e3f9a6d80b319a03eb31917a070" in handoff


def test_handoff_does_not_repeat_superseded_false_claims() -> None:
    handoff = HANDOFF.read_text(encoding="utf-8")
    forbidden = (
        "recover_paper_lifecycle` is not a function",
        "recover_paper_lifecycle is absent",
        "REJECTED` is not a stored PAPER outcome",
        "REJECTED is not a stored PAPER outcome",
        "Passing\n`REJECTED` raises `LedgerRejected`",
        'record_paper_outcome(..., "REJECTED")` raises `LedgerRejected`',
        "does not advance a partial fill to a later full fill",
        "Test B, authenticated StatsEdge",
    )
    for claim in forbidden:
        assert claim not in handoff
    assert "synthetic" in handoff.lower()
    assert "not Operator-approved" in handoff
    assert "not an authenticated StatsEdge instruction" in handoff
    assert "Test B, synthetic independent identity" in handoff
    assert "Fill fixture, synthetic quantity `Decimal(\"2\")`" in handoff
    assert "intent_paper_f001" in handoff
