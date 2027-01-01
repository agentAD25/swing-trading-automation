# Lane 2 → Lane 4 native bracket coverage handoff

Owner: Lane 2
Consumer: Lane 4
This is a specialist handoff. It is not a Lane 1 assignment. It is not
integration approval. It does not authorize PAPER POST, operational
PostgreSQL, or LIVE. Independent exact-tree verification of this
descendant is not claimed in this file. This descendant cannot embed
its own hash.

## Sources

- Canonical main: `05a40c4e769464d89ac2b4b21f2641ec38328045` /
  `509ee0ac6a40bec47c058cd01ebf5019baa84afb`
- Lane 2 parent: `50ee3356aab3a918215538584b3b172751827158` /
  `d79fd7d6392375af7b5bb59b0ed4a8ef513ef9b9`
- Consumed Lane 4: `a60ccb23f250e2ce552cca9952a403ac07b95dbe` /
  `2c3bb48d7443fa888004e8382f454d4a6b0a53e6`
  (`lane4.close_capacity.6`, close blob
  `495abbbf583954bc1319f640090ac3615e5eb19a`, verifier
  `579f3b81-15bd-4625-ac4f-5814be8d23c6`)

Lane 2 did not edit the Lane 4 branch.

## Producer receipts

Authenticated `parse_individual_order` retains:

- parent `order_class=bracket`
- parent broker order id
- parent quantity and cumulative fill
- two nested child broker ids, client ids, quantities, fills, and
  statuses

`persist_authenticated_broker_receipts` writes:

- child receipts bound to the parent broker order id
- nested `order_class=bracket`
- nested `coverage_group=""`
- two distinct child broker ids

The producer does not rewrite `bracket` to `oco`. Nested bracket
receipts with a non-empty coverage group remain invalid under `.6`.

Held child status is stored as `unknown` because Lane 4 child statuses
do not include `held`. Quantity and fill remain the authenticated
values.

## Coverage evidence

Disposable PostgreSQL `127.0.0.1:55433` / `swingtrade_receipt_test`.
Isolated policy enabled in-process only.

- Two sibling reservations with `coverage_group` equal to the parent
  broker order id and `coverage_verified=True` reserve quantity `1`
- Unverified sibling reservation returns conflict; reserved stays `1`
- Forged coverage group is denied
- Independent full-size SELL reservations still add and conflict
- Stop fill plus target cancel persist terminal evidence and release
  reserved quantity to `0`
- Replay of identical receipts and reservations is idempotent
- UNKNOWN parent persists no nested receipts

## Required Lane 4 action

None for receipt shape. Certified `.6` already accepts these nested
bracket receipts. Combined Lane 2A consumption remains Lane 2A-owned.
