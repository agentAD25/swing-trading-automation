"""Windows attended runner. Importing this module does not connect or migrate."""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from pathlib import Path


def bootstrap_source_root(script_path: Path | None = None) -> Path:
    script = Path(__file__).resolve() if script_path is None else script_path.resolve()
    root = script.parents[2]
    required = (
        root / "migrations_dev" / "__init__.py",
        root / "src" / "swingtrade" / "__init__.py",
        root / "tests" / "unit" / "attended_dev_bootstrap_windows.py",
    )
    if not all(path.is_file() for path in required):
        print("SOURCE_ROOT_REJECTED")
        raise SystemExit(2)
    src = root / "src"
    for entry in (str(src), str(root)):
        while entry in sys.path:
            sys.path.remove(entry)
        sys.path.insert(0, entry)
    existing = os.environ.get("PYTHONPATH", "")
    parts = [str(root), str(src)]
    if existing:
        for item in existing.split(os.pathsep):
            if item and item not in parts:
                parts.append(item)
    os.environ["PYTHONPATH"] = os.pathsep.join(parts)
    return root


ROOT = bootstrap_source_root()

from migrations_dev.attended_campaign import CampaignStore  # noqa: E402
from migrations_dev.attended_env import (  # noqa: E402
    cursor_environment,
    initialize_attended_deployment,
    read_bootstrap_state,
)
from migrations_dev.attended_launcher import (  # noqa: E402
    activate_test_campaign,
    launch_allowlisted_suite,
    prepare_test_service,
)
from migrations_dev.attended_plan import (  # noqa: E402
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
from migrations_dev.attended_runtime import (  # noqa: E402
    WindowsServiceBoundary,
    execute_production_bootstrap,
    exit_code_for,
    outcome_class,
)
from migrations_dev.env import source_identity  # noqa: E402
from migrations_dev.plan import (  # noqa: E402
    APPLICATION_ROLE,
    HEAD,
    REQUIRED_DATABASE,
    REQUIRED_HOST,
    REQUIRED_PORT,
    REQUIRED_ROLE,
    REQUIRED_SYSTEM_IDENTIFIER,
    migration_content_problem,
)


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


def _emit(outcome: str) -> int:
    print(outcome)
    print(f"outcome_class={outcome_class(outcome)}")
    return exit_code_for(outcome)


def preflight(services: WindowsServiceBoundary | None = None) -> str:
    identity = source_identity()
    if identity is None:
        return "SOURCE_NOT_IMMUTABLE"
    hashes = migration_content_problem(ROOT)
    if hashes is not None:
        return hashes
    _print_target(identity[0], identity[1])
    boundary = WindowsServiceBoundary() if services is None else services
    dedicated_status, dedicated_start = boundary.query(DEDICATED_SERVICE)
    protected_status, protected_start = boundary.query(PROTECTED_SERVICE)
    print(f"dedicated_status={dedicated_status}")
    print(f"dedicated_start={dedicated_start}")
    print(f"protected_status={protected_status}")
    print(f"protected_start={protected_start}")
    if cursor_environment():
        return "UNATTENDED_BOOTSTRAP_REJECTED"
    if protected_status != "Running" or protected_start != "Automatic":
        return "PROTECTED_SERVICE_MODIFIED"
    if dedicated_start != "Manual" or dedicated_status not in {"Stopped", "Running"}:
        return "DEDICATED_SERVICE_STATE_REJECTED"
    return "PREFLIGHT_DISPLAYED"


def _attended_console() -> bool:
    try:
        return bool(sys.stdin.isatty() and sys.stdout.isatty())
    except Exception:
        return False


def _prompt(label: str) -> str:
    return input(label).strip()


def run_bootstrap(
    *,
    services: WindowsServiceBoundary | None = None,
    connect: object | None = None,
) -> str:
    identity = source_identity()
    if identity is None:
        return "SOURCE_NOT_IMMUTABLE"
    if not _attended_console() or cursor_environment():
        return "UNATTENDED_BOOTSTRAP_REJECTED"
    _print_target(identity[0], identity[1])
    print("This sitting can authorize one schema bootstrap. It is not LIVE trading.")
    print(attendance_confirmation(identity[0], identity[1]))
    try:
        typed_bootstrap = _prompt("Type the bootstrap decision: ")
        typed_privilege = _prompt("Type the temporary privilege decision: ")
        confirmation = _prompt("Type the attendance confirmation: ")
        admin_password = getpass.getpass("Administrative password: ")
        migrator_password = getpass.getpass("Migrator password: ")
    except EOFError:
        return "UNATTENDED_BOOTSTRAP_REJECTED"
    try:
        return execute_production_bootstrap(
            root=ROOT,
            expected_commit=identity[0],
            expected_tree=identity[1],
            confirmation=confirmation,
            attended=True,
            tty=True,
            typed_bootstrap=typed_bootstrap,
            typed_privilege=typed_privilege,
            admin_password=admin_password,
            migrator_password=migrator_password,
            services=services,
            connect=connect,  # type: ignore[arg-type]
        )
    finally:
        admin_password = ""
        migrator_password = ""
        del admin_password
        del migrator_password


def activate_tests() -> str:
    identity = source_identity()
    if identity is None:
        return "SOURCE_NOT_IMMUTABLE"
    if not _attended_console() or cursor_environment():
        return "UNATTENDED_BOOTSTRAP_REJECTED"
    try:
        typed = _prompt("Type the test campaign decision: ")
    except EOFError:
        return "UNATTENDED_BOOTSTRAP_REJECTED"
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
    app_password = ""
    needs_password = entry in {
        "lane4_app_role_certification",
        "lane2_lane4_combined_persistence",
    }
    if needs_password and _attended_console() and not cursor_environment():
        try:
            app_password = getpass.getpass("Application-role password: ")
        except EOFError:
            return "UNATTENDED_BOOTSTRAP_REJECTED"
    try:
        return launch_allowlisted_suite(
            store,
            invocation_id=invocation_id,
            entry=entry,
            role=APPLICATION_ROLE,
            source_commit=identity[0],
            source_tree=identity[1],
            app_password=app_password,
        )
    finally:
        app_password = ""
        del app_password


def update_source() -> str:
    identity = source_identity()
    if identity is None:
        return "SOURCE_NOT_IMMUTABLE"
    if not _attended_console() or cursor_environment():
        return "UNATTENDED_BOOTSTRAP_REJECTED"
    try:
        typed = _prompt("Type the source-update decision: ")
    except EOFError:
        return "UNATTENDED_BOOTSTRAP_REJECTED"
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
            "prepare-test-service",
            "status",
        ),
    )
    parser.add_argument("--entry", default="")
    parser.add_argument("--invocation-id", default="")
    args = parser.parse_args(argv)
    if args.command == "preflight":
        return _emit(preflight())
    if args.command == "initialize-state":
        problem = initialize_attended_deployment()
        return _emit("STATE_INITIALIZED" if problem is None else problem)
    if args.command == "bootstrap":
        return _emit(run_bootstrap())
    if args.command == "activate-tests":
        return _emit(activate_tests())
    if args.command == "run-suite":
        if args.entry not in ALLOWED_TEST_ENTRIES or args.invocation_id == "":
            return _emit("UNAUTHORIZED_TEST_MODULE")
        return _emit(run_suite(args.entry, args.invocation_id))
    if args.command == "update-source":
        return _emit(update_source())
    if args.command == "prepare-test-service":
        return _emit(prepare_test_service())
    store = CampaignStore(Path(TEST_CAMPAIGN_DIR))
    snapshot = store.snapshot()
    if snapshot is None:
        return _emit("CAMPAIGN_STATE_ABSENT")
    print(snapshot)
    return _emit("STATUS_DISPLAYED")


if __name__ == "__main__":
    raise SystemExit(main())
