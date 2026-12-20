"""PostgreSQL campaign-ceiling tests for the PAPER writer.

A skip is NOT_RUN. Disposable runs use port 55433. Attended runs use the
existing application-role helpers and refuse to start unless the atomic
writer campaign is active.
"""

from __future__ import annotations

import ast
import os
import socket
import threading
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, Connection, Engine, make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool

from migrations_dev.attended_app import (
    application_password,
    atomic_writer_gate,
    clear_application_password,
    real_acceptance_required,
)
from migrations_dev.plan import (
    APPLICATION_ROLE,
    REQUIRED_DATABASE,
    REQUIRED_HOST,
    required_runtime_port,
)
from swingtrade.execution_ledger import LedgerConflict
from swingtrade.execution_ledger_paper import (
    AUTHORIZES_SUBMISSION,
    PaperAdmission,
    PaperIntent,
    record_paper_intent,
    record_paper_outcome,
)
from tests.unit.test_execution_ledger_paper import ACCOUNT, BINDING, paper

GRANT = "SWINGTRADE_ATOMIC_WRITER_DISPOSABLE_GRANT"
URL_ENV = "SWINGTRADE_ATOMIC_WRITER_DISPOSABLE_URL"
NOT_RUN = (
    "Disposable PostgreSQL campaign-writer tests are NOT_RUN until "
    "SWINGTRADE_ATOMIC_WRITER_DISPOSABLE_GRANT=1 and "
    "SWINGTRADE_ATOMIC_WRITER_DISPOSABLE_URL are set"
)
DISPOSABLE_PORT = 55433
RUN = "r" + uuid.uuid4().hex[:10]


def _token(prefix: str, serial: int | str) -> str:
    return f"{prefix}_{RUN}_{serial}"


def _campaign(name: str) -> str:
    return _token("campaign", name)


def _day(name: str) -> str:
    return _token("risk", name)


def _disposable_authorized() -> bool:
    return os.getenv(GRANT) == "1" and bool(os.getenv(URL_ENV))


def _attended_authorized() -> bool:
    return real_acceptance_required() and atomic_writer_gate() == "CAMPAIGN_ACTIVE"


def _authorized() -> bool:
    return _disposable_authorized() or _attended_authorized()


pytestmark = pytest.mark.skipif(not _authorized(), reason=NOT_RUN)


def _intent(serial: int, **overrides: object) -> PaperIntent:
    values: dict[str, object] = {
        "intent_id": _token("intent", f"{serial:03d}"),
        "decision_id": _token("decision", f"{serial:03d}"),
        "client_order_id": _token("client", f"{serial:03d}"),
        "correlation_id": _token("corr", f"{serial:03d}"),
        "campaign_id": _campaign("main"),
        "session_id": _token("session", "001"),
        "daily_risk_id": _token("risk", "000001"),
        "account_namespace": _token("account", "0001"),
        "account_binding": ACCOUNT,
        "campaign_binding": BINDING,
    }
    values.update(overrides)
    return paper(**values)


def _engine() -> Engine:
    if _attended_authorized():
        password = application_password()
        if password == "":
            raise RuntimeError("CREDENTIAL_MISSING")
        url = URL.create(
            "postgresql+psycopg",
            username=APPLICATION_ROLE,
            password=password,
            host=REQUIRED_HOST,
            port=required_runtime_port(),
            database=REQUIRED_DATABASE,
        )
        return create_engine(url, poolclass=NullPool, hide_parameters=True)
    parsed = make_url(os.environ[URL_ENV])
    if parsed.host != "127.0.0.1" or parsed.port != DISPOSABLE_PORT:
        raise RuntimeError("DISPOSABLE_TARGET_REFUSED")
    if parsed.database in {"swingtrade_receipt_dev", "swingtrade_receipt_test"}:
        raise RuntimeError("OPERATIONAL_DATABASE_REFUSED")
    return create_engine(parsed, poolclass=NullPool)


