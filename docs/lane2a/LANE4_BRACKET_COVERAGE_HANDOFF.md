# Lane 2A → Lane 4 bracket coverage handoff

Owner: Lane 4
Consumer: Lane 2A
This is a specialist handoff. It is not a Lane 1 assignment. It is not
integration approval. It does not authorize PAPER POST, operational
PostgreSQL, or LIVE.

## Certified sources

- Independently certified Lane 4 close-capacity.7:
  `24b2b7fafe19b20f49a6dff450ab9236dfc3b87f` /
  `9c9886a75f37a5f4498b3d0330a34f4d8da67ba3`
  close blob `420c6b68af97f677d1a0c666c77aa9b59a9722e6`
  verifier `25d435fb-5bcd-4492-bde6-ec79f66084c8`
  `INDEPENDENT_EXACT_TREE_PASS`
- Published origin `cursor/lane4-option-a-provenance`:
  `70e010a2ca2e1f8d01701b1ac2b9e372d9a53a77` /
  `19dba9a4bea1ee8cacda9c989d2299544d259b10`
  docs-only descendant of `24b2b7`. Close blob unchanged. Not
  independently certified. Not consumed.
- Lane 2 producer: `63d0f19f49c4ec0162b9642cefa58944501da8ed` /
  `64f8b83a1a00d212d6e0e520212e5dbf9f708f19`
  verifier `eab75e32-5017-4573-8880-a98cdd90b9ca`
- Lane 4A v8: `b63e6981834bf96cbd8f38b5e9c8aff73ae3fb20` /
  `bae54a0839b13f21490ebf4f4bdec9c87aaa22ae`

Lane 2A did not edit Lane 4 source.

Historical close-capacity.5 reproduction on parent `90d36f2` remains:
first quantity-one child reserved, second returned
`CLOSE_CAPACITY_CONFLICT`, reserved quantity remained 1. That parent
FAIL/PASS evidence is preserved and is not transferred.

## Exact APIs consumed

Lane 4 close-capacity.7:

- `record_nested_broker_observation`
- `_latest_native_coverage`
- `_require_reservation_coverage`
- `_group_coverage_proven`
- `_reserved_quantity`
- `record_close_reservation`
- `release_close_reservation`
- `recover_close_capacity`

Lane 2 producer nested receipt:

- `order_class == "oco"` sets `coverage_group` to the parent broker order id
- `order_class == "bracket"` persists `coverage_group == ""`

Lane 4 close-capacity.7:

- nested `bracket` requires empty nested `coverage_group` and two children
- `_latest_native_coverage` looks up empty-group bracket receipts by parent
  broker id
- reservations share `coverage_group` equal to the parent broker id with
  `coverage_verified=True` only after authenticated parent/child evidence
- two independent ungrouped SELL reservations remain additive and conflict

Lane 2A call site:
`Lane4ADurabilityAdapter.consume_close_capacity_after_parent_fill`
→ `durable_oco_coverage`
→ `record_close_reservation`

Lane 2A requests shared coverage only when persisted nested receipts prove
`order_class` in `{oco, bracket}`, matching parent broker order id, two
distinct children, and complete child receipts. Nested `bracket` keeps
empty nested `coverage_group`. Lane 2A does not rewrite `bracket` to
`oco`. Two independent full-position SELL reservations are not treated as
native shared coverage.

## Combined disposable evidence

Exclusive disposable PostgreSQL `lane2a_p0_exclusive` on
`127.0.0.1:55434`. Isolated policy enabled in-process only.

Observed:

- Authenticated parent fill quantity 1, `order_class` `bracket`
- Nested receipt persisted with empty coverage group
- Two child receipts with distinct broker and client ids bound to the
  parent
- Both children reserved with shared coverage
- Reserved quantity remains 1
- Forged coverage group is denied and reserved quantity stays 1
- Independent full-position SELL reservation returns
  `CLOSE_CAPACITY_CONFLICT`
- Restart reconstructs reserved quantity 1 and does not resubmit
- Isolated automatic stop and target observed sibling cancellation and
  durable terminal release, reserved quantity 0 after close

## Remaining acceptance boundary

This handoff does not claim independent exact-tree verification of the
Lane 2A successor and does not claim protected PostgreSQL acceptance
passed. Production close-capacity policy remains denied. Production
route remains closed.
