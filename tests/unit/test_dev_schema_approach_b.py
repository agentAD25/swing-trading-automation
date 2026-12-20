"""Offline Approach B tests. Disposable keys are not production authority."""

from __future__ import annotations

import base64
import json
import os
import socket
from datetime import UTC, datetime
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey

from migrations_dev.env import (
    invoke_development_environment,
    invoke_one_time_bootstrap,
    run_approach_b_migration,
    signed_approach_b_problem,
)
from migrations_dev.plan import (
    ACCEPTED_MIGRATION_SHA256,
    ADMINISTRATIVE_ACTOR,
    APPROACH_B_DOMAIN,
    APPROACH_B_EXECUTION,
    APPROACH_B_POLICY,
    APPROACH_B_TRUST_ANCHOR_MODULUS,
    CAMPAIGN_STATE_PATH,
    CHAIN,
    DATABASE_EXECUTION_EFFECTIVE,
    GRANT_SQL,
    HEAD,
    REQUIRED_DATABASE,
    REQUIRED_HOST,
    REQUIRED_PORT,
    REQUIRED_ROLE,
    REQUIRED_SYSTEM_IDENTIFIER,
    RUNTIME_FILES,
    STAGE_E_CERTIFIED,
    TARGET_ENV,
    TRUST_ANCHOR_MODULUS,
    DevSchemaRejected,
    approach_b_authorization_problem,
    canonical_payload,
    execution_attestation_problem,
    execution_block,
    observed_application_grant_problem,
    post_migration_problem,
    service_isolation_problem,
    trust_anchor_fingerprint,
)

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 19, 18, 0, tzinfo=UTC)
ACCEPTED_URL = "postgresql+psycopg://swingtrade_migrator@127.0.0.1:5433/swingtrade_receipt_dev"
DISPOSABLE_TEST_FIXTURE = "DISPOSABLE_TEST_FIXTURE"
CAMPAIGN_ID = "LANE4ONEBOOT"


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
        return _Result(rows=[])

    def begin(self) -> _Transaction:
        self.began = True
        return self.transaction

    def close(self) -> None:
        self.closed = True


def _git_identity() -> tuple[str, str]:
    import subprocess

    commit = subprocess.check_output(
        ["git", "-C", str(ROOT), "rev-parse", "HEAD"],
        text=True,
    ).strip()
    tree = subprocess.check_output(
        ["git", "-C", str(ROOT), "rev-parse", "HEAD^{tree}"],
        text=True,
    ).strip()
    return commit, tree


def _runtime_hashes() -> dict[str, str]:
    import hashlib

    return {
        relative: hashlib.sha256((ROOT / relative).read_bytes()).hexdigest()
        for relative in RUNTIME_FILES
    }


def _modulus(key: RSAPrivateKey) -> int:
    modulus = key.public_key().public_numbers().n
    if type(modulus) is not int or modulus.bit_length() < 3072:
        raise AssertionError("modulus")
    return modulus


def _payload(modulus: int, identity: tuple[str, str]) -> dict[str, object]:
    return {
        "administrative_actor": ADMINISTRATIVE_ACTOR,
        "campaign_id": CAMPAIGN_ID,
        "database": REQUIRED_DATABASE,
        "decision": APPROACH_B_EXECUTION,
        "domain": APPROACH_B_DOMAIN,
        "executor": REQUIRED_ROLE,
        "expires_at": "2026-12-21T23:59:59Z",
        "git_commit": identity[0],
        "git_tree": identity[1],
        "grants": list(GRANT_SQL),
        "host": REQUIRED_HOST,
        "issued_at": "2026-12-19T17:00:00Z",
        "maximum_attempts": 1,
        "migration_sha256": dict(ACCEPTED_MIGRATION_SHA256),
        "not_before": "2026-12-19T00:00:00Z",
        "policy": APPROACH_B_POLICY,
        "port": REQUIRED_PORT,
        "public_key_fingerprint": trust_anchor_fingerprint(modulus, 65537),
        "replay_policy": "NO_AUTOMATIC_RETRY",
        "revision_ceiling": HEAD,
        "revisions": [revision for revision, _parent in CHAIN],
        "runtime_sha256": _runtime_hashes(),
        "system_identifier": REQUIRED_SYSTEM_IDENTIFIER,
        "windows_identity": "operator-test",
    }