@pytest.fixture
def engine() -> Iterator[Engine]:
    created = _engine()
    try:
        yield created
    finally:
        created.dispose()
        clear_application_password()


def _admit(connection: Connection, serial: int, **overrides: object) -> PaperAdmission:
    return record_paper_intent(
        connection,
        _intent(serial, **overrides),
        event_id=_token("event", f"{serial:03d}"),
        admission_ceiling=3,
        campaign_ceiling=8,
    )


def _count(engine: Engine, campaign_id: str | None = None) -> int:
    campaign_id = campaign_id or _campaign("main")
    with engine.connect() as connection:
        connection.begin()
        value = connection.execute(
            text(
                "SELECT count(*) FROM order_intents "
                "WHERE canonical_intent ->> 'campaign_id' = :campaign_id "
                "AND canonical_intent ->> 'mode' = 'PAPER'"
            ),
            {"campaign_id": campaign_id},
        ).scalar_one()
        connection.rollback()
    return int(value)


def test_target_identity_matches_the_authorized_cluster(engine: Engine) -> None:
    with engine.connect() as connection:
        connection.begin()
        port = connection.execute(text("SHOW port")).scalar_one()
        database = connection.execute(text("SELECT current_database()")).scalar_one()
        user = connection.execute(text("SELECT current_user")).scalar_one()
        connection.rollback()
    if _attended_authorized():
        assert str(port) == str(required_runtime_port())
        assert database == REQUIRED_DATABASE
        assert user == APPLICATION_ROLE
        return
    assert str(port) == str(DISPOSABLE_PORT)
    assert database not in {"swingtrade_receipt_dev", "swingtrade_receipt_test"}


def test_eight_admissions_commit_and_ninth_is_refused(engine: Engine) -> None:
    serial = 1
    for day, count in (
        (_day("day0001"), 3),
        (_day("day0002"), 3),
        (_day("day0003"), 2),
    ):
        for _ in range(count):
            with engine.connect() as connection:
                connection.begin()
                admitted = _admit(connection, serial, daily_risk_id=day)
                connection.commit()
            assert admitted.inserted is True
            assert admitted.authorizes_submission is False
            serial += 1
    with engine.connect() as connection:
        connection.begin()
        with pytest.raises(LedgerConflict):
            _admit(connection, serial, daily_risk_id=_day("day0003"))
        connection.rollback()
        connection.begin()
        replay = record_paper_intent(
            connection,
            _intent(1, daily_risk_id=_day("day0001")),
            event_id=_token("event", "001"),
            admission_ceiling=3,
            campaign_ceiling=8,
        )
        connection.commit()
    assert replay.inserted is False
    assert _count(engine) == 8


def test_same_day_session_change_cannot_bypass_on_postgres(engine: Engine) -> None:
    campaign = _campaign("sess")
    for serial in range(101, 104):
        with engine.connect() as connection:
            connection.begin()
            _admit(connection, serial, campaign_id=campaign)
            connection.commit()
    with engine.connect() as connection:
        connection.begin()
        with pytest.raises(LedgerConflict):
            _admit(
                connection,
                104,
                campaign_id=campaign,
                session_id=_token("session", "099"),
            )
        connection.rollback()
    assert _count(engine, campaign) == 3


def test_rollback_does_not_consume_capacity(engine: Engine) -> None:
    campaign = _campaign("roll")
    with engine.connect() as connection:
        connection.begin()
        _admit(connection, 201, campaign_id=campaign)
        connection.rollback()
    assert _count(engine, campaign) == 0
    with engine.connect() as connection:
        connection.begin()
        admitted = _admit(connection, 201, campaign_id=campaign)
        connection.commit()
    assert admitted.inserted is True
    assert _count(engine, campaign) == 1


