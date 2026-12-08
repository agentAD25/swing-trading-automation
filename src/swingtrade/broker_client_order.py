"""The existing broker client-order id. This module opens no network path.

The id is ``lane2`` plus the idempotency key the order builder already uses.
A canonical dispatch key contains ``:`` and is rejected. This module does not
hash or rewrite that key.
"""

from __future__ import annotations


def broker_client_order_id(idempotency_key: str) -> str:
    """Return the broker id, or raise ``ValueError`` when the key is illegal."""

    if idempotency_key == "" or len(idempotency_key) > 100:
        raise ValueError("CLIENT_ORDER_ID_REJECTED")
    if any(not (char.isalnum() or char in {"-", "_"}) for char in idempotency_key):
        raise ValueError("CLIENT_ORDER_ID_REJECTED")
    return f"lane2{idempotency_key}"