def _envelope(key: RSAPrivateKey, payload: dict[str, object]) -> str:
    signature = key.sign(canonical_payload(payload), padding.PKCS1v15(), hashes.SHA256())
    encoded = base64.b64encode(signature).decode("ascii")
    return json.dumps({"payload": payload, "signature": encoded})


def _problem(
    document: str,
    modulus: int | None,
    identity: tuple[str, str] | None,
    *,
    campaign_text: str | None = f"campaign_id={CAMPAIGN_ID}\nstatus=NOT_STARTED\n",
    now: datetime = NOW,
    windows_identity: str = "operator-test",
    migration_ok: bool = True,
    runtime_hashes: dict[str, str] | None = None,
) -> str | None:
    return approach_b_authorization_problem(
        document,
        modulus=modulus,
        exponent=65537,
        identity=identity,
        windows_identity=windows_identity,
        now=now,
        campaign_text=campaign_text,
        migration_ok=migration_ok,
        runtime_hashes=runtime_hashes or _runtime_hashes(),
    )


def _grant_rows() -> list[tuple[object, ...]]:
    rows: list[tuple[object, ...]] = []
    matrix = {
        "domain_events": ("SELECT", "INSERT"),
        "idempotency_records": ("SELECT", "INSERT"),
        "order_intents": ("SELECT", "INSERT"),
        "outbox_items": ("SELECT", "INSERT", "UPDATE"),
        "instruction_receipts": ("SELECT", "INSERT"),
        "alembic_version": ("SELECT",),
    }
    for table, privileges in matrix.items():
        for privilege in privileges:
            rows.append((table, privilege))
    return rows


def _empty_answers() -> dict[str, _Result]:
    return {
        "current_user": _Result(
            ("swingtrade_migrator", "swingtrade_receipt_dev", "127.0.0.1/32", 5433)
        ),
        "system_identifier": _Result((REQUIRED_SYSTEM_IDENTIFIER,)),
        "has_database_privilege('swingtrade_migrator'": _Result((True, True, True)),
        "has_schema_privilege('swingtrade_app'": _Result((False,)),
        "swingtrade_receipt_test": _Result((False,)),
        "to_regclass": _Result((None,)),
        "pg_class": _Result(rows=[]),
        "role_table_grants": _Result(rows=[]),
    }


def _migrated_answers() -> dict[str, _Result]:
    tables = [
        ("domain_events",),
        ("idempotency_records",),
        ("order_intents",),
        ("outbox_items",),
        ("instruction_receipts",),
        ("alembic_version",),
    ]
    return {
        "current_user": _Result(
            ("swingtrade_migrator", "swingtrade_receipt_dev", "127.0.0.1/32", 5433)
        ),
        "system_identifier": _Result((REQUIRED_SYSTEM_IDENTIFIER,)),
        "has_database_privilege('swingtrade_migrator'": _Result((True, True, True)),
        "has_schema_privilege('swingtrade_app'": _Result((False,)),
        "swingtrade_receipt_test": _Result((False,)),
        "to_regclass": _Result(("alembic_version",)),
        "version_num": _Result((HEAD,)),
        "pg_class": _Result(rows=tables),
        "role_table_grants": _Result(rows=_grant_rows()),
    }


@pytest.fixture(scope="module")
def signing_key() -> RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=3072)


@pytest.fixture(scope="module")
def other_key() -> RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=3072)


def test_disposable_fixture_is_labeled_and_not_production_authority(
    signing_key: RSAPrivateKey,
) -> None:
    assert DISPOSABLE_TEST_FIXTURE == "DISPOSABLE_TEST_FIXTURE"
    assert APPROACH_B_TRUST_ANCHOR_MODULUS is None
    identity = _git_identity()
    document = _envelope(signing_key, _payload(_modulus(signing_key), identity))
    assert _problem(document, None, identity) == "TRUST_ANCHOR_ABSENT"
    assert _problem(document, _modulus(signing_key), identity) is None


def test_valid_signature_with_approved_test_key(signing_key: RSAPrivateKey) -> None:
    identity = _git_identity()
    document = _envelope(signing_key, _payload(_modulus(signing_key), identity))
    assert _problem(document, _modulus(signing_key), identity) is None


