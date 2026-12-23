# Consolidated PAPER execution integration preparation

- Status: Lane 1 preparation package. Not canonical. Not operational
  activation. Not Operator acceptance.
- Date: 2026-12-23
- Observation time: 2026-12-23 10:30–10:32 ET (`now=1798039927`)
- Canonical main: `5671f686d277931a99350ad1118537960ffeadc4` /
  `d0ad3ea8a1e33478c7aed51d0a32e74408cac632`
- This document does not merge, install, activate, submit a PAPER
  order, persist the installed fill, poll Gmail, or authorize `LIVE`.

Parent verification of an earlier tree is not certification of a later
combined tree.

## 1. Attested identities

| Surface | Commit | Tree | Notes |
| --- | --- | --- | --- |
| GitHub `main` / `origin/main` | `5671f686d277931a99350ad1118537960ffeadc4` | `d0ad3ea8a1e33478c7aed51d0a32e74408cac632` | Parent `57ab12f8985c597495299def119fbb929d4784f3`. PR #182 `MERGED` at `2026-12-23T15:24:54Z`. Fast-forward, not a GitHub merge SHA. |
| PR #181 head | `84f5a24297f7f6a8ec3cde248d514b3c259ca877` | `1585cca7e26b7205d1e400f47f5eb2ab9f5216b7` | Branch `cursor/lane2-unattended-instruction-consume`. OPEN. `mergeable=CONFLICTING`. `mergeStateStatus=DIRTY`. |
| Installed Lane 2 runtime `D:\SwingTrade\lane2-paper-runtime` | `57ab12f8985c597495299def119fbb929d4784f3` | `33306e96e3bb1a18639eebea0274842bc16d4457` | Detached, clean. Not updated. |
| Protected Gmail checkout `D:\swing-trading-automation` | `70e20d191d0f0abe9a5ad12562fafc2aaee2b63a` | `ba43bac2403eae080eb2c6e720e96882b2f33e4c` | Detached, clean. HEAD not updated. Fetch-only of `origin/main`. |
| Writer blob | `b84e99908dd4cc3261fe6b5a4cbe49830a5b4c48` | n/a | Identical on main, PR #181, and installed runtime. |
| Eligibility blob | `f6200ba620fec969f3a26a371f916c777fa8e0d8` | n/a | Identical on S `70e20d19`, main, PR #181, Gmail checkout, and runtime. |
| Economic-admission blob | `da95dc08d0d2d5d7074615fda42af6bb25789715` | n/a | Identical on S, main, Gmail checkout, and runtime. |
| Inspection JSON blob on main | `e77bc6ee651ac900dfedccef3c4df2d47ce4c106` | n/a | Names S `70e20d19` / `ba43bac2` / verifier `bc-b732869d-f252-42b2-9266-5c7954474135`. |

PR #181 ancestry:

- Merge-base with current main: `57ab12f8985c597495299def119fbb929d4784f3`
- Ahead/behind `origin/main...PR181`: main 1, PR 3
- Current main is not an ancestor of PR #181
- PR #181 is not an ancestor of current main
- Commits on PR #181 after `57ab12f`: `9c7505ca877de282bfcc167ec4db683db0aaa64d` (unattended StatsEdge consumption), `b028369ff6a3d2d1a8ca1bd53cbec79412521ecc` (source-identity and scheduler-outcome hardening), `84f5a24297f7f6a8ec3cde248d514b3c259ca877` (durable fill reconciliation and successive Track A CLI)

## 2. Conflict classification

`git merge-tree --write-tree origin/main PR#181` conflicts only:

- `docs/CURRENT_STATE.md`
- `docs/ENGINEERING_JOURNAL.md`

Both sides prepended distinct 2026-12-23 evidence. This is a
coordinator-owned documentation collision, not
`CROSS_WORKSTREAM_CONTRACT_CONFLICT`. Resolution rule: keep main's
Lane 3 sentences, append Lane 2 evidence, drop neither `LIVE`
unauthorized statement, and do not treat either parent verification as
certification of the merge.