def test_unknown_and_rejected_keep_capacity_on_postgres(engine: Engine) -> None:
    campaign = _campaign("outc")
    with engine.connect() as connection:
        connection.begin()
        first = _admit(connection, 301, campaign_id=campaign)
        record_paper_outcome(
            connection, first.intent_id, "UNKNOWN", event_id=_token("event", "out301")
        )
        connection.commit()
    with engine.connect() as connection:
        connection.begin()
        second = _admit(connection, 302, campaign_id=campaign)
        record_paper_outcome(
            connection, second.intent_id, "REJECTED", event_id=_token("event", "out302")
        )
        connection.commit()
    with engine.connect() as connection:
        connection.begin()
        _admit(connection, 303, campaign_id=campaign)
        connection.commit()
    with engine.connect() as connection:
        connection.begin()
        with pytest.raises(LedgerConflict):
            _admit(connection, 304, campaign_id=campaign)
        connection.rollback()
    assert _count(engine, campaign) == 3


def test_account_isolation_on_postgres(engine: Engine) -> None:
    campaign = _campaign("acct")
    for serial in range(401, 409):
        day = _day("day0001")
        if serial >= 404:
            day = _day("day0002")
        if serial >= 407:
            day = _day("day0003")
        with engine.connect() as connection:
            connection.begin()
            _admit(connection, serial, campaign_id=campaign, daily_risk_id=day)
            connection.commit()
    with engine.connect() as connection:
        connection.begin()
        other = _admit(
            connection,
            409,
            campaign_id=campaign,
            account_namespace=_token("account", "0002"),
            daily_risk_id=_day("day0001"),
        )
        connection.commit()
    assert other.inserted is True
    with engine.connect() as connection:
        connection.begin()
        with pytest.raises(LedgerConflict):
            _admit(
                connection,
                410,
                campaign_id=campaign,
                daily_risk_id=_day("day0003"),
            )
        connection.rollback()


def _race(engine: Engine, serial: int, campaign: str, barrier: threading.Barrier) -> str:
    with engine.connect() as connection:
        connection.begin()
        barrier.wait(timeout=10)
        try:
            admitted = _admit(
                connection,
                serial,
                campaign_id=campaign,
                daily_risk_id=_day("day0003"),
            )
            connection.commit()
        except LedgerConflict:
            connection.rollback()
            return "refused"
        except Exception:
            connection.rollback()
            raise
    return "inserted" if admitted.inserted else "replay"


def test_concurrent_final_slot_has_one_winner(engine: Engine) -> None:
    campaign = _campaign("race")
    serial = 501
    for day, count in (
        (_day("day0001"), 3),
        (_day("day0002"), 3),
        (_day("day0003"), 1),
    ):
        for _ in range(count):
            with engine.connect() as connection:
                connection.begin()
                _admit(connection, serial, campaign_id=campaign, daily_risk_id=day)
                connection.commit()
            serial += 1
    assert _count(engine, campaign) == 7
    barrier = threading.Barrier(2)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                lambda item: _race(engine, item, campaign, barrier),
                (601, 602),
            )
        )
    assert results.count("inserted") == 1
    assert results.count("refused") == 1
    assert _count(engine, campaign) == 8


def test_multiple_contenders_cannot_exceed_campaign_limit(engine: Engine) -> None:
    campaign = _campaign("many")
    serial = 901
    for day, count in (
        (_day("day0001"), 3),
        (_day("day0002"), 3),
        (_day("day0003"), 1),
    ):
        for _ in range(count):
            with engine.connect() as connection:
                connection.begin()
                _admit(connection, serial, campaign_id=campaign, daily_risk_id=day)
                connection.commit()
            serial += 1
    barrier = threading.Barrier(4)
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(
            pool.map(
                lambda item: _race(engine, item, campaign, barrier),
                (911, 912, 913, 914),
            )
        )
    assert results.count("inserted") == 1
    assert results.count("refused") == 3
    assert _count(engine, campaign) == 8


