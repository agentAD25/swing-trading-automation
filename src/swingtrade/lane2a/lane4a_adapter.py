"""Read-only Lane 4A contract mapping. Does not import unmerged Lane 4A runtime.

Lane 4A owns schema, admission, and outbox leases. This adapter records the
published field/API requirements Lane 2A consumes. Operational PostgreSQL is
not opened here.
"""

from __future__ import annotations

from dataclasses import dataclass

LANE4A_CONTRACT_VERSION = "lane4a.trade_completion.2"
LANE4A_SCHEMA_VERSION = "lane3a.completion.1"
LANE4A_PUBLISHED_COMMIT = "b5e8edc6f8d4a9fcb8af9f4beead1a897975015b"
LANE4A_PUBLISHED_TREE = "fb592f4980b5aec561af0d1b571eba49c2ca7e61"
LANE4A_AUTHORIZES_SUBMISSION = False
LANE4A_TRUST_BOUNDARY = "LANE4A_CALLER_BINDINGS_NOT_OPERATIONAL_GRANT"

REQUIRED_LANE4A_APIS = (
    "load_request",
    "load_economics",
    "admit_handoff",
    "claim_handoff",
    "note_submission",
    "record_unknown_broker_outcome",
    "consume_handoff",
    "recover_handoff",
)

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
)

MISSING_FOR_LANE2A_ACCOUNTING = (
    "partial_and_cumulative_fill_event_identity",
    "exit_reservation_quantities",
    "open_position_versus_unfilled_entry",
    "concurrent_exit_arbitration_record",
    "account_id_on_execution_handoff",
    "protected_instruction_admission_refused_as_PROTECTION_UNSUPPORTED",
)


@dataclass(frozen=True)
class Lane4ACompatibility:
    contract_version: str
    published_commit: str
    published_tree: str
    authorizes_submission: bool
    required_apis: tuple[str, ...]
    missing_accounting_fields: tuple[str, ...]
    production_adapter_wired: bool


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
    )