Lane 3 inspection JSON and `tests/group4_email/test_signal_eligibility.py`
changed only on main. PR #181 did not edit those paths. A later
history-preserving merge must keep main's `70e20d19` bind.

Lane 1 does not edit the specialist PR during this checkpoint. Lane 2
owns the later merge of then-current main after closing-order
engineering lands on the same PR.

The conflicted merge-tree object is not a candidate commit and is not
independently verified.

## 3. Independent evidence already on file

| Candidate | Verifier | Result | Transfer |
| --- | --- | --- | --- |
| `5671f686` / `d0ad3ea8` | `bc-f5bf7bd2-c511-4b2f-b263-32b90a6ab2a9` | `INDEPENDENT_EXACT_TREE_PASS`. 70 passed. Inherited MyPy scoped out. | Certifies that SHA/tree only. |
| `84f5a242` / `1585cca7` | `e19530a7-496b-4f9f-b612-dae213c93e02` | `INDEPENDENT_EXACT_TREE_PASS`. 209 passed, 1 skipped (`FINAL_WRITER_RECOVERY_PRESENT`). | Certifies that SHA/tree only. Does not certify a merge with `5671f68`, and does not certify a later closing-order successor. |

The inherited skip is not a pass.

## 4. Lane 3 forward-intake

Independently observed this sitting, without a Gmail poll:

- Gmail checkout `production_forward_intake_enabled()` = `True`
- Extra-args call = `False`
- Installed Lane 2 runtime intake = `True`
- PR #181 worktree intake = `True`
- `economic_admission_effective()` = `True` on Gmail checkout, runtime, and PR #181 worktree
- Economic window remains `expires_at=1798077600` (`2026-12-23T21:00:00-05:00`). Not extended.

Intake reads `origin/main` JSON. Because HEAD eligibility blobs already
equal S `70e20d19`, installing `5671f68` onto the Gmail checkout or the
Lane 2 runtime is not required for intake. A true intake result is
inspection only. It is not an instruction grant and not an order.

Canonical `docs/CURRENT_STATE.md` on `5671f68` still contains descendant
wording that intake stays False until that descendant is an ancestor of
`origin/main`. That sentence is now stale. The live gate is the public
JSON plus blob comparison. Lane 1 corrects the current-state sentence
only in a later authorized integration record.

No authentic current StatsEdge instruction, instruction-specific grant,
or executable handoff was inspected or fabricated this sitting.

## 5. Governing policy already in force

Do not create a duplicate ADR.

| Record | Canonical status | What it already covers | What it does not cover |
| --- | --- | --- | --- |
| ADR-0012 Option A | Accepted | Attended Alpaca PAPER campaign: AAPL, LIMIT DAY, one share, $500, max position 1, daily 3, campaign 8, close-only sells of a confirmed campaign-created position, LIVE denied | Unattended trading |
| ADR-0016 Option A | Accepted | Inspection labels only | Economic dispatch |
| Lane 3 `docs/adr/0017-statsedge-paper-economic-admission.md` | Accepted | BUY, one share, LIMIT, DAY, $500, exact-source admission | SELL, close, unattended runtime |
| Lane 2 `docs/adr/0017-standing-unattended-paper-runtime.md` | Proposed | Proposed standing unattended PAPER runtime | Not accepted by the Lane 3 ADR-0017 Decision |
| ADR-0018 | Proposed | Lost-key recovery proposal | Not reopened here |

Installed standing authorization currently binds:

- decision `OPERATOR_LANE2_STANDING_PAPER_RUNTIME_AUTHORIZED`
- host `paper-api.alpaca.markets`
- instruments `AAPL`
- sources `DIRECT_AAPL`, `STATSEDGE`
- directions `BUY` only
- `max_qty=1`, `max_position=1`, `max_open=1`, `max_notional=500`
- daily 3, campaign 8
- `live=DENIED`
- expiry `2027-01-04T16:42:11Z`

