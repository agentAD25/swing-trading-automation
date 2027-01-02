"""Lane 2A consumption of Lane 4 close-capacity.7 and Lane 2 receipts.

This module calls the published typed APIs. It does not create a reservation
ledger, enter the Lane 4 producer context, or treat caller-supplied child
identifiers as native-relationship proof. Production policy remains denied.
"""

from __future__ import annotations

import hashlib
import importlib
from collections.abc import Mapping
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from swingtrade.lane2a.errors import Lane2ARejected

CLOSE_CAPACITY_CONTRACT = "lane4.close_capacity.7"
PRODUCER_CONTRACT = "lane2.close_capacity.v5.producer.1"
LANE4_OBSERVED_COMMIT = "70e010a2ca2e1f8d01701b1ac2b9e372d9a53a77"
LANE4_OBSERVED_TREE = "19dba9a4bea1ee8cacda9c989d2299544d259b10"
LANE4_CLOSE_BLOB = "420c6b68af97f677d1a0c666c77aa9b59a9722e6"
LANE4_WRITER_BLOB = "fd70733ce925f45e12df45fb2daea26f14adff9a"
LANE4_ECONOMICS_CONTRACT = "lane4.execution_economics.2"
LANE2_PRODUCER_COMMIT = "63d0f19f49c4ec0162b9642cefa58944501da8ed"
LANE2_PRODUCER_TREE = "64f8b83a1a00d212d6e0e520212e5dbf9f708f19"
LANE2_PRODUCER_CLOSE_BLOB = "420c6b68af97f677d1a0c666c77aa9b59a9722e6"
LANE4_PRODUCER_CERTIFIED_PARENT = "22ebe0859ad02b70e761a130b2130b9915c3cb01"
_NATIVE_GROUP_CLASSES = frozenset({"oco", "bracket"})


def _repo_root() -> Path:
    from pathlib import Path

    return Path(__file__).resolve().parents[3]


def _is_ancestor(sha: str) -> bool:
    import subprocess

    completed = subprocess.run(
        ["git", "merge-base", "--is-ancestor", sha, "HEAD"],
        cwd=str(_repo_root()),
        check=False,
        capture_output=True,
        text=True,
    )
    return completed.returncode == 0


def _combined_repo() -> str | None:
    root = _repo_root()
    swing = root / "src" / "swingtrade"
    required = (
        swing / "execution_ledger_paper_close.py",
        swing / "alpaca_paper_broker_serialize.py",
        swing / "alpaca_paper_close_capacity_producer.py",
        swing / "lane4a",
    )
    if not all(path.exists() for path in required):
        return None
    if not _is_ancestor(LANE2_PRODUCER_COMMIT) or not _is_ancestor(LANE4_OBSERVED_COMMIT):
        return None
    return str(root)


def _lane4_root() -> str:
    import os

    combined = _combined_repo()
    if combined is not None:
        return combined
    return os.environ.get("LANE4_SOURCE_ROOT", r"D:\SwingTrade\lane4-70e010a-readonly")


def _bind_lane4_writer_modules() -> Any:
    from pathlib import Path

    root = Path(_lane4_root())
    writer_path = root / "src" / "swingtrade" / "execution_ledger_paper.py"
    economics_path = root / "src" / "swingtrade" / "execution_ledger_paper_economics.py"
    if not writer_path.is_file() or not economics_path.is_file():
        raise Lane2ARejected("CLOSE_CAPACITY_CONTRACT_MISMATCH")
    writer = _bind_module("swingtrade.execution_ledger_paper", str(writer_path))
    economics = _bind_module(
        "swingtrade.execution_ledger_paper_economics",
        str(economics_path),
    )
    if getattr(economics, "CONTRACT_VERSION", None) != LANE4_ECONOMICS_CONTRACT:
        raise Lane2ARejected("CLOSE_CAPACITY_CONTRACT_MISMATCH")
    return writer


def _bind_close_capacity_module() -> Any:
    import sys
    from pathlib import Path

    writer = _bind_lane4_writer_modules()
    close_path = Path(_lane4_root()) / "src" / "swingtrade" / "execution_ledger_paper_close.py"
    if not close_path.is_file():
        raise Lane2ARejected("CLOSE_CAPACITY_CONTRACT_MISMATCH")
    close = _bind_module(
        "swingtrade.execution_ledger_paper_close",
        str(close_path),
    )
    if getattr(close, "PaperIntent", None) is not getattr(writer, "PaperIntent", None):
        close = _bind_module(
            "swingtrade.execution_ledger_paper_close",
            str(close_path),
            reload=True,
        )
        sys.modules["swingtrade.execution_ledger_paper_close"] = close
    return close


