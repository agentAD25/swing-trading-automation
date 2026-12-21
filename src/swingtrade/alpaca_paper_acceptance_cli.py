"""Two-track PAPER acceptance classifier. This module opens no broker route.

Parameters arrive through the process environment. Command-line strings and
nonempty evidence values are not authorization. Production dispatch stays
closed while durability, role certification, and operational release remain
unsatisfied.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation

from swingtrade.alpaca_paper_campaign import MAX_SESSION_HOURS, authorize_campaign
from swingtrade.alpaca_paper_evidence import (
    classify_final_writer_evidence,
    classify_release_consume_evidence,
    classify_runtime_evidence,
)
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_import_integrity import require_checkout_imports
from swingtrade.alpaca_paper_lifecycle import (
    APPLICATION_DATABASE,
    ExecutableStatsEdgeInstruction,
    IntegratedPaperLedger,
    ObservationSet,
    PaperLedger,
    SessionFacts,
    application_role_certified,
    approved_test_order,
    bind_release_source_identity,
    campaign_atomic_ceiling_certified,
    consume_executable_statsedge,
    evaluate_acceptance_authority,
    installed_writer_blob,
    invoke_operational_lifecycle,
    operational_order_gate,
    refuse_operational_connection,
    release_replay_certified_status,
    verify_paper_release_readiness,
    writer_supports_campaign_ceiling,
)
from swingtrade.alpaca_paper_m13_acceptance import checkout_identity
from swingtrade.alpaca_paper_runtime_db import refuse_caller_database_override


def _env(name: str) -> str:
    value = os.environ.get(name, "")
    return value if type(value) is str else ""


def _parse_moment(value: str) -> datetime | None:
    if value == "":
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(UTC)


def _parse_bool(value: str) -> bool | None:
    if value == "true":
        return True
    if value == "false":
        return False
    return None


def _parse_int(value: str) -> int | None:
    if value == "" or not value.isdigit():
        return None
    return int(value)


def session_is_fresh(session_id: str, observed_at: str, *, now: datetime) -> bool:
    """Return True only when the attended session and observation are current."""

    started = _parse_moment(session_id)
    observed = _parse_moment(observed_at)
    if started is None or observed is None:
        return False
    if now - started > timedelta(hours=MAX_SESSION_HOURS) or started > now:
        return False
    if observed > now + timedelta(seconds=30):
        return False
    return True


def classify_operational_sitting(
    *,
    now: datetime | None = None,
    ledger: PaperLedger | None = None,
    open_writer: object | None = None,
    open_reader: object | None = None,
    commit: object | None = None,
    close: object | None = None,
    synthetic: object | None = None,
    statsedge: ExecutableStatsEdgeInstruction | None = None,
) -> tuple[int, list[str]]:
    """Classify one operational sitting. Production defaults never submit an order."""

    current = now or datetime.now(UTC)
    identity = checkout_identity()
    lines = [
        f"SOURCE_COMMIT={identity['commit']}",
        f"SOURCE_TREE={identity['tree']}",
        f"CHECKOUT_STATUS={identity['status']}",
    ]
    if identity["status"] != "VERIFIED":
        lines.append("TWO_TRACK_DENIED CHECKOUT_UNVERIFIED")
        return 1, lines
    try:
        authorize_campaign()
        lines.append("SIGNED_CAMPAIGN=VERIFIED")
    except GrantError as error:
        lines.append(f"TWO_TRACK_DENIED {error.reason}")
        return 1, lines
    track = _env("LANE2_TRACK")
    instruction_id = _env("LANE2_INSTRUCTION_ID")
    expected_instruction = "direct_aapl_test_a" if track == "A" else instruction_id
    session_id = _env("LANE2_SESSION_ID")
    observed_at = _env("LANE2_OBSERVED_AT")
    production = synthetic is None and ledger is None and open_writer is None
    fresh = True if production else session_is_fresh(session_id, observed_at, now=current)
    fabricated = evaluate_acceptance_authority(
        postgres_evidence=_env("LANE2_POSTGRES_EVIDENCE") or "NOT_RUN",
        application_role_evidence=_env("LANE2_APPLICATION_ROLE_EVIDENCE") or "NOT_RUN",
        operational_release=_env("LANE2_OPERATIONAL_RELEASE") or "DENIED",
        instruction_id=instruction_id or expected_instruction,
        expected_instruction_id=expected_instruction,
        session_fresh=True,
        source_commit=identity["commit"],
        expected_commit=identity["commit"],
        source_tree=identity["tree"],
        expected_tree=identity["tree"],
        database=APPLICATION_DATABASE,
        expected_database=APPLICATION_DATABASE,
        campaign_id=_env("LANE2_CAMPAIGN_ID"),
        expected_campaign_id=_env("LANE2_CAMPAIGN_ID"),
        account_id=_env("LANE2_ACCOUNT_ID"),
        expected_account_id=_env("LANE2_ACCOUNT_ID"),
        evidence_expires_at="",
        now=current.strftime("%Y-%m-%dT%H:%M:%SZ"),
        release_id="",
    )
    lines.append(f"CALLER_EVIDENCE={fabricated}")
    if fabricated not in {
        "RUNTIME_ROLE_UNCERTIFIED",
        "ORDER_DURABILITY_UNAVAILABLE",
        "CAMPAIGN_ADMISSION_UNCERTIFIED",
        "OPERATIONAL_RELEASE_REPLAY_UNCERTIFIED",
    }:
        lines.append(f"TWO_TRACK_DENIED {fabricated}")
        return 1, lines
    lines.append(f"FINAL_WRITER_EVIDENCE={classify_final_writer_evidence()}")
    lines.append(f"RELEASE_CONSUME_EVIDENCE={classify_release_consume_evidence()}")
    lines.append(f"RUNTIME_EVIDENCE={classify_runtime_evidence()}")
    if not fresh:
        lines.append("TWO_TRACK_DENIED SESSION_EXPIRED")
        return 1, lines
    try:
        operational_order_gate()
        lines.append("PRODUCTION_ENTRY=TRUSTED_EVIDENCE_BOUND")
    except GrantError as error:
        lines.append(f"PRODUCTION_ENTRY={error.reason}")
    if track == "B" and statsedge is None:
        lines.append("TEST_B_BLOCKED STATSEDGE_EXECUTABLE_HANDOFF_ABSENT")
        lines.append("LIFECYCLE_ENTRY=NOT_INVOKED")
        lines.append("ORDER_DURABILITY_UNAVAILABLE")
        return 2, lines
    if track != "B" and (instruction_id == "" or _env("LANE2_LIMIT_PRICE") == ""):
        lines.append("TEST_A_DENIED INSTRUCTION_AND_PRICE_REQUIRED")
        return 1, lines
    release_id = ""
    campaign_id = _env("LANE2_CAMPAIGN_ID")
    account_id = _env("LANE2_ACCOUNT_ID")
    limit_price = Decimal("0")
    if track != "B":
        try:
            limit_price = Decimal(_env("LANE2_LIMIT_PRICE"))
        except (InvalidOperation, ValueError):
            lines.append("TEST_A_DENIED LIMIT_PRICE_REJECTED")
            return 1, lines
    if production:
        try:
            operational_order_gate()
        except GrantError as error:
            lines.append(f"TWO_TRACK_DENIED {error.reason}")
            lines.append("SUBMIT_CALLS=0")
            return 2, lines
        from swingtrade.alpaca_paper_campaign import _session_start, publication_root
        from swingtrade.alpaca_paper_operational_observations import (
            collect_operational_observations,
        )
        from swingtrade.alpaca_paper_operational_release import load_published_release

        try:
            grant = authorize_campaign()
            started = _session_start(publication_root())
            _fields, release_id = load_published_release()
            observed_live = collect_operational_observations(day_count=0, campaign_count=0)
        except GrantError as error:
            lines.append(f"TWO_TRACK_DENIED {error.reason}")
            lines.append("SUBMIT_CALLS=0")
            return 2, lines
        campaign_id = grant.grant_id
        account_id = grant.account_id
        session_id = started.strftime("%Y-%m-%dT%H:%M:%SZ")
        clock_open = observed_live.clock_open
        asset_tradable = observed_live.asset_tradable
        open_orders = observed_live.open_orders
        day_count = observed_live.day_count
        campaign_count = observed_live.campaign_count
        position = observed_live.position
        observed_moment = observed_live.observed_at
    else:
        if campaign_id == "" or account_id == "":
            lines.append("TWO_TRACK_DENIED CAMPAIGN_AND_ACCOUNT_REQUIRED")
            return 1, lines
        parsed_started = _parse_moment(session_id)
        parsed_observed = _parse_moment(observed_at)
        if parsed_started is None or parsed_observed is None:
            lines.append("TWO_TRACK_DENIED ATTENDED_SESSION_AND_OBSERVATIONS_REQUIRED")
            return 1, lines
        started = parsed_started
        observed_moment = parsed_observed
        parsed_clock = _parse_bool(_env("LANE2_CLOCK_OPEN"))
        parsed_asset = _parse_bool(_env("LANE2_ASSET_TRADABLE"))
        parsed_orders = _parse_int(_env("LANE2_OPEN_ORDERS"))
        parsed_day = _parse_int(_env("LANE2_DAY_COUNT"))
        parsed_campaign = _parse_int(_env("LANE2_CAMPAIGN_COUNT"))
        position_text = _env("LANE2_POSITION")
        if (
            parsed_clock is None
            or parsed_asset is None
            or parsed_orders is None
            or parsed_day is None
            or parsed_campaign is None
            or position_text == ""
        ):
            lines.append("TWO_TRACK_DENIED FRESH_OBSERVATIONS_REQUIRED")
            return 1, lines
        clock_open = parsed_clock
        asset_tradable = parsed_asset
        open_orders = parsed_orders
        day_count = parsed_day
        campaign_count = parsed_campaign
        try:
            position = Decimal(position_text)
        except (InvalidOperation, ValueError):
            lines.append("TWO_TRACK_DENIED FRESH_OBSERVATIONS_REQUIRED")
            return 1, lines
    if track == "B":
        if statsedge is None:
            lines.append("TEST_B_BLOCKED STATSEDGE_EXECUTABLE_HANDOFF_ABSENT")
            return 2, lines
        try:
            order = consume_executable_statsedge(
                statsedge,
                campaign_id=campaign_id,
                account_id=account_id,
                session_id=session_id,
            )
        except GrantError as error:
            lines.append(f"TEST_B_DENIED {error.reason}")
            return 1, lines
        lines.append("TEST_B_SYNTHETIC_INSTRUCTION_CONSUMED")
    else:
        order = approved_test_order(
            limit_price=limit_price,
            campaign_id=campaign_id,
            account_id=account_id,
            session_id=session_id,
            instruction_id=instruction_id,
        )
    session = SessionFacts(
        attested=True,
        windows_identity_ok=True,
        signed_campaign_ok=True,
        started_at=started,
        runtime_role_certified=application_role_certified(),
    )
    observed = ObservationSet(
        account_id=order.account_id,
        clock_open=clock_open,
        asset_tradable=asset_tradable,
        position=position,
        open_orders=open_orders,
        day_count=day_count,
        campaign_count=campaign_count,
        observed_at=observed_moment,
    )
    source_binding = bind_release_source_identity(
        identity["commit"],
        identity["tree"],
        claimed_commit=_env("LANE2_EVIDENCE_COMMIT"),
        claimed_tree=_env("LANE2_EVIDENCE_TREE"),
    )
    lines.append(f"SOURCE_BINDING={source_binding}")
    if source_binding != "SOURCE_IDENTITY_BOUND":
        lines.append(f"TWO_TRACK_DENIED {source_binding}")
        return 1, lines
    lines.append(f"WRITER_BLOB={installed_writer_blob()}")
    lines.append(
        "CAMPAIGN_CEILING_PARAMETER="
        + ("PRESENT" if writer_supports_campaign_ceiling() else "ABSENT")
    )
    lines.append(
        "ATOMIC_CEILING="
        + (
            "CERTIFIED"
            if campaign_atomic_ceiling_certified()
            else "CAMPAIGN_ADMISSION_UNCERTIFIED"
        )
    )
    lines.append(f"RELEASE_REPLAY={release_replay_certified_status()}")
    lines.append(
        "RELEASE_READINESS="
        + verify_paper_release_readiness(
            order,
            session,
            observed,
            now=current,
            source_commit=identity["commit"],
            expected_commit=identity["commit"],
            source_tree=identity["tree"],
            expected_tree=identity["tree"],
            operational_release=_env("LANE2_OPERATIONAL_RELEASE"),
            release_id=_env("LANE2_RELEASE_ID"),
        )
    )
    lines.append("LIFECYCLE_ENTRY=invoke_operational_lifecycle")
    try:
        result = invoke_operational_lifecycle(
            order,
            session,
            observed,
            ledger or IntegratedPaperLedger(),
            now=current,
            open_writer=open_writer or production_open_connection,  # type: ignore[arg-type]
            open_reader=open_reader or production_open_connection,  # type: ignore[arg-type]
            commit=commit or (lambda _connection: None),  # type: ignore[arg-type]
            close=close,  # type: ignore[arg-type]
            synthetic=synthetic,
            release_id=release_id,
        )
        lines.append(f"LIFECYCLE={result.reason}")
        lines.append(f"SUBMIT_CALLS={result.submit_calls}")
    except GrantError as error:
        lines.append(f"LIFECYCLE={error.reason}")
        lines.append("SUBMIT_CALLS=0")
    if track == "B":
        lines.append("TEST_B_TECHNICAL_PATH")
        lines.append(f"INSTRUCTION_ID={order.instruction_id}")
        lines.append(f"LIMIT_PRICE={order.limit_price}")
    else:
        lines.append("TEST_A_PREPARATION_ONLY")
        lines.append(f"INSTRUCTION_ID={instruction_id}")
        lines.append(f"LIMIT_PRICE={_env('LANE2_LIMIT_PRICE')}")
    lines.extend(
        [
            "CANONICAL_INTEGRATION_REQUIRED",
            "APPLICATION_ROLE_CERTIFICATION_NOT_RUN",
            "REAL_POSTGRESQL_CONSUMER_ACCEPTANCE_NOT_RUN",
            "CAMPAIGN_ADMISSION_UNCERTIFIED",
            "ORDER_DURABILITY_UNAVAILABLE",
        ]
    )
    if production and "SUBMIT_CALLS=1" in lines:
        lines.append("PAPER_DISPATCH_ATTEMPTED")
        return 0, lines
    return 2, lines


def promote_trusted_acceptance() -> str:
    """Classify promotion. This does not write governance or fabricate receipts."""

    from swingtrade.alpaca_paper_lifecycle import operational_prerequisites_bound

    if operational_prerequisites_bound():
        return "TRUSTED_EVIDENCE_PROMOTION_READY"
    return "TRUSTED_EVIDENCE_PROMOTION_PENDING"


def offline_readiness_matrix(track: str) -> list[str]:
    """Operator-readable offline evidence. This function never submits an order."""

    identity = checkout_identity()
    lines = [
        f"SOURCE_COMMIT={identity['commit']}",
        f"SOURCE_TREE={identity['tree']}",
        f"CHECKOUT_STATUS={identity['status']}",
        f"TRACK={track}",
        "MODE=OFFLINE_FIXTURE",
    ]
    if identity["status"] != "VERIFIED":
        lines.append("TWO_TRACK_DENIED CHECKOUT_UNVERIFIED")
        return lines
    lines.append(
        "SOURCE_BINDING="
        + bind_release_source_identity(identity["commit"], identity["tree"])
    )
    try:
        authorize_campaign()
        lines.append("SIGNED_CAMPAIGN=VERIFIED")
    except GrantError as error:
        lines.append(f"SIGNED_CAMPAIGN={error.reason}")
    lines.append(f"WRITER_BLOB={installed_writer_blob()}")
    lines.append(
        "RUNTIME_ROLE="
        + ("CERTIFIED" if application_role_certified() else "RUNTIME_ROLE_UNCERTIFIED")
    )
    lines.append(
        "ATOMIC_CEILING="
        + (
            "CERTIFIED"
            if campaign_atomic_ceiling_certified()
            else "CAMPAIGN_ADMISSION_UNCERTIFIED"
        )
    )
    lines.append(f"RELEASE_REPLAY={release_replay_certified_status()}")
    try:
        operational_order_gate()
        lines.append("PRODUCTION_ENTRY=ORDER_STOP_ABSENT")
    except GrantError as error:
        lines.append(f"PRODUCTION_ENTRY={error.reason}")
    if track == "B":
        lines.append("TEST_B_BLOCKED STATSEDGE_EXECUTABLE_HANDOFF_ABSENT")
        lines.append("TEST_B_TECHNICAL_READY_WAITING_AUTHENTIC_INSTRUCTION")
    else:
        lines.append("TEST_A_PREPARATION_ONLY")
        lines.append("TEST_A_OFFLINE_SOURCE_READY")
    lines.append("ORDER_DURABILITY_UNAVAILABLE")
    return lines


def production_open_connection() -> object:
    """Construct the production writer connection. Gates stay closed."""

    require_checkout_imports()
    refuse_caller_database_override()
    return refuse_operational_connection()


def main() -> int:
    try:
        require_checkout_imports()
        if os.environ.get("LANE2_OFFLINE_MATRIX", "") == "1":
            track = _env("LANE2_TRACK")
            if track not in {"A", "B"}:
                print("TWO_TRACK_DENIED TRACK_SELECTION_REQUIRED")
                return 1
            for line in offline_readiness_matrix(track):
                print(line)
            return 2
        code, lines = classify_operational_sitting()
    except Exception:
        print("TWO_TRACK_DENIED UNEXPECTED_PYTHON_EXCEPTION")
        return 1
    for line in lines:
        print(line)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
