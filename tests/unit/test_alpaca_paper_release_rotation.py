"""Successive operational-release publication. Isolated transport only."""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from swingtrade.alpaca_paper_dispatch import SyntheticPaperTransport
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import (
    ObservationSet,
    SessionFacts,
    approved_test_order,
    economic_identity,
    invoke_operational_lifecycle,
)
from swingtrade.alpaca_paper_operational_release import (
    ReleaseError,
    archived_release_path,
    load_published_release,
    write_signed_release,
)
from swingtrade.alpaca_paper_release_consume import MemoryReleaseStore, release_record_key
from tests.unit.test_alpaca_paper_lifecycle import Connections, MemoryLedger

_PASSPHRASE = "synthetic-passphrase"


def _now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def _key() -> tuple[rsa.RSAPrivateKey, bytes]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.BestAvailableEncryption(_PASSPHRASE.encode()),
    )
    return key, pem


def _fields(
    *,
    instruction_id: str,
    started: datetime,
    expires: datetime,
    digest: str,
    commit: str = "a" * 40,
    tree: str = "b" * 40,
) -> dict[str, object]:
    return {
        "decision": "OPERATOR_LANE2_PAPER_ORDER_RELEASE_AUTHORIZED",
        "commit": commit,
        "tree": tree,
        "writer_blob": "b84e99908dd4cc3261fe6b5a4cbe49830a5b4c48",
        "final_writer_evidence": "EVIDENCE_BOUND",
        "release_consume_evidence": "EVIDENCE_BOUND",
        "runtime_app_role_evidence": "EVIDENCE_BOUND",
        "database": "swingtrade_receipt_dev",
        "role": "swingtrade_app",
        "system_identifier": "7707684291752896980",
        "revision": "0004_instruction_receipts",
        "account_id": "acct",
        "campaign_id": "camp",
        "instruction_id": instruction_id,
        "economic_digest": digest,
        "quantity": "1",
        "limit_price": "10",
        "order_type": "LIMIT",
        "time_in_force": "DAY",
        "symbol": "AAPL",
        "side": "BUY",
        "session_started_at": started.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "expires_at": expires.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "revocation_generation": 1,
        "authorized_operation": "POST https://paper-api.alpaca.markets/v2/orders",
        "track": "DIRECT_AAPL",
    }


def _bind_release_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, modulus: int
) -> None:
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_operational_release.PRODUCTION_PUBLIC_MODULUS",
        modulus,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_operational_release.release_directory",
        lambda: tmp_path,
    )


def test_expired_release_is_archived_and_bytes_are_preserved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key, pem = _key()
    started = _now() - timedelta(hours=3)
    first = _fields(
        instruction_id="direct_aapl_hist_01",
        started=started,
        expires=started + timedelta(hours=2),
        digest="c" * 64,
    )
    _bind_release_dir(monkeypatch, tmp_path, key.public_key().public_numbers().n)
    first_id = write_signed_release(pem, _PASSPHRASE, first, tmp_path)
    original = (tmp_path / "operational-release.bundle").read_bytes()
    second = _fields(
        instruction_id="direct_aapl_next_01",
        started=_now() - timedelta(minutes=5),
        expires=_now() + timedelta(hours=1),
        digest="d" * 64,
    )
    second_id = write_signed_release(pem, _PASSPHRASE, second, tmp_path)
    archived = archived_release_path(first_id, tmp_path)
    assert archived.is_file()
    assert archived.read_bytes() == original
    loaded, bound = load_published_release()
    assert bound == second_id
    assert loaded["instruction_id"] == "direct_aapl_next_01"
    assert first_id != second_id


def test_unconsumed_unexpired_release_stays_protected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key, pem = _key()
    started = _now() - timedelta(minutes=5)
    first = _fields(
        instruction_id="direct_aapl_live_01",
        started=started,
        expires=started + timedelta(hours=2),
        digest="c" * 64,
    )
    _bind_release_dir(monkeypatch, tmp_path, key.public_key().public_numbers().n)
    write_signed_release(pem, _PASSPHRASE, first, tmp_path)
    original = (tmp_path / "operational-release.bundle").read_bytes()
    second = _fields(
        instruction_id="direct_aapl_live_02",
        started=started,
        expires=started + timedelta(hours=2),
        digest="d" * 64,
    )
    with pytest.raises(ReleaseError) as caught:
        write_signed_release(pem, _PASSPHRASE, second, tmp_path)
    assert caught.value.reason == "BUNDLE_EXISTS"
    assert (tmp_path / "operational-release.bundle").read_bytes() == original
    assert not (tmp_path / "archive").exists()