def close_capacity_module() -> Any:
    close = _bind_close_capacity_module()
    if getattr(close, "CONTRACT_VERSION", None) != CLOSE_CAPACITY_CONTRACT:
        raise Lane2ARejected("CLOSE_CAPACITY_CONTRACT_MISMATCH")
    return close


def _bind_module(module_name: str, path: str, *, reload: bool = False) -> Any:
    import importlib.util
    import sys
    from pathlib import Path

    existing = sys.modules.get(module_name)
    file_name = Path(path)
    existing_file = Path(getattr(existing, "__file__", "") or "")
    if (
        not reload
        and existing is not None
        and existing_file.resolve() == file_name.resolve()
    ):
        return existing
    spec = importlib.util.spec_from_file_location(module_name, file_name)
    if spec is None or spec.loader is None:
        raise Lane2ARejected("LANE2_PRODUCER_UNAVAILABLE")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def bind_lane2_producer_modules(root: str) -> None:
    import sys
    from pathlib import Path

    src_root = Path(root) / "src"
    src = src_root / "swingtrade"
    if str(src_root) not in sys.path:
        sys.path.append(str(src_root))
    import swingtrade

    package_root = str(src)
    package_paths = [str(item) for item in swingtrade.__path__]
    if package_root not in package_paths:
        swingtrade.__path__.append(package_root)
    _bind_module(
        "swingtrade.alpaca_paper_broker_identity",
        str(src / "alpaca_paper_broker_identity.py"),
    )
    _bind_module(
        "swingtrade.alpaca_paper_broker_read",
        str(src / "alpaca_paper_broker_read.py"),
    )
    _bind_module(
        "swingtrade.alpaca_paper_observations",
        str(src / "alpaca_paper_observations.py"),
    )
    _bind_module(
        "swingtrade.alpaca_paper_broker_serialize",
        str(src / "alpaca_paper_broker_serialize.py"),
    )
    _bind_module(
        "swingtrade.alpaca_paper_close_capacity_producer",
        str(src / "alpaca_paper_close_capacity_producer.py"),
    )


def producer_module() -> Any:
    import os
    import sys

    close = close_capacity_module()
    combined = _combined_repo()
    root = combined if combined is not None else os.environ.get(
        "LANE2_SOURCE_ROOT", r"D:\SwingTrade\lane2-63d0f19-readonly"
    )
    bind_lane2_producer_modules(root)
    try:
        producer = importlib.import_module("swingtrade.alpaca_paper_close_capacity_producer")
    except ImportError as error:
        raise Lane2ARejected("LANE2_PRODUCER_UNAVAILABLE") from error
    policy = getattr(producer, "close_capacity_policy_accepted", None)
    paper = sys.modules.get("swingtrade.execution_ledger_paper")
    stale_policy = callable(policy) and getattr(policy, "__globals__", None) is not close.__dict__
    stale_writer = paper is not None and getattr(producer, "PaperIntent", None) is not getattr(
        paper, "PaperIntent", None
    )
    if stale_policy or stale_writer:
        producer_path = (
            os.path.join(root, "src", "swingtrade", "alpaca_paper_close_capacity_producer.py")
        )
        producer = _bind_module(
            "swingtrade.alpaca_paper_close_capacity_producer",
            producer_path,
            reload=True,
        )
        sys.modules["swingtrade.alpaca_paper_close_capacity_producer"] = producer
    if getattr(producer, "PRODUCER_CONTRACT", None) != PRODUCER_CONTRACT:
        raise Lane2ARejected("LANE2_PRODUCER_CONTRACT_MISMATCH")
    return producer


def policy_accepted() -> bool:
    return bool(close_capacity_module().close_capacity_policy_accepted())


def close_reservation_id(instruction_id: str, role: str) -> str:
    digest = hashlib.sha256(f"lane2a.close|{instruction_id}|{role}".encode()).hexdigest()
    return f"r{digest[:20]}"


def close_observation_id(*parts: str) -> str:
    digest = hashlib.sha256("|".join(parts).encode()).hexdigest()
    return f"o{digest[:20]}"


def paper_intent_from_parent(parent: Mapping[str, Any]) -> Any:
    paper = importlib.import_module("swingtrade.execution_ledger_paper")
    limit = parent.get("limit_price")
    return paper.PaperIntent(
        intent_id=str(parent["intent_id"]),
        decision_id=str(parent["decision_id"]),
        instrument_id=str(parent["instrument_id"]),
        symbol=str(parent["symbol"]),
        side=str(parent["side"]),
        quantity=Decimal(str(parent["quantity"])),
        limit_price=None if limit in {None, ""} else Decimal(str(limit)),
        client_order_id=str(parent["client_order_id"]),
        campaign_id=str(parent["campaign_id"]),
        campaign_binding=str(parent["campaign_binding"]),
        account_namespace=str(parent["account_namespace"]),
        account_binding=str(parent["account_binding"]),
        session_id=str(parent["session_id"]),
        daily_risk_id=str(parent["daily_risk_id"]),
        correlation_id=str(parent["correlation_id"]),
        environment=str(parent["environment"]),
        order_type=str(parent.get("order_type", "limit")),
        time_in_force=str(parent.get("time_in_force", "day")),
        source_fingerprint=str(parent.get("source_fingerprint", "")),
    )