Installed `unattended-activation.json` binds source
`57ab12f8985c597495299def119fbb929d4784f3` /
`33306e96e3bb1a18639eebea0274842bc16d4457`. Candidate source-identity
hardening makes that record unable to authorize a different executable.

ProgramData `consolidated-decision.json` records
`OPERATOR_LANE2_LOST_KEY_STANDING_PAPER_SERVICE_AUTHORIZED` and states
`adr_0017 Option A accepted` / `adr_0018 Option A accepted`. Canonical
ADR files remain Proposed. This package does not silently treat those
Proposed ADRs as Accepted. The conflict is recorded, not resolved.

Production lifecycle `_require_terms` still rejects non-BUY with
`SHORT_SALE_DENIED`. Economic admission JSON is BUY-only. Current AAPL
position 1 therefore blocks the next BUY until a bounded close path
exists. Lane 2 is still engineering that path. No closing order is
authorized.

## 6. Scope of the eventual combined tree

One later tree, after Lane 2 finishes, should contain all of:

1. Canonical Lane 3 intake bind already on `5671f68`
2. PR #181 unattended StatsEdge consumption
3. Source-identity and scheduler-outcome hardening
4. Durable terminal-fill reconciliation
5. Successive Track A instruction handling
6. Forthcoming bounded PAPER closing-order support

Do not install `5671f68` onto the Lane 2 runtime now. Do not install
`84f5a242` now. Either install would be an incomplete successor and
would force a second deployment.

## 7. Integration-owned work completed this sitting

- Fetched and attested GitHub, origin, runtime, and Gmail identities
- Classified PR #181 as diverged and documentation-conflicting
- Confirmed Lane 3 JSON auto-keeps from main
- Confirmed writer, eligibility, and admission blobs
- Independently observed intake True and economic admission True
- Inspected governing ADRs and standing policy ceilings
- Recorded that parent PASS does not certify a combined tree
- Prepared this package on an isolated worktree at `5671f68`

Not done, because unauthorized or incomplete:

- Canonical promotion
- Runtime install or unattended reactivation
- Fill persistence on the installed runtime
- Closing-order implementation
- PAPER submission or close
- Gmail poll
- ADR acceptance
- CURRENT_STATE / journal / workstream-status updates on canonical main

## 8. Remaining Operator decisions

These are the exact remaining decisions. None is issued by this package.

1. **Lane 2 ADR-0017 Option A for the eventual successor.** Canonical
   file remains Proposed. If the Operator intends standing unattended
   authority for the combined tree, accept Option A for that exact
   independently verified commit and tree. Do not accept it for
   `84f5a242` alone.
2. **Canonical recording of ADR-0018.** File remains Proposed. Do not
   reopen lost-key recovery unless a new recovery is required.
3. **Close-only SELL standing direction.** ADR-0012 already permits
   sells only to close a confirmed campaign-created position inside the
   attended campaign. Installed standing authorization currently lists
   `directions=['BUY']`. Adding `SELL` solely to close that position is
   a standing-policy amendment. It is not a new ADR. Ceilings stay
   max position 1, quantity 1, daily 3, campaign 8. LIVE stays denied.
   Short sale stays denied.
4. **Attended versus unattended close.** ADR-0012 is attended. An
   unattended close additionally requires decision 1 for the named
   successor and decision 3. This assignment authorizes neither.
5. **Exact integration authorization** of the eventual combined SHA/tree
   after Lane 2 reconciliation and a fresh independent exact-tree PASS.
6. **Source-exact unattended reactivation** naming that installed
   commit and tree. The current `57ab12f` activation record cannot
   authorize a successor.
7. **Economic-admission window** after `2026-12-23T21:00:00-05:00` if
   Track B must remain effective. Current grant is not extended here.
8. **Instruction-specific grant** only after an authentic current
   complete StatsEdge instruction exists.

Lane 3 ADR-0017 Option A is already Accepted. Do not accept it again.
Do not create ADR-0019 or a second closing-order contract.

## 9. Minimal attended deployment requirements

After Lane 2 publishes the closing-order successor on PR #181:

