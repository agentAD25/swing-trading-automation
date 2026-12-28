# Lane 4A trade-completion durability contract

- Contract version: `lane4a.trade_completion.5`
- Previous versions: `lane4a.trade_completion.1` through `.4` remain as
  historical fixtures
- Upstream schema consulted: `lane3a.completion.1` from unmerged PR #185
- Lane 2A consumer inspected: PR #188
  `765a347452a8cad6004fb8aff66ddf966f3c4922` /
  `65f3b4f3a7312ff302dbc4f70baee29bfd4d597f`
- Status: branch-local. Not integrated. Not operational migration authority.
- `authorizes_submission` remains false.
- Trust boundary: `LANE4A_CALLER_BINDINGS_NOT_OPERATIONAL_GRANT`

Lane 4A does not import `swingtrade.lane3a` or `swingtrade.lane2a`.

## Reused persistence

- Canonical writer tables and `record_paper_intent` ceilings 3 and 8 remain.
- Guarded Alembic revisions remain `0001`–`0004`.
- v2 claim, lease, submission-marker, UNKNOWN, and receipt-binding rules
  remain in force.

## Execution accounting

v5 keeps the v4 per-order fill, reservation binding, observation-bound
release, and discrepancy-freeze rules and adds:

- native OCO evidence required before coverage de-duplication
- denial of unverified coverage-group over-reservation
- reservation-quantity overfill freeze with observed versus accepted
  accounting
- preservation of delayed fills after terminal reservation release

Unfilled entry quantity is not an open position. An OCO sibling fill does
not infer broker cancellation of the other leg.

## Protected instructions

Approved protected instructions may be stored with `store_protected_plan`.
They remain `PROTECTION_UNSUPPORTED` for operational admission. Intended
protection is not broker-accepted protection. Timed, multi-target, and
conditional exits remain operationally denied.

## Consumer interface

Lane 2A consumes `swingtrade.lane4a.consumer` as specified in
`docs/lane4a/CONSUMER.md` and `tests/fixtures/lane4a/contract_v5.json`.

## Fixtures

- `tests/fixtures/lane4a/contract_v1.json`
- `tests/fixtures/lane4a/contract_v2.json`
- `tests/fixtures/lane4a/contract_v3.json`
- `tests/fixtures/lane4a/contract_v4.json`
- `tests/fixtures/lane4a/contract_v5.json`
