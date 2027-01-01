# Lane 2A handoff: close-capacity v5 authenticated producer

This handoff is the producer-consumer interface for Lane 2A. It is not
submission authority, not Option A acceptance, and not Lane 1 integration.
This descendant cannot embed its own hash.

- Lane 2 producer contract: `lane2.close_capacity.v5.producer.1`
- Consumed Lane 4 contract: `lane4.close_capacity.5`
- Consumed economics contract: `lane4.execution_economics.2`
- Certified Lane 4 source consumed: `5719eb27203596de4a026904acdaf847ab4a0768` /
  `8ba86687b238fd239cb79fd939d244e339fa2787`
- Prior Lane 4 `.5` ancestor: `22ebe0859ad02b70e761a130b2130b9915c3cb01` /
  `9bd9788e9a04d4aae32fd911f5b6cb3cc557c0e1`
- Lane 4 independent verifier of `5719eb27`:
  `5091ac76-38f5-4979-a034-bc155805b256` PASS for that SHA/tree only
- Close blob: `b1a53a43aaeacf90568c4ff12989f469573aec05`
- Economics blob: `939dc46c4c7abdb8f186af81ae3dd0eadc00b321`
- Writer blob: `fd70733ce925f45e12df45fb2daea26f14adff9a`
- `CLOSE_CAPACITY_POLICY_ACCEPTED` remains false
- `VERIFIED_CLOSE_RUNTIME_ENABLED` remains false
- Protective routes remain disabled
- `authorizes_submission` remains false

GitHub PR #198 body is stale relative to `5719eb27` and is not certification
evidence. Lane 2A published head `c9d06521a926f354cc08753e9ebe26f0a6bac532` /
`6674c9d88a3415c617b6a7c4270682b77d3744b9` still inspects
`lane4.close_capacity.2`. A certified Lane 2A `.5` reservation/release
consumer is not available.

## Ownership

Lane 2 owns authenticated broker observation production and provider
integration. Lane 2A owns autonomous orchestration and reservation/release
consumption. This handoff does not create another autonomous state machine.

## Trusted types

Lane 4 receipts consumed after authenticated parse:

- `ChildBrokerObservation`
- `NestedBrokerObservation`
- `BrokerChildTerminalObservation`

Lane 2 authenticated parse type:

- `IndividualOrderObservation` with retained `order_class` and `nested_legs`

`inspect_child_orders` now supplies authenticated child `quantity` and
`fill_quantity` when the broker payload includes `qty` and `filled_qty`.
Lane 2 copies those authenticated quantities onto `ChildBrokerObservation`.
Caller-created mappings, `SimpleNamespace` values, hashes of untrusted data,
and newly constructed Lane 4 dataclasses are not authenticated evidence.
Entering `authenticated_close_capacity_producer()` alone is not proof.

## Durable identifiers

- Parent `intent_id`, `instrument_id`, and writer `client_order_id` remain
  Lane 2 tokens matching `^[a-z][a-z0-9_]{7,63}$`.
- Broker `parent_broker_order_id` and child `broker_order_id` remain the
  Alpaca order ids matching `^[A-Za-z0-9._:-]{1,64}$`.
- Lane 4 child and nested `client_order_id` values must match
  `^[a-z][a-z0-9_]{7,63}$`. Production Alpaca `lane2` client ids are 69
  characters and may contain hyphens, so they cannot be stored unchanged.
  Lane 2 binds a deterministic token `c` + sha256(`lane4.client|` +
  authenticated broker client id)[:20] when the broker client id is not
  already token-shaped. The raw broker client id remains authenticated
  parse evidence. Missing child client ids fail closed.
- Observation ids are `o` + sha256(material)[:20] from parent intent,
  broker child id, observed timestamp, status, and fill quantity.
- Nested OCO `coverage_group` is the parent broker order id. Bracket and
  OTO nested observations use an empty coverage group.

## Producer call sites

After authenticated parse, Lane 2 enters
`authenticated_close_capacity_producer()` internally and calls:

- `record_child_broker_observation`
- `record_nested_broker_observation`
- `record_broker_child_terminal_observation` when a durable reservation id
  is already present
- `require_close_capacity_reconciled` after receipt persistence

