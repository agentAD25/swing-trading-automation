"""Lane 2-compatible projection of an approved instruction.

A valid approval is not a broker execution grant. Current Lane 2 consumers
admit only AAPL BUY 1 LIMIT DAY entry instructions.
"""

from __future__ import annotations

from decimal import Decimal

from swingtrade.alpaca_paper_lifecycle import ExecutableStatsEdgeInstruction
from swingtrade.alpaca_paper_order_sim import MAX_QTY, SYMBOL
from swingtrade.group4_email.signal_eligibility import FORWARD_HANDOFF_BANNER
from swingtrade.lane3a.decimals import canonical_decimal
from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.schema import CompletedInstruction
from swingtrade.lane3a.types import PAPER_HOST

COMPATIBILITY_MATRIX = (
    ("entry_buy_limit_day_aapl_one_share", "SUPPORTED_UNCHANGED"),
    ("stop_loss_price", "LANE2_OWNED_IMPLEMENTATION_REQUIRED"),
    ("take_profit_targets", "LANE2_OWNED_IMPLEMENTATION_REQUIRED"),
    ("multiple_targets", "LANE2_OWNED_IMPLEMENTATION_REQUIRED"),
    ("bracket_oco_lifecycle", "LANE2_OWNED_IMPLEMENTATION_REQUIRED"),
    ("partial_fills", "LANE2_OWNED_IMPLEMENTATION_REQUIRED"),
    ("time_based_closing", "LANE2_OWNED_IMPLEMENTATION_REQUIRED"),
    ("conditional_closing", "LANE2_OWNED_IMPLEMENTATION_REQUIRED"),
    ("sell_entry", "NEW_ECONOMIC_AUTHORIZATION_REQUIRED"),
    ("non_aapl_instrument", "NEW_ECONOMIC_AUTHORIZATION_REQUIRED"),
    ("quantity_other_than_one", "NEW_ECONOMIC_AUTHORIZATION_REQUIRED"),
    ("market_orders", "NEW_ECONOMIC_AUTHORIZATION_REQUIRED"),
    ("adapter_projection_to_executable_statsedge", "ADAPTER_REQUIRED"),
)


def render_forward_packet(
    instruction: CompletedInstruction, *, synthetic_authorization: bool
) -> str:
    """Render a Lane 2 packet. Production admission flags stay false by default."""

    executable = "True" if synthetic_authorization else "False"
    admission = "True" if synthetic_authorization else "False"
    submission = "True" if synthetic_authorization else "False"
    fields = {
        "authenticated": "True",
        "unauthenticated": "False",
        "incomplete": "False",
        "historical": "False",
        "current": "True",
        "amended": "False",
        "instrument": instruction.instrument,
        "side": instruction.side,
        "entry": canonical_decimal(instruction.entry_limit_price),
        "quantity": canonical_decimal(instruction.quantity),
        "order_type": instruction.entry_order_type,
        "time_in_force": instruction.time_in_force,
        "candidate_id": instruction.source_instruction_id,
        "content_digest": instruction.source_content_digest,
        "replay": "NEW",
        "economic_admission": admission,
        "broker_submission": submission,
        "executable": executable,
        "order_intent": "NONE",
        "stop_loss": canonical_decimal(instruction.stop_loss_price),
        "targets": ",".join(
            canonical_decimal(target.price) for target in instruction.take_profit_targets
        ),
        "schema_version": instruction.schema_version,
        "approval_request_id": instruction.approval_request_id,
        "host": PAPER_HOST,
    }
    lines = [FORWARD_HANDOFF_BANNER]
    lines.extend(f"{key}={value}" for key, value in fields.items())
    lines.append(FORWARD_HANDOFF_BANNER)
    return "\n".join(lines)


def project_executable_instruction(
    instruction: CompletedInstruction,
) -> ExecutableStatsEdgeInstruction:
    """Build the current Lane 2 structural object. Unsupported economics fail closed."""

    if instruction.instrument != SYMBOL:
        raise TradeCompletionRejected("CAMPAIGN_EXTENSION_REQUIRED")
    if instruction.side != "BUY":
        raise TradeCompletionRejected("SHORT_SALE_DENIED")
    if instruction.quantity != MAX_QTY:
        raise TradeCompletionRejected("QUANTITY_REJECTED")
    if instruction.entry_order_type != "LIMIT" or instruction.time_in_force != "DAY":
        raise TradeCompletionRejected("ORDER_TYPE_REJECTED")
    if instruction.host != PAPER_HOST:
        raise TradeCompletionRejected("HOST_DENIED")
    return ExecutableStatsEdgeInstruction(
        instruction_id=instruction.source_instruction_id,
        provenance_id=instruction.source_content_digest,
        authenticity="AUTHENTICATED",
        completeness="COMPLETE",
        current_validity="CURRENT",
        historical_replay=False,
        symbol=instruction.instrument,
        side=instruction.side,
        quantity=instruction.quantity,
        limit_price=instruction.entry_limit_price,
        order_type=instruction.entry_order_type,
        time_in_force=instruction.time_in_force,
        amendment_of=None,
        campaign_eligible=True,
    )


def lane2_supports_protection(instruction: CompletedInstruction) -> bool:
    """Stops and targets in an approval email are not broker-protected yet."""

    del instruction
    return False


def structural_entry_only(instruction: CompletedInstruction) -> dict[str, Decimal | str]:
    return {
        "symbol": instruction.instrument,
        "side": instruction.side,
        "quantity": instruction.quantity,
        "limit_price": instruction.entry_limit_price,
        "order_type": instruction.entry_order_type,
        "time_in_force": instruction.time_in_force,
        "stop_supported": "LANE2A_REQUIRED",
        "target_supported": "LANE2A_REQUIRED",
    }
