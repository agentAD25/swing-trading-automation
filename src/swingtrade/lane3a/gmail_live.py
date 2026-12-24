"""Live Gmail send and reply-intake port. Defaults deny every provider call."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from email import policy
from email.parser import BytesParser
from typing import Protocol

from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.gmail_activation import commissioning_active
from swingtrade.lane3a.gmail_api import ProviderMessage, ProviderSendAck
from swingtrade.lane3a.gmail_authority import (
    TrustedLane3AGrant,
    mailbox_hash,
    network_allowed,
    require_trusted,
)
from swingtrade.lane3a.gmail_budget import MemoryReplyBudget
from swingtrade.lane3a.gmail_grant import (
    ALLOWED_REPLY_SELECTORS,
    INTAKE_GET_BUDGET,
    INTAKE_LIST_BUDGET,
    READONLY_SCOPE,
    SEND_BUDGET,
    SEND_SCOPE,
    STATSEDGE_SELECTOR,
    SourceIdentity,
)
from swingtrade.lane3a.gmail_https import (
    PROFILE_URL,
    SEND_URL,
    HttpsTransport,
    decode_raw_mime,
    encode_raw_mime,
    list_url,
    message_url,
)
from swingtrade.lane3a.gmail_mime import parse_mailbox


class TokenProvider(Protocol):
    def access_token(self) -> str:
        """Return one access token. Failures must not include token material."""

    def granted_scopes(self) -> tuple[str, ...]:
        """Return the scopes Google actually granted, not the requested scopes."""


@dataclass
class FailClosedTokenProvider:
    def access_token(self) -> str:
        raise TradeCompletionRejected("CREDENTIAL_STORE_FAILURE")

    def granted_scopes(self) -> tuple[str, ...]:
        raise TradeCompletionRejected("CREDENTIAL_STORE_FAILURE")


@dataclass
class LiveGmailPort:
    """Real Gmail call chain. Network stays closed without a trusted grant."""

    https: HttpsTransport
    tokens: TokenProvider
    send_grant: object
    reply_grant: object
    source: SourceIdentity
    campaign_id: str
    now: int
    expected_recipient: str
    activation: object = None
    reply_budget: object = field(default_factory=MemoryReplyBudget)
    network_calls: int = 0
    send_calls: int = 0
    list_calls: int = 0
    get_calls: int = 0
    _account_checked: bool = field(default=False, repr=False)

    def send_raw(self, raw_rfc822: bytes) -> ProviderSendAck:
        grant = self._require_send()
        if self.send_calls >= min(grant.budget_limit, SEND_BUDGET):
            raise TradeCompletionRejected("BUDGET_EXHAUSTED")
        self._require_scopes(SEND_SCOPE)
        self._require_account(grant)
        self._require_recipient(raw_rfc822, grant)
        body = encode_raw_mime(raw_rfc822)
        self.send_calls += 1
        status, raw = self._exchange("POST", SEND_URL, body)
        if status != 200:
            raise TradeCompletionRejected("PROVIDER_SEND_REJECTED")
        try:
            payload = _json_object(raw)
        except TradeCompletionRejected:
            return ProviderSendAck("", "", ())
        provider_id = str(payload.get("id", "")).strip()
        thread_id = str(payload.get("threadId", "")).strip()
        labels = payload.get("labelIds", [])
        if provider_id == "" or thread_id == "" or type(labels) is not list:
            return ProviderSendAck(provider_id, thread_id, ())
        label_ids = tuple(str(item) for item in labels)
        return ProviderSendAck(provider_id, thread_id, label_ids)

    def list_messages(self, selector: str) -> tuple[str, ...]:
        grant = self._require_reply()
        if selector == STATSEDGE_SELECTOR or selector not in ALLOWED_REPLY_SELECTORS:
            raise TradeCompletionRejected("SELECTOR_REJECTED")
        if selector != grant.selector:
            raise TradeCompletionRejected("SELECTOR_REJECTED")
        self._require_scopes(READONLY_SCOPE)
        self._require_account(grant)
        if self.list_calls >= min(grant.budget_limit, INTAKE_LIST_BUDGET):
            raise TradeCompletionRejected("BUDGET_EXHAUSTED")
        consume_list = getattr(self.reply_budget, "consume_list", None)
        if not callable(consume_list):
            raise TradeCompletionRejected("BUDGET_EXHAUSTED")
        consume_list()
        self.list_calls += 1
        status, raw = self._exchange("GET", list_url(selector, 5), b"")
        if status != 200:
            raise TradeCompletionRejected("GMAIL_REPLY_INTAKE_UNAUTHORIZED")
        payload = _json_object(raw)
        messages = payload.get("messages", [])
        if messages is None:
            return ()
        if type(messages) is not list:
            raise TradeCompletionRejected("PROVIDER_MESSAGE_ABSENT")
        ids: list[str] = []
        for item in messages:
            if type(item) is not dict:
                raise TradeCompletionRejected("PROVIDER_MESSAGE_ABSENT")
            provider_id = str(item.get("id", "")).strip()
            if provider_id == "":
                raise TradeCompletionRejected("PROVIDER_MESSAGE_ABSENT")
            ids.append(provider_id)
        return tuple(ids)

    def get_message(self, provider_id: str) -> ProviderMessage:
        grant = self._require_reply()
        self._require_scopes(READONLY_SCOPE)
        self._require_account(grant)
        if self.get_calls >= INTAKE_GET_BUDGET:
            raise TradeCompletionRejected("BUDGET_EXHAUSTED")
        consume_get = getattr(self.reply_budget, "consume_get", None)
        if not callable(consume_get):
            raise TradeCompletionRejected("BUDGET_EXHAUSTED")
        consume_get()
        self.get_calls += 1
        status, raw = self._exchange("GET", message_url(provider_id), b"")
        if status != 200:
            raise TradeCompletionRejected("PROVIDER_MESSAGE_ABSENT")
        payload = _json_object(raw)
        labels = payload.get("labelIds", [])
        if type(labels) is not list:
            raise TradeCompletionRejected("PROVIDER_MESSAGE_ABSENT")
        return ProviderMessage(
            str(payload.get("id", provider_id)),
            str(payload.get("threadId", "")),
            tuple(str(item) for item in labels),
            decode_raw_mime(payload.get("raw")),
        )

    def _require_send(self) -> TrustedLane3AGrant:
        if not commissioning_active(self.activation):
            raise TradeCompletionRejected("TRADE_COMPLETION_EMAIL_WORKFLOW_DISABLED")
        return require_trusted(
            self.send_grant,
            capability="GMAIL_SEND",
            required_scope=SEND_SCOPE,
            source=self.source,
            now=self.now,
            campaign_id=self.campaign_id,
        )

    def _require_reply(self) -> TrustedLane3AGrant:
        if not commissioning_active(self.activation):
            raise TradeCompletionRejected("TRADE_COMPLETION_EMAIL_WORKFLOW_DISABLED")
        return require_trusted(
            self.reply_grant,
            capability="GMAIL_REPLY_INTAKE",
            required_scope=READONLY_SCOPE,
            source=self.source,
            now=self.now,
            campaign_id=self.campaign_id,
        )

    def _require_scopes(self, required: str) -> None:
        scopes = self.tokens.granted_scopes()
        if required not in scopes:
            raise TradeCompletionRejected("OAUTH_SCOPE_REJECTED")

    def _require_account(self, grant: TrustedLane3AGrant) -> None:
        status, raw = self._exchange("GET", PROFILE_URL, b"")
        if status != 200:
            raise TradeCompletionRejected("MAILBOX_IDENTITY_REJECTED")
        payload = _json_object(raw)
        email_address = str(payload.get("emailAddress", "")).strip().lower()
        if mailbox_hash(email_address) != grant.mailbox_hash:
            raise TradeCompletionRejected("WRONG_ACCOUNT")
        if grant.same_mailbox and mailbox_hash(self.expected_recipient) != grant.recipient_hash:
            raise TradeCompletionRejected("WRONG_RECIPIENT")
        self._account_checked = True

    def _require_recipient(self, raw_rfc822: bytes, grant: TrustedLane3AGrant) -> None:
        parsed = BytesParser(policy=policy.default).parsebytes(raw_rfc822)
        recipient = parse_mailbox(str(parsed.get("To", "")))
        if mailbox_hash(recipient) != grant.recipient_hash:
            raise TradeCompletionRejected("WRONG_RECIPIENT")
        sender = parse_mailbox(str(parsed.get("From", "")))
        if mailbox_hash(sender) != grant.mailbox_hash:
            raise TradeCompletionRejected("WRONG_ACCOUNT")

    def _exchange(self, method: str, url: str, body: bytes) -> tuple[int, bytes]:
        if not network_allowed(self.send_grant) and not network_allowed(self.reply_grant):
            raise TradeCompletionRejected("GMAIL_SEND_UNAUTHORIZED")
        bearer = self.tokens.access_token()
        if type(bearer) is not str or bearer.strip() == "":
            raise TradeCompletionRejected("CREDENTIAL_STORE_FAILURE")
        self.network_calls += 1
        try:
            return self.https.exchange(method, url, body, bearer)
        except TimeoutError:
            raise TradeCompletionRejected("PROVIDER_TIMEOUT") from None


def _json_object(raw: bytes) -> dict[str, object]:
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise TradeCompletionRejected("PROVIDER_ACK_INVALID") from None
    if type(payload) is not dict:
        raise TradeCompletionRejected("PROVIDER_ACK_INVALID")
    return payload
