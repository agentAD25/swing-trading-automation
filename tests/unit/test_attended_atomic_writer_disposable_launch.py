"""Disposable attended-launcher run of the atomic-writer suite.

A skip is NOT_RUN. This module never connects to port 5433.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from migrations_dev.attended_app import atomic_campaign_store
from migrations_dev.attended_launcher import launch_allowlisted_suite
from migrations_dev.attended_runtime import open_role_connection
from migrations_dev.env import source_identity
from migrations_dev.plan import APPLICATION_ROLE
from tests.unit.test_attended_campaign_hardening import FakeServices

GRANT = "SWINGTRADE_ATOMIC_WRITER_DISPOSABLE_GRANT"
NOT_RUN = (
    "Disposable attended-launcher PostgreSQL run is NOT_RUN until "
    "SWINGTRADE_ATOMIC_WRITER_DISPOSABLE_GRANT=1"
)


pytestmark = pytest.mark.skipif(os.getenv(GRANT) != "1", reason=NOT_RUN)


def test_attended_launcher_runs_atomic_writer_suite_on_disposable_postgres(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    identity = source_identity()
    if identity is None:
        pytest.skip("SOURCE_NOT_IMMUTABLE")
    sid = os.environ.get("SWINGTRADE_DISPOSABLE_SYSTEM_IDENTIFIER", "")
    if not sid.isdigit():
        pytest.skip("DISPOSABLE_SYSTEM_IDENTIFIER_MISSING")
    monkeypatch.setenv("SWINGTRADE_DISPOSABLE_FIXTURE", "DISPOSABLE_TEST_FIXTURE")
    store = atomic_campaign_store(tmp_path / "atomic-launch")
    monkeypatch.setenv("SWINGTRADE_ATOMIC_CAMPAIGN_DIR", str(store.directory))
    assert store.initialize(source_commit=identity[0], source_tree=identity[1]) is None
    outcome = launch_allowlisted_suite(
        store,
        invocation_id="atomic-disposable-1",
        entry="lane4_atomic_campaign_writer",
        role=APPLICATION_ROLE,
        source_commit=identity[0],
        source_tree=identity[1],
        app_password="trust-fixture",
        services=FakeServices(dedicated=("Running", "Manual")),  # type: ignore[arg-type]
        connect=open_role_connection,
    )
    assert outcome == "PASSED"
    snapshot = store.snapshot()
    assert snapshot is not None
    assert snapshot["allocated_runs"] == 1
    replay = launch_allowlisted_suite(
        store,
        invocation_id="atomic-disposable-1",
        entry="lane4_atomic_campaign_writer",
        role=APPLICATION_ROLE,
        source_commit=identity[0],
        source_tree=identity[1],
        app_password="trust-fixture",
        services=FakeServices(dedicated=("Running", "Manual")),  # type: ignore[arg-type]
        connect=open_role_connection,
    )
    assert replay == "INVOCATION_REPLAY_REJECTED"
