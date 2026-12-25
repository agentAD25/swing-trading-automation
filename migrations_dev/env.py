"""Fail-closed development migration entry point.

This file is staged outside the repository. Importing it does not migrate.
Git identity is read from an external manifest and is not stored in this tree.
It does not load or modify migrations/env.py.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import weakref
from collections.abc import Sequence
from io import StringIO
from pathlib import Path

from alembic.config import Config
from alembic.runtime.environment import EnvironmentContext
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.engine import URL

from migrations_dev import plan as dev_plan
from migrations_dev.plan import (
    EXPECTED_TABLES,
    GRANT_SQL,
    HEAD,
    LIBPQ_OVERRIDES,
    REFUSED_URL,
    REQUIRED_DATABASE,
    REQUIRED_HOST,
    REQUIRED_PORT,
    REQUIRED_ROLE,
    RUNTIME_FILES,
    TARGET_ENV,
    TRUST_ANCHOR_EXPONENT,
    DevSchemaRejected,
    Inventory,
    Target,
    application_schema_create_problem,
    application_test_database_denial_problem,
    approach_b_authorization_problem,
    approach_b_standing_problem,
    evaluate_manifest,
    execution_attestation_problem,
    grant_problems,
    inventory_problems,
    invocation_problems,
    lower_level_execution_problem,
    migration_content_problem,
    parse_target,
    post_migration_problem,
    required_runtime_identifier,
    required_runtime_port,
    sanitize,
    service_isolation_problem,
    sql_problems,
    temporary_migrator_privilege_problem,
)

CANONICAL_VERSIONS = Path(__file__).resolve().parents[1] / "migrations" / "versions"
IDENTITY_SQL = (
    "SELECT current_user, current_database(), inet_server_addr()::text, inet_server_port()"
)
IDENTIFIER_SQL = "SELECT system_identifier FROM pg_control_system()"
REVISION_SQL = "SELECT to_regclass('public.alembic_version')"
VERSION_SQL = "SELECT version_num FROM public.alembic_version"
RELATIONS_SQL = (
    "SELECT c.relname FROM pg_class c "
    "JOIN pg_namespace n ON n.oid = c.relnamespace "
    "WHERE n.nspname = 'public' AND c.relkind = 'r'"
)


def _config(versions: Path) -> Config:
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).resolve().parent))
    config.set_main_option("version_locations", str(versions))
    config.set_main_option("sqlalchemy.url", REFUSED_URL)
    config.set_main_option("path_separator", "os")
    return config


def _revision_argument_ok(revision: object) -> bool:
    if revision is None or type(revision) is str:
        return True
    return type(revision) is tuple and all(type(item) is str for item in revision)


def revision_chain(versions: Path | None = None) -> tuple[tuple[str, str | None], ...]:
    """Read the canonical revision files. This does not execute them."""
    try:
        script = ScriptDirectory.from_config(_config(versions or CANONICAL_VERSIONS))
        revisions = list(script.walk_revisions())
    except DevSchemaRejected:
        raise
    except Exception as exc:
        raise DevSchemaRejected("PREDECESSOR_REJECTED") from exc
    pairs: list[tuple[str, str | None]] = []
    for revision in revisions:
        down = revision.down_revision
        if isinstance(down, tuple):
            raise DevSchemaRejected("CHAIN_ORDER_REJECTED")
        if down is not None and type(down) is not str:
            raise DevSchemaRejected("CHAIN_ORDER_REJECTED")
        revision_id = revision.revision
        if type(revision_id) is not str:
            raise DevSchemaRejected("CHAIN_ORDER_REJECTED")
        allowed = {item for item, _parent in dev_plan.CHAIN}
        if revision_id not in allowed:
            continue
        pairs.append((revision_id, down))
    return tuple(reversed(pairs))


def synthetic_offline_render(versions: Path | None = None) -> str:
    """Render upgrade SQL in memory. No engine and no password are used."""
    script = ScriptDirectory.from_config(_config(versions or CANONICAL_VERSIONS))
    buffer = StringIO()

    def upgrade(revision: object, _context: object) -> object:
        if not _revision_argument_ok(revision):
            raise DevSchemaRejected("REVISION_MISMATCH")
        return script._upgrade_revs(HEAD, revision)  # type: ignore[arg-type]

    config = _config(versions or CANONICAL_VERSIONS)
    offline_url = URL.create(
        "postgresql+psycopg",
        username=REQUIRED_ROLE,
        host=REQUIRED_HOST,
        port=REQUIRED_PORT,
        database=REQUIRED_DATABASE,
    ).render_as_string(hide_password=True)
    with EnvironmentContext(
        config,
        script,
        fn=upgrade,
        as_sql=True,
        destination_rev=HEAD,
    ):
        from alembic import context

        context.configure(
            url=offline_url,
            literal_binds=True,
            transactional_ddl=True,
            output_buffer=buffer,
        )
        with context.begin_transaction():
            context.run_migrations()
    rendered = buffer.getvalue()
    problems = sql_problems(rendered)
    if problems:
        raise DevSchemaRejected(problems[0])
    return rendered


def preflight_statements() -> tuple[str, ...]:
    return (IDENTITY_SQL, IDENTIFIER_SQL, REVISION_SQL, RELATIONS_SQL)


def _one(connection: object, sql: str) -> tuple[object, ...]:
    execute = getattr(connection, "execute", None)
    if not callable(execute):
        raise DevSchemaRejected("identity_check_failed")
    result = execute(text(sql))
    one = getattr(result, "one", None)
    if not callable(one):
        raise DevSchemaRejected("identity_check_failed")
    row = one()
    if isinstance(row, tuple):
        return row
    return tuple(row)


def verify_identity(connection: object) -> None:
    user, database, address, server_port = _one(connection, IDENTITY_SQL)
    address_text = "" if address is None else str(address)
    if (
        user != REQUIRED_ROLE
        or database != REQUIRED_DATABASE
        or address_text not in {REQUIRED_HOST, f"{REQUIRED_HOST}/32"}
        or type(server_port) is not int
        or server_port != required_runtime_port()
    ):
        raise DevSchemaRejected("identity_check_failed")
    identifier = _one(connection, IDENTIFIER_SQL)
    if len(identifier) != 1 or type(identifier[0]) is not int:
        raise DevSchemaRejected("SYSTEM_IDENTIFIER_REJECTED")
    if identifier[0] != required_runtime_identifier():
        raise DevSchemaRejected("SYSTEM_IDENTIFIER_REJECTED")


def read_inventory(connection: object) -> Inventory:
    present = _one(connection, REVISION_SQL)
    revision: str | None = None
    if present[0] is not None:
        version = _one(connection, VERSION_SQL)
        revision = None if version[0] is None else str(version[0])
    execute = getattr(connection, "execute", None)
    if not callable(execute):
        raise DevSchemaRejected("identity_check_failed")
    result = execute(text(RELATIONS_SQL))
    rows = result.fetchall()
    tables = frozenset(str(row[0]) for row in rows)
    return Inventory(revision, tables)


class _Owned:
    __slots__ = ("_transaction", "committed", "rolled_back")

    def __init__(self, transaction: object) -> None:
        self._transaction = transaction
        self.committed = False
        self.rolled_back = False


def begin_owned(connection: object) -> _Owned:
    begin = getattr(connection, "begin", None)
    if not callable(begin):
        raise DevSchemaRejected("connection_failed")
    transaction = begin()
    if not callable(getattr(transaction, "commit", None)) or not callable(
        getattr(transaction, "rollback", None)
    ):
        raise DevSchemaRejected("connection_failed")
    return _Owned(transaction)


def rollback_owned(owned: _Owned) -> None:
    if owned.committed or owned.rolled_back:
        return
    owned.rolled_back = True
    rollback = getattr(owned._transaction, "rollback", None)
    if callable(rollback):
        rollback()


def commit_owned(owned: _Owned) -> None:
    if owned.committed or owned.rolled_back:
        raise DevSchemaRejected("connection_failed")
    commit = getattr(owned._transaction, "commit", None)
    if not callable(commit):
        raise DevSchemaRejected("connection_failed")
    commit()
    owned.committed = True


def apply_grants(connection: object, statements: Sequence[str] = GRANT_SQL) -> None:
    problems = grant_problems(tuple(statements))
    if problems:
        raise DevSchemaRejected(problems[0])
    execute = getattr(connection, "execute", None)
    if not callable(execute):
        raise DevSchemaRejected("connection_failed")
    for statement in statements:
        if sql_problems(statement):
            raise DevSchemaRejected("UNSAFE_SQL")
        execute(text(statement))


def close_connection(connection: object) -> None:
    close = getattr(connection, "close", None)
    if callable(close):
        close()


def planned_steps() -> tuple[str, ...]:
    return (
        "begin",
        "verify_identity",
        "read_inventory",
        "refuse_existing_objects",
        "alembic_upgrade_0001_through_0004",
        "apply_runtime_grants",
        "commit",
        "close",
    )


def read_only_preflight(connection: object) -> Inventory:
    """Identity and inventory only. The transaction is rolled back."""
    owned = begin_owned(connection)
    try:
        verify_identity(connection)
        inventory = read_inventory(connection)
        rollback_owned(owned)
        return inventory
    except Exception:
        rollback_owned(owned)
        raise
    finally:
        close_connection(connection)


def source_identity() -> tuple[str, str] | None:
    """Read this checkout. The manifest does not get to name a different commit."""
    root = Path(__file__).resolve().parents[1]
    try:
        commit = subprocess.check_output(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            text=True,
        ).strip()
        tree = subprocess.check_output(
            ["git", "-C", str(root), "rev-parse", "HEAD^{tree}"],
            text=True,
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return None
    if len(commit) != 40 or len(tree) != 40:
        return None
    return commit, tree


def current_windows_identity() -> str:
    """OS account. A process environment variable is not this identity."""
    import ctypes

    size = ctypes.c_ulong(256)
    buffer = ctypes.create_unicode_buffer(256)
    if not ctypes.windll.advapi32.GetUserNameW(buffer, ctypes.byref(size)):
        return ""
    return str(buffer.value)


def campaign_state_text() -> tuple[str | None, str | None]:
    """Read one-shot state from outside the source tree. Empty path is absent."""
    path = dev_plan.CAMPAIGN_STATE_PATH
    if path == "":
        return None, None
    file_path = Path(path)
    root = Path(__file__).resolve().parents[1]
    current = file_path
    try:
        while True:
            if current.exists() and os.path.samefile(current, root):
                return None, "CAMPAIGN_STATE_INSIDE_SOURCE"
            parent = current.parent
            if parent == current:
                break
            current = parent
    except OSError:
        return None, "CAMPAIGN_STATE_INSIDE_SOURCE"
    if not file_path.is_file():
        journal = _journal_text(file_path)
        if journal.strip():
            return None, "CAMPAIGN_STATE_REJECTED"
        return None, None
    try:
        status_text = file_path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None, "CAMPAIGN_STATE_REJECTED"
    status = _status_token(status_text)
    reset = dev_plan.journal_reset_problem(_journal_text(file_path), status)
    if reset is not None:
        return None, reset
    return status_text, None


def _status_token(text: str | None) -> str:
    if text is None:
        return ""
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("status="):
            return line.split("=", 1)[1]
    return ""


def _journal_text(path: Path) -> str:
    journal = path.with_name(path.name + ".journal")
    if not journal.is_file():
        return ""
    try:
        return journal.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return "INVALID"


def signed_manifest_problem(text: str) -> str | None:
    """Return None only when the signature and the execution policy both pass.

    None does not open a database. The caller must still claim the campaign
    and hold an execution permit created in this module.
    """
    state_text, state_error = campaign_state_text()
    if state_error is not None:
        return state_error
    problem = dev_plan.authorization_problem(
        text,
        modulus=dev_plan.TRUST_ANCHOR_MODULUS,
        exponent=dev_plan.TRUST_ANCHOR_EXPONENT,
        identity=source_identity(),
        windows_identity=current_windows_identity(),
        now=dev_plan.current_time(),
        campaign_text=state_text,
        migration_ok=True,
    )
    if problem is not None:
        return problem
    return dev_plan.execution_block()


class _ExecutionPermit:
    """In-process permit. A caller-built copy is not this object."""

    __slots__ = ("digest", "__weakref__")

    def __init__(self, digest: str) -> None:
        self.digest = digest


_LIVE_PERMITS: weakref.WeakSet[_ExecutionPermit] = weakref.WeakSet()
_LOCK_OWNED = False


def _issue_permit(digest: str) -> _ExecutionPermit:
    permit = _ExecutionPermit(digest)
    _LIVE_PERMITS.add(permit)
    return permit


def _permit_ok(permit: object) -> bool:
    if type(permit) is not _ExecutionPermit:
        return False
    return permit in _LIVE_PERMITS and len(permit.digest) == 64


def _campaign_path() -> Path | None:
    raw = dev_plan.CAMPAIGN_STATE_PATH
    if raw == "":
        return None
    return Path(raw)


def _lock_path(path: Path) -> Path:
    return path.with_name(path.name + ".lock")


def _atomic_status(path: Path, campaign_id: str, status: str) -> None:
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        f"campaign_id={campaign_id}\nstatus={status}\n",
        encoding="utf-8",
        newline="\n",
    )
    os.replace(temporary, path)


def _append_journal(path: Path, status: str) -> None:
    journal = path.with_name(path.name + ".journal")
    with journal.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(status + "\n")


def _release_campaign_lock() -> None:
    global _LOCK_OWNED
    if not _LOCK_OWNED:
        return
    path = _campaign_path()
    _LOCK_OWNED = False
    if path is None:
        return
    lock = _lock_path(path)
    try:
        lock.unlink(missing_ok=True)
    except OSError:
        return


def claim_campaign_attempt(campaign_id: str) -> str | None:
    """Persist STARTED before any database-changing call. Never writes NOT_STARTED."""
    global _LOCK_OWNED
    path = _campaign_path()
    if path is None:
        return "CAMPAIGN_STATE_ABSENT"
    lock = _lock_path(path)
    if lock.exists():
        try:
            current = path.read_text(encoding="utf-8") if path.is_file() else None
        except (OSError, UnicodeError):
            return "CAMPAIGN_STATE_REJECTED"
        status = _status_token(current)
        if status in {"", "NOT_STARTED"}:
            return "CONCURRENT_CAMPAIGN_REJECTED"
        return "CAMPAIGN_REPLAY_REJECTED"
    try:
        descriptor = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return "CONCURRENT_CAMPAIGN_REJECTED"
    os.close(descriptor)
    try:
        status_text = path.read_text(encoding="utf-8") if path.is_file() else None
        reset = dev_plan.journal_reset_problem(_journal_text(path), _status_token(status_text))
        if reset is not None:
            lock.unlink(missing_ok=True)
            return reset
        problem = dev_plan.campaign_status_problem(status_text, campaign_id)
        if problem is not None:
            lock.unlink(missing_ok=True)
            return problem
        _atomic_status(path, campaign_id, "STARTED")
        _append_journal(path, "STARTED")
    except OSError:
        return "CAMPAIGN_INTERRUPTED"
    _LOCK_OWNED = True
    return None


def finish_campaign_attempt(campaign_id: str, event: str) -> str | None:
    """Move STARTED forward. There is no transition back to NOT_STARTED."""
    path = _campaign_path()
    if path is None or not path.is_file():
        return "CAMPAIGN_STATE_ABSENT"
    try:
        current = _status_token(path.read_text(encoding="utf-8"))
        status = dev_plan.next_campaign_status(current, event)
        _atomic_status(path, campaign_id, status)
        _append_journal(path, status)
    except DevSchemaRejected as exc:
        return exc.code
    except (OSError, UnicodeError):
        return "CAMPAIGN_INTERRUPTED"
    _release_campaign_lock()
    return None


def apply_revision_upgrade(connection: object, permit: object = None) -> None:
    """Run the canonical 0001-0004 scripts on an already open transaction."""
    problem = lower_level_execution_problem(Path(__file__).resolve().parents[1])
    if problem is not None:
        raise DevSchemaRejected(problem)
    if not _permit_ok(permit):
        raise DevSchemaRejected("FORGED_EXECUTION_CONTEXT")
    _run_alembic_upgrade(connection)


def _run_alembic_upgrade(connection: object) -> None:
    """Alembic body. Callers must already hold a permit."""
    script = ScriptDirectory.from_config(_config(CANONICAL_VERSIONS))

    def upgrade(revision: object, _context: object) -> object:
        if not _revision_argument_ok(revision):
            raise DevSchemaRejected("REVISION_MISMATCH")
        return script._upgrade_revs(HEAD, revision)  # type: ignore[arg-type]

    with EnvironmentContext(
        _config(CANONICAL_VERSIONS),
        script,
        fn=upgrade,
        destination_rev=HEAD,
        as_sql=False,
    ):
        from alembic import context

        context.configure(connection=connection, transactional_ddl=True)  # type: ignore[arg-type]
        with context.begin_transaction():
            context.run_migrations()


def manifest_path_problem(path: str) -> str | None:
    """Reject a missing manifest and any manifest stored inside this source tree.

    Path strings are not trusted. UNC and ``\\\\?\\`` aliases are compared by
    file identity, and any identity error fails closed.
    """
    file_path = Path(path)
    if not file_path.is_file():
        return "MANIFEST_MISSING"
    root = Path(__file__).resolve().parents[1]
    current = file_path
    try:
        while True:
            if os.path.samefile(current, root):
                return "MANIFEST_INSIDE_SOURCE"
            parent = current.parent
            if parent == current:
                return None
            current = parent
    except OSError:
        return "MANIFEST_INSIDE_SOURCE"


def runtime_hashes() -> dict[str, str]:
    root = Path(__file__).resolve().parents[1]
    return {
        relative: hashlib.sha256((root / relative).read_bytes()).hexdigest()
        for relative in RUNTIME_FILES
    }


def run_authorized_migration(
    connection: object,
    *,
    bound: bool = False,
    permit: object = None,
) -> str:
    """Full attended body. A caller-supplied bound flag is not authorization."""
    _ = bound
    problem = lower_level_execution_problem(Path(__file__).resolve().parents[1])
    if problem is not None:
        raise DevSchemaRejected(problem)
    if not _permit_ok(permit):
        raise DevSchemaRejected("FORGED_EXECUTION_CONTEXT")
    content = migration_content_problem(Path(__file__).resolve().parents[1])
    if content is not None:
        raise DevSchemaRejected(content)
    owned = begin_owned(connection)
    try:
        verify_identity(connection)
        inventory = read_inventory(connection)
        problems = inventory_problems(inventory)
        if problems:
            raise DevSchemaRejected(problems[0])
        apply_revision_upgrade(connection, permit)
        apply_grants(connection)
        commit_owned(owned)
    except Exception:
        rollback_owned(owned)
        raise
    finally:
        close_connection(connection)
    return "TRANSACTION_CLOSED"


def invoke_development_environment(argv: tuple[str, ...] = ()) -> str:
    """Attended entry. Returns before any engine while the tree is unbound."""
    invocation = invocation_problems(argv)
    if invocation:
        return invocation[0]
    if os.environ.get("SWINGTRADE_DEV_SCHEMA_ATTEMPT") not in {None, "1"}:
        return "RETRY_REJECTED"
    for name in (
        "SWINGTRADE_DATABASE_EXECUTION_EFFECTIVE",
        "SWINGTRADE_STAGE_E_CERTIFIED",
        "SWINGTRADE_TRUST_ANCHOR_MODULUS",
    ):
        if name in os.environ:
            return "POLICY_OVERRIDE_REJECTED"
    for name in LIBPQ_OVERRIDES:
        if name in os.environ:
            return "LIBPQ_OVERRIDE_REJECTED"
    manifest = os.environ.get("SWINGTRADE_DEV_SCHEMA_MANIFEST")
    if manifest is None or manifest == "":
        return "MANIFEST_MISSING"
    location = manifest_path_problem(manifest)
    if location is not None:
        return location
    try:
        manifest_text = Path(manifest).read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return "AUTHORIZATION_MALFORMED"
    content = migration_content_problem(Path(__file__).resolve().parents[1])
    if content is not None:
        return content
    if not manifest_text.lstrip().startswith("{"):
        binding = evaluate_manifest(
            manifest_text,
            runtime_hashes(),
            identity=source_identity(),
        )
        if binding is not None:
            return binding
        return execution_attestation_problem(manifest_text) or "EXECUTION_NOT_AUTHORIZED"
    refusal = signed_manifest_problem(manifest_text)
    if refusal is not None:
        return refusal
    campaign_id = dev_plan.authorization_campaign_id(manifest_text)
    if campaign_id is None:
        return "AUTHORIZATION_MALFORMED"
    claimed = claim_campaign_attempt(campaign_id)
    if claimed is not None:
        return claimed
    try:
        return _migrate_claimed_campaign(manifest_text, campaign_id)
    finally:
        _release_campaign_lock()


def _migrate_claimed_campaign(manifest_text: str, campaign_id: str) -> str:
    """The campaign is already STARTED. Failure cannot return it to NOT_STARTED."""
    raw = os.environ.get(TARGET_ENV)
    if raw is None:
        finish_campaign_attempt(campaign_id, "ambiguous")
        return "missing_target"
    try:
        target = parse_target(raw)
    except DevSchemaRejected as exc:
        finish_campaign_attempt(campaign_id, "ambiguous")
        return sanitize(exc.code, "")
    digest = dev_plan.authorization_digest(manifest_text) or ""
    permit = _issue_permit(digest)
    try:
        result = _open_authorized_engine(target, permit)
    except DevSchemaRejected as exc:
        finish_campaign_attempt(campaign_id, "ambiguous")
        return exc.code
    except Exception:
        finish_campaign_attempt(campaign_id, "ambiguous")
        return "FAILED_RECONCILIATION_REQUIRED"
    if result != "TRANSACTION_CLOSED":
        finish_campaign_attempt(campaign_id, "ambiguous")
        return result
    finished = finish_campaign_attempt(campaign_id, "verified")
    if finished is not None:
        return finished
    return result


def _open_authorized_engine(target: Target, permit: object) -> str:
    """Open an engine only for a permit issued by this module."""
    if not _permit_ok(permit):
        return "FORGED_EXECUTION_CONTEXT"
    if target.database != REQUIRED_DATABASE:
        return "DATABASE_REJECTED"
    from sqlalchemy import create_engine
    from sqlalchemy.pool import NullPool

    raw = os.environ[TARGET_ENV]
    engine = create_engine(raw, poolclass=NullPool, echo=False, hide_parameters=True)
    connection = engine.connect()
    try:
        return run_authorized_migration(connection, permit=permit)
    finally:
        engine.dispose()


def target_from_process() -> Target:
    raw = os.environ.get(TARGET_ENV, "")
    return parse_target(raw)


GRANT_READ_SQL = (
    "SELECT table_name, privilege_type FROM information_schema.role_table_grants "
    "WHERE grantee = 'swingtrade_app' AND table_schema = 'public'"
)
TEMP_PRIVILEGE_SQL = (
    "SELECT has_database_privilege('swingtrade_migrator', 'swingtrade_receipt_dev', 'CONNECT'), "
    "has_schema_privilege('swingtrade_migrator', 'public', 'USAGE'), "
    "has_schema_privilege('swingtrade_migrator', 'public', 'CREATE')"
)
PIN_SEARCH_PATH_SQL = "SET search_path TO public"
APP_CREATE_SQL = "SELECT has_schema_privilege('swingtrade_app', 'public', 'CREATE')"
APP_USAGE_SQL = "SELECT has_schema_privilege('swingtrade_app', 'public', 'USAGE')"
TEST_DB_CONNECT_SQL = (
    "SELECT has_database_privilege('swingtrade_app', 'swingtrade_receipt_test', 'CONNECT')"
)
APPROACH_B_AUTH_ENV = "SWINGTRADE_DEV_SCHEMA_ONE_TIME_AUTHORIZATION"
APPROACH_B_OVERRIDE_ENV = (
    "SWINGTRADE_DATABASE_EXECUTION_EFFECTIVE",
    "SWINGTRADE_STAGE_E_CERTIFIED",
    "SWINGTRADE_TRUST_ANCHOR_MODULUS",
    "SWINGTRADE_APPROACH_B_TRUST_ANCHOR_MODULUS",
    "SWINGTRADE_DEV_SCHEMA_ONE_TIME_AUTHORIZED",
)


def source_tree_problem() -> str | None:
    """A dirty checkout is not the signed source identity."""
    root = Path(__file__).resolve().parents[1]
    try:
        dirty = subprocess.check_output(
            ["git", "-C", str(root), "status", "--porcelain"],
            text=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return "SOURCE_NOT_IMMUTABLE"
    if dirty.strip() != "":
        return "SOURCE_DIRTY"
    return None


def _approach_b_campaign_path() -> Path | None:
    raw = dev_plan.APPROACH_B_CAMPAIGN_STATE_PATH
    if raw == "":
        return None
    return Path(raw)


_APPROACH_B_LOCK_OWNED = False
_APPROACH_B_PERMITS: weakref.WeakSet[_ExecutionPermit] = weakref.WeakSet()


def _issue_approach_b_permit(digest: str) -> _ExecutionPermit:
    permit = _ExecutionPermit(digest)
    _APPROACH_B_PERMITS.add(permit)
    return permit


def _approach_b_permit_ok(permit: object) -> bool:
    if type(permit) is not _ExecutionPermit:
        return False
    return permit in _APPROACH_B_PERMITS and len(permit.digest) == 64


def approach_b_campaign_state_text() -> tuple[str | None, str | None]:
    path_text = dev_plan.APPROACH_B_CAMPAIGN_STATE_PATH
    if path_text == "":
        return None, None
    file_path = Path(path_text)
    root = Path(__file__).resolve().parents[1]
    current = file_path
    try:
        while True:
            if current.exists() and os.path.samefile(current, root):
                return None, "CAMPAIGN_STATE_INSIDE_SOURCE"
            parent = current.parent
            if parent == current:
                break
            current = parent
    except OSError:
        return None, "CAMPAIGN_STATE_INSIDE_SOURCE"
    if not file_path.is_file():
        journal = _journal_text(file_path)
        if journal.strip():
            return None, "CAMPAIGN_STATE_REJECTED"
        return None, None
    try:
        status_text = file_path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None, "CAMPAIGN_STATE_REJECTED"
    reset = dev_plan.journal_reset_problem(_journal_text(file_path), _status_token(status_text))
    if reset is not None:
        return None, reset
    return status_text, None


def _release_approach_b_lock() -> None:
    global _APPROACH_B_LOCK_OWNED
    if not _APPROACH_B_LOCK_OWNED:
        return
    path = _approach_b_campaign_path()
    _APPROACH_B_LOCK_OWNED = False
    if path is None:
        return
    try:
        _lock_path(path).unlink(missing_ok=True)
    except OSError:
        return


def claim_approach_b_campaign(campaign_id: str) -> str | None:
    """Persist STARTED before mutation. Never writes NOT_STARTED."""
    global _APPROACH_B_LOCK_OWNED
    path = _approach_b_campaign_path()
    if path is None:
        return "CAMPAIGN_STATE_ABSENT"
    lock = _lock_path(path)
    if lock.exists():
        try:
            current = path.read_text(encoding="utf-8") if path.is_file() else None
        except (OSError, UnicodeError):
            return "CAMPAIGN_STATE_REJECTED"
        status = _status_token(current)
        if status in {"", "NOT_STARTED"}:
            return "CONCURRENT_CAMPAIGN_REJECTED"
        return "CAMPAIGN_REPLAY_REJECTED"
    try:
        descriptor = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return "CONCURRENT_CAMPAIGN_REJECTED"
    os.close(descriptor)
    try:
        status_text = path.read_text(encoding="utf-8") if path.is_file() else None
        reset = dev_plan.journal_reset_problem(_journal_text(path), _status_token(status_text))
        if reset is not None:
            lock.unlink(missing_ok=True)
            return reset
        problem = dev_plan.campaign_status_problem(status_text, campaign_id)
        if problem is not None:
            lock.unlink(missing_ok=True)
            return problem
        _atomic_status(path, campaign_id, "STARTED")
        _append_journal(path, "STARTED")
    except OSError:
        return "CAMPAIGN_INTERRUPTED"
    _APPROACH_B_LOCK_OWNED = True
    return None


def finish_approach_b_campaign(campaign_id: str, event: str) -> str | None:
    path = _approach_b_campaign_path()
    if path is None or not path.is_file():
        return "CAMPAIGN_STATE_ABSENT"
    try:
        current = _status_token(path.read_text(encoding="utf-8"))
        status = dev_plan.next_campaign_status(current, event)
        _atomic_status(path, campaign_id, status)
        _append_journal(path, status)
    except DevSchemaRejected as exc:
        return exc.code
    except (OSError, UnicodeError):
        return "CAMPAIGN_INTERRUPTED"
    _release_approach_b_lock()
    return None


def signed_approach_b_problem(text: str) -> str | None:
    """Verify Approach B. None does not open a database."""
    standing = approach_b_standing_problem()
    if standing is not None:
        return standing
    if dev_plan.APPROACH_B_TRUST_ANCHOR_MODULUS is not None:
        pin = dev_plan.approach_b_pin_problem(
            dev_plan.APPROACH_B_TRUST_ANCHOR_MODULUS,
            dev_plan.APPROACH_B_TRUST_ANCHOR_FINGERPRINT,
        )
        if pin is not None:
            return pin
    dirty = source_tree_problem()
    if dirty is not None:
        return dirty
    state_text, state_error = approach_b_campaign_state_text()
    if state_error is not None:
        return state_error
    root = Path(__file__).resolve().parents[1]
    content = migration_content_problem(root)
    return approach_b_authorization_problem(
        text,
        modulus=dev_plan.APPROACH_B_TRUST_ANCHOR_MODULUS,
        exponent=TRUST_ANCHOR_EXPONENT,
        identity=source_identity(),
        windows_identity=current_windows_identity(),
        now=dev_plan.current_time(),
        campaign_text=state_text,
        migration_ok=content is None,
        runtime_hashes=runtime_hashes(),
    )


def read_temporary_privileges(connection: object) -> tuple[bool, bool, bool]:
    row = _one(connection, TEMP_PRIVILEGE_SQL)
    return bool(row[0]), bool(row[1]), bool(row[2])


def pin_public_search_path(connection: object) -> None:
    execute = getattr(connection, "execute", None)
    if not callable(execute):
        raise DevSchemaRejected("connection_failed")
    execute(text(PIN_SEARCH_PATH_SQL))


def read_application_create(connection: object) -> bool:
    return bool(_one(connection, APP_CREATE_SQL)[0])


def read_application_usage(connection: object) -> bool:
    return bool(_one(connection, APP_USAGE_SQL)[0])


def read_test_database_connect(connection: object) -> bool:
    return bool(_one(connection, TEST_DB_CONNECT_SQL)[0])


def read_application_grants(connection: object) -> dict[str, dict[str, bool]]:
    execute = getattr(connection, "execute", None)
    if not callable(execute):
        raise DevSchemaRejected("identity_check_failed")
    result = execute(text(GRANT_READ_SQL))
    rows = result.fetchall()
    grants: dict[str, dict[str, bool]] = {}
    for row in rows:
        table = str(row[0])
        privilege = str(row[1]).upper()
        held = grants.setdefault(table, {})
        held[privilege] = True
    return grants


def verify_approach_b_privileges(connection: object) -> None:
    connect_allowed, usage_allowed, create_allowed = read_temporary_privileges(connection)
    problem = temporary_migrator_privilege_problem(
        connect_allowed=connect_allowed,
        schema_create_allowed=create_allowed,
        schema_usage_allowed=usage_allowed,
    )
    if problem is not None:
        raise DevSchemaRejected(problem)
    create_problem = application_schema_create_problem(read_application_create(connection))
    if create_problem is not None:
        raise DevSchemaRejected(create_problem)
    denial = application_test_database_denial_problem(read_test_database_connect(connection))
    if denial is not None:
        raise DevSchemaRejected(denial)


def verify_fresh_schema(
    connection: object,
    *,
    unrelated_before: frozenset[str],
    unrelated_after: frozenset[str],
) -> None:
    """Independent post-commit verification on a connection that did not migrate."""
    verify_identity(connection)
    inventory = read_inventory(connection)
    grants = read_application_grants(connection)
    problem = post_migration_problem(
        revision=inventory.revision,
        tables=inventory.tables,
        grants=grants,
        unrelated_before=unrelated_before,
        unrelated_after=unrelated_after,
    )
    if problem is not None:
        raise DevSchemaRejected(problem)
    denial = application_test_database_denial_problem(read_test_database_connect(connection))
    if denial is not None:
        raise DevSchemaRejected(denial)


def apply_approach_b_upgrade(connection: object, permit: object = None) -> None:
    if not _approach_b_permit_ok(permit):
        raise DevSchemaRejected("FORGED_EXECUTION_CONTEXT")
    if dev_plan.APPROACH_B_TRUST_ANCHOR_MODULUS is None:
        raise DevSchemaRejected("TRUST_ANCHOR_ABSENT")
    _run_alembic_upgrade(connection)


def run_approach_b_migration(
    connection: object,
    *,
    permit: object = None,
    unrelated_before: frozenset[str] = frozenset(),
) -> str:
    """Transactional Approach B body. A forged permit cannot migrate."""
    if dev_plan.APPROACH_B_TRUST_ANCHOR_MODULUS is None:
        raise DevSchemaRejected("TRUST_ANCHOR_ABSENT")
    if not _approach_b_permit_ok(permit):
        raise DevSchemaRejected("FORGED_EXECUTION_CONTEXT")
    global _APPROACH_B_UNRELATED_BEFORE
    content = migration_content_problem(Path(__file__).resolve().parents[1])
    if content is not None:
        raise DevSchemaRejected(content)
    owned = begin_owned(connection)
    try:
        verify_identity(connection)
        verify_approach_b_privileges(connection)
        inventory = read_inventory(connection)
        problems = inventory_problems(inventory)
        if problems:
            raise DevSchemaRejected(problems[0])
        _APPROACH_B_UNRELATED_BEFORE = inventory.tables - EXPECTED_TABLES - {"alembic_version"}
        apply_approach_b_upgrade(connection, permit)
        apply_grants(connection)
        commit_owned(owned)
    except Exception:
        rollback_owned(owned)
        raise
    finally:
        close_connection(connection)
    return "TRANSACTION_CLOSED"


_APPROACH_B_UNRELATED_BEFORE: frozenset[str] = frozenset()


def read_unrelated_snapshot(connection: object) -> frozenset[str]:
    inventory = read_inventory(connection)
    return inventory.tables - EXPECTED_TABLES - {"alembic_version"}


def write_approach_b_evidence(
    *,
    outcome: str,
    campaign_id: str,
    campaign_status: str,
    database_connected: bool,
    migration_executed: bool,
    privileges_changed: bool,
) -> str | None:
    """Append a secret-free outcome record. An empty path writes nothing."""
    raw = dev_plan.APPROACH_B_EVIDENCE_PATH
    if raw == "":
        return None
    path = Path(raw)
    root = Path(__file__).resolve().parents[1]
    current = path
    try:
        while True:
            if current.exists() and os.path.samefile(current, root):
                return "EVIDENCE_INSIDE_SOURCE"
            parent = current.parent
            if parent == current:
                break
            current = parent
    except OSError:
        return "EVIDENCE_INSIDE_SOURCE"
    identity = source_identity()
    record = {
        "campaign_id": campaign_id,
        "campaign_status": campaign_status,
        "database_connected": database_connected,
        "database_execution_effective": False,
        "git_commit": "" if identity is None else identity[0],
        "git_tree": "" if identity is None else identity[1],
        "migration_executed": migration_executed,
        "outcome": outcome,
        "privileges_changed": privileges_changed,
        "stage_e_certified": False,
    }
    text = json.dumps(record, sort_keys=True, separators=(",", ":"))
    lowered = text.lower()
    if "://" in text or "password" in lowered or "private" in lowered:
        return "REDACTED_DIAGNOSTIC"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(text + "\n")
    except OSError:
        return "EVIDENCE_WRITE_FAILED"
    return None


def restore_dedicated_service_problem(
    dedicated_status: str,
    dedicated_start: str,
    protected_status: str,
    protected_start: str,
) -> str | None:
    return service_isolation_problem(
        dedicated_name="postgresql-swingtrade-16",
        dedicated_status=dedicated_status,
        dedicated_start=dedicated_start,
        protected_name="postgresql-x64-16",
        protected_status=protected_status,
        protected_start=protected_start,
        phase="after",
    )


def initialize_approach_b_deployment() -> str | None:
    """Create empty deployment files. Existence is not execution authority."""
    root = Path(__file__).resolve().parents[1]
    campaign_problem = dev_plan.approach_b_path_problem(
        dev_plan.APPROACH_B_CAMPAIGN_STATE_PATH,
        source_root=root,
    )
    if campaign_problem is not None:
        return campaign_problem
    evidence_problem = dev_plan.approach_b_path_problem(
        dev_plan.APPROACH_B_EVIDENCE_PATH,
        source_root=root,
    )
    if evidence_problem is not None:
        return (
            "EVIDENCE_PATH_ABSENT"
            if evidence_problem == "CAMPAIGN_STATE_ABSENT"
            else evidence_problem
        )
    campaign = Path(dev_plan.APPROACH_B_CAMPAIGN_STATE_PATH)
    evidence = Path(dev_plan.APPROACH_B_EVIDENCE_PATH)
    problem = dev_plan.approach_b_initialize_problem(
        campaign_exists=campaign.exists(),
        journal_text=_journal_text(campaign),
        lock_exists=_lock_path(campaign).exists(),
        evidence_exists=evidence.exists(),
    )
    if problem is not None:
        return problem
    try:
        campaign.parent.mkdir(parents=True, exist_ok=True)
        evidence.parent.mkdir(parents=True, exist_ok=True)
        campaign.write_text(
            "campaign_id=LANE4ONEBOOT\nstatus=NOT_STARTED\n",
            encoding="utf-8",
            newline="\n",
        )
        evidence.write_text("", encoding="utf-8", newline="\n")
    except OSError:
        return "CAMPAIGN_STATE_REJECTED"
    return None


def invoke_one_time_bootstrap(argv: tuple[str, ...] = ()) -> str:
    """Approach B attended entry. Production remains closed without a pinned key."""
    outcome = _invoke_one_time_bootstrap_body(argv)
    campaign_id = ""
    manifest = os.environ.get(APPROACH_B_AUTH_ENV)
    if manifest:
        try:
            campaign_id = dev_plan.authorization_campaign_id(
                Path(manifest).read_text(encoding="utf-8")
            ) or ""
        except (OSError, UnicodeError):
            campaign_id = ""
    status_text, _error = approach_b_campaign_state_text()
    campaign_status = _status_token(status_text) or "NOT_STARTED"
    evidence = write_approach_b_evidence(
        outcome=outcome,
        campaign_id=campaign_id,
        campaign_status=campaign_status,
        database_connected=outcome == "TRANSACTION_CLOSED",
        migration_executed=outcome == "TRANSACTION_CLOSED",
        privileges_changed=outcome == "TRANSACTION_CLOSED",
    )
    if evidence is not None and outcome == "TRANSACTION_CLOSED":
        return evidence
    return outcome


def _invoke_one_time_bootstrap_body(argv: tuple[str, ...] = ()) -> str:
    invocation = invocation_problems(argv)
    if invocation:
        return invocation[0]
    if os.environ.get("SWINGTRADE_DEV_SCHEMA_ATTEMPT") not in {None, "1"}:
        return "RETRY_REJECTED"
    for name in APPROACH_B_OVERRIDE_ENV:
        if name in os.environ:
            return "POLICY_OVERRIDE_REJECTED"
    for name in LIBPQ_OVERRIDES:
        if name in os.environ:
            return "LIBPQ_OVERRIDE_REJECTED"
    standing = approach_b_standing_problem()
    if standing is not None:
        return standing
    manifest = os.environ.get(APPROACH_B_AUTH_ENV)
    if manifest is None or manifest == "":
        return "AUTHORIZATION_MISSING"
    location = manifest_path_problem(manifest)
    if location is not None:
        return location
    try:
        manifest_text = Path(manifest).read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return "AUTHORIZATION_MALFORMED"
    refusal = signed_approach_b_problem(manifest_text)
    if refusal is not None:
        return refusal
    root = Path(__file__).resolve().parents[1]
    campaign_path = dev_plan.approach_b_path_problem(
        dev_plan.APPROACH_B_CAMPAIGN_STATE_PATH,
        source_root=root,
    )
    if campaign_path is not None:
        return campaign_path
    evidence_path = dev_plan.approach_b_path_problem(
        dev_plan.APPROACH_B_EVIDENCE_PATH,
        source_root=root,
    )
    if evidence_path is not None:
        return "EVIDENCE_PATH_ABSENT" if evidence_path == "CAMPAIGN_STATE_ABSENT" else evidence_path
    campaign_id = dev_plan.authorization_campaign_id(manifest_text)
    if campaign_id is None:
        return "AUTHORIZATION_MALFORMED"
    claimed = claim_approach_b_campaign(campaign_id)
    if claimed is not None:
        return claimed
    try:
        return _migrate_approach_b_campaign(manifest_text, campaign_id)
    finally:
        _release_approach_b_lock()


def _migrate_approach_b_campaign(manifest_text: str, campaign_id: str) -> str:
    raw = os.environ.get(TARGET_ENV)
    if raw is None:
        finish_approach_b_campaign(campaign_id, "ambiguous")
        return "missing_target"
    try:
        target = parse_target(raw)
    except DevSchemaRejected as exc:
        finish_approach_b_campaign(campaign_id, "ambiguous")
        return sanitize(exc.code, "")
    digest = dev_plan.authorization_digest(manifest_text) or ""
    permit = _issue_approach_b_permit(digest)
    try:
        result = _open_approach_b_engine(target, permit)
    except DevSchemaRejected as exc:
        finish_approach_b_campaign(campaign_id, "ambiguous")
        return exc.code
    except Exception:
        finish_approach_b_campaign(campaign_id, "ambiguous")
        return "FAILED_RECONCILIATION_REQUIRED"
    if result != "TRANSACTION_CLOSED":
        finish_approach_b_campaign(campaign_id, "ambiguous")
        return result
    finished = finish_approach_b_campaign(campaign_id, "verified")
    if finished is not None:
        return finished
    return result


def _open_approach_b_engine(target: Target, permit: object) -> str:
    if not _approach_b_permit_ok(permit):
        return "FORGED_EXECUTION_CONTEXT"
    if target.database != REQUIRED_DATABASE:
        return "DATABASE_REJECTED"
    from sqlalchemy import create_engine
    from sqlalchemy.pool import NullPool

    raw = os.environ[TARGET_ENV]
    engine = create_engine(raw, poolclass=NullPool, echo=False, hide_parameters=True)
    try:
        connection = engine.connect()
        migrated = run_approach_b_migration(connection, permit=permit)
        if migrated != "TRANSACTION_CLOSED":
            return migrated
        fresh = engine.connect()
        try:
            verify_fresh_schema(
                fresh,
                unrelated_before=_APPROACH_B_UNRELATED_BEFORE,
                unrelated_after=read_unrelated_snapshot(fresh),
            )
        finally:
            close_connection(fresh)
    finally:
        engine.dispose()
    return "TRANSACTION_CLOSED"


def _refuse_direct_alembic_entry() -> None:
    """Alembic executes this module. That path is not the attended entry."""
    from alembic import context

    try:
        context.get_context()
    except NameError:
        return
    raise DevSchemaRejected("UNATTENDED_ENTRY_REJECTED")


_refuse_direct_alembic_entry()
