"""Test-owned acceptance invocation identity. Not an operational campaign.

Each acceptance process uses one invocation identity. Cooperating fixtures
share that identity so aggregate daily and campaign limits stay in scope.
Independent invocations receive distinct campaign and account namespaces.
Session or instruction randomization does not isolate those counters.
"""

from __future__ import annotations

import os
import re
from uuid import uuid4

INVOCATION_ENV = "SWINGTRADE_LANE2_ACCEPTANCE_INVOCATION"
_INVOCATION_RE = re.compile(r"^[a-z0-9]{8,32}$")
_PROCESS_INVOCATION: str | None = None
_OPERATIONAL_MARKERS = ("paper-campaign", "paper_campaign", "aapl_direct")


def acceptance_invocation_id() -> str:
    """Return the shared invocation identity for this acceptance process."""

    global _PROCESS_INVOCATION
    supplied = os.environ.get(INVOCATION_ENV, "").strip().lower()
    if supplied:
        if _INVOCATION_RE.fullmatch(supplied) is None:
            raise RuntimeError("ACCEPTANCE_INVOCATION_REJECTED")
        return supplied
    if _PROCESS_INVOCATION is None:
        _PROCESS_INVOCATION = uuid4().hex
    return _PROCESS_INVOCATION


def acceptance_campaign_id() -> str:
    """Return the test-owned campaign identity for this invocation."""

    campaign_id = f"lane2t_{acceptance_invocation_id()}"
    if any(marker in campaign_id for marker in _OPERATIONAL_MARKERS):
        raise RuntimeError("ACCEPTANCE_CAMPAIGN_COLLISION")
    return campaign_id


def acceptance_account_id() -> str:
    """Return the test-owned account identity for this invocation."""

    return f"lane2a_{acceptance_invocation_id()}"


def acceptance_session_id() -> str:
    """Return the test-owned session label. Session identity does not reset counters."""

    return f"lane2s_{acceptance_invocation_id()}"