def test_invalid_signature_wrong_key_and_fingerprint(
    signing_key: RSAPrivateKey,
    other_key: RSAPrivateKey,
) -> None:
    identity = _git_identity()
    modulus = _modulus(signing_key)
    payload = _payload(modulus, identity)
    forged = json.dumps(
        {"payload": payload, "signature": base64.b64encode(b"x" * 384).decode("ascii")}
    )
    assert _problem(forged, modulus, identity) == "SIGNATURE_REJECTED"
    document = _envelope(signing_key, payload)
    assert _problem(document, _modulus(other_key), identity) == "SIGNATURE_REJECTED"
    payload["public_key_fingerprint"] = "ab" * 32
    assert _problem(_envelope(signing_key, payload), modulus, identity) == "FINGERPRINT_MISMATCH"


def test_changed_source_payload_target_and_ceiling(signing_key: RSAPrivateKey) -> None:
    identity = _git_identity()
    modulus = _modulus(signing_key)
    payload = _payload(modulus, identity)
    payload["git_commit"] = "a" * 40
    assert _problem(_envelope(signing_key, payload), modulus, identity) == "SOURCE_MISMATCH"
    payload = _payload(modulus, identity)
    runtime = _runtime_hashes()
    runtime["migrations_dev/plan.py"] = "0" * 64
    payload["runtime_sha256"] = runtime
    assert _problem(_envelope(signing_key, payload), modulus, identity) == "SOURCE_MISMATCH"
    payload = _payload(modulus, identity)
    payload["campaign_id"] = "LANE4CHANGED"
    signed = _envelope(signing_key, _payload(modulus, identity))
    loaded = json.loads(signed)
    loaded["payload"]["campaign_id"] = "LANE4CHANGED"
    tampered = json.dumps(loaded)
    assert _problem(tampered, modulus, identity) == "SIGNATURE_REJECTED"
    payload = _payload(modulus, identity)
    payload["database"] = "postgres"
    assert _problem(_envelope(signing_key, payload), modulus, identity) == "DATABASE_REJECTED"
    payload = _payload(modulus, identity)
    payload["port"] = 5432
    assert _problem(_envelope(signing_key, payload), modulus, identity) == "PORT_REJECTED"
    payload = _payload(modulus, identity)
    payload["system_identifier"] = 1
    assert (
        _problem(_envelope(signing_key, payload), modulus, identity) == "SYSTEM_IDENTIFIER_REJECTED"
    )
    payload = _payload(modulus, identity)
    payload["revision_ceiling"] = "0003_durable_dry_run_observation"
    assert _problem(_envelope(signing_key, payload), modulus, identity) == "REVISION_REJECTED"
    payload = _payload(modulus, identity)
    payload["executor"] = "swingtrade_app"
    assert _problem(_envelope(signing_key, payload), modulus, identity) == "ROLE_REJECTED"
    payload = _payload(modulus, identity)
    hashes = dict(ACCEPTED_MIGRATION_SHA256)
    hashes["migrations/versions/0004_instruction_receipts.py"] = "0" * 64
    payload["migration_sha256"] = hashes
    assert (
        _problem(_envelope(signing_key, payload), modulus, identity) == "MIGRATION_CONTENT_MISMATCH"
    )


def test_expired_replay_and_unauthorized_key_substitution(
    signing_key: RSAPrivateKey,
    other_key: RSAPrivateKey,
) -> None:
    identity = _git_identity()
    modulus = _modulus(signing_key)
    payload = _payload(modulus, identity)
    payload["expires_at"] = "2026-12-19T17:30:00Z"
    payload["issued_at"] = "2026-12-19T17:00:00Z"
    assert _problem(_envelope(signing_key, payload), modulus, identity) == "AUTHORIZATION_EXPIRED"
    document = _envelope(signing_key, _payload(modulus, identity))
    replay = f"campaign_id={CAMPAIGN_ID}\nstatus=STARTED\n"
    assert _problem(document, modulus, identity, campaign_text=replay) == "CAMPAIGN_REPLAY_REJECTED"
    substituted = _envelope(other_key, _payload(_modulus(other_key), identity))
    assert _problem(substituted, modulus, identity) == "SIGNATURE_REJECTED"


