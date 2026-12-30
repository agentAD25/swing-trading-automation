"""Inspect campaign admission ceilings using the canonical Lane 4 contracts.

``OPERATOR_LANE4_NEW_EXPOSURE_ADMISSION_CEILING_OPTION_A`` is not issued.
``close_capacity_policy_accepted()`` remains false. Verified close-only
mutations fail closed until that policy is accepted. Counting still uses
the canonical writer admission ticks.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.engine import Connection

from swingtrade.execution_ledger import LedgerConflict, LedgerRejected, LedgerUnavailable
from swingtrade.execution_ledger_paper import AUTHORIZED_ENVIRONMENT, _scoped_admission_counts
from swingtrade.execution_ledger_paper_close import (
    CONTRACT_VERSION as CLOSE_CAPACITY_CONTRACT,
)
from swingtrade.execution_ledger_paper_close import (
    NEW_EXPOSURE_CAMPAIGN_CEILING,
    NEW_EXPOSURE_DAILY_CEILING,
    close_capacity_policy_accepted,
    recover_close_capacity,
)
from swingtrade.lane4a.errors import (
    TradeCompletionDurabilityConflict,
    TradeCompletionDurabilityRejected,
    TradeCompletionDurabilityUnavailable,
)
from swingtrade.lane4a.types import ADMISSION_CEILING, CAMPAIGN_CEILING

OPTION_A_TOKEN = "OPERATOR_LANE4_NEW_EXPOSURE_ADMISSION_CEILING_OPTION_A"
OPTION_A_ISSUED = False


@dataclass(frozen=True)
class ClosingCapacityView:
    daily_admissions: int
    campaign_admissions: int
    daily_ceiling: int
    campaign_ceiling: int
    option_a_issued: bool
    close_only_blocked_by_exhausted_entry_capacity: bool
    counting_rules_unchanged: bool
    close_capacity_contract: str
    policy_accepted: bool
    remaining_close_quantity: str | None
    reserved_close_quantity: str | None
    unresolved_exit_quantity: str | None
    authorizes_submission: bool


def inspect_closing_capacity(
    connection: Connection,
    *,
    campaign_id: str,
    account_namespace: str,
    daily_risk_id: str,
    parent_intent_id: str | None = None,
    parent_digest: str | None = None,
) -> ClosingCapacityView:
    try:
        daily, campaign = _scoped_admission_counts(
            connection,
            {
                "campaign_id": campaign_id,
                "account_namespace": account_namespace,
                "environment": AUTHORIZED_ENVIRONMENT,
                "daily_risk_id": daily_risk_id,
            },
        )
    except LedgerConflict:
        raise TradeCompletionDurabilityConflict("ADMISSION_CONFLICT") from None
    except LedgerRejected:
        raise TradeCompletionDurabilityRejected("ADMISSION_REJECTED") from None
    except LedgerUnavailable:
        raise TradeCompletionDurabilityUnavailable() from None
    remaining = None
    reserved = None
    unresolved = None
    if parent_intent_id is not None and parent_digest is not None:
        try:
            recovered = recover_close_capacity(connection, parent_intent_id, parent_digest)
        except LedgerConflict:
            raise TradeCompletionDurabilityConflict("CLOSE_CAPACITY_CONFLICT") from None
        except LedgerRejected:
            raise TradeCompletionDurabilityRejected("CLOSE_CAPACITY_REJECTED") from None
        except LedgerUnavailable:
            raise TradeCompletionDurabilityUnavailable() from None
        remaining = recovered.remaining_close_quantity
        reserved = recovered.reserved_quantity
        unresolved = recovered.unresolved_quantity
        daily = recovered.new_exposure_daily
        campaign = recovered.new_exposure_campaign
    exhausted = daily >= ADMISSION_CEILING or campaign >= CAMPAIGN_CEILING
    policy_accepted = close_capacity_policy_accepted()
    return ClosingCapacityView(
        daily_admissions=daily,
        campaign_admissions=campaign,
        daily_ceiling=NEW_EXPOSURE_DAILY_CEILING,
        campaign_ceiling=NEW_EXPOSURE_CAMPAIGN_CEILING,
        option_a_issued=OPTION_A_ISSUED or policy_accepted,
        close_only_blocked_by_exhausted_entry_capacity=exhausted and not policy_accepted,
        counting_rules_unchanged=True,
        close_capacity_contract=CLOSE_CAPACITY_CONTRACT,
        policy_accepted=policy_accepted,
        remaining_close_quantity=remaining,
        reserved_close_quantity=reserved,
        unresolved_exit_quantity=unresolved,
        authorizes_submission=False,
    )
