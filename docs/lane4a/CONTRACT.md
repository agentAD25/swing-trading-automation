# Lane 4A trade-completion durability contract

- Contract version: `lane4a.trade_completion.7`
- Previous versions: `lane4a.trade_completion.1` through `.6` remain as
  historical fixtures
- Upstream schema consulted: `lane3a.completion.1` from unmerged PR #185
- Lane 2A consumer inspected: PR #188 assignment identity
  `d580dd71d0081977b1c9f0082d843ac1ba60ec45` /
  `49d4dcc06ab5b8e97db2d01a29f0e70e3f34ef08`
- Status: branch-local. Not integrated. Not operational migration authority.
- `authorizes_submission` remains false.
- Trust boundary: `LANE4A_CALLER_BINDINGS_NOT_OPERATIONAL_GRANT`

Lane 4A does not import `swingtrade.lane3a` or `swingtrade.lane2a`.

## Reused persistence

- Canonical writer tables and `record_paper_intent` ceilings 3 and 8 remain.
- Guarded Alembic revisions remain `0001`–`0004`.
- v2 claim, lease, submission-marker, UNKNOWN, and receipt-binding rules
  remain in force.
- v5 native OCO, reservation overfill, and delayed-fill freeze rules remain.

## Authoritative broker identity

New eligible admissions bind one restart-stable broker `client_order_id`
that certified Lane 2 can parse. Construction is
`lane4a.broker_identity.1`: `lane2` plus a 32-character hex digest of the
durable admission material, including original instruction identity,
completion revision, approval receipt, economics digest, account, campaign,
PAPER environment, and intent identity.

The PAPER writer token remains `client_<24 hex>` on `order_intents`. That
writer token is not submitted to Alpaca.

`AdmissionResult.client_order_id` is the stored broker identity.
`writer_client_order_id` is the persistence token. Historical
`client_<24 hex>` rows stay intact. Reconstruction of a historical row
returns the stored value and does not mint a `lane2` alias. ENTRY fills
must match the stored identity for that admission.

This identity binding is not submission authority.
`authorizes_submission` remains false.

## Protected developmental admission

Operational `admit_handoff` still returns `PROTECTION_UNSUPPORTED` for
protected instructions. Isolated developmental admission uses
`admit_protected_handoff` / `admit_protected_developmental_handoff`.

That path persists intended protection and a durable lifecycle row. It does
not authorize submission. `operationally_executable` remains false.

`require_existing_admission` retrieves an existing admission and never
creates one.

## Durable protected lifecycle

Committed records reconstruct:

- approved stop and target economics
- protection model and order class
- receipt identity separate from economics digest
- account binding, max notional, authorization reference
- stable broker idempotency identity
- parent and child broker identities
- native OCO evidence and stop/target reservations
- broker-accepted versus active protection
- missing, rejected, gap, sibling-cancel, and cancel-uncertain events
- terminal flat confirmation
- UNKNOWN and frozen recovery

Intended protection is not broker-accepted protection. Broker-accepted
protection is not active until activation is confirmed.

## Observation distinctions

`EXPIRED`, `REJECTED`, and `CANCELLED` are distinct Lane 4A broker states
and `last_broker_outcome` values. The canonical writer still has no
`EXPIRED` or `CANCELLED` paper outcome.

## Fill prices and P&L

`FillEvent.fill_price` is optional. Missing prices stay empty. Averages and
realized PAPER P&L are computed only from stored observed prices.

## Closing capacity

`OPERATOR_LANE4_NEW_EXPOSURE_ADMISSION_CEILING_OPTION_A` is not issued.
`close_capacity_policy_accepted()` remains false. Every admission, including
a later close-only action, still counts against 3/day and 8/campaign.
`inspect_admission_capacity` reuses `lane4.close_capacity.2` counting and,
when a parent intent is supplied, `recover_close_capacity`. Verified close
mutations remain fail-closed.

## Fill-price interpretation

Lane 4A fill events keep incremental quantity and optional individual
execution price. Averages and realized PAPER P&L follow
`lane4.execution_economics.2`: missing prices stay empty, and P&L is
computed only when both entry and exit averages exist. Writer terminal
economics are recovered from the parent intent when Lane 4 observations
exist.

## Consumer interface

Lane 2A consumes `swingtrade.lane4a.consumer` as specified in
`docs/lane4a/CONSUMER.md` and `tests/fixtures/lane4a/contract_v7.json`.

## Fixtures

- `tests/fixtures/lane4a/contract_v1.json`
- `tests/fixtures/lane4a/contract_v2.json`
- `tests/fixtures/lane4a/contract_v3.json`
- `tests/fixtures/lane4a/contract_v4.json`
- `tests/fixtures/lane4a/contract_v5.json`
- `tests/fixtures/lane4a/contract_v6.json`
- `tests/fixtures/lane4a/contract_v7.json`
