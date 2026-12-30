"""Inspect campaign admission ceilings without changing counting rules.

``OPERATOR_LANE4_NEW_EXPOSURE_ADMISSION_CEILING_OPTION_A`` is not issued.
Verified close-only actions still consume the accepted 3/day and 8/campaign
limits because ``_scoped_admission_counts`` counts every admission.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.engine import Connection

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


def inspect_closing_capacity(
    connection: Connection,
    *,
    campaign_id: str,
    account_namespace: str,
    daily_risk_id: str,
) -> ClosingCapacityView:
    daily = 0
    campaign = 0
    rows = connection.execute(
        text(
            "SELECT canonical_intent FROM order_intents "
            "WHERE canonical_intent ->> 'campaign_id' = :campaign"
        ),
        {"campaign": campaign_id},
    ).mappings().all()
    for row in rows:
        payload = row["canonical_intent"]
        if payload.get("account_namespace") != account_namespace:
            continue
        campaign += 1
        if payload.get("daily_risk_id") == daily_risk_id:
            daily += 1
    exhausted = daily >= ADMISSION_CEILING or campaign >= CAMPAIGN_CEILING
    return ClosingCapacityView(
        daily_admissions=daily,
        campaign_admissions=campaign,
        daily_ceiling=ADMISSION_CEILING,
        campaign_ceiling=CAMPAIGN_CEILING,
        option_a_issued=OPTION_A_ISSUED,
        close_only_blocked_by_exhausted_entry_capacity=exhausted,
        counting_rules_unchanged=True,
    )
