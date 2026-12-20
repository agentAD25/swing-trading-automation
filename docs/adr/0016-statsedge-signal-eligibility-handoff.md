# ADR-0016: StatsEdge signal eligibility handoff

- Status: Accepted
- Date: 2026-12-19
- Sole Phase 1 decider: Human Operator
- Scope: Broker-neutral, non-executable projection of StatsEdge
  `SignalCandidate` and HMAC research records toward a future PAPER
  admission contract
- Supersedes: None
- Superseded by: None

## Context

Accepted ADR-0014 persists privacy-minimized research records with
`economic_dispatch=False` and `order_intent=NONE`. `NoOrderHandoff`
exists only for complete unambiguous review and remains
`executable=False`. The Group 4A economic parser admits fixture
provenance only. The named Alpaca PAPER campaign instrument is AAPL.

The Operator wants the first authorized PAPER order to originate from a
legitimate StatsEdge trading email when possible. No accepted contract
currently converts a Gmail-classified StatsEdge body into
`OrderIntent`. Stored research inventory from 2026-12-03 through
2026-12-11 contains MRNA, PYPL, NTRA, SMMT, and RXST rows, all
`CONFLICTING_OR_AMBIGUOUS`, none AAPL, all `handoff=no`.

Lane 3 may project eligibility and name missing fields. It may not
treat proposed labels as execution authority.

## Safety impact

`DRY_RUN` stays the only authorized trading mode in this candidate.
This ADR does not authorize Gmail writes, checkpoint reset, credential
changes, PostgreSQL connections, PAPER orders, or `LIVE`. Proposed
states never set `executable=True` or populate `order_intent`.

## Options considered

### Option A — Offline projector plus proposed states

Add `signal_eligibility.py` that maps accepted operator research
classes onto proposed states:

- `RESEARCH_ONLY`
- `COMPLETE_BUT_NOT_ECONOMICALLY_AUTHORIZED`
- `ELIGIBLE_UNDER_ACCEPTED_CONTRACT`
- `REJECTED_AMBIGUOUS`
- `REJECTED_STALE`
- `REJECTED_UNSUPPORTED`

`ELIGIBLE_UNDER_ACCEPTED_CONTRACT` remains unreachable until this ADR
is Accepted, independently verified, canonically integrated, and a
separate Operator economic-admission decision names Gmail-derived
StatsEdge instructions for the AAPL PAPER campaign. Quantity, order
type, time-in-force, and civil expiration are not inferred from
newsletter prose. Fixture receipt correlation uses the existing
`admit_instruction_receipt` interface. Non-fixture provenance is
rejected before insert.

### Option B — Convert research records into OrderIntent

Rejected: it would invent economic fields and bypass ADR-0003 fixture
provenance.

## Decision

On 2026-12-20 the Operator issued
`OPERATOR_ADR0016_SIGNAL_ELIGIBILITY_OPTION_A_ACCEPTED` and selected
Option A for exact commit
`c099909ab6dd4e72f6614c715e72ead48037108b`, tree
`17963aff53782ca09f32bfa20abffa4d02df2892`. Independent verifier
`008514c4-7176-4bf0-8e53-4d4ccb2033a0` returned
`INDEPENDENT_EXACT_TREE_PASS` for that commit and tree. That commit is
an ancestor of canonical `main`. Option A is the operating
inspection-label rule. It does not authorize economic dispatch, a
StatsEdge `OrderIntent`, extra Gmail retrieval, inspection activation,
Windows deployment, or `LIVE`.

## Consequences

Until the three effectiveness facts below are true, specialists treat
the proposed states as inspection labels only. A complete AAPL
StatsEdge review record is at most
`COMPLETE_BUT_NOT_ECONOMICALLY_AUTHORIZED`. Existing HMAC inventory
with no AAPL instruction remains `STATSEDGE_EXECUTABLE_AAPL_CANDIDATE_NONE`.

Option A becomes the operating inspection rule only when all three are
true for the commit that contains this section:

1. An independent verifier returns `INDEPENDENT_EXACT_TREE_PASS` for
   that commit and tree.
