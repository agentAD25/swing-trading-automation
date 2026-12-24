"""Stable Lane 4A rejection codes. Messages never include SQL or URLs."""

from __future__ import annotations


class TradeCompletionDurabilityRejected(Exception):
    """The value was refused before or without a durable change."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class TradeCompletionDurabilityConflict(Exception):
    """A durable identity already holds different content."""

    def __init__(self, code: str = "LEDGER_CONFLICT") -> None:
        super().__init__(code)
        self.code = code


class TradeCompletionDurabilityUnavailable(Exception):
    """The storage outcome is unknown. Callers must not infer success."""

    def __init__(self) -> None:
        super().__init__("LEDGER_UNAVAILABLE")
        self.code = "LEDGER_UNAVAILABLE"
