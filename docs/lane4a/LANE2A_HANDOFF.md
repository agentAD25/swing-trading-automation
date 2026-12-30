# Lane 2A handoff — protected lifecycle durability

Consume contract `lane4a.trade_completion.6`. Do not import this runtime
until Lane 1 integrates the certified successor. Do not consume the
historical v5 fixture as the final accounting contract.

## Source identity

- Branch: `cursor/db-lane4a-trade-completion-durability`
- Contract: `docs/lane4a/CONTRACT.md`
- Consumer API: `src/swingtrade/lane4a/consumer.py`
- Mapping: `docs/lane4a/CONSUMER.md`
- Fixture: `tests/fixtures/lane4a/contract_v6.json`
- Predecessor: `d047a300a5b57b27b9e8938143351689a4d3ddb8` /
  `06c5d3589273dd74dc02645e480759ad34552528`
- Successor SHA/tree: attested after this commit

## Required consumption changes

1. Retrieve an existing admission with `require_existing_admission`. Do not
   call admission-capable APIs from the lifecycle consumer.
2. Isolated protected tests may call
   `admit_protected_developmental_handoff`. That call is not operational
   submission authority.
3. Reconstruct with `reconstruct_protected_lifecycle_view` after commit.
   Do not restore a private in-memory cache.
4. Persist optional broker-observed `FillEvent.fill_price`. Do not invent
   missing prices.
5. Treat `EXPIRED`, `REJECTED`, and `CANCELLED` as distinct observations.
6. Keep `authorizes_submission=false` and `may_resubmit=false`.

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
