"""Windows attended runner. Importing this module does not connect or migrate."""

from __future__ import annotations

import argparse
import getpass
import subprocess
import sys
from pathlib import Path

from migrations_dev.attended_campaign import CampaignStore
from migrations_dev.attended_env import (
    cursor_environment,
    initialize_attended_deployment,
    invoke_attended_bootstrap,
    read_bootstrap_state,
)
from migrations_dev.attended_launcher import activate_test_campaign, launch_allowlisted_suite
from migrations_dev.attended_plan import (
    ALLOWED_TEST_ENTRIES,
    ATTENDED_POLICY,
    ATTENDED_SOURCE_UPDATE_DECISION,
    ATTENDED_STATE_DIR,
    BOOTSTRAP_CAMPAIGN_ID,
    CAMPAIGN_ID,
    DEDICATED_SERVICE,
    PROTECTED_SERVICE,
    REDUCED_ASSURANCE,
    TEST_CAMPAIGN_DIR,
    attendance_confirmation,
)
from migrations_dev.env import source_identity
from migrations_dev.plan import (
    APPLICATION_ROLE,
    HEAD,
    REQUIRED_DATABASE,
    REQUIRED_HOST,
    REQUIRED_PORT,
    REQUIRED_ROLE,
    REQUIRED_SYSTEM_IDENTIFIER,
)

ROOT = Path(__file__).resolve().parents[2]
ACCEPTED_URL = (
    f"postgresql+psycopg://{REQUIRED_ROLE}@{REQUIRED_HOST}:{REQUIRED_PORT}/{REQUIRED_DATABASE}"
)


def _service(name: str) -> tuple[str, str]:
    completed = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            (
                f"$s = Get-Service -Name '{name}'; "
                f"$c = Get-CimInstance Win32_Service -Filter \"Name='{name}'\"; "
                "$s.Status.ToString() + ' ' + $c.StartMode"
            ),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    parts = completed.stdout.strip().split()
    if len(parts) != 2:
        return "Unknown", "Unknown"
    start = "Automatic" if parts[1] == "Auto" else parts[1]
    return parts[0], start


def _print_target(commit: str, tree: str) -> None:
    print(f"policy={ATTENDED_POLICY}")
    print(f"bootstrap_campaign={BOOTSTRAP_CAMPAIGN_ID}")
    print(f"test_campaign={CAMPAIGN_ID}")
    print(f"host={REQUIRED_HOST}")
    print(f"port={REQUIRED_PORT}")
    print(f"database={REQUIRED_DATABASE}")
    print(f"system_identifier={REQUIRED_SYSTEM_IDENTIFIER}")
    print(f"executor={REQUIRED_ROLE}")
    print(f"application_role={APPLICATION_ROLE}")
    print(f"revision_ceiling={HEAD}")
    print(f"git_commit={commit}")
    print(f"git_tree={tree}")
    print(f"reduced_assurance={REDUCED_ASSURANCE}")
    print("cryptographic_human_proof=false")
    print(f"dedicated_service={DEDICATED_SERVICE}")
    print(f"protected_service={PROTECTED_SERVICE}")


def preflight() -> str:
    identity = source_identity()
    if identity is None:
        return "SOURCE_NOT_IMMUTABLE"
    _print_target(identity[0], identity[1])
    dedicated_status, dedicated_start = _service(DEDICATED_SERVICE)
    protected_status, protected_start = _service(PROTECTED_SERVICE)
    print(f"dedicated_status={dedicated_status}")
    print(f"dedicated_start={dedicated_start}")
    print(f"protected_status={protected_status}")
    print(f"protected_start={protected_start}")
    if cursor_environment():
        return "UNATTENDED_BOOTSTRAP_REJECTED"
    return "PREFLIGHT_DISPLAYED"


def _prompt(label: str) -> str:
    return input(label).strip()


