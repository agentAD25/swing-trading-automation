"""Authoritative admission-to-broker identity binding.

New admissions persist one restart-stable Lane 2 broker ``client_order_id``.
The PAPER writer token stays distinct and is never submitted to Alpaca.
Historical ``client_<24 hex>`` rows are reconstructed as stored evidence.
This module does not import Lane 2 runtime, submit orders, or rewrite rows.
"""

from __future__ import annotations

import re

from swingtrade.lane4a.digest import canonical_token, sha256_hex
from swingtrade.lane4a.errors import TradeCompletionDurabilityRejected

IDENTITY_CONTRACT = "lane4a.broker_identity.1"
BROKER_PREFIX = "lane2"
HISTORICAL_WRITER_PREFIX = "client_"
AUTHORITATIVE_BROKER = "AUTHORITATIVE_BROKER"
HISTORICAL_WRITER_TOKEN = "HISTORICAL_WRITER_TOKEN"
_HEX = re.compile(r"^[0-9a-f]+$")
_HISTORICAL = re.compile(r"^client_[0-9a-f]{24}$")
_SUFFIX_MAX = 100


def writer_client_order_id(intent_id: str) -> str:
    """Return the persistence writer token for one PAPER intent."""

    if type(intent_id) is not str or intent_id.strip() == "":
        raise TradeCompletionDurabilityRejected("IDENTITY_REJECTED")
    token = canonical_token("client", intent_id)
    if token.startswith(BROKER_PREFIX):
        raise TradeCompletionDurabilityRejected("IDENTITY_REJECTED")
    return token


def broker_identity_material(
    *,
    source_instruction_id: str,
    completion_revision: int,
    approval_receipt_id: str,
    economics_digest: str,
    account_namespace: str,
    account_binding: str,
    campaign_id: str,
    campaign_binding: str,
    environment: str,
    intent_id: str,
) -> str:
    """Canonical durable material for one restart-stable broker identity."""

    fields = (
        IDENTITY_CONTRACT,
        source_instruction_id,
        str(completion_revision),
        approval_receipt_id,
        economics_digest,
        account_namespace,
        account_binding,
        campaign_id,
        campaign_binding,
        environment,
        intent_id,
    )
    if any(type(value) is not str or value.strip() == "" for value in fields):
        raise TradeCompletionDurabilityRejected("IDENTITY_REJECTED")
    if completion_revision < 1:
        raise TradeCompletionDurabilityRejected("IDENTITY_REJECTED")
    return "|".join(fields)


def authoritative_broker_client_order_id(
    *,
    source_instruction_id: str,
    completion_revision: int,
    approval_receipt_id: str,
    economics_digest: str,
    account_namespace: str,
    account_binding: str,
    campaign_id: str,
    campaign_binding: str,
    environment: str,
    intent_id: str,
) -> str:
    """Return ``lane2`` plus a hex digest of the durable admission material.

    The construction matches the certified Lane 2 producer format: prefix
    ``lane2``, nonempty ASCII suffix, length at most 100, and only
    alphanumeric, hyphen, or underscore characters. The suffix is a digest
    so account, campaign, and PAPER environment stay bound without rewriting
    the original instruction identity.
    """

    material = broker_identity_material(
        source_instruction_id=source_instruction_id,
        completion_revision=completion_revision,
        approval_receipt_id=approval_receipt_id,
        economics_digest=economics_digest,
        account_namespace=account_namespace,
        account_binding=account_binding,
        campaign_id=campaign_id,
        campaign_binding=campaign_binding,
        environment=environment,
        intent_id=intent_id,
    )
    suffix = sha256_hex(material)[:32]
    broker_id = f"{BROKER_PREFIX}{suffix}"
    require_lane2_broker_identity(broker_id)
    writer = writer_client_order_id(intent_id)
    if broker_id == writer or writer.startswith(BROKER_PREFIX):
        raise TradeCompletionDurabilityRejected("IDENTITY_REJECTED")
    return broker_id


def require_lane2_broker_identity(value: str) -> str:
    if type(value) is not str or not value.isascii() or not value.startswith(BROKER_PREFIX):
        raise TradeCompletionDurabilityRejected("IDENTITY_REJECTED")
    suffix = value[len(BROKER_PREFIX) :]
    if suffix == "" or len(suffix) > _SUFFIX_MAX:
        raise TradeCompletionDurabilityRejected("IDENTITY_REJECTED")
    if any(not (character.isalnum() or character in {"-", "_"}) for character in suffix):
        raise TradeCompletionDurabilityRejected("IDENTITY_REJECTED")
    return value


def is_historical_writer_identity(value: str) -> bool:
    return type(value) is str and _HISTORICAL.fullmatch(value) is not None


def is_authoritative_broker_identity(value: str) -> bool:
    if type(value) is not str or not value.startswith(BROKER_PREFIX):
        return False
    suffix = value[len(BROKER_PREFIX) :]
    return (
        value.isascii()
        and suffix != ""
        and len(suffix) <= _SUFFIX_MAX
        and _HEX.fullmatch(suffix) is not None
        and len(suffix) == 32
    )


def classify_stored_identity(value: str) -> str:
    if is_authoritative_broker_identity(value):
        require_lane2_broker_identity(value)
        return AUTHORITATIVE_BROKER
    if is_historical_writer_identity(value):
        return HISTORICAL_WRITER_TOKEN
    raise TradeCompletionDurabilityRejected("IDENTITY_REJECTED")


def reconstruct_stored_identity(
    *,
    stored_client_order_id: str,
    stored_writer_client_order_id: str,
    source_instruction_id: str,
    completion_revision: int,
    approval_receipt_id: str,
    economics_digest: str,
    account_namespace: str,
    account_binding: str,
    campaign_id: str,
    campaign_binding: str,
    environment: str,
    intent_id: str,
) -> tuple[str, str, str]:
    """Return stored broker identity, writer token, and identity class.

    Authoritative rows must recompute to the stored broker identity.
    Historical rows keep the stored ``client_`` value and never mint a
    replacement ``lane2`` alias.
    """

    identity_class = classify_stored_identity(stored_client_order_id)
    expected_writer = writer_client_order_id(intent_id)
    if stored_writer_client_order_id != expected_writer:
        raise TradeCompletionDurabilityRejected("BROKER_IDENTITY_CONFLICT")
    if identity_class == HISTORICAL_WRITER_TOKEN:
        if stored_client_order_id != stored_writer_client_order_id:
            raise TradeCompletionDurabilityRejected("BROKER_IDENTITY_CONFLICT")
        return stored_client_order_id, stored_writer_client_order_id, identity_class
    expected = authoritative_broker_client_order_id(
        source_instruction_id=source_instruction_id,
        completion_revision=completion_revision,
        approval_receipt_id=approval_receipt_id,
        economics_digest=economics_digest,
        account_namespace=account_namespace,
        account_binding=account_binding,
        campaign_id=campaign_id,
        campaign_binding=campaign_binding,
        environment=environment,
        intent_id=intent_id,
    )
    if stored_client_order_id != expected:
        raise TradeCompletionDurabilityRejected("BROKER_IDENTITY_CONFLICT")
    if stored_client_order_id == stored_writer_client_order_id:
        raise TradeCompletionDurabilityRejected("IDENTITY_REJECTED")
    return stored_client_order_id, stored_writer_client_order_id, identity_class