def test_consumed_unexpired_release_is_archived(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key, pem = _key()
    started = _now() - timedelta(minutes=5)
    first = _fields(
        instruction_id="direct_aapl_consumed_01",
        started=started,
        expires=started + timedelta(hours=2),
        digest="c" * 64,
    )
    _bind_release_dir(monkeypatch, tmp_path, key.public_key().public_numbers().n)
    first_id = write_signed_release(pem, _PASSPHRASE, first, tmp_path)
    original = (tmp_path / "operational-release.bundle").read_bytes()
    second = _fields(
        instruction_id="direct_aapl_consumed_02",
        started=started,
        expires=started + timedelta(hours=2),
        digest="d" * 64,
    )
    second_id = write_signed_release(
        pem,
        _PASSPHRASE,
        second,
        tmp_path,
        consume_lookup=lambda release_id: release_id == first_id,
    )
    archived = archived_release_path(first_id, tmp_path)
    assert archived.read_bytes() == original
    loaded, bound = load_published_release()
    assert bound == second_id
    assert loaded["instruction_id"] == "direct_aapl_consumed_02"


def test_instruction_and_release_reuse_are_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key, pem = _key()
    started = _now() - timedelta(hours=3)
    first = _fields(
        instruction_id="direct_aapl_reuse_01",
        started=started,
        expires=started + timedelta(hours=2),
        digest="c" * 64,
    )
    _bind_release_dir(monkeypatch, tmp_path, key.public_key().public_numbers().n)
    write_signed_release(pem, _PASSPHRASE, first, tmp_path)
    with pytest.raises(ReleaseError) as reused:
        write_signed_release(pem, _PASSPHRASE, first, tmp_path)
    assert reused.value.reason == "RELEASE_REUSE"
    successor = _fields(
        instruction_id="direct_aapl_reuse_02",
        started=_now() - timedelta(minutes=5),
        expires=_now() + timedelta(hours=1),
        digest="d" * 64,
    )
    write_signed_release(pem, _PASSPHRASE, successor, tmp_path)
    replay = _fields(
        instruction_id="direct_aapl_reuse_01",
        started=_now() - timedelta(minutes=5),
        expires=_now() + timedelta(hours=1),
        digest="e" * 64,
    )
    with pytest.raises(ReleaseError) as instruction:
        write_signed_release(
            pem,
            _PASSPHRASE,
            replay,
            tmp_path,
            consume_lookup=lambda _release_id: True,
        )
    assert instruction.value.reason == "RELEASE_INSTRUCTION_REUSE"


def test_concurrent_publication_keeps_one_unconsumed_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key, pem = _key()
    started = _now() - timedelta(minutes=5)
    _bind_release_dir(monkeypatch, tmp_path, key.public_key().public_numbers().n)
    results: list[str] = []

    def publish(instruction_id: str, digest: str) -> None:
        fields = _fields(
            instruction_id=instruction_id,
            started=started,
            expires=started + timedelta(hours=2),
            digest=digest,
        )
        try:
            results.append(write_signed_release(pem, _PASSPHRASE, fields, tmp_path))
        except ReleaseError as error:
            results.append(error.reason)
        except Exception as error:
            results.append(type(error).__name__ + ":" + str(error))

    workers = [
        threading.Thread(target=publish, args=("direct_aapl_conc_01", "c" * 64)),
        threading.Thread(target=publish, args=("direct_aapl_conc_02", "d" * 64)),
    ]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()
    successes = [item for item in results if len(item) == 64]
    refusals = [item for item in results if item == "BUNDLE_EXISTS"]
    assert len(successes) == 1
    assert refusals == ["BUNDLE_EXISTS"]
    loaded, bound = load_published_release()
    assert bound == successes[0]
    assert loaded["instruction_id"] in {"direct_aapl_conc_01", "direct_aapl_conc_02"}


def test_restart_recovers_complete_incoming_publication(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key, pem = _key()
    started = _now() - timedelta(minutes=5)
    fields = _fields(
        instruction_id="direct_aapl_restart_01",
        started=started,
        expires=started + timedelta(hours=2),
        digest="c" * 64,
    )
    _bind_release_dir(monkeypatch, tmp_path, key.public_key().public_numbers().n)
    release_id = write_signed_release(pem, _PASSPHRASE, fields, tmp_path)
    published = tmp_path / "operational-release.bundle"
    incoming = tmp_path / "operational-release.incoming"
    incoming.write_bytes(published.read_bytes())
    published.unlink()
    loaded, bound = load_published_release()
    assert bound == release_id
    assert loaded["instruction_id"] == "direct_aapl_restart_01"
    assert published.is_file()
    assert not incoming.exists()


def test_incomplete_incoming_publication_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key, _pem = _key()
    _bind_release_dir(monkeypatch, tmp_path, key.public_key().public_numbers().n)
    (tmp_path / "operational-release.incoming").write_bytes(b"partial")
    with pytest.raises(GrantError) as caught:
        load_published_release()
    assert caught.value.reason == "OPERATIONAL_RELEASE_UNVERIFIED"
    assert not (tmp_path / "operational-release.bundle").exists()


def _bind_production_graph(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    modulus: int,
    identity: dict[str, str],
) -> None:
    class _Grant:
        account_id = "acct"
        grant_id = "camp"
        generation = 1

    _bind_release_dir(monkeypatch, tmp_path, modulus)
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_operational_release.checkout_identity",
        lambda: identity,
    )
    for target in (
        "swingtrade.alpaca_paper_operational_release.classify_final_writer_evidence",
        "swingtrade.alpaca_paper_evidence.classify_final_writer_evidence",
    ):
        monkeypatch.setattr(target, lambda: "EVIDENCE_BOUND")
    for target in (
        "swingtrade.alpaca_paper_operational_release.classify_release_consume_evidence",
        "swingtrade.alpaca_paper_evidence.classify_release_consume_evidence",
    ):
        monkeypatch.setattr(target, lambda: "EVIDENCE_BOUND")
    for target in (
        "swingtrade.alpaca_paper_operational_release.classify_runtime_evidence",
        "swingtrade.alpaca_paper_evidence.classify_runtime_evidence",
    ):
        monkeypatch.setattr(target, lambda: "EVIDENCE_BOUND")
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_operational_release.require_accepted_writer",
        lambda: None,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.require_accepted_writer",
        lambda: None,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_operational_release.authorize_campaign",
        lambda: _Grant(),
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_lifecycle.authorize_campaign",
        lambda: _Grant(),
    )