def run_bootstrap() -> str:
    identity = source_identity()
    if identity is None:
        return "SOURCE_NOT_IMMUTABLE"
    if not sys.stdin.isatty() or cursor_environment():
        return "UNATTENDED_BOOTSTRAP_REJECTED"
    _print_target(identity[0], identity[1])
    print("This sitting can authorize one schema bootstrap. It is not LIVE trading.")
    print(attendance_confirmation(identity[0], identity[1]))
    typed_bootstrap = _prompt("Type the bootstrap decision: ")
    typed_privilege = _prompt("Type the temporary privilege decision: ")
    confirmation = _prompt("Type the attendance confirmation: ")
    password = getpass.getpass("Administrative password: ")
    dedicated_status, dedicated_start = _service(DEDICATED_SERVICE)
    protected_status, protected_start = _service(PROTECTED_SERVICE)
    try:
        outcome = invoke_attended_bootstrap(
            root=ROOT,
            expected_commit=identity[0],
            expected_tree=identity[1],
            target_url=ACCEPTED_URL,
            confirmation=confirmation,
            attended=True,
            tty=True,
            connect_allowed=True,
            schema_create_allowed=True,
            dedicated_status=dedicated_status,
            dedicated_start=dedicated_start,
            protected_status=protected_status,
            protected_start=protected_start,
            typed_bootstrap=typed_bootstrap,
            typed_privilege=typed_privilege,
        )
    finally:
        password = ""
        del password
    return outcome


def activate_tests() -> str:
    identity = source_identity()
    if identity is None:
        return "SOURCE_NOT_IMMUTABLE"
    if not sys.stdin.isatty() or cursor_environment():
        return "UNATTENDED_BOOTSTRAP_REJECTED"
    typed = _prompt("Type the test campaign decision: ")
    state = read_bootstrap_state(Path(ATTENDED_STATE_DIR) / "bootstrap-state.txt") or ""
    status = "COMMITTED_VERIFIED" if "status=COMMITTED_VERIFIED" in state else "ABSENT"
    store = CampaignStore(Path(TEST_CAMPAIGN_DIR))
    problem = activate_test_campaign(
        store,
        typed_decision=typed,
        bootstrap_status=status,
        source_commit=identity[0],
        source_tree=identity[1],
    )
    return "TEST_CAMPAIGN_ACTIVATED" if problem is None else problem


def run_suite(entry: str, invocation_id: str) -> str:
    identity = source_identity()
    if identity is None:
        return "SOURCE_NOT_IMMUTABLE"
    store = CampaignStore(Path(TEST_CAMPAIGN_DIR))
    return launch_allowlisted_suite(
        store,
        invocation_id=invocation_id,
        entry=entry,
        role=APPLICATION_ROLE,
        source_commit=identity[0],
        source_tree=identity[1],
    )


def update_source() -> str:
    identity = source_identity()
    if identity is None:
        return "SOURCE_NOT_IMMUTABLE"
    if not sys.stdin.isatty() or cursor_environment():
        return "UNATTENDED_BOOTSTRAP_REJECTED"
    typed = _prompt("Type the source-update decision: ")
    store = CampaignStore(Path(TEST_CAMPAIGN_DIR))
    problem = store.update_source(
        source_commit=identity[0],
        source_tree=identity[1],
        authorized=typed == ATTENDED_SOURCE_UPDATE_DECISION,
    )
    return "SOURCE_UPDATED" if problem is None else problem


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="attended_dev_bootstrap_windows")
    parser.add_argument(
        "command",
        choices=(
            "preflight",
            "initialize-state",
            "bootstrap",
            "activate-tests",
            "run-suite",
            "update-source",
            "status",
        ),
    )
    parser.add_argument("--entry", default="")
    parser.add_argument("--invocation-id", default="")
    args = parser.parse_args(argv)
    if args.command == "preflight":
        print(preflight())
        return 0
    if args.command == "initialize-state":
        problem = initialize_attended_deployment()
        print("STATE_INITIALIZED" if problem is None else problem)
        return 0 if problem is None else 2
    if args.command == "bootstrap":
        print(run_bootstrap())
        return 0
    if args.command == "activate-tests":
        print(activate_tests())
        return 0
    if args.command == "run-suite":
        if args.entry not in ALLOWED_TEST_ENTRIES or args.invocation_id == "":
            print("UNAUTHORIZED_TEST_MODULE")
            return 2
        print(run_suite(args.entry, args.invocation_id))
        return 0
    if args.command == "update-source":
        print(update_source())
        return 0
    store = CampaignStore(Path(TEST_CAMPAIGN_DIR))
    snapshot = store.snapshot()
    print("CAMPAIGN_STATE_ABSENT" if snapshot is None else snapshot)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