def authenticated_parent_observation(
    payload: Mapping[str, object],
    *,
    observed_at: datetime,
    session_id: str,
    campaign_id: str,
    account_id: str,
) -> Any:
    """Parse one already-fetched nested parent document. Does not open a socket."""

    producer_module()
    observations = importlib.import_module("swingtrade.alpaca_paper_observations")
    broker_read = importlib.import_module("swingtrade.alpaca_paper_broker_read")
    body = dict(payload)
    client_order_id = str(body.get("client_order_id") or "")
    try:
        return observations.parse_individual_order(
            body,
            route="order_client",
            lookup_identity=client_order_id,
            observed_at=observed_at,
            session_id=session_id,
            campaign_id=campaign_id,
            account_id=account_id,
        )
    except broker_read.BrokerReadError as error:
        raise Lane2ARejected(str(error.reason)) from error


def durable_oco_coverage(
    connection: object,
    parent_intent_id: str,
    parent_broker_order_id: str,
) -> tuple[str, bool]:
    """Share close coverage only from authenticated nested OCO or bracket receipts.

    Close-capacity.7 looks up nested OCO by coverage group and nested bracket
    receipts whose stored coverage group remains empty, using the parent
    broker order id as the reservation coverage group. Caller groups, rewritten
    order classes, and two independent SELL reservations are not native proof.
    """

    close = close_capacity_module()
    nested = close._latest_native_coverage(
        connection, parent_intent_id, parent_broker_order_id
    )
    if nested is None:
        return "", False
    order_class = str(nested.get("order_class") or "")
    if order_class not in _NATIVE_GROUP_CLASSES:
        return "", False
    if str(nested.get("parent_broker_order_id") or "") != parent_broker_order_id:
        return "", False
    coverage_group = str(nested.get("coverage_group") or "")
    if order_class == "oco" and coverage_group != parent_broker_order_id:
        return "", False
    if order_class == "bracket" and coverage_group != "":
        return "", False
    children = tuple(str(item) for item in nested.get("child_broker_order_ids", ()))
    if len(children) != 2 or len(set(children)) != 2:
        return "", False
    if not close._child_receipts_complete(connection, parent_intent_id, children):
        return "", False
    return parent_broker_order_id, True


def persist_producer_receipts(
    connection: object,
    *,
    order: object,
    intent: object,
    digest: str,
    observation: object,
    broker_client_order_id: str,
    reservation_ids: dict[str, str] | None = None,
) -> tuple[Any, ...]:
    """Consume Lane 2 receipt production. Lane 2A does not enter producer context."""

    producer = producer_module()
    grant = importlib.import_module("swingtrade.alpaca_paper_grant")
    try:
        stored = producer.persist_authenticated_broker_receipts(
            connection,
            order=order,
            intent=intent,
            digest=digest,
            observation=observation,
            broker_client_order_id=broker_client_order_id,
            reservation_ids=reservation_ids,
        )
    except grant.GrantError as error:
        raise Lane2ARejected(str(error)) from error
    return tuple(stored)


def record_protective_reservation(
    connection: object,
    *,
    reservation_id: str,
    parent_intent_id: str,
    quantity: Decimal,
    broker_order_id: str,
    account_binding: str,
    coverage_group: str = "",
    coverage_verified: bool = False,
) -> Any:
    close = close_capacity_module()
    reservation = close.CloseReservation(
        reservation_id=reservation_id,
        parent_intent_id=parent_intent_id,
        quantity=quantity,
        coverage_group=coverage_group,
        coverage_verified=coverage_verified,
        broker_order_id=broker_order_id,
        account_binding=account_binding,
    )
    ledger = importlib.import_module("swingtrade.execution_ledger")
    try:
        return close.record_close_reservation(connection, reservation)
    except ledger.LedgerRejected as error:
        raise Lane2ARejected("CLOSE_CAPACITY_DENIED") from error
    except ledger.LedgerConflict as error:
        raise Lane2ARejected("CLOSE_CAPACITY_CONFLICT") from error
    except ledger.LedgerUnavailable as error:
        raise Lane2ARejected("CLOSE_CAPACITY_UNAVAILABLE") from error


