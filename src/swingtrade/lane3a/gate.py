"""Feature gate. Source import, deploy, or merge does not enable the workflow."""

from __future__ import annotations

TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED = False
_OFFLINE_TEST_OVERRIDE = False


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
