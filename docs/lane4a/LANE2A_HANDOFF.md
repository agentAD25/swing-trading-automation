# Lane 2A handoff — protected lifecycle durability

Consume contract `lane4a.trade_completion.8`. Do not import this runtime
until Lane 1 integrates the certified successor. Do not consume the
historical v5, v6, or v7 fixture as the final accounting contract.

## Source identity

- Branch: `cursor/db-lane4a-trade-completion-durability`
- Contract: `docs/lane4a/CONTRACT.md`
- Consumer API: `src/swingtrade/lane4a/consumer.py`
- Mapping: `docs/lane4a/CONSUMER.md`
- Fixture: `tests/fixtures/lane4a/contract_v8.json`
- Predecessor: `e40a09eb7fc4d133173ca43126865e6e8060cc4e` /
  `09399ddd0a2b8af0ad4f56de147392cea8ba9469`
- Canonical main: `ad6dbe21e2b662d0dd8abad447e434eeb7d752d4` /
  `ef794d28922c0e1687999025f82d31b99466e616`
- Certified Lane 2A inspected read-only:
  `1291924b1f35b48b803bd5bc40527ba1f3a64fd6` /
  `7dfcb44798bcec218d7ac4d87a432064ac8f9813`
- Successor SHA/tree: attested after this commit

## Required consumption changes

1. Retrieve an existing admission with `require_existing_admission`. Do not
   call admission-capable APIs from the lifecycle consumer.
2. Isolated protected tests may call
   `admit_protected_developmental_handoff`. That call is not operational
   submission authority.
3. Reconstruct with `reconstruct_fresh_process_lifecycle_view` after commit.
   Do not restore a private in-memory cache. Do not read
   `lane4a_broker_order_accounting` through private SQL. Do not restore an
   expired lease. Take a fresh reconciliation claim where required.
4. Persist optional broker-observed `FillEvent.fill_price`. Do not invent
   missing prices.
5. Treat `EXPIRED`, `REJECTED`, and `CANCELLED` as distinct observations.
6. Keep `authorizes_submission=false` and `may_resubmit=false`.
7. Pin the adapter to `lane4a.trade_completion.8`. The certified
   `1291924b` adapter still pins v5. Current Lane 2A `dadd5fc2` pins v7.
   Neither can invoke this identity-binding successor until that
   Lane 2A-owned wiring changes.
8. Use `AdmissionResult.client_order_id` as the broker submission identity.
   For new admissions that value is `lane2` plus the original instruction
   identity. Supply the original instruction id, STATSEDGE track, and
   source content digest to Lane 2 persist. Do not submit
   `writer_client_order_id`. Do not rewrite historical `client_<24 hex>`
   or v7 rows or mint a replacement identity. `_producer_order` remaining
   on `intent.intent_id` is Lane 2A-owned.

## Recovery fields now stored

- `receipt_digest` separate from `approval_receipt_id`
- `economics_digest`
- `account_binding` and `account_namespace`
- `max_notional`
- `authorization_ref`
- `broker_idempotency_identity`

Do not invent `RECOVERED_DURABLE_ADMISSION` or `quantity * price` when the
stored values are present.

## Closing capacity

3/day and 8/campaign remain. OPTION_A is not issued. A verified close can
still be blocked after entry capacity is exhausted.

## Operational denial

This interface is not an operational grant. Protected developmental
admission is not permission to submit. LIVE remains denied.
