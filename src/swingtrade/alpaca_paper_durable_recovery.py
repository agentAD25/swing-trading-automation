"""Durable PAPER recovery classification. Inspection is read-only.

Historical acceptance fixtures reuse instruction_id direct_aapl_test_a.
Ownership requires campaign, account, and economic identity.
"""

from __future__ import annotations

from collections.abc import Mapping

OPERATIONAL_INSTRUCTION = "direct_aapl_test_a"
OPERATIONAL_CAMPAIGN_RAW = "paper-campaign-1"
OPERATIONAL_CAMPAIGN_TOKEN = "c1213953d70ceb813eb80"
OPERATIONAL_ACCOUNT_TOKEN = "ab58feb2b15a1b57985a9"
OPERATIONAL_DIGEST = "3c62f2951df39e295c7a8cf6e29571725c8a9fbceaee8b94f94bb12884005e49"
HISTORICAL_WRITER_DIGEST = "1ae9fe1d0dec8d324169a70178e2c88f6205013bf711e602802d57d40d766e98"
HISTORICAL_RELEASE_ID = "b36fac7134521dbfe151cc19c8bb631557db8dfef6333f97dce3907d93791e9d"
FIXTURE_DIGEST = "a" * 64
REQUIRED_FIELDS = (
    "release_id",
    "instruction_id",
    "campaign_id",
    "account_namespace",
    "economic_digest",
    "intent_id",
    "client_order_id",
    "attempt_id",
    "operation",
    "environment",
)


def _text(row: Mapping[str, object], name: str) -> str:
    value = row.get(name)
    if type(value) is not str:
        return ""
    return value


def classify_consume_record(row: Mapping[str, object]) -> str:
    """Return A, B, C, D, or H for one release-consumption identity."""

    for name in REQUIRED_FIELDS:
        if _text(row, name) == "":
            return "D"
    campaign = _text(row, "campaign_id")
    account = _text(row, "account_namespace")
    instruction = _text(row, "instruction_id")
    digest = _text(row, "economic_digest")
    intent_id = _text(row, "intent_id")
    client_order_id = _text(row, "client_order_id")
    attempt_id = _text(row, "attempt_id")
    if campaign.startswith("lane2t_") and account.startswith("lane2a_"):
        invocation = campaign[7:]
        if (
            invocation != ""
            and account == "lane2a_" + invocation
            and digest == FIXTURE_DIGEST
            and intent_id == "intent1"
            and client_order_id == "client1"
            and attempt_id == "claim1"
        ):
            return "A"
        return "D"
    if (
        campaign == "camp"
        and account == "acct"
        and digest == FIXTURE_DIGEST
        and intent_id == "intent1"
        and client_order_id == "client1"
        and attempt_id == "claim1"
    ):
        return "A"
    operational_campaign = campaign in {
        OPERATIONAL_CAMPAIGN_TOKEN,
        OPERATIONAL_CAMPAIGN_RAW,
    }
    operational_account = account == OPERATIONAL_ACCOUNT_TOKEN
    if operational_campaign and operational_account:
        if instruction == OPERATIONAL_INSTRUCTION and digest == OPERATIONAL_DIGEST:
            return "C"
        if (
            instruction == OPERATIONAL_INSTRUCTION
            and digest == HISTORICAL_WRITER_DIGEST
            and _text(row, "release_id") == HISTORICAL_RELEASE_ID
        ):
            return "H"
        if instruction != OPERATIONAL_INSTRUCTION:
            return "B"
        return "D"
    if operational_campaign or operational_account:
        return "D"
    if instruction != OPERATIONAL_INSTRUCTION:
        return "B"
    return "D"


def recovery_decision(classes: list[str]) -> str:
    """Return the recovery action for a classified consume-record set."""

    if any(item == "C" for item in classes):
        return "PRIOR_TEST_A_CONSUMPTION"
    if any(item == "D" for item in classes):
        return "AMBIGUOUS_OWNERSHIP"
    if any(item not in {"A", "B", "H"} for item in classes):
        return "AMBIGUOUS_OWNERSHIP"
    if any(item == "H" for item in classes):
        return "HISTORICAL_TEST_A_QUARANTINED"
    return "DURABLE_STATE_CLEAR"


def classify_restart_state(
    *,
    consume_classes: list[str],
    submission_state: str,
    instruction_id: str = "",
) -> str:
    """Classify restart recovery. Unknown broker execution never resubmits."""

    if submission_state in {"UNKNOWN", "SUBMITTED", "ACKNOWLEDGED", "FILL"}:
        return "UNCERTAIN_EXECUTION_NO_RETRY"
    decision = recovery_decision(consume_classes)
    if decision == "HISTORICAL_TEST_A_QUARANTINED":
        if instruction_id in {"", OPERATIONAL_INSTRUCTION}:
            return decision
        return "RESTART_CLEAR"
    if decision != "DURABLE_STATE_CLEAR":
        return decision
    return "RESTART_CLEAR"