1. Lane 2 merges then-current `main` with a normal merge commit. No
   force-push. Keep main's Lane 3 JSON. Resolve only documentation
   conflicts as in section 2.
2. Fresh independent exact-tree verification of that reconciled
   SHA/tree. Parent PASS of `84f5a242` or `5671f68` is not transferred.
3. Operator issues the remaining policy decisions that apply to that
   exact tree, then exact integration authorization.
4. Lane 1 performs one non-forced canonical promotion. GitHub,
   `origin/main`, and the authorized SHA/tree must agree.
5. One attended install of that exact canonical tree onto
   `D:\SwingTrade\lane2-paper-runtime`. Do not install an earlier
   incomplete successor first.
6. Leave Gmail checkout HEAD at `70e20d19` unless a later grant names a
   different executable. Intake already reads `origin/main`.
7. Rebind `unattended-activation.json` to the newly installed commit
   and tree. Preserve campaign identity, counters, consume records,
   Test A quarantine, and durable outcomes. Do not reset or delete.
8. After install, Lane 2 may persist the already filled
   `direct_aapl_replacement_01` outcome through the accepted writer
   with submit 0. That persist is not authorized in this sitting.
9. Closing-order submission remains closed until the Operator
   authorizes an actual close. This package does not.
10. If deployment occurs after `1798077600`, Track B economic admission
    is False unless decision 7 is issued.

## 10. Non-effects

Protected checkout HEAD remains `70e20d19`. Installed runtime remains
`57ab12f`. Canonical main remains `5671f68`. PR #181 remains `84f5a242`.
No PAPER submission. No provider economic action. `LIVE=DENIED`.
This descendant cannot embed its own hash.

## 11. 10:38 ET sitting — coordinator package completion

Re-attested at 10:38–10:40 ET 2026-12-23. Identities in section 1 are
unchanged. Lane 2 closing-order source is still unpublished. PR #181
head remains `84f5a242` / `1585cca7`. No later `cursor/lane2*` close or
sell branch exists on origin.

Coordinator-owned artifacts added beside this file, still off-main:

- `docs/lane1/consolidated_operator_approval_package.md`
- `docs/lane1/coordinator_documentation_resolution.md`
- `docs/lane1/statsedge_economic_admission_renewal_option.md`
- `docs/lane1/standing_close_only_sell_amendment.md`
- `docs/lane1/consolidated_successor_deployment_packet.md`
- `docs/lane1/proposed_economic_admission_renewal.json`

Inspection JSON on canonical main remains the `70e20d19` bind. It was
not edited. Economic-admission JSON on canonical main was not silently
extended. Lane 2 ADR-0017 remains Proposed in the repository.

Single remaining source dependency: independently verified Lane 2
bounded closing-order successor, then history-preserving merge onto
`5671f68`, then a fresh independent exact-tree PASS of that combined
tree. Parent PASS of `84f5a242` or `5671f68` does not certify it.

## 12. 10:44 ET sitting — remaining coordinator corrections

Re-attested at 10:44–10:47 ET. Canonical main, PR #181, runtime, Gmail
HEAD, writer blob, intake True, and economic admission True are
unchanged. Closing-order source is still unpublished. Scheduler
`swing-trading-lane2-paper-runtime` is Ready; 10:45 ET cycle result 0,
submit 0, LIVE denied, installed tree still reports `ACTIVATED`
without `UNATTENDED_CYCLE_OUTCOME`.

Coordinator corrections on this off-main branch:

- Proposed renewal JSON now uses exactly the evaluator key set.
- Close-only amendment records that extra standing keys are ignored
  by the current loader; the envelope belongs in a sibling decision
  JSON and in Lane 2 lifecycle checks.
- Deployment packet now includes detached checkout, aggregator grant
  environment values, and the successor activation template.
- Combined CURRENT_STATE / journal text is prepared in
  `docs/lane1/prepared_combined_documentation.md` and is not applied
  to canonical main.

Lane 3 inspection JSON remains the `70e20d19` bind. Live economic
JSON remains `expires_at=1798077600`.
