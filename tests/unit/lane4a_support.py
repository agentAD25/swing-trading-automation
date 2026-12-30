"""Sanitized Lane 4A fixtures. No mailbox, credential, or broker material."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from swingtrade.lane4a.admission import OperationalGrant
from swingtrade.lane4a.schema import EconomicRevision, ProfitTarget, TimeRule, freeze_revision
from swingtrade.lane4a.types import FieldProvenance, TimeRuleKind

DIGEST_A = "aa" * 32
DIGEST_B = "bb" * 32
FINGERPRINT = "cc" * 32
BINDING = "ab" * 32
ACCOUNT = "cd" * 32
NOW = datetime(2026, 12, 24, 15, 0, tzinfo=UTC)
EXPIRES = NOW + timedelta(hours=4)


def grant(**overrides: object) -> OperationalGrant:
    values: dict[str, object] = {
        "campaign_id": "campaign_paper_001",
        "campaign_binding": BINDING,
        "account_namespace": "account_synthetic",
        "account_binding": ACCOUNT,
        "environment": "alpaca_paper",
        "host": "paper-api.alpaca.markets",
        "session_id": "session_paper_001",
        "daily_risk_id": "risk_paper_000001",
    }
    values.update(overrides)
    return OperationalGrant(**values)  # type: ignore[arg-type]


def revision(**overrides: object) -> EconomicRevision:
    values: dict[str, object] = {
        "source_instruction_id": "idea_aapl_0001",
        "source_content_digest": DIGEST_A,
        "source_fingerprint": FINGERPRINT,
        "approval_request_id": "apr_lane4a_0001",
        "completion_revision": 1,
        "instrument": "AAPL",
        "side": "BUY",
        "quantity": Decimal("1"),
        "entry_order_type": "LIMIT",
        "entry_limit_price": Decimal("190.50"),
        "time_in_force": "DAY",
        "entry_valid_until": EXPIRES,
        "stop_loss_price": None,
        "stop_trigger_type": "NONE",
        "targets": (),
        "time_rules": (),
        "campaign_id": "campaign_paper_001",
        "approval_identity": "attended_confirm_0001",
        "approval_expiration": EXPIRES,
        "timezone": "America/New_York",
        "calendar": "XNYS",
        "field_provenance": (
            ("instrument", "STATSEDGE_SOURCE"),
            ("side", "STATSEDGE_SOURCE"),
            ("quantity", "OPERATOR_SUPPLIED"),
            ("entry_order_type", "OPERATOR_SUPPLIED"),
            ("entry_limit_price", "OPERATOR_SUPPLIED"),
            ("time_in_force", "OPERATOR_SUPPLIED"),
        ),
    }
    values.update(overrides)
    return freeze_revision(**values)  # type: ignore[arg-type]


def protected_revision(**overrides: object) -> EconomicRevision:
    values: dict[str, object] = {
        "stop_loss_price": Decimal("185.00"),
        "stop_trigger_type": "STOP",
        "targets": (
            ProfitTarget(
                price=Decimal("198.00"),
                quantity=Decimal("1"),
                percent=None,
                provenance=FieldProvenance.OPERATOR_SUPPLIED,
            ),
        ),
    }
    values.update(overrides)
    return revision(**values)


def timed_revision(**overrides: object) -> EconomicRevision:
    values: dict[str, object] = {
        "stop_loss_price": Decimal("185.00"),
        "stop_trigger_type": "STOP",
        "targets": (
            ProfitTarget(
                price=Decimal("198.00"),
                quantity=Decimal("1"),
                percent=None,
                provenance=FieldProvenance.OPERATOR_SUPPLIED,
            ),
        ),
        "time_rules": (
            TimeRule(
                kind=TimeRuleKind.CLOSE_AT_SESSION_END,
                instant=None,
                session_date="2026-12-24",
                condition=None,
                provenance=FieldProvenance.OPERATOR_SUPPLIED,
            ),
        ),
    }
    values.update(overrides)
    return revision(**values)
