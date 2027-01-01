# Lane 2A → Lane 2 producer identity-bind handoff

Owner of the remaining defect: Lane 2
Consumer: Lane 2A
This is a specialist handoff. It is not a Lane 1 assignment. It is not
integration approval. It does not authorize PAPER POST, operational
PostgreSQL, or LIVE.

Direct specialist execution was not available in this Cursor session.
This file is the durable owner-specific handoff.

## Certified sources

- Lane 2 producer: `dc776a96eb5ea22fd259819e4d9abd606f89989b` /
  `f79e323cbd9c8ac7a9d41cd3b87fe4830b5f0b0e`
  verifier `e42dd5b1-e36c-4c88-b154-c82b58098e84`
- Lane 4A v7: `b1785bfc851c13638013af5d8aac5573b48398d0` /
  `a2afbf4fc17d930f05028082a5253b474e59628d`
  verifier `82b3c1b9-9617-49af-a465-b3d7ec89b15b`
- Uncertified Lane 2 PR #202 `35c3a284ad455d527c541a97297db534af53fbb6` /
  `ec8a2a49c519eac66cc923b19d0b10681b5b55e9` still contains the same
  `_require_authenticated_observation` bind and is not a consumable
  certified producer. Independent verification of that successor is not
  claimed.

## Exact API

`swingtrade.alpaca_paper_close_capacity_producer._require_authenticated_observation`

```
expected_intent, _identity, expected_broker = identities(
    order, observed_at=parsed.observed_at
)
if expected_intent.intent_id != intent.intent_id or expected_broker != broker_client_order_id:
    raise GrantError("BROKER_IDENTITY_CONFLICT")
```

Lane 2A call site:
`Lane4ADurabilityAdapter.consume_close_capacity_after_parent_fill`
→ `persist_authenticated_broker_receipts`

Lane 2A supplies:

- `intent`: stored Lane 4A PAPER intent reconstructed from the durable
  admission (`intent_<24 hex>`, writer `client_<24 hex>`)
- `broker_client_order_id`: stored Lane 4A broker identity
  (`lane2` + 32 hex)
- `observation`: certified `parse_individual_order` of that stored
  broker identity

## Reproduction

`tests/integration/test_lane2a_close_capacity_v5_postgres.py::test_actual_combined_payload_parse_succeeds_producer_identity_still_conflicts`

Observed on disposable `lane2a_p0_exclusive`:

- Parse of stored `lane2c3dd0d81ff68f038babe766a77746937` succeeds
- Stored intent `intent_6eaba3745d438859e5a635d6` does not equal Lane 2
  `identities(order).intent_id` `i49c81ad440ae3850ff61`
- Stored broker id does not equal Lane 2 `identities(order)` broker id
  `lane2a16f4a8ef319de2b8fc5d400461d25c4c3da90567f76d636e7c1c9e099746e06`
- Producer persist raises `BROKER_IDENTITY_CONFLICT`

## Required invariant

Bind authenticated observation to the stored durable admission identity
and the stored provider submission identity.

Do not require those stored values to equal re-derived Lane 2
`identities(order)` writer tokens.

Preserve:

- one provider submission identity
- historical admissions
- original approval identity
- account, campaign, and PAPER environment
- parent and child relationships
- restart reconstruction
- `authorizes_submission=false`
- `may_resubmit=false`

Do not:

- weaken `parse_individual_order` or `_lane2_id`
- accept historical `client_<24 hex>` as a broker id
- mint a second parent identity after Lane 4A admission
- rewrite Lane 4A stored identities
- accept a caller-created alias

Lane 2 `identities()` remains valid for the primary Track A/B path that
creates its own writer intent. Combined completed-instruction
consumption already has a durable Lane 4A admission and must bind to
that stored identity.

## After the correction

Lane 2A will consume the independently certified Lane 2 successor,
re-pin, and rerun combined producer-to-consumer acceptance. This
handoff does not transfer certification to a changed tree.
