"""Attended certification continuation and pytest stdin credential tests."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from migrations_dev.attended_campaign import CampaignStore
from migrations_dev.attended_launcher import child_environment

ROOT = Path(__file__).resolve().parents[2]
LAUNCHER = ROOT / "migrations_dev" / "attended_launcher.py"
RUNNER = ROOT / "tests" / "unit" / "attended_dev_bootstrap_windows.py"
APP = ROOT / "migrations_dev" / "attended_app.py"
COMMIT = "a" * 40
TREE = "b" * 40


def test_real_launcher_disables_pytest_capture_for_stdin() -> None:
    source = LAUNCHER.read_text(encoding="utf-8")
    assert "--capture=no" in source
    assert "input=(app_password" in source
    assert "SWINGTRADE_APP_PASSWORD_STDIN" in source
    command_block = source.split("sys.executable")[1].split("check=False")[0]
    assert "app_password" not in command_block
    child = child_environment("run-stdin", real_acceptance=True)
    assert "SWINGTRADE_APP_PASSWORD" not in child
    assert child["SWINGTRADE_APP_PASSWORD_STDIN"] == "1"


def test_pytest_capture_no_reads_stdin_without_echo(tmp_path: Path) -> None:
    probe = tmp_path / "test_stdin_probe.py"
    probe.write_text(
        "import os, sys\n"
        "def test_read_stdin():\n"
        "    assert os.environ.get('SWINGTRADE_APP_PASSWORD_STDIN') == '1'\n"
        "    line = sys.stdin.readline()\n"
        "    assert line.strip() == 'synthetic-secret'\n",
        encoding="utf-8",
        newline="\n",
    )
    env = os.environ.copy()
    env["SWINGTRADE_APP_PASSWORD_STDIN"] = "1"
    captured = subprocess.run(
        [sys.executable, "-m", "pytest", "--override-ini=addopts=", "-q", str(probe)],
        input="synthetic-secret\n",
        text=True,
        capture_output=True,
        env=env,
        cwd=str(ROOT),
        check=False,
    )
    captured_text = (captured.stdout or "") + (captured.stderr or "")
    assert captured.returncode != 0
    assert "reading from stdin while output is captured" in captured_text
    assert "synthetic-secret" not in captured_text
    allowed = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "--override-ini=addopts=",
            "-q",
            "--capture=no",
            str(probe),
        ],
        input="synthetic-secret\n",
        text=True,
        capture_output=True,
        env=env,
        cwd=str(ROOT),
        check=False,
    )
    allowed_text = (allowed.stdout or "") + (allowed.stderr or "")
    assert allowed.returncode == 0
    assert "synthetic-secret" not in allowed_text


def test_certify_runner_never_migrates_or_resets_campaign() -> None:
    source = RUNNER.read_text(encoding="utf-8")
    certify = source.split("def run_certify")[1].split("def run_sit")[0]
    assert "execute_production_bootstrap" not in certify
    assert "_run_alembic_upgrade" not in certify
    assert "recover_unchanged_campaign" not in certify
    assert "repair_committed_schema" not in certify
    assert "inspect_failed_campaign" in certify
    assert "SCHEMA_COMPLETE_VERIFIED" in certify
    assert "CERTIFICATION_COMPLETE" in source
    assert "application_password" in APP.read_text(encoding="utf-8")


def test_entry_passed_requires_durable_success(tmp_path: Path) -> None:
    store = CampaignStore(tmp_path)
    assert store.initialize(source_commit=COMMIT, source_tree=TREE) is None
    reserved = store.reserve(
        invocation_id="sit-app-failed",
        entry="lane4_app_role_certification",
        role="swingtrade_app",
        source_commit=COMMIT,
        source_tree=TREE,
        command_text="lane4_app_role_certification",
    )
    assert reserved is None
    assert store.finish("sit-app-failed", "FAILED") is None
    assert store.entry_passed("lane4_app_role_certification") is False
    replay = store.reserve(
        invocation_id="sit-app-failed",
        entry="lane4_app_role_certification",
        role="swingtrade_app",
        source_commit=COMMIT,
        source_tree=TREE,
        command_text="lane4_app_role_certification",
    )
    assert replay == "INVOCATION_REPLAY_REJECTED"
    reserved = store.reserve(
        invocation_id="certify-app-1",
        entry="lane4_app_role_certification",
        role="swingtrade_app",
        source_commit=COMMIT,
        source_tree=TREE,
        command_text="lane4_app_role_certification",
    )
    assert reserved is None
    assert store.finish("certify-app-1", "PASSED") is None
    assert store.entry_passed("lane4_app_role_certification") is True
    assert store.entry_passed("lane2_lane4_combined_persistence") is False
