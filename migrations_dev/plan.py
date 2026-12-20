"""Pure development-schema checks. This module does not connect or migrate."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

REQUIRED_HOST = "127.0.0.1"
REQUIRED_PORT = 5433
REQUIRED_DATABASE = "swingtrade_receipt_dev"
REQUIRED_ROLE = "swingtrade_migrator"
REQUIRED_SYSTEM_IDENTIFIER = 7707684291752896980
DISPOSABLE_FIXTURE_ENV = "SWINGTRADE_DISPOSABLE_FIXTURE"
DISPOSABLE_IDENTIFIER_ENV = "SWINGTRADE_DISPOSABLE_SYSTEM_IDENTIFIER"
DISPOSABLE_FIXTURE_LABEL = "DISPOSABLE_TEST_FIXTURE"
DISPOSABLE_PORT = 55433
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
    "GRANT SELECT ON alembic_version TO swingtrade_app",
)
# No PostgreSQL public key is integrated. An Alpaca modulus is not authority.
TRUST_ANCHOR_MODULUS: int | None = None
TRUST_ANCHOR_EXPONENT = 65537
DOMAIN = "SWINGTRADE_PG_DEV_SCHEMA_BOOTSTRAP_V1"
ADMINISTRATIVE_ACTOR = "swingtrade_cluster_admin"
REPLAY_POLICY = "NO_AUTOMATIC_RETRY"
CAMPAIGN_STATE_PATH = ""
STAGE_E_CERTIFIED = False
DATABASE_EXECUTION_EFFECTIVE = False
_MIN_MODULUS_BITS = 3072
_DIGESTINFO = bytes.fromhex("3031300d060960864801650304020105000420")
_PAYLOAD_KEYS = frozenset(
    {
        "administrative_actor",
        "campaign_id",
        "database",
        "decision",
        "domain",
        "executor",
        "expires_at",
        "git_commit",
        "git_tree",
        "grants",
        "host",
        "issued_at",
        "maximum_attempts",
        "not_before",
        "port",
        "public_key_fingerprint",
        "replay_policy",
        "revision_ceiling",
        "revisions",
        "system_identifier",
        "windows_identity",
    }
)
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
    if port != required_runtime_port():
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
    """A digest is not Operator identity and cannot authorize execution.

    The manifest text is intentionally ignored. No PostgreSQL public key is
    integrated, so this function does not return a success result.
    """
    _ = manifest_text
    return "TRUST_ANCHOR_ABSENT"


def current_time() -> datetime:
    """System clock used for the authorization window."""
    return datetime.now(UTC)


def trust_anchor_problem(modulus: int | None, exponent: int) -> str | None:
    """Accept only an integrated RSA modulus of at least 3072 bits."""
    if type(modulus) is not int or type(exponent) is not int:
        return "TRUST_ANCHOR_ABSENT"
    if modulus.bit_length() < _MIN_MODULUS_BITS or exponent != 65537:
        return "TRUST_ANCHOR_ABSENT"
    return None


def trust_anchor_fingerprint(modulus: int, exponent: int) -> str:
    """Fingerprint of the pinned key. The authorization cannot supply the key."""
    size = (modulus.bit_length() + 7) // 8
    material = modulus.to_bytes(size, "big") + exponent.to_bytes(4, "big")
    return hashlib.sha256(material).hexdigest()


def canonical_payload(payload: Mapping[str, object]) -> bytes:
    """Deterministic UTF-8 JSON. Key order in the file is not significant."""
    return json.dumps(
        payload,
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")


def verify_pkcs1_sha256(
    message: bytes,
    signature: bytes,
    modulus: int,
    exponent: int,
) -> bool:
    """RSA PKCS#1 v1.5 SHA-256. Copied pattern; 3072-bit floor; no new dependency."""
    if trust_anchor_problem(modulus, exponent) is not None:
        return False
    size = (modulus.bit_length() + 7) // 8
    if len(signature) != size:
        return False
    signature_int = int.from_bytes(signature, "big")
    if signature_int <= 0 or signature_int >= modulus:
        return False
    encoded = pow(signature_int, exponent, modulus).to_bytes(size, "big")
    digest = hashlib.sha256(message).digest()
    tail = _DIGESTINFO + digest
    if len(tail) + 11 > size:
        return False
    padding = b"\xff" * (size - len(tail) - 3)
    expected = b"\x00\x01" + padding + b"\x00" + tail
    return hmac.compare_digest(encoded, expected)