def test_approach_a_remains_fail_closed_and_stage_e_is_not_promoted() -> None:
    assert TRUST_ANCHOR_MODULUS is None
    assert STAGE_E_CERTIFIED is False
    assert DATABASE_EXECUTION_EFFECTIVE is False
    assert CAMPAIGN_STATE_PATH == ""
    assert execution_block() == "SECURITY_PREREQUISITE_BLOCKED"
    assert execution_attestation_problem("BOUND") == "TRUST_ANCHOR_ABSENT"
    assert invoke_development_environment() == "MANIFEST_MISSING"


def _arm_approach_b(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signing_key: RSAPrivateKey,
    document: str,
    *,
    migrate_answers: dict[str, _Result] | None = None,
    fresh_answers: dict[str, _Result] | None = None,
) -> dict[str, int]:
    calls = {"engine": 0, "socket": 0, "connect": 0}
    first = FakeConnection(migrate_answers or _empty_answers())
    second = FakeConnection(fresh_answers or _migrated_answers())

    class _Engine:
        def connect(self) -> FakeConnection:
            calls["connect"] += 1
            if calls["connect"] == 1:
                return first
            return second

        def dispose(self) -> None:
            return None

    def factory(*_args: object, **_kwargs: object) -> _Engine:
        calls["engine"] += 1
        return _Engine()

    def fail_connect(*_args: object, **_kwargs: object) -> None:
        calls["socket"] += 1
        raise AssertionError("real socket connect")

    monkeypatch.setattr(
        "migrations_dev.plan.APPROACH_B_TRUST_ANCHOR_MODULUS",
        _modulus(signing_key),
    )
    monkeypatch.setattr(
        "migrations_dev.plan.APPROACH_B_TRUST_ANCHOR_FINGERPRINT",
        trust_anchor_fingerprint(_modulus(signing_key), 65537),
    )
    monkeypatch.setattr("migrations_dev.env.current_windows_identity", lambda: "operator-test")
    monkeypatch.setattr("migrations_dev.plan.current_time", lambda: NOW)
    monkeypatch.setattr("migrations_dev.env.source_tree_problem", lambda: None)
    monkeypatch.setattr("sqlalchemy.create_engine", factory)
    monkeypatch.setattr(socket.socket, "connect", fail_connect)
    state = tmp_path / "approach-b-campaign.txt"
    state.write_text(f"campaign_id={CAMPAIGN_ID}\nstatus=NOT_STARTED\n", encoding="utf-8")
    evidence = tmp_path / "approach-b-evidence.jsonl"
    monkeypatch.setattr("migrations_dev.plan.APPROACH_B_CAMPAIGN_STATE_PATH", str(state))
    monkeypatch.setattr("migrations_dev.plan.APPROACH_B_EVIDENCE_PATH", str(evidence))
    manifest = tmp_path / "approach-b.json"
    manifest.write_text(document, encoding="utf-8")
    os.environ["SWINGTRADE_DEV_SCHEMA_ONE_TIME_AUTHORIZATION"] = str(manifest)
    os.environ[TARGET_ENV] = ACCEPTED_URL
    return calls


def _clear_approach_b_env() -> None:
    os.environ.pop("SWINGTRADE_DEV_SCHEMA_ONE_TIME_AUTHORIZATION", None)
    os.environ.pop(TARGET_ENV, None)


def test_synthetic_approach_b_authorization_can_reach_a_fake_migration(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signing_key: RSAPrivateKey,
) -> None:
    identity = _git_identity()
    document = _envelope(signing_key, _payload(_modulus(signing_key), identity))
    calls = _arm_approach_b(monkeypatch, tmp_path, signing_key, document)
    first_answers = _empty_answers()

    def fake_upgrade(connection: object) -> None:
        if not isinstance(connection, FakeConnection):
            raise AssertionError("fake connection")
        connection.answers.clear()
        connection.answers.update(_migrated_answers())

    monkeypatch.setattr("migrations_dev.env._run_alembic_upgrade", fake_upgrade)
    try:
        assert invoke_one_time_bootstrap() == "TRANSACTION_CLOSED"
        assert calls["engine"] == 1
        assert calls["socket"] == 0
        assert calls["connect"] == 2
        status = (tmp_path / "approach-b-campaign.txt").read_text(encoding="utf-8")
        assert "status=COMMITTED_VERIFIED" in status
        evidence = (tmp_path / "approach-b-evidence.jsonl").read_text(encoding="utf-8")
        assert "TRANSACTION_CLOSED" in evidence
        assert "://" not in evidence
        assert invoke_one_time_bootstrap() == "CAMPAIGN_REPLAY_REJECTED"
        assert calls["engine"] == 1
        _ = first_answers
    finally:
        _clear_approach_b_env()


