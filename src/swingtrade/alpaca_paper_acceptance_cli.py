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

from swingtrade.alpaca_paper_campaign import (
    MAX_SESSION_HOURS,
    authorize_campaign,
    require_attended_session,
)
from swingtrade.alpaca_paper_evidence import (
    classify_final_writer_evidence,
    classify_release_consume_evidence,
    classify_runtime_evidence,
)
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_import_integrity import require_checkout_imports
from swingtrade.alpaca_paper_lifecycle import (
    APPLICATION_DATABASE,
    ApprovedOrder,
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
    durable_admission_counts,
    evaluate_acceptance_authority,
    identities,
    installed_writer_blob,
    invoke_operational_lifecycle,
    operational_order_gate,
    refuse_operational_connection,
    release_replay_certified_status,
    verify_paper_release_readiness,
    writer_supports_campaign_ceiling,
)
from swingtrade.alpaca_paper_m13_acceptance import checkout_identity
from swingtrade.alpaca_paper_runtime_db import (
    close_runtime_application_connection,
    refuse_caller_database_override,
)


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


def production_commit(connection: object) -> None:
    """Commit one production writer transaction. A missing commit stays closed."""

    commit = getattr(connection, "commit", None)
    if not callable(commit):
        raise GrantError("COMMIT_UNCERTAIN")
    commit()


def production_close(connection: object) -> None:
    """Close one production runtime connection."""

    close_runtime_application_connection(connection)


def production_admission_counts(
    order: ApprovedOrder, observed_at: datetime
) -> tuple[int, int]:
    """Read durable daily and campaign admissions from the runtime database."""

    intent, _identity, _broker = identities(order, observed_at=observed_at)
    connection = production_open_connection()
    try:
        return durable_admission_counts(connection, intent)
    finally:
        production_close(connection)


