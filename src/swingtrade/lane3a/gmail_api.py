"""Injected Gmail API port. Live provider calls stay denied in this source."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from swingtrade.lane3a.errors import TradeCompletionRejected


@dataclass(frozen=True)
class ProviderSendAck:
    provider_id: str
    thread_id: str
    label_ids: tuple[str, ...]


@dataclass(frozen=True)
class ProviderMessage:
    provider_id: str
    thread_id: str
    label_ids: tuple[str, ...]
    raw_rfc822: bytes


class GmailApiPort(Protocol):
    def send_raw(self, raw_rfc822: bytes) -> ProviderSendAck:
        """Submit one raw message. Timeouts must surface as UNKNOWN upstream."""

    def list_messages(self, selector: str) -> tuple[str, ...]:
        """List candidate provider ids for one selector."""

    def get_message(self, provider_id: str) -> ProviderMessage:
        """Fetch one message. This port never writes mailbox state."""


@dataclass
class MockGmailApiPort:
    """In-memory Gmail boundary. It never opens a socket or reads credentials."""

    sent: dict[str, bytes] = field(default_factory=dict)
    mailbox: dict[str, ProviderMessage] = field(default_factory=dict)
    send_calls: int = 0
    list_calls: int = 0
    get_calls: int = 0
    network_calls: int = 0
    reject_next: bool = False
    timeout_next: bool = False
    crash_after_ack: bool = False

    def send_raw(self, raw_rfc822: bytes) -> ProviderSendAck:
        self.send_calls += 1
        if self.timeout_next:
            self.timeout_next = False
            raise TradeCompletionRejected("PROVIDER_TIMEOUT")
        if self.reject_next:
            self.reject_next = False
            raise TradeCompletionRejected("PROVIDER_SEND_REJECTED")
        provider_id = f"mock-{self.send_calls}"
        self.sent[provider_id] = raw_rfc822
        ack = ProviderSendAck(provider_id, f"thread-{provider_id}", ("SENT",))
        if self.crash_after_ack:
            raise TradeCompletionRejected("CRASH_AFTER_SEND_ACK")
        return ack

    def list_messages(self, selector: str) -> tuple[str, ...]:
        self.list_calls += 1
        del selector
        return tuple(self.mailbox)

    def get_message(self, provider_id: str) -> ProviderMessage:
        self.get_calls += 1
        message = self.mailbox.get(provider_id)
        if message is None:
            raise TradeCompletionRejected("PROVIDER_MESSAGE_ABSENT")
        return message

    def deliver(self, message: ProviderMessage) -> None:
        self.mailbox[message.provider_id] = message


@dataclass
class FailClosedLiveGmailPort:
    """Live entry point. This engineering source never opens a provider call."""

    network_calls: int = 0

    def send_raw(self, raw_rfc822: bytes) -> ProviderSendAck:
        del raw_rfc822
        raise TradeCompletionRejected("GMAIL_SEND_UNAUTHORIZED")

    def list_messages(self, selector: str) -> tuple[str, ...]:
        del selector
        raise TradeCompletionRejected("GMAIL_REPLY_INTAKE_UNAUTHORIZED")

    def get_message(self, provider_id: str) -> ProviderMessage:
        del provider_id
        raise TradeCompletionRejected("GMAIL_REPLY_INTAKE_UNAUTHORIZED")
