# Lane 4 close-capacity and execution-economics contract

- Contract version: `lane4.close_capacity.7` / `lane4.execution_economics.2`
- Status: proposed. Default denied.
- Required Operator decision, not issued:
  `OPERATOR_LANE4_NEW_EXPOSURE_ADMISSION_CEILING_OPTION_A`
- `authorizes_submission` remains false.
- LIVE remains unauthorized.

## New exposure versus verified close

Until the Operator decision is accepted:

- `record_paper_intent` continues to count every admission, including SELL,
  against the existing 3/day and 8/campaign ceilings.
- `record_verified_close_intent` fail-closes.

Proposed, inactive rules:

- 3 new exposure admissions per New York trading day
- 8 new exposure admissions per campaign
- Verified risk-reducing closes use `tick_close` and do not consume those
  ceilings
- `side=SELL` alone is not an exemption
- No short creation, oversell, counter reset, or rewrite of historical
  admission records

A verified close requires an authenticated parent BUY, matching account
and campaign identity, known broker identity, actual filled quantity,
open position quantity, reserved close quantity, outstanding broker-child
exits, unresolved quantity, source authorization, and the existing
campaign advisory lock. UNKNOWN executions remain frozen. Grouped native
OCO or bracket reservation accounting requires durable child receipts bound
to the parent fill, then a nested observation whose child identities match
those receipts. Nested `oco` stores `coverage_group` equal to the parent
broker order id. Nested `bracket` stores an empty coverage group and is
looked up by parent broker order id. Two independent full-size SELL
reservations are not shared coverage. Open position and remaining close
quantity subtract authenticated protective child fills. A verified close
is denied while any close reservation remains outstanding. Protective
child fills and close-intent fills that share one broker order identity
are counted once. Excess protective fills remain durable and fail closed
on reconciliation. Caller
`coverage_verified=True`, provenance labels, and newly constructed
observation objects are not authentication. Reservation release requires a
stored terminal observation that matches the durable child receipt and, when
a close intent exists, the durable close-intent broker observation. A
cancellation request is not a release. `DISPOSABLE_TEST_OBSERVATION` is
rejected unless an isolated disposable test context is explicitly enabled.
Operational `BROKER_OBSERVATION` receipts require
`authenticated_close_capacity_producer()`. That context is trusted-producer
authorization, not broker-origin authenticity. A provenance string, object
type, caller digest, or extra database row is not authenticity. Late fill
after a terminal cancel persists the late observation and
`CLOSE_CAPACITY_FREEZE` on a NullPool connection that does not borrow the
caller's pool or campaign lock, then raises. Outer caller rollback does not
erase that freeze. `LedgerUnavailable` is not durable freeze evidence.

## Durable fill prices

Observations bind intent, digest, broker order, client order, side,
quantity, order type, cumulative fill quantity, broker-observed average,
observation time, terminal status, observation kind, and provenance.
Cumulative averages and individual fill prices are stored separately.
Missing averages stay empty. Partial-fill prices are not invented.
Incremental notional uses cumulative-difference accounting. A canceled
status cannot increase filled quantity. Conflicting, regressive, or
out-of-order observations freeze later writes. Realized P&L is recorded
only when both entry and exit cumulative averages are present.

Historical AAPL observed prices remain separate evidence until a governed
import procedure is accepted.

## Schema

Revision `0004_instruction_receipts` is sufficient. Observations and close
ticks use existing idempotency, intent, event, and outbox tables. Lane 4A
v5 remains the trade-completion schema. Proposed guarded `0005` stays
review-only and is not added to operational Alembic.

## Historical writer pin

`ATOMIC_WRITER_AUTHORIZED_BLOB` remains
`b84e99908dd4cc3261fe6b5a4cbe49830a5b4c48` for completed campaign
`LANE4ATWR01`. That pin is not the production MARKET writer
`fd70733ce925f45e12df45fb2daea26f14adff9a` and is not rebound by this
successor. The production writer blob is preserved. Successor HEAD already
fails `LANE4ATWR01` with `TEST_HASH_MISMATCH` because the historical pin
does not match `fd70733c`. No separate historical-pin rebind is required.