def test_partial_failure_and_commit_ack_loss_are_not_retried(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signing_key: RSAPrivateKey,
) -> None:
    identity = _git_identity()
    document = _envelope(signing_key, _payload(_modulus(signing_key), identity))
    calls = _arm_approach_b(monkeypatch, tmp_path, signing_key, document)

    def fail(_connection: object) -> None:
        raise RuntimeError("synthetic partial migration")

    monkeypatch.setattr("migrations_dev.env._run_alembic_upgrade", fail)
    try:
        assert invoke_one_time_bootstrap() == "FAILED_RECONCILIATION_REQUIRED"
        status = (tmp_path / "approach-b-campaign.txt").read_text(encoding="utf-8")
        assert "status=FAILED_RECONCILIATION_REQUIRED" in status
        assert invoke_one_time_bootstrap() == "CAMPAIGN_REPLAY_REJECTED"
        assert calls["engine"] == 1
    finally:
        _clear_approach_b_env()


def test_commit_acknowledgment_loss_requires_reconciliation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signing_key: RSAPrivateKey,
) -> None:
    identity = _git_identity()
    document = _envelope(signing_key, _payload(_modulus(signing_key), identity))
    calls = _arm_approach_b(monkeypatch, tmp_path, signing_key, document)
    monkeypatch.setattr("migrations_dev.env._run_alembic_upgrade", lambda _connection: None)

    def lost_commit(owned: object) -> None:
        raise RuntimeError("synthetic commit acknowledgment loss")

    monkeypatch.setattr("migrations_dev.env.commit_owned", lost_commit)
    try:
        assert invoke_one_time_bootstrap() == "FAILED_RECONCILIATION_REQUIRED"
        assert invoke_one_time_bootstrap() == "CAMPAIGN_REPLAY_REJECTED"
        assert calls["engine"] == 1
        assert calls["socket"] == 0
    finally:
        _clear_approach_b_env()


def test_missing_temporary_grants_and_schema_mismatch(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signing_key: RSAPrivateKey,
) -> None:
    identity = _git_identity()
    document = _envelope(signing_key, _payload(_modulus(signing_key), identity))
    missing = _empty_answers()
    missing["has_database_privilege('swingtrade_migrator'"] = _Result((False, False, False))
    calls = _arm_approach_b(
        monkeypatch,
        tmp_path,
        signing_key,
        document,
        migrate_answers=missing,
    )
    monkeypatch.setattr("migrations_dev.env._run_alembic_upgrade", lambda _connection: None)
    try:
        assert invoke_one_time_bootstrap() == "TEMPORARY_PRIVILEGE_ABSENT"
        assert calls["socket"] == 0
    finally:
        _clear_approach_b_env()

    mismatch = _migrated_answers()
    mismatch["version_num"] = _Result(("0003_durable_dry_run_observation",))
    document = _envelope(signing_key, _payload(_modulus(signing_key), identity))
    _arm_approach_b(
        monkeypatch,
        tmp_path,
        signing_key,
        document,
        fresh_answers=mismatch,
    )
    state = tmp_path / "approach-b-campaign-2.txt"
    state.write_text(f"campaign_id={CAMPAIGN_ID}\nstatus=NOT_STARTED\n", encoding="utf-8")
    monkeypatch.setattr("migrations_dev.plan.APPROACH_B_CAMPAIGN_STATE_PATH", str(state))
    monkeypatch.setattr(
        "migrations_dev.env._run_alembic_upgrade",
        lambda connection: isinstance(connection, FakeConnection)
        and connection.answers.update(_migrated_answers()),
    )
    try:
        assert invoke_one_time_bootstrap() == "REVISION_MISMATCH"
    finally:
        _clear_approach_b_env()


