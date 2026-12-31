# Lane 1 handoff — Lane 2A approved-trade lifecycle

Status: specialist packet. Not integration approval.

## Implementation scope

Lane 2A consumes independently verified Lane 4A v6 durability and the
certified Lane 2 serializer in isolated combined tests. The execution
consumer retrieves an existing admission with `require_existing_admission`
and reconstructs committed state with
`reconstruct_fresh_process_lifecycle_view`. Isolated protected fixtures may
call `admit_protected_developmental_handoff`. That call is not operational
submission authority.

This branch does not change Lane 3A, Lane 4A, Lane 1, or the installed
Lane 2 runtime. Production adapter wiring remains false.
`authorizes_submission` remains false. `may_resubmit` remains false.

## Identities

- Parent Lane 2A: `10baa81f81f0ea67a0d6420fca8c937c11ad2c84` /
  `2cf959614489803279d72b1dceb33adfe41e72b5`
- Certified starting candidate: `1291924b1f35b48b803bd5bc40527ba1f3a64fd6` /
  `7dfcb44798bcec218d7ac4d87a432064ac8f9813`
- Assignment-time canonical main:
  `ad6dbe21e2b662d0dd8abad447e434eeb7d752d4` /
  `ef794d28922c0e1687999025f82d31b99466e616`
- Current `origin/main`: `17bd431c0de1c9ae1cc785cb41e19118c87c3167` /
  `5934cdcd674264283674bfa40a8bab95b08246cc`
- Assignment-time Lane 4A v6:
  `e40a09eb7fc4d133173ca43126865e6e8060cc4e` /
  `09399ddd0a2b8af0ad4f56de147392cea8ba9469`
- Certified Lane 4A successor consumed here:
  `72b0470b7801584492f475ca0b869bf4581ba436` /
  `069dbd521356871752e51069d0089b8397b8d3b8`
- Lane 4A independent verifier: `52d8425a-9193-4142-ba02-c49d7a84705f`
- Lane 2 PR #196: `d117144cf44e9b46cc2fd7bcfa3cc497367c3cd7` /
  `d9d3c951afe83a8720d1c78af1169d4a3d075ef5`
- Lane 2 independent verifier: `d642999d-2db8-4532-a5c0-6e3b4650dee0`
- Successor SHA/tree: attested after this commit
- Original PRs `#188` and `#189` are closed. This successor preserves that
  ancestry and remains on `cursor/lane2a-approved-trade-lifecycle`.

## Combined acceptance

Isolated tests used disposable PostgreSQL on `127.0.0.1:55434` and a
synthetic broker. Target fulfillment and stop fulfillment both closed
without resubmission. Fresh-process reconstruction uses typed Lane 4A
views. Canonical close-capacity and execution-economics contracts are
inspected and remain default-denied. This is not operational PAPER
acceptance.

## Proposed migration

Revision 0004 compatibility in separate Lane 4 modules does not install
the protected v6 schema. The Lane 4A review stub
`docs/lane4a/proposed/0005_trade_completion_approval.py` still raises
`PROPOSED_REVISION_NOT_AUTHORIZED`. Operational application requires
independent Lane 4A verification, Lane 1 guarded-allowlist acceptance,
and a separate Operator grant.

## Economic authorization still required

Current grant remains PAPER AAPL BUY 1 LIMIT DAY, max notional 500.
Required later Operator decisions before operational use:

- Protective stop authorization
- Take-profit / bracket / OCO authorization
- Close-exit / SELL authorization for protection and timed liquidation
- Multi-target authorization
- Any quantity, instrument, or MARKET expansion

## Runtime dependencies

- Lane 1 integration of certified Lane 4A v6
  `72b0470b7801584492f475ca0b869bf4581ba436` /
  `069dbd521356871752e51069d0089b8397b8d3b8`
- Guarded operational migration and application-role grants
- Production CLI/runtime wiring. Current classification:
  `PRODUCTION_ENTRYPOINT_NOT_WIRED`
- Close-capacity Option A remains unissued. Ceilings remain 3/day and
  8/campaign.
- No scheduled task is installed by this branch

## Integration sequencing

1. Independent exact-tree verification of this Lane 2A candidate
2. Lane 1 review against Lane 4A v6 and Lane 2 PR #196
3. Do not integrate before Lane 4A durability exists for production use
4. Economic grants remain a separate Operator decision
5. Do not promote Proposed ADR-0020
6. Do not self-merge