def _enabled(value: bool) -> bool:
    return value


def execution_block() -> str | None:
    """A valid signature does not certify Stage E or database execution."""
    if _enabled(STAGE_E_CERTIFIED) and _enabled(DATABASE_EXECUTION_EFFECTIVE):
        return None
    if not _enabled(STAGE_E_CERTIFIED):
        return "SECURITY_PREREQUISITE_BLOCKED"
    return "EXECUTION_NOT_AUTHORIZED"


def lower_level_execution_problem(root: Path) -> str | None:
    """Direct migration helpers stop here. They do not accept bound=True."""
    content = migration_content_problem(root)
    if content is not None:
        return content
    anchor = trust_anchor_problem(TRUST_ANCHOR_MODULUS, TRUST_ANCHOR_EXPONENT)
    if anchor is not None:
        return anchor
    return execution_block()


def campaign_status_problem(text: str | None, campaign_id: str) -> str | None:
    """One-shot state. Anything other than NOT_STARTED refuses another attempt."""
    if text is None:
        return "CAMPAIGN_STATE_ABSENT"
    fields: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if line == "":
            continue
        if "=" not in line:
            return "CAMPAIGN_STATE_REJECTED"
        key, value = line.split("=", 1)
        if key in fields:
            return "CAMPAIGN_STATE_REJECTED"
        fields[key] = value
    if set(fields) != {"campaign_id", "status"}:
        return "CAMPAIGN_STATE_REJECTED"
    if fields["campaign_id"] != campaign_id:
        return "CAMPAIGN_MISMATCH"
    status = fields["status"]
    if status == "NOT_STARTED":
        return None
    if status == "REFUSED":
        return "CAMPAIGN_REVOKED"
    if status in {
        "STARTED",
        "COMMITTED_VERIFIED",
        "FAILED_RECONCILIATION_REQUIRED",
    }:
        return "CAMPAIGN_REPLAY_REJECTED"
    return "CAMPAIGN_STATE_REJECTED"


def next_campaign_status(status: str, event: str) -> str:
    """Pure transition. A crash after STARTED cannot return to NOT_STARTED."""
    table = {
        ("NOT_STARTED", "start"): "STARTED",
        ("NOT_STARTED", "refuse"): "REFUSED",
        ("STARTED", "verified"): "COMMITTED_VERIFIED",
        ("STARTED", "ambiguous"): "FAILED_RECONCILIATION_REQUIRED",
        ("STARTED", "refuse"): "REFUSED",
    }
    nxt = table.get((status, event))
    if nxt is None:
        raise DevSchemaRejected("CAMPAIGN_REPLAY_REJECTED")
    return nxt


def journal_reset_problem(journal_text: str, status: str) -> str | None:
    """A later journal entry makes a rewritten NOT_STARTED file invalid."""
    known = {
        "COMMITTED_VERIFIED",
        "FAILED_RECONCILIATION_REQUIRED",
        "NOT_STARTED",
        "REFUSED",
        "STARTED",
    }
    progressed = False
    for raw in journal_text.splitlines():
        line = raw.strip()
        if line == "":
            continue
        if line not in known:
            return "CAMPAIGN_STATE_REJECTED"
        if line != "NOT_STARTED":
            progressed = True
    if progressed and status == "NOT_STARTED":
        return "CAMPAIGN_STATE_REJECTED"
    return None


def _pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate")
        result[key] = value
    return result


