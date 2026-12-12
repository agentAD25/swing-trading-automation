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

`admit_correlation(connection, intent, *, environment, account_namespace, campaign, event_id) -> CorrelationRecord`

`advance_correlation(connection, intent_id, proposed, *, event_id) -> CorrelationRecord`

`record_unknown_acknowledgement(connection, intent_id, *, event_id) -> CorrelationRecord`

`note_inventory(connection, intent_id, inventory, *, event_id) -> CorrelationRecord`

`reconcile_correlation(connection, intent_id) -> CorrelationRecord | None`

`campaign_admission_count(connection, *, environment, account_namespace, campaign) -> int`

`inventory_readiness(connection, intent_id) -> InventoryReadiness`

`bind_broker_identity(connection, intent_id, *, broker_client_order_id, provider_namespace, event_id) -> CorrelationRecord`

`claim_exclusive_attempt(connection, intent_id, *, event_id) -> CorrelationRecord`

`record_submission_attempted(connection, intent_id, *, event_id) -> CorrelationRecord`

`record_provider_outcome(connection, intent_id, *, broker_order_id, broker_status, filled_qty, acknowledgement, event_id, rejection_classification=None) -> CorrelationRecord`

`admit_correlation` also accepts optional `broker_client_order_id` and
`provider_namespace`. Omit both for an M4B.1 admission. Supply both to bind
the broker identity in the first event. Supplying only one is rejected.

`broker_client_order_id` must be the exact string returned by Lane 2
`broker_client_order_id()`. The accepted spelling is `lane2` plus 1 to 100
letters, digits, hyphens, or underscores. It is not `coi1` and it is not
recomputed from a later implementation.

`event_id` uses the same label pattern. Lane 2 supplies it. The module does
not mint a random id.

## Return values

`CorrelationRecord` carries `client_order_identity`, `intent_id`,
`decision_id`, `dispatch_key`, `environment`, `account_namespace`,
`campaign`, `recovery_state`, `inventory`, `restart_class`, and `inserted`.

`authorizes_submission`, `may_resubmit`, and `dispatch_eligible` are false.
Lane 2 must not treat a record as permission to call Alpaca.

`CorrelationRecord` also carries `broker_client_order_id`,
`provider_namespace`, `broker_order_id`, `broker_status`, `filled_qty`,
`acknowledgement_evidence`, `rejection_classification`,
`authorized_quantity`, `instrument_id`, `side`, `binding_sufficiency`, and
`exclusive_attempt`.

`binding_sufficiency` is `COMPLETE` only when the stored broker-facing
identity and economic identity are present. It is `LEGACY_INSUFFICIENT` for
an older event that has no broker-facing identity. Legacy records load, and
their missing provider fields stay absent. They are not execution-ready and
cannot be claimed.

`acknowledgement_evidence` is `NONE`, `AMBIGUOUS`, `ACKNOWLEDGED`, or
`REJECTED`. `REJECTED` requires a short `rejection_classification` label.
The module does not store raw provider payloads.

`exclusive_attempt` is `ACQUIRED` only on the call that inserts `CLAIMED`.
`REPLAY` means the same claim event was repeated. `NOT_FRESH` means a claim
or later state was read back. A restart, a competing consumer, and a replay
must not treat `NOT_FRESH` or `REPLAY` as a new exclusive attempt.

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
account namespace, and campaign. Replay does not increment it. There is no
delete. `CAMPAIGN_ACCOUNTING` is `SERIALIZED_DURABLE_COUNT`. Admission and
the count take the same transaction-scoped advisory lock for that campaign.
The supported isolation contract is `READ_COMMITTED`
(`ISOLATION_CONTRACT`). Every public call reads
`current_setting('transaction_isolation')` and rejects any other level,
including repeatable read and serializable. Under read committed, the lock
is taken before the count, and that count sees admissions committed before
the lock. Lane 2 may read the count and admit in that same transaction.
This is durable admission counting. `LIMIT_ENFORCEMENT` is `CALLER`. The
database does not reject an admission because a numeric campaign limit was
reached. Lane 2 reads the count in that same transaction, compares it with
the ADR-0012 envelope, and rolls back when its own limit is already met.

That count is not an open-order count, a daily order count, a position
quantity, a cancellation count, a replacement count, or a session limit.
Those limits remain Lane 2's. This interface does not yet provide separate
durable counters for them.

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

Lane 2 builds the Alpaca request, reads the provider response, and decides
whether a response is an acknowledgement, a rejection, or an ambiguous
outcome. It then calls `advance_correlation`,
`record_unknown_acknowledgement`, or `note_inventory`. This module stores
that classification. It does not parse broker payloads.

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
- Choose the broker client-order id Alpaca will accept. `client_order_identity`
  is the persistence identity. It is not a substitute for Lane 2's request
  field.

## Schema

Revision `0004_instruction_receipts` is sufficient. Identity bindings use
`idempotency_records` keys `v1:broker_identity:*`. Recovery and inventory
use append-only `domain_events` with `aggregate_type = broker_correlation`.
No new migration is required. The outbox is not broker dispatch authority.

## Attempt ownership

The send sequence, once a later authorization exists, is: admit a complete
binding, advance to `ELIGIBLE_UNCLAIMED`, `claim_exclusive_attempt`, then
`record_submission_attempted` in the same transaction. Commit that
transaction before any provider call. A new connection must then
`reconcile_correlation`. `SUBMISSION_ATTEMPTED` has restart class
`RECONCILE_BEFORE_ANY_SEND`. It is a recovery boundary, not permission to
send. If the process stops after the provider may have received a request
and before the outcome is stored, the durable state remains
`SUBMISSION_ATTEMPTED` or a later unknown acknowledgement. Missing local
acknowledgement does not prove the provider did not receive an order, and
this module will not create a second exclusive attempt.

`record_provider_outcome` is accepted only after that boundary. Provider
order identity is immutable after the first non-null binding. Fills use
canonical decimals, must be finite and nonnegative, must not decrease, and
must not exceed the authorized order quantity. The same provider order id
cannot bind a second intent in the same provider, account, and environment.
Changing the campaign does not make a broker client id reusable in that
scope. A different account namespace or environment is a different scope.

## Real-database acceptance plan

The original gated cases cover separate connections, one durable winner,
conflicting documents, serialized campaign counts, rollback, lost-commit
reconciliation, append-only recovery, unknown acknowledgement, projection
integrity, fail-closed inventory, and `LIVE` rejection. M4B.1 executed
those 11 cases. The M4B.2 cases add broker-identity restart, cross-campaign
conflict, cross-account isolation, the attempt boundary, unknown and
acknowledged outcomes, conflicting provider order ids, repeatable-read
rejection, and a read-committed count followed by admission. Until those
new cases have been executed under the named grant, their result is
`NOT_RUN`. Offline tests do not replace that result.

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
