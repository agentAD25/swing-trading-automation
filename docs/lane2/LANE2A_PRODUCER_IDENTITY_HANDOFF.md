# Lane 2 → Lane 2A producer identity-bind handoff

Owner: Lane 2
Consumer: Lane 2A
This is a specialist handoff. It is not a Lane 1 assignment. It is not
integration approval. It does not authorize PAPER POST, operational
PostgreSQL, or LIVE. Independent exact-tree verification of this
descendant is not claimed in this file. This descendant cannot embed
its own hash.

## Current sources inspected

- Canonical main: `05a40c4e769464d89ac2b4b21f2641ec38328045` /
  `509ee0ac6a40bec47c058cd01ebf5019baa84afb`
- Lane 2 parent: `535386e7a420d5758b02f67028e8a23ee8b659f0` /
  `4b6f25c602a80eda3b60b7204b828203109da60b`
- Lane 2A PR #201: `dadd5fc25bbe3a5654cbf73ec538a43abc6e35a7` /
  `6dbff5aec2771c8abda241bd592bcf9826c2ca62`
- Lane 4A v7: `b1785bfc851c13638013af5d8aac5573b48398d0` /
  `a2afbf4fc17d930f05028082a5253b474e59628d`
- Certified producer pin still used by Lane 2A:
  `dc776a96eb5ea22fd259819e4d9abd606f89989b`

Parent `535386e7` still required stored broker ids to equal
`lane2.broker_client_order_id.1` and still failed combined persist of
stored Lane 4A v7 identities. Independent verification of `535386e7` is
not claimed here.

## Exact API

`swingtrade.alpaca_paper_close_capacity_producer.persist_authenticated_broker_receipts`

Primary Track A/B path remains:

```
expected_intent, _identity, expected_broker = identities(
    order, observed_at=parsed.observed_at
)
```

When `intent.intent_id` and `broker_client_order_id` equal those
`identities(order)` outputs, persist proceeds as before.

When they differ, persist binds only after durable proof:

- writer connection
- `confirm_paper_intent` of the supplied digest
- stored PAPER writer token equals `intent.client_order_id`
- stored account, campaign, environment, symbol, and quantity match
- `lane4a_execution_handoffs.client_order_id` equals the authenticated
  `lane2` broker id
- stored admission digest, account binding, and campaign binding match
- writer token remains distinct from the broker id

Caller-created aliases, missing durable rows, and historical
`client_<24 hex>` broker ids fail closed. Stored identities are not
rewritten. `parse_individual_order` is unchanged.

## Combined reproduction

Disposable Lane 4A v7 admission, synthetic broker transport, current
Lane 2 producer source:

- parse of stored `lane2` broker id succeeds
- persist writes two nested child receipts
- Lane 2A consume reserves the first native child
- the second unverified sibling reservation returns
  `CLOSE_CAPACITY_CONFLICT`
- reserved quantity remains `1`
- `authorizes_submission=false`

## Remaining dependency

Lane 2A must consume an independently certified successor of this
producer, re-pin, and rerun combined acceptance. Native bracket consume
still reserves each child for the child quantity. Under
`lane4.close_capacity.5`, two unverified quantity-1 reservations exceed
parent fill 1. That reservation accounting is not changed here.

Lane 2A PR #201 remains `dadd5fc25bbe3a5654cbf73ec538a43abc6e35a7` and
is not certified by this handoff.
