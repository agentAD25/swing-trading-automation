# Lane 2 broker and runtime handoff

Lane 2A publishes this interface. Lane 2 owns production transport,
serializer wiring, scheduler invocation, and reconciliation. This document
does not enable the production route and does not authorize a broker POST.

## Closed production flag

`swingtrade.lane2a.autonomous.AUTONOMOUS_PROTECTED_ROUTE_ENABLED` is
`False`. `production_autonomous_route_enabled()` returns false.
`CURRENT_PRODUCTION_GRANT` keeps
`allow_stop/target/bracket/timed_exit/close_exit=false`.
Production serialization stays simple LIMIT DAY BUY until a later accepted
protected policy exists. ADR-0020 remains Proposed. ADR-0021 Option A is
not Path B authority.

## Serializer

Lane 2 must later consume `swingtrade.lane2a.serializer`:

- `serialize_entry(handoff, client_id, model)` for `NONE`, `BRACKET`,
  `OTO`, and `SEQUENTIAL_OCO_AFTER_FILL`
- `serialize_oco_exit(handoff, client_id, quantity)` for a native OCO
  after a verified fill
- `serialize_close_exit(handoff, client_id, quantity)` for a timed close
  after resting protection has been resolved

Economics come only from the admitted handoff. The serializer does not
invent stop, target, quantity, or price. Two independent full-quantity
SELL orders are not a substitute for native bracket, OTO, or OCO.

## Provider response

Lane 2 must return nested broker identities for parent and children:

- parent `id` and `client_order_id`
- child `id`, `client_order_id`, `leg`, `status`, and `filled_qty`
- `order_class` of `bracket`, `oto`, or `oco`

A caller-supplied coverage group is not native OCO proof. Isolated DRY_RUN
cannot originate genuine Alpaca native OCO
(`BROKER_NATIVE_OCO_UNSUPPORTED`). Sibling cancellation must be observed
from the broker payload. It must not be inferred.

## Scheduler and reconciliation

Lane 2 scheduled and attended runners must call Lane 2A reconciliation
after acknowledgment. They must not POST on recovery. UNKNOWN never
resubmits. Required Lane 2A functions:

- `run_approved_trade_lifecycle`
- `run_autonomous_protected_lifecycle` behind the closed flag
- `reconcile_protective_exits`
- `recover_autonomous_lifecycle`
- `submit_native_oco_after_fill`

A queued premarket simple LIMIT DAY order is not an active protective
stop. Premarket bracket, OTO, and OCO submission fail closed with
`EXTENDED_HOURS_PROTECTION_UNSUPPORTED`. Premarket fill claims fail closed
with `PREMARKET_FILL_UNCONFIRMED`. Lane 2 still owes first-party
confirmation of PAPER queued simple LIMIT DAY behavior before regular
open.

## Production activation

Do not wire `alpaca_paper_production_runtime.main` to the protected route.
Do not activate a scheduler for Path B. Do not submit PAPER orders from
this handoff. LIVE remains denied.
