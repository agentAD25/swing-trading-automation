"""Lane 3A operator trade-completion. Offline, non-executable by default.

Importing this package does not enable the email workflow, send mail, read
Gmail, write PostgreSQL, or submit a broker order.
"""

from swingtrade.lane3a.gate import (
    TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED,
    workflow_enabled,
)

__all__ = [
    "TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED",
    "workflow_enabled",
]
