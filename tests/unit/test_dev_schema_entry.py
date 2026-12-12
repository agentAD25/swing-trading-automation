"""Synthetic tests for the staged development entry point. No database connection."""

from __future__ import annotations

import hashlib
import os
import shutil
import socket
import subprocess
from pathlib import Path

import pytest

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
ACCEPTED_URL = (
    "postgresql+psycopg://swingtrade_migrator@127.0.0.1:5433/swingtrade_receipt_dev"
)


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
    assert evaluate_manifest(
        mismatched,
        actual,
        identity=("ab" * 20, "cd" * 20),
    ) == "MANIFEST_MISMATCH"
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
    assert caught.value.code == "ATTESTATION_ABSENT"
    with pytest.raises(DevSchemaRejected) as forced:
        run_authorized_migration(connection, bound=True)
    assert forced.value.code == "ATTESTATION_ABSENT"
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
        assert invoke_development_environment() == "ATTESTATION_ABSENT"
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
    monkeypatch.setattr(
        "migrations_dev.plan.EXECUTION_ATTESTATION_SHA256",
        hashlib.sha256(body.encode("utf-8")).hexdigest(),
    )
    assert execution_attestation_problem(body) == "TRUST_ANCHOR_ABSENT"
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
