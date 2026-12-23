# Consolidated Operator approval package — 2026-12-23

- Status: Lane 1 preparation. Not issued. Not canonical. Not economic
  authorization.
- Canonical main: `5671f686d277931a99350ad1118537960ffeadc4` /
  `d0ad3ea8a1e33478c7aed51d0a32e74408cac632`
- PR #181: `84f5a24297f7f6a8ec3cde248d514b3c259ca877` /
  `1585cca7e26b7205d1e400f47f5eb2ab9f5216b7`
- Installed runtime: `57ab12f8985c597495299def119fbb929d4784f3` /
  `33306e96e3bb1a18639eebea0274842bc16d4457`
- Combined successor SHA/tree: **unknown**. Do not treat a future hash
  as authorized.

Issue these as separate tokens. Do not infer one from another. Do not
fill instruction-specific authority before an authentic complete
StatsEdge instruction exists. `LIVE` stays denied.

## A. Non-economic policy acceptance

### A1. Lane 2 ADR-0017 Option A for the eventual combined successor

Canonical file `docs/adr/0017-standing-unattended-paper-runtime.md`
remains **Proposed**, Decision blank. ProgramData
`consolidated-decision.json` recording `adr_0017 Option A accepted` is
not canonical authority and does not override the repository file.

Token, after the combined tree exists and has
`INDEPENDENT_EXACT_TREE_PASS`:

`OPERATOR_ADR0017_STANDING_UNATTENDED_PAPER_RUNTIME_OPTION_A_ACCEPTED`

Bind that token to the exact combined commit and tree only. Do not
accept it for `84f5a242`, `b028369`, or `5671f68` alone.

This is standing unattended PAPER policy. It is not an order, not a
SELL, and not LIVE. Distinct from Lane 3 ADR-0017 economic admission,
which is already Accepted.

ADR-0018 remains Proposed. Do not reopen lost-key recovery.

### A2. Close-only SELL standing-direction amendment

Not a new ADR. ADR-0012 Option A already permits attended sells solely
to close a confirmed campaign-created position.

Token:

`OPERATOR_LANE2_STANDING_CLOSE_ONLY_SELL_AMENDMENT_AUTHORIZED`

Envelope:

- Add `SELL` to standing `directions` solely to close a verified
  campaign-created long.
- First closing-order **acceptance** is attended and explicitly
  authorized by a later token in section E.
- Unattended closing orders remain denied until a separable future
  token in section E2.
- No short selling. Lifecycle `_require_terms` must keep
  `SHORT_SALE_DENIED` for any SELL that is not a verified close.
- No unrestricted liquidation.
- No sale beyond verified available long quantity.
- Preserve AAPL, qty 1, max position 1, max open 1, max notional 500,
  daily 3, campaign 8, LIMIT DAY, `live=DENIED`.
- Expiry remains `2027-01-04T16:42:11Z` unless standing is separately
  renewed.

Full text: `docs/lane1/standing_close_only_sell_amendment.md`.

## B. Exact canonical integration

Token, after Lane 2 publishes the closing-order successor, merges
then-current main with a normal merge commit, and a **new** independent
exact-tree PASS names that SHA/tree:

`LANE1_COMBINED_PAPER_SUCCESSOR_EXACT_INTEGRATION_AUTHORIZED`

Must name the exact commit and tree. Must not name `84f5a242` or
`5671f68` as the integrated result. GitHub predicted merge SHAs are
forbidden. Mechanism: one non-forced fast-forward of the independently
verified combined commit onto then-canonical main.

Keep main's Lane 3 inspection JSON `70e20d19` bind. Resolve
`docs/CURRENT_STATE.md` and `docs/ENGINEERING_JOURNAL.md` using
`docs/lane1/coordinator_documentation_resolution.md`.

## C. Exact runtime deployment and activation

Tokens, after B is an ancestor of `origin/main`:

