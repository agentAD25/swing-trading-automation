"""Unattended PAPER production runtime. Activation gates stay closed by default.

Synthetic substitution is engineering verification only. It is not production
functionality. LIVE is denied. Uncertain execution is never resubmitted.
"""

from __future__ import annotations

import json
import os
import sys
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import BinaryIO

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
LANE2A_PROTECTIVE_ROUTES_ENABLED = False
ACTIVATION_DECISION = "OPERATOR_LANE2_STANDING_PAPER_RUNTIME_AUTHORIZED"
ACTIVATION_CAMPAIGN_ID = "paper-campaign-1"
ACTIVATION_RUNTIME = "lane2-paper-standing"
CYCLE_ACTIVATE_ONLY = "ACTIVATE_ONLY_NO_SUBMISSION"
CYCLE_BLOCKED = "BLOCKED"
CYCLE_SUBMITTED = "SUBMITTED"
CYCLE_UNCERTAIN = "UNCERTAIN_NO_RETRY"
CYCLE_FILL_RECONCILED = "FILL_RECONCILED"
CYCLE_CONCURRENT = "CONCURRENT_CYCLE_BLOCKED"
CYCLE_CONTRADICTION = "CYCLE_STATUS_CONTRADICTION"
CYCLE_LOCK_NAME = "unattended-cycle.lock"
_UNCERTAIN_REASONS = frozenset(
    {
        "UNCERTAIN_EXECUTION_NO_RETRY",
        "BROKER_OUTCOME_UNKNOWN",
        "UNKNOWN_SUBMISSION",
    }
)
_SUBMITTED_REASONS = frozenset({"ACKNOWLEDGED", "FILL"})
_CYCLE_THREAD_LOCK = threading.Lock()


def _sha40(value: object) -> bool:
    return (
        type(value) is str
        and len(value) == 40
        and all(character in "0123456789abcdef" for character in value)
    )


def installed_source_identity() -> dict[str, str] | None:
    """Read the installed executable identity. Environment values are not used."""

    from swingtrade.alpaca_paper_m13_acceptance import checkout_identity

    identity = checkout_identity()
    commit = identity.get("commit", "")
    tree = identity.get("tree", "")
    if identity.get("status") != "VERIFIED":
        return None
    if not _sha40(commit) or not _sha40(tree):
        return None
    return {"commit": commit, "tree": tree}


def production_activation_effective() -> bool:
    """Production unattended submission stays closed until every gate passes.

    A prior source-bound activation record cannot authorize a different
    installed executable. ``PRODUCTION_ACTIVATION`` is never a grant.
    """

    identity = installed_source_identity()
    if identity is None:
        return False
    parsed = _load_unattended_activation_record()
    if parsed is None:
        return False
    commit = parsed.get("source_commit")
    tree = parsed.get("source_tree")
    runtime = parsed.get("runtime", ACTIVATION_RUNTIME)
    return (
        parsed.get("decision") == ACTIVATION_DECISION
        and parsed.get("campaign_id") == ACTIVATION_CAMPAIGN_ID
        and parsed.get("live") == "DENIED"
        and parsed.get("activated") is True
        and runtime == ACTIVATION_RUNTIME
        and _sha40(commit)
        and _sha40(tree)
        and commit == identity["commit"]
        and tree == identity["tree"]
    )


def _load_unattended_activation_record() -> dict[str, object] | None:
    try:
        from swingtrade.alpaca_paper_grant import program_data_directory

        path = (
            program_data_directory()
            / "swing-trading"
            / "lane2-paper-standing"
            / "unattended-activation.json"
        )
        if path.is_symlink() or not path.is_file():
            return None
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        return None
    if type(parsed) is not dict:
        return None
    return parsed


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
        from swingtrade.alpaca_paper_close_only import (
            refuse_unattended_market,
            refuse_unattended_sell,
        )

        refuse_unattended_sell(instruction.get("side", ""))
        refuse_unattended_market(instruction.get("order_type", "LIMIT"))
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
        from swingtrade.alpaca_paper_close_only import (
            refuse_unattended_market,
            refuse_unattended_sell,
        )

        refuse_unattended_sell(instruction.get("side", ""))
        refuse_unattended_market(instruction.get("order_type", "LIMIT"))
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


