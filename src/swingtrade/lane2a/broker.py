"""Synthetic Alpaca PAPER broker for Lane 2A. No network and no LIVE host."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal

from swingtrade.alpaca_paper_campaign import LIVE_HOST, PAPER_HOST
from swingtrade.lane2a.errors import Lane2ARejected
from swingtrade.persistence import canonical_decimal

PAPER_ORDER_URL = f"https://{PAPER_HOST}/v2/orders"
ALLOWED_REQUEST_FIELDS = frozenset(
    {
        "symbol",
        "qty",
        "side",
        "type",
        "time_in_force",
        "limit_price",
        "stop_price",
        "client_order_id",
        "order_class",
        "take_profit",
        "stop_loss",
        "extended_hours",
    }
)
ACTIVE_LEG_STATUSES = frozenset({"accepted", "new", "partially_filled"})
HELD_OR_INACTIVE = frozenset({"held", "pending_new", "rejected", "canceled", "cancelled"})


class SyntheticLane2ABroker:
    """In-memory order book. Synthetic responses are not broker acceptance."""

    synthetic_boundary = True

    def __init__(self, *, fault: str | None = None) -> None:
        self.fault = fault
        self.orders: dict[str, dict[str, object]] = {}
        self.by_client: dict[str, str] = {}
        self.calls: list[dict[str, object]] = []
        self.position = Decimal("0")
        self.position_observed = True
        self._seq = 0
        self._fill_seq = 0

    def observe_position(self) -> Decimal | None:
        if self.fault == "position_missing" or not self.position_observed:
            return None
        return self.position

    def submit(self, request: Mapping[str, object], *, host: str = PAPER_HOST) -> dict[str, object]:
        if host == LIVE_HOST:
            raise Lane2ARejected("LIVE_HOST_DENIED")
        if host != PAPER_HOST:
            raise Lane2ARejected("HOST_DENIED")
        payload = dict(request)
        unknown = set(payload) - ALLOWED_REQUEST_FIELDS
        if unknown:
            raise Lane2ARejected("BROKER_PAYLOAD_UNSUPPORTED")
        self.calls.append(payload)
        client_id = str(payload.get("client_order_id", ""))
        if client_id == "":
            raise Lane2ARejected("CLIENT_ORDER_ID_REJECTED")
        if client_id in self.by_client:
            existing = self.orders[self.by_client[client_id]]
            return dict(existing)
        if self.fault == "reject":
            order = self._store(payload, status="rejected", filled="0")
            return order
        if self.fault == "unknown":
            raise TimeoutError
        if self.fault == "crash_after_post":
            self._store(payload, status="accepted", filled="0")
            raise TimeoutError
        if self.fault == "http_ok_unfilled":
            return self._store(payload, status="accepted", filled="0")
        status = "accepted"
        filled = "0"
        if self.fault == "partial":
            status = "partially_filled"
            qty = Decimal(str(payload.get("qty", "1")))
            filled = canonical_decimal(qty / Decimal("2"))
        order = self._store(payload, status=status, filled=filled)
        if payload.get("order_class") in {"bracket", "oto"}:
            self._attach_bracket_children(
                order,
                payload,
                accepted=self.fault not in {"stop_reject", "missing_stop"},
                omit_stop=self.fault == "missing_stop",
                omit_target=self.fault == "missing_target",
            )
            if self.fault == "target_reject":
                self._reject_child(order, "take_profit")
            if self.fault == "stop_reject":
                self._reject_child(order, "stop_loss")
        if payload.get("order_class") == "oco":
            self._attach_bracket_children(
                order,
                payload,
                accepted=self.fault not in {"stop_reject", "missing_stop"},
                omit_stop=self.fault == "missing_stop",
                omit_target=self.fault == "missing_target",
                held=False,
            )
            if self.fault == "target_reject":
                self._reject_child(order, "take_profit")
            if self.fault == "stop_reject":
                self._reject_child(order, "stop_loss")
            else:
                self._activate_children(order)
        return dict(order)

    def lookup(self, client_order_id: str) -> dict[str, object] | None:
        order_id = self.by_client.get(client_order_id)
        if order_id is None:
            return None
        return dict(self.orders[order_id])

    def fill(self, client_order_id: str, quantity: Decimal) -> dict[str, object]:
        """Apply a cumulative broker fill observation. Replay is idempotent."""

        order = self._require(client_order_id)
        qty = Decimal(str(order["qty"]))
        if quantity <= 0 or quantity > qty:
            raise Lane2ARejected("OVERFILL_DENIED")
        prior = Decimal(str(order.get("filled_qty", "0")))
        if quantity < prior:
            return dict(order)
        if quantity == prior and prior > 0:
            return dict(order)
        delta = quantity - prior
        order["filled_qty"] = canonical_decimal(quantity)
        order["status"] = "filled" if quantity == qty else "partially_filled"
        self._fill_seq += 1
        order["fill_event_id"] = f"{order['id']}:fill:{self._fill_seq}"
        if order.get("limit_price") not in {None, ""}:
            order["filled_avg_price"] = str(order["limit_price"])
        side = str(order["side"])
        if side == "buy":
            self.position += delta
        else:
            if delta > self.position:
                raise Lane2ARejected("OVERFILL_DENIED")
            self.position -= delta
        if order.get("order_class") in {"bracket", "oto"} and order["status"] == "filled":
            self._activate_children(order)
        return dict(order)

    def trigger_leg(self, parent_client_id: str, leg: str) -> dict[str, object]:
        parent = self._require(parent_client_id)
        legs = parent.get("legs")
        if not isinstance(legs, list):
            raise Lane2ARejected("PROTECTION_GAP")
        chosen: dict[str, object] | None = None
        for item in legs:
            if isinstance(item, dict) and item.get("leg") == leg:
                chosen = item
        if chosen is None:
            raise Lane2ARejected("PROTECTION_GAP")
        if str(chosen.get("status")) not in ACTIVE_LEG_STATUSES:
            raise Lane2ARejected("PROTECTION_GAP")
        qty = Decimal(str(chosen["qty"]))
        if qty > self.position:
            raise Lane2ARejected("OVERFILL_DENIED")
        chosen["status"] = "filled"
        chosen["filled_qty"] = canonical_decimal(qty)
        self._fill_seq += 1
        chosen["fill_event_id"] = f"{parent['id']}:{leg}:fill:{self._fill_seq}"
        observed_price = chosen.get("limit_price") or chosen.get("stop_price")
        if observed_price not in {None, ""}:
            chosen["filled_avg_price"] = str(observed_price)
        self.position -= qty
        for item in legs:
            if isinstance(item, dict) and item is not chosen:
                status = str(item.get("status"))
                if status in ACTIVE_LEG_STATUSES or status == "held":
                    item["status"] = "canceled"
        parent["status"] = "filled"
        return dict(parent)

    def partial_fill_leg(
        self, parent_client_id: str, leg: str, quantity: Decimal
    ) -> dict[str, object]:
        parent = self._require(parent_client_id)
        legs = parent.get("legs")
        if not isinstance(legs, list):
            raise Lane2ARejected("PROTECTION_GAP")
        chosen: dict[str, object] | None = None
        for item in legs:
            if isinstance(item, dict) and item.get("leg") == leg:
                chosen = item
        if chosen is None:
            raise Lane2ARejected("PROTECTION_GAP")
        if str(chosen.get("status")) not in ACTIVE_LEG_STATUSES | {"partially_filled"}:
            raise Lane2ARejected("PROTECTION_GAP")
        qty = Decimal(str(chosen["qty"]))
        prior = Decimal(str(chosen.get("filled_qty", "0")))
        if quantity <= prior or quantity > qty:
            raise Lane2ARejected("OVERFILL_DENIED")
        delta = quantity - prior
        if delta > self.position:
            raise Lane2ARejected("OVERFILL_DENIED")
        chosen["filled_qty"] = canonical_decimal(quantity)
        chosen["status"] = "filled" if quantity == qty else "partially_filled"
        self._fill_seq += 1
        chosen["fill_event_id"] = f"{parent['id']}:{leg}:fill:{self._fill_seq}"
        self.position -= delta
        return dict(parent)

    def observe_simultaneous_leg_fills(self, parent_client_id: str) -> dict[str, object]:
        """Record a contradictory observation. Sibling cancellation is not inferred."""

        parent = self._require(parent_client_id)
        legs = parent.get("legs")
        if not isinstance(legs, list) or len(legs) < 2:
            raise Lane2ARejected("PROTECTION_GAP")
        for item in legs:
            if isinstance(item, dict):
                item["status"] = "filled"
                item["filled_qty"] = str(item.get("qty", "1"))
        parent["status"] = "filled"
        return dict(parent)

    def cancel(self, client_order_id: str) -> dict[str, object]:
        order = self._require(client_order_id)
        if self.fault == "cancel_uncertain":
            raise TimeoutError
        legs = order.get("legs")
        if order["status"] == "filled" and isinstance(legs, list):
            for item in legs:
                if isinstance(item, dict) and item.get("status") not in {"filled"}:
                    item["status"] = "canceled"
            return dict(order)
        if order["status"] in {"filled", "canceled", "expired", "rejected"}:
            return dict(order)
        order["status"] = "canceled"
        if isinstance(legs, list):
            for item in legs:
                if isinstance(item, dict) and item.get("status") not in {"filled"}:
                    item["status"] = "canceled"
        return dict(order)

    def replace(self, client_order_id: str, *, limit_price: str) -> dict[str, object]:
        order = self._require(client_order_id)
        if order["status"] not in {"accepted", "new", "held"}:
            raise Lane2ARejected("REPLACE_DENIED")
        order["limit_price"] = limit_price
        order["status"] = "accepted"
        return dict(order)

    def _store(self, payload: dict[str, object], *, status: str, filled: str) -> dict[str, object]:
        self._seq += 1
        order_id = f"synth-{self._seq}"
        order = {
            "id": order_id,
            "client_order_id": payload["client_order_id"],
            "symbol": payload.get("symbol", "AAPL"),
            "qty": str(payload.get("qty", "1")),
            "side": payload.get("side", "buy"),
            "type": payload.get("type", "limit"),
            "time_in_force": payload.get("time_in_force", "day"),
            "limit_price": payload.get("limit_price"),
            "status": status,
            "filled_qty": filled,
            "order_class": payload.get("order_class", "simple"),
            "legs": [],
            "fill_event_id": "",
        }
        self.orders[order_id] = order
        self.by_client[str(payload["client_order_id"])] = order_id
        return order

    def _attach_bracket_children(
        self,
        order: dict[str, object],
        payload: Mapping[str, object],
        *,
        accepted: bool,
        omit_stop: bool = False,
        omit_target: bool = False,
        held: bool = True,
    ) -> None:
        take = None if omit_target else payload.get("take_profit")
        stop = None if omit_stop else payload.get("stop_loss")
        qty = str(payload.get("qty", "1"))
        legs: list[dict[str, object]] = []
        parent_client = str(order.get("client_order_id") or "")
        parent_id = str(order.get("id") or "")
        if isinstance(take, dict):
            legs.append(
                {
                    "leg": "take_profit",
                    "status": "held" if held else "accepted",
                    "qty": qty,
                    "limit_price": take.get("limit_price"),
                    "filled_qty": "0",
                    "id": f"{parent_id}-take-profit",
                    "client_order_id": f"{parent_client}-take-profit",
                }
            )
        if isinstance(stop, dict):
            legs.append(
                {
                    "leg": "stop_loss",
                    "status": ("held" if held else "accepted") if accepted else "rejected",
                    "qty": qty,
                    "stop_price": stop.get("stop_price"),
                    "filled_qty": "0",
                    "id": f"{parent_id}-stop-loss",
                    "client_order_id": f"{parent_client}-stop-loss",
                }
            )
        order["legs"] = legs

    def _activate_children(self, order: dict[str, object]) -> None:
        legs = order.get("legs")
        if not isinstance(legs, list):
            return
        rejected = False
        for item in legs:
            if isinstance(item, dict) and item.get("status") == "held":
                item["status"] = "accepted"
            if isinstance(item, dict) and item.get("status") == "rejected":
                rejected = True
        if rejected:
            order["protection"] = "PROTECTION_GAP"
        else:
            order["protection"] = "PROTECTED"

    def _reject_child(self, order: dict[str, object], leg: str) -> None:
        legs = order.get("legs")
        if not isinstance(legs, list):
            return
        for item in legs:
            if isinstance(item, dict) and item.get("leg") == leg:
                item["status"] = "rejected"
        order["protection"] = "PROTECTION_GAP"

    def _require(self, client_order_id: str) -> dict[str, object]:
        order_id = self.by_client.get(client_order_id)
        if order_id is None:
            raise Lane2ARejected("ORDER_NOT_FOUND")
        return self.orders[order_id]


def classify_entry_response(
    response: Mapping[str, object], *, expected_client_order_id: str, expected_qty: Decimal
) -> tuple[str, Decimal | None]:
    """Map a broker payload to lifecycle state. HTTP success is not a fill."""

    if response.get("client_order_id") not in {None, expected_client_order_id}:
        raise Lane2ARejected("BROKER_IDENTITY_CONFLICT")
    status = str(response.get("status", ""))
    filled_raw = response.get("filled_qty", "0")
    filled = Decimal(str(filled_raw))
    if not filled.is_finite() or filled < 0:
        raise Lane2ARejected("DECIMAL_REJECTED")
    if status == "rejected":
        return "REJECTED", None
    if status in {"canceled", "cancelled"}:
        return "CANCELED", filled if filled > 0 else None
    if status == "expired":
        return "EXPIRED", filled if filled > 0 else None
    if status == "filled":
        if filled != expected_qty:
            return "UNKNOWN", None
        return "FILLED", filled
    if status == "partially_filled":
        if filled <= 0 or filled > expected_qty:
            return "UNKNOWN", None
        return "PARTIALLY_FILLED", filled
    if status in {"accepted", "new", "pending_new", "held"}:
        if filled > 0:
            return "UNKNOWN", None
        return "ACKNOWLEDGED", None
    return "UNKNOWN", None


def fill_event_id(response: Mapping[str, object], *, fallback: str) -> str:
    raw = response.get("fill_event_id")
    if isinstance(raw, str) and raw:
        return raw
    return fallback