def _stamp_ok(value: object) -> bool:
    if type(value) is not str or len(value) != 20 or not value.endswith("Z"):
        return False
    if value[10] != "T" or value[4] != "-" or value[7] != "-" or value[13] != ":":
        return False
    if value[16] != ":":
        return False
    digits = value[0:4] + value[5:7] + value[8:10] + value[11:13] + value[14:16]
    digits += value[17:19]
    return digits.isascii() and digits.isdigit()


def _parse_stamp(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _string_list(value: object) -> list[str] | None:
    if type(value) is not list or not value:
        return None
    items: list[str] = []
    for item in value:
        if type(item) is not str:
            return None
        items.append(item)
    return items


def _campaign_id_ok(value: object) -> bool:
    if type(value) is not str or not 8 <= len(value) <= 80:
        return False
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._-"
    return all(character in alphabet for character in value)


def authorization_problem(
    text: str,
    *,
    modulus: int | None,
    exponent: int,
    identity: tuple[str, str] | None,
    windows_identity: str,
    now: datetime,
    campaign_text: str | None,
    migration_ok: bool,
) -> str | None:
    """Return None only when the signature and every signed field are acceptable.

    None does not authorize a database connection. The pinned modulus is the
    only verification key. The document cannot choose a different one.
    """
    try:
        loaded = json.loads(text, object_pairs_hook=_pairs)
    except (ValueError, UnicodeError, json.JSONDecodeError):
        return "AUTHORIZATION_MALFORMED"
    if type(loaded) is not dict or set(loaded) != {"payload", "signature"}:
        return "AUTHORIZATION_MALFORMED"
    payload = loaded["payload"]
    signature_text = loaded["signature"]
    if type(payload) is not dict or type(signature_text) is not str:
        return "AUTHORIZATION_MALFORMED"
    if set(payload) != _PAYLOAD_KEYS:
        extra = set(payload) - _PAYLOAD_KEYS
        return "UNKNOWN_FIELD" if extra else "AUTHORIZATION_MALFORMED"
    anchor = trust_anchor_problem(modulus, exponent)
    if anchor is not None or modulus is None:
        return "TRUST_ANCHOR_ABSENT"
    try:
        signature = base64.b64decode(signature_text, validate=True)
    except (ValueError, TypeError):
        return "SIGNATURE_REJECTED"
    message = canonical_payload(payload)
    if not verify_pkcs1_sha256(message, signature, modulus, exponent):
        return "SIGNATURE_REJECTED"
    if payload["domain"] != DOMAIN:
        return "DOMAIN_REJECTED"
    if payload["decision"] != EXECUTION_GRANT:
        return "DECISION_REJECTED"
    if not _campaign_id_ok(payload["campaign_id"]):
        return "CAMPAIGN_REJECTED"
    commit = payload["git_commit"]
    tree = payload["git_tree"]
    if type(commit) is not str or type(tree) is not str:
        return "SOURCE_MISMATCH"
    if not _hex40(commit) or not _hex40(tree):
        return "SOURCE_MISMATCH"
    if identity is None or commit != identity[0] or tree != identity[1]:
        return "SOURCE_MISMATCH"
    fingerprint = payload["public_key_fingerprint"]
    expected = trust_anchor_fingerprint(modulus, exponent)
    if type(fingerprint) is not str or fingerprint != expected:
        return "FINGERPRINT_MISMATCH"
    if type(windows_identity) is not str or windows_identity == "":
        return "WINDOWS_IDENTITY_UNAVAILABLE"
    signed_identity = payload["windows_identity"]
    if type(signed_identity) is not str or signed_identity != windows_identity:
        return "WINDOWS_IDENTITY_REJECTED"
    if payload["executor"] != REQUIRED_ROLE:
        return "ROLE_REJECTED"
    if payload["administrative_actor"] != ADMINISTRATIVE_ACTOR:
        return "ROLE_REJECTED"
    if payload["host"] != REQUIRED_HOST:
        return "HOST_REJECTED"
    if type(payload["port"]) is not int or payload["port"] != REQUIRED_PORT:
        return "PORT_REJECTED"
    if payload["database"] != REQUIRED_DATABASE:
        return "DATABASE_REJECTED"
    if payload["system_identifier"] != REQUIRED_SYSTEM_IDENTIFIER:
        return "SYSTEM_IDENTIFIER_REJECTED"
    revisions = _string_list(payload["revisions"])
    expected_revisions = [revision for revision, _parent in CHAIN]
    if revisions != expected_revisions or payload["revision_ceiling"] != HEAD:
        return "REVISION_REJECTED"
    grants = _string_list(payload["grants"])
    if grants != list(GRANT_SQL):
        return "GRANT_REJECTED"
    if type(payload["maximum_attempts"]) is not int or payload["maximum_attempts"] != 1:
        return "ATTEMPT_REJECTED"
    if payload["replay_policy"] != REPLAY_POLICY:
        return "REPLAY_POLICY_REJECTED"
    for name in ("issued_at", "not_before", "expires_at"):
        if not _stamp_ok(payload[name]):
            return "TIMESTAMP_REJECTED"
    issued = _parse_stamp(str(payload["issued_at"]))
    not_before = _parse_stamp(str(payload["not_before"]))
    expires = _parse_stamp(str(payload["expires_at"]))
    if issued < not_before or issued >= expires:
        return "TIMESTAMP_REJECTED"
    if now.tzinfo is None:
        return "TIMESTAMP_REJECTED"
    if now < not_before or now < issued:
        return "NOT_YET_VALID"
    if now >= expires:
        return "AUTHORIZATION_EXPIRED"
    if not migration_ok:
        return "MIGRATION_CONTENT_MISMATCH"
    campaign_id = str(payload["campaign_id"])
    return campaign_status_problem(campaign_text, campaign_id)


def _payload_object(text: str) -> dict[str, object] | None:
    try:
        loaded = json.loads(text, object_pairs_hook=_pairs)
    except (ValueError, UnicodeError, json.JSONDecodeError):
        return None
    if type(loaded) is not dict:
        return None
    payload = loaded.get("payload")
    if type(payload) is not dict:
        return None
    return payload


def authorization_campaign_id(text: str) -> str | None:
    """Campaign named by a document that has already passed verification."""
    payload = _payload_object(text)
    if payload is None:
        return None
    campaign_id = payload.get("campaign_id")
    if type(campaign_id) is not str:
        return None
    return campaign_id


def authorization_digest(text: str) -> str | None:
    """Digest of the canonical payload. This is not a second trust anchor."""
    payload = _payload_object(text)
    if payload is None:
        return None
    return hashlib.sha256(canonical_payload(payload)).hexdigest()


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


# Approach B is a separate one-time mechanism. Approach A constants stay closed.
APPROACH_B_DOMAIN = "SWINGTRADE_PG_DEV_SCHEMA_ONE_TIME_BOOTSTRAP_V1"
APPROACH_B_POLICY = "OPERATOR_LANE4_DEV_SCHEMA_ONE_TIME_BOOTSTRAP_POLICY_ACCEPTED"
APPROACH_B_EXECUTION = "OPERATOR_LANE4_DEV_SCHEMA_ONE_TIME_BOOTSTRAP_AUTHORIZED"
APPROACH_B_TRUST_ANCHOR_MODULUS: int | None = None
APPROACH_B_TRUST_ANCHOR_FINGERPRINT: str | None = None
# Approved deployment locations. These paths are not authorization.
APPROACH_B_CAMPAIGN_STATE_PATH = (
    r"D:\SwingTrade\stage-f-session\dev-schema-bootstrap\approach-b\campaign-state.txt"
)
APPROACH_B_EVIDENCE_PATH = (
    r"D:\SwingTrade\stage-f-session\dev-schema-bootstrap\approach-b\evidence.jsonl"
)
ALPACA_PUBLIC_FINGERPRINT = (
    "82f1929fc0a1d785aadb95b56b0b65698141e82dbd537b10b4d413f909e81a88"
)
# Public Alpaca modulus. A different fingerprint algorithm does not make it a
# PostgreSQL trust anchor. This file does not import the Alpaca grant module.
ALPACA_PUBLIC_MODULUS = int(
    "4044338061482055775082210233603977730454508014715672816879491920049268"
    "1209752666856777631412542375703735467390854356598366125099834334006537"
    "7397665405431818892793595737905843567337295735998915023751612805323866"
    "8706691858283427591923017359402034550338280139008024337773903093517131"
    "0597773386461866719554723987885083880330015287526964951803652653472170"
    "0864585876856487399857955091388810838777382673965306055486689611716883"
    "2149547696883573527910372490604555067533512096617552351544960343895235"
    "3216915548569859445841373177836166937729363424177206124559858099015543"
    "8742541467898933410332823432945524837637434484996013825444372687481139"
    "5693558145676487879833985685467118589871511415339704068243894809294664"
    "3014160143938845045255261924649599659122063136473054106676896365460163"
    "5563327975760551279432211221729441733453755657055201529655745043634369"
    "3856237595459278155922318699070224463371054755650087393916033130432492"
    "629507461912697"
)
APPROACH_B_PAYLOAD_KEYS = frozenset(
    {
        "administrative_actor",
        "campaign_id",
        "database",
        "decision",
        "domain",
        "executor",
        "expires_at",
        "git_commit",
        "git_tree",
        "grants",
        "host",
        "issued_at",
        "maximum_attempts",
        "migration_sha256",
        "not_before",
        "policy",
        "port",
        "public_key_fingerprint",
        "replay_policy",
        "revision_ceiling",
        "revisions",
        "runtime_sha256",
        "system_identifier",
        "windows_identity",
    }
)
DEDICATED_SERVICE = "postgresql-swingtrade-16"
PROTECTED_SERVICE = "postgresql-x64-16"
FORBIDDEN_APP_PRIVILEGES = ("DELETE", "TRUNCATE", "CREATE", "DROP", "ALTER", "ALL")
LEDGER_TABLES = (
    "domain_events",
    "idempotency_records",
    "order_intents",
    "outbox_items",
    "instruction_receipts",
)


def approach_b_standing_problem() -> str | None:
    """Approach A deny constants remain closed. Approach B does not promote them."""
    if TRUST_ANCHOR_MODULUS is not None:
        return "TRUST_ANCHOR_UNEXPECTED"
    if STAGE_E_CERTIFIED is not False:
        return "STAGE_E_PROMOTION_REJECTED"
    if DATABASE_EXECUTION_EFFECTIVE is not False:
        return "EXECUTION_FLAG_REJECTED"
    if CAMPAIGN_STATE_PATH != "":
        return "CAMPAIGN_STATE_UNEXPECTED"
    return None


def approach_b_pin_problem(modulus: int | None, fingerprint: str | None) -> str | None:
    """Judge a proposed Approach B public pin. None does not authorize execution."""
    standing = approach_b_standing_problem()
    if standing is not None:
        return standing
    anchor = trust_anchor_problem(modulus, TRUST_ANCHOR_EXPONENT)
    if anchor is not None or modulus is None:
        return "TRUST_ANCHOR_ABSENT"
    if modulus == ALPACA_PUBLIC_MODULUS:
        return "ALPACA_TRUST_ANCHOR_REJECTED"
    expected = trust_anchor_fingerprint(modulus, TRUST_ANCHOR_EXPONENT)
    if expected == ALPACA_PUBLIC_FINGERPRINT or fingerprint == ALPACA_PUBLIC_FINGERPRINT:
        return "ALPACA_TRUST_ANCHOR_REJECTED"
    if type(fingerprint) is not str or fingerprint != expected:
        return "FINGERPRINT_MISMATCH"
    return None


def approach_b_pin_assignment(
    modulus: int | None,
    fingerprint: str | None,
) -> tuple[int, str] | str:
    """Return the only two public pin values. This does not write source."""
    if (
        APPROACH_B_TRUST_ANCHOR_MODULUS is not None
        or APPROACH_B_TRUST_ANCHOR_FINGERPRINT is not None
    ):
        return "TRUST_ANCHOR_UNEXPECTED"
    problem = approach_b_pin_problem(modulus, fingerprint)
    if problem is not None:
        return problem
    if type(modulus) is not int or type(fingerprint) is not str:
        return "TRUST_ANCHOR_ABSENT"
    return (modulus, fingerprint)


def approach_b_initialize_problem(
    *,
    campaign_exists: bool,
    journal_text: str,
    lock_exists: bool,
    evidence_exists: bool,
) -> str | None:
    """Refuse initialization when campaign state is present or ambiguous."""
    if campaign_exists or lock_exists:
        return "CAMPAIGN_STATE_REJECTED"
    if journal_text.strip() != "":
        return "CAMPAIGN_STATE_REJECTED"
    if evidence_exists:
        return "EVIDENCE_PATH_REJECTED"
    return None


def approach_b_path_problem(path_text: str, *, source_root: Path) -> str | None:
    """A deployment path is usable only when it is absolute and outside source."""
    if path_text == "":
        return "CAMPAIGN_STATE_ABSENT"
    path = Path(path_text)
    if not path.is_absolute():
        return "CAMPAIGN_STATE_REJECTED"
    try:
        path.resolve().relative_to(source_root.resolve())
    except ValueError:
        return None
    return "CAMPAIGN_STATE_INSIDE_SOURCE"


def approach_b_hash_problem(
    claimed: object,
    expected: Mapping[str, str],
) -> str | None:
    if type(claimed) is not dict:
        return "MIGRATION_CONTENT_MISMATCH"
    if set(claimed) != set(expected):
        return "MIGRATION_CONTENT_MISMATCH"
    for path, digest in expected.items():
        value = claimed.get(path)
        if type(value) is not str or value != digest:
            return "MIGRATION_CONTENT_MISMATCH"
    return None


def approach_b_authorization_problem(
    text: str,
    *,
    modulus: int | None,
    exponent: int,
    identity: tuple[str, str] | None,
    windows_identity: str,
    now: datetime,
    campaign_text: str | None,
    migration_ok: bool,
    runtime_hashes: Mapping[str, str],
) -> str | None:
    """Verify an Approach B document. None does not open a database."""
    try:
        loaded = json.loads(text, object_pairs_hook=_pairs)
    except (ValueError, UnicodeError, json.JSONDecodeError):
        return "AUTHORIZATION_MALFORMED"
    if type(loaded) is not dict or set(loaded) != {"payload", "signature"}:
        return "AUTHORIZATION_MALFORMED"
    payload = loaded["payload"]
    signature_text = loaded["signature"]
    if type(payload) is not dict or type(signature_text) is not str:
        return "AUTHORIZATION_MALFORMED"
    if set(payload) != APPROACH_B_PAYLOAD_KEYS:
        extra = set(payload) - APPROACH_B_PAYLOAD_KEYS
        return "UNKNOWN_FIELD" if extra else "AUTHORIZATION_MALFORMED"
    standing = approach_b_standing_problem()
    if standing is not None:
        return standing
    anchor = trust_anchor_problem(modulus, exponent)
    if anchor is not None or modulus is None:
        return "TRUST_ANCHOR_ABSENT"
    if modulus == ALPACA_PUBLIC_MODULUS:
        return "ALPACA_TRUST_ANCHOR_REJECTED"
    try:
        signature = base64.b64decode(signature_text, validate=True)
    except (ValueError, TypeError):
        return "SIGNATURE_REJECTED"
    if not verify_pkcs1_sha256(canonical_payload(payload), signature, modulus, exponent):
        return "SIGNATURE_REJECTED"
    if payload["domain"] != APPROACH_B_DOMAIN:
        return "DOMAIN_REJECTED"
    if payload["policy"] != APPROACH_B_POLICY:
        return "POLICY_REJECTED"
    if payload["decision"] != APPROACH_B_EXECUTION:
        return "DECISION_REJECTED"
    if not _campaign_id_ok(payload["campaign_id"]):
        return "CAMPAIGN_REJECTED"
    commit = payload["git_commit"]
    tree = payload["git_tree"]
    if type(commit) is not str or type(tree) is not str:
        return "SOURCE_MISMATCH"
    if not _hex40(commit) or not _hex40(tree):
        return "SOURCE_MISMATCH"
    if identity is None or commit != identity[0] or tree != identity[1]:
        return "SOURCE_MISMATCH"
    fingerprint = payload["public_key_fingerprint"]
    expected = trust_anchor_fingerprint(modulus, exponent)
    if type(fingerprint) is not str or fingerprint != expected:
        return "FINGERPRINT_MISMATCH"
    if type(windows_identity) is not str or windows_identity == "":
        return "WINDOWS_IDENTITY_UNAVAILABLE"
    signed_identity = payload["windows_identity"]
    if type(signed_identity) is not str or signed_identity != windows_identity:
        return "WINDOWS_IDENTITY_REJECTED"
    if payload["executor"] != REQUIRED_ROLE:
        return "ROLE_REJECTED"
    if payload["administrative_actor"] != ADMINISTRATIVE_ACTOR:
        return "ROLE_REJECTED"
    if payload["host"] != REQUIRED_HOST:
        return "HOST_REJECTED"
    if type(payload["port"]) is not int or payload["port"] != REQUIRED_PORT:
        return "PORT_REJECTED"
    if payload["database"] != REQUIRED_DATABASE:
        return "DATABASE_REJECTED"
    if payload["system_identifier"] != REQUIRED_SYSTEM_IDENTIFIER:
        return "SYSTEM_IDENTIFIER_REJECTED"
    revisions = _string_list(payload["revisions"])
    expected_revisions = [revision for revision, _parent in CHAIN]
    if revisions != expected_revisions or payload["revision_ceiling"] != HEAD:
        return "REVISION_REJECTED"
    grants = _string_list(payload["grants"])
    if grants != list(GRANT_SQL):
        return "GRANT_REJECTED"
    if type(payload["maximum_attempts"]) is not int or payload["maximum_attempts"] != 1:
        return "ATTEMPT_REJECTED"
    if payload["replay_policy"] != REPLAY_POLICY:
        return "REPLAY_POLICY_REJECTED"
    migration_problem = approach_b_hash_problem(
        payload["migration_sha256"],
        ACCEPTED_MIGRATION_SHA256,
    )
    if migration_problem is not None:
        return migration_problem
    runtime_problem = approach_b_hash_problem(payload["runtime_sha256"], runtime_hashes)
    if runtime_problem is not None:
        return "SOURCE_MISMATCH"
    for name in ("issued_at", "not_before", "expires_at"):
        if not _stamp_ok(payload[name]):
            return "TIMESTAMP_REJECTED"
    issued = _parse_stamp(str(payload["issued_at"]))
    not_before = _parse_stamp(str(payload["not_before"]))
    expires = _parse_stamp(str(payload["expires_at"]))
    if issued < not_before or issued >= expires:
        return "TIMESTAMP_REJECTED"
    if now.tzinfo is None:
        return "TIMESTAMP_REJECTED"
    if now < not_before or now < issued:
        return "NOT_YET_VALID"
    if now >= expires:
        return "AUTHORIZATION_EXPIRED"
    if not migration_ok:
        return "MIGRATION_CONTENT_MISMATCH"
    return campaign_status_problem(campaign_text, str(payload["campaign_id"]))


def disposable_fixture_active() -> bool:
    return os.environ.get(DISPOSABLE_FIXTURE_ENV) == DISPOSABLE_FIXTURE_LABEL


def required_runtime_port() -> int:
    if disposable_fixture_active():
        return DISPOSABLE_PORT
    return REQUIRED_PORT


def required_runtime_identifier() -> int:
    if not disposable_fixture_active():
        return REQUIRED_SYSTEM_IDENTIFIER
    raw = os.environ.get(DISPOSABLE_IDENTIFIER_ENV, "")
    if not raw.isdigit():
        return -1
    return int(raw)


def committed_schema_grant_state(grants: Mapping[str, Mapping[str, bool]]) -> str:
    """Classify a committed 0004 schema from observed application grants."""
    problem = observed_application_grant_problem(grants)
    if problem is None:
        return "SCHEMA_COMPLETE_VERIFIED"
    if problem != "PRIVILEGE_ABSENT":
        return problem
    version = grants.get("alembic_version", {})
    if version.get("SELECT") is True:
        return "PRIVILEGE_ABSENT"
    ledger_only = {
        table: dict(held)
        for table, held in grants.items()
        if table != "alembic_version"
    }
    ledger_only["alembic_version"] = {"SELECT": True}
    if observed_application_grant_problem(ledger_only) is None:
        return "VERSION_SELECT_ABSENT"
    return "PRIVILEGE_ABSENT"


def observed_application_grant_problem(grants: Mapping[str, Mapping[str, bool]]) -> str | None:
    """Require the reviewed matrix. UPDATE is allowed only on outbox_items."""
    for table in LEDGER_TABLES:
        held = grants.get(table, {})
        if held.get("SELECT") is not True or held.get("INSERT") is not True:
            return "PRIVILEGE_ABSENT"
        if any(held.get(name) is True for name in FORBIDDEN_APP_PRIVILEGES):
            return "PRIVILEGE_EXCESS"
        if table == "outbox_items":
            if held.get("UPDATE") is not True:
                return "PRIVILEGE_ABSENT"
        elif held.get("UPDATE") is True:
            return "PRIVILEGE_EXCESS"
    version = grants.get("alembic_version", {})
    if version.get("SELECT") is not True:
        return "PRIVILEGE_ABSENT"
    if any(version.get(name) is True for name in ("INSERT", "UPDATE", *FORBIDDEN_APP_PRIVILEGES)):
        return "PRIVILEGE_EXCESS"
    return None


def temporary_migrator_privilege_problem(
    *,
    connect_allowed: bool,
    schema_create_allowed: bool,
    schema_usage_allowed: bool = True,
) -> str | None:
    if not connect_allowed or not schema_usage_allowed or not schema_create_allowed:
        return "TEMPORARY_PRIVILEGE_ABSENT"
    return None


def application_schema_create_problem(create_allowed: bool) -> str | None:
    if create_allowed:
        return "PRIVILEGE_EXCESS"
    return None


def application_schema_usage_problem(usage_allowed: bool) -> str | None:
    if not usage_allowed:
        return "PRIVILEGE_ABSENT"
    return None


def application_test_database_denial_problem(connect_allowed: bool) -> str | None:
    if connect_allowed:
        return "TEST_DATABASE_CONNECT_REJECTED"
    return None


def post_migration_problem(
    *,
    revision: str | None,
    tables: frozenset[str],
    grants: Mapping[str, Mapping[str, bool]],
    unrelated_before: frozenset[str],
    unrelated_after: frozenset[str],
) -> str | None:
    if revision != HEAD:
        return "REVISION_MISMATCH"
    if not EXPECTED_TABLES.issubset(tables):
        return "UNEXPECTED_OBJECTS"
    grant_issue = observed_application_grant_problem(grants)
    if grant_issue is not None:
        return grant_issue
    if unrelated_before != unrelated_after:
        return "UNRELATED_ROW_MODIFIED"
    return None


def service_isolation_problem(
    *,
    dedicated_name: str,
    dedicated_status: str,
    dedicated_start: str,
    protected_name: str,
    protected_status: str,
    protected_start: str,
    phase: str,
) -> str | None:
    if dedicated_name != DEDICATED_SERVICE or protected_name != PROTECTED_SERVICE:
        return "SERVICE_IDENTITY_REJECTED"
    if protected_status != "Running" or protected_start != "Automatic":
        return "PROTECTED_SERVICE_MODIFIED"
    if phase in {"before", "after"}:
        if dedicated_status != "Stopped" or dedicated_start != "Manual":
            return "DEDICATED_SERVICE_STATE_REJECTED"
        return None
    if phase == "during":
        if dedicated_status != "Running":
            return "DEDICATED_SERVICE_STATE_REJECTED"
        return None
    return "SERVICE_PHASE_REJECTED"
