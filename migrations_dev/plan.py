"""Pure development-schema checks. This module does not connect or migrate."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

REQUIRED_HOST = "127.0.0.1"
REQUIRED_PORT = 5433
REQUIRED_DATABASE = "swingtrade_receipt_dev"
REQUIRED_ROLE = "swingtrade_migrator"
REQUIRED_SYSTEM_IDENTIFIER = 7707684291752896980
APPLICATION_ROLE = "swingtrade_app"
HEAD = "0004_instruction_receipts"
SOURCE_GRANT = "LANE1_DEV_SCHEMA_MIGRATION_ENTRY_SOURCE_AUTHORIZED"
EXECUTION_GRANT = "OPERATOR_LANE4_DEV_SCHEMA_BOOTSTRAP_AUTHORIZED"
TARGET_ENV = "SWINGTRADE_DEV_POSTGRES_URL"
REFUSED_URL = "postgresql+psycopg://invalid.invalid:1/refused"
CHAIN: tuple[tuple[str, str | None], ...] = (
    ("0001_offline_foundation", None),
    ("0002_canonical_order_intents", "0001_offline_foundation"),
    ("0003_durable_dry_run_observation", "0002_canonical_order_intents"),
    (HEAD, "0003_durable_dry_run_observation"),
)
EXPECTED_TABLES = frozenset(
    {
        "domain_events",
        "idempotency_records",
        "outbox_items",
        "order_intents",
        "instruction_receipts",
    }
)
BOOTSTRAP_ROLES = frozenset(
    {
        "admin",
        "azure_pg_admin",
        "azure_superuser",
        "cloudsqlsuperuser",
        "enterprisedb",
        "pgadmin",
        "pgsql",
        "postgres",
        "rds_superuser",
        "rdsadmin",
        "root",
        "sa",
        "supabase_admin",
        "swingtrade_cluster_admin",
    }
)
REJECTED_EXECUTORS = frozenset(
    {
        APPLICATION_ROLE,
        "swingtrade_owner",
        "swingtrade_test_runner",
        "swingtrade_cluster_admin",
    }
)
GRANT_SQL: tuple[str, ...] = (
    "GRANT SELECT, INSERT ON domain_events TO swingtrade_app",
    "GRANT SELECT, INSERT ON idempotency_records TO swingtrade_app",
    "GRANT SELECT, INSERT ON order_intents TO swingtrade_app",
    "GRANT SELECT, INSERT, UPDATE ON outbox_items TO swingtrade_app",
    "GRANT SELECT, INSERT ON instruction_receipts TO swingtrade_app",
)
# Empty until a later integrated commit pins an external Operator attestation.
# A manifest cannot supply this value.
EXECUTION_ATTESTATION_SHA256 = ""
ACCEPTED_MIGRATION_SHA256 = {
    "migrations/versions/0001_offline_foundation.py": (
        "9d246b4f9293095fc0ccf9e57fcde9cfa7219aa43fe1cc8b4a00fb742176f47a"
    ),
    "migrations/versions/0002_canonical_order_intents.py": (
        "59d9e475e91eb3c85decff378e46e2ded166801cab72d47be57240b342aff519"
    ),
    "migrations/versions/0003_durable_dry_run_observation.py": (
        "613cc1bac24a434632191be5dacaef22ae77d73fd43fb16099138f7d0786513e"
    ),
    "migrations/versions/0004_instruction_receipts.py": (
        "b7393dc3b914c5542482743078ec5bec7e18953f6366f06b28c0bc0a55c3220a"
    ),
}
RUNTIME_FILES = (
    "alembic.dev.ini",
    "migrations_dev/__init__.py",
    "migrations_dev/env.py",
    "migrations_dev/plan.py",
)
LIBPQ_OVERRIDES = (
    "PGDATABASE",
    "PGHOST",
    "PGHOSTADDR",
    "PGOPTIONS",
    "PGPASSFILE",
    "PGPASSWORD",
    "PGPORT",
    "PGSERVICE",
    "PGSERVICEFILE",
    "PGUSER",
)


class DevSchemaRejected(RuntimeError):
    """Fail-closed refusal. The message is a stable code and nothing else."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class Target:
    host: str
    port: int
    database: str
    role: str


@dataclass(frozen=True)
class Inventory:
    revision: str | None
    tables: frozenset[str]
    outcome: str = "none"


