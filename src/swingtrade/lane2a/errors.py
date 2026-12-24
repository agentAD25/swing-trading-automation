"""Lane 2A fail-closed reason codes."""

from __future__ import annotations

from swingtrade.alpaca_paper_grant import GrantError


class Lane2ARejected(GrantError):
    """Lane 2A refusal. Reason codes only."""
