"""Synthetic tests for the staged development entry point. No database connection."""

from __future__ import annotations

import base64
import gc
import hashlib
import json
import os
import shutil
import socket
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey

from migrations_dev.env import (
    invoke_development_environment,
    read_only_preflight,
    revision_chain,
    run_authorized_migration,
    synthetic_offline_render,
)
from migrations_dev.plan import (
    APPLICATION_ROLE,
    CHAIN,
    EXECUTION_GRANT,
    EXPECTED_TABLES,
    GRANT_SQL,
    HEAD,
    REFUSED_URL,
    REQUIRED_ROLE,
    SOURCE_GRANT,
    TARGET_ENV,
    DevSchemaRejected,
    Inventory,
    chain_problems,
    grant_problems,
    inventory_problems,
    invocation_problems,
    parse_target,
    reconcile,
    sanitize,
    sql_problems,
)

REPO = Path(r"d:\swing-trading-automation")
MANIFEST = Path(r"D:\SwingTrade\stage-f-session\dev-schema-bootstrap\E-schema-manifest.md")
GUARD_BLOB = "b06473edf6ac64bbe464ee73fc604005532c6240"
ACCEPTED_URL = "postgresql+psycopg://swingtrade_migrator@127.0.0.1:5433/swingtrade_receipt_dev"


class _Result:
    def __init__(
        self,
        row: tuple[object, ...] | None = None,
        rows: list[tuple[object, ...]] | None = None,
    ) -> None:
        self._row = row
        self._rows = rows or []

    def one(self) -> tuple[object, ...]:
        if self._row is None:
            raise AssertionError("one() was not staged")
        return self._row

    def fetchall(self) -> list[tuple[object, ...]]:
        return self._rows


class _Transaction:
    def __init__(self) -> None:
        self.committed = False
        self.rolled_back = False

    def commit(self) -> None:
        self.committed = True

    def rollback(self) -> None:
        self.rolled_back = True


class FakeConnection:
    def __init__(self, answers: dict[str, _Result]) -> None:
        self.answers = answers
        self.statements: list[str] = []
        self.transaction = _Transaction()
        self.closed = False
        self.began = False

    def execute(self, statement: object) -> _Result:
        sql = str(statement)
        self.statements.append(sql)
        for key, result in self.answers.items():
            if key in sql:
                return result
        raise AssertionError(sql)

    def begin(self) -> _Transaction:
        self.began = True
        return self.transaction

    def close(self) -> None:
        self.closed = True


def _git_blob(path: Path) -> str:
    payload = path.read_bytes()
    prefixed = f"blob {len(payload)}\0".encode() + payload
    return hashlib.sha1(prefixed).hexdigest()


def _empty_connection() -> FakeConnection:
    return FakeConnection(
        {
            "current_user": _Result(
                ("swingtrade_migrator", "swingtrade_receipt_dev", "127.0.0.1/32", 5433)
            ),
            "system_identifier": _Result((7707684291752896980,)),
            "to_regclass": _Result((None,)),
            "pg_class": _Result(rows=[]),
        }
    )


def test_proposed_target_is_accepted() -> None:
    target = parse_target(ACCEPTED_URL)
    assert target.host == "127.0.0.1"
    assert target.port == 5433
    assert target.database == "swingtrade_receipt_dev"
    assert target.role == REQUIRED_ROLE


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        (
            "postgresql+psycopg://swingtrade_migrator@127.0.0.1:5432/swingtrade_receipt_dev",
            "PORT_5432_REJECTED",
        ),
        (
            "postgresql+psycopg://swingtrade_migrator@db.example:5433/swingtrade_receipt_dev",
            "HOST_REJECTED",
        ),
        (
            "postgresql+psycopg://swingtrade_migrator@10.1.1.9:5433/swingtrade_receipt_dev",
            "HOST_REJECTED",
        ),
        (
            "postgresql+psycopg://swingtrade_migrator@127.0.0.1:5433/swingtrade_receipt_test",
            "TEST_DATABASE_REJECTED",
        ),
        (
            "postgresql+psycopg://postgres@127.0.0.1:5433/swingtrade_receipt_dev",
            "SUPERUSER_REJECTED",
        ),
        (
            "postgresql+psycopg://swingtrade_cluster_admin@127.0.0.1:5433/swingtrade_receipt_dev",
            "SUPERUSER_REJECTED",
        ),
        (
            "postgresql+psycopg://swingtrade_owner@127.0.0.1:5433/swingtrade_receipt_dev",
            "EXECUTOR_REJECTED",
        ),
        (
            f"postgresql+psycopg://{APPLICATION_ROLE}@127.0.0.1:5433/swingtrade_receipt_dev",
            "APP_EXECUTOR_REJECTED",
        ),
        (REFUSED_URL, "malformed_url"),
    ],
)
def test_target_rejections(raw: str, code: str) -> None:
    with pytest.raises(DevSchemaRejected) as caught:
        parse_target(raw)
    assert caught.value.code == code


def test_wrong_identifier_partial_schema_and_predecessor() -> None:
    assert inventory_problems(Inventory("0003_durable_dry_run_observation", frozenset())) == [
        "REVISION_MISMATCH",
        "PREDECESSOR_REJECTED",
    ]
    assert inventory_problems(Inventory(None, frozenset({"order_intents"}))) == [
        "UNEXPECTED_OBJECTS"
    ]
    broken = (
        CHAIN[0],
        ("0002_canonical_order_intents", None),
        CHAIN[2],
        CHAIN[3],
    )
    assert "PREDECESSOR_REJECTED" in chain_problems(broken)


def test_chain_ceiling_order_and_canonical_files() -> None:
    assert chain_problems(CHAIN) == []
    assert "REVISION_BEYOND_CEILING" in chain_problems((*CHAIN, ("0005_more", HEAD)))
    assert "CHAIN_ORDER_REJECTED" in chain_problems(tuple(reversed(CHAIN)))
    assert revision_chain() == CHAIN


def test_manifest_blobs_match_current_files_and_source_line_is_older() -> None:
    text = MANIFEST.read_text(encoding="utf-8")
    assert "HEAD=0004_instruction_receipts" in text
    assert f"BLOB=migrations/env.py|{GUARD_BLOB}" in text
    assert _git_blob(REPO / "migrations" / "env.py") == GUARD_BLOB
    for name in (
        "0001_offline_foundation.py",
        "0002_canonical_order_intents.py",
        "0003_durable_dry_run_observation.py",
        "0004_instruction_receipts.py",
    ):
        blob = _git_blob(REPO / "migrations" / "versions" / name)
        assert f"BLOB=migrations/versions/{name}|{blob}" in text
    assert "canonical-main-b9b2a8f7b493d30cc0723a8f0a8d56574ad87bd9" in text
    assert "80cd2dab318e1673e45f39fe304d01dd1d2f40ef" not in text