def test_unrelated_campaign_lock_does_not_block_admission(engine: Engine) -> None:
    barrier = threading.Barrier(2)

    def admit_campaign(serial: int, campaign: str) -> str:
        with engine.connect() as connection:
            connection.begin()
            barrier.wait(timeout=10)
            admitted = _admit(connection, serial, campaign_id=campaign)
            connection.commit()
        return "inserted" if admitted.inserted else "replay"

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(admit_campaign, 921, _campaign("lcka"))
        second = pool.submit(admit_campaign, 922, _campaign("lckb"))
        assert first.result(timeout=10) == "inserted"
        assert second.result(timeout=10) == "inserted"


def test_concurrent_exact_replay_stays_idempotent(engine: Engine) -> None:
    campaign = _campaign("repl")
    with engine.connect() as connection:
        connection.begin()
        first = _admit(connection, 701, campaign_id=campaign)
        connection.commit()
    barrier = threading.Barrier(2)

    def replay() -> bool:
        with engine.connect() as connection:
            connection.begin()
            barrier.wait(timeout=10)
            admitted = record_paper_intent(
                connection,
                _intent(701, campaign_id=campaign),
                event_id=_token("event", "701"),
                admission_ceiling=3,
                campaign_ceiling=8,
            )
            connection.commit()
            return bool(admitted.inserted)

    with ThreadPoolExecutor(max_workers=2) as pool:
        inserted = list(pool.map(lambda _: replay(), range(2)))
    assert inserted == [False, False]
    assert first.inserted is True
    assert _count(engine, campaign) == 1


def test_application_role_cannot_delete_or_create(engine: Engine) -> None:
    with engine.connect() as connection:
        connection.begin()
        user = connection.execute(text("SELECT current_user")).scalar_one()
        connection.rollback()
    if user != "swingtrade_app":
        pytest.skip("APPLICATION_ROLE_NOT_IN_USE")
    with engine.connect() as connection:
        connection.begin()
        with pytest.raises(SQLAlchemyError):
            connection.execute(text("DELETE FROM order_intents"))
        connection.rollback()
        connection.begin()
        with pytest.raises(SQLAlchemyError):
            connection.execute(text("TRUNCATE order_intents"))
        connection.rollback()
        connection.begin()
        with pytest.raises(SQLAlchemyError):
            connection.execute(text("UPDATE order_intents SET intent_id = intent_id"))
        connection.rollback()
        connection.begin()
        with pytest.raises(SQLAlchemyError):
            connection.execute(text("CREATE TABLE campaign_probe (id integer)"))
        connection.rollback()


def test_unrelated_row_survives_campaign_admission(engine: Engine) -> None:
    marker = _token("intent", "keep")
    with engine.connect() as connection:
        connection.begin()
        connection.execute(
            text(
                "INSERT INTO order_intents "
                "(idempotency_key, intent_id, input_digest, canonical_intent, "
                "canonical_observation) VALUES "
                "(:key, :intent_id, :digest, CAST(:intent AS json), CAST(:obs AS json)) "
                "ON CONFLICT (intent_id) DO NOTHING"
            ),
            {
                "key": _token("keep", "row"),
                "intent_id": marker,
                "digest": "ab" * 32,
                "intent": '{"mode":"DRY_RUN"}',
                "obs": '{"mode":"DRY_RUN"}',
            },
        )
        connection.commit()
    with engine.connect() as connection:
        connection.begin()
        _admit(connection, 801, campaign_id=_campaign("keep"))
        connection.commit()
    with engine.connect() as connection:
        connection.begin()
        found = connection.execute(
            text("SELECT intent_id FROM order_intents WHERE intent_id = :intent_id"),
            {"intent_id": marker},
        ).scalar_one()
        connection.rollback()
    assert found == marker


def test_fourth_same_day_admission_is_refused(engine: Engine) -> None:
    campaign = _campaign("day1")
    for serial in range(1001, 1004):
        with engine.connect() as connection:
            connection.begin()
            admitted = _admit(connection, serial, campaign_id=campaign)
            connection.commit()
        assert admitted.inserted is True
    with engine.connect() as connection:
        connection.begin()
        with pytest.raises(LedgerConflict):
            _admit(connection, 1004, campaign_id=campaign)
        connection.rollback()
    assert _count(engine, campaign) == 3


