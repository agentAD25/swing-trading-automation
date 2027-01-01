# Lane 2 → Lane 2A producer identity-bind handoff

Owner: Lane 2
Consumer: Lane 2A
This is a specialist handoff. It is not a Lane 1 assignment. It is not
integration approval. It does not authorize PAPER POST, operational
PostgreSQL, or LIVE.

## Current sources inspected

- Canonical main: `05a40c4e769464d89ac2b4b21f2641ec38328045` /
  `509ee0ac6a40bec47c058cd01ebf5019baa84afb`
- Lane 2 parent: `962ea95fbe2a9b968e0ba40bb14df4bd5d3d5f47` /
  `b1fb814a9eeb7a3ed51e8681644843287ab41780`
- Lane 2A PR #201: `dadd5fc25bbe3a5654cbf73ec538a43abc6e35a7` /
  `6dbff5aec2771c8abda241bd592bcf9826c2ca62`
- Lane 4A v7: `b1785bfc851c13638013af5d8aac5573b48398d0` /
  `a2afbf4fc17d930f05028082a5253b474e59628d`
- Certified producer pin still used by Lane 2A:
  `dc776a96eb5ea22fd259819e4d9abd606f89989b`

Lane 2A `dadd5fc` CURRENT_STATE does not claim independent verification
of that successor. Parent FAIL `0b0f7c1c` does not transfer.

## Reproduction

`tests/integration/test_lane2a_close_capacity_v5_postgres.py::test_actual_combined_payload_parse_succeeds_producer_identity_still_conflicts`

On disposable `lane2a_p0_exclusive`, current Lane 2A plus certified
producer still asserts `BROKER_IDENTITY_CONFLICT`. Isolated persist of
the same stored admission through this Lane 2 successor also returns
`BROKER_IDENTITY_CONFLICT`. Reserved quantity remains 0.
`authorizes_submission` remains false.

Synthetic trace:

- stored intent `intent_<24 hex>`
- stored writer `client_<24 hex>`
- stored and parsed broker id `lane2` + 32 hex
- reconstructed `instruction_id` equals the stored intent
- Lane 2 `.1` broker of the reconstructed order does not match
- Lane 2 `.1` broker of the original source instruction does not match
- admission digest matched the stored writer digest

## Incompatible functions

- Lane 4A `authoritative_broker_client_order_id` (`lane4a.broker_identity.1`)
- Lane 2 `identities()` / `lane2_broker_client_order_id`
  (`lane2.broker_client_order_id.1`)
- Lane 2 `_require_authenticated_observation`
- Lane 2A `_producer_order` (`instruction_id=intent.intent_id`)
- Lane 2A `consume_close_capacity_after_parent_fill`

## Required invariants

- one broker submission identity
- one durable admission identity
- authenticated observation account, campaign, environment, parent, and
  broker-order bindings
- no rewrite of stored identities
- no second submission route
- `authorizes_submission=false`
- `may_resubmit=false`

## Lane 2 change

Primary Track A/B persist still requires `identities(order)`.
Combined consumption may keep a stored PAPER intent only when:

1. durable admission and handoff proof match the supplied intent and digest
2. the broker id equals `lane2_broker_client_order_id` of the supplied order
3. observation, account, campaign, symbol, and quantity checks still hold

A `lane2` prefix is not accepted as a substitute for `.1`.

## Smallest remaining resolution

1. Lane 4A mints `lane2_broker_client_order_id(original instruction identity)`.
2. Lane 2A `_producer_order` supplies the original instruction id, track,
   and provenance, not the stored admission intent.
3. Lane 2A re-pins a certified Lane 2 successor and reruns combined
   acceptance.

Until those owner changes exist, combined producer-to-consumer
certification remains blocked. This handoff does not choose
`lane4a.broker_identity.1` over `.1`.
