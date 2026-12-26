"""Separate entry, fill, reservation, and open-position quantities."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from swingtrade.lane2a.errors import Lane2ARejected


@dataclass
class PositionAccounting:
    """Monotonic fill accounting. Outstanding entry quantity is not a position."""

    requested_entry_qty: Decimal
    cumulative_entry_fills: Decimal = Decimal("0")
    cumulative_exit_fills: Decimal = Decimal("0")
    outstanding_exit_reservations: Decimal = Decimal("0")
    fill_events: dict[str, Decimal] = field(default_factory=dict)

    @property
    def unfilled_entry_qty(self) -> Decimal:
        remaining = self.requested_entry_qty - self.cumulative_entry_fills
        if remaining < 0:
            raise Lane2ARejected("OVERFILL_DENIED")
        return remaining

    @property
    def open_position(self) -> Decimal:
        remaining = self.cumulative_entry_fills - self.cumulative_exit_fills
        if remaining < 0:
            raise Lane2ARejected("OVERFILL_DENIED")
        return remaining

    @property
    def remaining_available_exit_qty(self) -> Decimal:
        available = self.open_position - self.outstanding_exit_reservations
        if available < 0:
            raise Lane2ARejected("EXIT_RESERVATION_CONFLICT")
        return available

    def apply_entry_fill(self, event_id: str, cumulative_qty: Decimal) -> Decimal:
        """Apply a cumulative confirmed entry fill. Replay is idempotent."""

        _require_event_id(event_id)
        _require_nonnegative(cumulative_qty)
        if cumulative_qty > self.requested_entry_qty:
            raise Lane2ARejected("OVERFILL_DENIED")
        prior = self.fill_events.get(event_id)
        if prior is not None:
            if prior != cumulative_qty:
                raise Lane2ARejected("FILL_EVENT_CONFLICT")
            return Decimal("0")
        if cumulative_qty < self.cumulative_entry_fills:
            self.fill_events[event_id] = cumulative_qty
            return Decimal("0")
        delta = cumulative_qty - self.cumulative_entry_fills
        self.cumulative_entry_fills = cumulative_qty
        self.fill_events[event_id] = cumulative_qty
        return delta

    def reserve_exit(self, quantity: Decimal) -> None:
        _require_nonnegative(quantity)
        if quantity > self.remaining_available_exit_qty:
            raise Lane2ARejected("OVERFILL_DENIED")
        self.outstanding_exit_reservations += quantity

    def release_exit_reservation(self, quantity: Decimal) -> None:
        _require_nonnegative(quantity)
        if quantity > self.outstanding_exit_reservations:
            raise Lane2ARejected("EXIT_RESERVATION_CONFLICT")
        self.outstanding_exit_reservations -= quantity

    def apply_exit_fill(self, event_id: str, cumulative_qty: Decimal) -> Decimal:
        """Apply a cumulative confirmed exit fill. Replay is idempotent."""

        _require_event_id(event_id)
        _require_nonnegative(cumulative_qty)
        prior = self.fill_events.get(event_id)
        if prior is not None:
            if prior != cumulative_qty:
                raise Lane2ARejected("FILL_EVENT_CONFLICT")
            return Decimal("0")
        if cumulative_qty < self.cumulative_exit_fills:
            self.fill_events[event_id] = cumulative_qty
            return Decimal("0")
        delta = cumulative_qty - self.cumulative_exit_fills
        if delta > self.open_position:
            raise Lane2ARejected("OVERFILL_DENIED")
        if delta > 0 and self.outstanding_exit_reservations > 0:
            released = min(delta, self.outstanding_exit_reservations)
            self.outstanding_exit_reservations -= released
        self.cumulative_exit_fills = cumulative_qty
        self.fill_events[event_id] = cumulative_qty
        return delta

    def snapshot(self) -> dict[str, Decimal]:
        return {
            "requested_entry_qty": self.requested_entry_qty,
            "cumulative_entry_fills": self.cumulative_entry_fills,
            "unfilled_entry_qty": self.unfilled_entry_qty,
            "cumulative_exit_fills": self.cumulative_exit_fills,
            "open_position": self.open_position,
            "outstanding_exit_reservations": self.outstanding_exit_reservations,
            "remaining_available_exit_qty": self.remaining_available_exit_qty,
        }


def _require_event_id(event_id: str) -> None:
    if event_id == "":
        raise Lane2ARejected("FILL_EVENT_IDENTITY_REQUIRED")


def _require_nonnegative(quantity: Decimal) -> None:
    if not quantity.is_finite() or quantity < 0:
        raise Lane2ARejected("QUANTITY_REJECTED")
