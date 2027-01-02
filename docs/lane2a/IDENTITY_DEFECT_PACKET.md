# Lane 2A identity defect packet

Status: historical specialist defect packet. Certified Lane 2
`50ee3356aab3a918215538584b3b172751827158` /
`d79fd7d6392375af7b5bb59b0ed4a8ef513ef9b9` now binds the stored Lane 4A
v7 admission. The remaining combined blocker is Lane 4 bracket
coverage. This packet is not a contract change. Not integration
approval. Lane 2A does not rewrite, truncate, regenerate, or accept a
second identity.

This packet supersedes the `1a125d84` reproduction that failed
`CLIENT_ORDER_ID_REJECTED`. Parent FAIL does not transfer. This packet
does not claim producer-to-consumer certification.

## Consumed identity binding

Independently certified Lane 4A v7:

- Commit: `b1785bfc851c13638013af5d8aac5573b48398d0`
- Tree: `a2afbf4fc17d930f05028082a5253b474e59628d`
- Verifier: `82b3c1b9-9617-49af-a465-b3d7ec89b15b`
- Verdict: `INDEPENDENT_EXACT_TREE_PASS`
- Contract: `lane4a.trade_completion.7`
- Identity construction: `lane4a.broker_identity.1`

New admissions persist:

```
intent_id = intent_<24 hex>
writer_client_order_id = client_<24 hex>
broker client_order_id = lane2 + sha256(material)[:32]
```

The writer token stays on the PAPER intent and is not submitted.
Historical `client_<24 hex>` rows remain intact. Lane 2A consumes the
stored broker identity. It does not mint a second submission identity.

Certified Lane 2 producer remains:

- Commit: `dc776a96eb5ea22fd259819e4d9abd606f89989b`
- Tree: `f79e323cbd9c8ac7a9d41cd3b87fe4830b5f0b0e`
- Verifier: `e42dd5b1-e36c-4c88-b154-c82b58098e84`

Uncertified Lane 2 PR #202 `35c3a284ad455d527c541a97297db534af53fbb6` /
`ec8a2a49c519eac66cc923b19d0b10681b5b55e9` is not consumed. That tree
still contains the same producer bind. Parent `6353007` status is not
transferred.

## What now succeeds

Certified Lane 2 `parse_individual_order` accepts a new Lane 4A v7
admission `client_order_id`. Historical `client_<24 hex>` values remain
`CLIENT_ORDER_ID_REJECTED`. Lane 2 parse was not weakened.

Synthetic child order ids on the Lane 2A fixture now use hyphenated
tokens so certified `_order_token` accepts them. That is fixture
evidence, not a second submission identity.

## Remaining producer bind

Certified Lane 2 `_require_authenticated_observation` still requires:

```
expected_intent, _identity, expected_broker = identities(order)
if expected_intent.intent_id != intent.intent_id or expected_broker != broker_client_order_id:
    raise GrantError("BROKER_IDENTITY_CONFLICT")
```

Lane 2A passes the stored Lane 4A PAPER intent and the stored broker
`client_order_id`. Those stored values are not Lane 2 `identities(order)`
outputs. The identities need not have identical textual values. The
required relationship is:

1. Stored admission broker `client_order_id` is the single provider
   submission identity.
2. Authenticated parse of that stored identity succeeds.
3. Producer receipts bind to the stored admission `intent_id` and stored
   broker `client_order_id`.
4. Restart reconstructs those stored values.

Lane 2A cannot rewrite the stored admission to Lane 2 writer tokens.
Lane 2A cannot pass a forged `identities(order)` alias.

## Reproduction

Exclusive disposable PostgreSQL `lane2a_p0_exclusive` on
`127.0.0.1:55434`. Isolated policy enabled in-process only.

Test:
`tests/integration/test_lane2a_close_capacity_v5_postgres.py::test_actual_combined_payload_parse_succeeds_producer_identity_still_conflicts`

Observed diagnostic on suffix `cc5dbg02`:

- Stored admission `intent_id`: `intent_6eaba3745d438859e5a635d6`
- Stored broker / record / parent / parsed `client_order_id`:
  `lane2c3dd0d81ff68f038babe766a77746937`
- PAPER writer `client_order_id`: `client_59a4d24eec010eb299a6f6a7`
- Parent broker order id: `synth-1`
- Child ids: `synth-1-take-profit`, `synth-1-stop-loss`
- Lane 2 `identities(order).intent_id`: `i49c81ad440ae3850ff61`
- Lane 2 `identities(order)` broker id:
  `lane2a16f4a8ef319de2b8fc5d400461d25c4c3da90567f76d636e7c1c9e099746e06`
- `INTENT_MATCH`: false
- `BROKER_MATCH`: false
- `confirm_entry_fill`: `BROKER_IDENTITY_CONFLICT`
- Durable fill after the conflict: `1`

Parent FILL remains durable. Producer receipts are not persisted.
Reservations from authenticated producer receipts are not created.
`may_resubmit` remains false. No second identity is submitted.

## Owners

- Lane 4A owns admission identity generation. v7 is independently
  certified for parseable `lane2` broker ids.
- Lane 2 owns `persist_authenticated_broker_receipts` and
  `_require_authenticated_observation`. The remaining bind is Lane 2
  producer-owned.
- Lane 2A owns consumer wiring only. No Lane 2A-owned identity rewrite
  is contract-safe.

Direct Lane 2 handoff:
`docs/lane2a/LANE2_PRODUCER_IDENTITY_HANDOFF.md`

## Why Lane 2A did not patch this

Rewriting stored `intent_id` or broker `client_order_id` would transform
an accepted admission. Passing Lane 2 `identities(order)` outputs as if
they were the stored admission would create a second identity.
Weakening parse would trust caller input. Entering the producer context
would not change the bind. Dual-writing a Lane 2 paper intent would
create a second parent identity.