def _certification_lines() -> list[str]:
    """Report current certification. These labels are not authorization."""

    role = "CERTIFIED" if application_role_certified() else "RUNTIME_ROLE_UNCERTIFIED"
    ceiling = (
        "CERTIFIED"
        if campaign_atomic_ceiling_certified()
        else "CAMPAIGN_ADMISSION_UNCERTIFIED"
    )
    try:
        operational_order_gate()
        durability = "TRUSTED_EVIDENCE_BOUND"
    except GrantError as error:
        durability = error.reason
    return [
        f"APPLICATION_ROLE={role}",
        f"ATOMIC_CEILING={ceiling}",
        f"RELEASE_REPLAY={release_replay_certified_status()}",
        f"PRODUCTION_ENTRY={durability}",
    ]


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
    close_context: object | None = None,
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
    expected_instruction = instruction_id
    session_id = _env("LANE2_SESSION_ID")
    observed_at = _env("LANE2_OBSERVED_AT")
    production = synthetic is None and ledger is None and open_writer is None
    if production and track == "A" and instruction_id == "direct_aapl_test_a":
        lines.append("TWO_TRACK_DENIED HISTORICAL_TEST_A_QUARANTINED")
        lines.append("SUBMIT_CALLS=0")
        return 1, lines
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
        "OPERATIONAL_RELEASE_UNVERIFIED",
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
        from swingtrade.alpaca_paper_statsedge_consumer import (
            discover_retained_research,
            load_statsedge_for_public_cli,
        )

        discovery = discover_retained_research()
        symbols = discovery.get("symbols")
        symbol_text = "NONE"
        if isinstance(symbols, list) and symbols:
            symbol_text = ",".join(str(item) for item in symbols)
        lines.append("TEST_B_DISCOVERY=" + str(discovery["discovery"]))
        lines.append("TEST_B_DISCOVERED_SYMBOLS=" + symbol_text)
        try:
            statsedge = load_statsedge_for_public_cli()
        except GrantError as error:
            lines.append(f"TEST_B_DENIED {error.reason}")
            lines.append("LIFECYCLE_ENTRY=NOT_INVOKED")
            lines.append("SUBMIT_CALLS=0")
            lines.extend(_certification_lines())
            return 1, lines
        if statsedge is None:
            lines.append("TEST_B_BLOCKED STATSEDGE_EXECUTABLE_HANDOFF_ABSENT")
            lines.append("LIFECYCLE_ENTRY=NOT_INVOKED")
            lines.append("SUBMIT_CALLS=0")
            lines.extend(_certification_lines())
            return 2, lines
        lines.append("TEST_B_HANDOFF_LOADED")
    order_type = _env("LANE2_ORDER_TYPE") or "LIMIT"
    market_close = track == "C" and order_type == "MARKET"
    if order_type not in {"LIMIT", "MARKET"}:
        lines.append("TWO_TRACK_DENIED ORDER_TYPE_REJECTED")
        lines.append("SUBMIT_CALLS=0")
        return 1, lines
    if order_type == "MARKET" and track != "C":
        lines.append("TWO_TRACK_DENIED MARKET_BUY_DENIED")
        lines.append("SUBMIT_CALLS=0")
        return 1, lines
    if track != "B" and instruction_id == "":
        lines.append("TEST_A_DENIED INSTRUCTION_AND_PRICE_REQUIRED")
        return 1, lines
    if track != "B" and not market_close and _env("LANE2_LIMIT_PRICE") == "":
        lines.append("TEST_A_DENIED INSTRUCTION_AND_PRICE_REQUIRED")
        return 1, lines
    if market_close and _env("LANE2_LIMIT_PRICE") != "":
        lines.append("CLOSE_DENIED LIMIT_PRICE_REJECTED")
        lines.append("SUBMIT_CALLS=0")
        return 1, lines
    if track == "C" and _env("LANE2_PARENT_INSTRUCTION_ID") in {"", "direct_aapl_test_a"}:
        lines.append("CLOSE_DENIED PARENT_INSTRUCTION_REQUIRED")
        lines.append("SUBMIT_CALLS=0")
        return 1, lines
    if track == "C" and instruction_id == "direct_aapl_test_a":
        lines.append("TWO_TRACK_DENIED HISTORICAL_TEST_A_QUARANTINED")
        lines.append("SUBMIT_CALLS=0")
        return 1, lines
    release_id = ""
    campaign_id = _env("LANE2_CAMPAIGN_ID")
    account_id = _env("LANE2_ACCOUNT_ID")
    limit_price: Decimal | None = Decimal("0")
    if track != "B" and not market_close:
        try:
            limit_price = Decimal(_env("LANE2_LIMIT_PRICE"))
        except (InvalidOperation, ValueError):
            lines.append("TEST_A_DENIED LIMIT_PRICE_REJECTED")
            return 1, lines
    if market_close:
        limit_price = None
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
            require_attended_session(started, current)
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
        position = observed_live.position
        observed_moment = observed_live.observed_at
        lines.append(f"RELEASE_ID={release_id}")
        lines.append("SIGNED_RELEASE_LOADED")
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
            lines.append("SUBMIT_CALLS=0")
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
            lines.append("SUBMIT_CALLS=0")
            return 1, lines
        lines.append("TEST_B_SYNTHETIC_INSTRUCTION_CONSUMED")
    else:
        order = approved_test_order(
            limit_price=limit_price,
            campaign_id=campaign_id,
            account_id=account_id,
            session_id=session_id,
            instruction_id=instruction_id,
            side="SELL" if track == "C" else "BUY",
            order_type="MARKET" if market_close else "LIMIT",
        )
        if track == "C":
            from swingtrade.alpaca_paper_close_only import (
                CloseContext,
                load_attended_close_grant,
                load_close_only_envelope,
                recover_close_context,
            )

            parent_id = _env("LANE2_PARENT_INSTRUCTION_ID")
            if close_context is None:
                if production:
                    try:
                        load_close_only_envelope(now=current)
                        grant_close = load_attended_close_grant(now=current)
                    except GrantError as error:
                        lines.append(f"CLOSE_DENIED {error.reason}")
                        lines.append("SUBMIT_CALLS=0")
                        return 2, lines
                    if grant_close.get("instruction_id") != instruction_id:
                        lines.append("CLOSE_DENIED RELEASE_INSTRUCTION_MISMATCH")
                        lines.append("SUBMIT_CALLS=0")
                        return 1, lines
                    grant_type = str(grant_close.get("order_type") or "LIMIT")
                    expected_type = "MARKET" if market_close else "LIMIT"
                    if grant_type != expected_type:
                        lines.append("CLOSE_DENIED ORDER_TYPE_REJECTED")
                        lines.append("SUBMIT_CALLS=0")
                        return 1, lines
                    parent_order = approved_test_order(
                        limit_price=Decimal("1"),
                        campaign_id=campaign_id,
                        account_id=account_id,
                        session_id=session_id,
                        instruction_id=parent_id,
                    )
                    reader_factory = (
                        open_reader
                        if callable(open_reader)
                        else production_open_connection
                    )
                    reader = reader_factory()
                    prior_ids = tuple(
                        prior_id.strip()
                        for prior_id in _env("LANE2_PRIOR_CLOSE_INSTRUCTION_IDS").split(",")
                        if prior_id.strip()
                    )
                    try:
                        close_context = recover_close_context(
                            ledger=ledger or IntegratedPaperLedger(),
                            reader=reader,
                            parent_order=parent_order,
                            close_order=order,
                            prior_close_orders=(),
                            attended=True,
                            amendment_ok=True,
                            attended_grant_ok=True,
                            prior_instruction_ids=prior_ids,
                        )
                    except GrantError as error:
                        lines.append(f"CLOSE_DENIED {error.reason}")
                        lines.append("SUBMIT_CALLS=0")
                        return 2, lines
                    finally:
                        closer = close if close is not None else production_close
                        if production:
                            closer(reader)  # type: ignore[operator]
                else:
                    lines.append("CLOSE_DENIED CLOSE_CONTEXT_REQUIRED")
                    lines.append("SUBMIT_CALLS=0")
                    return 1, lines
            if type(close_context) is not CloseContext:
                lines.append("CLOSE_DENIED CLOSE_CONTEXT_REQUIRED")
                lines.append("SUBMIT_CALLS=0")
                return 1, lines
            lines.append("CLOSE_ONLY_TRACK=ATTENDED")
    if production:
        try:
            day_count, campaign_count = production_admission_counts(order, observed_moment)
        except GrantError as error:
            lines.append(f"TWO_TRACK_DENIED {error.reason}")
            lines.append("SUBMIT_CALLS=0")
            return 2, lines
        lines.append(f"DAY_COUNT={day_count}")
        lines.append(f"CAMPAIGN_COUNT={campaign_count}")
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
            release_id="",
        )
    )
    lines.append("LIFECYCLE_ENTRY=invoke_operational_lifecycle")
    writer_factory = open_writer if callable(open_writer) else production_open_connection
    reader_factory = open_reader if callable(open_reader) else production_open_connection
    commit_factory = commit if callable(commit) else production_commit
    close_factory = close if callable(close) else (production_close if production else None)
    try:
        observe_order = None
        if synthetic is None:
            from swingtrade.alpaca_paper_broker_read import observe_client_order

            observe_order = observe_client_order
        result = invoke_operational_lifecycle(
            order,
            session,
            observed,
            ledger or IntegratedPaperLedger(),
            now=current,
            open_writer=writer_factory,
            open_reader=reader_factory,
            commit=commit_factory,
            close=close_factory,
            synthetic=synthetic,
            release_id=release_id,
            close_context=close_context,
            observe_order=observe_order,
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
    lines.extend(_certification_lines())
    if "SUBMIT_CALLS=1" in lines:
        lines.append("PAPER_DISPATCH_ATTEMPTED")
        if "LIFECYCLE=ACKNOWLEDGED" in lines or "LIFECYCLE=FILL" in lines:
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
    lines.extend(_certification_lines())
    if track == "B":
        lines.append("TEST_B_BLOCKED STATSEDGE_EXECUTABLE_HANDOFF_ABSENT")
        lines.append("TEST_B_TECHNICAL_READY_WAITING_AUTHENTIC_INSTRUCTION")
    else:
        lines.append("TEST_A_PREPARATION_ONLY")
        lines.append("TEST_A_OFFLINE_SOURCE_READY")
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
            if track not in {"A", "B", "C"}:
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
