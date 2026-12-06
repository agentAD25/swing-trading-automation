# ADR-0012: Alpaca PAPER validation campaign

- Status: Proposed
- Date: 2026-12-06
- Sole Phase 1 decider: Human Operator
- Scope: One attended Alpaca PAPER campaign for Lane 2
- Supersedes: None
- Superseded by: None

## Context

The Operator directed one bounded PAPER campaign,
`OPERATOR_LANE2_ALPACA_PAPER_VALIDATION_CAMPAIGN_AUTHORIZED`, covering account
authentication, read-only broker inspection, and small PAPER order tests.
`docs/AGENT_AUTHORITY.md` states that a human instruction cannot override the
non-overridable safety prohibitions while `docs/CURRENT_STATE.md` denies
credentials, broker or account network activity, and order submission.
Changing this file does not grant those capabilities.

`LANE1_ALPACA_STANDING_PAPER_ACCOUNT_READ_AUTHORIZED` and
`LANE1_ALPACA_STANDING_PAPER_ORDER_AUTHORIZED` are inactive. This proposal
does not ignore them. A later effective decision would have to name both and
state that this one campaign envelope is the only Alpaca PAPER authority for
its duration. Until that decision is recorded in current state after
independent exact-tree verification, both grants stay inactive and this
campaign is not effective.

`DEP-CORE-001` and `DEP-CORE-002` stay open. This proposal does not select a
quantity-rounding policy or a market calendar. The requested order envelope
uses exactly one whole share and an attended session attestation. Those two
statements would have to be part of the Operator decision before any PAPER
order submission could be considered. They are not accepted here.

## Safety impact

`DRY_RUN` remains the only authorized execution mode. The seven Gate C2 flags
stay false. No LIVE host, LIVE credential, real-capital order, or unattended
session is included. The production order entry accepts no transport and
raises `CAMPAIGN_ANCHOR_ABSENT` and would then stop at
`ORDER_DURABILITY_UNAVAILABLE`. The production account entry still stops at
`GRANT_ANCHOR_ABSENT` while the public modulus is absent. Same-user replacement
of local ledger files is not tamper-proof.

## Options considered

### Option A

One campaign decision, after independent verification and a current-state
record, permits only `paper-api.alpaca.markets`, the two existing PAPER
credential targets, at most 30 account GET requests and 100 other PAPER GET
requests per America/New_York day, and the stated one-share AAPL order limits
for at most 14 calendar days and two attended hours per session. LIVE remains
denied.

### Option B

Keep the read grant and the order grant as separate decisions. This retains
the current inactive gates and does not create the single campaign envelope.

## Decision

On 2026-12-06 the Operator selected Option A as the intended operating model.
That selection does not activate brokerage access. This ADR stays Proposed.
`OPERATOR_LANE2_ALPACA_PAPER_VALIDATION_CAMPAIGN_AUTHORIZED` is not issued.
Effectiveness still requires the integrator package below, independent
exact-tree verification, and an Operator record in current state.

## Integrator package

Lane 1 applies these coordinator-owned edits. This proposal does not apply
them.

1. `docs/AGENT_AUTHORITY.md`: add one narrow `PAPER_VALIDATION` exception for
   `paper-api.alpaca.markets` under the campaign envelope. Keep `DRY_RUN` as
   the only offline execution mode and keep `LIVE` unauthorized.
2. `.cursor/rules/10-trading-safety.mdc`: state that the same campaign is the
   only broker exception and that it does not authorize `LIVE` or real capital.
3. `docs/CURRENT_STATE.md`: record the exact verified commit, the verifier,
   and that this one campaign replaces
   `LANE1_ALPACA_STANDING_PAPER_ACCOUNT_READ_AUTHORIZED` and
   `LANE1_ALPACA_STANDING_PAPER_ORDER_AUTHORIZED` for its duration.
4. `docs/WORKSTREAM_DEPENDENCIES.md`: leave `DEP-CORE-001` and `DEP-CORE-002`
   open. The campaign uses one whole share and the broker clock. It does not
   accept a rounding policy or a market calendar.
5. Do not set the seven Gate C2 flags to true.

## Consequences

Lane 2 can keep the dormant preflight and synthetic order checks on pull
request #92. Lane 1 remains the integrator for this proposal and for any
current-state record. No provider call, credential read, or order is
authorized by this file.

## Validation and rollback

Acceptance would require an independent `INDEPENDENT_EXACT_TREE_PASS` for the
exact commit the Operator names, that Operator decision recorded without
rewriting prior evidence, and the commit remaining an ancestor of canonical
`main`. Rollback is a later Operator revocation. A provider call made under
this proposal alone is outside the proposal.

## Unresolved questions

The PAPER account identifier, the Windows SID, the public verification key,
and the private signing key are not in this repository. `DEP-CORE-001` and
`DEP-CORE-002` remain open.

## Evidence

- Repository reference: `docs/AGENT_AUTHORITY.md`, inspected 2026-12-06.
  Supported claim: a prompt cannot authorize a capability denied by current
  state. Limitation: this proposal does not edit that file.
- Repository reference: `docs/adr/0010-autonomous-specialist-operating-model.md`
  and `docs/adr/0011-connectivity-autonomy.md`, inspected 2026-12-06.
  Supported claim: both standing Alpaca grants are inactive and the order
  grant stays closed while the two core dependencies are open. Limitation:
  neither ADR's Decision field selects Option A.
- Repository reference: `docs/WORKSTREAM_DEPENDENCIES.md`, inspected
  2026-12-06. Supported claim: `DEP-CORE-001` and `DEP-CORE-002` are open.
  Limitation: this proposal does not mark either dependency resolved.