2. The Operator issues `OPERATOR_ADR0016_SIGNAL_ELIGIBILITY_OPTION_A_ACCEPTED`
   for that same commit.
3. That commit is an ancestor of canonical `main`.

Those three facts are true for
`c099909ab6dd4e72f6614c715e72ead48037108b`. They do not authorize
economic dispatch. A later named Operator decision is required before
any StatsEdge candidate may become an `OrderIntent`. `production_forward_intake_enabled()`
stays False until a later exact-source activation grant.

## Validation and rollback

Acceptance evidence is the independent pass, the Option A decision, and
canonical ancestry. Rollback is a later Operator decision that rejects
or supersedes this ADR. Fabricating an AAPL instruction is outside this
proposal.

Independent inspection gates are not economic authority. A complete
non-AAPL review remains a non-executable `COMPLETE_CURRENT_NON_CAMPAIGN`
candidate. Campaign execution stays AAPL-only until a later Lane 2
extension is accepted.

## Unresolved questions

- Whether a later grant may admit mailbox-derived StatsEdge instructions
  into the economic parser without fixture provenance.
- Whether quantity, time-in-force, and order type may ever be derived
  from StatsEdge newsletter grammar.
- Shared read-only PostgreSQL reconciliation of candidate identity to
  receipts after a separate Lane 1/Lane 4 contract.
- Whether a later Operator grant may authorize GET-by-ID of completed
  checkpoint identities without storing bodies. HMAC rows do not name
  those identities today.
- Whether a later Dual S+A or named adapter grant may invoke same-run
  `eligibility_from_acquired` from the certified Gmail poll. Production
  intake remains disabled. HMAC restart cannot reconstruct digest,
  direction, or entry without a mailbox reread, which this ADR does not
  authorize.
- Activation of `production_forward_intake_enabled()` requires a later
  named Operator source/runtime decision and independent certification
  of that exact commit. Import, merge, and Windows deploy do not arm
  inspection. Recovery CLIs do not enter the poll context.
- This source attaches `drain_forward_handoffs()` inside `_inspection` as
  `RuntimeInspection.forward_handoff`. That changes the Gmail pilot blob
  and live `_require_live_anchor()` fail-closes until Dual S+A public
  authorization names this exact source commit, tree, blob, and verifier.
  `production_forward_intake_enabled()` stays False until a later named
  Operator grant for that same identity. Rollback is the previous
  certified pair: production `80cd2dab318e1673e45f39fe304d01dd1d2f40ef`,
  pilot `71ba1a3aad36f54d4585ec85341c64e1fc7a3ec1`, public JSON
  `6f74ea3f45066c0958a0415e078b6514e7937301`.

The two-order Monday PAPER objective does not change this ADR's
options. Test A (direct AAPL) is a Lane 2 campaign path. Test B
requires an authentic complete StatsEdge instruction plus later
economic admission. Incomplete retained rows are historical research
and parser replay only. A campaign-extension proposal is emitted only
when a complete unique non-AAPL instruction exists; current inventory
does not meet that bar.

## Evidence

- Repository reference: HMAC research-status on the production Windows
  checkout, 2026-12-19. Supported claim: five active records, symbols
  MRNA/PDF/PYPL, PYPL/PDF, NTRA, SMMT, RXST; none AAPL; all
  `CONFLICTING_OR_AMBIGUOUS`; `handoff=no`. Limitation: content digests
  are not stored in the research file.
- Operator-attended remaining-window list on 2026-12-19 after the 06:00
  ET poll: leftover `GMAIL_READONLY_LIST_WINDOW_EXHAUSTED` (`skipped=50`)
  then `GMAIL_IDEMPOTENT_REPLAY_PASS` (`skipped=15`, `message_count=0`),
  checkpoint 55, resume cleared, store mtime 2026-12-12, recovery and
  MRNA-correction markers spent. Supported claim: no new persistable
  research and no current Test B instruction were acquired. Limitation:
  checkpointed bodies were not re-fetched.
- Repository reference: accepted ADR-0014 and `NoOrderHandoff.executable=False`.
  Supported claim: research delivery is non-executable. Limitation: this
  ADR is Proposed.