def test_offline_sql_creates_the_five_tables_and_does_not_connect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail_connect(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("real socket connect")

    monkeypatch.setattr(socket.socket, "connect", fail_connect)
    rendered = synthetic_offline_render()
    assert sql_problems(rendered) == []
    for table in EXPECTED_TABLES:
        assert f"CREATE TABLE {table}" in rendered
    assert "0005" not in rendered
    assert "DROP " not in rendered.upper()


def test_grants_match_the_runtime_matrix_and_reject_extra_privileges() -> None:
    assert grant_problems(GRANT_SQL) == []
    altered = tuple(GRANT_SQL[:-1] + ("GRANT DELETE ON order_intents TO swingtrade_app",))
    assert grant_problems(altered) == ["PRIVILEGE_REJECTED"]
    assert "TRUNCATE" not in " ".join(GRANT_SQL)


def test_stamp_unsafe_sql_and_ini_are_rejected() -> None:
    assert "STAMP_REJECTED" in sql_problems("UPDATE alembic_version SET version_num = '0004'")
    assert "UNSAFE_SQL" in sql_problems("DROP TABLE order_intents")
    assert invocation_problems(("alembic", "stamp", HEAD)) == ["STAMP_REJECTED"]
    assert invocation_problems((r"migrations\env.py",)) == ["UNEXPECTED_INVOCATION"]
    ini_path = Path(__file__).resolve().parents[2].joinpath("alembic.dev.ini")
    ini = ini_path.read_text(encoding="utf-8")
    assert REFUSED_URL in ini
    assert "swingtrade_receipt_dev" not in ini.split("sqlalchemy.url", 1)[1].splitlines()[0]


def test_secret_and_retry_and_missing_grant() -> None:
    secret = "session-secret"
    assert secret not in sanitize(f"postgresql+psycopg://role:{secret}@127.0.0.1/db", secret)
    os.environ["SWINGTRADE_DEV_SCHEMA_ATTEMPT"] = "2"
    try:
        assert invoke_development_environment() == "RETRY_REJECTED"
    finally:
        os.environ.pop("SWINGTRADE_DEV_SCHEMA_ATTEMPT", None)
    assert invoke_development_environment() == "MANIFEST_MISSING"


def test_present_grants_still_do_not_open_an_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail_engine(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("engine created")

    monkeypatch.setattr("sqlalchemy.create_engine", fail_engine)
    os.environ["SWINGTRADE_DEV_SCHEMA_SOURCE_GRANT"] = SOURCE_GRANT
    os.environ["SWINGTRADE_DEV_SCHEMA_EXECUTION_GRANT"] = EXECUTION_GRANT
    os.environ[TARGET_ENV] = ACCEPTED_URL.replace("@", ":session-secret@")
    try:
        result = invoke_development_environment()
    finally:
        for name in (
            "SWINGTRADE_DEV_SCHEMA_SOURCE_GRANT",
            "SWINGTRADE_DEV_SCHEMA_EXECUTION_GRANT",
            TARGET_ENV,
        ):
            os.environ.pop(name, None)
    assert result == "MANIFEST_MISSING"
    assert "session-secret" not in result


def test_external_manifest_gates(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from migrations_dev.env import runtime_hashes
    from migrations_dev.plan import evaluate_manifest

    staged = tmp_path / "staged.txt"
    staged.write_text("status=STAGED_UNBOUND\nexecution=REFUSED\n", encoding="utf-8")
    os.environ["SWINGTRADE_DEV_SCHEMA_MANIFEST"] = str(staged)
    try:
        assert invoke_development_environment() == "BINDING_NOT_AUTHORIZED"
    finally:
        os.environ.pop("SWINGTRADE_DEV_SCHEMA_MANIFEST", None)
    actual = runtime_hashes()
    mismatched = "\n".join(
        [
            "status=BOUND",
            "execution=AUTHORIZED",
            "git_commit=" + ("ab" * 20),
            "git_tree=" + ("cd" * 20),
            f"source_grant={SOURCE_GRANT}",
            f"execution_grant={EXECUTION_GRANT}",
            *[f"sha256={path}:{'0' * 64}" for path in actual],
        ]
    )
    assert (
        evaluate_manifest(
            mismatched,
            actual,
            identity=("ab" * 20, "cd" * 20),
        )
        == "MANIFEST_MISMATCH"
    )
    inside = Path(__file__).resolve().parents[2] / "alembic.dev.ini"
    os.environ["SWINGTRADE_DEV_SCHEMA_MANIFEST"] = "\\\\?\\" + str(inside)
    try:
        assert invoke_development_environment() == "MANIFEST_INSIDE_SOURCE"
    finally:
        os.environ.pop("SWINGTRADE_DEV_SCHEMA_MANIFEST", None)


def test_authorized_body_refuses_before_touching_the_connection() -> None:
    connection = _empty_connection()
    with pytest.raises(DevSchemaRejected) as caught:
        run_authorized_migration(connection)
    assert caught.value.code == "TRUST_ANCHOR_ABSENT"
    with pytest.raises(DevSchemaRejected) as forced:
        run_authorized_migration(connection, bound=True)
    assert forced.value.code == "TRUST_ANCHOR_ABSENT"
    assert connection.began is False
    assert connection.statements == []


def test_read_only_preflight_rolls_back_on_an_empty_inventory() -> None:
    connection = _empty_connection()
    inventory = read_only_preflight(connection)
    assert inventory.revision is None
    assert inventory.tables == frozenset()
    assert connection.transaction.rolled_back is True
    assert connection.transaction.committed is False
    assert connection.closed is True
    assert reconcile(inventory) == "EMPTY_REQUIRES_AUTHORIZATION"


def test_ambiguous_retry_is_rejected() -> None:
    assert reconcile(Inventory(None, frozenset(), "ambiguous")) == "AMBIGUOUS_RETRY_REJECTED"


def test_head_without_tables_is_not_a_clean_inventory() -> None:
    head_only = Inventory(HEAD, frozenset())
    assert inventory_problems(head_only) == ["UNEXPECTED_OBJECTS"]
    assert reconcile(head_only) == "UNEXPECTED_OBJECTS"


def test_finished_schema_allows_the_version_table_and_does_not_upgrade() -> None:
    finished = Inventory(HEAD, EXPECTED_TABLES | {"alembic_version"})
    assert inventory_problems(finished) == ["SCHEMA_ALREADY_PRESENT"]
    assert reconcile(finished) == "SCHEMA_PRESENT_DO_NOT_UPGRADE"


def test_libpq_override_is_rejected() -> None:
    os.environ["PGPASSWORD"] = "not-a-real-secret"
    try:
        assert invoke_development_environment() == "LIBPQ_OVERRIDE_REJECTED"
    finally:
        os.environ.pop("PGPASSWORD", None)


def _git_identity() -> tuple[str, str]:
    root = Path(__file__).resolve().parents[2]
    commit = subprocess.check_output(
        ["git", "-C", str(root), "rev-parse", "HEAD"],
        text=True,
    ).strip()
    tree = subprocess.check_output(
        ["git", "-C", str(root), "rev-parse", "HEAD^{tree}"],
        text=True,
    ).strip()
    return commit, tree


def _bound_manifest(commit: str, tree: str, hashes: dict[str, str]) -> str:
    lines = [
        "status=BOUND",
        "execution=AUTHORIZED",
        f"git_commit={commit}",
        f"git_tree={tree}",
        f"source_grant={SOURCE_GRANT}",
        f"execution_grant={EXECUTION_GRANT}",
    ]
    lines.extend(f"sha256={path}:{digest}" for path, digest in hashes.items())
    return "\n".join(lines) + "\n"


def test_fabricated_bound_manifest_does_not_authorize(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from migrations_dev.env import runtime_hashes

    def fail_engine(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("engine created")

    def fail_connect(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("real socket connect")

    monkeypatch.setattr("sqlalchemy.create_engine", fail_engine)
    monkeypatch.setattr(socket.socket, "connect", fail_connect)
    commit, tree = _git_identity()
    manifest = tmp_path / "forged.txt"
    manifest.write_text(
        _bound_manifest(commit, tree, runtime_hashes()),
        encoding="utf-8",
    )
    os.environ["SWINGTRADE_DEV_SCHEMA_MANIFEST"] = str(manifest)
    os.environ["SWINGTRADE_DEV_SCHEMA_SOURCE_GRANT"] = SOURCE_GRANT
    os.environ["SWINGTRADE_DEV_SCHEMA_EXECUTION_GRANT"] = EXECUTION_GRANT
    os.environ[TARGET_ENV] = ACCEPTED_URL
    try:
        assert invoke_development_environment() == "TRUST_ANCHOR_ABSENT"
    finally:
        for name in (
            "SWINGTRADE_DEV_SCHEMA_MANIFEST",
            "SWINGTRADE_DEV_SCHEMA_SOURCE_GRANT",
            "SWINGTRADE_DEV_SCHEMA_EXECUTION_GRANT",
            TARGET_ENV,
        ):
            os.environ.pop(name, None)


def test_matching_digest_is_not_issuer_proof(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from migrations_dev.env import runtime_hashes
    from migrations_dev.plan import execution_attestation_problem

    def fail_engine(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("engine created")

    monkeypatch.setattr("sqlalchemy.create_engine", fail_engine)
    commit, tree = _git_identity()
    body = _bound_manifest(commit, tree, runtime_hashes())
    digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
    assert execution_attestation_problem(body) == "TRUST_ANCHOR_ABSENT"
    assert execution_attestation_problem(digest) == "TRUST_ANCHOR_ABSENT"
    manifest = tmp_path / "matching.txt"
    manifest.write_text(body, encoding="utf-8")
    os.environ["SWINGTRADE_DEV_SCHEMA_MANIFEST"] = str(manifest)
    os.environ["SWINGTRADE_DEV_SCHEMA_SOURCE_GRANT"] = SOURCE_GRANT
    os.environ["SWINGTRADE_DEV_SCHEMA_EXECUTION_GRANT"] = EXECUTION_GRANT
    os.environ[TARGET_ENV] = ACCEPTED_URL
    try:
        assert invoke_development_environment() == "TRUST_ANCHOR_ABSENT"
    finally:
        for name in (
            "SWINGTRADE_DEV_SCHEMA_MANIFEST",
            "SWINGTRADE_DEV_SCHEMA_SOURCE_GRANT",
            "SWINGTRADE_DEV_SCHEMA_EXECUTION_GRANT",
            TARGET_ENV,
        ):
            os.environ.pop(name, None)


def test_arbitrary_or_foreign_commit_is_rejected(tmp_path: Path) -> None:
    from migrations_dev.env import runtime_hashes

    hashes = runtime_hashes()
    manifest = tmp_path / "other.txt"
    manifest.write_text(
        _bound_manifest("ab" * 20, "cd" * 20, hashes),
        encoding="utf-8",
    )
    os.environ["SWINGTRADE_DEV_SCHEMA_MANIFEST"] = str(manifest)
    try:
        assert invoke_development_environment() == "SOURCE_MISMATCH"
    finally:
        os.environ.pop("SWINGTRADE_DEV_SCHEMA_MANIFEST", None)
    commit, _tree = _git_identity()
    manifest.write_text(
        _bound_manifest(commit, "cd" * 20, hashes),
        encoding="utf-8",
    )
    os.environ["SWINGTRADE_DEV_SCHEMA_MANIFEST"] = str(manifest)
    try:
        assert invoke_development_environment() == "SOURCE_MISMATCH"
    finally:
        os.environ.pop("SWINGTRADE_DEV_SCHEMA_MANIFEST", None)


def test_migration_bytes_are_pinned(tmp_path: Path) -> None:
    from migrations_dev.plan import migration_content_problem

    root = Path(__file__).resolve().parents[2]
    assert migration_content_problem(root) is None
    assert revision_chain() == CHAIN
    source = root / "migrations" / "versions"
    copied = tmp_path / "migrations" / "versions"
    copied.mkdir(parents=True)
    for path in source.glob("*.py"):
        shutil.copyfile(path, copied / path.name)
    altered = copied / "0004_instruction_receipts.py"
    text = altered.read_text(encoding="utf-8")
    assert "0004_instruction_receipts" in text
    altered.write_text(text + "\n# tamper\n", encoding="utf-8")
    assert migration_content_problem(tmp_path) == "MIGRATION_CONTENT_MISMATCH"
    altered.write_text(text, encoding="utf-8")
    parent = copied / "0002_canonical_order_intents.py"
    parent.write_text(
        parent.read_text(encoding="utf-8").replace(
            'down_revision = "0001_offline_foundation"',
            'down_revision = "0000_missing"',
            1,
        ),
        encoding="utf-8",
    )
    assert migration_content_problem(tmp_path) == "MIGRATION_CONTENT_MISMATCH"
    with pytest.raises(DevSchemaRejected) as caught:
        revision_chain(copied)
    assert caught.value.code == "PREDECESSOR_REJECTED"
    (copied / "0004_instruction_receipts.py").unlink()
    assert migration_content_problem(tmp_path) == "MIGRATION_CONTENT_MISMATCH"


def test_direct_alembic_entry_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    from alembic import context

    from migrations_dev.env import _refuse_direct_alembic_entry

    monkeypatch.setattr(context, "get_context", lambda: object())
    with pytest.raises(DevSchemaRejected) as caught:
        _refuse_direct_alembic_entry()
    assert caught.value.code == "UNATTENDED_ENTRY_REJECTED"


def test_test_target_guard_blob_is_unchanged() -> None:
    root = Path(__file__).resolve().parents[2]
    blob = subprocess.check_output(
        ["git", "-C", str(root), "rev-parse", "HEAD:migrations/env.py"],
        text=True,
    ).strip()
    assert blob == "d342f2750b072297c216512c27cef90418c33399"


_FIXED = datetime(2026, 12, 12, 18, 0, tzinfo=UTC)


def _block_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail_engine(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("engine created")

    def fail_connect(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("real socket connect")

    monkeypatch.setattr("sqlalchemy.create_engine", fail_engine)
    monkeypatch.setattr(socket.socket, "connect", fail_connect)


def _modulus(key: RSAPrivateKey) -> int:
    modulus = key.public_key().public_numbers().n
    if type(modulus) is not int or modulus.bit_length() < 3072:
        raise AssertionError("modulus")
    return modulus


def _envelope(key: RSAPrivateKey, payload: dict[str, object]) -> str:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding

    from migrations_dev.plan import canonical_payload

    signature = key.sign(
        canonical_payload(payload),
        padding.PKCS1v15(),
        hashes.SHA256(),
    )
    if type(signature) is not bytes:
        raise AssertionError("signature")
    encoded = base64.b64encode(signature).decode("ascii")
    return json.dumps({"payload": payload, "signature": encoded})


def _base_payload(modulus: int, identity: tuple[str, str]) -> dict[str, object]:
    from migrations_dev.plan import (
        ADMINISTRATIVE_ACTOR,
        CHAIN,
        DOMAIN,
        GRANT_SQL,
        HEAD,
        REPLAY_POLICY,
        REQUIRED_DATABASE,
        REQUIRED_HOST,
        REQUIRED_PORT,
        REQUIRED_ROLE,
        REQUIRED_SYSTEM_IDENTIFIER,
        trust_anchor_fingerprint,
    )

    return {
        "administrative_actor": ADMINISTRATIVE_ACTOR,
        "campaign_id": "monday-dev-schema-01",
        "database": REQUIRED_DATABASE,
        "decision": EXECUTION_GRANT,
        "domain": DOMAIN,
        "executor": REQUIRED_ROLE,
        "expires_at": "2026-12-13T18:00:00Z",
        "git_commit": identity[0],
        "git_tree": identity[1],
        "grants": list(GRANT_SQL),
        "host": REQUIRED_HOST,
        "issued_at": "2026-12-12T17:00:00Z",
        "maximum_attempts": 1,
        "not_before": "2026-12-12T16:00:00Z",
        "port": REQUIRED_PORT,
        "public_key_fingerprint": trust_anchor_fingerprint(modulus, 65537),
        "replay_policy": REPLAY_POLICY,
        "revision_ceiling": HEAD,
        "revisions": [revision for revision, _parent in CHAIN],
        "system_identifier": REQUIRED_SYSTEM_IDENTIFIER,
        "windows_identity": "operator-test",
    }


def _expect_invoke(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    key: RSAPrivateKey,
    document: str,
    code: str,
    *,
    status: str | None = "NOT_STARTED",
    pin: bool = True,
) -> None:
    _block_engine(monkeypatch)
    if pin:
        monkeypatch.setattr("migrations_dev.plan.TRUST_ANCHOR_MODULUS", _modulus(key))
    monkeypatch.setattr(
        "migrations_dev.env.current_windows_identity",
        lambda: "operator-test",
    )
    monkeypatch.setattr("migrations_dev.plan.current_time", lambda: _FIXED)
    if status is None:
        monkeypatch.setattr("migrations_dev.plan.CAMPAIGN_STATE_PATH", "")
    else:
        state = tmp_path / "campaign-state.txt"
        state.write_text(
            f"campaign_id=monday-dev-schema-01\nstatus={status}\n",
            encoding="utf-8",
        )
        monkeypatch.setattr("migrations_dev.plan.CAMPAIGN_STATE_PATH", str(state))
    manifest = tmp_path / "authorization.json"
    manifest.write_text(document, encoding="utf-8")
    os.environ["SWINGTRADE_DEV_SCHEMA_MANIFEST"] = str(manifest)
    os.environ[TARGET_ENV] = ACCEPTED_URL
    try:
        assert invoke_development_environment() == code
    finally:
        os.environ.pop("SWINGTRADE_DEV_SCHEMA_MANIFEST", None)
        os.environ.pop(TARGET_ENV, None)


@pytest.fixture(scope="module")
def signing_key() -> RSAPrivateKey:
    from cryptography.hazmat.primitives.asymmetric import rsa

    return rsa.generate_private_key(public_exponent=65537, key_size=3072)


@pytest.fixture(scope="module")
def other_key() -> RSAPrivateKey:
    from cryptography.hazmat.primitives.asymmetric import rsa

    return rsa.generate_private_key(public_exponent=65537, key_size=3072)


def test_valid_synthetic_signature_stops_before_the_engine(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signing_key: RSAPrivateKey,
) -> None:
    from migrations_dev.plan import authorization_problem, execution_block

    identity = _git_identity()
    modulus = _modulus(signing_key)
    payload = _base_payload(modulus, identity)
    document = _envelope(signing_key, payload)
    assert (
        authorization_problem(
            document,
            modulus=modulus,
            exponent=65537,
            identity=identity,
            windows_identity="operator-test",
            now=_FIXED,
            campaign_text="campaign_id=monday-dev-schema-01\nstatus=NOT_STARTED\n",
            migration_ok=True,
        )
        is None
    )
    assert execution_block() == "SECURITY_PREREQUISITE_BLOCKED"
    _expect_invoke(
        monkeypatch,
        tmp_path,
        signing_key,
        document,
        "SECURITY_PREREQUISITE_BLOCKED",
    )


def test_unpinned_key_rejects_a_valid_signature(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signing_key: RSAPrivateKey,
) -> None:
    identity = _git_identity()
    document = _envelope(signing_key, _base_payload(_modulus(signing_key), identity))
    _expect_invoke(
        monkeypatch,
        tmp_path,
        signing_key,
        document,
        "TRUST_ANCHOR_ABSENT",
        pin=False,
    )


def test_wrong_signing_key_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signing_key: RSAPrivateKey,
    other_key: RSAPrivateKey,
) -> None:
    identity = _git_identity()
    payload = _base_payload(_modulus(signing_key), identity)
    _expect_invoke(
        monkeypatch,
        tmp_path,
        signing_key,
        _envelope(other_key, payload),
        "SIGNATURE_REJECTED",
    )


def test_wrong_pinned_fingerprint_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signing_key: RSAPrivateKey,
    other_key: RSAPrivateKey,
) -> None:
    from migrations_dev.plan import trust_anchor_fingerprint

    identity = _git_identity()
    payload = _base_payload(_modulus(signing_key), identity)
    payload["public_key_fingerprint"] = trust_anchor_fingerprint(_modulus(other_key), 65537)
    _expect_invoke(
        monkeypatch,
        tmp_path,
        signing_key,
        _envelope(signing_key, payload),
        "FINGERPRINT_MISMATCH",
    )


def test_modified_database_name_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signing_key: RSAPrivateKey,
) -> None:
    identity = _git_identity()
    modulus = _modulus(signing_key)
    payload = _base_payload(modulus, identity)
    signed = _envelope(signing_key, payload)
    tampered = signed.replace("swingtrade_receipt_dev", "swingtrade_receipt_test", 1)
    _expect_invoke(monkeypatch, tmp_path, signing_key, tampered, "SIGNATURE_REJECTED")
    payload["database"] = "swingtrade_receipt_test"
    _expect_invoke(
        monkeypatch,
        tmp_path,
        signing_key,
        _envelope(signing_key, payload),
        "DATABASE_REJECTED",
    )


def test_modified_role_revision_grant_and_campaign_are_rejected(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signing_key: RSAPrivateKey,
) -> None:
    identity = _git_identity()
    modulus = _modulus(signing_key)
    role = _base_payload(modulus, identity)
    role["executor"] = "swingtrade_app"
    _expect_invoke(
        monkeypatch,
        tmp_path,
        signing_key,
        _envelope(signing_key, role),
        "ROLE_REJECTED",
    )
    admin = _base_payload(modulus, identity)
    admin["administrative_actor"] = "postgres"
    _expect_invoke(
        monkeypatch,
        tmp_path,
        signing_key,
        _envelope(signing_key, admin),
        "ROLE_REJECTED",
    )
    commit = _base_payload(modulus, identity)
    commit["git_commit"] = "ab" * 20
    _expect_invoke(
        monkeypatch,
        tmp_path,
        signing_key,
        _envelope(signing_key, commit),
        "SOURCE_MISMATCH",
    )
    tree = _base_payload(modulus, identity)
    tree["git_tree"] = "cd" * 20
    _expect_invoke(
        monkeypatch,
        tmp_path,
        signing_key,
        _envelope(signing_key, tree),
        "SOURCE_MISMATCH",
    )
    revision = _base_payload(modulus, identity)
    names = revision["revisions"]
    assert isinstance(names, list)
    revision["revisions"] = [*names[:-1], "0005_unapproved"]
    _expect_invoke(
        monkeypatch,
        tmp_path,
        signing_key,
        _envelope(signing_key, revision),
        "REVISION_REJECTED",
    )
    grant = _base_payload(modulus, identity)
    statements = grant["grants"]
    assert isinstance(statements, list)
    changed = list(statements)
    changed[3] = str(changed[3]).replace("UPDATE", "UPDATE, DELETE")
    grant["grants"] = changed
    _expect_invoke(
        monkeypatch,
        tmp_path,
        signing_key,
        _envelope(signing_key, grant),
        "GRANT_REJECTED",
    )
    campaign = _base_payload(modulus, identity)
    campaign["campaign_id"] = "other-campaign-01"
    _expect_invoke(
        monkeypatch,
        tmp_path,
        signing_key,
        _envelope(signing_key, campaign),
        "CAMPAIGN_MISMATCH",
    )


def test_expired_and_future_authorizations_are_rejected(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signing_key: RSAPrivateKey,
) -> None:
    identity = _git_identity()
    modulus = _modulus(signing_key)
    expired = _base_payload(modulus, identity)
    expired["expires_at"] = "2026-12-12T17:30:00Z"
    _expect_invoke(
        monkeypatch,
        tmp_path,
        signing_key,
        _envelope(signing_key, expired),
        "AUTHORIZATION_EXPIRED",
    )
    future = _base_payload(modulus, identity)
    future["not_before"] = "2026-12-12T19:00:00Z"
    future["issued_at"] = "2026-12-12T19:00:00Z"
    _expect_invoke(
        monkeypatch,
        tmp_path,
        signing_key,
        _envelope(signing_key, future),
        "NOT_YET_VALID",
    )
    ambiguous = _base_payload(modulus, identity)
    ambiguous["issued_at"] = "2026-12-12T17:00:00+00:00"
    _expect_invoke(
        monkeypatch,
        tmp_path,
        signing_key,
        _envelope(signing_key, ambiguous),
        "TIMESTAMP_REJECTED",
    )


def test_duplicate_and_malformed_authorization_json_are_rejected(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signing_key: RSAPrivateKey,
) -> None:
    duplicate = '{"payload":{"domain":"x","domain":"y"},"signature":"AA=="}'
    _expect_invoke(
        monkeypatch,
        tmp_path,
        signing_key,
        duplicate,
        "AUTHORIZATION_MALFORMED",
    )
    _expect_invoke(monkeypatch, tmp_path, signing_key, "{", "AUTHORIZATION_MALFORMED")
    identity = _git_identity()
    extra = _base_payload(_modulus(signing_key), identity)
    extra["sha256"] = "ab" * 32
    _expect_invoke(
        monkeypatch,
        tmp_path,
        signing_key,
        _envelope(signing_key, extra),
        "UNKNOWN_FIELD",
    )


def test_other_purpose_and_copied_signature_are_rejected(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signing_key: RSAPrivateKey,
) -> None:
    identity = _git_identity()
    modulus = _modulus(signing_key)
    domain = _base_payload(modulus, identity)
    domain["domain"] = "SWINGTRADE_ALPACA_PAPER_GRANT_V1"
    _expect_invoke(
        monkeypatch,
        tmp_path,
        signing_key,
        _envelope(signing_key, domain),
        "DOMAIN_REJECTED",
    )
    decision = _base_payload(modulus, identity)
    decision["decision"] = "OPERATOR_ALPACA_PAPER_CAMPAIGN_AUTHORIZED"
    _expect_invoke(
        monkeypatch,
        tmp_path,
        signing_key,
        _envelope(signing_key, decision),
        "DECISION_REJECTED",
    )
    foreign = json.loads(_envelope(signing_key, domain))
    valid = json.loads(_envelope(signing_key, _base_payload(modulus, identity)))
    valid["signature"] = foreign["signature"]
    _expect_invoke(
        monkeypatch,
        tmp_path,
        signing_key,
        json.dumps(valid),
        "SIGNATURE_REJECTED",
    )


def test_revoked_replayed_and_ambiguous_campaigns_are_rejected(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signing_key: RSAPrivateKey,
) -> None:
    from migrations_dev.plan import next_campaign_status

    identity = _git_identity()
    document = _envelope(signing_key, _base_payload(_modulus(signing_key), identity))
    _expect_invoke(
        monkeypatch,
        tmp_path,
        signing_key,
        document,
        "CAMPAIGN_REVOKED",
        status="REFUSED",
    )
    for status in ("STARTED", "COMMITTED_VERIFIED", "FAILED_RECONCILIATION_REQUIRED"):
        _expect_invoke(
            monkeypatch,
            tmp_path,
            signing_key,
            document,
            "CAMPAIGN_REPLAY_REJECTED",
            status=status,
        )
    assert next_campaign_status("NOT_STARTED", "start") == "STARTED"
    assert next_campaign_status("STARTED", "ambiguous") == "FAILED_RECONCILIATION_REQUIRED"
    with pytest.raises(DevSchemaRejected) as caught:
        next_campaign_status("FAILED_RECONCILIATION_REQUIRED", "start")
    assert caught.value.code == "CAMPAIGN_REPLAY_REJECTED"
    with pytest.raises(DevSchemaRejected) as replayed:
        next_campaign_status("STARTED", "start")
    assert replayed.value.code == "CAMPAIGN_REPLAY_REJECTED"


def test_windows_identity_ignores_the_process_environment(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signing_key: RSAPrivateKey,
) -> None:
    identity = _git_identity()
    payload = _base_payload(_modulus(signing_key), identity)
    payload["windows_identity"] = "imposter"
    os.environ["USERNAME"] = "imposter"
    try:
        _expect_invoke(
            monkeypatch,
            tmp_path,
            signing_key,
            _envelope(signing_key, payload),
            "WINDOWS_IDENTITY_REJECTED",
        )
    finally:
        os.environ.pop("USERNAME", None)


def test_security_prerequisite_blocks_a_valid_signature(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signing_key: RSAPrivateKey,
) -> None:
    identity = _git_identity()
    document = _envelope(signing_key, _base_payload(_modulus(signing_key), identity))
    os.environ["SWINGTRADE_DEV_SCHEMA_SOURCE_GRANT"] = SOURCE_GRANT
    os.environ["SWINGTRADE_DEV_SCHEMA_EXECUTION_GRANT"] = EXECUTION_GRANT
    try:
        _expect_invoke(
            monkeypatch,
            tmp_path,
            signing_key,
            document,
            "SECURITY_PREREQUISITE_BLOCKED",
        )
    finally:
        os.environ.pop("SWINGTRADE_DEV_SCHEMA_SOURCE_GRANT", None)
        os.environ.pop("SWINGTRADE_DEV_SCHEMA_EXECUTION_GRANT", None)


def test_direct_migration_functions_cannot_bypass_the_gate(
    monkeypatch: pytest.MonkeyPatch,
    signing_key: RSAPrivateKey,
) -> None:
    from migrations_dev.env import apply_revision_upgrade

    connection = _empty_connection()
    with pytest.raises(DevSchemaRejected) as absent:
        apply_revision_upgrade(connection)
    assert absent.value.code == "TRUST_ANCHOR_ABSENT"
    monkeypatch.setattr("migrations_dev.plan.TRUST_ANCHOR_MODULUS", _modulus(signing_key))
    with pytest.raises(DevSchemaRejected) as blocked:
        apply_revision_upgrade(connection)
    with pytest.raises(DevSchemaRejected) as forced:
        run_authorized_migration(connection, bound=True)
    assert blocked.value.code == "SECURITY_PREREQUISITE_BLOCKED"
    assert forced.value.code == "SECURITY_PREREQUISITE_BLOCKED"
    assert connection.began is False
    assert connection.statements == []


def test_tampered_migration_and_unexpected_target_stop_before_the_engine(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signing_key: RSAPrivateKey,
) -> None:
    from migrations_dev.plan import migration_content_problem as real_content

    identity = _git_identity()
    modulus = _modulus(signing_key)
    document = _envelope(signing_key, _base_payload(modulus, identity))

    def tampered(_root: Path) -> str:
        return "MIGRATION_CONTENT_MISMATCH"

    monkeypatch.setattr("migrations_dev.env.migration_content_problem", tampered)
    _expect_invoke(
        monkeypatch,
        tmp_path,
        signing_key,
        document,
        "MIGRATION_CONTENT_MISMATCH",
    )
    monkeypatch.setattr("migrations_dev.env.migration_content_problem", real_content)
    port = _base_payload(modulus, identity)
    port["port"] = 5432
    _expect_invoke(
        monkeypatch,
        tmp_path,
        signing_key,
        _envelope(signing_key, port),
        "PORT_REJECTED",
    )
    host = _base_payload(modulus, identity)
    host["host"] = "10.0.0.8"
    _expect_invoke(
        monkeypatch,
        tmp_path,
        signing_key,
        _envelope(signing_key, host),
        "HOST_REJECTED",
    )
    identifier = _base_payload(modulus, identity)
    identifier["system_identifier"] = 1
    _expect_invoke(
        monkeypatch,
        tmp_path,
        signing_key,
        _envelope(signing_key, identifier),
        "SYSTEM_IDENTIFIER_REJECTED",
    )


def test_libpq_override_rejects_a_signed_authorization(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signing_key: RSAPrivateKey,
) -> None:
    identity = _git_identity()
    document = _envelope(signing_key, _base_payload(_modulus(signing_key), identity))
    os.environ["PGPASSWORD"] = "not-a-real-secret"
    try:
        _expect_invoke(
            monkeypatch,
            tmp_path,
            signing_key,
            document,
            "LIBPQ_OVERRIDE_REJECTED",
        )
    finally:
        os.environ.pop("PGPASSWORD", None)


def test_campaign_state_inside_the_source_tree_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signing_key: RSAPrivateKey,
) -> None:
    identity = _git_identity()
    document = _envelope(signing_key, _base_payload(_modulus(signing_key), identity))
    _block_engine(monkeypatch)
    monkeypatch.setattr("migrations_dev.plan.TRUST_ANCHOR_MODULUS", _modulus(signing_key))
    monkeypatch.setattr(
        "migrations_dev.env.current_windows_identity",
        lambda: "operator-test",
    )
    monkeypatch.setattr("migrations_dev.plan.current_time", lambda: _FIXED)
    root = Path(__file__).resolve().parents[2]
    monkeypatch.setattr(
        "migrations_dev.plan.CAMPAIGN_STATE_PATH",
        str(root / "alembic.dev.ini"),
    )
    manifest = tmp_path / "authorization.json"
    manifest.write_text(document, encoding="utf-8")
    os.environ["SWINGTRADE_DEV_SCHEMA_MANIFEST"] = str(manifest)
    os.environ[TARGET_ENV] = ACCEPTED_URL
    try:
        assert invoke_development_environment() == "CAMPAIGN_STATE_INSIDE_SOURCE"
    finally:
        os.environ.pop("SWINGTRADE_DEV_SCHEMA_MANIFEST", None)
        os.environ.pop(TARGET_ENV, None)


def test_undersized_modulus_is_not_a_trust_anchor(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from cryptography.hazmat.primitives.asymmetric import rsa

    from migrations_dev.plan import trust_anchor_problem

    small = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    modulus = small.public_key().public_numbers().n
    assert isinstance(modulus, int)
    assert trust_anchor_problem(modulus, 65537) == "TRUST_ANCHOR_ABSENT"
    identity = _git_identity()
    payload = _base_payload(modulus, identity)
    payload["public_key_fingerprint"] = "ab" * 32
    document = _envelope(small, payload)
    _block_engine(monkeypatch)
    monkeypatch.setattr("migrations_dev.plan.TRUST_ANCHOR_MODULUS", modulus)
    monkeypatch.setattr(
        "migrations_dev.env.current_windows_identity",
        lambda: "operator-test",
    )
    monkeypatch.setattr("migrations_dev.plan.current_time", lambda: _FIXED)
    monkeypatch.setattr("migrations_dev.plan.CAMPAIGN_STATE_PATH", "")
    manifest = tmp_path / "small.json"
    manifest.write_text(document, encoding="utf-8")
    os.environ["SWINGTRADE_DEV_SCHEMA_MANIFEST"] = str(manifest)
    try:
        assert invoke_development_environment() == "TRUST_ANCHOR_ABSENT"
    finally:
        os.environ.pop("SWINGTRADE_DEV_SCHEMA_MANIFEST", None)


def test_postgres_verifier_does_not_import_alpaca() -> None:
    root = Path(__file__).resolve().parents[2]
    source = (root / "migrations_dev" / "plan.py").read_text(encoding="utf-8")
    env_source = (root / "migrations_dev" / "env.py").read_text(encoding="utf-8")
    assert "alpaca_paper_grant" not in source
    assert "PRODUCTION_PUBLIC_MODULUS" not in source
    assert "alpaca_paper_grant" not in env_source
    assert "PRODUCTION_PUBLIC_MODULUS" not in env_source


class _OpenConnection(FakeConnection):
    def execute(self, statement: object) -> _Result:
        sql = str(statement)
        self.statements.append(sql)
        for key, result in self.answers.items():
            if key in sql:
                return result
        return _Result(rows=[])


def _arm_operational(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signing_key: RSAPrivateKey,
    document: str,
) -> dict[str, int]:
    calls = {"engine": 0, "socket": 0}
    connection = _OpenConnection(_empty_connection().answers)

    class _Engine:
        def connect(self) -> _OpenConnection:
            return connection

        def dispose(self) -> None:
            return None

    def factory(*_args: object, **_kwargs: object) -> _Engine:
        calls["engine"] += 1
        return _Engine()

    def fail_connect(*_args: object, **_kwargs: object) -> None:
        calls["socket"] += 1
        raise AssertionError("real socket connect")

    monkeypatch.setattr("migrations_dev.plan.TRUST_ANCHOR_MODULUS", _modulus(signing_key))
    monkeypatch.setattr("migrations_dev.plan.STAGE_E_CERTIFIED", True)
    monkeypatch.setattr("migrations_dev.plan.DATABASE_EXECUTION_EFFECTIVE", True)
    monkeypatch.setattr(
        "migrations_dev.env.current_windows_identity",
        lambda: "operator-test",
    )
    monkeypatch.setattr("migrations_dev.plan.current_time", lambda: _FIXED)
    monkeypatch.setattr("sqlalchemy.create_engine", factory)
    monkeypatch.setattr(socket.socket, "connect", fail_connect)
    state = tmp_path / "campaign-state.txt"
    state.write_text(
        "campaign_id=monday-dev-schema-01\nstatus=NOT_STARTED\n",
        encoding="utf-8",
    )
    monkeypatch.setattr("migrations_dev.plan.CAMPAIGN_STATE_PATH", str(state))
    manifest = tmp_path / "authorization.json"
    manifest.write_text(document, encoding="utf-8")
    os.environ["SWINGTRADE_DEV_SCHEMA_MANIFEST"] = str(manifest)
    os.environ[TARGET_ENV] = ACCEPTED_URL
    return calls


def _clear_operational_env() -> None:
    os.environ.pop("SWINGTRADE_DEV_SCHEMA_MANIFEST", None)
    os.environ.pop(TARGET_ENV, None)


def test_source_gates_stay_closed() -> None:
    from migrations_dev.plan import (
        APPROACH_B_CAMPAIGN_STATE_PATH,
        APPROACH_B_EVIDENCE_PATH,
        APPROACH_B_TRUST_ANCHOR_MODULUS,
        CAMPAIGN_STATE_PATH,
        DATABASE_EXECUTION_EFFECTIVE,
        STAGE_E_CERTIFIED,
        TRUST_ANCHOR_MODULUS,
        execution_attestation_problem,
    )

    assert TRUST_ANCHOR_MODULUS is None
    assert STAGE_E_CERTIFIED is False
    assert DATABASE_EXECUTION_EFFECTIVE is False
    assert CAMPAIGN_STATE_PATH == ""
    assert APPROACH_B_TRUST_ANCHOR_MODULUS is None
    assert APPROACH_B_CAMPAIGN_STATE_PATH.endswith("campaign-state.txt")
    assert APPROACH_B_EVIDENCE_PATH.endswith("evidence.jsonl")
    assert "swing-trading-automation" not in APPROACH_B_CAMPAIGN_STATE_PATH
    assert "swing-trading-automation" not in APPROACH_B_EVIDENCE_PATH
    assert execution_attestation_problem("status=BOUND") == "TRUST_ANCHOR_ABSENT"


def test_synthetic_authorization_can_reach_a_fake_migration(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signing_key: RSAPrivateKey,
) -> None:
    identity = _git_identity()
    document = _envelope(signing_key, _base_payload(_modulus(signing_key), identity))
    calls = _arm_operational(monkeypatch, tmp_path, signing_key, document)
    monkeypatch.setattr("migrations_dev.env._run_alembic_upgrade", lambda _connection: None)
    try:
        assert invoke_development_environment() == "TRANSACTION_CLOSED"
        assert calls == {"engine": 1, "socket": 0}
        status = (tmp_path / "campaign-state.txt").read_text(encoding="utf-8")
        assert "status=COMMITTED_VERIFIED" in status
        assert invoke_development_environment() == "CAMPAIGN_REPLAY_REJECTED"
        assert calls["engine"] == 1
    finally:
        _clear_operational_env()


def test_ambiguous_migration_is_not_retried(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signing_key: RSAPrivateKey,
) -> None:
    identity = _git_identity()
    document = _envelope(signing_key, _base_payload(_modulus(signing_key), identity))
    calls = _arm_operational(monkeypatch, tmp_path, signing_key, document)

    def fail(_connection: object) -> None:
        raise RuntimeError("synthetic ambiguous migration")

    monkeypatch.setattr("migrations_dev.env._run_alembic_upgrade", fail)
    try:
        assert invoke_development_environment() == "FAILED_RECONCILIATION_REQUIRED"
        status = (tmp_path / "campaign-state.txt").read_text(encoding="utf-8")
        assert "status=FAILED_RECONCILIATION_REQUIRED" in status
        assert invoke_development_environment() == "CAMPAIGN_REPLAY_REJECTED"
        assert calls == {"engine": 1, "socket": 0}
    finally:
        _clear_operational_env()


def test_concurrent_and_interrupted_campaigns_do_not_open_an_engine(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signing_key: RSAPrivateKey,
) -> None:
    identity = _git_identity()
    document = _envelope(signing_key, _base_payload(_modulus(signing_key), identity))
    calls = _arm_operational(monkeypatch, tmp_path, signing_key, document)
    lock = tmp_path / "campaign-state.txt.lock"
    lock.write_text("held\n", encoding="utf-8")
    try:
        assert invoke_development_environment() == "CONCURRENT_CAMPAIGN_REJECTED"
        assert calls["engine"] == 0
        lock.unlink()
        state = tmp_path / "campaign-state.txt"
        state.write_text(
            "campaign_id=monday-dev-schema-01\nstatus=STARTED\n",
            encoding="utf-8",
        )
        assert invoke_development_environment() == "CAMPAIGN_REPLAY_REJECTED"
        assert calls["engine"] == 0
        assert calls["socket"] == 0
    finally:
        _clear_operational_env()


def test_rewritten_campaign_file_cannot_reset_the_journal(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signing_key: RSAPrivateKey,
) -> None:
    identity = _git_identity()
    document = _envelope(signing_key, _base_payload(_modulus(signing_key), identity))
    calls = _arm_operational(monkeypatch, tmp_path, signing_key, document)
    journal = tmp_path / "campaign-state.txt.journal"
    journal.write_text("STARTED\n", encoding="utf-8")
    try:
        assert invoke_development_environment() == "CAMPAIGN_STATE_REJECTED"
        assert calls["engine"] == 0
    finally:
        _clear_operational_env()


def test_bound_flag_and_forged_permit_do_not_migrate(
    monkeypatch: pytest.MonkeyPatch,
    signing_key: RSAPrivateKey,
) -> None:
    from migrations_dev.env import _ExecutionPermit, apply_revision_upgrade

    connection = _empty_connection()
    monkeypatch.setattr("migrations_dev.plan.TRUST_ANCHOR_MODULUS", _modulus(signing_key))
    monkeypatch.setattr("migrations_dev.plan.STAGE_E_CERTIFIED", True)
    monkeypatch.setattr("migrations_dev.plan.DATABASE_EXECUTION_EFFECTIVE", True)
    forged = _ExecutionPermit("ab" * 32)
    with pytest.raises(DevSchemaRejected) as upgrade:
        apply_revision_upgrade(connection, forged)
    with pytest.raises(DevSchemaRejected) as forced:
        run_authorized_migration(connection, bound=True)
    assert upgrade.value.code == "FORGED_EXECUTION_CONTEXT"
    assert forced.value.code == "FORGED_EXECUTION_CONTEXT"
    assert connection.began is False
    assert connection.statements == []


def test_freed_permit_identity_cannot_authorize_migration(
    monkeypatch: pytest.MonkeyPatch,
    signing_key: RSAPrivateKey,
) -> None:
    from migrations_dev.env import (
        _ExecutionPermit,
        _issue_permit,
        _permit_ok,
        apply_revision_upgrade,
    )

    monkeypatch.setattr("migrations_dev.plan.TRUST_ANCHOR_MODULUS", _modulus(signing_key))
    monkeypatch.setattr("migrations_dev.plan.STAGE_E_CERTIFIED", True)
    monkeypatch.setattr("migrations_dev.plan.DATABASE_EXECUTION_EFFECTIVE", True)

    issued = _issue_permit("cd" * 32)
    assert _permit_ok(issued) is True
    del issued
    gc.collect()
    forged = [_ExecutionPermit("cd" * 32) for _ in range(64)]
    assert all(_permit_ok(item) is False for item in forged)
    connection = _empty_connection()
    with pytest.raises(DevSchemaRejected) as caught:
        apply_revision_upgrade(connection, forged[0])
    assert caught.value.code == "FORGED_EXECUTION_CONTEXT"
    assert connection.began is False


def test_policy_environment_cannot_open_the_execution_gates(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signing_key: RSAPrivateKey,
) -> None:
    identity = _git_identity()
    document = _envelope(signing_key, _base_payload(_modulus(signing_key), identity))
    os.environ["SWINGTRADE_STAGE_E_CERTIFIED"] = "true"
    os.environ["SWINGTRADE_DATABASE_EXECUTION_EFFECTIVE"] = "true"
    try:
        _expect_invoke(
            monkeypatch,
            tmp_path,
            signing_key,
            document,
            "POLICY_OVERRIDE_REJECTED",
        )
    finally:
        os.environ.pop("SWINGTRADE_STAGE_E_CERTIFIED", None)
        os.environ.pop("SWINGTRADE_DATABASE_EXECUTION_EFFECTIVE", None)


def test_private_key_material_is_not_returned(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _block_engine(monkeypatch)
    secret = "BEGIN RSA PRIVATE KEY\nnot-a-real-key\n"
    manifest = tmp_path / "pem.txt"
    manifest.write_text(secret, encoding="utf-8")
    os.environ["SWINGTRADE_DEV_SCHEMA_MANIFEST"] = str(manifest)
    try:
        result = invoke_development_environment()
    finally:
        os.environ.pop("SWINGTRADE_DEV_SCHEMA_MANIFEST", None)
    assert result == "MANIFEST_REJECTED"
    assert "PRIVATE" not in result
    assert "not-a-real-key" not in result


def test_missing_campaign_state_and_protected_database_are_rejected(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signing_key: RSAPrivateKey,
) -> None:
    identity = _git_identity()
    modulus = _modulus(signing_key)
    document = _envelope(signing_key, _base_payload(modulus, identity))
    _expect_invoke(
        monkeypatch,
        tmp_path,
        signing_key,
        document,
        "CAMPAIGN_STATE_ABSENT",
        status=None,
    )
    protected = _base_payload(modulus, identity)
    protected["database"] = "postgres"
    _expect_invoke(
        monkeypatch,
        tmp_path,
        signing_key,
        _envelope(signing_key, protected),
        "DATABASE_REJECTED",
    )


def test_approach_b_production_entry_stays_closed(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from migrations_dev.env import invoke_one_time_bootstrap
    from migrations_dev.plan import (
        APPROACH_B_TRUST_ANCHOR_MODULUS,
        STAGE_E_CERTIFIED,
        TRUST_ANCHOR_MODULUS,
    )

    _block_engine(monkeypatch)
    monkeypatch.setattr("migrations_dev.env.source_tree_problem", lambda: None)
    monkeypatch.setattr(
        "migrations_dev.plan.APPROACH_B_EVIDENCE_PATH",
        str(tmp_path / "approach-b-evidence.jsonl"),
    )
    assert APPROACH_B_TRUST_ANCHOR_MODULUS is None
    assert TRUST_ANCHOR_MODULUS is None
    assert STAGE_E_CERTIFIED is False
    assert invoke_one_time_bootstrap() == "AUTHORIZATION_MISSING"
    document = tmp_path / "one-time.json"
    document.write_text("{}", encoding="utf-8")
    os.environ["SWINGTRADE_DEV_SCHEMA_ONE_TIME_AUTHORIZATION"] = str(document)
    try:
        assert invoke_one_time_bootstrap() == "AUTHORIZATION_MALFORMED"
    finally:
        os.environ.pop("SWINGTRADE_DEV_SCHEMA_ONE_TIME_AUTHORIZATION", None)
    os.environ["SWINGTRADE_STAGE_E_CERTIFIED"] = "true"
    try:
        assert invoke_one_time_bootstrap() == "POLICY_OVERRIDE_REJECTED"
    finally:
        os.environ.pop("SWINGTRADE_STAGE_E_CERTIFIED", None)
