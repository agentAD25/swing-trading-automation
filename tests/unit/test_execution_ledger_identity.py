"""Offline client-order identity. A subprocess rerun is not a database test."""

from __future__ import annotations

import ast
import hashlib
import os
import subprocess
import sys
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from swingtrade.domain import DomainValidationError, ExecutionMode, OrderIntent, Side
from swingtrade.execution_ledger_identity import (
    ACCOUNT_NAMESPACE_MAX_LENGTH,
    ENVIRONMENT_MAX_LENGTH,
    LANE2_CLIENT_ORDER_ID_MAX_LENGTH,
    MAX_IDENTITY_LENGTH,
    ClientOrderIdentity,
    ClientOrderIdentityRejected,
    client_order_identity,
    parse_client_order_identity,
    require_same_identity,
)
from swingtrade.persistence import NonCanonicalIntentKey, OutboxRow, canonical_dispatch_key

ROOT = Path(__file__).parents[2]
ENVIRONMENT = "local"
ACCOUNT = "acct_a"
CHILD = """
from dataclasses import replace
from decimal import Decimal
from swingtrade.domain import ExecutionMode, OrderIntent, Side
from swingtrade.execution_ledger_identity import client_order_identity
from swingtrade.persistence import canonical_dispatch_key

intent = OrderIntent(
    intent_id="int_1",
    run_id="run_1",
    decision_id="dec_1",
    instrument_id="ins_1",
    side=Side.BUY,
    quantity=Decimal("2.00"),
    mode=ExecutionMode.DRY_RUN,
    idempotency_key="",
)
intent = replace(intent, idempotency_key=canonical_dispatch_key(intent))
print(
    client_order_identity(
        intent, environment="local", account_namespace="acct_a"
    ).value
)
"""
IMPORT_CHILD = """
import socket

def refuse(*args, **kwargs):
    raise RuntimeError("connection")

socket.create_connection = refuse
import swingtrade.execution_ledger_identity
import swingtrade.execution_ledger_recovery
print("imported")
"""


def make_intent(
    *,
    intent_id: str = "int_1",
    quantity: str = "2",
    mode: ExecutionMode = ExecutionMode.DRY_RUN,
    key: str | None = None,
) -> OrderIntent:
    candidate = OrderIntent(
        intent_id=intent_id,
        run_id="run_1",
        decision_id="dec_1",
        instrument_id="ins_1",
        side=Side.BUY,
        quantity=Decimal(quantity),
        mode=mode,
        idempotency_key="",
    )
    return replace(
        candidate,
        idempotency_key=canonical_dispatch_key(candidate) if key is None else key,
    )


def _child_env() -> dict[str, str]:
    copied = os.environ.copy()
    copied["PYTHONPATH"] = "src"
    copied["PYTHONUTF8"] = "1"
    return copied


def identify(intent: OrderIntent, environment: str = ENVIRONMENT, account: str = ACCOUNT):
    return client_order_identity(intent, environment=environment, account_namespace=account)


def test_same_intent_is_stable_across_a_fresh_process() -> None:
    first = identify(make_intent())
    second = identify(make_intent(quantity="2.00"))
    assert first == second
    assert first.authorizes_submission is False
    completed = subprocess.run(
        [sys.executable, "-c", CHILD],
        cwd=ROOT,
        env=_child_env(),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == first.value
    assert require_same_identity(
        first, make_intent(), environment=ENVIRONMENT, account_namespace=ACCOUNT
    ) == first


def test_distinct_intents_and_namespaces_do_not_share_an_identity() -> None:
    original = identify(make_intent())
    assert identify(make_intent(quantity="3")) != original
    assert identify(make_intent(intent_id="int_2")) != original
    assert identify(make_intent(), account="acct_b") != original
    assert identify(make_intent(), environment="receipt_test") != original
    preimage = f"coi1\n{ENVIRONMENT}\n{ACCOUNT}\n{original.dispatch_key}".encode("ascii")
    assert original.value.endswith(hashlib.sha256(preimage).hexdigest())


def test_malformed_and_unsupported_identities_fail_closed() -> None:
    with pytest.raises(DomainValidationError):
        make_intent(quantity="-1")
    with pytest.raises(ValueError):
        identify(make_intent(intent_id="Not-A-Token"))
    forged = replace(make_intent(), quantity=Decimal("3"))
    with pytest.raises(NonCanonicalIntentKey):
        identify(forged)
    for mode in (ExecutionMode.SIM, ExecutionMode.LIVE, ExecutionMode.LIVE_SHADOW):
        with pytest.raises(ClientOrderIdentityRejected):
            identify(make_intent(mode=mode, key="unchecked"))
    for environment, account in (
        ("", ACCOUNT),
        ("Local", ACCOUNT),
        ("live", ACCOUNT),
        ("a" * (ENVIRONMENT_MAX_LENGTH + 1), ACCOUNT),
        (ENVIRONMENT, ""),
        (ENVIRONMENT, "A"),
        (ENVIRONMENT, "a" * (ACCOUNT_NAMESPACE_MAX_LENGTH + 1)),
        (ENVIRONMENT, "paper"),
    ):
        with pytest.raises(ClientOrderIdentityRejected):
            identify(make_intent(), environment=environment, account=account)
    valid = identify(make_intent())
    with pytest.raises(ClientOrderIdentityRejected):
        parse_client_order_identity(valid.value.upper())
    with pytest.raises(ClientOrderIdentityRejected):
        parse_client_order_identity(valid.value + " ")
    with pytest.raises(ClientOrderIdentityRejected):
        ClientOrderIdentity(
            value=valid.value,
            dispatch_key=valid.dispatch_key,
            environment=valid.environment,
            account_namespace=valid.account_namespace,
            authorizes_submission=True,
        )
    assert len(valid.value) <= MAX_IDENTITY_LENGTH <= LANE2_CLIENT_ORDER_ID_MAX_LENGTH
    bounded = identify(
        make_intent(),
        environment="a" * ENVIRONMENT_MAX_LENGTH,
        account="a" * ACCOUNT_NAMESPACE_MAX_LENGTH,
    )
    assert len(bounded.value) == MAX_IDENTITY_LENGTH
    assert " " not in bounded.value


def test_modules_do_not_connect_or_import_a_broker() -> None:
    completed = subprocess.run(
        [sys.executable, "-c", IMPORT_CHILD],
        cwd=ROOT,
        env=_child_env(),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == "imported"
    names = (
        "execution_ledger_identity.py",
        "execution_ledger_recovery.py",
    )
    forbidden = ("alpaca", "gmail", "google", "tradestation", "create_engine", "socket")
    for name in names:
        source = (ROOT / "src" / "swingtrade" / name).read_text(encoding="utf-8")
        tree = ast.parse(source)
        imported = {
            node.module
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module is not None
        }
        imported.update(
            alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.Import)
            for alias in node.names
        )
        assert all(not any(word in item for word in forbidden) for item in imported)
        calls = {
            node.func.id
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        }
        assert {"hash", "uuid4"}.isdisjoint(calls)
        assert "5432" not in source
    assert "client_order_identity" not in OutboxRow.__table__.columns
