"""Authoritative broker-identity construction. No database socket."""

from __future__ import annotations

import pytest

from swingtrade.lane4a.digest import canonical_token
from swingtrade.lane4a.errors import TradeCompletionDurabilityRejected
from swingtrade.lane4a.identity import (
    AUTHORITATIVE_BROKER,
    HISTORICAL_V7_BROKER,
    HISTORICAL_WRITER_TOKEN,
    IDENTITY_CONTRACT,
    authoritative_broker_client_order_id,
    classify_stored_identity,
    original_instruction_identity,
    reconstruct_stored_identity,
    v7_broker_client_order_id,
    writer_client_order_id,
)
from swingtrade.lane4a.types import CONTRACT_VERSION

MATERIAL = {
    "source_instruction_id": "idea_aapl_0001",
    "source_content_digest": "aa" * 32,
    "completion_revision": 1,
    "approval_receipt_id": "rcpt_synth_0001",
    "economics_digest": "bb" * 32,
    "account_namespace": "account_synthetic",
    "account_binding": "cd" * 32,
    "campaign_id": "campaign_paper_001",
    "campaign_binding": "ab" * 32,
    "environment": "alpaca_paper",
    "intent_id": "intent_synth_0001",
}


def _new_kwargs() -> dict[str, str]:
    return {
        "source_instruction_id": MATERIAL["source_instruction_id"],
        "source_content_digest": MATERIAL["source_content_digest"],
        "campaign_id": MATERIAL["campaign_id"],
        "account_id": MATERIAL["account_namespace"],
        "intent_id": MATERIAL["intent_id"],
        "environment": MATERIAL["environment"],
    }


def test_contract_is_v8() -> None:
    assert CONTRACT_VERSION == "lane4a.trade_completion.8"
    assert IDENTITY_CONTRACT == "lane2.broker_client_order_id.1"


def test_new_identity_uses_lane2_original_instruction_construction() -> None:
    broker_id = authoritative_broker_client_order_id(**_new_kwargs())
    writer = writer_client_order_id(MATERIAL["intent_id"])
    instruction = original_instruction_identity(
        source_instruction_id=MATERIAL["source_instruction_id"],
        source_content_digest=MATERIAL["source_content_digest"],
        campaign_id=MATERIAL["campaign_id"],
        account_id=MATERIAL["account_namespace"],
    )
    assert broker_id == f"lane2{instruction}"
    assert writer.startswith("client_")
    assert broker_id != writer
    assert classify_stored_identity(broker_id) == AUTHORITATIVE_BROKER
    assert classify_stored_identity(writer) == HISTORICAL_WRITER_TOKEN


def test_identity_is_restart_stable_and_binds_original_instruction_fields() -> None:
    first = authoritative_broker_client_order_id(**_new_kwargs())
    second = authoritative_broker_client_order_id(**_new_kwargs())
    assert first == second
    other_account = dict(_new_kwargs(), account_id="account_other")
    other_campaign = dict(_new_kwargs(), campaign_id="campaign_paper_002")
    other_instruction = dict(_new_kwargs(), source_instruction_id="idea_aapl_0002")
    other_digest = dict(_new_kwargs(), source_content_digest="dd" * 32)
    assert authoritative_broker_client_order_id(**other_account) != first
    assert authoritative_broker_client_order_id(**other_campaign) != first
    assert authoritative_broker_client_order_id(**other_instruction) != first
    assert authoritative_broker_client_order_id(**other_digest) != first
    with pytest.raises(TradeCompletionDurabilityRejected) as environment:
        authoritative_broker_client_order_id(**dict(_new_kwargs(), environment="other_paper"))
    assert environment.value.code == "IDENTITY_REJECTED"


def test_historical_reconstruction_does_not_mint_lane2_alias() -> None:
    writer = writer_client_order_id(MATERIAL["intent_id"])
    stored, recovered_writer, identity_class = reconstruct_stored_identity(
        stored_client_order_id=writer,
        stored_writer_client_order_id=writer,
        **MATERIAL,
    )
    assert stored == writer
    assert recovered_writer == writer
    assert identity_class == HISTORICAL_WRITER_TOKEN
    assert not stored.startswith("lane2")


def test_v7_reconstruction_keeps_stored_identity_and_does_not_mint_v8() -> None:
    writer = writer_client_order_id(MATERIAL["intent_id"])
    v7_id = v7_broker_client_order_id(
        source_instruction_id=MATERIAL["source_instruction_id"],
        completion_revision=MATERIAL["completion_revision"],
        approval_receipt_id=MATERIAL["approval_receipt_id"],
        economics_digest=MATERIAL["economics_digest"],
        account_namespace=MATERIAL["account_namespace"],
        account_binding=MATERIAL["account_binding"],
        campaign_id=MATERIAL["campaign_id"],
        campaign_binding=MATERIAL["campaign_binding"],
        environment=MATERIAL["environment"],
        intent_id=MATERIAL["intent_id"],
    )
    stored, recovered_writer, identity_class = reconstruct_stored_identity(
        stored_client_order_id=v7_id,
        stored_writer_client_order_id=writer,
        **MATERIAL,
    )
    assert stored == v7_id
    assert recovered_writer == writer
    assert identity_class == HISTORICAL_V7_BROKER
    assert stored != authoritative_broker_client_order_id(**_new_kwargs())


def test_authoritative_reconstruction_requires_exact_stored_identity() -> None:
    broker_id = authoritative_broker_client_order_id(**_new_kwargs())
    writer = writer_client_order_id(MATERIAL["intent_id"])
    stored, recovered_writer, identity_class = reconstruct_stored_identity(
        stored_client_order_id=broker_id,
        stored_writer_client_order_id=writer,
        **MATERIAL,
    )
    assert stored == broker_id
    assert recovered_writer == writer
    assert identity_class == AUTHORITATIVE_BROKER
    with pytest.raises(TradeCompletionDurabilityRejected) as caught:
        reconstruct_stored_identity(
            stored_client_order_id=broker_id,
            stored_writer_client_order_id=writer,
            **dict(MATERIAL, source_content_digest="11" * 32),
        )
    assert caught.value.code == "BROKER_IDENTITY_CONFLICT"


def test_forged_or_writer_identities_are_rejected() -> None:
    with pytest.raises(TradeCompletionDurabilityRejected) as forged:
        classify_stored_identity("lane2synthinstructionidentity01")
    assert forged.value.code == "IDENTITY_REJECTED"
    with pytest.raises(TradeCompletionDurabilityRejected) as prefix:
        classify_stored_identity("lane2")
    assert prefix.value.code == "IDENTITY_REJECTED"
    with pytest.raises(TradeCompletionDurabilityRejected) as client:
        classify_stored_identity("client_short")
    assert client.value.code == "IDENTITY_REJECTED"
    intent_id = canonical_token("intent", "rcpt_synth_0001")
    assert writer_client_order_id(intent_id).startswith("client_")
