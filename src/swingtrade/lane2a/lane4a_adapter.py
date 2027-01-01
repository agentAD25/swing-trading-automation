"""Read-only Lane 4A consumer mapping. Does not import unmerged Lane 4A runtime.

Lane 4A owns schema, admission, and outbox leases. This module records the
published v8 consumer interface. The isolated persistence adapter lives in
``lane4a_consumer`` and is not production runtime wiring. Operational
PostgreSQL is not opened here. Source compatibility is not operational
authorization.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from swingtrade.lane2a.errors import Lane2ARejected

LANE4A_CONTRACT_VERSION = "lane4a.trade_completion.8"
LANE4A_SCHEMA_VERSION = "lane3a.completion.1"
LANE4A_CONSUMER_MODULE = "swingtrade.lane4a.consumer"
LANE4A_OBSERVED_COMMIT = "b63e6981834bf96cbd8f38b5e9c8aff73ae3fb20"
LANE4A_OBSERVED_TREE = "bae54a0839b13f21490ebf4f4bdec9c87aaa22ae"
LANE4A_HISTORICAL_V7_COMMIT = "b1785bfc851c13638013af5d8aac5573b48398d0"
LANE4A_HISTORICAL_V7_TREE = "a2afbf4fc17d930f05028082a5253b474e59628d"
LANE4A_HISTORICAL_V6_COMMIT = "72b0470b7801584492f475ca0b869bf4581ba436"
LANE4A_HISTORICAL_V6_TREE = "069dbd521356871752e51069d0089b8397b8d3b8"
LANE4A_HISTORICAL_V6_PUBLICATION_COMMIT = "e40a09eb7fc4d133173ca43126865e6e8060cc4e"
LANE4A_HISTORICAL_V6_PUBLICATION_TREE = "09399ddd0a2b8af0ad4f56de147392cea8ba9469"
LANE4A_HISTORICAL_V5_COMMIT = "d047a300a5b57b27b9e8938143351689a4d3ddb8"
LANE4A_HISTORICAL_V5_TREE = "06c5d3589273dd74dc02645e480759ad34552528"
LANE4A_HISTORICAL_V4_COMMIT = "db46b61add7ce10d4ba93defef5538335cdcc925"
LANE4A_HISTORICAL_V4_TREE = "421181c826295240199438d02c8a6ba14540b0e3"
LANE4A_CERTIFIED_V3_COMMIT = "c38601e14101dc4c23cdbec6c80c214c2a3c591d"
LANE4A_CERTIFIED_V3_TREE = "0249fe58cb8eee23079890d441f570d6231d49ce"
LANE4A_HISTORICAL_V2_COMMIT = "b5e8edc6f8d4a9fcb8af9f4beead1a897975015b"
LANE4A_HISTORICAL_V2_TREE = "fb592f4980b5aec561af0d1b571eba49c2ca7e61"
LANE4A_AUTHORIZES_SUBMISSION = False
LANE4A_TRUST_BOUNDARY = "LANE4A_CALLER_BINDINGS_NOT_OPERATIONAL_GRANT"
LANE4A_INDEPENDENT_CERTIFICATION = "INDEPENDENT_EXACT_TREE_PASS"
LANE4A_INDEPENDENT_VERIFIER = "4eb5b6e1-0e7e-456d-b46d-2fe046928aca"
LANE4A_REMAINING_DEPENDENCY = (
    "Lane 1 integration of published Lane 4A v8 "
    f"{LANE4A_OBSERVED_COMMIT} / {LANE4A_OBSERVED_TREE}."
)

# Historical aliases retained so older Lane 2A records can still name the
# inspected v2 identity. v2 is not the current accounting contract.
LANE4A_PUBLISHED_COMMIT = LANE4A_OBSERVED_COMMIT
LANE4A_PUBLISHED_TREE = LANE4A_OBSERVED_TREE

REQUIRED_LANE4A_APIS = (
    "consumer_contract",
    "require_authenticated_approval",
    "require_existing_admission",
    "claim_exclusive_attempt",
    "claim_reconciliation_attempt",
    "persist_pre_dispatch",
    "persist_unknown",
    "persist_fill_event",
    "reserve_exit_quantity",
    "bind_exit_order",
    "persist_exit_observation",
    "persist_native_oco_evidence",
    "persist_coverage_evidence",
    "start_cancel_replace",
    "hold_unknown_exit",
    "release_exit",
    "arbitrate_competing_exit",
    "read_position_accounting",
    "reconcile_handoff_view",
    "consume_admitted_handoff",
    "store_protected_plan",
    "reconstruct_protected_lifecycle_view",
    "persist_parent_broker_identity",
    "persist_protection_event",
    "read_observed_fill_economics",
    "inspect_admission_capacity",
    "reconstruct_fresh_process_lifecycle_view",
    "read_per_order_accounting",
    "persist_broker_position_observation",
    "confirm_broker_ledger_terminal_agreement",
)

REQUIRED_CONSUMER_SIGNATURE_TOKENS: dict[str, tuple[str, ...]] = {
    "require_authenticated_approval": ("connection", "approval_request_id"),
    "require_existing_admission": ("grant",),
    "reconstruct_protected_lifecycle_view": ("connection", "handoff_id"),
    "persist_parent_broker_identity": ("broker_order_id", "recorded_at"),
    "persist_protection_event": ("kind", "payload", "recorded_at"),
    "read_observed_fill_economics": ("connection", "handoff_id"),
    "inspect_admission_capacity": ("campaign_id", "account_namespace", "daily_risk_id"),
    "reconstruct_fresh_process_lifecycle_view": ("connection", "handoff_id"),
    "read_per_order_accounting": ("connection", "handoff_id"),
    "persist_broker_position_observation": (
        "observation_id",
        "account_binding",
        "evidence_kind",
        "broker_position_qty",
        "observed_at",
    ),
    "confirm_broker_ledger_terminal_agreement": ("recorded_at",),
    "claim_exclusive_attempt": ("lease_owner", "now"),
    "claim_reconciliation_attempt": ("lease_owner", "now"),
    "persist_pre_dispatch": ("lease_owner", "claim_generation", "now"),
    "persist_unknown": ("lease_owner", "claim_generation", "now"),
    "persist_fill_event": ("lease_owner", "claim_generation", "now"),
    "reserve_exit_quantity": ("client_order_id", "account_binding", "reservation_id"),
    "bind_exit_order": ("broker_order_id", "client_order_id", "account_binding"),
    "persist_exit_observation": ("lease_owner", "claim_generation", "now"),
    "persist_native_oco_evidence": ("lease_owner", "claim_generation", "now"),
    "release_exit": ("observation_id", "account_binding"),
    "arbitrate_competing_exit": ("client_order_id", "account_binding"),
    "hold_unknown_exit": ("account_binding",),
    "read_position_accounting": ("connection", "handoff_id"),
    "reconcile_handoff_view": ("connection", "handoff_id"),
}

DURABILITY_PORT_MAPPING: dict[str, tuple[str, ...]] = {
    "require_authenticated_approval": ("require_authenticated_approval",),
    "require_admitted_handoff": (
        "require_existing_admission",
        "reconcile_handoff_view",
        "read_position_accounting",
    ),
    "claim_outbox": ("claim_exclusive_attempt", "claim_reconciliation_attempt"),
    "persist_pre_dispatch": ("persist_pre_dispatch",),
    "persist_ack": ("record_broker_observation", "persist_unknown"),
    "persist_state": ("persist_fill_event", "record_broker_observation", "persist_unknown"),
    "record_exit_intent": (
        "reserve_exit_quantity",
        "bind_exit_order",
        "hold_unknown_exit",
        "persist_exit_observation",
        "persist_native_oco_evidence",
        "release_exit",
    ),
    "restart_view": (
        "reconstruct_fresh_process_lifecycle_view",
        "read_per_order_accounting",
    ),
}

REQUIRED_LANE4A_FIELDS = (
    "approval_request_id",
    "source_instruction_id",
    "source_content_digest",
    "campaign_id",
    "completion_revision",
    "approval_receipt_id",
    "current_economics_digest",
    "handoff_id",
    "intent_id",
    "client_order_id",
    "admission_digest",
    "lease_owner",
    "claim_generation",
    "broker_state",
    "account_binding",
    "broker_fill_id",
    "broker_order_id",
    "reservation_id",
    "observation_id",
    "execution_frozen",
    "evidence_id",
)

REMAINING_DEPENDENCIES = (
    LANE4A_REMAINING_DEPENDENCY,
    "Guarded operational migration of the accepted 0005 schema",
    "Later specific economic authority for protected SELL execution",
    "Production runtime wiring remains unauthorized",
)

# Kept for snapshot compatibility. v4 publishes the accounting fields that
# v2 lacked. Remaining blockers are certification, integration, and grants.
MISSING_FOR_LANE2A_ACCOUNTING: tuple[str, ...] = ()


@dataclass(frozen=True)
class Lane4ACompatibility:
    contract_version: str
    published_commit: str
    published_tree: str
    authorizes_submission: bool
    required_apis: tuple[str, ...]
    missing_accounting_fields: tuple[str, ...]
    production_adapter_wired: bool
    independent_certification: str
    remaining_dependencies: tuple[str, ...]
    consumer_module: str
    durability_port_mapping: dict[str, tuple[str, ...]]


@dataclass(frozen=True)
class Lane4AFillEventMapping:
    """Typed Lane 2A fill mapped onto Lane 4A v6 FillEvent identity."""

    broker_fill_id: str
    broker_order_id: str
    client_order_id: str
    role: str
    cumulative_qty: Decimal
    account_binding: str
    reservation_id: str | None
    fill_price: Decimal | None = None

    @property
    def identity(self) -> str:
        return fill_event_identity(self.broker_order_id, self.broker_fill_id, self.role)


def inspect_published_contract() -> Lane4ACompatibility:
    """Return the read-only compatibility snapshot. Not an operational bind."""

    return Lane4ACompatibility(
        contract_version=LANE4A_CONTRACT_VERSION,
        published_commit=LANE4A_PUBLISHED_COMMIT,
        published_tree=LANE4A_PUBLISHED_TREE,
        authorizes_submission=LANE4A_AUTHORIZES_SUBMISSION,
        required_apis=REQUIRED_LANE4A_APIS,
        missing_accounting_fields=MISSING_FOR_LANE2A_ACCOUNTING,
        production_adapter_wired=False,
        independent_certification=LANE4A_INDEPENDENT_CERTIFICATION,
        remaining_dependencies=REMAINING_DEPENDENCIES,
        consumer_module=LANE4A_CONSUMER_MODULE,
        durability_port_mapping=dict(DURABILITY_PORT_MAPPING),
    )


def fill_event_identity(broker_order_id: str, broker_fill_id: str, role: str) -> str:
    """Lane 4A fill identity is scoped to the exact broker order and role."""

    if broker_order_id == "" or broker_fill_id == "" or role not in {"ENTRY", "EXIT"}:
        raise Lane2ARejected("FILL_EVENT_IDENTITY_REQUIRED")
    return f"{broker_order_id}|{broker_fill_id}|{role}"


def map_fill_event(
    *,
    fill_event_id: str,
    broker_order_id: str,
    client_order_id: str,
    role: str,
    cumulative_qty: Decimal,
    account_binding: str,
    reservation_id: str | None = None,
    bound_client_order_id: str | None = None,
    bound_broker_order_id: str | None = None,
    fill_price: Decimal | None = None,
) -> Lane4AFillEventMapping:
    """Map a Lane 2A fill onto the v6 consumer FillEvent. Fail closed on gaps."""

    if role == "EXIT":
        require_exit_fill_binding(
            reservation_id=reservation_id,
            client_order_id=client_order_id,
            broker_order_id=broker_order_id,
            bound_client_order_id=bound_client_order_id,
            bound_broker_order_id=bound_broker_order_id,
        )
    if len(account_binding) != 64 or any(
        char not in "0123456789abcdef" for char in account_binding
    ):
        raise Lane2ARejected("ACCOUNT_BINDING_REQUIRED")
    if not cumulative_qty.is_finite() or cumulative_qty < 0:
        raise Lane2ARejected("QUANTITY_REJECTED")
    if fill_price is not None and (not fill_price.is_finite() or fill_price <= 0):
        raise Lane2ARejected("FILL_PRICE_REJECTED")
    fill_event_identity(broker_order_id, fill_event_id, role)
    return Lane4AFillEventMapping(
        broker_fill_id=fill_event_id,
        broker_order_id=broker_order_id,
        client_order_id=client_order_id,
        role=role,
        cumulative_qty=cumulative_qty,
        account_binding=account_binding,
        reservation_id=reservation_id,
        fill_price=fill_price,
    )


def require_exit_fill_binding(
    *,
    reservation_id: str | None,
    client_order_id: str,
    broker_order_id: str,
    bound_client_order_id: str | None,
    bound_broker_order_id: str | None,
) -> None:
    """EXIT fills require a reservation bound to the same client and broker order."""

    if reservation_id is None or reservation_id == "":
        raise Lane2ARejected("EXIT_RESERVATION_REQUIRED")
    if client_order_id == "" or broker_order_id == "":
        raise Lane2ARejected("EXIT_ORDER_IDENTITY_REQUIRED")
    if bound_client_order_id != client_order_id or bound_broker_order_id != broker_order_id:
        raise Lane2ARejected("EXIT_ORDER_IDENTITY_MISMATCH")


def require_exit_reservation_identity(*, client_order_id: str) -> None:
    """Reserve and arbitration require the intended client order identity."""

    if client_order_id == "":
        raise Lane2ARejected("EXIT_ORDER_IDENTITY_REQUIRED")


def require_native_oco_evidence(
    *,
    client_order_id_a: str,
    client_order_id_b: str,
    broker_order_id_a: str,
    broker_order_id_b: str,
) -> None:
    """v6 native OCO de-duplication requires distinct bound broker identities."""

    identities = (
        client_order_id_a,
        client_order_id_b,
        broker_order_id_a,
        broker_order_id_b,
    )
    if any(item == "" for item in identities):
        raise Lane2ARejected("NATIVE_OCO_EVIDENCE_REQUIRED")
    if client_order_id_a == client_order_id_b or broker_order_id_a == broker_order_id_b:
        raise Lane2ARejected("NATIVE_OCO_EVIDENCE_REQUIRED")


def require_release_observation(observation_id: str | None) -> None:
    """Reservation release requires durable bound observation evidence."""

    if observation_id is None or observation_id == "":
        raise Lane2ARejected("RELEASE_EVIDENCE_REQUIRED")


def map_durability_port_method(method_name: str) -> tuple[str, ...]:
    mapped = DURABILITY_PORT_MAPPING.get(method_name)
    if mapped is None:
        raise Lane2ARejected("LANE4A_CONSUMER_MAPPING_ABSENT")
    return mapped
