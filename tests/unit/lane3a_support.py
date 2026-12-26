"""Synthetic Lane 3A fixtures. These are not authentic StatsEdge evidence."""

from __future__ import annotations

from datetime import UTC, datetime

from swingtrade.lane3a.broker_sim import MockPaperBroker
from swingtrade.lane3a.classification import TradeIdeaObservation
from swingtrade.lane3a.gate import enable_offline_test_workflow
from swingtrade.lane3a.store import InMemoryApprovalStore
from swingtrade.lane3a.transport import MockEmailTransport
from swingtrade.lane3a.workflow import WorkflowContext

DIGEST = "a" * 64
FINGERPRINT = "b" * 64
KEY = b"k" * 32
NOW = 1_798_000_000
EXPIRES = 1_798_100_000
CAMPAIGN = "LANE3A_OFFLINE_CAMPAIGN"
SENDER = "operator@example.invalid"
RECEIVED = datetime(2026, 12, 23, 15, 0, tzinfo=UTC)
VALID_UNTIL = "2026-12-23T20:00:00+00:00"


def observation(**overrides: object) -> TradeIdeaObservation:
    payload: dict[str, object] = {
        "source_instruction_id": "statsedge_idea_01",
        "source_content_digest": DIGEST,
        "source_fingerprint": FINGERPRINT,
        "source_received_at": RECEIVED,
        "source_signal_at": RECEIVED,
        "authenticated": True,
        "category": "NEW_ENTRY_CANDIDATE",
        "completeness": "INCOMPLETE",
        "instrument": "AAPL",
        "mentioned_symbols": ("AAPL",),
        "side": "BUY",
        "entry_text": "$10.00",
        "stop_text": "",
        "target_text": "",
        "timing_text": "",
        "quantity_text": "",
        "order_type_text": "",
        "time_in_force_text": "",
        "valid_until_text": "",
        "amendment": False,
        "cancellation": False,
        "historical": False,
        "quoted_or_forwarded": False,
        "duplicate": False,
        "malformed": False,
        "current": True,
        "expired": False,
        "conflicting_prices": False,
    }
    payload.update(overrides)
    return TradeIdeaObservation(**payload)  # type: ignore[arg-type]


def context(**overrides: object) -> WorkflowContext:
    enable_offline_test_workflow()
    payload: dict[str, object] = {
        "store": InMemoryApprovalStore(),
        "transport": MockEmailTransport(),
        "key": KEY,
        "campaign_id": CAMPAIGN,
        "authorized_senders": frozenset({SENDER}),
        "now": NOW,
        "expires_at": EXPIRES,
        "broker": MockPaperBroker(),
        "synthetic_authorization": True,
        "require_lane4_durability": False,
        "require_attended_confirmation": True,
    }
    payload.update(overrides)
    return WorkflowContext(**payload)  # type: ignore[arg-type]


def approval_body(prepared: object, **overrides: str) -> str:
    from swingtrade.lane3a.workflow import PreparedApproval

    if not isinstance(prepared, PreparedApproval):
        raise TypeError("prepared approval required")
    fields = {
        "REQUEST_ID": prepared.record.request_id,
        "SOURCE_INSTRUCTION_ID": prepared.idea.source_instruction_id,
        "SOURCE_CONTENT_DIGEST": prepared.idea.source_content_digest,
        "COMPLETION_REVISION": "1",
        "SYMBOL": "AAPL",
        "SIDE": "BUY",
        "ENTRY_LIMIT": "10.00",
        "STOP_LOSS": "9.00",
        "TARGET_1": "12.00",
        "QUANTITY": "1",
        "VALID_UNTIL": VALID_UNTIL,
        "DECISION": "APPROVE",
        "NONCE": prepared.nonce,
        "APPROVAL_TOKEN": prepared.token,
        "CAMPAIGN_ID": CAMPAIGN,
        "ORDER_TYPE": "LIMIT",
        "TIME_IN_FORCE": "DAY",
    }
    fields.update(overrides)
    return "\n".join(f"{key}={value}" for key, value in fields.items()) + "\n"


def confirm_instruction(prepared: object, ctx: object, instruction: object) -> None:
    from swingtrade.lane3a.workflow import (
        PreparedApproval,
        WorkflowContext,
        confirm_attended,
        expected_confirmation_token,
    )

    del instruction
    if not isinstance(prepared, PreparedApproval) or not isinstance(ctx, WorkflowContext):
        raise TypeError("prepared approval and context required")
    current = ctx.store.get(prepared.record.request_id)
    if current is None:
        raise TypeError("approval record required")
    digest = current.economics_digest
    confirm_attended(
        prepared.record.request_id,
        ctx,
        approved_economics_digest=digest,
        supplied_confirmation_token=expected_confirmation_token(prepared, ctx, digest),
    )
