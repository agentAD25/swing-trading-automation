# Lane 2 → Lane 4A broker client-order identity handoff

Owner: Lane 2
Consumer: Lane 4A
Contract: `lane2.broker_client_order_id.1`

This handoff documents the authoritative Lane 2 broker identity. It does
not implement Lane 4A persistence or Lane 2A orchestration. It does not
authorize a broker POST, operational PostgreSQL, or LIVE.

## Dual identity

Lane 2 persists two distinct tokens for one instruction:

| Token | Construction | Role |
| --- | --- | --- |
| Writer `client_order_id` | `_token("client", identity)` → `c` + sha256[:20] | Durable writer persistence only |
| Broker `client_order_id` | `broker_client_order_id(identity)` → `lane2` + instruction identity | The single Alpaca submission identity |

`identities()` returns `(intent, instruction_identity, broker_id)`.
The writer token must not equal the broker id and must not start with
`lane2`.

## Authoritative helper

Module: `swingtrade.alpaca_paper_broker_identity`

- `lane2_broker_client_order_id(instruction_identity)` builds and
  validates the broker id.
- `require_lane2_broker_client_order_id(value)` refuses any value that
  does not start with `lane2`.
- `writer_token_is_not_broker_id(writer, broker)` keeps the two tokens
  distinct.

Lane 4A may call these helpers so a new admission emits the same
`lane2…` broker id Lane 2 would persist. Lane 2 will not mint a second
parent identity after a Lane 4A admission already exists.

## Parse rule

`parse_individual_order` and `_require_common` require
`startswith("lane2")`. Values shaped `client_<24 hex>` remain
`CLIENT_ORDER_ID_REJECTED`. This handoff does not weaken that parse.

## Binding preserved

Instruction identity continues to bind:

- identity algorithm
- authorized environment
- track
- instruction id
- provenance id
- campaign id
- account id

Economic identity additionally binds symbol, side, quantity, limit,
order type, time in force, and authenticated stop/target when present.

## Out of scope

- Lane 4A schema or store changes
- Lane 2A identity rewrite
- Accepting a second broker submission identity
- Protective-route or production activation

In-tree Lane 4A on this candidate still emits
`canonical_token("client", intent_id)` → `client_<24 hex>`. Lane 2
continues to reject that value.

Published Lane 4A v7 `b1785bfc851c13638013af5d8aac5573b48398d0` /
`a2afbf4fc17d930f05028082a5253b474e59628d` now mints
`lane4a.broker_identity.1`: `lane2` + sha256(admission material)[:32].
That construction is parseable as a `lane2` prefix and is not
`lane2_broker_client_order_id(instruction_identity)`. Lane 2 did not
accept that second broker identity.

Lane 2 persist now keeps the primary `identities(order)` bind. When the
supplied intent is a stored admission, persist may keep that stored
intent only after durable PAPER and handoff proof, and only when the
broker id equals `lane2.broker_client_order_id.1` of the supplied order.
Current Lane 4A v7 ids fail that check. Reconciliation remains
`CROSS_WORKSTREAM_CONTRACT_CONFLICT`. Lane 4A must call
`lane2_broker_client_order_id` from the original instruction identity
unless a later accepted contract replaces `.1`.