1. `OPERATOR_LANE2_SUCCESSOR_RUNTIME_DEPLOY_AUTHORIZED` naming the
   deployed commit/tree for `D:\SwingTrade\lane2-paper-runtime`.
2. `OPERATOR_LANE2_STANDING_PAPER_RUNTIME_AUTHORIZED` source-exact
   reactivation of `unattended-activation.json` to that same
   commit/tree. The `57ab12f` record cannot authorize the successor.

Do not install `5671f68` or `84f5a242` as an intermediate production
runtime. Leave Gmail checkout at `70e20d19` unless a later grant names
a different executable. Intake already reads `origin/main`.

Packet: `docs/lane1/consolidated_successor_deployment_packet.md`.
Prepared activation template:
`docs/lane1/proposed_unattended_activation_successor.json`.
Placeholders in that template are not authorization.

## D. Non-economic terminal fill reconciliation

After C, persist the already filled Track A order through the accepted
writer with **submit 0**:

- Instruction `direct_aapl_replacement_01`
- Broker order `59e934e3-0fba-47b3-b468-977a73d7bd1c`
- Broker fill quantity 1 at 341.95
- Current durable outcome `ACKNOWLEDGED`; restart `RECONCILE`

Token:

`OPERATOR_LANE2_TRACK_A_FILL_PERSIST_SUBMIT_ZERO_AUTHORIZED`

This is not a new order, not a SELL, and not StatsEdge. Historical
`direct_aapl_test_a` stays quarantined. Campaign counters and consume
records are preserved, not reset.

PR #181 already contains `reconcile_acknowledged_fill`. It cannot run
on the installed `57ab12f` tree.

## E. Actual PAPER closing-order authorization

Separable from A2 (policy) and from B (source).

### E1. First attended close

`OPERATOR_LANE2_ATTENDED_CLOSE_ONLY_SELL_AUTHORIZED`

Issue only after: combined source is installed; fill persist in D has
durable `FILL`; position is a verified campaign-created long of 1 AAPL;
A2 is effective; a named close instruction exists. PAPER host only.
Quantity may not exceed verified available long. No short.

### E2. Unattended close — future, denied now

`OPERATOR_LANE2_UNATTENDED_CLOSE_ONLY_SELL_AUTHORIZED`

Do not issue in this package. Requires A1 for the named successor,
complete close lifecycle independently verified on that tree, and E1
evidence. Until then unattended SELL stays denied.

## F. StatsEdge economic-admission renewal

Current public window `expires_at=1798077600`
(`2026-12-23T21:00:00-05:00`). Not extended here.

Use Dual S+A. Do not edit timestamps on the live JSON.

Recommended Option A expiry: `1799080931`
(`2027-01-04T16:42:11Z`), the signed standing campaign end. Must not
exceed campaign end. Envelope unchanged: PAPER AAPL BUY 1 LIMIT DAY
`max_notional=500`, SELL not included, source S `70e20d19` /
`ba43bac2`, verifier `bc-b732869d-f252-42b2-9266-5c7954474135`.

Tokens:

1. `OPERATOR_LANE3_STATSEDGE_PAPER_ECONOMIC_ADMISSION_WINDOW_RENEWED`
   for the Dual S+A descendant A that names the new `expires_at`.
2. Exact integration of that A onto then-current main.

Lane 3 ADR-0017 Option A is already Accepted. Do not accept it again.
Detail: `docs/lane1/statsedge_economic_admission_renewal_option.md`.

## G. Authentic instruction-specific authority

Do not request and do not issue until an authentic complete current
StatsEdge instruction exists. Economic admission is not that grant.

## Issue order after Lane 2 combined PASS

1. A1, A2, F (non-economic / admission window) as applicable
2. B exact integration
3. C deploy and source-exact reactivation
4. D fill persist submit 0
5. E1 only when an attended close is actually wanted
6. G only after an authentic StatsEdge instruction exists
7. E2 not in this sitting
