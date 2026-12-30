"""Bounded unattended PAPER runtime. Fail closed without standing authority.

Routine orders do not prompt. Uncertain execution is never resubmitted.
LIVE is denied. Production submission stays closed until activation gates pass.
"""

from __future__ import annotations

from datetime import UTC, datetime

from swingtrade.alpaca_paper_durable_recovery import classify_restart_state
from swingtrade.alpaca_paper_full_market_authorization import (
    renew_standing_session,
    require_order_entry_window,
    require_runtime_window,
)
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_premarket_readiness import evaluate_premarket_readiness
from swingtrade.alpaca_paper_standing_authorization import (
    instruction_authorized,
    load_standing_authorization,
)


def process_instruction(
    instruction: dict[str, str],
    *,
    policy: dict[str, object] | None = None,
    submit: object | None = None,
    now: datetime | None = None,
    consume_classes: list[str] | None = None,
    submission_state: str = "ABSENT",
    daily_count: int = 0,
    campaign_count: int = 0,
) -> dict[str, object]:
    """Admit one instruction under standing policy. Default submit is refused."""

    current = datetime.now(UTC) if now is None else now
    if policy is None:
        readiness = evaluate_premarket_readiness()
        if readiness["status"] != "READY":
            return {
                "status": "BLOCKED",
                "reason": "PREMARKET_READINESS_BLOCKED",
                "submit_calls": 0,
            }
        effective = load_standing_authorization()
    else:
        effective = policy
    try:
        require_runtime_window(effective, now=current)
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
        if instruction.get("live_endpoint") == "True":
            raise GrantError("LIVE_DENIED")
        restart = classify_restart_state(
            consume_classes=[] if consume_classes is None else consume_classes,
            submission_state=submission_state,
            instruction_id=instruction.get("instruction_id", ""),
        )
        if restart != "RESTART_CLEAR":
            raise GrantError(restart)
        max_day = effective.get("max_new_per_day")
        max_campaign = effective.get("max_new_campaign")
        if type(max_day) is int and daily_count >= max_day:
            raise GrantError("DAILY_CEILING_REJECTED")
        if type(max_campaign) is int and campaign_count >= max_campaign:
            raise GrantError("CAMPAIGN_CEILING_REJECTED")
        require_order_entry_window(effective, now=current)
    except GrantError as error:
        return {"status": "BLOCKED", "reason": error.reason, "submit_calls": 0}
    if instruction.get("uncertain") == "True":
        return {
            "status": "BLOCKED",
            "reason": "UNCERTAIN_EXECUTION_NO_RETRY",
            "submit_calls": 0,
        }
    if submit is None:
        return {
            "status": "BLOCKED",
            "reason": "UNATTENDED_RUNTIME_NOT_ACTIVATED",
            "submit_calls": 0,
        }
    if getattr(submit, "synthetic_boundary", False) is not True:
        return {
            "status": "BLOCKED",
            "reason": "SYNTHETIC_BOUNDARY_REQUIRED",
            "submit_calls": 0,
        }
    exchange = getattr(submit, "exchange", None)
    if not callable(exchange):
        return {
            "status": "BLOCKED",
            "reason": "SYNTHETIC_BOUNDARY_REQUIRED",
            "submit_calls": 0,
        }
    exchange(
        {
            "symbol": instruction["symbol"],
            "side": instruction["side"],
            "quantity": instruction["quantity"],
            "limit_price": instruction["limit_price"],
        }
    )
    return {"status": "SYNTHETIC_SUBMITTED", "reason": "SYNTHETIC", "submit_calls": 1}


def renew_runtime_session(
    policy: dict[str, object],
    *,
    now: datetime | None = None,
    session_started_at: datetime | None = None,
) -> str:
    """Authorize session renewal only while standing policy remains effective."""

    result = renew_standing_session(
        policy,
        now=now,
        session_started_at=session_started_at,
    )
    return result["status"]


def issue_operational_release(
    instruction: dict[str, str],
    *,
    policy: dict[str, object],
    now: datetime | None = None,
    delegated_ready: bool = False,
) -> dict[str, object]:
    """Prepare one operational release under standing authority. Does not submit."""

    current = datetime.now(UTC) if now is None else now
    try:
        require_order_entry_window(policy, now=current)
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
    except GrantError as error:
        return {"status": "BLOCKED", "reason": error.reason, "submit_calls": 0}
    if not delegated_ready:
        return {
            "status": "BLOCKED",
            "reason": "DELEGATED_SIGNER_UNAVAILABLE",
            "submit_calls": 0,
        }
    return {
        "status": "RELEASE_PREPARED",
        "reason": "STANDING_AUTHORIZATION_EFFECTIVE",
        "submit_calls": 0,
        "instruction_id": instruction.get("instruction_id", ""),
    }


def dispatch_production_cli(
    instruction: dict[str, str],
    *,
    policy: dict[str, object] | None = None,
    submit: object | None = None,
    now: datetime | None = None,
) -> dict[str, object]:
    """Dispatch one instruction. Production CLI remains closed without activation."""

    if submit is None:
        from swingtrade.alpaca_paper_production_runtime import dispatch_production

        return dispatch_production(instruction, policy=policy, now=now)
    return process_instruction(instruction, policy=policy, submit=submit, now=now)
