"""Bounded unattended PAPER runtime. Fail closed without standing authority.

Routine orders do not prompt. Uncertain execution is never resubmitted.
LIVE is denied. This module does not activate itself.
"""

from __future__ import annotations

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
) -> dict[str, object]:
    """Admit one instruction under standing policy. Default submit is refused."""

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
        instruction_authorized(
            effective,
            symbol=instruction.get("symbol", ""),
            side=instruction.get("side", ""),
            source=instruction.get("source", ""),
            quantity=instruction.get("quantity", ""),
            limit_price=instruction.get("limit_price", ""),
        )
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


def renew_runtime_session(policy: dict[str, object]) -> str:
    """Authorize session renewal only while standing policy remains effective."""

    if policy.get("revoked") is not False or policy.get("emergency_disable") is not False:
        raise GrantError("STANDING_AUTHORIZATION_REVOKED")
    return "RUNTIME_SESSION_RENEWAL_AUTHORIZED"
