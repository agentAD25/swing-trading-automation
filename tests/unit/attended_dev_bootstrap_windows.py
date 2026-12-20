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

from migrations_dev.attended_app import atomic_campaign_store  # noqa: E402
from migrations_dev.attended_campaign import CampaignStore  # noqa: E402
from migrations_dev.attended_diagnostics import (  # noqa: E402
    clear_diagnostic,
    last_diagnostic,
)
from migrations_dev.attended_env import (  # noqa: E402
    cursor_environment,
    dirty_source,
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
    ATOMIC_CAMPAIGN_ID,
    ATOMIC_MAX_TEST_RUNS,
    ATTENDED_POLICY,
    ATTENDED_STATE_DIR,
    BOOTSTRAP_CAMPAIGN_ID,
    CAMPAIGN_ID,
    DEDICATED_SERVICE,
    EXECUTE_COMMAND,
    INVOCATION_AUTHORIZATION,
    PROTECTED_SERVICE,
    REDUCED_ASSURANCE,
    TEST_CAMPAIGN_DIR,
    UNCERTAIN_ATTEMPT_OUTCOMES,
    atomic_acceptance_content_problem,
    atomic_writer_authorization_problem,
    standing_deny_problem,
)
from migrations_dev.attended_runtime import (  # noqa: E402
    WindowsServiceBoundary,
    credential_problem,
    execute_production_bootstrap,
    exit_code_for,
    inspect_failed_campaign,
    observed_windows_identity_problem,
    outcome_class,
    recover_unchanged_campaign,
    repair_committed_schema,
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
    disposable_fixture_active,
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
    diagnostic = last_diagnostic()
    if diagnostic is not None:
        for line in diagnostic.lines():
            print(line)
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


def _print_authorized_effects() -> None:
    print("Inspect this command and its effects before executing it.")
    print(f"authorization={INVOCATION_AUTHORIZATION}")
    print(f"execute_command={EXECUTE_COMMAND}")
    print("Launching this reviewed command is the attended authorization.")
    print("No typed decision tokens or ATTEND confirmation strings are required.")
    print("Authorized effects:")
    print("- verify source, migration hashes, Windows identity, and database target")
    print("- reconcile a failed bootstrap before any retry")
    print("- start only postgresql-swingtrade-16")
    print("- grant temporary migrator CONNECT/CREATE, then revoke them")
    print("- apply revisions 0001-0004 to swingtrade_receipt_dev")
    print("- restore postgresql-swingtrade-16 to Stopped/Manual")
    print("- initialize the 72-hour/50-run test campaign without starting the clock")
    print("The 72-hour window starts on the first authorized test invocation.")
    print("This is not LIVE trading and does not submit broker orders.")


def _prompt_secret(label: str) -> str:
    return getpass.getpass(label)


def run_bootstrap(
    *,
    services: WindowsServiceBoundary | None = None,
    connect: object | None = None,
) -> str:
    return run_execute(services=services, connect=connect)


def run_execute(
    *,
    services: WindowsServiceBoundary | None = None,
    connect: object | None = None,
) -> str:
    identity = source_identity()
    if identity is None:
        return "SOURCE_NOT_IMMUTABLE"
    if not _attended_console() or cursor_environment():
        return "UNATTENDED_BOOTSTRAP_REJECTED"
    if dirty_source(ROOT):
        return "SOURCE_DIRTY"
    hashes = migration_content_problem(ROOT)
    if hashes is not None:
        return hashes
    windows = observed_windows_identity_problem()
    if windows is not None:
        return windows
    if disposable_fixture_active():
        return "DISPOSABLE_FIXTURE_REJECTED"
    _print_target(identity[0], identity[1])
    _print_authorized_effects()
    try:
        admin_password = _prompt_secret("Administrative password: ")
        migrator_password = _prompt_secret("Migrator password: ")
    except EOFError:
        return "UNATTENDED_BOOTSTRAP_REJECTED"
    try:
        credentials = credential_problem(admin_password, migrator_password)
        if credentials is not None:
            return credentials
        state = read_bootstrap_state(Path(ATTENDED_STATE_DIR) / "bootstrap-state.txt")
        if state is None:
            initialized = initialize_attended_deployment()
            if initialized is not None:
                return initialized
            state = read_bootstrap_state(Path(ATTENDED_STATE_DIR) / "bootstrap-state.txt")
        if state is not None and "status=FAILED_RECONCILIATION_REQUIRED" in state:
            inspection = inspect_failed_campaign(
                admin_password=admin_password,
                services=services,
                connect=connect,  # type: ignore[arg-type]
            )
            print(f"inspection={inspection}")
            if inspection == "DATABASE_UNCHANGED":
                recovered = recover_unchanged_campaign(
                    expected_commit=identity[0],
                    expected_tree=identity[1],
                    admin_password=admin_password,
                    services=services,
                    connect=connect,  # type: ignore[arg-type]
                )
                if recovered != "CAMPAIGN_RECOVERED":
                    return recovered
                print("recovery=CAMPAIGN_RECOVERED")
                state = read_bootstrap_state(Path(ATTENDED_STATE_DIR) / "bootstrap-state.txt")
            elif inspection in {
                "VERSION_SELECT_ABSENT",
                "APP_USAGE_ABSENT",
                "SCHEMA_COMPLETE_VERIFIED",
            }:
                repaired = repair_committed_schema(
                    expected_commit=identity[0],
                    expected_tree=identity[1],
                    admin_password=admin_password,
                    migrator_password=migrator_password,
                    inspection=inspection,
                    services=services,
                    connect=connect,  # type: ignore[arg-type]
                )
                if repaired != "SCHEMA_REPAIRED":
                    return repaired
                print("recovery=SCHEMA_REPAIRED")
                print("migration=already_committed")
                return _activate_after_bootstrap(identity[0], identity[1])
            else:
                return inspection
        if state is not None and "status=COMMITTED_VERIFIED" in state:
            return _activate_after_bootstrap(identity[0], identity[1])
        outcome = execute_production_bootstrap(
            root=ROOT,
            expected_commit=identity[0],
            expected_tree=identity[1],
            attended=True,
            tty=True,
            invocation_authorized=True,
            admin_password=admin_password,
            migrator_password=migrator_password,
            services=services,
            connect=connect,  # type: ignore[arg-type]
        )
        if outcome != "TRANSACTION_CLOSED":
            return outcome
        return _activate_after_bootstrap(identity[0], identity[1])
    finally:
        admin_password = ""
        migrator_password = ""
        del admin_password
        del migrator_password


def _activate_after_bootstrap(commit: str, tree: str) -> str:
    store = CampaignStore(Path(TEST_CAMPAIGN_DIR))
    if store.snapshot() is not None:
        return "ATTENDED_EXECUTION_COMPLETE"
    problem = activate_test_campaign(
        store,
        bootstrap_status="COMMITTED_VERIFIED",
        source_commit=commit,
        source_tree=tree,
        invocation_authorized=True,
    )
    if problem is not None:
        return problem
    return "ATTENDED_EXECUTION_COMPLETE"


def activate_tests() -> str:
    identity = source_identity()
    if identity is None:
        return "SOURCE_NOT_IMMUTABLE"
    if not _attended_console() or cursor_environment():
        return "UNATTENDED_BOOTSTRAP_REJECTED"
    state = read_bootstrap_state(Path(ATTENDED_STATE_DIR) / "bootstrap-state.txt") or ""
    status = "COMMITTED_VERIFIED" if "status=COMMITTED_VERIFIED" in state else "ABSENT"
    store = CampaignStore(Path(TEST_CAMPAIGN_DIR))
    problem = activate_test_campaign(
        store,
        bootstrap_status=status,
        source_commit=identity[0],
        source_tree=identity[1],
        invocation_authorized=True,
    )
    return "TEST_CAMPAIGN_ACTIVATED" if problem is None else problem


def run_reconcile() -> str:
    identity = source_identity()
    if identity is None:
        return "SOURCE_NOT_IMMUTABLE"
    if not _attended_console() or cursor_environment():
        return "UNATTENDED_BOOTSTRAP_REJECTED"
    if dirty_source(ROOT):
        return "SOURCE_DIRTY"
    hashes = migration_content_problem(ROOT)
    if hashes is not None:
        return hashes
    windows = observed_windows_identity_problem()
    if windows is not None:
        return windows
    _print_target(identity[0], identity[1])
    print("Read-only reconciliation. No migration, grant, or recovery transition.")
    try:
        admin_password = _prompt_secret("Administrative password: ")
    except EOFError:
        return "UNATTENDED_BOOTSTRAP_REJECTED"
    try:
        inspection = inspect_failed_campaign(admin_password=admin_password)
    finally:
        admin_password = ""
        del admin_password
    print(f"inspection={inspection}")
    return "RECONCILIATION_DISPLAYED" if inspection == "DATABASE_UNCHANGED" else inspection


def _suite_history_passed(store: CampaignStore, entry: str) -> bool:
    return store.entry_passed(entry)


def run_certify(*, expected_commit: str, expected_tree: str) -> str:
    identity = source_identity()
    if identity is None:
        return "SOURCE_NOT_IMMUTABLE"
    if expected_commit == "" or expected_tree == "":
        return "SOURCE_IDENTITY_REQUIRED"
    if identity != (expected_commit, expected_tree):
        return "SOURCE_MISMATCH"
    if dirty_source(ROOT):
        return "SOURCE_DIRTY"
    if not _attended_console() or cursor_environment():
        return "UNATTENDED_BOOTSTRAP_REJECTED"
    hashes = migration_content_problem(ROOT)
    if hashes is not None:
        return hashes
    windows = observed_windows_identity_problem()
    if windows is not None:
        return windows
    if disposable_fixture_active():
        return "DISPOSABLE_FIXTURE_REJECTED"
    state = read_bootstrap_state(Path(ATTENDED_STATE_DIR) / "bootstrap-state.txt") or ""
    if "status=COMMITTED_VERIFIED" not in state:
        print("certification_stage=bootstrap_unverified")
        return "BOOTSTRAP_NOT_VERIFIED"
    store = CampaignStore(Path(TEST_CAMPAIGN_DIR))
    snapshot = store.snapshot()
    if snapshot is None or snapshot.get("status") != "ACTIVE":
        print("certification_stage=campaign_unverified")
        return "CAMPAIGN_STATE_REJECTED"
    _print_target(identity[0], identity[1])
    print("Certification continuation. No migration, grant, or campaign reset.")
    try:
        admin_password = getpass.getpass("Administrative password: ")
    except EOFError:
        return "UNATTENDED_BOOTSTRAP_REJECTED"
    try:
        inspection = inspect_failed_campaign(admin_password=admin_password)
    finally:
        admin_password = ""
        del admin_password
    print(f"inspection={inspection}")
    if inspection != "SCHEMA_COMPLETE_VERIFIED":
        print(f"certification_stage=inspection_failed classification={inspection}")
        return inspection
    updated = store.update_source(
        source_commit=identity[0],
        source_tree=identity[1],
        authorized=True,
    )
    if updated is not None:
        print(f"certification_stage=source_update_failed classification={updated}")
        return updated
    from datetime import UTC, datetime

    stamp = datetime.now(UTC).strftime("%Y%m%d%H%M%S")
    if _suite_history_passed(store, "lane4_app_role_certification"):
        print("application_role_certification=already_passed")
    else:
        print("certification_stage=application_role_certification")
        app_outcome = run_suite("lane4_app_role_certification", f"certify-app-{stamp}")
        if app_outcome != "PASSED":
            print(
                "certification_stage=application_role_certification_failed "
                f"classification={app_outcome}"
            )
            return app_outcome
        print("application_role_certification=successful")
    if _suite_history_passed(store, "lane2_lane4_combined_persistence"):
        print("combined_persistence=already_passed")
    else:
        print("certification_stage=combined_persistence")
        combined = run_suite("lane2_lane4_combined_persistence", f"certify-comb-{stamp}")
        if combined != "PASSED":
            print(
                "certification_stage=combined_persistence_failed "
                f"classification={combined}"
            )
            return combined
        print("combined_persistence=successful")
    return "CERTIFICATION_COMPLETE"


def run_sit(*, expected_commit: str, expected_tree: str) -> str:
    identity = source_identity()
    if identity is None:
        return "SOURCE_NOT_IMMUTABLE"
    if expected_commit == "" or expected_tree == "":
        return "SOURCE_IDENTITY_REQUIRED"
    if identity != (expected_commit, expected_tree):
        return "SOURCE_MISMATCH"
    if dirty_source(ROOT):
        return "SOURCE_DIRTY"
    print("sit_stage=bootstrap")
    outcome = run_execute()
    if outcome != "ATTENDED_EXECUTION_COMPLETE":
        print(f"sit_stage=bootstrap_failed classification={outcome}")
        return outcome
    print("migration=successful")
    from datetime import UTC, datetime

    stamp = datetime.now(UTC).strftime("%Y%m%d%H%M%S")
    print("sit_stage=application_role_certification")
    app_outcome = run_suite("lane4_app_role_certification", f"sit-app-{stamp}")
    if app_outcome != "PASSED":
        print(f"sit_stage=application_role_certification_failed classification={app_outcome}")
        return app_outcome
    print("application_role_certification=successful")
    print("sit_stage=combined_persistence")
    combined = run_suite("lane2_lane4_combined_persistence", f"sit-comb-{stamp}")
    if combined != "PASSED":
        print(f"sit_stage=combined_persistence_failed classification={combined}")
        return combined
    print("combined_persistence=successful")
    return "SIT_COMPLETE"


def run_atomic_writer(
    *,
    expected_commit: str,
    expected_tree: str,
    fixture_authorized: bool = False,
    store: CampaignStore | None = None,
    services: WindowsServiceBoundary | None = None,
    connect: object | None = None,
    runner: object | None = None,
    app_password: str | None = None,
    admin_password: str | None = None,
    inspect: object | None = None,
) -> str:
    standing = standing_deny_problem()
    if standing is not None:
        return standing
    identity = source_identity()
    if identity is None:
        return "SOURCE_NOT_IMMUTABLE"
    if expected_commit == "" or expected_tree == "":
        return "SOURCE_IDENTITY_REQUIRED"
    if identity != (expected_commit, expected_tree):
        return "SOURCE_MISMATCH"
    if dirty_source(ROOT):
        return "SOURCE_DIRTY"
    if not fixture_authorized and (not _attended_console() or cursor_environment()):
        return "UNATTENDED_BOOTSTRAP_REJECTED"
    hashes = migration_content_problem(ROOT)
    if hashes is not None:
        return hashes
    acceptance = atomic_acceptance_content_problem(ROOT)
    if acceptance is not None:
        return acceptance
    if not fixture_authorized:
        windows = observed_windows_identity_problem()
        if windows is not None:
            return windows
        if disposable_fixture_active():
            return "DISPOSABLE_FIXTURE_REJECTED"
        authorization = atomic_writer_authorization_problem(
            ROOT,
            observed_commit=identity[0],
            observed_tree=identity[1],
        )
        if authorization is not None:
            return authorization
    state = read_bootstrap_state(Path(ATTENDED_STATE_DIR) / "bootstrap-state.txt") or ""
    if not fixture_authorized and "status=COMMITTED_VERIFIED" not in state:
        return "BOOTSTRAP_NOT_VERIFIED"
    campaign = atomic_campaign_store() if store is None else store
    snapshot = campaign.snapshot()
    if snapshot is None:
        initialized = campaign.initialize(
            source_commit=identity[0],
            source_tree=identity[1],
        )
        if initialized is not None:
            return initialized
        snapshot = campaign.snapshot()
    if snapshot is not None:
        allocated = snapshot.get("allocated_runs")
        if type(allocated) is int and allocated >= ATOMIC_MAX_TEST_RUNS:
            last = campaign.last_finished_outcome()
            if last in UNCERTAIN_ATTEMPT_OUTCOMES:
                return "UNCERTAIN_ATTEMPT_REPLAY_REJECTED"
            return "TEST_RUN_LIMIT_REJECTED"
    if snapshot is None or snapshot.get("campaign_id") != ATOMIC_CAMPAIGN_ID:
        return "CAMPAIGN_STATE_REJECTED"
    if (
        snapshot.get("source_commit") != identity[0]
        or snapshot.get("source_tree") != identity[1]
    ):
        return "SOURCE_MISMATCH"
    _print_target(identity[0], identity[1])
    print(f"atomic_campaign={ATOMIC_CAMPAIGN_ID}")
    print("Atomic writer acceptance. No migration, grant, or prior campaign reset.")
    secret = admin_password
    if secret is None:
        try:
            secret = getpass.getpass("Administrative password: ")
        except EOFError:
            return "UNATTENDED_BOOTSTRAP_REJECTED"
    inspector = inspect_failed_campaign if inspect is None else inspect
    try:
        if not callable(inspector):
            return "INSPECTION_FAILED"
        inspection = str(
            inspector(
                admin_password=secret,
                services=services,
                connect=connect,
            )
        )
    finally:
        secret = ""
        del secret
    print(f"inspection={inspection}")
    if inspection != "SCHEMA_COMPLETE_VERIFIED":
        return inspection
    from datetime import UTC, datetime

    stamp = datetime.now(UTC).strftime("%Y%m%d%H%M%S")
    invocation_id = f"atomic-{stamp}"
    password = "" if app_password is None else app_password
    if app_password is None and _attended_console() and not cursor_environment():
        try:
            password = getpass.getpass("Application-role password: ")
        except EOFError:
            return "UNATTENDED_BOOTSTRAP_REJECTED"
    try:
        outcome = launch_allowlisted_suite(
            campaign,
            invocation_id=invocation_id,
            entry="lane4_atomic_campaign_writer",
            role=APPLICATION_ROLE,
            source_commit=identity[0],
            source_tree=identity[1],
            runner=runner,
            app_password=password,
            services=services,
            connect=connect,
        )
    finally:
        password = ""
        del password
    if outcome != "PASSED":
        return outcome
    return "ATOMIC_WRITER_ACCEPTANCE_COMPLETE"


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
    store = CampaignStore(Path(TEST_CAMPAIGN_DIR))
    problem = store.update_source(
        source_commit=identity[0],
        source_tree=identity[1],
        authorized=True,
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
            "execute",
            "sit",
            "certify",
            "atomic-writer",
            "reconcile",
            "activate-tests",
            "run-suite",
            "update-source",
            "prepare-test-service",
            "status",
        ),
    )
    parser.add_argument("--entry", default="")
    parser.add_argument("--invocation-id", default="")
    parser.add_argument("--expected-commit", default="")
    parser.add_argument("--expected-tree", default="")
    args = parser.parse_args(argv)
    clear_diagnostic()
    if args.command == "preflight":
        return _emit(preflight())
    if args.command == "initialize-state":
        problem = initialize_attended_deployment()
        return _emit("STATE_INITIALIZED" if problem is None else problem)
    if args.command == "bootstrap":
        return _emit(run_bootstrap())
    if args.command == "execute":
        return _emit(run_execute())
    if args.command == "sit":
        return _emit(
            run_sit(
                expected_commit=args.expected_commit,
                expected_tree=args.expected_tree,
            )
        )
    if args.command == "certify":
        outcome = run_certify(
            expected_commit=args.expected_commit,
            expected_tree=args.expected_tree,
        )
        return _emit(outcome)
    if args.command == "atomic-writer":
        return _emit(
            run_atomic_writer(
                expected_commit=args.expected_commit,
                expected_tree=args.expected_tree,
            )
        )
    if args.command == "reconcile":
        return _emit(run_reconcile())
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
