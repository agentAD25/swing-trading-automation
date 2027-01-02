"""Feature gate. Source import, deploy, or merge does not enable the workflow."""

from __future__ import annotations

TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED = False
SIMPLIFIED_OPERATOR_REPLY_CONTRACT_ENABLED = False
_OFFLINE_TEST_OVERRIDE = False
_SIMPLIFIED_OFFLINE_OVERRIDE = False


def workflow_enabled() -> bool:
    """True only when the committed flag is true. Tests may inject an override."""

    return TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED or _OFFLINE_TEST_OVERRIDE


def enable_offline_test_workflow() -> None:
    """Permit deterministic offline tests. This is not a production grant."""

    global _OFFLINE_TEST_OVERRIDE
    _OFFLINE_TEST_OVERRIDE = True


def disable_offline_test_workflow() -> None:
    """Restore the default fail-closed gate after an offline test."""

    global _OFFLINE_TEST_OVERRIDE
    _OFFLINE_TEST_OVERRIDE = False
    disable_offline_simplified_reply()


def simplified_reply_enabled() -> bool:
    """True only after ADR-0024 acceptance. Tests may inject an override."""

    return SIMPLIFIED_OPERATOR_REPLY_CONTRACT_ENABLED or _SIMPLIFIED_OFFLINE_OVERRIDE


def enable_offline_simplified_reply() -> None:
    """Permit deterministic simplified-reply tests. This is not ADR acceptance."""

    global _SIMPLIFIED_OFFLINE_OVERRIDE
    _SIMPLIFIED_OFFLINE_OVERRIDE = True


def disable_offline_simplified_reply() -> None:
    """Restore the Proposed simplified-reply contract to fail-closed."""

    global _SIMPLIFIED_OFFLINE_OVERRIDE
    _SIMPLIFIED_OFFLINE_OVERRIDE = False
