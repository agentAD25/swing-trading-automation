# Final Lane 2 source-bound deployment handoff

- Status: Exact PR #184 integration complete. Released to Lane 2 for
  attended combined deployment and acceptance of `f081791`. Not
  unattended-activated. Zero PAPER submissions in this sitting.
- Date: 2026-12-24
- Classification:
  `LANE1_PR184_CROSS_DAY_RECOVERY_EXACT_INTEGRATION_COMPLETE_LANE2_DEPLOYMENT_RELEASED`
- Canonical main is now `f081791705498fff14bf064e9ef2357307f83ad4` /
  `017fc4cd055a7b53346f41f92aa599fe75b07010`.
- StatsEdge economic-admission renewal Option A is evaluator-effective
  on `origin/main` through `expires_at=1799080931`.
- `LIVE` remains unauthorized.

Reuse `docs/lane1/consolidated_successor_deployment_packet.md` and
`docs/lane1/consolidated_operator_approval_package.md`. This file
binds those packets to one independently verified identity. It does
not invent an instruction-specific grant.

## Deployment identity

| Field | Value |
| --- | --- |
| Commit | `f081791705498fff14bf064e9ef2357307f83ad4` |
| Tree | `017fc4cd055a7b53346f41f92aa599fe75b07010` |
| Branch | `cursor/lane2-cross-day-lifecycle-recovery` |
| Parent | `7e55bd5975d7d0d4f4883ac9a12b0693ba6dc99d` / `dfe07f1f247f1d3113ac8c95b436852a2522be71` |
| Independent verifier | `999904fb-5521-4f8c-8277-a1b1ccb5c89d` |
| Result | `INDEPENDENT_EXACT_TREE_PASS` for this SHA/tree only |
| PR #184 | MERGED at exact `f081791` |

Do not install `7e55bd5`. `7e55bd5` receipts do not bind `f081791`.
Install `f081791` / `017fc4cd` after the deploy token is effective.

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
- Lane 3 ADR-0017 Accepted. Lane 2 ADR-0017 Option A is Accepted on
  canonical main. This is not unattended activation.

## Current protected checkouts (do not move in this packet)

- Installed runtime `D:\SwingTrade\lane2-paper-runtime`:
  `7e55bd5975d7d0d4f4883ac9a12b0693ba6dc99d` /
  `dfe07f1f247f1d3113ac8c95b436852a2522be71`
- Protected Gmail checkout `D:\swing-trading-automation`:
  `70e20d191d0f0abe9a5ad12562fafc2aaee2b63a` /
  `ba43bac2403eae080eb2c6e720e96882b2f33e4c`
- Intake already reads `origin/main` inspection JSON. Do not move
  Gmail HEAD unless a later grant names a different executable.

`7e55bd5` receipts do not bind `f081791`. Refresh the three
PostgreSQL sittings after install of `f081791`.
Historical `DEP-DB-005` writer identity may be reused. Campaign `paper-campaign-1` counters and
historical consume records are preserved. Track A broker fill
`direct_aapl_replacement_01` /
`59e934e3-0fba-47b3-b468-977a73d7bd1c` at 341.95 remains historical
evidence.

## Gate order (do not skip)

1. Done. Operator issued
   `LANE1_CROSS_DAY_LIFECYCLE_RECOVERY_EXACT_INTEGRATION_AUTHORIZED`.
   GitHub `main` fast-forwarded `7e55bd5..f081791`. Lane 2 does not
   merge main.
2. Operator issues deploy and source-exact reactivation tokens naming
   `f081791` / `017fc4cd`.
3. Lane 2 installs this exact SHA on
   `D:\SwingTrade\lane2-paper-runtime` using the existing scripts.
   Abort unless HEAD and `HEAD^{tree}` equal `f081791` / `017fc4cd`
   and porcelain is empty.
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
git checkout --detach f081791705498fff14bf064e9ef2357307f83ad4
git rev-parse HEAD
git rev-parse "HEAD^{tree}"
git status --porcelain
```

Abort unless porcelain is empty and hashes equal
`f081791705498fff14bf064e9ef2357307f83ad4` /
`017fc4cd055a7b53346f41f92aa599fe75b07010`. Do not update
`D:\swing-trading-automation`.

```
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\lane2_install_unattended_runtime.ps1 -ExpectedCommit "f081791705498fff14bf064e9ef2357307f83ad4" -ExpectedTree "017fc4cd055a7b53346f41f92aa599fe75b07010"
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
