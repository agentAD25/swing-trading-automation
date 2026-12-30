-- Lane 4A additive durability schema.
-- Not an Alembic revision on the guarded 0001-0004 chain.
-- Disposable local PostgreSQL only. Not operational deployment authority.

CREATE TABLE IF NOT EXISTS lane4a_trade_ideas (
    source_instruction_id TEXT PRIMARY KEY,
    source_content_digest CHAR(64) NOT NULL,
    source_fingerprint CHAR(64) NOT NULL,
    classification TEXT NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL,
    UNIQUE (source_content_digest, source_instruction_id)
);

CREATE TABLE IF NOT EXISTS lane4a_approval_requests (
    approval_request_id TEXT PRIMARY KEY,
    source_instruction_id TEXT NOT NULL REFERENCES lane4a_trade_ideas (source_instruction_id),
    source_content_digest CHAR(64) NOT NULL,
    campaign_id TEXT NOT NULL,
    completion_revision INTEGER NOT NULL,
    approval_state TEXT NOT NULL,
    email_state TEXT NOT NULL,
    broker_state TEXT NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    revoked BOOLEAN NOT NULL DEFAULT FALSE,
    attended_confirmed BOOLEAN NOT NULL DEFAULT FALSE,
    current_economics_digest CHAR(64),
    approval_receipt_id TEXT UNIQUE,
    UNIQUE (source_instruction_id, completion_revision)
);

