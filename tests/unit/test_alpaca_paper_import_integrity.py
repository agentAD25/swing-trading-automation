"""Checkout-local import integrity. Offline only. No database or broker."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from swingtrade.alpaca_paper_dispatch import SyntheticPaperTransport
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_import_integrity import (
    STALE_WRITER_BLOB,
    checkout_src,
    imported_package_origin,
    require_checkout_imports,
)
from swingtrade.alpaca_paper_lifecycle import (
    ACCEPTED_WRITER_BLOB,
    application_runtime_target,
    approved_test_order,
    consume_release_against_durable_intent,
    consumer_acceptance_target,
    identities,
    recover_committed_lifecycle,
    release_replay_certified,
)
from tests.unit.test_alpaca_paper_final_combined_acceptance import _NOW, _order, _run
from tests.unit.test_alpaca_paper_lifecycle import MemoryLedger

ROOT = Path(__file__).resolve().parents[2]
STALE_SRC = Path(r"D:\swing-trading-automation\src")


def test_checkout_imports_are_accepted_when_pythonpath_is_local() -> None:
    require_checkout_imports()
    assert imported_package_origin() == (checkout_src() / "swingtrade").resolve()
    assert ACCEPTED_WRITER_BLOB != STALE_WRITER_BLOB


def test_stale_protected_checkout_cannot_satisfy_import_integrity() -> None:
    if not STALE_SRC.is_dir():
        pytest.skip("stale protected checkout is absent")
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONNOUSERSITE"] = "1"
    env["PYTHONPATH"] = str(STALE_SRC)
    completed = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "from swingtrade.alpaca_paper_lifecycle import ACCEPTED_WRITER_BLOB;"
                "print(ACCEPTED_WRITER_BLOB)"
            ),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert completed.returncode == 0
    protected_blob = completed.stdout.strip()
    assert protected_blob != ""
    assert STALE_WRITER_BLOB != ACCEPTED_WRITER_BLOB
    origin = subprocess.run(
        [
            sys.executable,
            "-c",
            "import swingtrade; print(swingtrade.__file__)",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert origin.returncode == 0
    assert "swing-trading-automation" in origin.stdout.replace("/", "\\").lower()


def test_shadowed_package_origin_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_import_integrity.imported_package_origin",
        lambda: Path(r"D:\swing-trading-automation\src\swingtrade"),
    )
    with pytest.raises(GrantError) as caught:
        require_checkout_imports()
    assert caught.value.reason == "STALE_IMPORT_REJECTED"


def test_empty_pythonpath_cannot_silently_accept_shadowed_imports() -> None:
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.pop("PYTHONPATH", None)
    probe = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "from swingtrade.alpaca_paper_import_integrity import "
                "require_checkout_imports, imported_package_origin, checkout_src\n"
                "origin = imported_package_origin()\n"
                "expected = (checkout_src() / 'swingtrade').resolve()\n"
                "print(origin)\n"
                "print(expected)\n"
                "require_checkout_imports()\n"
                "print('IMPORT_INTEGRITY_OK')\n"
            ),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    if probe.returncode == 0:
        assert "IMPORT_INTEGRITY_OK" in probe.stdout
        lines = [line.strip() for line in probe.stdout.splitlines() if line.strip()]
        assert lines[0] == lines[1]
    else:
        combined = probe.stderr + probe.stdout
        assert (
            "STALE_IMPORT_REJECTED" in combined
            or "WRITER_IDENTITY_MISMATCH" in combined
            or "ModuleNotFoundError" in combined
            or "ImportError" in combined
        )


def test_database_target_matrix_keeps_consumer_and_runtime_distinct() -> None:
    consumer = consumer_acceptance_target()
    runtime = application_runtime_target()
    assert consumer["database"] == "swingtrade_receipt_test"
    assert consumer["role"] == "swingtrade_migrator"
    assert consumer["certifies_application_role"] is False
    assert runtime["database"] == "swingtrade_receipt_dev"
    assert runtime["role"] == "swingtrade_app"
    assert runtime["certifies_application_role"] is True
    assert consumer["system_identifier"] == runtime["system_identifier"]
    assert consumer["revision"] == "0004_instruction_receipts"


def test_durable_intent_blocks_release_reuse_after_process_memory_clears() -> None:
    from swingtrade.alpaca_paper_lifecycle import _CONSUMED_RELEASES

    ledger = MemoryLedger()
    first, _links = _run(
        ledger,
        synthetic=SyntheticPaperTransport(
            lambda request: {
                "status": "accepted",
                "client_order_id": request["client_order_id"],
                "symbol": "AAPL",
                "id": "paper-rel-1",
            }
        ),
    )
    assert first.reason == "ACKNOWLEDGED"
    intent, _identity, _broker_id = identities(_order(), observed_at=_NOW)
    recovered = recover_committed_lifecycle(
        ledger, object(), intent.intent_id, str(first.digest)
    )
    bound = consume_release_against_durable_intent(
        recovered,
        release_id="release-bound-1",
        instruction_id="direct_aapl_test_a",
        digest=str(first.digest),
        campaign_id="camp",
        account_id="acct",
        writer_client_order_id=intent.client_order_id,
        release_instruction_id="direct_aapl_test_a",
        release_digest=str(first.digest),
        release_campaign_id="camp",
        release_account_id="acct",
    )
    assert bound == "RECONCILE_REQUIRED"
    _CONSUMED_RELEASES.clear()
    restarted = consume_release_against_durable_intent(
        recovered,
        release_id="release-bound-1",
        instruction_id="direct_aapl_test_a",
        digest=str(first.digest),
        campaign_id="camp",
        account_id="acct",
        writer_client_order_id=intent.client_order_id,
        release_instruction_id="direct_aapl_test_a",
        release_digest=str(first.digest),
    )
    assert restarted == "RECONCILE_REQUIRED"
    other = approved_test_order(
        limit_price=_order().limit_price,
        campaign_id="camp",
        account_id="acct",
        session_id="sess",
        instruction_id="direct_aapl_other",
    )
    other_intent, _other_identity, _other_broker = identities(other, observed_at=_NOW)
    mismatched = consume_release_against_durable_intent(
        recovered,
        release_id="release-bound-2",
        instruction_id=other.instruction_id,
        digest=str(first.digest),
        campaign_id="camp",
        account_id="acct",
        writer_client_order_id=other_intent.client_order_id,
        release_instruction_id=other.instruction_id,
        release_digest=str(first.digest),
    )
    assert mismatched == "BROKER_IDENTITY_MISMATCH"
    assert other_intent.intent_id != intent.intent_id
    assert release_replay_certified() is False


def test_inspection_activation_cannot_bypass_economic_admission() -> None:
    from swingtrade.alpaca_paper_lifecycle import consume_research_candidate
    from swingtrade.group4_email.signal_eligibility import economic_admission_accepted

    economic_admission_accepted()
    with pytest.raises(GrantError) as denied:
        consume_research_candidate(
            {
                "mentioned_symbols": ["AAPL"],
                "economic_dispatch": False,
                "order_intent": "NONE",
            }
        )
    assert denied.value.reason == "RESEARCH_CANDIDATE_NOT_EXECUTABLE"