def test_privilege_matrix_unrelated_rows_and_protected_service() -> None:
    grants = {
        table: {
            "SELECT": True,
            "INSERT": table != "alembic_version",
            "UPDATE": table == "outbox_items",
            "DELETE": False,
            "TRUNCATE": False,
        }
        for table in (
            "domain_events",
            "idempotency_records",
            "order_intents",
            "outbox_items",
            "instruction_receipts",
            "alembic_version",
        )
    }
    assert observed_application_grant_problem(grants) is None
    excess = {table: dict(values) for table, values in grants.items()}
    excess["order_intents"]["UPDATE"] = True
    assert observed_application_grant_problem(excess) == "PRIVILEGE_EXCESS"
    tables = frozenset(
        {
            "domain_events",
            "idempotency_records",
            "order_intents",
            "outbox_items",
            "instruction_receipts",
            "alembic_version",
        }
    )
    assert (
        post_migration_problem(
            revision=HEAD,
            tables=tables,
            grants=grants,
            unrelated_before=frozenset({"keep"}),
            unrelated_after=frozenset(),
        )
        == "UNRELATED_ROW_MODIFIED"
    )
    assert (
        service_isolation_problem(
            dedicated_name="postgresql-swingtrade-16",
            dedicated_status="Stopped",
            dedicated_start="Manual",
            protected_name="postgresql-x64-16",
            protected_status="Stopped",
            protected_start="Automatic",
            phase="after",
        )
        == "PROTECTED_SERVICE_MODIFIED"
    )
    assert (
        service_isolation_problem(
            dedicated_name="postgresql-swingtrade-16",
            dedicated_status="Stopped",
            dedicated_start="Manual",
            protected_name="postgresql-x64-16",
            protected_status="Running",
            protected_start="Automatic",
            phase="after",
        )
        is None
    )


def test_forged_permit_environment_spoof_and_dirty_source(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signing_key: RSAPrivateKey,
) -> None:
    connection = FakeConnection(_empty_answers())
    monkeypatch.setattr(
        "migrations_dev.plan.APPROACH_B_EVIDENCE_PATH",
        str(tmp_path / "approach-b-evidence.jsonl"),
    )
    monkeypatch.setattr(
        "migrations_dev.plan.APPROACH_B_TRUST_ANCHOR_MODULUS",
        _modulus(signing_key),
    )
    monkeypatch.setattr(
        "migrations_dev.plan.APPROACH_B_TRUST_ANCHOR_FINGERPRINT",
        trust_anchor_fingerprint(_modulus(signing_key), 65537),
    )
    with pytest.raises(DevSchemaRejected) as caught:
        run_approach_b_migration(connection, permit=object())
    assert caught.value.code == "FORGED_EXECUTION_CONTEXT"
    assert connection.began is False
    os.environ["SWINGTRADE_APPROACH_B_TRUST_ANCHOR_MODULUS"] = "1"
    try:
        assert invoke_one_time_bootstrap() == "POLICY_OVERRIDE_REJECTED"
    finally:
        os.environ.pop("SWINGTRADE_APPROACH_B_TRUST_ANCHOR_MODULUS", None)
    os.environ["SWINGTRADE_DEV_SCHEMA_ONE_TIME_AUTHORIZED"] = "1"
    try:
        assert invoke_one_time_bootstrap() == "POLICY_OVERRIDE_REJECTED"
    finally:
        os.environ.pop("SWINGTRADE_DEV_SCHEMA_ONE_TIME_AUTHORIZED", None)
    monkeypatch.setattr("migrations_dev.env.source_tree_problem", lambda: "SOURCE_DIRTY")
    identity = _git_identity()
    document = _envelope(signing_key, _payload(_modulus(signing_key), identity))
    monkeypatch.setattr("migrations_dev.env.current_windows_identity", lambda: "operator-test")
    monkeypatch.setattr("migrations_dev.plan.current_time", lambda: NOW)
    assert signed_approach_b_problem(document) == "SOURCE_DIRTY"


def test_concurrent_lock_refuses_a_second_engine(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signing_key: RSAPrivateKey,
) -> None:
    identity = _git_identity()
    document = _envelope(signing_key, _payload(_modulus(signing_key), identity))
    calls = _arm_approach_b(monkeypatch, tmp_path, signing_key, document)
    lock = tmp_path / "approach-b-campaign.txt.lock"
    lock.write_text("held\n", encoding="utf-8")
    try:
        assert invoke_one_time_bootstrap() == "CONCURRENT_CAMPAIGN_REJECTED"
        assert calls["engine"] == 0
        assert calls["socket"] == 0
    finally:
        _clear_approach_b_env()