def test_two_successive_instructions_use_the_production_call_graph(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key, pem = _key()
    now = _now()
    started = now - timedelta(minutes=10)
    identity = {"commit": "a" * 40, "tree": "b" * 40, "status": "VERIFIED"}
    _bind_production_graph(
        monkeypatch,
        tmp_path,
        modulus=key.public_key().public_numbers().n,
        identity=identity,
    )
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)
    calls: list[str] = []

    def responder(request: dict[str, str]) -> dict[str, object]:
        calls.append(request["client_order_id"])
        return {
            "status": "accepted",
            "client_order_id": request["client_order_id"],
            "symbol": "AAPL",
            "id": "paper-successive-" + str(len(calls)),
            "filled_qty": "0",
        }

    synthetic = SyntheticPaperTransport(responder)

    def transport(method: str, url: str, payload: bytes) -> dict[str, object]:
        observed = synthetic(method, url, payload)
        return dict(observed)

    session = SessionFacts(
        attested=True,
        windows_identity_ok=True,
        signed_campaign_ok=True,
        started_at=started,
        runtime_role_certified=True,
    )

    def run_one(instruction_id: str, day_count: int, campaign_count: int) -> str:
        order = approved_test_order(
            limit_price=Decimal("10"),
            campaign_id="camp",
            account_id="acct",
            session_id=started.strftime("%Y-%m-%dT%H:%M:%SZ"),
            instruction_id=instruction_id,
        )
        fields = _fields(
            instruction_id=instruction_id,
            started=started,
            expires=started + timedelta(hours=2),
            digest=economic_identity(order),
        )
        release_id = write_signed_release(
            pem,
            _PASSPHRASE,
            fields,
            tmp_path,
            consume_lookup=lambda bound: release_record_key(bound) in store.rows,
        )
        loaded, published = load_published_release()
        assert published == release_id
        assert loaded["instruction_id"] == instruction_id
        observed = ObservationSet(
            account_id="acct",
            clock_open=True,
            asset_tradable=True,
            position=Decimal("0"),
            open_orders=0,
            day_count=day_count,
            campaign_count=campaign_count,
            observed_at=now,
        )
        result = invoke_operational_lifecycle(
            order,
            session,
            observed,
            ledger,
            now=now,
            open_writer=links.open,
            open_reader=links.open,
            commit=links.commit,
            close=links.close,
            provider_transport=transport,
            release_id=release_id,
            release_store=store,
        )
        assert result.reason == "ACKNOWLEDGED"
        assert result.submit_calls == 1
        replay = invoke_operational_lifecycle(
            order,
            session,
            observed,
            ledger,
            now=now,
            open_writer=links.open,
            open_reader=links.open,
            commit=links.commit,
            close=links.close,
            provider_transport=transport,
            release_id=release_id,
            release_store=store,
        )
        assert replay.submit_calls == 0
        return release_id

    first_id = run_one("direct_aapl_synth_01", 0, 0)
    first_bytes = archived_release_path(first_id, tmp_path)
    second_id = run_one("direct_aapl_synth_02", 1, 1)
    assert first_id != second_id
    assert first_bytes.is_file()
    assert load_published_release()[1] == second_id
    assert len(calls) == 2
    assert calls[0] != calls[1]
    third = approved_test_order(
        limit_price=Decimal("10"),
        campaign_id="camp",
        account_id="acct",
        session_id=started.strftime("%Y-%m-%dT%H:%M:%SZ"),
        instruction_id="direct_aapl_synth_03",
    )
    with pytest.raises(GrantError) as exhausted:
        invoke_operational_lifecycle(
            third,
            session,
            ObservationSet(
                account_id="acct",
                clock_open=True,
                asset_tradable=True,
                position=Decimal("0"),
                open_orders=0,
                day_count=3,
                campaign_count=2,
                observed_at=now,
            ),
            ledger,
            now=now,
            open_writer=links.open,
            open_reader=links.open,
            commit=links.commit,
            close=links.close,
            provider_transport=transport,
            release_id=second_id,
            release_store=store,
        )
    assert exhausted.value.reason == "RISK_LIMIT_EXHAUSTED"
    assert len(calls) == 2


