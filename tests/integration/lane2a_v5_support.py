"""Combined-tree helpers for Lane 2A v6 consumer tests.

On a history-preserving combined tree, certified Lane 2, Lane 4, and Lane 4A
sources are loaded in-tree when those commits are ancestors. Isolated Lane 2A
checkouts still load the published sibling overlays. These helpers never
target operational PostgreSQL ports or databases.
"""

from __future__ import annotations

import os
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.engine.url import make_url
from sqlalchemy.pool import NullPool

from swingtrade.lane2a.contract import ApprovedTradeHandoff, lane3a_economics_digest
from swingtrade.lane2a.contract import ProfitTarget as Lane2AProfitTarget
from swingtrade.lane2a.lane4a_adapter import LANE4A_OBSERVED_COMMIT, LANE4A_OBSERVED_TREE
from swingtrade.lane2a.lane4a_consumer import Lane4AConsumerBinding

URL_ENV = "LANE4A_DISPOSABLE_POSTGRES_URL"
LANE4A_ROOT_ENV = "LANE4A_SOURCE_ROOT"
DEFAULT_LANE4A_ROOT = Path(r"D:\SwingTrade\lane4a-b63e698-readonly")
DEFAULT_LANE2_ROOT = Path(r"D:\SwingTrade\lane2-63d0f19-readonly")
DEFAULT_LANE4_ROOT = Path(r"D:\SwingTrade\lane4-70e010a-readonly")
LANE2_ROOT_ENV = "LANE2_SOURCE_ROOT"
LANE4_ROOT_ENV = "LANE4_SOURCE_ROOT"
LANE2_OBSERVED_COMMIT = "63d0f19f49c4ec0162b9642cefa58944501da8ed"
LANE2_OBSERVED_TREE = "64f8b83a1a00d212d6e0e520212e5dbf9f708f19"
LANE4_OBSERVED_COMMIT = "70e010a2ca2e1f8d01701b1ac2b9e372d9a53a77"
LANE4_OBSERVED_TREE = "19dba9a4bea1ee8cacda9c989d2299544d259b10"
FORBIDDEN_PORTS = {5432, 5433, 55433}
NOW = datetime(2026, 12, 24, 15, 0, tzinfo=UTC)
EXPIRES = NOW + timedelta(hours=4)
DIGEST_A = "aa" * 32
FINGERPRINT = "cc" * 32
BINDING = "ab" * 32
ACCOUNT = "cd" * 32
PAPER_HOST = "paper-api.alpaca.markets"