CREATE TABLE IF NOT EXISTS lane4a_send_attempts (
    send_attempt_id TEXT PRIMARY KEY,
    approval_request_id TEXT NOT NULL REFERENCES lane4a_approval_requests (approval_request_id),
    outgoing_message_id TEXT NOT NULL UNIQUE,
    outcome TEXT NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS lane4a_replies (
    reply_id TEXT PRIMARY KEY,
    approval_request_id TEXT NOT NULL REFERENCES lane4a_approval_requests (approval_request_id),
    source_content_digest CHAR(64) NOT NULL,
    authenticated BOOLEAN NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS lane4a_economics_revisions (
    approval_request_id TEXT NOT NULL REFERENCES lane4a_approval_requests (approval_request_id),
    completion_revision INTEGER NOT NULL,
    economics_digest CHAR(64) NOT NULL,
    canonical_economics JSONB NOT NULL,
    superseded BOOLEAN NOT NULL DEFAULT FALSE,
    PRIMARY KEY (approval_request_id, completion_revision),
    UNIQUE (economics_digest, approval_request_id, completion_revision)
);

CREATE TABLE IF NOT EXISTS lane4a_approval_receipts (
    approval_receipt_id TEXT PRIMARY KEY,
    approval_request_id TEXT NOT NULL UNIQUE REFERENCES lane4a_approval_requests (approval_request_id),
    economics_digest CHAR(64) NOT NULL,
    receipt_digest CHAR(64),
    completion_revision INTEGER NOT NULL,
    accepted_at TIMESTAMPTZ NOT NULL
);

ALTER TABLE lane4a_approval_receipts
    ADD COLUMN IF NOT EXISTS receipt_digest CHAR(64);

CREATE TABLE IF NOT EXISTS lane4a_execution_handoffs (
    handoff_id TEXT PRIMARY KEY,
    approval_receipt_id TEXT NOT NULL UNIQUE REFERENCES lane4a_approval_receipts (approval_receipt_id),
    intent_id TEXT NOT NULL UNIQUE,
    client_order_id TEXT NOT NULL UNIQUE,
    campaign_id TEXT NOT NULL,
    economics_digest CHAR(64) NOT NULL,
    admission_digest CHAR(64) NOT NULL,
    consumed BOOLEAN NOT NULL DEFAULT FALSE,
    lease_owner TEXT,
    lease_expires_at TIMESTAMPTZ,
    claim_generation INTEGER NOT NULL DEFAULT 0,
    broker_state TEXT NOT NULL,
    account_namespace TEXT,
    account_binding CHAR(64),
    campaign_binding CHAR(64),
    requested_entry_qty TEXT,
    execution_frozen BOOLEAN NOT NULL DEFAULT FALSE,
    UNIQUE (approval_receipt_id, economics_digest)
);

CREATE TABLE IF NOT EXISTS lane4a_broker_orders (
    broker_record_id TEXT PRIMARY KEY,
    handoff_id TEXT NOT NULL REFERENCES lane4a_execution_handoffs (handoff_id),
    role TEXT NOT NULL,
    intended_spec JSONB NOT NULL,
    broker_status TEXT,
    broker_order_id TEXT,
    fill_quantity TEXT NOT NULL DEFAULT '0',
    protection_status TEXT NOT NULL,
    parent_record_id TEXT,
    UNIQUE (handoff_id, role, broker_record_id)
);

CREATE UNIQUE INDEX IF NOT EXISTS lane4a_broker_orders_provider_uidx
    ON lane4a_broker_orders (broker_order_id)
    WHERE broker_order_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS lane4a_reconciliations (
    reconciliation_id TEXT PRIMARY KEY,
    handoff_id TEXT NOT NULL UNIQUE REFERENCES lane4a_execution_handoffs (handoff_id),
    outcome TEXT NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS lane4a_audit_events (
    event_id TEXT PRIMARY KEY,
    aggregate_type TEXT NOT NULL,
    aggregate_id TEXT NOT NULL,
    aggregate_version INTEGER NOT NULL,
    kind TEXT NOT NULL,
    payload JSONB NOT NULL,
    UNIQUE (aggregate_type, aggregate_id, aggregate_version)
);

ALTER TABLE lane4a_execution_handoffs
    ADD COLUMN IF NOT EXISTS account_namespace TEXT;
ALTER TABLE lane4a_execution_handoffs
    ADD COLUMN IF NOT EXISTS account_binding CHAR(64);
ALTER TABLE lane4a_execution_handoffs
    ADD COLUMN IF NOT EXISTS campaign_binding CHAR(64);
ALTER TABLE lane4a_execution_handoffs
    ADD COLUMN IF NOT EXISTS requested_entry_qty TEXT;
ALTER TABLE lane4a_execution_handoffs
    ADD COLUMN IF NOT EXISTS execution_frozen BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE lane4a_execution_handoffs
    ADD COLUMN IF NOT EXISTS receipt_digest CHAR(64);
ALTER TABLE lane4a_execution_handoffs
    ADD COLUMN IF NOT EXISTS max_notional TEXT;
ALTER TABLE lane4a_execution_handoffs
    ADD COLUMN IF NOT EXISTS authorization_ref TEXT;
ALTER TABLE lane4a_execution_handoffs
    ADD COLUMN IF NOT EXISTS broker_idempotency_identity TEXT;
ALTER TABLE lane4a_execution_handoffs
    ADD COLUMN IF NOT EXISTS last_broker_outcome TEXT;

CREATE TABLE IF NOT EXISTS lane4a_fill_events (
    fill_event_id TEXT PRIMARY KEY,
    handoff_id TEXT NOT NULL REFERENCES lane4a_execution_handoffs (handoff_id),
    broker_order_id TEXT NOT NULL,
    client_order_id TEXT NOT NULL,
    role TEXT NOT NULL,
    cumulative_qty TEXT NOT NULL,
    incremental_qty TEXT NOT NULL,
    observed_at TIMESTAMPTZ NOT NULL,
    payload_digest CHAR(64) NOT NULL,
    applied BOOLEAN NOT NULL,
    account_binding CHAR(64),
    reservation_id TEXT,
    UNIQUE (handoff_id, broker_order_id, fill_event_id)
);

ALTER TABLE lane4a_fill_events
    ADD COLUMN IF NOT EXISTS account_binding CHAR(64);
ALTER TABLE lane4a_fill_events
    ADD COLUMN IF NOT EXISTS reservation_id TEXT;
ALTER TABLE lane4a_fill_events
    ADD COLUMN IF NOT EXISTS fill_price TEXT;
ALTER TABLE lane4a_fill_events
    ADD COLUMN IF NOT EXISTS fill_value TEXT;

CREATE TABLE IF NOT EXISTS lane4a_position_accounting (
    handoff_id TEXT PRIMARY KEY REFERENCES lane4a_execution_handoffs (handoff_id),
    requested_entry_qty TEXT NOT NULL,
    cumulative_entry_fills TEXT NOT NULL,
    cumulative_exit_fills TEXT NOT NULL,
    outstanding_exit_reservations TEXT NOT NULL,
    accounting_revision INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS lane4a_exit_reservations (
    reservation_id TEXT PRIMARY KEY,
    handoff_id TEXT NOT NULL REFERENCES lane4a_execution_handoffs (handoff_id),
    exit_kind TEXT NOT NULL,
    quantity TEXT NOT NULL,
    state TEXT NOT NULL,
    coverage_group TEXT,
    created_at TIMESTAMPTZ NOT NULL,
    account_binding CHAR(64),
    claim_generation INTEGER,
    client_order_id TEXT,
    broker_order_id TEXT,
    original_quantity TEXT,
    filled_quantity TEXT,
    coverage_verified BOOLEAN NOT NULL DEFAULT FALSE,
    replacement_reservation_id TEXT,
    UNIQUE (handoff_id, reservation_id)
);

ALTER TABLE lane4a_exit_reservations
    ADD COLUMN IF NOT EXISTS account_binding CHAR(64);
ALTER TABLE lane4a_exit_reservations
    ADD COLUMN IF NOT EXISTS claim_generation INTEGER;
ALTER TABLE lane4a_exit_reservations
    ADD COLUMN IF NOT EXISTS client_order_id TEXT;
ALTER TABLE lane4a_exit_reservations
    ADD COLUMN IF NOT EXISTS broker_order_id TEXT;
ALTER TABLE lane4a_exit_reservations
    ADD COLUMN IF NOT EXISTS original_quantity TEXT;
ALTER TABLE lane4a_exit_reservations
    ADD COLUMN IF NOT EXISTS filled_quantity TEXT;
ALTER TABLE lane4a_exit_reservations
    ADD COLUMN IF NOT EXISTS coverage_verified BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE lane4a_exit_reservations
    ADD COLUMN IF NOT EXISTS replacement_reservation_id TEXT;

CREATE UNIQUE INDEX IF NOT EXISTS lane4a_exit_reservations_broker_uidx
    ON lane4a_exit_reservations (account_binding, broker_order_id)
    WHERE broker_order_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS lane4a_exit_arbitrations (
    arbitration_id TEXT PRIMARY KEY,
    handoff_id TEXT NOT NULL REFERENCES lane4a_execution_handoffs (handoff_id),
    trigger_kind TEXT NOT NULL,
    winner_reservation_id TEXT,
    outcome TEXT NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL,
    payload_digest CHAR(64)
);

ALTER TABLE lane4a_exit_arbitrations
    ADD COLUMN IF NOT EXISTS payload_digest CHAR(64);

CREATE TABLE IF NOT EXISTS lane4a_broker_order_accounting (
    handoff_id TEXT NOT NULL REFERENCES lane4a_execution_handoffs (handoff_id),
    account_binding CHAR(64) NOT NULL,
    broker_order_id TEXT NOT NULL,
    client_order_id TEXT NOT NULL,
    role TEXT NOT NULL,
    reservation_id TEXT,
    accepted_cumulative_qty TEXT NOT NULL,
    claim_generation INTEGER NOT NULL,
    PRIMARY KEY (handoff_id, broker_order_id, role),
    UNIQUE (account_binding, broker_order_id, role)
);

CREATE TABLE IF NOT EXISTS lane4a_exit_observations (
    observation_id TEXT PRIMARY KEY,
    handoff_id TEXT NOT NULL REFERENCES lane4a_execution_handoffs (handoff_id),
    reservation_id TEXT NOT NULL REFERENCES lane4a_exit_reservations (reservation_id),
    account_binding CHAR(64) NOT NULL,
    broker_order_id TEXT NOT NULL,
    client_order_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    payload_digest CHAR(64) NOT NULL,
    observed_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS lane4a_native_oco_evidence (
    evidence_id TEXT PRIMARY KEY,
    handoff_id TEXT NOT NULL REFERENCES lane4a_execution_handoffs (handoff_id),
    coverage_group TEXT NOT NULL,
    account_binding CHAR(64) NOT NULL,
    reservation_id_a TEXT NOT NULL,
    reservation_id_b TEXT NOT NULL,
    client_order_id_a TEXT NOT NULL,
    client_order_id_b TEXT NOT NULL,
    broker_order_id_a TEXT NOT NULL,
    broker_order_id_b TEXT NOT NULL,
    payload_digest CHAR(64) NOT NULL,
    observed_at TIMESTAMPTZ NOT NULL,
    UNIQUE (handoff_id, coverage_group)
);

CREATE TABLE IF NOT EXISTS lane4a_accounting_discrepancies (
    discrepancy_id TEXT PRIMARY KEY,
    handoff_id TEXT NOT NULL REFERENCES lane4a_execution_handoffs (handoff_id),
    kind TEXT NOT NULL,
    payload JSONB NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS lane4a_protected_plans (
    plan_id TEXT PRIMARY KEY,
    approval_receipt_id TEXT NOT NULL UNIQUE REFERENCES lane4a_approval_receipts (approval_receipt_id),
    approval_request_id TEXT NOT NULL REFERENCES lane4a_approval_requests (approval_request_id),
    economics_digest CHAR(64) NOT NULL,
    campaign_id TEXT NOT NULL,
    account_namespace TEXT NOT NULL,
    account_binding CHAR(64) NOT NULL,
    intended_protection JSONB NOT NULL,
    operationally_executable BOOLEAN NOT NULL DEFAULT FALSE,
    authorizes_submission BOOLEAN NOT NULL DEFAULT FALSE,
    recorded_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS lane4a_protected_lifecycles (
    handoff_id TEXT PRIMARY KEY REFERENCES lane4a_execution_handoffs (handoff_id),
    approval_receipt_id TEXT NOT NULL,
    economics_digest CHAR(64) NOT NULL,
    protection_model TEXT NOT NULL,
    order_class TEXT NOT NULL,
    parent_client_order_id TEXT NOT NULL,
    parent_broker_order_id TEXT,
    protection_state TEXT NOT NULL,
    activation_confirmed BOOLEAN NOT NULL DEFAULT FALSE,
    position_flat_confirmed BOOLEAN NOT NULL DEFAULT FALSE,
    cancellation_uncertain BOOLEAN NOT NULL DEFAULT FALSE,
    operationally_executable BOOLEAN NOT NULL DEFAULT FALSE,
    authorizes_submission BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE TABLE IF NOT EXISTS lane4a_protection_events (
    event_id TEXT PRIMARY KEY,
    handoff_id TEXT NOT NULL REFERENCES lane4a_execution_handoffs (handoff_id),
    kind TEXT NOT NULL,
    payload JSONB NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS lane4a_closing_economics (
    handoff_id TEXT PRIMARY KEY REFERENCES lane4a_execution_handoffs (handoff_id),
    stop_loss_price TEXT,
    take_profit_targets JSONB NOT NULL,
    protection_model TEXT NOT NULL,
    order_class TEXT NOT NULL,
    authorization_ref TEXT NOT NULL,
    economics_digest CHAR(64) NOT NULL
);

CREATE TABLE IF NOT EXISTS lane4a_fill_economics (
    handoff_id TEXT PRIMARY KEY REFERENCES lane4a_execution_handoffs (handoff_id),
    entry_average_price TEXT,
    exit_average_price TEXT,
    realized_paper_pnl TEXT,
    prices_complete BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE TABLE IF NOT EXISTS lane4a_broker_position_observations (
    observation_id TEXT PRIMARY KEY,
    handoff_id TEXT NOT NULL REFERENCES lane4a_execution_handoffs (handoff_id),
    account_binding CHAR(64) NOT NULL,
    evidence_kind TEXT NOT NULL,
    broker_position_qty TEXT,
    observed_at TIMESTAMPTZ NOT NULL
);
