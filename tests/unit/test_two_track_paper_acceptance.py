"""Offline Windows runner checks. No broker request and no database."""

from __future__ import annotations

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "two_track_paper_acceptance.ps1"


def _identity() -> tuple[str, str]:
    commit = subprocess.check_output(
        ["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True
    ).strip()
    tree = subprocess.check_output(
        ["git", "-C", str(ROOT), "rev-parse", "HEAD^{tree}"], text=True
    ).strip()
    return commit, tree


def _run(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(SCRIPT),
            *args,
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def test_offline_track_a_and_track_b_are_independent() -> None:
    commit, tree = _identity()
    track_a = _run(
        ["-Mode", "Offline", "-Track", "A", "-ExpectedCommit", commit, "-ExpectedTree", tree]
    )
    track_b = _run(
        ["-Mode", "Offline", "-Track", "B", "-ExpectedCommit", commit, "-ExpectedTree", tree]
    )
    assert track_a.returncode == 2
    assert "TEST_A_OFFLINE_SOURCE_READY" in track_a.stdout
    assert "WRITER_BLOB=" in track_a.stdout
    assert "PRODUCTION_ENTRY=" in track_a.stdout
    assert (
        "CAMPAIGN_ADMISSION_UNCERTIFIED" in track_a.stdout
        or "ATOMIC_CEILING=CERTIFIED" in track_a.stdout
    )
    assert "RELEASE_REPLAY=" in track_a.stdout
    assert "TEST_B" not in track_a.stdout
    assert track_b.returncode == 2
    assert "TEST_B_TECHNICAL_READY_WAITING_AUTHENTIC_INSTRUCTION" in track_b.stdout
    assert "TEST_A_OFFLINE_SOURCE_READY" not in track_b.stdout
    assert "STATSEDGE_EXECUTABLE_HANDOFF_ABSENT" in track_b.stdout


def test_runner_rejects_stale_identity_and_missing_track() -> None:
    commit, tree = _identity()
    stale = _run(
        [
            "-Mode",
            "Offline",
            "-Track",
            "A",
            "-ExpectedCommit",
            "0" * 40,
            "-ExpectedTree",
            tree,
        ]
    )
    missing = _run(["-Mode", "Offline", "-ExpectedCommit", commit, "-ExpectedTree", tree])
    assert stale.returncode == 1
    assert "SOURCE_IDENTITY_MISMATCH" in stale.stdout
    assert missing.returncode == 1
    assert "TRACK_SELECTION_REQUIRED" in missing.stdout


def test_operational_mode_rejects_candidate_as_canonical_release() -> None:
    commit, tree = _identity()
    result = _run(
        [
            "-Mode",
            "Operational",
            "-Track",
            "A",
            "-ExpectedCommit",
            commit,
            "-ExpectedTree",
            tree,
            "-CanonicalCommit",
            commit,
            "-CanonicalTree",
            tree,
            "-InstructionId",
            "direct_aapl_test_a",
            "-LimitPrice",
            "10",
            "-AuditId",
            "audit-a",
            "-SessionId",
            "sess",
            "-ObservedAt",
            "2026-12-21T15:00:00Z",
            "-PostgresEvidence",
            "NOT_RUN",
            "-ApplicationRoleEvidence",
            "NOT_RUN",
            "-OperationalRelease",
            "DENIED",
        ]
    )
    assert result.returncode == 1
    assert (
        "CANONICAL_IDENTITY_MISMATCH" in result.stdout
        or "CANDIDATE_IS_NOT_CANONICAL_RELEASE" in result.stdout
        or "CANONICAL_INTEGRATION_REQUIRED" in result.stdout
    )


def test_operational_mode_rejects_fabricated_release() -> None:
    commit, tree = _identity()
    main = subprocess.check_output(
        ["git", "-C", str(ROOT), "rev-parse", "origin/main"], text=True
    ).strip()
    main_tree = subprocess.check_output(
        ["git", "-C", str(ROOT), "rev-parse", "origin/main^{tree}"], text=True
    ).strip()
    result = _run(
        [
            "-Mode",
            "Operational",
            "-Track",
            "A",
            "-ExpectedCommit",
            commit,
            "-ExpectedTree",
            tree,
            "-CanonicalCommit",
            main,
            "-CanonicalTree",
            main_tree,
            "-InstructionId",
            "direct_aapl_test_a",
            "-LimitPrice",
            "10",
            "-AuditId",
            "audit-a",
            "-SessionId",
            "sess",
            "-ObservedAt",
            "2026-12-21T15:00:00Z",
            "-PostgresEvidence",
            "PASS",
            "-ApplicationRoleEvidence",
            "CERTIFIED",
            "-OperationalRelease",
            "RELEASED",
        ]
    )
    assert result.returncode == 1
    assert "CANDIDATE_IS_NOT_CANONICAL_RELEASE" in result.stdout
