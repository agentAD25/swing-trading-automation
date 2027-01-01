"""Authoritative admission-to-broker identity binding.

New admissions persist the Lane 2 ``lane2.broker_client_order_id.1`` identity
of the original instruction. The PAPER writer token stays distinct and is
never submitted to Alpaca. Historical ``client_<24 hex>`` and v7
``lane4a.broker_identity.1`` rows are reconstructed as stored evidence.
This module does not import Lane 2 runtime, submit orders, or rewrite rows.
"""

from __future__ import annotations

import re

from swingtrade.lane4a.digest import canonical_token, sha256_hex
from swingtrade.lane4a.errors import TradeCompletionDurabilityRejected

IDENTITY_CONTRACT = "lane2.broker_client_order_id.1"
V7_IDENTITY_CONTRACT = "lane4a.broker_identity.1"
INSTRUCTION_IDENTITY_ALGORITHM = "lane2.paper.instruction.v2"
INSTRUCTION_TRACK = "STATSEDGE"
PAPER_ENVIRONMENT = "alpaca_paper"
BROKER_PREFIX = "lane2"
HISTORICAL_WRITER_PREFIX = "client_"
AUTHORITATIVE_BROKER = "AUTHORITATIVE_BROKER"
HISTORICAL_V7_BROKER = "HISTORICAL_V7_BROKER"
HISTORICAL_WRITER_TOKEN = "HISTORICAL_WRITER_TOKEN"
_HEX = re.compile(r"^[0-9a-f]+$")
_HISTORICAL = re.compile(r"^client_[0-9a-f]{24}$")
_SUFFIX_MAX = 100
_V7_SUFFIX = 32
_LANE2_SUFFIX = 64


def writer_client_order_id(intent_id: str) -> str:
    """Return the persistence writer token for one PAPER intent."""

    if type(intent_id) is not str or intent_id.strip() == "":
        raise TradeCompletionDurabilityRejected("IDENTITY_REJECTED")
    token = canonical_token("client", intent_id)
    if token.startswith(BROKER_PREFIX):
        raise TradeCompletionDurabilityRejected("IDENTITY_REJECTED")
    return token


def original_instruction_identity(
    *,
    source_instruction_id: str,
    source_content_digest: str,
    campaign_id: str,
    account_id: str,
    environment: str = PAPER_ENVIRONMENT,
    track: str = INSTRUCTION_TRACK,
    identity_algorithm: str = INSTRUCTION_IDENTITY_ALGORITHM,
) -> str:
    """Return the Lane 2 original-instruction identity for one admission.

    Field order matches ``lane2.paper.instruction.v2``:
    algorithm, environment, track, instruction id, provenance, campaign,
    account. Provenance is the original source content digest.
    """

    fields = (
        identity_algorithm,
        environment,
        track,
        source_instruction_id,
        source_content_digest,
        campaign_id,
        account_id,
    )
    if any(type(value) is not str or value.strip() == "" for value in fields):
        raise TradeCompletionDurabilityRejected("IDENTITY_REJECTED")
    if environment != PAPER_ENVIRONMENT:
        raise TradeCompletionDurabilityRejected("IDENTITY_REJECTED")
    return sha256_hex("|".join(fields))


