# Lane 2 consumer contract for broker correlation

This is the persistence contract for Lane 2. It is not broker request
construction, not provider-response interpretation, and not permission to
submit an order. The caller-owned rules in
`docs/lane4/persistence_integration_contract.md` still apply.

Offline tests use a synthetic connection. The gated real-database suite is
`tests/integration/test_postgres_correlation_durability.py`. A skip is
`NOT_RUN`. `ORDER_DURABILITY_UNAVAILABLE` remains the production stop.
This contract does not authorize a PAPER or LIVE order.

## Callable interface

Module: `swingtrade.execution_ledger_correlation`.

`client_order_identity(intent, *, environment, account_namespace, campaign) -> str`

Pure function. `intent` is an `OrderIntent` whose `mode` is `DRY_RUN` and
whose `idempotency_key` equals `canonical_dispatch_key(intent)`. The other
three arguments are lowercase labels matching `^[a-z][a-z0-9_]{0,31}$`.
They are not account numbers, credentials, or raw broker identifiers.
`live`, `live_shadow`, `paper`, `sim`, and `production` are rejected, as is
any label that starts with `live`.

`admit_correlation(connection, intent, *, environment, account_namespace, campaign, broker_client_order_id, event_id) -> CorrelationRecord`

`broker_client_order_id` is the string returned by
`swingtrade.broker_client_order.broker_client_order_id`. That function is the
order builder's existing rule: `lane2` plus an idempotency key of 1 to 100
characters from letters, digits, `-`, and `_`. Lane 2 passes the same value
it would send as the broker `client_order_id`. A canonical dispatch key
contains `:` and is rejected by that function. This module does not hash,
strip, or otherwise rewrite the dispatch key into a broker id.

`advance_correlation(connection, intent_id, proposed, *, event_id) -> CorrelationRecord`

`record_unknown_acknowledgement(connection, intent_id, *, event_id) -> CorrelationRecord`

`record_broker_observation(connection, intent_id, *, broker_order_id, broker_status, filled_qty, event_id) -> CorrelationRecord`

`note_inventory(connection, intent_id, inventory, *, event_id) -> CorrelationRecord`

`reconcile_correlation(connection, intent_id) -> CorrelationRecord | None`

`campaign_admission_count(connection, *, environment, account_namespace, campaign) -> int`

`inventory_readiness(connection, intent_id) -> InventoryReadiness`

`event_id` uses the same label pattern. Lane 2 supplies it. The module does
not mint a random id.

## Return values

`CorrelationRecord` carries `client_order_identity`, `broker_client_order_id`,
`intent_id`, `decision_id`, `dispatch_key`, `environment`, `account_namespace`,
`campaign`, `recovery_state`, `inventory`, `restart_class`, `inserted`,
`broker_order_id`, `broker_status`, `filled_qty`, and
`acknowledgement_evidence`.

`client_order_identity` starts with `coi1:` and is the internal persistence
id. `broker_client_order_id` starts with `lane2` and is the broker id. They
are stored on every event and must not change. `broker_order_id`,
`broker_status`, and `filled_qty` are absent until Lane 2 records an
observation. Once `broker_order_id` is stored, a different id conflicts.
Filled quantity may increase and must not decrease. `acknowledgement_evidence`
is `NONE` until an ambiguous acknowledgement is recorded, and a later event
cannot clear `AMBIGUOUS`.

`authorizes_submission`, `may_resubmit`, and `dispatch_eligible` are false.
Lane 2 must not treat a record as a broker acknowledgement or as permission
to call Alpaca.

`inserted is True` means this call wrote rows in the still-open transaction.
`inserted is False` means the same correlation was replayed. Neither value
confirms a commit. A second admission of the same identity or intent with a
different document, including a different `event_id`, raises `LedgerConflict`
and does not create another logical order. Replay uses the original document.

`reconcile_correlation` returns `None` when no committed correlation exists.
`InventoryReadiness.known` is true only for explicit `OPEN` or `CLOSED`.
`ABSENT`, `UNKNOWN`, and `STALE` are not known.

## Transaction ownership and commit confirmation

Lane 2 opens the connection, begins the transaction, and calls these
functions. The module does not commit or roll back that transaction. After
`commit()` returns, Lane 2 opens a new connection and calls
`reconcile_correlation`. That read is the durable confirmation.

If `commit()` raises or its acknowledgement is lost, Lane 2 does not submit
or resubmit the order. It reconciles on a new connection. A visible record
is the durable outcome. `None` means the admission is absent. Replaying
`admit_correlation` after a confirmed absence is a new local write, not a
broker retry. `record_unknown_acknowledgement` stores `acknowledgement_evidence` as
`AMBIGUOUS` and its restart class is `RECONCILE_BEFORE_ANY_SEND`. Later
events keep that evidence. `record_broker_observation` stores the broker
order id, status, and filled quantity Lane 2 has already classified. Neither
call authorizes a resubmit.

