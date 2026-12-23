# Final Lane 2 source-bound deployment handoff

- Status: ADR-0017 Option A acceptance descendant independently
  verified. Canonical promotion of that descendant is gated on one
  remaining exact-source token. Do not run PostgreSQL acceptance on
  `f4448c8` if this descendant will become the installed identity.
- Date: 2026-12-23
- Classification:
  `LANE1_ADR0017_STANDING_UNATTENDED_ACCEPTANCE_INDEPENDENTLY_VERIFIED_EXACT_GRANT_PENDING`
- Canonical main remains `f4448c8f5f73db4b38286a3e72d80dd060a08888` /
  `b35028de76cf681fc75a48742b772dbffcffa866` until exact
  fast-forward of `7e55bd5`.
- StatsEdge economic-admission renewal Option A is evaluator-effective
  on `origin/main` through `expires_at=1799080931`.
- `LIVE` remains unauthorized.

Reuse `docs/lane1/consolidated_successor_deployment_packet.md` and
`docs/lane1/consolidated_operator_approval_package.md`. This file
binds those packets to one independently verified identity. It does
not invent an instruction-specific grant.

## Deployment identity

Final verified identity (policy-record descendant of `f4448c8`):

| Field | Value |
| --- | --- |
| Commit | `7e55bd5975d7d0d4f4883ac9a12b0693ba6dc99d` |
| Tree | `dfe07f1f247f1d3113ac8c95b436852a2522be71` |
| Branch | `cursor/lane1-adr0017-standing-unattended-acceptance` |
| Parent | `f4448c8f5f73db4b38286a3e72d80dd060a08888` / `b35028de76cf681fc75a48742b772dbffcffa866` |
| Independent verifier | `07b58c5d-c794-4d30-b6d6-89dcecd7802d` |
| Result | `INDEPENDENT_EXACT_TREE_PASS` for this SHA/tree only |
| Tests | 694 passed, 0 failed, 3 skipped, 0 collection errors |
| Skips | `FINAL_WRITER_RECOVERY_PRESENT` (2); disposable PostgreSQL grant (1). Skips are not passes. |
| Parent PASS `2e4121d6-8dc0-4c2f-bf3c-e82852adfcda` | Not transferred |

Do not install or run PostgreSQL acceptance against `f4448c8` if this
descendant will be the production identity. Do not install `f936306`,
`2f62447`, `5671f68`, `84f5a242`, `b028369`, or `57ab12f`.

Remaining exact integration token, then Lane 1 fast-forwards:

`LANE1_ADR0017_STANDING_UNATTENDED_ACCEPTANCE_EXACT_INTEGRATION_AUTHORIZED`

onto current main `f4448c8` / `b35028de`. Mechanism: one non-forced
fast-forward. GitHub predicted merge SHAs are forbidden. After that
fast-forward, install `7e55bd5` / `dfe07f1`.

## Preserved capabilities

- Lane 2 close-only SELL, fill reconciliation, unattended BUY, and
  source-identity hardening from PR #181.
- Unattended SELL remains denied even if standing `directions`
  include SELL.
- Lane 3 inspection JSON blob
  `e77bc6ee651ac900dfedccef3c4df2d47ce4c106` bound to S `70e20d19` /
  `ba43bac2`.
- Economic-admission evaluator blob
  `da95dc08d0d2d5d7074615fda42af6bb25789715`.
- Accepted writer blob
  `b84e99908dd4cc3261fe6b5a4cbe49830a5b4c48`.
- Eligibility blob `f6200ba620fec969f3a26a371f916c777fa8e0d8`.
- Dual S+A Option A JSON blob
  `26f62422f82b673273343d2d2c3fe92f01cfdad9`,
  `expires_at=1799080931` (`2027-01-04T16:42:11Z`), now an ancestor of
  `origin/main`. Evaluator `economic_admission_effective()` is True.
  Operator decision
  `OPERATOR_LANE3_STATSEDGE_PAPER_ECONOMIC_ADMISSION_WINDOW_RENEWED`
  is recorded separately from the integration token.
- Lane 3 ADR-0017 Accepted. Lane 2 ADR-0017 remains Proposed.