def _git(root: Path, *args: str) -> str:
    import subprocess

    completed = subprocess.run(
        ["git", *args],
        cwd=str(root),
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        raise AssertionError(completed.stderr)
    return completed.stdout.strip()


def _in_tree_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _is_ancestor(sha: str) -> bool:
    import subprocess

    completed = subprocess.run(
        ["git", "merge-base", "--is-ancestor", sha, "HEAD"],
        cwd=str(_in_tree_root()),
        check=False,
        capture_output=True,
        text=True,
    )
    return completed.returncode == 0


def _combined_tree() -> Path | None:
    root = _in_tree_root()
    required = (
        root / "src" / "swingtrade" / "lane4a",
        root / "src" / "swingtrade" / "execution_ledger_paper_close.py",
        root / "src" / "swingtrade" / "alpaca_paper_broker_serialize.py",
        root / "src" / "swingtrade" / "alpaca_paper_close_capacity_producer.py",
        root / "src" / "swingtrade" / "lane2a",
    )
    if not all(path.exists() for path in required):
        return None
    if not all(
        _is_ancestor(sha)
        for sha in (LANE2_OBSERVED_COMMIT, LANE4_OBSERVED_COMMIT, LANE4A_OBSERVED_COMMIT)
    ):
        return None
    src = root / "src"
    if str(src) not in sys.path:
        sys.path.insert(0, str(src))
    return root


def _insert_package_root(root: Path, *, after_lane2a: bool) -> None:
    src = root / "src"
    if str(src) not in sys.path:
        sys.path.append(str(src))
    import swingtrade

    package_root = str(src / "swingtrade")
    paths = [str(item) for item in swingtrade.__path__]
    if package_root in paths:
        if after_lane2a:
            swingtrade.__path__.remove(package_root)
            swingtrade.__path__.insert(1 if swingtrade.__path__ else 0, package_root)
        return
    if after_lane2a:
        swingtrade.__path__.insert(1 if swingtrade.__path__ else 0, package_root)
    else:
        swingtrade.__path__.append(package_root)


def bind_lane4_close_capacity_v5(root: Path) -> None:
    """Bind certified writer, economics, and close-capacity.7 from Lane 4."""

    os.environ.setdefault(LANE4_ROOT_ENV, str(root))
    from swingtrade.lane2a.close_capacity import close_capacity_module

    module = close_capacity_module()
    if getattr(module, "CONTRACT_VERSION", None) != "lane4.close_capacity.7":
        raise AssertionError("LANE4_CLOSE_CAPACITY_CONTRACT_MISMATCH")


def extend_lane4_package_path() -> Path:
    """Attest Lane 4 close-capacity.7 and bind that module only."""

    combined = _combined_tree()
    if combined is not None:
        bind_lane4_close_capacity_v5(combined)
        return combined
    root = Path(os.environ.get(LANE4_ROOT_ENV, str(DEFAULT_LANE4_ROOT)))
    close = root / "src" / "swingtrade" / "execution_ledger_paper_close.py"
    if not close.is_file():
        raise AssertionError("LANE4_CERTIFIED_SOURCE_UNAVAILABLE")
    head = _git(root, "rev-parse", "HEAD")
    tree = _git(root, "rev-parse", "HEAD^{tree}")
    if head != LANE4_OBSERVED_COMMIT or tree != LANE4_OBSERVED_TREE:
        raise AssertionError("LANE4_CERTIFIED_SOURCE_MISMATCH")
    dirty = _git(root, "status", "--porcelain")
    if dirty:
        raise AssertionError("LANE4_CERTIFIED_SOURCE_DIRTY")
    bind_lane4_close_capacity_v5(root)
    return root


def extend_lane4a_package_path() -> Path:
    """Load Lane 4A beside Lane 2A without replacing the Lane 2A package."""

    combined = _combined_tree()
    if combined is not None:
        return combined
    root = Path(os.environ.get(LANE4A_ROOT_ENV, str(DEFAULT_LANE4A_ROOT)))
    src = root / "src"
    package = src / "swingtrade" / "lane4a"
    lane4a_swingtrade = src / "swingtrade"
    if not package.is_dir():
        raise AssertionError("LANE4A_CERTIFIED_SOURCE_UNAVAILABLE")
    if str(src) not in sys.path:
        sys.path.append(str(src))
    import swingtrade

    package_paths = [str(item) for item in swingtrade.__path__]
    if str(lane4a_swingtrade) not in package_paths:
        swingtrade.__path__.append(str(lane4a_swingtrade))
    return root


def ensure_certified_lane4a_source() -> Path:
    """Attest the certified Lane 4A commit and tree after extending the package path."""

    combined = _combined_tree()
    if combined is not None:
        extend_lane4_package_path()
        return combined
    extend_lane4_package_path()
    root = extend_lane4a_package_path()
    head = _git(root, "rev-parse", "HEAD")
    tree = _git(root, "rev-parse", "HEAD^{tree}")
    if head != LANE4A_OBSERVED_COMMIT or tree != LANE4A_OBSERVED_TREE:
        raise AssertionError("LANE4A_CERTIFIED_SOURCE_MISMATCH")
    dirty = _git(root, "status", "--porcelain")
    if dirty:
        raise AssertionError("LANE4A_CERTIFIED_SOURCE_DIRTY")
    return root


def disposable_url() -> str:
    raw = os.getenv(URL_ENV, "")
    if raw == "":
        raise AssertionError("LANE4A_DISPOSABLE_POSTGRES_URL_UNSET")
    parsed = make_url(raw)
    if parsed.host not in {"127.0.0.1"}:
        raise AssertionError("disposable target must be loopback")
    if parsed.port in FORBIDDEN_PORTS or parsed.port is None:
        raise AssertionError("disposable target must not use operational ports")
    if parsed.database in {"swingtrade_receipt_dev", "swingtrade_receipt_test"}:
        raise AssertionError("disposable target must not use operational databases")
    return raw


def engine() -> Engine:
    ensure_certified_lane4a_source()
    extend_lane2_package_path()
    return create_engine(disposable_url(), poolclass=NullPool, future=True)


ensure_certified_lane4a_source()


def prepare(engine: Engine) -> None:
    from swingtrade.lane4a.install import apply_canonical_and_lane4a, apply_lane4a_schema

    with engine.begin() as connection:
        exists = connection.execute(
            text("SELECT to_regclass('public.lane4a_approval_requests')")
        ).scalar()
        if exists is None:
            apply_canonical_and_lane4a(connection)
        else:
            apply_lane4a_schema(connection)


def truncate_lane4a(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "TRUNCATE lane4a_broker_position_observations, "
                "lane4a_fill_economics, lane4a_closing_economics, "
                "lane4a_protection_events, lane4a_protected_lifecycles, "
                "lane4a_accounting_discrepancies, lane4a_native_oco_evidence, "
                "lane4a_exit_observations, lane4a_broker_order_accounting, "
                "lane4a_exit_arbitrations, "
                "lane4a_exit_reservations, lane4a_fill_events, lane4a_position_accounting, "
                "lane4a_protected_plans, lane4a_reconciliations, lane4a_broker_orders, "
                "lane4a_execution_handoffs, lane4a_approval_receipts, "
                "lane4a_economics_revisions, lane4a_replies, lane4a_send_attempts, "
                "lane4a_approval_requests, lane4a_trade_ideas, lane4a_audit_events, "
                "outbox_items, order_intents, idempotency_records, domain_events "
                "RESTART IDENTITY CASCADE"
            )
        )


