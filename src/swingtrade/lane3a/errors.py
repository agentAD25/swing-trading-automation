"""Stable fail-closed error codes for Lane 3A. None of these is an order."""

from __future__ import annotations


class TradeCompletionRejected(Exception):
    """The completion, approval, or handoff step was refused."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)