## Failure classification

`LedgerRejected` means the value was refused before SQL. `LedgerConflict`
means stored identity, a recovery edge, or a partial admission does not
match. The savepoint is rolled back. `LedgerUnavailable` means the storage
outcome is unknown. Lane 2 does not infer success.

## Campaign counts and inventory

`campaign_admission_count` counts first admissions for one environment,
account namespace, and campaign. Replay does not increment it. There is no
delete. `CAMPAIGN_ACCOUNTING` is `SERIALIZED_DURABLE_COUNT`. Admission and
the count take the same transaction-scoped advisory lock for that campaign,
so a count and an admission in one caller transaction cannot both observe a
stale count while another admission of that campaign commits. The lock is
the specified serialization mechanism. The gated PostgreSQL suite remains
`NOT_RUN`, so this is not a completed database acceptance.
`LIMIT_ENFORCEMENT` is `CALLER`. The database does not
reject an admission because a numeric campaign limit was reached. Lane 2
reads the count in that same transaction, compares it with the ADR-0012
envelope, and rolls back when its own limit is already met.

`inventory_readiness.known` is true only when an explicit `OPEN` or `CLOSED`
observation is stored. `fresh` is false. No observation timestamp or
generation is stored. `known` is not evidence that the broker inventory is
current. Unknown, stale, and absent observations fail closed. A known
observation still has `dispatch_eligible` false and does not authorize
submission. Lane 2 must supply current provider evidence before treating
inventory as fresh.

## Persisted intent and receipts

`admit_correlation` reads `order_intents` in the caller transaction. The row
must match `intent_id`, the canonical dispatch key, `decision_id`, and
`DRY_RUN`. A missing or different row raises `LedgerConflict` before the
correlation savepoint. The accepted persistence contract does not delegate
that check to the caller. ADR-0012 asks for intent and idempotency
correlation. It does not require an instruction-receipt foreign key, and
this record does not add one. Instruction receipts stay in the M4A receipt
store.

Replay compares each `domain_events` row's `event_id`, `aggregate_id`, and
`aggregate_version` with the canonical JSON. A disagreement or a non-object
payload raises `LedgerConflict`. The campaign count uses that same check, so
a malformed admission fails the count instead of being omitted.

## What stays with Lane 2

Lane 2 builds the broker request with `broker_client_order_id`, reads the
provider response, and decides whether a response is an acknowledgement, a
rejection, or an ambiguous outcome. It then calls `advance_correlation`,
`record_unknown_acknowledgement`, `record_broker_observation`, or
`note_inventory`. This module stores that classification. It does not parse
broker payloads.

Lane 2 still owns these PAPER adaptations. This module does not relax
`DRY_RUN` or the environment-label rejection to make them possible:

- Translate a stored correlation into an Alpaca request only after a later
  authorization lifts `ORDER_DURABILITY_UNAVAILABLE`. The stored mode remains
  `DRY_RUN`.
- Apply the daily, session, order, and position limits. Use
  `campaign_admission_count` inside the same transaction as
  `admit_correlation`. The lock makes that count stable. It does not enforce
  the limit.
- Prove current open-order inventory from the provider. A stored `OPEN`
  observation is not that proof, because `fresh` stays false.
- Pass the existing `lane2` client-order id into `admit_correlation`.
  `client_order_identity` is only the internal persistence id. Sending it
  to the broker would be a different identity.

## Schema

Revision `0004_instruction_receipts` is sufficient. Identity bindings use
`idempotency_records` keys `v1:broker_identity:*`. Recovery and inventory
use append-only `domain_events` with `aggregate_type = broker_correlation`.
No new migration is required. The outbox is not broker dispatch authority.

## Real-database acceptance plan

The gated suite covers separate connections, one durable winner, conflicting
documents, serialized campaign counts, rollback, lost-commit reconciliation,
append-only recovery, unknown acknowledgement, projection integrity,
fail-closed inventory, and `LIVE` rejection. Until that suite has been
executed under the named grant, its result is `NOT_RUN`.

The attended target remains the already-migrated dedicated cluster only:

- host `127.0.0.1`, port `5433`, database `swingtrade_receipt_test`
- role `swingtrade_migrator`
- system identifier `7707684291752896980`
- revision already `0004_instruction_receipts`
- no Alembic, no role creation, no grant changes, no port `5432`

Use synthetic identities only. After the test, delete only the domain
events, outbox rows, idempotency rows, and order-intent rows whose intent id
the test created. Leave every pre-existing row, including the historical
`order_intents` row, in place. A fresh connection must still report revision
`0004_instruction_receipts`. Stop the dedicated service and leave it Manual.
This paragraph is not a substitute for the Operator's test grant.
