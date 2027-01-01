# Lane 2 → Lane 2A durable admission identity and mypy handoff

Owner: Lane 2
Consumer: Lane 2A
This is a specialist handoff. It is not a Lane 1 assignment. It is not
integration approval. It does not authorize PAPER POST, operational
PostgreSQL, or LIVE. Independent exact-tree verification of this
descendant is not claimed in this file. This descendant cannot embed
its own hash.

## Exact API

`swingtrade.alpaca_paper_close_capacity_producer.persist_authenticated_broker_receipts`

Primary Track A/B path remains:

```
expected_intent, _identity, expected_broker = identities(order, observed_at=parsed.observed_at)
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

Disposable Lane 4A v7 admission on `55434` / `lane4a_disposable`,
synthetic broker transport, current Lane 2 producer source:

- parse of stored `lane2` broker id succeeds
- persist writes two nested child receipts
- Lane 2A consume reserves the first native child
- the second unverified sibling reservation returns
  `CLOSE_CAPACITY_CONFLICT`
- reserved quantity remains `1`
- `authorizes_submission=false`

Lane 2 disposable tests on `55433` persist stored v7-shaped identities,
reserve and release one child, and reject wrong account, campaign,
parent, forged identity, and UNKNOWN without resubmit.

## Strict mypy

Required command:

```
py -3 -m mypy src/swingtrade/lane2a --strict
```

Lane 2-owned followed-import errors in
`tests/unit/test_execution_ledger_correlation.py` and
`tests/unit/test_alpaca_paper_attempt.py` are corrected. On this Lane 2
tree the required command reports only Lane 3-owned
`src/swingtrade/group4_email/signal_eligibility.py` lines 475 and 502.
The same command on current Lane 2A `dadd5fc` still reports 34 errors
because that tree has not consumed this successor.

## Remaining dependency

Lane 2A must consume an independently certified successor of this
producer, re-pin, and rerun combined acceptance. Native bracket consume
still reserves each child for the child quantity. Under
`lane4.close_capacity.5`, two unverified quantity-1 reservations exceed
parent fill 1. That reservation accounting is not changed here.

Lane 2A PR #201 remains `dadd5fc25bbe3a5654cbf73ec538a43abc6e35a7` and
is not certified by this handoff.
