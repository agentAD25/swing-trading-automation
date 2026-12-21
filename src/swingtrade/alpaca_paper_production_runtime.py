"""Unattended PAPER production runtime. Activation gates stay closed by default.

Synthetic substitution is engineering verification only. It is not production
functionality. LIVE is denied. Uncertain execution is never resubmitted.
"""

from __future__ import annotations

from datetime import UTC, datetime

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
        restart = classify_restart_state(
            consume_classes=[] if consume_classes is None else consume_classes,
            submission_state=submission_state,
            instruction_id=instruction.get("instruction_id", "direct_aapl_test_a"),
        )
        if restart != "RESTART_CLEAR":
            if restart == "UNCERTAIN_EXECUTION_NO_RETRY":
                reconcile_uncertain_submission(submission_state)
            raise GrantError(restart)
        require_order_entry_window(effective, now=current)
        readiness = evaluate_premarket_readiness(now=current, consume_classes=consume_classes)
        if readiness["status"] != "READY":
            raise GrantError("PREMARKET_READINESS_BLOCKED")
        load_runtime_delegated_signer()
        operational_order_gate()
        if not production_activation_effective():
            raise GrantError("UNATTENDED_RUNTIME_NOT_ACTIVATED")
        from swingtrade.alpaca_paper_campaign import renew_unattended_session

        renewed = renew_unattended_session()
        session = {"status": renewed, "window": session.get("window", "")}
        if instruction.get("activate_only") == "True":
            return {
                "status": "ACTIVATED",
                "reason": "UNATTENDED_RUNTIME_ACTIVATED",
                "submit_calls": 0,
                "prompts": 0,
                "session": renewed,
                "live": "DENIED",
                "production": True,
            }
        if instruction.get("instruction_id", "direct_aapl_test_a") == "direct_aapl_test_a":
            raise GrantError("HISTORICAL_TEST_A_QUARANTINED")
        from swingtrade.alpaca_paper_acceptance_cli import classify_operational_sitting

        code, lines = classify_operational_sitting()
        submitted = "SUBMIT_CALLS=1" in lines
        acknowledged = "LIFECYCLE=ACKNOWLEDGED" in lines or "LIFECYCLE=FILL" in lines
        return {
            "status": "SUBMITTED" if code == 0 and submitted and acknowledged else "BLOCKED",
            "reason": next(
                (
                    line.split("=", 1)[1]
                    for line in lines
                    if line.startswith("LIFECYCLE=")
                ),
                "UNATTENDED_DISPATCH_DENIED",
            ),
            "submit_calls": 1 if submitted else 0,
            "prompts": 0,
            "session": renewed,
            "live": "DENIED",
            "production": True,
        }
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


def load_runtime_delegated_signer() -> bytes:
    """Load the delegated signer from custody. Root authority stays denied."""

    from swingtrade.alpaca_paper_runtime_custody import read_delegated_signer_pem

    pem = read_delegated_signer_pem()
    if b"PRIVATE KEY" not in pem:
        raise GrantError("DELEGATED_SIGNER_MISMATCH")
    return pem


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
