"""Decimal-safe economic parsing. Binary floats are refused."""

from __future__ import annotations

from decimal import Decimal

from swingtrade.domain import DomainValidationError, decimal_value
from swingtrade.lane3a.errors import TradeCompletionRejected

_PRICE = frozenset("0123456789.")


def parse_decimal(raw: object, *, field: str) -> Decimal:
    """Parse one price or quantity. Floats and non-canonical text fail closed."""

    if type(raw) is Decimal:
        try:
            value = decimal_value(raw)
        except DomainValidationError as error:
            raise TradeCompletionRejected("DECIMAL_REJECTED") from error
    elif type(raw) is str:
        text = raw.strip().removeprefix("$")
        if text == "" or any(char not in _PRICE for char in text) or text.count(".") > 1:
            raise TradeCompletionRejected("DECIMAL_REJECTED")
        try:
            value = decimal_value(text)
        except DomainValidationError as error:
            raise TradeCompletionRejected("DECIMAL_REJECTED") from error
    else:
        raise TradeCompletionRejected("DECIMAL_REJECTED")
    if value <= 0:
        raise TradeCompletionRejected("DECIMAL_REJECTED")
    del field
    return value


def canonical_decimal(value: Decimal) -> str:
    """Return a stable decimal identity without binary rounding."""

    normalized = value.normalize()
    text = format(normalized, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"