def test_uncertain_submission_is_not_retried_on_the_production_graph(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key, pem = _key()
    now = _now()
    started = now - timedelta(minutes=10)
    identity = {"commit": "a" * 40, "tree": "b" * 40, "status": "VERIFIED"}
    _bind_production_graph(
        monkeypatch,
        tmp_path,
        modulus=key.public_key().public_numbers().n,
        identity=identity,
    )
    order = approved_test_order(
        limit_price=Decimal("10"),
        campaign_id="camp",
        account_id="acct",
        session_id=started.strftime("%Y-%m-%dT%H:%M:%SZ"),
        instruction_id="direct_aapl_synth_unknown",
    )
    fields = _fields(
        instruction_id=order.instruction_id,
        started=started,
        expires=started + timedelta(hours=2),
        digest=economic_identity(order),
    )
    release_id = write_signed_release(pem, _PASSPHRASE, fields, tmp_path)
    ledger = MemoryLedger()
    store = MemoryReleaseStore()
    links = Connections(ledger)
    synthetic = SyntheticPaperTransport(lambda _request: {}, fault="timeout")

    def transport(method: str, url: str, payload: bytes) -> dict[str, object]:
        observed = synthetic(method, url, payload)
        return dict(observed)

    session = SessionFacts(
        attested=True,
        windows_identity_ok=True,
        signed_campaign_ok=True,
        started_at=started,
        runtime_role_certified=True,
    )
    observed = ObservationSet(
        account_id="acct",
        clock_open=True,
        asset_tradable=True,
        position=Decimal("0"),
        open_orders=0,
        day_count=0,
        campaign_count=0,
        observed_at=now,
    )
    first = invoke_operational_lifecycle(
        order,
        session,
        observed,
        ledger,
        now=now,
        open_writer=links.open,
        open_reader=links.open,
        commit=links.commit,
        close=links.close,
        provider_transport=transport,
        release_id=release_id,
        release_store=store,
    )
    assert first.reason == "BROKER_OUTCOME_UNKNOWN"
    assert first.submit_calls == 1
    replay = invoke_operational_lifecycle(
        order,
        session,
        observed,
        ledger,
        now=now,
        open_writer=links.open,
        open_reader=links.open,
        commit=links.commit,
        close=links.close,
        provider_transport=transport,
        release_id=release_id,
        release_store=store,
    )
    assert replay.submit_calls == 0
    assert len(synthetic.calls) == 1
