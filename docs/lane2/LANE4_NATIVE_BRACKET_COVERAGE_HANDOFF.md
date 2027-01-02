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
- Consumed Lane 4: `70e010a2ca2e1f8d01701b1ac2b9e372d9a53a77` /
  `19dba9a4bea1ee8cacda9c989d2299544d259b10`
  (`lane4.close_capacity.7`, close blob
  `420c6b68af97f677d1a0c666c77aa9b59a9722e6`, verifier
  `fc072e00-946c-414d-83cc-ad76766fed17`)
- Prior certified `.6` `a60ccb23` is an ancestor and is no longer the
  frozen coverage contract.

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
receipts with a non-empty coverage group remain invalid under `.7`.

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
- A separate verified close is denied while those protective
  reservations remain outstanding
- Replay of identical receipts and reservations is idempotent
- UNKNOWN parent persists no nested receipts

## Required Lane 4 action

None for receipt shape. Certified `.7` already accepts these nested
bracket receipts. `.7` also denies a separate verified close while
protective reservations remain outstanding, fail-closes when protective
fills exceed the filled position, and counts one broker identity once.
Combined Lane 2A consumption remains Lane 2A-owned.