## Current protected checkouts (do not move in this packet)

- Installed runtime `D:\SwingTrade\lane2-paper-runtime`:
  `f4448c8f5f73db4b38286a3e72d80dd060a08888` /
  `b35028de76cf681fc75a48742b772dbffcffa866`
- Protected Gmail checkout `D:\swing-trading-automation`:
  `70e20d191d0f0abe9a5ad12562fafc2aaee2b63a` /
  `ba43bac2403eae080eb2c6e720e96882b2f33e4c`
- Intake already reads `origin/main` inspection JSON. Do not move
  Gmail HEAD unless a later grant names a different executable.

`f4448c8` receipts do not bind `7e55bd5`. Do not start PostgreSQL
acceptance on `f4448c8` if this descendant will be installed.
Refresh the three PostgreSQL sittings after install of `7e55bd5`.
Historical `DEP-DB-005` writer identity may be reused. Campaign `paper-campaign-1` counters and
historical consume records are preserved. Track A broker fill
`direct_aapl_replacement_01` /
`59e934e3-0fba-47b3-b468-977a73d7bd1c` at 341.95 remains historical
evidence.

## Gate order (do not skip)

1. Operator issues
   `LANE1_ADR0017_STANDING_UNATTENDED_ACCEPTANCE_EXACT_INTEGRATION_AUTHORIZED`
   for `7e55bd5` / `dfe07f1`. Lane 1 exact-fast-forwards canonical
   main. Lane 2 does not merge main. Prior token
   `LANE1_COMBINED_PAPER_SUCCESSOR_EXACT_INTEGRATION_AUTHORIZED`
   named `f4448c8` only and does not transfer.
2. After `7e55bd5` is an ancestor of `origin/main`, Operator issues
   deploy and source-exact reactivation tokens in section C of the
   approval package naming `7e55bd5` / `dfe07f1`.
3. Lane 2 installs this exact SHA on
   `D:\SwingTrade\lane2-paper-runtime` using the existing scripts
   in the consolidated successor packet. Abort unless HEAD and
   `HEAD^{tree}` equal `7e55bd5` / `dfe07f1` and porcelain is empty.
4. Fill persist submit 0 only after
   `OPERATOR_LANE2_TRACK_A_FILL_PERSIST_SUBMIT_ZERO_AUTHORIZED`.
5. Attended close-only SELL only after A2 and E1. Unattended SELL
   remains denied. Instruction-specific StatsEdge grant remains
   unfilled (package G). `LIVE` remains denied.

## Existing scripts (do not invent a runner)

After step 2 tokens are effective:

```
cd D:\SwingTrade\lane2-paper-runtime
git status --porcelain
git fetch origin
git checkout --detach 7e55bd5975d7d0d4f4883ac9a12b0693ba6dc99d
git rev-parse HEAD
git rev-parse "HEAD^{tree}"
git status --porcelain
```

Abort unless porcelain is empty and hashes equal
`7e55bd5975d7d0d4f4883ac9a12b0693ba6dc99d` /
`dfe07f1f247f1d3113ac8c95b436852a2522be71`. Do not update
`D:\swing-trading-automation`.

```
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\lane2_install_unattended_runtime.ps1 -ExpectedCommit "7e55bd5975d7d0d4f4883ac9a12b0693ba6dc99d" -ExpectedTree "dfe07f1f247f1d3113ac8c95b436852a2522be71"
```

Three current-source PostgreSQL sittings remain the existing
wrappers in the consolidated successor packet, with the same
ExpectedCommit/Tree. Rebind
`C:\ProgramData\swing-trading\lane2-paper-standing\unattended-activation.json`
from `docs/lane1/proposed_unattended_activation_successor.json`
using those same hashes. Do not copy the `57ab12f` record.

## Prohibitions

- Do not run this packet before the deploy token is effective.
- Do not submit PAPER or LIVE orders in this handoff.
- Do not create a second production scheduler.
- Do not poll Gmail.
- Do not replay `direct_aapl_replacement_01`.
- Do not lift Test A quarantine.
- `LIVE` remains denied.
