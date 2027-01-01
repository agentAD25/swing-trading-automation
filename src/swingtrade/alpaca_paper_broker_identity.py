"""Authoritative Lane 2 broker client-order identity.

Writer persistence tokens and Alpaca broker client-order ids are distinct.
This module does not submit, parse a second identity, or weaken ``lane2``
validation. Lane 4A may call these helpers so a new admission emits the
same broker id Lane 2 would persist.
"""

from __future__ import annotations

from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_order_sim import broker_client_order_id

IDENTITY_CONTRACT = "lane2.broker_client_order_id.1"
BROKER_ID_PREFIX = "lane2"


def require_lane2_broker_client_order_id(value: str) -> str:
    """Refuse any broker client-order id that is not a Lane 2 identity."""

    if type(value) is not str or value == "" or not value.startswith(BROKER_ID_PREFIX):
        raise GrantError("CLIENT_ORDER_ID_REJECTED")
    return value


def lane2_broker_client_order_id(instruction_identity: str) -> str:
    """Return the single Alpaca client-order id for one instruction identity."""

    return require_lane2_broker_client_order_id(
        broker_client_order_id(instruction_identity)
    )


def writer_token_is_not_broker_id(writer_client_order_id: str, broker_id: str) -> None:
    """Keep the persistence writer token distinct from the broker identity."""

    require_lane2_broker_client_order_id(broker_id)
    if writer_client_order_id == "" or writer_client_order_id == broker_id:
        raise GrantError("CLIENT_ORDER_ID_REJECTED")
    if writer_client_order_id.startswith(BROKER_ID_PREFIX):
        raise GrantError("CLIENT_ORDER_ID_REJECTED")