def binding() -> Lane4AConsumerBinding:
    return Lane4AConsumerBinding(
        campaign_id="campaign_paper_001",
        campaign_binding=BINDING,
        account_namespace="account_synthetic",
        account_binding=ACCOUNT,
        environment="alpaca_paper",
        host=PAPER_HOST,
        session_id="session_paper_001",
        daily_risk_id="risk_paper_000001",
    )


def seed_approved(
    connection: object, suffix: str, *, protected: bool = False, timed: bool = False
) -> str:
    from swingtrade.lane4a.schema import freeze_revision
    from swingtrade.lane4a.store import (
        accept_approval,
        authenticate_reply,
        bind_economics,
        prepare_request,
        record_idea,
        record_reply,
        record_send_intent,
        record_send_outcome,
    )

    idea = f"idea_{suffix}"
    request = f"apr_{suffix}"
    record_idea(
        connection,  # type: ignore[arg-type]
        source_instruction_id=idea,
        source_content_digest=DIGEST_A,
        source_fingerprint=FINGERPRINT,
        recorded_at=NOW,
    )
    prepare_request(
        connection,  # type: ignore[arg-type]
        approval_request_id=request,
        source_instruction_id=idea,
        source_content_digest=DIGEST_A,
        campaign_id="campaign_paper_001",
        completion_revision=1,
        expires_at=EXPIRES,
    )
    outgoing = f"out_{suffix}"
    record_send_intent(
        connection,  # type: ignore[arg-type]
        request,
        outgoing_message_id=outgoing,
        recorded_at=NOW,
    )
    record_send_outcome(
        connection,  # type: ignore[arg-type]
        request,
        outgoing_message_id=outgoing,
        outcome="SENT",
        recorded_at=NOW,
    )
    record_reply(
        connection,  # type: ignore[arg-type]
        request,
        reply_id=f"reply_{suffix}",
        source_content_digest=DIGEST_A,
        recorded_at=NOW,
    )
    authenticate_reply(
        connection,  # type: ignore[arg-type]
        request,
        reply_id=f"reply_{suffix}",
        recorded_at=NOW,
    )
    frozen = freeze_revision(
        source_instruction_id=idea,
        source_content_digest=DIGEST_A,
        source_fingerprint=FINGERPRINT,
        approval_request_id=request,
        completion_revision=1,
        instrument="AAPL",
        side="BUY",
        quantity=Decimal("1"),
        entry_order_type="LIMIT",
        entry_limit_price=Decimal("190.50"),
        time_in_force="DAY",
        entry_valid_until=EXPIRES,
        stop_loss_price=Decimal("180.00") if protected else None,
        stop_trigger_type="STOP" if protected else "NONE",
        targets=(
            (
                __import__("swingtrade.lane4a.schema", fromlist=["ProfitTarget"]).ProfitTarget(
                    price=Decimal("200.00"),
                    quantity=Decimal("1"),
                    percent=None,
                    provenance=__import__(
                        "swingtrade.lane4a.types", fromlist=["FieldProvenance"]
                    ).FieldProvenance.OPERATOR_SUPPLIED,
                ),
            )
            if protected
            else ()
        ),
        time_rules=(
            (
                __import__("swingtrade.lane4a.schema", fromlist=["TimeRule"]).TimeRule(
                    kind=__import__(
                        "swingtrade.lane4a.types", fromlist=["TimeRuleKind"]
                    ).TimeRuleKind.CLOSE_BY_INSTANT,
                    instant=NOW - timedelta(minutes=1),
                    session_date=None,
                    condition=None,
                    provenance=__import__(
                        "swingtrade.lane4a.types", fromlist=["FieldProvenance"]
                    ).FieldProvenance.OPERATOR_SUPPLIED,
                ),
            )
            if timed
            else ()
        ),
        campaign_id="campaign_paper_001",
        approval_identity="attended_confirm_0001",
        approval_expiration=EXPIRES,
        timezone="America/New_York",
        calendar="XNYS",
        field_provenance=(
            ("instrument", "STATSEDGE_SOURCE"),
            ("side", "STATSEDGE_SOURCE"),
            ("quantity", "OPERATOR_SUPPLIED"),
            ("entry_order_type", "OPERATOR_SUPPLIED"),
            ("entry_limit_price", "OPERATOR_SUPPLIED"),
            ("time_in_force", "OPERATOR_SUPPLIED"),
        ),
    )
    bind_economics(connection, frozen, recorded_at=NOW)  # type: ignore[arg-type]
    accept_approval(
        connection,  # type: ignore[arg-type]
        request,
        economics_digest=frozen.economics_digest,
        recorded_at=NOW,
    )
    return request