def release_protective_reservation(
    connection: object,
    reservation: object,
    *,
    broker_status: str,
    observation_id: str,
) -> Any:
    close = close_capacity_module()
    ledger = importlib.import_module("swingtrade.execution_ledger")
    try:
        return close.release_close_reservation(
            connection,
            reservation,
            broker_status=broker_status,
            observation_id=observation_id,
        )
    except ledger.LedgerRejected as error:
        raise Lane2ARejected("CLOSE_CAPACITY_DENIED") from error
    except ledger.LedgerConflict as error:
        raise Lane2ARejected("CLOSE_CAPACITY_CONFLICT") from error
    except ledger.LedgerUnavailable as error:
        raise Lane2ARejected("CLOSE_CAPACITY_UNAVAILABLE") from error


def later_observation_time(
    connection: object, parent_intent_id: str, proposed: datetime
) -> datetime:
    """Keep later receipts strictly after durable child and nested stamps."""

    close = close_capacity_module()
    latest = ""
    for prefix in (
        f"v1:paper_cchh:{parent_intent_id}:",
        f"v1:paper_cnst:{parent_intent_id}:",
    ):
        for document in close._range_documents(connection, prefix):
            stamp = str(document.get("observed_at") or "")
            if stamp > latest:
                latest = stamp
    if latest == "":
        return proposed
    stored = datetime.strptime(latest, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=proposed.tzinfo)
    if proposed <= stored:
        return stored + timedelta(seconds=1)
    return proposed


def stored_release_document(
    connection: object, parent_intent_id: str, reservation_id: str
) -> dict[str, Any] | None:
    close = close_capacity_module()
    for document in close._range_documents(
        connection, f"v1:paper_crrl:{parent_intent_id}:"
    ):
        if (
            document.get("kind") == "CLOSE_RESERVATION_RELEASE"
            and str(document.get("reservation_id") or "") == reservation_id
        ):
            return dict(document)
    return None


def stored_terminal_observation_id(
    connection: object, parent_intent_id: str, reservation_id: str
) -> str:
    """Return the producer-written terminal observation id. Do not mint one."""

    close = close_capacity_module()
    latest = close._latest_terminal(connection, parent_intent_id, reservation_id)
    if latest is None:
        raise Lane2ARejected("CLOSE_CAPACITY_CONFLICT")
    observation_id = str(latest.get("observation_id") or "")
    if observation_id == "":
        raise Lane2ARejected("CLOSE_CAPACITY_CONFLICT")
    return observation_id


def recover_parent_close_capacity(
    connection: object, parent_intent_id: str, parent_digest: str
) -> Any:
    close = close_capacity_module()
    ledger = importlib.import_module("swingtrade.execution_ledger")
    try:
        return close.recover_close_capacity(connection, parent_intent_id, parent_digest)
    except ledger.LedgerRejected as error:
        raise Lane2ARejected("CLOSE_CAPACITY_DENIED") from error
    except ledger.LedgerConflict as error:
        raise Lane2ARejected("CLOSE_CAPACITY_CONFLICT") from error
    except ledger.LedgerUnavailable as error:
        raise Lane2ARejected("CLOSE_CAPACITY_UNAVAILABLE") from error


def require_parent_close_capacity_reconciled(
    connection: object, parent_intent_id: str, parent_digest: str
) -> Any:
    close = close_capacity_module()
    ledger = importlib.import_module("swingtrade.execution_ledger")
    try:
        return close.require_close_capacity_reconciled(
            connection, parent_intent_id, parent_digest
        )
    except ledger.LedgerRejected as error:
        raise Lane2ARejected("CLOSE_CAPACITY_DENIED") from error
    except ledger.LedgerConflict as error:
        raise Lane2ARejected("CLOSE_CAPACITY_CONFLICT") from error
    except ledger.LedgerUnavailable as error:
        raise Lane2ARejected("CLOSE_CAPACITY_UNAVAILABLE") from error


def record_verified_close(
    connection: object,
    request: object,
    *,
    event_id: str,
) -> Any:
    close = close_capacity_module()
    ledger = importlib.import_module("swingtrade.execution_ledger")
    try:
        return close.record_verified_close_intent(connection, request, event_id=event_id)
    except ledger.LedgerRejected as error:
        raise Lane2ARejected("CLOSE_CAPACITY_DENIED") from error
    except ledger.LedgerConflict as error:
        raise Lane2ARejected("CLOSE_CAPACITY_CONFLICT") from error
    except ledger.LedgerUnavailable as error:
        raise Lane2ARejected("CLOSE_CAPACITY_UNAVAILABLE") from error
