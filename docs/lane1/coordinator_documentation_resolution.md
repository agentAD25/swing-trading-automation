# Coordinator documentation resolution for the combined successor

- Status: Lane 1 merge recipe. Not applied to canonical main.
- Conflicted paths on `origin/main` vs PR #181 `84f5a242`:
  `docs/CURRENT_STATE.md`, `docs/ENGINEERING_JOURNAL.md` only.
- Classification: coordinator-owned documentation collision. Not
  `CROSS_WORKSTREAM_CONTRACT_CONFLICT`.

Lane 2 owns the later merge of then-current main into PR #181 after
closing-order engineering. Lane 1 does not edit the specialist PR in
this checkpoint. Use this recipe at that merge.

## CURRENT_STATE.md

Keep **both** sides. Do not drop `LIVE` unauthorized statements.

1. Prepend one new Lane 1 integration paragraph only after the combined
   tree is independently verified and Operator-named. That paragraph
   must state:
   - exact combined commit/tree and verifier UUID
   - PR #182 / `5671f68` Lane 3 inspection bind is an ancestor
   - PR #181 functional source is an ancestor
   - writer blob `b84e99908dd4cc3261fe6b5a4cbe49830a5b4c48`
   - Track A `direct_aapl_replacement_01` broker fill at 341.95, durable
     persist still requires installed successor + submit-0 token
   - `production_forward_intake_enabled()` is live-effective from
     `origin/main` JSON bound to S `70e20d19` / eligibility blob
     `f6200ba620fec969f3a26a371f916c777fa8e0d8`
   - economic admission expires `1798077600` unless a later Dual S+A
     renewal is an ancestor of `origin/main`
   - unattended SELL denied; LIVE denied
2. Keep main's Lane 3 2026-12-23 inspection-bind paragraph, but the
   stale clause "so `production_forward_intake_enabled()` stays False
   until this descendant is an ancestor of `origin/main`" is factually
   spent: `5671f68` **is** `origin/main`. Replace that clause, in the
   new prepend only, with the live-gate fact above. Do not rewrite the
   historical paragraph in place.
3. Keep PR #181's 2026-12-23 fill-reconciliation and unattended-
   consumption paragraphs. Correct their "canonical main remains
   `57ab12f`" wording only in the new prepend; leave the historical
   sentences as then-true.
4. Keep PR #181's stale intake-False sentence as historical. The new
   prepend states current intake True.

## ENGINEERING_JOURNAL.md

Append-only. Concatenate:

1. Main's `2026-12-23 — Lane 3 Dual S+A inspection-activation bind to
   70e20d19`
2. PR #181's `2026-12-23 — Lane 2 Track A fill reconciliation and
   successive-instruction closure`
3. PR #181's `2026-12-23 — Lane 2 unattended StatsEdge consumption
   wiring`
4. One new Lane 1 combined-tree entry after independent PASS, naming
   both parents and stating parent PASS is not transferred.

Do not rewrite prior entries.

## Paths Lane 2 must not clobber from main

- `docs/connectivity/gmail-statsedge-inspection-activation.json`
  (decision AUTHORIZED, S `70e20d19` / `ba43bac2`, verifier
  `bc-b732869d-f252-42b2-9266-5c7954474135`)
- `tests/group4_email/test_signal_eligibility.py` if main-only
- Eligibility blob `f6200ba620fec969f3a26a371f916c777fa8e0d8`

PR #181 did not edit those paths. A normal merge keeps them.

## Paths this package must not edit now

Do not apply this recipe to canonical main in this sitting. Do not
create a third CURRENT_STATE collision by committing those files on
the coordinator branch.