def _explicit_protection(
    instruction: dict[str, str],
) -> tuple[Decimal | None, Decimal | None]:
    """Use only explicitly supplied AAPL protection. Never invent economics."""

    stop_raw = instruction.get("stop_loss", instruction.get("stop_price", ""))
    target_raw = instruction.get(
        "take_profit", instruction.get("targets", instruction.get("take_profit_limit", ""))
    )
    stop_present = stop_raw not in {"", "NONE"}
    target_present = target_raw not in {"", "NONE"}
    if not stop_present and not target_present:
        return None, None
    if not stop_present or not target_present:
        raise GrantError("PROTECTION_INCOMPLETE")
    if "," in target_raw:
        raise GrantError("MULTIPLE_TARGETS_UNSUPPORTED")
    try:
        stop_price = Decimal(stop_raw)
        take_profit_limit = Decimal(target_raw)
    except (InvalidOperation, ValueError):
        raise GrantError("PROTECTION_INCOMPLETE") from None
    return stop_price, take_profit_limit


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
    from swingtrade.alpaca_paper_close_only import (
        refuse_unattended_market,
        refuse_unattended_sell,
    )

    refuse_unattended_sell(instruction.get("side", ""))
    refuse_unattended_market(instruction.get("order_type", "LIMIT"))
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
    stop_price, take_profit_limit = _explicit_protection(instruction)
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
        stop_price=stop_price,
        take_profit_limit=take_profit_limit,
        time_exit=instruction.get("time_exit") or None,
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
        observe_order=_observe_production_order,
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
    from swingtrade.alpaca_paper_close_only import (
        refuse_unattended_market,
        refuse_unattended_sell,
    )

    refuse_unattended_sell(instruction.get("side", ""))
    refuse_unattended_market(instruction.get("order_type", "LIMIT"))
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
        observe_order=_observe_production_order,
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
            if not isinstance(row, dict):
                raise GrantError("DURABLE_INSPECT_FAILED")
            if row.get("kind") == "paper_release_consume":
                classes.append(classify_consume_record(row))
            elif row.get("release_id") and row.get("instruction_id"):
                raise GrantError("DURABLE_INSPECT_FAILED")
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
    from swingtrade.alpaca_paper_close_only import (
        refuse_unattended_market,
        refuse_unattended_sell,
    )

    refuse_unattended_sell(instruction.get("side", ""))
    refuse_unattended_market(instruction.get("order_type", "LIMIT"))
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
        stop_price, take_profit_limit = _explicit_protection(instruction)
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
            stop_price=stop_price,
            take_profit_limit=take_profit_limit,
            time_exit=instruction.get("time_exit") or None,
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
        limit_price=canonical_decimal(price) if price is not None else "",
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


def _observe_production_order(broker_client_order_id: str) -> object:
    """Read one PAPER order by client identity. This does not submit."""

    from swingtrade.alpaca_paper_broker_read import BrokerReadError, observe_client_order

    try:
        return observe_client_order(broker_client_order_id)
    except BrokerReadError as error:
        raise GrantError(error.reason) from None


