# Lane 2A → Lane 4 bracket coverage handoff

Owner: Lane 4
Consumer: Lane 2A
This is a specialist handoff. It is not a Lane 1 assignment. It is not
integration approval. It does not authorize PAPER POST, operational
PostgreSQL, or LIVE.

## Certified sources

- Published Lane 4 close-capacity.5: `5719eb27203596de4a026904acdaf847ab4a0768` /
  `8ba86687b238fd239cb79fd939d244e339fa2787`
- Lane 2 producer: `50ee3356aab3a918215538584b3b172751827158` /
  `d79fd7d6392375af7b5bb59b0ed4a8ef513ef9b9`
  verifier `e2b4d817-1aea-4f00-bec8-394c9101c3fb`
- Lane 4A v8: `b63e6981834bf96cbd8f38b5e9c8aff73ae3fb20` /
  `bae54a0839b13f21490ebf4f4bdec9c87aaa22ae`

Lane 2A did not edit Lane 4 source.

Local unpublished Lane 4 candidate
`a60ccb23f250e2ce552cca9952a403ac07b95dbe` /
`2c3bb48d7443fa888004e8382f454d4a6b0a53e6`
(`lane4.close_capacity.6`) was inspected read-only. Origin
`cursor/lane4-option-a-provenance` remains published `5719eb27`. No
independent exact-tree PASS for `a60ccb23` was found. Lane 2A did not
consume that unpublished candidate.

## Exact APIs

Lane 4 close-capacity.5:

- `record_nested_broker_observation`
- `_require_reservation_coverage`
- `_group_coverage_proven`
- `_reserved_quantity`

Lane 2 producer nested receipt:

- `order_class == "oco"` sets `coverage_group` to the parent broker order id
- `order_class == "bracket"` persists `coverage_group == ""`

Lane 4 close-capacity.5:

- empty `coverage_group` is unverified and reservations add
- non-empty `coverage_group` requires nested `order_class == "oco"`
- nested `oco` requires `coverage_group == parent_broker_order_id` and
  exactly two children
- nested `bracket` with a non-empty coverage group is rejected

Lane 2A call site:
`Lane4ADurabilityAdapter.consume_close_capacity_after_parent_fill`
→ `durable_oco_coverage`
→ `record_close_reservation`

Lane 2A requests shared coverage only when persisted nested receipts prove
`order_class == "oco"`, matching parent broker order id, two distinct
children, and complete child receipts. The actual completed-instruction
chain serializes `bracket`. Two independent full-position SELL
reservations are not treated as native OCO.

## Reproduction

Exclusive disposable PostgreSQL `lane2a_p0_exclusive` on
`127.0.0.1:55434`. Isolated policy enabled in-process only.

Tests:

- `test_producer_persists_bracket_receipts_and_refuses_shared_coverage`
- `test_bracket_shared_coverage_request_is_denied_and_capacity_unchanged`
- `test_unverified_sibling_reservation_does_not_increase_capacity`
- `test_isolated_policy_automatic_target_remains_blocked_by_bracket_coverage`
- `test_isolated_policy_automatic_stop_remains_blocked_by_bracket_coverage`

Observed:

- Authenticated parent fill quantity 1, `order_class` `bracket`
- Nested receipt persisted with empty coverage group
- Two child receipts with distinct broker and client ids bound to the
  parent
- First unverified child reservation succeeds
- Second unverified sibling returns `CLOSE_CAPACITY_CONFLICT`
- Reserved quantity remains 1
- Forged or parent-id coverage group on the bracket nested receipt is
  denied and reserved quantity stays 1
- Restart reconstructs reserved quantity 1 and does not resubmit

## Required safe operation

A published independently certified Lane 4 close-capacity successor must
decide whether native bracket children may share one remaining-position
coverage group after authenticated nested bracket receipts are durable.

Required evidence for any later combined acceptance:

- authenticated parent/child receipts
- observed sibling adjustment or cancellation
- durable terminal release

Until that successor is published and independently certified, Lane 2A
cannot reserve both protective children of a filled quantity-one bracket
without oversell. Isolated automatic stop and target acceptance through
close-capacity.5 therefore remains blocked. Protected PostgreSQL
acceptance is not passed.

Do not require Lane 2A to rewrite `bracket` to `oco`. Do not treat two
independent SELL reservations as native OCO.

## After the correction

Lane 2A will consume a published independently certified Lane 4 successor,
re-pin, and rerun combined reservation, sibling resolution, release, and
restart acceptance. This handoff does not transfer certification to a
changed tree.