def parse_target(raw: str) -> Target:
    """Accept only the dedicated development target. The ini URL is not read here."""
    if type(raw) is not str or raw.strip() == "" or any(character.isspace() for character in raw):
        raise DevSchemaRejected("malformed_url")
    if "://" not in raw or raw.startswith(REFUSED_URL):
        raise DevSchemaRejected("malformed_url")
    scheme, remainder = raw.split("://", 1)
    if scheme != "postgresql+psycopg":
        raise DevSchemaRejected("malformed_url")
    if "@" not in remainder or "/" not in remainder:
        raise DevSchemaRejected("malformed_url")
    userinfo, hostpart = remainder.split("@", 1)
    hostport, database = hostpart.split("/", 1)
    if ":" in userinfo:
        role, _password = userinfo.split(":", 1)
    else:
        role = userinfo
    if ":" not in hostport:
        raise DevSchemaRejected("port_5432")
    host, port_text = hostport.rsplit(":", 1)
    if not port_text.isdigit():
        raise DevSchemaRejected("wrong_port")
    port = int(port_text)
    if host.casefold() == "localhost":
        raise DevSchemaRejected("localhost_alias")
    if host != REQUIRED_HOST:
        raise DevSchemaRejected("HOST_REJECTED")
    if port == 5432:
        raise DevSchemaRejected("PORT_5432_REJECTED")
    if port != REQUIRED_PORT:
        raise DevSchemaRejected("wrong_port")
    if database == "swingtrade_receipt_test":
        raise DevSchemaRejected("TEST_DATABASE_REJECTED")
    if database != REQUIRED_DATABASE:
        raise DevSchemaRejected("DATABASE_REJECTED")
    if role.casefold() in BOOTSTRAP_ROLES or role.casefold() == "supabase_admin":
        raise DevSchemaRejected("SUPERUSER_REJECTED")
    if role == APPLICATION_ROLE:
        raise DevSchemaRejected("APP_EXECUTOR_REJECTED")
    if role in REJECTED_EXECUTORS or role != REQUIRED_ROLE:
        raise DevSchemaRejected("EXECUTOR_REJECTED")
    return Target(host, port, database, role)


def chain_problems(chain: tuple[tuple[str, str | None], ...]) -> list[str]:
    problems: list[str] = []
    names = [revision for revision, _parent in chain]
    if any(revision.startswith("0005") or revision > HEAD for revision in names):
        problems.append("REVISION_BEYOND_CEILING")
    expected = [revision for revision, _parent in CHAIN]
    if names != expected and set(names) != set(expected):
        problems.append("CHAIN_INCOMPLETE")
    if chain != CHAIN:
        problems.append("CHAIN_ORDER_REJECTED")
    parents = dict(chain)
    for revision, parent in CHAIN:
        if revision in parents and parents[revision] != parent:
            problems.append("PREDECESSOR_REJECTED")
    return list(dict.fromkeys(problems))


def _application_tables(tables: frozenset[str]) -> frozenset[str]:
    return tables - {"alembic_version"}


def inventory_problems(inventory: Inventory) -> list[str]:
    if inventory.outcome == "ambiguous":
        return ["AMBIGUOUS_RETRY_REJECTED"]
    application = _application_tables(inventory.tables)
    if inventory.revision not in {None, HEAD}:
        return ["REVISION_MISMATCH", "PREDECESSOR_REJECTED"]
    if inventory.revision == HEAD and application == EXPECTED_TABLES:
        return ["SCHEMA_ALREADY_PRESENT"]
    if application or inventory.revision is not None or "alembic_version" in inventory.tables:
        return ["UNEXPECTED_OBJECTS"]
    return []


def reconcile(inventory: Inventory) -> str:
    if inventory.outcome == "ambiguous":
        return "AMBIGUOUS_RETRY_REJECTED"
    application = _application_tables(inventory.tables)
    if inventory.revision is None and not application and "alembic_version" not in inventory.tables:
        return "EMPTY_REQUIRES_AUTHORIZATION"
    if inventory.revision == HEAD and application == EXPECTED_TABLES:
        return "SCHEMA_PRESENT_DO_NOT_UPGRADE"
    if inventory.revision not in {None, HEAD}:
        return "REVISION_MISMATCH"
    return "UNEXPECTED_OBJECTS"


def sql_problems(sql: str) -> list[str]:
    folded = sql.upper()
    problems: list[str] = []
    unsafe = ("DROP ", "TRUNCATE", "DELETE FROM", "GRANT ALL", "ALTER ROLE", "CREATE ROLE")
    if any(token in folded for token in unsafe):
        problems.append("UNSAFE_SQL")
    version_write = "ALEMBIC_VERSION" in folded and ("INSERT INTO" in folded or "UPDATE " in folded)
    if version_write and folded.count("CREATE TABLE") < 5:
        problems.append("STAMP_REJECTED")
    return problems