def test_restart_cannot_reset_campaign_capacity(engine: Engine) -> None:
    campaign = _campaign("rst")
    serial = 1101
    for day, count in (
        (_day("day0001"), 3),
        (_day("day0002"), 3),
        (_day("day0003"), 2),
    ):
        for _ in range(count):
            with engine.connect() as connection:
                connection.begin()
                _admit(connection, serial, campaign_id=campaign, daily_risk_id=day)
                connection.commit()
            serial += 1
    restarted = _engine()
    try:
        with restarted.connect() as connection:
            connection.begin()
            with pytest.raises(LedgerConflict):
                _admit(
                    connection,
                    serial,
                    campaign_id=campaign,
                    daily_risk_id=_day("day0003"),
                )
            connection.rollback()
        assert _count(restarted, campaign) == 8
    finally:
        restarted.dispose()


def test_separate_campaign_identities_remain_isolated(engine: Engine) -> None:
    first = _campaign("isoa")
    second = _campaign("isob")
    serial = 1201
    for day, count in (
        (_day("day0001"), 3),
        (_day("day0002"), 3),
        (_day("day0003"), 2),
    ):
        for _ in range(count):
            with engine.connect() as connection:
                connection.begin()
                _admit(connection, serial, campaign_id=first, daily_risk_id=day)
                connection.commit()
            serial += 1
    with engine.connect() as connection:
        connection.begin()
        other = _admit(connection, 1301, campaign_id=second)
        connection.commit()
    assert other.inserted is True
    with engine.connect() as connection:
        connection.begin()
        with pytest.raises(LedgerConflict):
            _admit(connection, 1302, campaign_id=first, daily_risk_id=_day("day0003"))
        connection.rollback()
    assert _count(engine, first) == 8
    assert _count(engine, second) == 1


def test_uncertain_commit_requires_fresh_connection_reconciliation(engine: Engine) -> None:
    campaign = _campaign("unc")
    with engine.connect() as connection:
        connection.begin()
        admitted = _admit(connection, 1401, campaign_id=campaign)
        connection.commit()
    restarted = _engine()
    try:
        with restarted.connect() as connection:
            connection.begin()
            found = connection.execute(
                text("SELECT intent_id FROM order_intents WHERE intent_id = :intent_id"),
                {"intent_id": admitted.intent_id},
            ).scalar_one()
            replay = record_paper_intent(
                connection,
                _intent(1401, campaign_id=campaign),
                event_id=_token("event", "1401"),
                admission_ceiling=3,
                campaign_ceiling=8,
            )
            connection.rollback()
        assert found == admitted.intent_id
        assert replay.inserted is False
        assert _count(restarted, campaign) == 1
    finally:
        restarted.dispose()


def test_writer_has_no_broker_paper_or_live_route() -> None:
    source = (
        Path(__file__).resolve().parents[2]
        / "src"
        / "swingtrade"
        / "execution_ledger_paper.py"
    )
    tree = ast.parse(source.read_text(encoding="utf-8"))
    called = {
        node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    assert "urlopen" not in called
    assert "create_engine" not in called
    assert AUTHORIZES_SUBMISSION is False
    original = socket.socket.connect
    calls = {"count": 0}

    def blocked(self: socket.socket, *_args: object, **_kwargs: object) -> None:
        calls["count"] += 1
        raise AssertionError("socket")

    socket.socket.connect = blocked  # type: ignore[method-assign, assignment]
    try:
        assert AUTHORIZES_SUBMISSION is False
    finally:
        socket.socket.connect = original  # type: ignore[method-assign]
    assert calls["count"] == 0
    text_source = source.read_text(encoding="utf-8")
    assert "LIVE" in text_source
    assert "paper-api.alpaca.markets" not in text_source
    assert "api.alpaca.markets" not in text_source