def test_pin_helper_refuses_absent_weak_mismatched_and_alpaca_keys(
    signing_key: RSAPrivateKey,
) -> None:
    from migrations_dev.plan import (
        ALPACA_PUBLIC_FINGERPRINT,
        ALPACA_PUBLIC_MODULUS,
        APPROACH_B_CAMPAIGN_STATE_PATH,
        APPROACH_B_EVIDENCE_PATH,
        approach_b_path_problem,
        approach_b_pin_assignment,
        approach_b_pin_problem,
    )

    modulus = _modulus(signing_key)
    fingerprint = trust_anchor_fingerprint(modulus, 65537)
    assert approach_b_pin_problem(None, None) == "TRUST_ANCHOR_ABSENT"
    assert approach_b_pin_problem(modulus, "ab" * 32) == "FINGERPRINT_MISMATCH"
    assert approach_b_pin_problem(modulus, fingerprint) is None
    assert approach_b_pin_assignment(modulus, fingerprint) == (modulus, fingerprint)
    assert approach_b_pin_assignment(None, None) == "TRUST_ANCHOR_ABSENT"
    assert (
        approach_b_pin_assignment(ALPACA_PUBLIC_MODULUS, ALPACA_PUBLIC_FINGERPRINT)
        == "ALPACA_TRUST_ANCHOR_REJECTED"
    )
    assert fingerprint != ALPACA_PUBLIC_FINGERPRINT
    alpaca_approach_b = trust_anchor_fingerprint(ALPACA_PUBLIC_MODULUS, 65537)
    assert alpaca_approach_b != ALPACA_PUBLIC_FINGERPRINT
    assert (
        approach_b_pin_problem(ALPACA_PUBLIC_MODULUS, ALPACA_PUBLIC_FINGERPRINT)
        == "ALPACA_TRUST_ANCHOR_REJECTED"
    )
    assert (
        approach_b_pin_problem(ALPACA_PUBLIC_MODULUS, alpaca_approach_b)
        == "ALPACA_TRUST_ANCHOR_REJECTED"
    )
    small = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    small_modulus = small.public_key().public_numbers().n
    assert type(small_modulus) is int
    assert approach_b_pin_problem(small_modulus, "cd" * 32) == "TRUST_ANCHOR_ABSENT"
    assert approach_b_path_problem("", source_root=ROOT) == "CAMPAIGN_STATE_ABSENT"
    assert (
        approach_b_path_problem(str(ROOT / "alembic.dev.ini"), source_root=ROOT)
        == "CAMPAIGN_STATE_INSIDE_SOURCE"
    )
    assert approach_b_path_problem(APPROACH_B_CAMPAIGN_STATE_PATH, source_root=ROOT) is None
    assert approach_b_path_problem(APPROACH_B_EVIDENCE_PATH, source_root=ROOT) is None


def test_campaign_initialization_refuses_existing_or_ambiguous_state(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from migrations_dev.env import initialize_approach_b_deployment, invoke_one_time_bootstrap
    from migrations_dev.plan import approach_b_initialize_problem

    campaign = tmp_path / "campaign-state.txt"
    evidence = tmp_path / "evidence.jsonl"
    monkeypatch.setattr("migrations_dev.plan.APPROACH_B_CAMPAIGN_STATE_PATH", str(campaign))
    monkeypatch.setattr("migrations_dev.plan.APPROACH_B_EVIDENCE_PATH", str(evidence))
    assert (
        approach_b_initialize_problem(
            campaign_exists=True,
            journal_text="",
            lock_exists=False,
            evidence_exists=False,
        )
        == "CAMPAIGN_STATE_REJECTED"
    )
    assert initialize_approach_b_deployment() is None
    assert "status=NOT_STARTED" in campaign.read_text(encoding="utf-8")
    assert evidence.read_text(encoding="utf-8") == ""
    assert initialize_approach_b_deployment() == "CAMPAIGN_STATE_REJECTED"
    campaign.write_text("campaign_id=LANE4ONEBOOT\nstatus=STARTED\n", encoding="utf-8")
    assert initialize_approach_b_deployment() == "CAMPAIGN_STATE_REJECTED"
    assert invoke_one_time_bootstrap() == "AUTHORIZATION_MISSING"