def grant_problems(statements: tuple[str, ...]) -> list[str]:
    if statements != GRANT_SQL:
        return ["PRIVILEGE_REJECTED"]
    joined = " ".join(statements).upper()
    if any(token in joined for token in ("DELETE", "TRUNCATE", "CREATE", "DROP", "ALTER", "ALL")):
        return ["PRIVILEGE_REJECTED"]
    return []


def invocation_problems(argv: tuple[str, ...]) -> list[str]:
    if any(argument == "stamp" for argument in argv):
        return ["STAMP_REJECTED"]
    for argument in argv:
        normalized = argument.replace("\\", "/")
        if normalized.endswith("migrations/env.py"):
            return ["UNEXPECTED_INVOCATION"]
    return []


def _hex40(value: str) -> bool:
    return len(value) == 40 and all(character in "0123456789abcdef" for character in value)


def execution_attestation_problem(manifest_text: str) -> str | None:
    """Refuse until a separately integrated commit pins an external attestation.

    The pin is source, not an environment variable. A fabricated manifest cannot
    satisfy it.
    """
    if len(EXECUTION_ATTESTATION_SHA256) != 64:
        return "ATTESTATION_ABSENT"
    digest = hashlib.sha256(manifest_text.encode("utf-8")).hexdigest()
    if digest != EXECUTION_ATTESTATION_SHA256:
        return "ATTESTATION_REJECTED"
    return None


def migration_content_problem(root: Path) -> str | None:
    """Reject any byte change to the four accepted revision files."""
    for relative, expected in ACCEPTED_MIGRATION_SHA256.items():
        file_path = root / relative
        if not file_path.is_file():
            return "MIGRATION_CONTENT_MISMATCH"
        digest = hashlib.sha256(file_path.read_bytes()).hexdigest()
        if digest != expected:
            return "MIGRATION_CONTENT_MISMATCH"
    return None


def evaluate_manifest(
    text: str,
    actual: Mapping[str, str],
    *,
    identity: tuple[str, str] | None,
) -> str | None:
    """Judge an external manifest. Returning None does not authorize execution."""
    if "://" in text or "password" in text.lower():
        return "MANIFEST_REJECTED"
    fields: dict[str, str] = {}
    hashes: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if line == "" or line.startswith("#"):
            continue
        if "=" not in line:
            return "MANIFEST_REJECTED"
        key, value = line.split("=", 1)
        if key == "sha256":
            if ":" not in value:
                return "MANIFEST_REJECTED"
            path, digest = value.split(":", 1)
            hashes[path] = digest.lower()
        else:
            fields[key] = value
    if fields.get("status") != "BOUND" or fields.get("execution") != "AUTHORIZED":
        return "BINDING_NOT_AUTHORIZED"
    if not _hex40(fields.get("git_commit", "")) or not _hex40(fields.get("git_tree", "")):
        return "SOURCE_NOT_IMMUTABLE"
    if identity is None or not _hex40(identity[0]) or not _hex40(identity[1]):
        return "SOURCE_NOT_IMMUTABLE"
    if fields.get("git_commit") != identity[0] or fields.get("git_tree") != identity[1]:
        return "SOURCE_MISMATCH"
    if (
        fields.get("source_grant") != SOURCE_GRANT
        or fields.get("execution_grant") != EXECUTION_GRANT
    ):
        return "BINDING_NOT_AUTHORIZED"
    if set(hashes) != set(RUNTIME_FILES):
        return "MANIFEST_MISMATCH"
    for path, digest in hashes.items():
        if actual.get(path) != digest:
            return "MANIFEST_MISMATCH"
    return None


def process_grant_problem(
    *,
    source_grant: str | None,
    execution_grant: str | None,
    attempt: int,
) -> str | None:
    if attempt != 1:
        return "RETRY_REJECTED"
    if source_grant != SOURCE_GRANT:
        return "SOURCE_AUTHORIZATION_MISSING"
    if execution_grant != EXECUTION_GRANT:
        return "EXECUTION_AUTHORIZATION_MISSING"
    return None


def sanitize(text: str, secret: str) -> str:
    if secret and secret in text:
        text = text.replace(secret, "REDACTED")
    if "://" in text or "password=" in text.lower():
        return "REDACTED_DIAGNOSTIC"
    return text
