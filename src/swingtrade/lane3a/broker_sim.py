"""Injected mock Alpaca PAPER boundary. No network and no LIVE host."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.types import LIVE_HOST, PAPER_HOST


@dataclass(frozen=True)
class MockOrderIntent:
    client_order_id: str
    symbol: str
    side: str
    quantity: Decimal
    limit_price: Decimal
    host: str


@dataclass(frozen=True)
class MockBrokerAck:
    client_order_id: str
    status: str
    filled_quantity: Decimal
    host: str


@dataclass
class MockPaperBroker:
    """Deterministic PAPER simulator. Duplicate callbacks are idempotent."""

    host: str = PAPER_HOST
    submitted: dict[str, MockOrderIntent] = field(default_factory=dict)
    acks: dict[str, MockBrokerAck] = field(default_factory=dict)
    unknown_next: bool = False
    network_calls: int = 0

    def submit(self, intent: MockOrderIntent) -> MockBrokerAck:
        if intent.host == LIVE_HOST or self.host == LIVE_HOST:
            raise TradeCompletionRejected("LIVE_HOST_DENIED")
        if intent.host != PAPER_HOST or self.host != PAPER_HOST:
            raise TradeCompletionRejected("HOST_DENIED")
        existing = self.submitted.get(intent.client_order_id)
        if existing is not None:
            if existing != intent:
                raise TradeCompletionRejected("DUPLICATE_BROKER_CONFLICT")
            ack = self.acks.get(intent.client_order_id)
            if ack is None:
                raise TradeCompletionRejected("UNKNOWN_BROKER_SUBMISSION")
            return ack
        self.submitted[intent.client_order_id] = intent
        if self.unknown_next:
            self.unknown_next = False
            raise TradeCompletionRejected("UNKNOWN_BROKER_SUBMISSION")
        ack = MockBrokerAck(
            client_order_id=intent.client_order_id,
            status="ACCEPTED",
            filled_quantity=Decimal("0"),
            host=PAPER_HOST,
        )
        self.acks[intent.client_order_id] = ack
        return ack

    def callback(self, ack: MockBrokerAck) -> MockBrokerAck:
        existing = self.acks.get(ack.client_order_id)
        if existing is not None and existing.status == "FILLED" and ack.status == "FILLED":
            return existing
        if ack.host != PAPER_HOST:
            raise TradeCompletionRejected("LIVE_HOST_DENIED")
        self.acks[ack.client_order_id] = ack
        return ack

    def partial_fill(self, client_order_id: str, filled: Decimal) -> MockBrokerAck:
        intent = self.submitted.get(client_order_id)
        if intent is None:
            raise TradeCompletionRejected("UNKNOWN_BROKER_SUBMISSION")
        if filled <= 0 or filled >= intent.quantity:
            raise TradeCompletionRejected("PARTIAL_FILL_REJECTED")
        ack = MockBrokerAck(client_order_id, "PARTIAL", filled, PAPER_HOST)
        return self.callback(ack)

    def reconcile(self, client_order_id: str) -> MockBrokerAck:
        ack = self.acks.get(client_order_id)
        if ack is None:
            if client_order_id in self.submitted:
                raise TradeCompletionRejected("UNKNOWN_BROKER_SUBMISSION")
            raise TradeCompletionRejected("ORDER_ABSENT")
        return ack
