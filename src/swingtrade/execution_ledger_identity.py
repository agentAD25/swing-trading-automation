"""Restart-stable client-order identity. Not permission to trade.

The value is a pure function of the existing canonical dispatch key and an
explicit account/environment namespace. It uses SHA-256 of this ASCII
preimage and no other economic encoding::

    coi1\\n{environment}\\n{account_namespace}\\n{canonical_dispatch_key}

No clock, random value, process counter, or Python ``hash()`` is an input.
Importing this module does not open a database connection or a provider
request. ``authorizes_submission`` is always false.

Lane 2's accepted fixture parser rejects a ``client_order_id`` that is empty,
longer than 128 characters, or contains whitespace or a character whose
ordinal is below 32. This identity's maximum length is 119 and its alphabet
is ``a-z``, ``0-9``, ``_``, and ``:``. No further provider alphabet is defined
here.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from swingtrade.domain import ExecutionMode, OrderIntent
from swingtrade.persistence import NonCanonicalIntentKey, canonical_dispatch_key

IDENTITY_PREFIX = "coi1"
ENVIRONMENT_MAX_LENGTH = 16
ACCOUNT_NAMESPACE_MAX_LENGTH = 32
DIGEST_LENGTH = 64
MAX_IDENTITY_LENGTH = 119
LANE2_CLIENT_ORDER_ID_MAX_LENGTH = 128
AUTHORIZES_SUBMISSION = False

_TOKEN = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
_DIGEST = re.compile(r"^[0-9a-f]{64}$")
_AMBIGUOUS_NAMESPACE = frozenset({"sim", "live", "live_shadow", "paper", "production"})


class ClientOrderIdentityRejected(RuntimeError):
    """A client-order identity is malformed, ambiguous, or inconsistent."""

    def __init__(self) -> None:
        super().__init__("CLIENT_ORDER_IDENTITY_REJECTED")


@dataclass(frozen=True)
class ClientOrderIdentity:
    value: str
    dispatch_key: str
    environment: str
    account_namespace: str
    authorizes_submission: bool = False

    def __post_init__(self) -> None:
        if self.authorizes_submission is not False:
            raise ClientOrderIdentityRejected()
        if (
            type(self.dispatch_key) is not str
            or self.dispatch_key == ""
            or "\n" in self.dispatch_key
        ):
            raise ClientOrderIdentityRejected()
        environment, account, digest = parse_client_order_identity(self.value)
        if environment != self.environment or account != self.account_namespace:
            raise ClientOrderIdentityRejected()
        if digest != _digest(environment, account, self.dispatch_key):
            raise ClientOrderIdentityRejected()


def client_order_identity(
    intent: OrderIntent,
    *,
    environment: str,
    account_namespace: str,
) -> ClientOrderIdentity:
    """Return the stable identity for one canonical DRY_RUN intent."""

    _require_namespace(environment, account_namespace)
    if type(intent) is not OrderIntent or intent.mode is not ExecutionMode.DRY_RUN:
        raise ClientOrderIdentityRejected()
    dispatch_key = canonical_dispatch_key(intent)
    if intent.idempotency_key != dispatch_key:
        raise NonCanonicalIntentKey(
            "supplied intent key does not match canonical dispatch input"
        )
    digest = _digest(environment, account_namespace, dispatch_key)
    value = f"{IDENTITY_PREFIX}:{environment}:{account_namespace}:{digest}"
    if len(value) > MAX_IDENTITY_LENGTH or len(value) > LANE2_CLIENT_ORDER_ID_MAX_LENGTH:
        raise ClientOrderIdentityRejected()
    return ClientOrderIdentity(
        value=value,
        dispatch_key=dispatch_key,
        environment=environment,
        account_namespace=account_namespace,
        authorizes_submission=False,
    )


def parse_client_order_identity(value: object) -> tuple[str, str, str]:
    """Split one identity. Reject every noncanonical spelling."""

    if type(value) is not str or len(value) > MAX_IDENTITY_LENGTH or "\n" in value:
        raise ClientOrderIdentityRejected()
    parts = value.split(":")
    if len(parts) != 4 or any(part == "" for part in parts):
        raise ClientOrderIdentityRejected()
    prefix, environment, account, digest = parts
    if prefix != IDENTITY_PREFIX or _DIGEST.fullmatch(digest) is None:
        raise ClientOrderIdentityRejected()
    _require_namespace(environment, account)
    return environment, account, digest


def require_same_identity(
    identity: ClientOrderIdentity,
    intent: OrderIntent,
    *,
    environment: str,
    account_namespace: str,
) -> ClientOrderIdentity:
    """Replay the identity. A mismatch fails closed and does not mint another."""

    fresh = client_order_identity(
        intent,
        environment=environment,
        account_namespace=account_namespace,
    )
    if identity != fresh:
        raise ClientOrderIdentityRejected()
    return identity


def _require_namespace(environment: str, account_namespace: str) -> None:
    if (
        type(environment) is not str
        or type(account_namespace) is not str
        or len(environment) > ENVIRONMENT_MAX_LENGTH
        or len(account_namespace) > ACCOUNT_NAMESPACE_MAX_LENGTH
        or environment in _AMBIGUOUS_NAMESPACE
        or account_namespace in _AMBIGUOUS_NAMESPACE
        or _TOKEN.fullmatch(environment) is None
        or _TOKEN.fullmatch(account_namespace) is None
    ):
        raise ClientOrderIdentityRejected()


def _digest(environment: str, account_namespace: str, dispatch_key: str) -> str:
    if "\n" in environment or "\n" in account_namespace or "\n" in dispatch_key:
        raise ClientOrderIdentityRejected()
    try:
        preimage = f"coi1\n{environment}\n{account_namespace}\n{dispatch_key}".encode("ascii")
    except UnicodeEncodeError:
        raise ClientOrderIdentityRejected() from None
    return hashlib.sha256(preimage).hexdigest()
