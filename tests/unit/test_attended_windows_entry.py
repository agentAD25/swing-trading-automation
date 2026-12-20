"""Windows Operator entry import-path tests. No PostgreSQL connection."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PS1 = ROOT / "tests" / "unit" / "attended_bootstrap_operator.ps1"
RUNNER = ROOT / "tests" / "unit" / "attended_dev_bootstrap_windows.py"
PYTHON = Path(r"C:\Users\AlphaDrip\AppData\Local\Programs\Python\Python313\python.exe")
COMMANDS = (
    "preflight",
    "bootstrap",
    "execute",
    "sit",
    "certify",
    "atomic-writer",
    "reconcile",
    "activate-tests",
    "prepare-test-service",
    "run-suite",
    "update-source",
    "status",
)
STATE_DIR = Path(r"D:\SwingTrade\stage-f-session\dev-schema-bootstrap\attended")


def _operator_env(*, pythonpath: str | None) -> dict[str, str]:
    env = os.environ.copy()
    for name in (
        "CURSOR_AGENT",
        "CURSOR_SESSION",
        "CURSOR_TRACE_ID",
        "CURSOR_WORKSPACE",
        "COMPOSER_SESSION_ID",
        "PGPASSWORD",
        "SWINGTRADE_DEV_POSTGRES_PASSWORD",
        "SWINGTRADE_APP_PASSWORD",
    ):
        env.pop(name, None)
    if pythonpath is None:
        env.pop("PYTHONPATH", None)
    else:
        env["PYTHONPATH"] = pythonpath
    return env


def _run_operator(
    *args: str,
    pythonpath: str | None = None,
    cwd: str = r"C:\WINDOWS\system32",
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["powershell", "-NoProfile", "-File", str(PS1), *args],
        cwd=cwd,
        env=_operator_env(pythonpath=pythonpath),
        capture_output=True,
        text=True,
        check=False,
        stdin=subprocess.DEVNULL,
        timeout=60,
    )


def test_bootstrap_source_root_rejects_missing_layout(tmp_path: Path) -> None:
    import importlib.util

    spec = importlib.util.spec_from_file_location("attended_entry", RUNNER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    fake = tmp_path / "tests" / "unit" / "attended_dev_bootstrap_windows.py"
    fake.parent.mkdir(parents=True)
    fake.write_text("# fake\n", encoding="utf-8", newline="\n")
    with pytest.raises(SystemExit) as raised:
        module.bootstrap_source_root(fake)
    assert raised.value.code == 2


def test_powershell_preflight_from_system32_without_pythonpath() -> None:
    completed = _run_operator("preflight", pythonpath=None)
    combined = completed.stdout + completed.stderr
    assert "ModuleNotFoundError" not in combined
    assert "No module named 'migrations_dev'" not in combined
    identity = subprocess.check_output(
        ["git", "-C", str(ROOT), "rev-parse", "HEAD"],
        text=True,
    ).strip()
    tree = subprocess.check_output(
        ["git", "-C", str(ROOT), "rev-parse", "HEAD^{tree}"],
        text=True,
    ).strip()
    assert f"git_commit={identity}" in combined
    assert f"git_tree={tree}" in combined
    assert "protected_service=postgresql-x64-16" in combined
    assert "password" not in combined.lower()
    assert "postgresql+psycopg://" not in combined


def test_powershell_preflight_with_unrelated_pythonpath() -> None:
    completed = _run_operator("preflight", pythonpath=r"C:\unrelated-shadow-path")
    combined = completed.stdout + completed.stderr
    assert "ModuleNotFoundError" not in combined
    assert "git_commit=" in combined


def test_all_operator_subcommands_resolve_imports() -> None:
    runner = RUNNER.read_text(encoding="utf-8")
    assert "initialize-state" in runner
    assert "bootstrap_source_root" in runner
    for command in COMMANDS:
        extra: tuple[str, ...] = ()
        if command == "run-suite":
            extra = ("--entry", "paper_writer_regression", "--invocation-id", "run-import")
        if command in {"sit", "certify", "atomic-writer"}:
            extra = ("--expected-commit", "a" * 40, "--expected-tree", "b" * 40)
        completed = _run_operator(command, *extra, pythonpath=None)
        combined = completed.stdout + completed.stderr
        assert "ModuleNotFoundError" not in combined, command
        assert "No module named" not in combined, command
        assert "password=" not in combined.lower()


def test_operator_entry_has_no_typed_authorization_prompts() -> None:
    runner = RUNNER.read_text(encoding="utf-8")
    launcher = PS1.read_text(encoding="utf-8")
    combined = runner + launcher
    assert "Type the bootstrap decision" not in combined
    assert "Type the temporary privilege decision" not in combined
    assert "Type the attendance confirmation" not in combined
    assert "Type the test campaign decision" not in combined
    assert "ATTEND 127.0.0.1" not in combined
    assert "execute" in launcher


def test_unauthorized_bootstrap_and_missing_command_are_nonzero() -> None:
    bootstrap = _run_operator("bootstrap", pythonpath=None)
    assert bootstrap.returncode != 0
    combined = bootstrap.stdout + bootstrap.stderr
    assert "UNATTENDED_BOOTSTRAP_REJECTED" in combined
    missing = subprocess.run(
        ["powershell", "-NoProfile", "-File", str(PS1)],
        cwd=r"C:\WINDOWS\system32",
        env=_operator_env(pythonpath=None),
        capture_output=True,
        text=True,
        check=False,
        stdin=subprocess.DEVNULL,
        timeout=60,
    )
    assert missing.returncode != 0


def test_wrong_source_identity_is_nonzero() -> None:
    from migrations_dev.attended_plan import source_problem

    problem = source_problem(
        observed_commit="a" * 40,
        observed_tree="b" * 40,
        expected_commit="c" * 40,
        expected_tree="d" * 40,
        dirty=False,
        root=ROOT,
    )
    assert problem == "SOURCE_MISMATCH"


def test_direct_python_runner_from_system32_without_pythonpath() -> None:
    completed = subprocess.run(
        [str(PYTHON), str(RUNNER), "status"],
        cwd=r"C:\WINDOWS\system32",
        env=_operator_env(pythonpath=None),
        capture_output=True,
        text=True,
        check=False,
        stdin=subprocess.DEVNULL,
        timeout=60,
    )
    combined = completed.stdout + completed.stderr
    assert "ModuleNotFoundError" not in combined
    if "STATUS_DISPLAYED" in combined:
        assert completed.returncode == 0
    else:
        assert completed.returncode != 0
        assert "CAMPAIGN_STATE_ABSENT" in combined