Call sites:

- `observe_client_order` nested follow-up GET `/v2/orders/{id}?nested=true`
- `parse_individual_order`
- `inspect_child_orders`
- `run_lifecycle` after durable parent FILL
- `reconcile_acknowledged_fill`, including already-FILL replay
- scheduled `reconcile_published_acknowledged_fill` and `run_scheduled_cycle`

Lane 2A must consume durable receipts. It must not persist receipts by
entering the producer context itself.

## Quantity and sibling rules

An initial child quantity equals the parent filled quantity. After an
authenticated sibling fill, Lane 2 persists the broker-observed remaining
sibling quantity. Lane 4 accepts that reduced live quantity when it equals
parent filled quantity minus sibling filled quantity. Lane 2 persists
higher sibling fill quantities first so the remaining-quantity check sees
the authenticated sibling fill. Nested child identity order stays the
authenticated inspect order. A later canceled, expired, or rejected sibling
may retain its last positive quantity after the other leg has filled.
Nested activation proof still uses the full parent filled quantity.
`replaced` is not a stored child status. Lane 2 fails closed with
`CLOSE_CAPACITY_REPLACEMENT_UNSUPPORTED` until authenticated replacement
lineage exists. After nested OCO proof, a new child broker identity is
`LedgerConflict`.

## Transaction requirements

1. Parent BUY FILL is committed through `record_paper_outcome` first.
2. Fill-economics persist remains the PR #197 path and is not duplicated by
   receipt writes.
3. Child receipts, nested observation, and optional terminal observation
   run in a later writer transaction owned by the caller.
4. Receipt failure does not roll back parent FILL, does not release a
   reservation, and does not mark a close terminal.
5. Late fill after canceled/expired/rejected is retained by Lane 4 on a
   dedicated NullPool freeze that survives outer rollback and caller
   QueuePool exhaustion. `LedgerUnavailable` is not freeze evidence.
6. After `LedgerUnavailable`, Lane 2 calls
   `require_close_capacity_reconciled` and returns
   `CLOSE_CAPACITY_UNAVAILABLE`. The caller must re-observe broker children
   and retry late-fill persistence. Absence of a freeze row is not safety.
7. Fresh-process recovery uses `recover_close_capacity` and
   `recover_terminal_economics`. Recovery never resubmits.

## Native child provenance

Protective children bind only after parent broker status is `filled`.
Unactivated `held` children are not live protection. Nested proof requires
authenticated parent payload legs. A caller coverage group is not native
OCO proof. `order_class=oco` requires exactly two distinct child broker
ids and `coverage_group` equal to the parent broker order id.

## Terminal receipt requirements

Terminal status is `filled`, `canceled`, `expired`, or `rejected`.
`pending_cancel` and a cancellation request are not confirmation.
Terminal observation writes also require a stored reservation whose
broker identity matches the durable child receipt. Lane 2A supplies that
reservation id after it reserves. Lane 2 does not release reservations.

## UNKNOWN and conflict semantics

Missing, contradictory, or uncertain provider evidence stays UNKNOWN.
Conflicting child identities, cross-account evidence, and cross-campaign
evidence fail closed. Duplicate identical observations are idempotent.
No automatic retry or resubmit follows uncertainty.

## Restart and replay

Standalone terminal FILL replay of an unprotected order with no durable
nested receipts does not look up the broker and does not submit. Replay of
an already-FILL protected parent, or of a parent that already has durable
nested receipts, re-observes nested children while that evidence is
incomplete and persists identical receipts idempotently. Complete durable
terminal children, meaning two terminal children whose exits equal the
parent fill, may skip GET. Incomplete or failed child GET returns
`RECONCILE_REQUIRED` with parent FILL durable and submit 0. Policy-denied
writes remain skipped in production while `CLOSE_CAPACITY_POLICY_ACCEPTED`
is false; parent FILL stays durable.

## Remaining Lane 2A work

Consume these durable receipts for reservation, verified close, and
release against `lane4.close_capacity.5`. Current published Lane 2A
`c9d06521` still pins `.2` and is not a certified `.5` consumer.
Do not invent replacement receipt APIs. Do not treat this handoff as
activation.