def lane2_broker_client_order_id(instruction_identity: str) -> str:
    """Return ``lane2`` plus the original instruction identity."""

    if type(instruction_identity) is not str or instruction_identity.strip() == "":
        raise TradeCompletionDurabilityRejected("IDENTITY_REJECTED")
    if (
        not instruction_identity.isascii()
        or len(instruction_identity) > _SUFFIX_MAX
        or any(
            not (character.isalnum() or character in {"-", "_"})
            for character in instruction_identity
        )
    ):
        raise TradeCompletionDurabilityRejected("IDENTITY_REJECTED")
    broker_id = f"{BROKER_PREFIX}{instruction_identity}"
    require_lane2_broker_identity(broker_id)
    return broker_id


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
    """Canonical v7 durable material. Used only to reconstruct stored v7 rows."""

    fields = (
        V7_IDENTITY_CONTRACT,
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


def v7_broker_client_order_id(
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
    """Recompute a stored v7 broker identity. New admissions do not mint this."""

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
    broker_id = f"{BROKER_PREFIX}{sha256_hex(material)[:_V7_SUFFIX]}"
    require_lane2_broker_identity(broker_id)
    return broker_id


def authoritative_broker_client_order_id(
    *,
    source_instruction_id: str,
    source_content_digest: str,
    campaign_id: str,
    account_id: str,
    intent_id: str,
    environment: str = PAPER_ENVIRONMENT,
) -> str:
    """Mint the Lane 2 broker identity for one new admission."""

    instruction_identity = original_instruction_identity(
        source_instruction_id=source_instruction_id,
        source_content_digest=source_content_digest,
        campaign_id=campaign_id,
        account_id=account_id,
        environment=environment,
    )
    broker_id = lane2_broker_client_order_id(instruction_identity)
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


def is_v7_broker_identity(value: str) -> bool:
    if type(value) is not str or not value.startswith(BROKER_PREFIX):
        return False
    suffix = value[len(BROKER_PREFIX) :]
    return (
        value.isascii()
        and _HEX.fullmatch(suffix) is not None
        and len(suffix) == _V7_SUFFIX
    )


def is_authoritative_broker_identity(value: str) -> bool:
    if type(value) is not str or not value.startswith(BROKER_PREFIX):
        return False
    suffix = value[len(BROKER_PREFIX) :]
    return (
        value.isascii()
        and _HEX.fullmatch(suffix) is not None
        and len(suffix) == _LANE2_SUFFIX
    )


def classify_stored_identity(value: str) -> str:
    if is_authoritative_broker_identity(value):
        require_lane2_broker_identity(value)
        return AUTHORITATIVE_BROKER
    if is_v7_broker_identity(value):
        require_lane2_broker_identity(value)
        return HISTORICAL_V7_BROKER
    if is_historical_writer_identity(value):
        return HISTORICAL_WRITER_TOKEN
    raise TradeCompletionDurabilityRejected("IDENTITY_REJECTED")


def reconstruct_stored_identity(
    *,
    stored_client_order_id: str,
    stored_writer_client_order_id: str,
    source_instruction_id: str,
    source_content_digest: str,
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

    New ``.1`` rows must recompute to the stored broker identity.
    Historical v7 and ``client_`` rows keep the stored value and never mint
    a replacement identity.
    """

    identity_class = classify_stored_identity(stored_client_order_id)
    expected_writer = writer_client_order_id(intent_id)
    if stored_writer_client_order_id != expected_writer:
        raise TradeCompletionDurabilityRejected("BROKER_IDENTITY_CONFLICT")
    if identity_class == HISTORICAL_WRITER_TOKEN:
        if stored_client_order_id != stored_writer_client_order_id:
            raise TradeCompletionDurabilityRejected("BROKER_IDENTITY_CONFLICT")
        return stored_client_order_id, stored_writer_client_order_id, identity_class
    if identity_class == HISTORICAL_V7_BROKER:
        expected_v7 = v7_broker_client_order_id(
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
        if stored_client_order_id != expected_v7:
            raise TradeCompletionDurabilityRejected("BROKER_IDENTITY_CONFLICT")
        if stored_client_order_id == stored_writer_client_order_id:
            raise TradeCompletionDurabilityRejected("IDENTITY_REJECTED")
        return stored_client_order_id, stored_writer_client_order_id, identity_class
    expected = authoritative_broker_client_order_id(
        source_instruction_id=source_instruction_id,
        source_content_digest=source_content_digest,
        campaign_id=campaign_id,
        account_id=account_namespace,
        intent_id=intent_id,
        environment=environment,
    )
    if stored_client_order_id != expected:
        raise TradeCompletionDurabilityRejected("BROKER_IDENTITY_CONFLICT")
    if stored_client_order_id == stored_writer_client_order_id:
        raise TradeCompletionDurabilityRejected("IDENTITY_REJECTED")
    return stored_client_order_id, stored_writer_client_order_id, identity_class
