# Successor PAPER campaign acceptance procedure

Current campaign identity:

`OPERATOR_LANE2_ALPACA_PAPER_VALIDATION_CAMPAIGN_AUTHORIZED`

Current signed end:

`2026-12-21T21:33:36Z` (unix `1797888816`, 16:33:36 ET).

Re-signing that identity is refused. `MAX_CAMPAIGN_DAYS` remains 14.
Lane 2 owns `CAMPAIGN_NAME` in `src/swingtrade/alpaca_paper_campaign.py`
and `_require_terms` exact-match. Lane 3 does not change that file.

## Proposed successor identity

`OPERATOR_LANE2_ALPACA_PAPER_VALIDATION_CAMPAIGN_20261221R2`

## Window

- `activated_at`: `2026-12-21T21:33:36Z` (equals old expiry; no overlap)
- `expires_at`: `2027-01-04T21:33:36Z` (unix `1799098416`, exactly 14 days)
- Sign and publish the bundle **before** 16:33:36 ET so there is no
  authorization gap. Until `activated_at`, `GRANT_NOT_ACTIVE` is correct.

## Preserved terms (must match `_require_terms`)

- host `paper-api.alpaca.markets` only
- attendance `attended`
- max qty `1`, max notional `500`
- daily new `3`, campaign new `8`
- replace/day `4`, withdraw/day `8`
- session hours `2`
- account GET ceiling `30`, broker GET ceiling `100`
- durable fields `intent_id`, `idempotency_key`, `client_order_id`
- read paths unchanged

New `grant_id`. Do not reuse Test A `client_order_id` values. Old-campaign
PostgreSQL consume rows stay bound to the old identity.

## Signing (Lane 2 Operator, interactive console)

1. Lane 2 source sets `CAMPAIGN_NAME` to the successor identity and
   independently verifies that exact tree.
2. Operator issues
   `OPERATOR_LANE2_ALPACA_PAPER_VALIDATION_SUCCESSOR_CAMPAIGN_AUTHORIZED`
   for that SHA/tree.
3. Interactive `write_signed_campaign` with canonical passphrase prompt
   `Alpaca PAPER Signing Key Passphrase`. Agents do not hold the
   passphrase.
4. Publish campaign and revocation bundles under ProgramData using the
   existing seal helpers. Do not copy the private key.

## Token

`OPERATOR_LANE2_ALPACA_PAPER_VALIDATION_SUCCESSOR_CAMPAIGN_AUTHORIZED`

Lane 3 instruction grants after the successor exists must name the new
`campaign_id`. This document does not activate the successor.