def reconcile_published_acknowledged_fill(
    *,
    now: datetime | None = None,
    observe_order: Callable[[str], object] | None = None,
) -> dict[str, object] | None:
    """Persist a later terminal fill for the published acknowledged instruction.

    This path never admits, never submits, and never rewrites acknowledgment
    evidence. Historical Test A stays quarantined.
    """

    current = datetime.now(UTC) if now is None else now
    from swingtrade.alpaca_paper_acceptance_cli import (
        production_close,
        production_commit,
        production_open_connection,
    )
    from swingtrade.alpaca_paper_campaign import authorize_campaign
    from swingtrade.alpaca_paper_historical_recovery import (
        list_unresolved_campaign_recoveries,
        recover_historical_instruction,
    )
    from swingtrade.alpaca_paper_lifecycle import (
        IntegratedPaperLedger,
        economic_identity,
        reconcile_acknowledged_fill,
    )
    from swingtrade.alpaca_paper_operational_release import (
        find_signed_release_for_instruction,
        load_published_release,
    )

    try:
        fields, release_id = load_published_release()
    except GrantError:
        fields, release_id = {}, ""
    instruction_id = str(fields.get("instruction_id", ""))
    if instruction_id == "direct_aapl_test_a":
        return None
    grant = authorize_campaign()
    ledger = IntegratedPaperLedger()
    reader = production_open_connection()
    historical = None
    try:
        if instruction_id:
            track = str(fields.get("track", "DIRECT_AAPL") or "DIRECT_AAPL")
            provenance = "direct_aapl" if track != "STATSEDGE" else ""
            try:
                historical = recover_historical_instruction(
                    ledger=ledger,
                    connection=reader,
                    instruction_id=instruction_id,
                    campaign_id=grant.grant_id,
                    account_id=grant.account_id,
                    track=track if track in {"DIRECT_AAPL", "STATSEDGE"} else "DIRECT_AAPL",
                    provenance_id=provenance or "direct_aapl",
                )
            except GrantError as error:
                if error.reason != "HISTORICAL_IDENTITY_MISSING":
                    raise
                historical = None
            if historical is not None:
                try:
                    release_qty = Decimal(str(fields.get("quantity", "1")))
                except (InvalidOperation, ValueError):
                    raise GrantError("QUANTITY_REJECTED") from None
                release_type = str(fields.get("order_type") or historical.intent.order_type).upper()
                if historical.intent.order_type == "market" or release_type == "MARKET":
                    if (
                        historical.intent.order_type != "market"
                        or historical.intent.limit_price is not None
                        or str(fields.get("limit_price") or "") != ""
                    ):
                        raise GrantError("LIMIT_PRICE_REJECTED")
                else:
                    try:
                        release_limit = Decimal(str(fields.get("limit_price", "")))
                    except (InvalidOperation, ValueError):
                        raise GrantError("LIMIT_PRICE_REJECTED") from None
                    if historical.intent.limit_price != release_limit:
                        raise GrantError("HISTORICAL_LIMIT_MISMATCH")
                if historical.intent.quantity != release_qty:
                    raise GrantError("QUANTITY_REJECTED")
                if str(fields.get("side", "")) not in {"", historical.intent.side}:
                    raise GrantError("BROKER_IDENTITY_CONFLICT")
                if str(fields.get("symbol", "")) not in {"", historical.intent.symbol}:
                    raise GrantError("UNSUPPORTED_SYMBOL")
                if str(fields.get("economic_digest", "")) not in {
                    "",
                    historical.economic_digest,
                    economic_identity(historical.order),
                }:
                    raise GrantError("RELEASE_ECONOMICS_MISMATCH")
        if historical is None:
            unresolved = list_unresolved_campaign_recoveries(
                ledger=ledger,
                connection=reader,
                campaign_id=grant.grant_id,
                account_id=grant.account_id,
            )
            if not unresolved:
                return None
            if len(unresolved) > 1:
                raise GrantError("RECONCILE_REQUIRED")
            historical = unresolved[0]
            archived = find_signed_release_for_instruction(historical.instruction_id)
            if archived is not None:
                release_id = archived[1]
    finally:
        production_close(reader)
    recovered = historical.recovered
    outcome = str(getattr(recovered, "outcome", "NONE"))
    if outcome not in {"ACKNOWLEDGED", "FILL"}:
        if outcome in {"UNKNOWN", "NONE"}:
            raise GrantError("RECONCILE_REQUIRED")
        return None
    observer = _observe_production_order if observe_order is None else observe_order
    seen: dict[str, object] = {}

    def _once(client_order_id: str) -> object:
        if "observation" not in seen:
            seen["observation"] = observer(client_order_id)
        return seen["observation"]

    result = reconcile_acknowledged_fill(
        historical.order,
        IntegratedPaperLedger(),
        now=current,
        open_writer=production_open_connection,
        open_reader=production_open_connection,
        commit=production_commit,
        observe_order=_once,
        close=production_close,
        digest=historical.digest,
    )
    filled_avg_price = ""
    observed = seen.get("observation")
    price = getattr(observed, "filled_avg_price", None) if observed is not None else None
    if price is not None:
        filled_avg_price = format(price, "f")
    return {
        "status": "FILL" if result.reason == "FILL" else "RECONCILE_REQUIRED",
        "reason": result.reason,
        "instruction_id": historical.instruction_id,
        "release_id": release_id or historical.release_id,
        "intent_id": result.intent_id,
        "submit_calls": 0,
        "filled_avg_price": filled_avg_price,
        "live": "DENIED",
        "production": True,
    }


