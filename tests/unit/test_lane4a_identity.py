"""Authoritative broker-identity construction. No database socket."""

from __future__ import annotations

import pytest

from swingtrade.lane4a.digest import canonical_token
from swingtrade.lane4a.errors import TradeCompletionDurabilityRejected
from swingtrade.lane4a.identity import (
    AUTHORITATIVE_BROKER,
    HISTORICAL_WRITER_TOKEN,
    authoritative_broker_client_order_id,
    classify_stored_identity,
    reconstruct_stored_identity,
    writer_client_order_id,
)
from swingtrade.lane4a.types import CONTRACT_VERSION

MATERIAL = {
    "source_instruction_id": "idea_aapl_0001",
    "completion_revision": 1,
    "approval_receipt_id": "rcpt_synth_0001",
    "economics_digest": "aa" * 32,
    "account_namespace": "account_synthetic",
    "account_binding": "cd" * 32,
    "campaign_id": "campaign_paper_001",
    "campaign_binding": "ab" * 32,
    "environment": "alpaca_paper",
    "intent_id": "intent_synth_0001",
}


def test_contract_is_v7() -> None:
    assert CONTRACT_VERSION == "lane4a.trade_completion.7"


def test_new_identity_uses_lane2_prefix_and_distinct_writer_token() -> None:
    broker_id = authoritative_broker_client_order_id(**MATERIAL)
    writer = writer_client_order_id(MATERIAL["intent_id"])
    assert broker_id.startswith("lane2")
    assert writer.startswith("client_")
    assert broker_id != writer
    assert classify_stored_identity(broker_id) == AUTHORITATIVE_BROKER
    assert classify_stored_identity(writer) == HISTORICAL_WRITER_TOKEN


def test_identity_is_restart_stable_and_binds_account_campaign_environment() -> None:
    first = authoritative_broker_client_order_id(**MATERIAL)
    second = authoritative_broker_client_order_id(**MATERIAL)
    assert first == second
    other_account = dict(MATERIAL, account_binding="ef" * 32)
    other_campaign = dict(MATERIAL, campaign_id="campaign_paper_002")
    other_environment = dict(MATERIAL, environment="other_paper")
    assert authoritative_broker_client_order_id(**other_account) != first
    assert authoritative_broker_client_order_id(**other_campaign) != first
    assert authoritative_broker_client_order_id(**other_environment) != first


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


def test_authoritative_reconstruction_requires_exact_stored_identity() -> None:
    broker_id = authoritative_broker_client_order_id(**MATERIAL)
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
            **dict(MATERIAL, account_binding="11" * 32),
        )
    assert caught.value.code == "BROKER_IDENTITY_CONFLICT"


def test_forged_or_writer_identities_are_rejected() -> None:
    with pytest.raises(TradeCompletionDurabilityRejected) as forged:
        classify_stored_identity("lane2synthinstructionidentity01")
    assert forged.value.code == "IDENTITY_REJECTED"
    with pytest.raises(TradeCompletionDurabilityRejected) as client:
        classify_stored_identity("client_short")
    assert client.value.code == "IDENTITY_REJECTED"
    intent_id = canonical_token("intent", "rcpt_synth_0001")
    assert writer_client_order_id(intent_id).startswith("client_")