def stored_receipt_digest(engine: Engine, request_id: str) -> str:
    with engine.connect() as connection:
        digest = connection.execute(
            text(
                "SELECT economics_digest FROM lane4a_approval_receipts "
                "WHERE approval_request_id = :id"
            ),
            {"id": request_id},
        ).scalar()
    if not isinstance(digest, str) or digest == "":
        raise AssertionError("STORED_RECEIPT_DIGEST_ABSENT")
    return digest


def stored_admission(engine: Engine, request_id: str) -> dict[str, str] | None:
    with engine.connect() as connection:
        row = (
            connection.execute(
                text(
                    "SELECT h.handoff_id, h.intent_id, h.client_order_id, "
                    "h.account_namespace FROM lane4a_approval_requests r "
                    "JOIN lane4a_approval_receipts rec "
                    "ON rec.approval_request_id = r.approval_request_id "
                    "JOIN lane4a_execution_handoffs h "
                    "ON h.approval_receipt_id = rec.approval_receipt_id "
                    "WHERE r.approval_request_id = :id"
                ),
                {"id": request_id},
            )
            .mappings()
            .first()
        )
    if row is None:
        return None
    return {key: str(row[key]) for key in row.keys()}


def admit_fixture(
    engine: Engine,
    request_id: str,
    suffix: str,
    *,
    protected: bool = False,
    daily_risk_id: str | None = None,
    session_id: str | None = None,
) -> dict[str, str]:
    """Seed a Lane 4A admission for isolated tests. Not lifecycle authority."""

    from swingtrade.lane4a.admission import OperationalGrant, admit_handoff
    from swingtrade.lane4a.consumer import admit_protected_developmental_handoff

    grant = OperationalGrant(
        campaign_id=binding().campaign_id,
        campaign_binding=binding().campaign_binding,
        account_namespace=binding().account_namespace,
        account_binding=binding().account_binding,
        environment=binding().environment,
        host=binding().host,
        session_id=binding().session_id if session_id is None else session_id,
        daily_risk_id=binding().daily_risk_id if daily_risk_id is None else daily_risk_id,
    )
    event_id = "lane2a_admit_idea_" + "".join(
        char if char.isalnum() or char == "_" else "_" for char in suffix.lower()
    )
    with engine.begin() as connection:
        if protected:
            admit_protected_developmental_handoff(
                connection,
                request_id,
                grant=grant,
                recorded_at=NOW,
                event_id=event_id[:64],
                max_notional="190.50",
                authorization_ref="attended_confirm_0001",
            )
        else:
            admit_handoff(
                connection,
                request_id,
                grant=grant,
                recorded_at=NOW,
                event_id=event_id[:64],
            )
    stored = stored_admission(engine, request_id)
    if stored is None:
        raise AssertionError("FIXTURE_ADMISSION_ABSENT")
    return stored


