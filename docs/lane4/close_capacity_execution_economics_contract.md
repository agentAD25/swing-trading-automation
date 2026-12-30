# Lane 4 close-capacity and execution-economics contract

- Contract version: `lane4.close_capacity.1` / `lane4.execution_economics.1`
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

A verified close requires an authenticated parent BUY, actual filled
quantity, reserved close quantity, unresolved exits, broker identity,
source authorization, and the existing campaign advisory lock.

## Durable fill prices

Observations bind intent, digest, broker order, client order, side,
quantity, order type, cumulative fill quantity, broker-observed average,
observation time, and terminal status. Missing averages stay empty.
Partial-fill prices are not invented. Conflicting quantity or average
freezes later observations. Realized P&L is recorded only when both
entry and exit averages are present.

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
