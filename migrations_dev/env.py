"""Fail-closed development migration entry point.

This file is staged outside the repository. Importing it does not migrate.
Git identity is read from an external manifest and is not stored in this tree.
It does not load or modify migrations/env.py.
"""

from __future__ import annotations

import hashlib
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
    GRANT_SQL,
    HEAD,
    LIBPQ_OVERRIDES,
    REFUSED_URL,
    REQUIRED_DATABASE,
    REQUIRED_HOST,
    REQUIRED_PORT,
    REQUIRED_ROLE,
    REQUIRED_SYSTEM_IDENTIFIER,
    RUNTIME_FILES,
    TARGET_ENV,
    DevSchemaRejected,
    Inventory,
    Target,
    evaluate_manifest,
    execution_attestation_problem,
    grant_problems,
    inventory_problems,
    invocation_problems,
    lower_level_execution_problem,
    migration_content_problem,
    parse_target,
    sanitize,
    sql_problems,
)

CANONICAL_VERSIONS = Path(__file__).resolve().parents[1] / "migrations" / "versions"
IDENTITY_SQL = (
    "SELECT current_user, current_database(), inet_server_addr()::text, inet_server_port()"
)
IDENTIFIER_SQL = "SELECT system_identifier FROM pg_control_system()"
REVISION_SQL = "SELECT to_regclass('alembic_version')"
VERSION_SQL = "SELECT version_num FROM alembic_version"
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
        or server_port != REQUIRED_PORT
    ):
        raise DevSchemaRejected("identity_check_failed")
    identifier = _one(connection, IDENTIFIER_SQL)
    if len(identifier) != 1 or type(identifier[0]) is not int:
        raise DevSchemaRejected("SYSTEM_IDENTIFIER_REJECTED")
    if identifier[0] != REQUIRED_SYSTEM_IDENTIFIER:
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


def _refuse_direct_alembic_entry() -> None:
    """Alembic executes this module. That path is not the attended entry."""
    from alembic import context

    try:
        context.get_context()
    except NameError:
        return
    raise DevSchemaRejected("UNATTENDED_ENTRY_REJECTED")


_refuse_direct_alembic_entry()
