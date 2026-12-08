# Lane 2 consumer contract for broker correlation

This is the persistence contract for Lane 2. It is not broker request
construction, not provider-response interpretation, and not permission to
submit an order. The caller-owned rules in
`docs/lane4/persistence_integration_contract.md` still apply.

Real PostgreSQL execution of this module is `NOT_RUN`. Offline tests use a
synthetic connection. `ORDER_DURABILITY_UNAVAILABLE` remains the production
stop until this mechanism is integrated and a later real-database grant
passes.

## Callable interface

Module: `swingtrade.execution_ledger_correlation`.

`client_order_identity(intent, *, environment, account_namespace, campaign) -> str`

Pure function. `intent` is an `OrderIntent` whose `mode` is `DRY_RUN` and
whose `idempotency_key` equals `canonical_dispatch_key(intent)`. The other
three arguments are lowercase labels matching `^[a-z][a-z0-9_]{0,31}$`.
They are not account numbers, credentials, or raw broker identifiers.
`live`, `live_shadow`, `paper`, `sim`, and `production` are rejected, as is
any label that starts with `live`.

`admit_correlation(connection, intent, *, environment, account_namespace, campaign, event_id) -> CorrelationRecord`

`advance_correlation(connection, intent_id, proposed, *, event_id) -> CorrelationRecord`

`record_unknown_acknowledgement(connection, intent_id, *, event_id) -> CorrelationRecord`

`note_inventory(connection, intent_id, inventory, *, event_id) -> CorrelationRecord`

`reconcile_correlation(connection, intent_id) -> CorrelationRecord | None`

`campaign_admission_count(connection, *, environment, account_namespace, campaign) -> int`

`inventory_readiness(connection, intent_id) -> InventoryReadiness`

`event_id` uses the same label pattern. Lane 2 supplies it. The module does
not mint a random id.

## Return values

`CorrelationRecord` carries `client_order_identity`, `intent_id`,
`decision_id`, `dispatch_key`, `environment`, `account_namespace`,
`campaign`, `recovery_state`, `inventory`, `restart_class`, and `inserted`.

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
broker retry. `record_unknown_acknowledgement` is the only record of an
ambiguous broker response, and its restart class is
`RECONCILE_BEFORE_ANY_SEND`.

## Failure classification

`LedgerRejected` means the value was refused before SQL. `LedgerConflict`
means stored identity, a recovery edge, or a partial admission does not
match. The savepoint is rolled back. `LedgerUnavailable` means the storage
outcome is unknown. Lane 2 does not infer success.

## Campaign counts and inventory

`campaign_admission_count` counts first admissions for one environment,
account namespace, and campaign. Replay does not increment it. This module
does not delete those rows and does not apply Alpaca price, share, or
session limits. Lane 2 compares the count with the campaign envelope.

Open-order inventory is ready for Lane 2 to interpret only when
`inventory_readiness.known` is true. Unknown, stale, and absent inventory
fail closed. A known inventory still does not authorize dispatch.

## What stays with Lane 2

Lane 2 builds the Alpaca request, reads the provider response, and decides
whether a response is an acknowledgement, a rejection, or an ambiguous
outcome. It then calls `advance_correlation`,
`record_unknown_acknowledgement`, or `note_inventory`. This module stores
that classification. It does not parse broker payloads.

## Schema

Revision `0004_instruction_receipts` is sufficient. Identity bindings use
`idempotency_records` keys `v1:broker_identity:*`. Recovery and inventory
use append-only `domain_events` with `aggregate_type = broker_correlation`.
No new migration is required. The outbox is not broker dispatch authority.

## Real-database acceptance plan

Status: `NOT_RUN`. Do not execute this plan under the M4B offline grant.

A later attended grant may run the new correlation cases once, against the
already-migrated dedicated cluster only:

- host `127.0.0.1`, port `5433`, database `swingtrade_receipt_test`
- role `swingtrade_migrator`
- system identifier `7707684291752896980`
- revision already `0004_instruction_receipts`
- no Alembic, no role creation, no grant changes, no port `5432`

Use synthetic identities only. After the test, delete only the
`broker_correlation` events and `v1:broker_identity:` idempotency rows the
test inserted. Leave the historical `order_intents` row in place. A fresh
connection must still report revision `0004_instruction_receipts`. Stop the
dedicated service and leave it Manual. This plan is not authorization.
