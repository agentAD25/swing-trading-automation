# Lane 4 native bracket coverage handoff to Lane 2A

This packet is Lane 4 specialist evidence. It is not canonical
integration, not Option A acceptance, not production activation, and not
submission authority.

## Identities

Refresh these after publication. Independent verification of a prior
tree is not transferred.

- Close contract: `lane4.close_capacity.7`
- Economics contract: `lane4.execution_economics.2`
- Writer blob remains `fd70733ce925f45e12df45fb2daea26f14adff9a`
- `CLOSE_CAPACITY_POLICY_ACCEPTED = False`
- `CLOSE_CAPACITY_DISPOSABLE_TEST_CONTEXT = False`
- `authorizes_submission` remains false
- Schema remains revision `0004_instruction_receipts`

## Decision

Authenticated native bracket children may share one remaining-position
coverage group after durable nested bracket receipts bind two distinct
children to the same filled parent. Two independent full-size SELL
reservations still add and cannot share coverage. Lane 2A is not
required to rewrite `bracket` to `oco`.

Alpaca documents bracket orders as a filled parent plus two protective
exits that cover the same position, including remaining-quantity
adjustment after a partial take-profit fill:
https://docs.alpaca.markets/docs/orders-at-alpaca
accessed 2027-01-01. Dual fill of both exits in a fast market remains a
provider residual. Lane 4 does not infer sibling cancellation or
quantity adjustment.

## Typed API

Unchanged signatures:

```text
record_nested_broker_observation(connection, observation)
record_close_reservation(connection, reservation)
recover_close_capacity(connection, parent_intent_id, parent_digest)
```

`NestedBrokerObservation.order_class == "bracket"` requires exactly two
distinct child broker ids and nested `coverage_group == ""`. That
matches certified Lane 2 producer
`50ee3356aab3a918215538584b3b172751827158`.

A reservation shares bracket coverage only when all of the following
are durable:

- parent intent, digest, account, campaign environment, and filled
  parent broker identity
- nested `order_class == "bracket"` whose `parent_broker_order_id`
  equals the reservation `coverage_group`
- two distinct child receipts bound to that parent
- reservation `broker_order_id` is one of those children
- reservation `account_binding` matches the nested receipt
- `coverage_verified is True`

Caller coverage labels alone are not proof. Nested `oco` rules are
unchanged: nested coverage group equals the parent broker order id.

## Transaction boundaries

Child receipts, nested observation, and reservations remain
caller-owned transactions with Lane 4 savepoints. Replay of identical
reservation bytes is idempotent. Release still requires stored terminal
evidence. Late fill after terminal cancel still persists freeze on a
NullPool connection. UNKNOWN children stay frozen. Remaining close
quantity and open position subtract authenticated protective child
fills.

## Consumer action

Lane 2A at `90d36f2a04e36a4582394a3fdfbe99b621613c75` still pins
`lane4.close_capacity.5` and `durable_oco_coverage` returns shared
coverage only for nested `oco`. Overlaying this `.7` module currently
raises `CLOSE_CAPACITY_CONTRACT_MISMATCH`. After a pin-only overlay,
the same function still returns `("", False)` for authenticated
producer bracket receipts.

Required Lane 2A consumption of this contract:

1. Pin `lane4.close_capacity.7`. Do not remain on `.5` or `.6`.
2. Preserve `order_class=bracket`. Do not rewrite `bracket` to `oco`.
3. Keep the producer nested receipt `coverage_group` empty.
4. Look up nested bracket proof by `parent_broker_order_id`.
   `_latest_nested(connection, parent_intent_id, parent_broker_order_id)`
   misses that receipt because nested `coverage_group` is `""`.
   `_latest_nested(..., "")` or `_latest_native_coverage(...,
   parent_broker_order_id)` finds it.
5. Request reservation `coverage_group` equal to the authenticated
   parent broker order id and `coverage_verified=True` only when
   nested `order_class == "bracket"`, two distinct children, complete
   child receipts, matching account, and parent broker identity.
6. Deny a separate verified close while those protective reservations
   remain outstanding. Native protective fills are the exit evidence;
   they are not a second verified-close admission.
7. After authenticated terminal evidence and reservation release, a
   remaining-position close of leftover quantity is allowed.
8. Preserve dual-sibling fill observations. Reconciliation fails closed
   when protective fills exceed the filled position. Do not invent a
   compensating order or resubmission.
9. Count a child receipt and a close-intent observation of the same
   broker order identity once.

Empty-group unverified sibling reservations remain additive and will
still conflict on a quantity-one parent. Lane 2 and Lane 4A changes
are not required unless a later compatibility test demonstrates a
producer or admission defect.

## Unresolved provider question

Alpaca states that both bracket exits may fill before cancellation in
extremely volatile conditions. Source:
https://docs.alpaca.markets/docs/orders-at-alpaca accessed 2027-01-01.
Lane 4 records authenticated child fills and denies further close after
the position is flat. It does not invent a provider dual-fill recovery
protocol.