def consume_published_lane2a_handoff(
    handoff: object | None = None,
    *,
    now: datetime | None = None,
) -> dict[str, object] | None:
    """Validate a published Lane 2A handoff. Protective routes stay denied."""

    if handoff is None:
        return None
    current = datetime.now(UTC) if now is None else now
    from swingtrade.lane2a.contract import ApprovedTradeHandoff
    from swingtrade.lane2a.errors import Lane2ARejected
    from swingtrade.lane2a.lifecycle import consume_approved_trade

    if not isinstance(handoff, ApprovedTradeHandoff):
        return {
            "status": "BLOCKED",
            "reason": "HANDOFF_REJECTED",
            "submit_calls": 0,
            "live": "DENIED",
        }
    try:
        consume_approved_trade(handoff, now=current)
    except Lane2ARejected as error:
        return {
            "status": "BLOCKED",
            "reason": error.reason,
            "submit_calls": 0,
            "live": "DENIED",
        }
    if (
        handoff.protection_requested() or handoff.time_rules
    ) and not LANE2A_PROTECTIVE_ROUTES_ENABLED:
        return {
            "status": "BLOCKED",
            "reason": "PROTECTIVE_ROUTES_DISABLED",
            "submit_calls": 0,
            "live": "DENIED",
        }
    return {
        "status": "HANDOFF_VALIDATED",
        "reason": "ENTRY_ONLY",
        "submit_calls": 0,
        "live": "DENIED",
        "instruction_id": handoff.source_instruction_id,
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


class UnattendedCycleLock:
    """Exclusive scheduled-cycle lock. A second invocation fails closed."""

    def __init__(self) -> None:
        self._handle: BinaryIO | None = None
        self._thread_locked = False

    def acquire(self) -> None:
        from swingtrade.alpaca_paper_grant import program_data_directory

        if not _CYCLE_THREAD_LOCK.acquire(blocking=False):
            raise GrantError("CONCURRENT_UNATTENDED_CYCLE")
        self._thread_locked = True
        try:
            directory = program_data_directory() / "swing-trading" / ACTIVATION_RUNTIME
            directory.mkdir(parents=True, exist_ok=True)
            path = directory / CYCLE_LOCK_NAME
            handle = path.open("a+b")
            handle.seek(0)
            if handle.tell() == 0 and os.fstat(handle.fileno()).st_size < 1:
                handle.write(b"\0")
                handle.flush()
                handle.seek(0)
            _lock_handle(handle, blocking=False)
        except GrantError:
            self.release()
            raise
        except OSError:
            self.release()
            raise GrantError("CONCURRENT_UNATTENDED_CYCLE") from None
        self._handle = handle

    def release(self) -> None:
        handle = self._handle
        self._handle = None
        try:
            if handle is not None:
                try:
                    handle.seek(0)
                    _unlock_handle(handle)
                except OSError:
                    pass
                handle.close()
        finally:
            if self._thread_locked:
                _CYCLE_THREAD_LOCK.release()
                self._thread_locked = False


def _lock_handle(handle: BinaryIO, *, blocking: bool) -> None:
    fileno = handle.fileno()
    if sys.platform == "win32":
        import msvcrt

        mode = msvcrt.LK_LOCK if blocking else msvcrt.LK_NBLCK
        msvcrt.locking(fileno, mode, 1)
        return
    import fcntl

    flags = fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB
    fcntl.flock(fileno, flags)


def _unlock_handle(handle: BinaryIO) -> None:
    fileno = handle.fileno()
    if sys.platform == "win32":
        import msvcrt

        msvcrt.locking(fileno, msvcrt.LK_UNLCK, 1)
        return
    import fcntl

    fcntl.flock(fileno, fcntl.LOCK_UN)


def classify_scheduled_cycle_outcome(
    *,
    activation: dict[str, object],
    discovery_error: str | None = None,
    discovered: dict[str, str] | None = None,
    consumed: dict[str, object] | None = None,
) -> tuple[str, dict[str, object]]:
    """Return one terminal cycle outcome. Activation is never order consumption."""

    if not _activated_without_submit(activation):
        return _activation_failure_outcome(activation)
    if discovery_error is not None:
        return (
            CYCLE_BLOCKED,
            {
                "status": "BLOCKED",
                "reason": discovery_error,
                "submit_calls": 0,
                "live": "DENIED",
            },
        )
    if discovered is None:
        return (CYCLE_ACTIVATE_ONLY, activation)
    if consumed is None:
        return (
            CYCLE_BLOCKED,
            {
                "status": "BLOCKED",
                "reason": "UNATTENDED_CONSUMPTION_ABSENT",
                "submit_calls": 0,
                "live": "DENIED",
            },
        )
    if _submitted_from_broker_evidence(consumed):
        return (CYCLE_SUBMITTED, consumed)
    reason = str(consumed.get("reason", ""))
    submits = consumed.get("submit_calls")
    if consumed.get("status") == "BLOCKED" and submits == 0:
        if reason in _UNCERTAIN_REASONS:
            return (CYCLE_UNCERTAIN, consumed)
        return (CYCLE_BLOCKED, consumed)
    uncertain_reason = reason if reason in _UNCERTAIN_REASONS else "UNCERTAIN_EXECUTION_NO_RETRY"
    return (
        CYCLE_UNCERTAIN,
        {
            "status": "BLOCKED",
            "reason": uncertain_reason,
            "submit_calls": 0,
            "live": "DENIED",
        },
    )


def emit_unattended_cycle_report(outcome: str, result: dict[str, object]) -> int:
    """Print one terminal cycle report. Exit code matches the outcome."""

    status = str(result.get("status", "BLOCKED"))
    reason = str(result.get("reason", "UNATTENDED_CYCLE_FAILED"))
    submits = result.get("submit_calls", 0)
    live = str(result.get("live", "DENIED"))
    if live != "DENIED":
        outcome = CYCLE_CONTRADICTION
        status = "BLOCKED"
        reason = "LIVE_DENIED"
        submits = 0
        live = "DENIED"
    exit_code = _cycle_exit_code(outcome)
    if not _outcome_matches_result(outcome, status, submits, exit_code):
        outcome = CYCLE_CONTRADICTION
        exit_code = 1
        if status == "SUBMITTED" and submits != 1:
            status = "BLOCKED"
            reason = "CYCLE_STATUS_CONTRADICTION"
            submits = 0
    print("UNATTENDED_CYCLE_OUTCOME=" + outcome)
    print("UNATTENDED_STATUS=" + status)
    print("UNATTENDED_REASON=" + reason)
    print("UNATTENDED_SUBMIT_CALLS=" + str(submits))
    print("LIVE=" + live)
    return exit_code


def _activated_without_submit(result: dict[str, object]) -> bool:
    return result.get("status") == "ACTIVATED" and result.get("submit_calls") == 0


def _submitted_from_broker_evidence(result: dict[str, object]) -> bool:
    return (
        result.get("status") == "SUBMITTED"
        and result.get("submit_calls") == 1
        and str(result.get("reason", "")) in _SUBMITTED_REASONS
    )


def _activation_failure_outcome(activation: dict[str, object]) -> tuple[str, dict[str, object]]:
    reason = str(activation.get("reason", ""))
    if reason in _UNCERTAIN_REASONS:
        return (CYCLE_UNCERTAIN, activation)
    return (CYCLE_BLOCKED, activation)


def _cycle_exit_code(outcome: str) -> int:
    if outcome in {CYCLE_ACTIVATE_ONLY, CYCLE_SUBMITTED, CYCLE_FILL_RECONCILED}:
        return 0
    return 1


def _outcome_matches_result(outcome: str, status: str, submits: object, exit_code: int) -> bool:
    if outcome == CYCLE_ACTIVATE_ONLY:
        return status == "ACTIVATED" and submits == 0 and exit_code == 0
    if outcome == CYCLE_SUBMITTED:
        return status == "SUBMITTED" and submits == 1 and exit_code == 0
    if outcome == CYCLE_FILL_RECONCILED:
        return status == "FILL" and submits == 0 and exit_code == 0
    if outcome == CYCLE_BLOCKED:
        return status == "BLOCKED" and submits == 0 and exit_code == 1
    if outcome == CYCLE_UNCERTAIN:
        return status != "SUBMITTED" and submits == 0 and exit_code == 1
    if outcome == CYCLE_CONCURRENT:
        return status == "BLOCKED" and submits == 0 and exit_code == 1
    return False


def run_scheduled_cycle() -> int:
    """Run one scheduled cycle and emit one terminal outcome."""

    activation = dispatch_production(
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
    if not _activated_without_submit(activation):
        outcome, terminal = classify_scheduled_cycle_outcome(activation=activation)
        return emit_unattended_cycle_report(outcome, terminal)
    try:
        fill = reconcile_published_acknowledged_fill()
    except GrantError as error:
        outcome, terminal = classify_scheduled_cycle_outcome(
            activation=activation,
            discovery_error=error.reason,
        )
        return emit_unattended_cycle_report(outcome, terminal)
    if fill is not None and fill.get("reason") == "RECONCILE_REQUIRED":
        return emit_unattended_cycle_report(
            CYCLE_UNCERTAIN,
            {
                "status": "BLOCKED",
                "reason": "RECONCILE_REQUIRED",
                "submit_calls": 0,
                "live": "DENIED",
            },
        )
    handoff = consume_published_lane2a_handoff()
    if handoff is not None and handoff.get("status") == "BLOCKED":
        return emit_unattended_cycle_report(
            CYCLE_BLOCKED,
            {
                "status": "BLOCKED",
                "reason": str(handoff.get("reason", "PROTECTIVE_ROUTES_DISABLED")),
                "submit_calls": 0,
                "live": "DENIED",
            },
        )
    try:
        discovered = discover_unattended_statsedge_instruction()
    except GrantError as error:
        outcome, terminal = classify_scheduled_cycle_outcome(
            activation=activation,
            discovery_error=error.reason,
        )
        return emit_unattended_cycle_report(outcome, terminal)
    if discovered is None:
        if fill is not None and fill.get("reason") == "FILL":
            return emit_unattended_cycle_report(
                CYCLE_FILL_RECONCILED,
                {
                    "status": "FILL",
                    "reason": "FILL",
                    "submit_calls": 0,
                    "live": "DENIED",
                },
            )
        outcome, terminal = classify_scheduled_cycle_outcome(
            activation=activation,
            discovered=None,
        )
        return emit_unattended_cycle_report(outcome, terminal)
    if fill is not None and fill.get("instruction_id") == discovered.get("instruction_id"):
        return emit_unattended_cycle_report(
            CYCLE_FILL_RECONCILED if fill.get("reason") == "FILL" else CYCLE_UNCERTAIN,
            {
                "status": "FILL" if fill.get("reason") == "FILL" else "BLOCKED",
                "reason": "FILL" if fill.get("reason") == "FILL" else "RECONCILE_REQUIRED",
                "submit_calls": 0,
                "live": "DENIED",
            },
        )
    consumed = dispatch_production(discovered)
    outcome, terminal = classify_scheduled_cycle_outcome(
        activation=activation,
        discovered=discovered,
        consumed=consumed,
    )
    return emit_unattended_cycle_report(outcome, terminal)


def main() -> int:
    """Scheduled unattended entry. Never submits historical Test A."""

    os.environ["LANE2_UNATTENDED_RUNTIME"] = "1"
    lock = UnattendedCycleLock()
    try:
        lock.acquire()
    except GrantError as error:
        outcome = (
            CYCLE_CONCURRENT
            if error.reason == "CONCURRENT_UNATTENDED_CYCLE"
            else CYCLE_BLOCKED
        )
        return emit_unattended_cycle_report(
            outcome,
            {
                "status": "BLOCKED",
                "reason": error.reason,
                "submit_calls": 0,
                "live": "DENIED",
            },
        )
    try:
        return run_scheduled_cycle()
    finally:
        lock.release()


if __name__ == "__main__":
    raise SystemExit(main())
