# Lane 2 → Lane 2A native bracket coverage handoff

Owner: Lane 2
Consumer: Lane 2A
This is a specialist handoff. It is not a Lane 1 assignment. It is not
integration approval. It does not authorize PAPER POST, operational
PostgreSQL, or LIVE. Independent exact-tree verification of this
descendant is not claimed in this file. This descendant cannot embed
its own hash.

## Sources inspected

- Canonical main: `05a40c4e769464d89ac2b4b21f2641ec38328045` /
  `509ee0ac6a40bec47c058cd01ebf5019baa84afb`
- Lane 2 parent: `50ee3356aab3a918215538584b3b172751827158` /
  `d79fd7d6392375af7b5bb59b0ed4a8ef513ef9b9`
- Lane 2A PR #201: `90d36f2a04e36a4582394a3fdfbe99b621613c75` /
  `f902c470c638750b6d043992bf7e78e02e6ee911`
- Lane 4 `.7`: `70e010a2ca2e1f8d01701b1ac2b9e372d9a53a77` /
  `19dba9a4bea1ee8cacda9c989d2299544d259b10`
- Lane 4A v8: `b63e6981834bf96cbd8f38b5e9c8aff73ae3fb20` /
  `bae54a0839b13f21490ebf4f4bdec9c87aaa22ae`

Lane 2 did not edit Lane 2A source.

## Producer behavior Lane 2A can consume

`persist_authenticated_broker_receipts` still writes nested
`order_class=bracket` and empty nested `coverage_group`. That matches
certified Lane 4 `.7`. Stored original-instruction identity bind from
`50ee335` is preserved. Lookup of nested bracket proof must use empty
nested `coverage_group` or parent broker identity.
`_latest_nested(..., parent_broker_order_id)` misses the empty-group
receipt.

Lane 2A `durable_oco_coverage` currently returns shared coverage only
when nested `order_class == "oco"`. After a filled quantity-one
bracket, Lane 2A therefore reserves the first child unverified and the
second sibling returns `CLOSE_CAPACITY_CONFLICT`. Reserved quantity
remains `1`. Overlay of this producer onto Lane 2A `90d36f2` reproduced
that result. Submit calls remained `1`.

Lane 2A test support also refuses any Lane 2 root other than
`50ee3356aab3a918215538584b3b172751827158` with
`LANE2_CERTIFIED_SOURCE_MISMATCH`.

## Required Lane 2A action

1. Consume independently certified Lane 4 `.7` and this Lane 2
   successor after its own independent exact-tree PASS. Do not remain
   on `.5` or `.6`.
2. Keep nested receipts as `bracket`. Do not rewrite `bracket` to
   `oco`.
3. Request shared coverage only from durable nested bracket proof:
   `coverage_group` equal to the parent broker order id and
   `coverage_verified=True` when nested receipts prove two distinct
   children bound to that parent.
4. Keep unverified independent SELL reservations additive.
5. Re-pin and rerun reservation, sibling resolution, terminal release,
   and restart acceptance.

Until that consumer change is published, combined supplemental
bracket coverage remains blocked. Primary Lane 2 receipt production
and `.7` shared-coverage reservation are available on this successor.
