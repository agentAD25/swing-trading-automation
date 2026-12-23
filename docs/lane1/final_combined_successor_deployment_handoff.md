# Final Lane 2 source-bound deployment handoff

- Status: Released to Lane 2. Not canonical. Not installed. Not
  operationally activated. Zero PAPER submissions in this sitting.
- Date: 2026-12-23
- Classification:
  `LANE1_COMBINED_PR181_PR183_INDEPENDENTLY_VERIFIED_EXACT_GRANT_PENDING`
- Canonical main remains `5671f686d277931a99350ad1118537960ffeadc4` /
  `d0ad3ea8a1e33478c7aed51d0a32e74408cac632` until the Operator names
  the combined SHA below.
- `LIVE` remains unauthorized.

Reuse `docs/lane1/consolidated_successor_deployment_packet.md` and
`docs/lane1/consolidated_operator_approval_package.md`. This file
binds those packets to one independently verified identity. It does
not invent an instruction-specific grant.

## Deployment identity

| Field | Value |
| --- | --- |
| Combined commit | `f4448c8f5f73db4b38286a3e72d80dd060a08888` |
| Combined tree | `b35028de76cf681fc75a48742b772dbffcffa866` |
| Branch | `cursor/lane1-pr181-pr183-combined` |
| Parents | PR #181 `f936306efb684540d1679b9c0b7b3eb2a463d4f5` and PR #183 `2f62447ed31ba33b824ebecd1bfe24063e93d9e3` |
| Independent verifier | `2e4121d6-8dc0-4c2f-bf3c-e82852adfcda` |
| Result | `INDEPENDENT_EXACT_TREE_PASS` for this SHA/tree only |
| Tests | 692 passed, 0 failed, 3 skipped, 0 collection errors |
| Skips | `FINAL_WRITER_RECOVERY_PRESENT` (2); disposable PostgreSQL grant (1). Skips are not passes. |
| Parent PASS artifacts | Not transferred (`820861fe-56f3-4b34-b364-e2a5aaa0956a`, `bc-3abb6b94-bcd1-4587-b9f9-19401fffc8b7`) |

Do not install, activate, or fast-forward any other SHA. Do not
install `f936306`, `2f62447`, `5671f68`, `84f5a242`, `b028369`, or
`57ab12f` as an intermediate successor.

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
- Operator-selected Dual S+A Option A JSON blob
  `26f62422f82b673273343d2d2c3fe92f01cfdad9`,
  `expires_at=1799080931` (`2027-01-04T16:42:11Z`). Live on
  `origin/main` only after exact integration of this descendant.
- Lane 3 ADR-0017 Accepted. Lane 2 ADR-0017 remains Proposed.

## Current protected checkouts (do not move in this packet)

- Installed runtime `D:\SwingTrade\lane2-paper-runtime`:
  `57ab12f8985c597495299def119fbb929d4784f3` /
  `33306e96e3bb1a18639eebea0274842bc16d4457`
- Protected Gmail checkout `D:\swing-trading-automation`:
  `70e20d191d0f0abe9a5ad12562fafc2aaee2b63a` /
  `ba43bac2403eae080eb2c6e720e96882b2f33e4c`
- Intake already reads `origin/main` inspection JSON. Do not move
  Gmail HEAD unless a later grant names a different executable.

`57ab12f` receipts do not bind `f4448c8`. Refresh the three
PostgreSQL sittings after install. Historical `DEP-DB-005` writer
identity may be reused. Campaign `paper-campaign-1` counters and
historical consume records are preserved. Track A broker fill
`direct_aapl_replacement_01` /
`59e934e3-0fba-47b3-b468-977a73d7bd1c` at 341.95 remains historical
evidence.

## Gate order (do not skip)

1. Operator issues
   `LANE1_COMBINED_PAPER_SUCCESSOR_EXACT_INTEGRATION_AUTHORIZED`
   naming `f4448c8f5f73db4b38286a3e72d80dd060a08888` /
   `b35028de76cf681fc75a48742b772dbffcffa866`, verifier
   `2e4121d6-8dc0-4c2f-bf3c-e82852adfcda`, and
   `INDEPENDENT_EXACT_TREE_PASS`. Mechanism: one non-forced
   fast-forward onto then-canonical main `5671f686`. GitHub
   predicted merge SHAs are forbidden. Lane 1 executes that
   fast-forward. Lane 2 does not merge main.
2. After `f4448c8` is an ancestor of `origin/main`, Operator issues
   deploy and source-exact reactivation tokens in section C of the
   approval package.
3. Lane 2 installs this exact SHA on
   `D:\SwingTrade\lane2-paper-runtime` using the existing scripts
   in the consolidated successor packet. Abort unless HEAD and
   `HEAD^{tree}` equal the hashes above and porcelain is empty.
4. Fill persist submit 0 only after
   `OPERATOR_LANE2_TRACK_A_FILL_PERSIST_SUBMIT_ZERO_AUTHORIZED`.
5. Attended close-only SELL only after A2 and E1. Unattended SELL
   remains denied. Instruction-specific StatsEdge grant remains
   unfilled (package G). `LIVE` remains denied.

## Existing scripts (do not invent a runner)

After step 1 is an ancestor of `origin/main`:

```
cd D:\SwingTrade\lane2-paper-runtime
git status --porcelain
git fetch origin
git checkout --detach f4448c8f5f73db4b38286a3e72d80dd060a08888
git rev-parse HEAD
git rev-parse "HEAD^{tree}"
git status --porcelain
```

Abort unless porcelain is empty and hashes equal
`f4448c8f5f73db4b38286a3e72d80dd060a08888` /
`b35028de76cf681fc75a48742b772dbffcffa866`. Do not update
`D:\swing-trading-automation`.

```
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\lane2_install_unattended_runtime.ps1 -ExpectedCommit "f4448c8f5f73db4b38286a3e72d80dd060a08888" -ExpectedTree "b35028de76cf681fc75a48742b772dbffcffa866"
```

Three current-source PostgreSQL sittings remain the existing
wrappers in the consolidated successor packet, with the same
ExpectedCommit/Tree. Rebind
`C:\ProgramData\swing-trading\lane2-paper-standing\unattended-activation.json`
from `docs/lane1/proposed_unattended_activation_successor.json`
using those same hashes. Do not copy the `57ab12f` record.

## Prohibitions

- Do not run this packet before step 1 is an ancestor of
  `origin/main` and the deploy token is effective.
- Do not submit PAPER or LIVE orders in this handoff.
- Do not create a second production scheduler.
- Do not poll Gmail.
- Do not replay `direct_aapl_replacement_01`.
- Do not lift Test A quarantine.
- `LIVE` remains denied.
