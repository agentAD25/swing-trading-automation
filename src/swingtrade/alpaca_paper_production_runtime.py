"""Unattended PAPER production runtime. Activation gates stay closed by default.

Synthetic substitution is engineering verification only. It is not production
functionality. LIVE is denied. Uncertain execution is never resubmitted.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation

from swingtrade.alpaca_paper_delegated_signer import (
    refuse_root_runtime_authority,
    sign_operational_release,
    verify_delegation,
)
from swingtrade.alpaca_paper_durable_recovery import classify_restart_state
from swingtrade.alpaca_paper_full_market_authorization import (
    renew_standing_session,
    require_order_entry_window,
    require_runtime_window,
)
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import operational_order_gate
from swingtrade.alpaca_paper_premarket_readiness import evaluate_premarket_readiness
from swingtrade.alpaca_paper_standing_authorization import (
    instruction_authorized,
    load_standing_authorization,
)
from swingtrade.alpaca_paper_unattended_runtime import process_instruction

PRODUCTION_ACTIVATION = False
ACTIVATION_DECISION = "OPERATOR_LANE2_STANDING_PAPER_RUNTIME_AUTHORIZED"


def production_activation_effective() -> bool:
    """Production unattended submission stays closed until every gate passes."""

    if PRODUCTION_ACTIVATION is True:
        return True
    try:
        from swingtrade.alpaca_paper_grant import program_data_directory

        path = (
            program_data_directory()
            / "swing-trading"
            / "lane2-paper-standing"
            / "unattended-activation.json"
        )
        if path.is_symlink() or not path.is_file():
            return False
        import json

        parsed = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        return False
    if type(parsed) is not dict:
        return False
    return (
        parsed.get("decision") == ACTIVATION_DECISION
        and parsed.get("campaign_id") == "paper-campaign-1"
        and parsed.get("live") == "DENIED"
        and parsed.get("activated") is True
    )


def run_runtime_cycle(
    instruction: dict[str, str],
    *,
    policy: dict[str, object],
    now: datetime | None = None,
    session_started_at: datetime | None = None,
    consume_classes: list[str] | None = None,
    submission_state: str = "ABSENT",
    daily_count: int = 0,
    campaign_count: int = 0,
    delegated_ready: bool = False,
    broker: object | None = None,
    ledger: object | None = None,
) -> dict[str, object]:
    """Run one unattended cycle. Production dispatch stays closed by default."""

    current = datetime.now(UTC) if now is None else now
    prompts = 0
    try:
        window = require_runtime_window(policy, now=current)
        session = renew_standing_session(
            policy,
            now=current,
            session_started_at=session_started_at,
        )
        instruction_authorized(
            policy,
            symbol=instruction.get("symbol", ""),
            side=instruction.get("side", ""),
            source=instruction.get("source", ""),
            quantity=instruction.get("quantity", ""),
            limit_price=instruction.get("limit_price", ""),
        )
        restart = classify_restart_state(
            consume_classes=[] if consume_classes is None else consume_classes,
            submission_state=submission_state,
            instruction_id=instruction.get("instruction_id", ""),
        )
        if restart != "RESTART_CLEAR":
            if restart == "UNCERTAIN_EXECUTION_NO_RETRY":
                reconcile_uncertain_submission(submission_state)
            raise GrantError(restart)
        if not delegated_ready:
            raise GrantError("DELEGATED_SIGNER_UNAVAILABLE")
        require_order_entry_window(policy, now=current)
    except GrantError as error:
        return {
            "status": "BLOCKED",
            "reason": error.reason,
            "submit_calls": 0,
            "prompts": prompts,
            "live": "DENIED",
        }

    admission = _admit(ledger, instruction, daily_count, campaign_count)
    if admission != "ADMITTED":
        return {
            "status": "BLOCKED",
            "reason": admission,
            "submit_calls": 0,
            "prompts": prompts,
            "live": "DENIED",
        }
    confirm = _confirm(ledger, instruction)
    if confirm != "CONFIRMED":
        return {
            "status": "BLOCKED",
            "reason": confirm,
            "submit_calls": 0,
            "prompts": prompts,
            "live": "DENIED",
        }
    attempt = _claim(ledger, instruction)
    if attempt != "EXCLUSIVE":
        return {
            "status": "BLOCKED",
            "reason": attempt,
            "submit_calls": 0,
            "prompts": prompts,
            "live": "DENIED",
        }
    consumed = _consume(ledger, instruction)
    if consumed != "RELEASE_CONSUMED":
        return {
            "status": "BLOCKED",
            "reason": consumed,
            "submit_calls": 0,
            "prompts": prompts,
            "live": "DENIED",
        }

    if broker is None or getattr(broker, "synthetic_boundary", False) is not True:
        if not production_activation_effective():
            return {
                "status": "BLOCKED",
                "reason": "UNATTENDED_RUNTIME_NOT_ACTIVATED",
                "submit_calls": 0,
                "prompts": prompts,
                "session": session["status"],
                "window": window,
                "live": "DENIED",
            }
        return {
            "status": "BLOCKED",
            "reason": "PRODUCTION_BROKER_BOUNDARY_REQUIRED",
            "submit_calls": 0,
            "prompts": prompts,
            "live": "DENIED",
        }

    result = process_instruction(
        instruction,
        policy=policy,
        submit=broker,
        now=current,
        consume_classes=consume_classes,
        submission_state=submission_state,
        daily_count=daily_count,
        campaign_count=campaign_count,
    )
    correlation = _correlate(ledger, instruction, result)
    return {
        "status": result["status"],
        "reason": result["reason"],
        "submit_calls": result["submit_calls"],
        "prompts": prompts,
        "session": session["status"],
        "window": window,
        "correlation": correlation,
        "live": "DENIED",
        "production": False,
    }


def dispatch_production(
    instruction: dict[str, str],
    *,
    policy: dict[str, object] | None = None,
    now: datetime | None = None,
    consume_classes: list[str] | None = None,
    submission_state: str = "ABSENT",
) -> dict[str, object]:
    """Dispatch one production instruction. Missing gates fail closed.

    This path never uses a synthetic broker. It never prompts. LIVE is denied.
    """

    current = datetime.now(UTC) if now is None else now
    try:
        refuse_live(instruction)
        effective = load_standing_authorization(now=current) if policy is None else policy
        require_runtime_window(effective, now=current)
        session = renew_standing_session(effective, now=current)
        instruction_authorized(
            effective,
            symbol=instruction.get("symbol", ""),
            side=instruction.get("side", ""),
            source=instruction.get("source", ""),
            quantity=instruction.get("quantity", ""),
            limit_price=instruction.get("limit_price", ""),
        )
        observed_classes = consume_classes
        if observed_classes is None and os.environ.get("LANE2_UNATTENDED_RUNTIME") == "1":
            observed_classes = inspect_durable_consume_classes()
        restart = classify_restart_state(
            consume_classes=[] if observed_classes is None else observed_classes,
            submission_state=submission_state,
            instruction_id=instruction.get("instruction_id", "direct_aapl_test_a"),
        )
        if restart != "RESTART_CLEAR":
            if restart == "UNCERTAIN_EXECUTION_NO_RETRY":
                reconcile_uncertain_submission(submission_state)
            raise GrantError(restart)
        activate_only = instruction.get("activate_only") == "True"
        if not activate_only:
            require_order_entry_window(effective, now=current)
        readiness = evaluate_premarket_readiness(now=current, consume_classes=observed_classes)
        if readiness["status"] != "READY":
            raise GrantError("PREMARKET_READINESS_BLOCKED")
        load_runtime_delegated_signer()
        operational_order_gate()
        if not production_activation_effective():
            raise GrantError("UNATTENDED_RUNTIME_NOT_ACTIVATED")
        from swingtrade.alpaca_paper_campaign import renew_unattended_session

        renewed = renew_unattended_session()
        session = {"status": renewed, "window": session.get("window", "")}
        if activate_only:
            return {
                "status": "ACTIVATED",
                "reason": "UNATTENDED_RUNTIME_ACTIVATED",
                "submit_calls": 0,
                "prompts": 0,
                "session": renewed,
                "live": "DENIED",
                "production": True,
            }
        os.environ["LANE2_UNATTENDED_RUNTIME"] = "1"
        if instruction.get("source") == "STATSEDGE":
            return classify_unattended_statsedge_sitting(
                instruction, now=current, session_status=renewed
            )
        return classify_unattended_sitting(instruction, now=current, session_status=renewed)
    except GrantError as error:
        return {
            "status": "BLOCKED",
            "reason": error.reason,
            "submit_calls": 0,
            "prompts": 0,
            "live": "DENIED",
            "production": True,
        }
    return {
        "status": "BLOCKED",
        "reason": "ORDER_DURABILITY_UNAVAILABLE",
        "submit_calls": 0,
        "prompts": 0,
        "session": session["status"],
        "live": "DENIED",
        "production": True,
    }


def classify_unattended_sitting(
    instruction: dict[str, str],
    *,
    now: datetime,
    session_status: str,
) -> dict[str, object]:
    """Run one unattended production sitting from the authorized instruction.

    This path does not use the attended Track A CLI. Historical Test A stays
    quarantined. Instruction selection remains bounded by standing policy.
    """

    instruction_id = instruction.get("instruction_id", "")
    if instruction_id in {"", "direct_aapl_test_a"}:
        raise GrantError("HISTORICAL_TEST_A_QUARANTINED")
    try:
        limit_price = Decimal(instruction.get("limit_price", ""))
        quantity = Decimal(instruction.get("quantity", ""))
    except (InvalidOperation, ValueError):
        raise GrantError("LIMIT_PRICE_REJECTED") from None
    from swingtrade.alpaca_paper_acceptance_cli import (
        production_admission_counts,
        production_close,
        production_commit,
        production_open_connection,
    )
    from swingtrade.alpaca_paper_campaign import (
        _session_start,
        authorize_campaign,
        publication_root,
        require_attended_session,
    )
    from swingtrade.alpaca_paper_lifecycle import (
        IntegratedPaperLedger,
        ObservationSet,
        SessionFacts,
        application_role_certified,
        approved_test_order,
        invoke_operational_lifecycle,
    )
    from swingtrade.alpaca_paper_m13_acceptance import checkout_identity
    from swingtrade.alpaca_paper_operational_observations import (
        collect_operational_observations,
    )
    from swingtrade.alpaca_paper_operational_release import load_published_release

    identity = checkout_identity()
    if identity["status"] != "VERIFIED":
        raise GrantError("CHECKOUT_UNVERIFIED")
    grant = authorize_campaign()
    operational_order_gate()
    started = _session_start(publication_root())
    require_attended_session(started, now)
    fields, release_id = load_published_release()
    if fields.get("instruction_id") != instruction_id:
        raise GrantError("RELEASE_INSTRUCTION_MISMATCH")
    if fields.get("commit") != identity["commit"] or fields.get("tree") != identity["tree"]:
        raise GrantError("SOURCE_INTEGRITY_MISMATCH")
    order = approved_test_order(
        limit_price=limit_price,
        campaign_id=grant.grant_id,
        account_id=grant.account_id,
        session_id=started.strftime("%Y-%m-%dT%H:%M:%SZ"),
        symbol=instruction.get("symbol", ""),
        side=instruction.get("side", ""),
        quantity=quantity,
        instruction_id=instruction_id,
        provenance_id="direct_aapl",
    )
    day_count, campaign_count = production_admission_counts(order, now)
    observed_live = collect_operational_observations(
        day_count=day_count,
        campaign_count=campaign_count,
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
        clock_open=observed_live.clock_open,
        asset_tradable=observed_live.asset_tradable,
        position=observed_live.position,
        open_orders=observed_live.open_orders,
        day_count=day_count,
        campaign_count=campaign_count,
        observed_at=observed_live.observed_at,
    )
    result = invoke_operational_lifecycle(
        order,
        session,
        observed,
        IntegratedPaperLedger(),
        now=now,
        open_writer=production_open_connection,
        open_reader=production_open_connection,
        commit=production_commit,
        close=production_close,
        release_id=release_id,
    )
    submitted = result.submit_calls == 1
    acknowledged = result.reason in {"ACKNOWLEDGED", "FILL"}
    return {
        "status": "SUBMITTED" if submitted and acknowledged else "BLOCKED",
        "reason": result.reason,
        "submit_calls": result.submit_calls,
        "prompts": 0,
        "session": session_status,
        "live": "DENIED",
        "production": True,
    }


def discover_unattended_statsedge_instruction() -> dict[str, str] | None:
    """Discover one authentic published StatsEdge instruction. Never polls Gmail."""

    from swingtrade.alpaca_paper_statsedge_consumer import load_statsedge_for_public_cli

    loaded = load_statsedge_for_public_cli()
    if loaded is None:
        return None
    return {
        "symbol": loaded.symbol,
        "side": loaded.side,
        "source": "STATSEDGE",
        "quantity": format(loaded.quantity, "f"),
        "limit_price": format(loaded.limit_price, "f"),
        "host": "paper-api.alpaca.markets",
        "instruction_id": loaded.instruction_id,
        "activate_only": "False",
    }


def classify_unattended_statsedge_sitting(
    instruction: dict[str, str],
    *,
    now: datetime,
    session_status: str,
) -> dict[str, object]:
    """Run one unattended StatsEdge sitting from the published authentic handoff.

    Research records stay ineligible. Historical Test A stays quarantined.
    Missing grant, release, or identity match fails closed.
    """

    instruction_id = instruction.get("instruction_id", "")
    if instruction_id in {"", "direct_aapl_test_a"}:
        raise GrantError("HISTORICAL_TEST_A_QUARANTINED")
    from swingtrade.alpaca_paper_acceptance_cli import (
        production_admission_counts,
        production_close,
        production_commit,
        production_open_connection,
    )
    from swingtrade.alpaca_paper_campaign import (
        _session_start,
        authorize_campaign,
        publication_root,
        require_attended_session,
    )
    from swingtrade.alpaca_paper_lifecycle import (
        IntegratedPaperLedger,
        ObservationSet,
        SessionFacts,
        application_role_certified,
        consume_executable_statsedge,
        invoke_operational_lifecycle,
    )
    from swingtrade.alpaca_paper_m13_acceptance import checkout_identity
    from swingtrade.alpaca_paper_operational_observations import (
        collect_operational_observations,
    )
    from swingtrade.alpaca_paper_operational_release import load_published_release
    from swingtrade.alpaca_paper_statsedge_consumer import load_statsedge_for_public_cli

    identity = checkout_identity()
    if identity["status"] != "VERIFIED":
        raise GrantError("CHECKOUT_UNVERIFIED")
    grant = authorize_campaign()
    operational_order_gate()
    started = _session_start(publication_root())
    require_attended_session(started, now)
    loaded = load_statsedge_for_public_cli()
    if loaded is None:
        raise GrantError("STATSEDGE_EXECUTABLE_HANDOFF_ABSENT")
    if loaded.instruction_id != instruction_id:
        raise GrantError("RELEASE_INSTRUCTION_MISMATCH")
    order = consume_executable_statsedge(
        loaded,
        campaign_id=grant.grant_id,
        account_id=grant.account_id,
        session_id=started.strftime("%Y-%m-%dT%H:%M:%SZ"),
    )
    try:
        fields, release_id = load_published_release()
    except GrantError:
        issue_unattended_operational_release(instruction)
        fields, release_id = load_published_release()
    if fields.get("instruction_id") != instruction_id:
        issue_unattended_operational_release(instruction)
        fields, release_id = load_published_release()
    if fields.get("instruction_id") != instruction_id:
        raise GrantError("RELEASE_INSTRUCTION_MISMATCH")
    if fields.get("commit") != identity["commit"] or fields.get("tree") != identity["tree"]:
        raise GrantError("SOURCE_INTEGRITY_MISMATCH")
    if fields.get("track") not in {"STATSEDGE", "B"}:
        raise GrantError("TRACK_SELECTION_REQUIRED")
    day_count, campaign_count = production_admission_counts(order, now)
    observed_live = collect_operational_observations(
        day_count=day_count,
        campaign_count=campaign_count,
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
        clock_open=observed_live.clock_open,
        asset_tradable=observed_live.asset_tradable,
        position=observed_live.position,
        open_orders=observed_live.open_orders,
        day_count=day_count,
        campaign_count=campaign_count,
        observed_at=observed_live.observed_at,
    )
    result = invoke_operational_lifecycle(
        order,
        session,
        observed,
        IntegratedPaperLedger(),
        now=now,
        open_writer=production_open_connection,
        open_reader=production_open_connection,
        commit=production_commit,
        close=production_close,
        release_id=release_id,
    )
    submitted = result.submit_calls == 1
    acknowledged = result.reason in {"ACKNOWLEDGED", "FILL"}
    return {
        "status": "SUBMITTED" if submitted and acknowledged else "BLOCKED",
        "reason": result.reason,
        "submit_calls": result.submit_calls,
        "prompts": 0,
        "session": session_status,
        "live": "DENIED",
        "production": True,
    }


def inspect_durable_consume_classes() -> list[str]:
    """Read durable consume identities. Inspection never rewrites records."""

    from sqlalchemy import text

    from swingtrade.alpaca_paper_durable_recovery import classify_consume_record
    from swingtrade.alpaca_paper_runtime_db import (
        close_runtime_application_connection,
        open_runtime_application_connection,
    )

    connection: object | None = None
    try:
        connection = open_runtime_application_connection()
        execute = getattr(connection, "execute", None)
        if not callable(execute):
            raise GrantError("DURABLE_INSPECT_FAILED")
        rows = execute(text("SELECT canonical_result FROM idempotency_records")).scalars().all()
        classes: list[str] = []
        for row in rows:
            if isinstance(row, dict) and row.get("kind") == "paper_release_consume":
                classes.append(classify_consume_record(row))
        rollback = getattr(connection, "rollback", None)
        if callable(rollback):
            rollback()
        return classes
    except GrantError:
        raise
    except Exception:
        raise GrantError("DURABLE_INSPECT_FAILED") from None
    finally:
        if connection is not None:
            close_runtime_application_connection(connection)


def load_runtime_delegated_signer() -> bytes:
    """Load the delegated signer from custody. Root authority stays denied."""

    from swingtrade.alpaca_paper_runtime_custody import read_delegated_signer_pem

    pem = read_delegated_signer_pem()
    if b"PRIVATE KEY" not in pem:
        raise GrantError("DELEGATED_SIGNER_MISMATCH")
    return pem


def issue_unattended_operational_release(
    instruction: dict[str, str],
    *,
    destination: object | None = None,
) -> str:
    """Issue one delegated operational release. Root signing stays denied."""

    instruction_id = instruction.get("instruction_id", "")
    if instruction_id in {"", "direct_aapl_test_a"}:
        raise GrantError("HISTORICAL_TEST_A_QUARANTINED")
    from pathlib import Path

    from swingtrade.alpaca_paper_campaign import (
        _session_start,
        authorize_campaign,
        publication_root,
    )
    from swingtrade.alpaca_paper_lifecycle import (
        approved_test_order,
        consume_executable_statsedge,
        economic_identity,
    )
    from swingtrade.alpaca_paper_operational_release import (
        MAX_RELEASE_HOURS,
        prepare_release_fields,
        release_directory,
        write_delegated_signed_release,
    )
    from swingtrade.persistence import canonical_decimal

    grant = authorize_campaign()
    started = _session_start(publication_root())
    session_id = started.strftime("%Y-%m-%dT%H:%M:%SZ")
    source = instruction.get("source", "DIRECT_AAPL")
    if source == "STATSEDGE":
        from swingtrade.alpaca_paper_statsedge_consumer import load_statsedge_for_public_cli

        loaded = load_statsedge_for_public_cli()
        if loaded is None:
            raise GrantError("STATSEDGE_EXECUTABLE_HANDOFF_ABSENT")
        if loaded.instruction_id != instruction_id:
            raise GrantError("RELEASE_INSTRUCTION_MISMATCH")
        order = consume_executable_statsedge(
            loaded,
            campaign_id=grant.grant_id,
            account_id=grant.account_id,
            session_id=session_id,
        )
        price = order.limit_price
        quantity = order.quantity
        track = "STATSEDGE"
        symbol = order.symbol
        side = order.side
    else:
        try:
            price = Decimal(instruction.get("limit_price", ""))
            quantity = Decimal(instruction.get("quantity", ""))
        except (InvalidOperation, ValueError):
            raise GrantError("LIMIT_PRICE_REJECTED") from None
        order = approved_test_order(
            limit_price=price,
            campaign_id=grant.grant_id,
            account_id=grant.account_id,
            session_id=session_id,
            symbol=instruction.get("symbol", ""),
            side=instruction.get("side", ""),
            quantity=quantity,
            instruction_id=instruction_id,
            provenance_id="direct_aapl",
        )
        track = "DIRECT_AAPL"
        symbol = instruction.get("symbol", "")
        side = instruction.get("side", "")
    fields = prepare_release_fields(
        account_id=grant.account_id,
        campaign_id=grant.grant_id,
        instruction_id=instruction_id,
        economic_digest=economic_identity(order),
        quantity=canonical_decimal(quantity),
        limit_price=canonical_decimal(price),
        order_type="LIMIT",
        time_in_force="DAY",
        symbol=symbol,
        side=side,
        session_started_at=session_id,
        expires_at=(started + timedelta(hours=MAX_RELEASE_HOURS)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        revocation_generation=grant.generation,
        track=track,
    )
    target = release_directory() if destination is None else Path(str(destination))
    return write_delegated_signed_release(fields, target)


def issue_delegated_release(
    payload: bytes,
    *,
    delegated_key: object,
    delegation: dict[str, object],
    root_public: object,
) -> bytes:
    """Sign one operational release with the delegated key only."""

    verify_delegation(delegation, root_public)  # type: ignore[arg-type]
    return sign_operational_release(
        delegated_key,  # type: ignore[arg-type]
        payload,
        delegation,
        root_public,  # type: ignore[arg-type]
    )


def reconcile_uncertain_submission(submission_state: str) -> dict[str, object]:
    """Reconcile an uncertain submission. Never resubmit."""

    return {
        "status": "RECONCILE_REQUIRED",
        "reason": "UNCERTAIN_EXECUTION_NO_RETRY",
        "submission_state": submission_state,
        "submit_calls": 0,
        "resubmit": False,
        "live": "DENIED",
    }


def refuse_live(instruction: dict[str, str]) -> None:
    """Refuse any LIVE endpoint marker."""

    if instruction.get("live_endpoint") == "True":
        raise GrantError("LIVE_DENIED")
    host = instruction.get("host", "")
    if host not in {"", "paper-api.alpaca.markets"}:
        raise GrantError("LIVE_DENIED")


def deny_root_runtime_signing() -> None:
    """The production runtime never receives unrestricted root signing authority."""

    refuse_root_runtime_authority()


def _admit(
    ledger: object | None,
    instruction: dict[str, str],
    daily_count: int,
    campaign_count: int,
) -> str:
    if ledger is None:
        return "ADMITTED"
    admit = getattr(ledger, "admit", None)
    if not callable(admit):
        return "DURABLE_ADMISSION_UNAVAILABLE"
    return str(admit(instruction, daily_count, campaign_count))


def _confirm(ledger: object | None, instruction: dict[str, str]) -> str:
    if ledger is None:
        return "CONFIRMED"
    confirm = getattr(ledger, "confirm", None)
    if not callable(confirm):
        return "INDEPENDENT_CONFIRMATION_UNAVAILABLE"
    return str(confirm(instruction))


def _claim(ledger: object | None, instruction: dict[str, str]) -> str:
    if ledger is None:
        return "EXCLUSIVE"
    claim = getattr(ledger, "claim", None)
    if not callable(claim):
        return "EXCLUSIVE_ATTEMPT_UNAVAILABLE"
    return str(claim(instruction))


def _consume(ledger: object | None, instruction: dict[str, str]) -> str:
    if ledger is None:
        return "RELEASE_CONSUMED"
    consume = getattr(ledger, "consume", None)
    if not callable(consume):
        return "RELEASE_CONSUMPTION_UNAVAILABLE"
    return str(consume(instruction))


def _correlate(
    ledger: object | None,
    instruction: dict[str, str],
    result: dict[str, object],
) -> str:
    if ledger is None:
        return "CORRELATION_NOT_RECORDED"
    correlate = getattr(ledger, "correlate", None)
    if not callable(correlate):
        return "CORRELATION_UNAVAILABLE"
    return str(correlate(instruction, result))


def main() -> int:
    """Scheduled unattended entry. Never submits historical Test A."""

    os.environ["LANE2_UNATTENDED_RUNTIME"] = "1"
    result = dispatch_production(
        {
            "symbol": "AAPL",
            "side": "BUY",
            "source": "DIRECT_AAPL",
            "quantity": "1",
            "limit_price": "338",
            "host": "paper-api.alpaca.markets",
            "instruction_id": "unattended_activate_only",
            "activate_only": "True",
        }
    )
    print("UNATTENDED_STATUS=" + str(result.get("status")))
    print("UNATTENDED_REASON=" + str(result.get("reason")))
    print("UNATTENDED_SUBMIT_CALLS=" + str(result.get("submit_calls")))
    print("LIVE=DENIED")
    activated = result.get("status") == "ACTIVATED" and result.get("submit_calls") == 0
    if not activated:
        return 1
    try:
        discovered = discover_unattended_statsedge_instruction()
    except GrantError as error:
        print("UNATTENDED_STATUS=BLOCKED")
        print("UNATTENDED_REASON=" + error.reason)
        print("UNATTENDED_SUBMIT_CALLS=0")
        print("LIVE=DENIED")
        return 1
    if discovered is None:
        return 0
    consumed = dispatch_production(discovered)
    print("UNATTENDED_STATUS=" + str(consumed.get("status")))
    print("UNATTENDED_REASON=" + str(consumed.get("reason")))
    print("UNATTENDED_SUBMIT_CALLS=" + str(consumed.get("submit_calls")))
    print("LIVE=DENIED")
    submitted = consumed.get("status") == "SUBMITTED" and consumed.get("submit_calls") == 1
    blocked_clear = consumed.get("status") == "BLOCKED" and consumed.get("submit_calls") == 0
    if submitted:
        return 0
    if blocked_clear:
        return 1
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
