# Lane 4 persistence integration contract

This is the caller contract for the persistence already in this source tree.
It is not an Operator integration decision, a migration procedure, or
permission to dispatch an order or read a mailbox.

The isolated test database, when used, is `127.0.0.1:5433`, database
`swingtrade_receipt_test`, role `swingtrade_migrator`, system identifier
`7707684291752896980`. Port `5432` and `postgresql-x64-16` stay untouched.
`DRY_RUN` is the only execution mode these writers accept.

## Who owns the connection

The caller opens the connection and starts the transaction before the first
Lane 4 call. `execution_ledger` and `PostgresReceiptStore` do not create an
engine, begin a transaction, commit, roll back the outer transaction, retry a
write, open a socket, or submit an order.

A returned value means the statement finished inside the still-open
transaction. It is not durable commit confirmation.

On any exception, the caller rolls back the outer transaction. On success,
the caller commits only when that business step is finished. Durable
confirmation is a new connection, opened after `commit()` returns, that reads
the same row. A lost or raised commit acknowledgement is not a retry: read
the later connection and reconcile. Do not issue the write again.

## DRY_RUN order intent, event, idempotency, and outbox

`record_dry_run_intent` writes one unit inside a savepoint: the canonical
`order_intents` row, the `order_intent.created.v1` domain event, the
idempotency row for the canonical economic input, and the outbox row in
`CREATED`. The intent mode must be `DRY_RUN`.

`DryRunPersistence.inserted is True` means that unit was inserted in the open
transaction. `inserted is False` means the same unit was already present and
was replayed. Neither value means the caller has committed.

`load_order_unit` reconciles those four stored rows. `None` means all four
are absent. A partial set raises `LedgerConflict`. `inserted` on a loaded
unit is `False` because the call did not insert. `load_idempotency`,
`load_outbox_state`, `load_order_events`, and `replay_order_intent` are
reads. The same stored events replay to the same state.

`remember_idempotency` and `append_order_event` return `None` when the
statement inserted a row. They return the stored record when the same content
is replayed. A different digest conflicts. `enqueue_outbox` uses the same
`None`-means-inserted convention.

`transition_outbox` moves a local outbox row along the pre-dispatch states.
`DISPATCHED` is rejected before SQL. An outbox row is not a broker call.

`LedgerRejected` means the value was refused before or without a durable
change. `LedgerConflict` means stored identity does not match. `LedgerUnavailable`
means the outcome is unknown; the message is the stable code and the caller
must not infer success or retry the write.

## Instruction receipts

`PostgresReceiptStore(connection).compare_and_insert(key, receipt)` inserts
only when `key` is absent. `None` means this statement inserted the row
inside the open transaction. A returned `InstructionReceipt` is the row
already stored; the same digest replays and a different digest leaves the
first writer in place. The store does not replace an existing row.

`ReceiptStoreUnavailable` is the sanitized failure. Its cause and context are
cleared. A malformed receipt is rejected before SQL.

The caller commits. A new connection then reads `instruction_receipts`. Until
that read, the insert is not durable confirmation.

## What other lanes do with this

Lane 2 and Lane 3 pass an already-open transaction into these functions and
commit or roll it back themselves. They do not migrate, stamp, or edit
`alembic_version`. They do not treat an uncommitted insert, an outbox row, or
a receipt as permission to submit an order or call Gmail.