def lane2a_handoff(
    suffix: str,
    request_id: str,
    *,
    protected: bool = False,
    timed: bool = False,
    approval_receipt_digest: str | None = None,
    durable_admission_id: str | None = None,
    outbox_delivery_id: str | None = None,
    account_id: str | None = None,
) -> ApprovedTradeHandoff:
    item = ApprovedTradeHandoff(
        schema_version="lane3a.completion.1",
        source_instruction_id=f"idea_{suffix}",
        source_content_digest=DIGEST_A,
        source_fingerprint=FINGERPRINT,
        completion_revision=1,
        approval_request_id=request_id,
        approval_identity="attended_confirm_0001",
        approval_receipt_digest=approval_receipt_digest or ("c" * 64),
        approval_expiration=EXPIRES,
        campaign_id="campaign_paper_001",
        account_id=account_id or "account_synthetic",
        durable_admission_id=durable_admission_id or f"adm-{suffix}",
        outbox_delivery_id=outbox_delivery_id or f"out-{suffix}",
        instrument="AAPL",
        side="BUY",
        quantity=Decimal("1"),
        entry_order_type="LIMIT",
        entry_limit_price=Decimal("190.50"),
        time_in_force="DAY",
        entry_valid_until=EXPIRES,
        max_notional=Decimal("500"),
        stop_loss_price=Decimal("180.00") if protected else None,
        stop_trigger_type="STOP" if protected else None,
        take_profit_targets=(
            (
                Lane2AProfitTarget(
                    rank=1,
                    price=Decimal("200.00"),
                    quantity=Decimal("1"),
                    percent=None,
                ),
            )
            if protected
            else ()
        ),
        time_rules=(
            (
                __import__(
                    "swingtrade.lane2a.contract", fromlist=["TimeRule"]
                ).TimeRule(
                    kind="CLOSE_BY_INSTANT",
                    instant=NOW - timedelta(minutes=1),
                    session_date=None,
                    condition=None,
                ),
            )
            if timed
            else ()
        ),
        host=PAPER_HOST,
        economic_authorization_ref="CURRENT_AAPL_BUY_1_LIMIT_DAY",
        broker_idempotency_identity=f"idem-{suffix}",
        entry_eligible=True,
        exit_eligible=True,
        attended_confirmation=True,
        durable_approval=True,
        authenticated=True,
        gmail_callback=False,
        instruction_status="APPROVED_DURABLY_ADMITTED",
    )
    from dataclasses import replace

    return replace(item, upstream_approval_digest=lane3a_economics_digest(item))


def bound_handoff(
    engine: Engine,
    suffix: str,
    *,
    protected: bool = False,
    admit: bool = True,
    timed: bool = False,
) -> ApprovedTradeHandoff:
    with engine.begin() as connection:
        request = seed_approved(connection, suffix, protected=protected, timed=timed)
    digest = stored_receipt_digest(engine, request)
    admission = (
        admit_fixture(engine, request, suffix, protected=protected) if admit else None
    )
    return lane2a_handoff(
        suffix,
        request,
        protected=protected,
        timed=timed,
        approval_receipt_digest=digest,
        durable_admission_id=None if admission is None else admission["handoff_id"],
        outbox_delivery_id=None if admission is None else admission["intent_id"],
        account_id="account_synthetic",
    )


def extend_lane2_package_path() -> Path:
    """Load the certified Lane 2 serializer beside Lane 2A."""

    combined = _combined_tree()
    if combined is not None:
        return combined
    root = Path(os.environ.get(LANE2_ROOT_ENV, str(DEFAULT_LANE2_ROOT)))
    src = root / "src"
    package = src / "swingtrade" / "alpaca_paper_broker_serialize.py"
    producer = src / "swingtrade" / "alpaca_paper_close_capacity_producer.py"
    if not package.is_file() or not producer.is_file():
        raise AssertionError("LANE2_CERTIFIED_SOURCE_UNAVAILABLE")
    head = _git(root, "rev-parse", "HEAD")
    tree = _git(root, "rev-parse", "HEAD^{tree}")
    if head != LANE2_OBSERVED_COMMIT or tree != LANE2_OBSERVED_TREE:
        raise AssertionError("LANE2_CERTIFIED_SOURCE_MISMATCH")
    dirty = _git(root, "status", "--porcelain")
    if dirty:
        raise AssertionError("LANE2_CERTIFIED_SOURCE_DIRTY")
    if str(src) not in sys.path:
        sys.path.append(str(src))
    import swingtrade

    lane2_swingtrade = str(src / "swingtrade")
    package_paths = [str(item) for item in swingtrade.__path__]
    if lane2_swingtrade not in package_paths:
        swingtrade.__path__.append(lane2_swingtrade)
    return root


extend_lane2_package_path()
