# ADR-0012: Alpaca PAPER validation campaign

- Status: Proposed
- Date: 2026-12-06
- Sole Phase 1 decider: Human Operator
- Scope: One attended Alpaca PAPER validation campaign for Lane 2
- Supersedes: None
- Superseded by: None

## Context

Canonical `main` at authoring is `c1c72d788e6f99c69ad8b51938acaef5dccadf97`,
tree `28c8dc6024664d0b7cf4a51be2184a638962e602`. Draft PR #92 head
`676ced37e074529d58c5fafc68167998d17d1bc1`, tree
`503dd60ccece934eb6c2ae94b266c522ce126f93`, contains that main and is
preserved. This ADR does not merge that pull request and does not rewrite
Lane 2 or Lane 4 source.

`docs/AGENT_AUTHORITY.md`, `.cursor/rules/10-trading-safety.mdc`, and
`docs/CURRENT_STATE.md` deny credentials, broker or account network activity,
and order submission. A prompt, a Proposed ADR, a registry field, or a
conversation cannot override those denials. Changing this file does not grant
those capabilities.

On 2026-12-06 the Operator selected Option A as the intended model for one
bounded attended campaign,
`OPERATOR_LANE2_ALPACA_PAPER_VALIDATION_CAMPAIGN_AUTHORIZED`. That selection
authorizes preparation of this integrator package. It does not activate
provider or order operations and does not approve an unverified candidate.

`LANE1_ALPACA_STANDING_PAPER_ACCOUNT_READ_AUTHORIZED` and
`LANE1_ALPACA_STANDING_PAPER_ORDER_AUTHORIZED` are inactive. When this
campaign is later operationally effective, it is the sole Alpaca PAPER
runtime authority for its duration and satisfies or supersedes those two
grants for that duration only. Outside the campaign those capabilities remain
denied. This one campaign covers authentication, approved broker reads, and
the specified PAPER order operations. No additional Operator decision is
required for each endpoint, permitted retry, order-status query, cancellation,
or replacement while the campaign remains effective and all technical gates
are satisfied. This is not standing permission for unattended trading.

`DEP-CORE-001` and `DEP-CORE-002` stay open. This campaign does not accept a
general quantity-rounding policy or a market calendar. It uses exactly one
whole share and actual broker-clock observation.

## Safety impact

`DRY_RUN` remains the sole authorized offline execution mode. This campaign
does not redefine `DRY_RUN` to contact Alpaca. `PAPER_VALIDATION` is a
separately named attended capability for `https://paper-api.alpaca.markets`
only. It is not TradeStation `SIM` and is not `LIVE`.

The seven Gate C2 flags stay false. This campaign does not enable generic
Gate C2 permissions and does not create a LIVE-capable fallback. No LIVE
host, LIVE credential, real-capital order, short sale, or unattended session
is included.

ADR-0008 remains Accepted. Its two PAPER credential targets remain the only
Alpaca targets. Every target under `swing-trading/lane2/alpaca/live/` stays
rejected. This campaign does not rewrite ADR-0008. When operationally
effective it is a later, narrower CURRENT_STATE exception that uses those
PAPER targets for the routes named below, without flipping Gate C2 flags.

Production public modulus `PRODUCTION_PUBLIC_MODULUS` is currently absent. No
credential or provider access may occur before a trusted public key and a
matching signed authorization are deployed. Read-only campaign activity is
independent of order-execution readiness.

Order mutations remain technically unavailable while production classification
raises `ORDER_DURABILITY_UNAVAILABLE`. Lane 4's outbox does not yet provide
complete durable broker `client_order_id` correlation. The campaign may name
order permissions now. Actual submission stays disabled until the durability
and execution guards named below are independently verified.

## Options considered

### Option A

One campaign decision, after independent verification, current-state record,
canonical ancestry, and the operational activation criteria below, permits
only:

- host `paper-api.alpaca.markets`;
- ADR-0008 PAPER credential targets;
- AAPL equity only;
- limit DAY orders only;
- one whole share per order;
- maximum $500 buy limit or notional;
- one open campaign order at a time;
- three new orders per America/New_York day;
- eight new orders over the campaign;
- maximum one-share campaign position;
- four replacement requests per America/New_York day;
- eight targeted cancellations per America/New_York day;
- thirty account GET requests per America/New_York day;
- one hundred additional approved broker GET requests per America/New_York
  day;
- fourteen-day maximum campaign window;
- two-hour maximum attended sessions;
- sells only to close a confirmed campaign-created position.

Approved read paths are `GET /v2/account`, `GET /v2/assets/AAPL`,
`GET /v2/calendar`, `GET /v2/clock`, `GET /v2/orders`, `GET /v2/positions`,
`GET /v2/orders:by_client_order_id`, and `GET /v2/orders/{id}`. Approved order
mutations, when durability is independently verified, are `POST /v2/orders`,
`PATCH /v2/orders/{id}`, and `DELETE /v2/orders/{id}` inside those limits.
LIVE remains denied.

### Option B

Keep the inactive account-read grant and the inactive order grant as separate
Operator decisions. This retains repeated per-capability grants and does not
create the single campaign envelope.

## Decision

Leave blank while status is `Proposed`. On 2026-12-06 the Operator selected
Option A as the intended operating model. That selection does not activate
brokerage access. `OPERATOR_LANE2_ALPACA_PAPER_VALIDATION_CAMPAIGN_AUTHORIZED`
is not issued by this file. Effectiveness still requires independent
exact-tree verification of the exact commit the Operator names, that Operator
decision recorded in current state, canonical ancestry of that commit, and
the operational activation criteria below.

## Integrator package

Lane 1 applies these coordinator-owned edits in the policy candidate that
contains this sentence:

1. `docs/AGENT_AUTHORITY.md`: add one narrow `PAPER_VALIDATION` exception for
   `paper-api.alpaca.markets` under the campaign envelope. Keep `DRY_RUN` as
   the only offline execution mode and keep `LIVE` unauthorized.
2. `.cursor/rules/10-trading-safety.mdc` and `.cursor/rules/00-governance.mdc`:
   state that the same campaign is the only broker exception and that it does
   not authorize `LIVE` or real capital.
3. `docs/CURRENT_STATE.md`: record that this one campaign replaces
   `LANE1_ALPACA_STANDING_PAPER_ACCOUNT_READ_AUTHORIZED` and
   `LANE1_ALPACA_STANDING_PAPER_ORDER_AUTHORIZED` for its duration only, and
   only after the conjunctive gates.
4. `docs/SIM_LIVE_BOUNDARY.md` and `docs/LIVE_PROMOTION.md`: name
   `PAPER_VALIDATION` as distinct from `DRY_RUN`, TradeStation `SIM`, and
   `LIVE`.
5. `docs/INTEGRATION_PROTOCOL.md`, `docs/WORKSTREAM_STATUS.md`,
   `docs/ENGINEERING_JOURNAL.md`, and
   `docs/connectivity/capability-registry.json`: describe the inactive
   campaign. The registry does not authorize runtime access.
6. `docs/WORKSTREAM_DEPENDENCIES.md`: leave `DEP-CORE-001` and `DEP-CORE-002`
   open. The campaign uses one whole share and the broker clock. It does not
   accept a rounding policy or a market calendar.
7. Do not set the seven Gate C2 flags to true.
8. Do not merge PR #92. Do not edit Lane 2 or Lane 4 source.

## Operational activation criteria

Policy on `main` is not a provider call. After the Operator issues
`OPERATOR_LANE2_ALPACA_PAPER_VALIDATION_CAMPAIGN_AUTHORIZED` for an
independently verified commit that is an ancestor of canonical `main`, the
following remain required before any credential read or Alpaca request:

1. Lane 2, not Lane 1, independently verifies a production account-access
   implementation that honors the effective unified campaign
   (`authorize_campaign()`), the approved Windows identity, the approved
   PAPER account, the fixed PAPER host, ADR-0008 credential custody, and the
   request budgets. Production `read_paper_account()`,
   `reserve_for_production()`, and local preflight must not require the
   inactive standing grant `LANE1_ALPACA_STANDING_PAPER_ACCOUNT_READ_AUTHORIZED`
   while the campaign is the effective authority. PR #92 head
   `676ced37e074529d58c5fafc68167998d17d1bc1` currently binds those production
   account-read paths to `authorize_production()` and inspects `grant.bundle`
   against `GRANT_NAME`. That is an implementation defect for unified-campaign
   use. Lane 1 does not rewrite it.
2. A trusted production public modulus is installed in independently verified
   source. Matching signed `campaign.bundle` and `campaign-revocation.bundle`
   are present. No credential or provider access occurs before that pair
   exists.
3. The Operator installs PAPER credentials into the two ADR-0008 targets on
   the approved Windows identity. Lane 2 requests that attendance directly.
   Lane 1 does not relay account identifiers or secrets.
4. Read-only activity may proceed when criteria 1 through 3 are met, even if
   order execution is not ready.
5. Order submission, replacement, and cancellation remain unavailable until
   Lane 4 provides an independently verified durable mechanism for client
   order identity, intent and idempotency correlation, campaign-wide order
   counts, unknown-outcome retention, restart-safe reconciliation, open-order
   inventory, and duplicate-submission prevention, and Lane 2's broker adapter
   consumes that mechanism. `ORDER_DURABILITY_UNAVAILABLE` remains the
   fail-closed production stop until then.
6. No order execution without confirmed account identity, authenticated
   campaign, observed market state, session attendance, durable identity, and
   all campaign limits. Unknown inventory, ambiguous submission state, and
   uncertain reconciliation are refused.
7. A later source integration of PR #92 or a successor still requires its
   ordinary exact-tree verification. It does not require a new campaign grant
   or a per-endpoint Operator decision.

## Consequences

Lane 2 keeps the existing PR #92 branch. After this policy is independently
verified, Operator-authorized, and on canonical `main`, Lane 2 may complete
Windows-local installation, trusted grant deployment, authenticated account
validation, broker feature tests, and approved PAPER order testing inside the
envelope without another Lane 1 policy review and without per-endpoint
Operator decisions. Lane 1 does not duplicate Lane 3 or Lane 4 work.

This file authorizes no provider call, credential read, or order.

## Validation and rollback

Acceptance requires an independent `INDEPENDENT_EXACT_TREE_PASS` for the exact
commit the Operator names, that Operator decision recorded without rewriting
prior evidence, and the commit remaining an ancestor of canonical `main`.
Rollback is a later Operator revocation or expiry of the signed campaign
window. A provider call made under this proposal alone is outside the
proposal.

## Unresolved questions

- The PAPER account identifier, the Windows SID, the public verification key,
  and the private signing key are not in this repository.
- PR #92 production account-read still calls `authorize_production()`.
- Lane 4 durable `client_order_id` correlation is not complete.
  `DURABLE_OUTBOX_READY` remains false.
- `DEP-CORE-001` and `DEP-CORE-002` remain open.

## Evidence

- Repository reference: `docs/AGENT_AUTHORITY.md`, inspected 2026-12-06.
  Supported claim: a prompt cannot authorize a capability denied by current
  state. Limitation: this proposal does not itself activate that capability.
- Repository reference: draft PR #92 head
  `676ced37e074529d58c5fafc68167998d17d1bc1`, files
  `src/swingtrade/alpaca_paper_account_runtime.py`,
  `src/swingtrade/alpaca_paper_request_budget.py`,
  `src/swingtrade/alpaca_paper_preflight.py`, and
  `src/swingtrade/alpaca_paper_campaign.py`, inspected 2026-12-06. Supported
  claim: campaign classification uses `authorize_campaign()` and stops order
  mutations at `ORDER_DURABILITY_UNAVAILABLE`; production account-read and
  budget reservation call `authorize_production()`; preflight hardcodes
  `campaign_authorized=False` and inspects `grant.bundle` against
  `GRANT_NAME`; `PRODUCTION_PUBLIC_MODULUS` is `None`. Limitation: Lane 1
  does not modify those files.
- Repository reference: `docs/WORKSTREAM_DEPENDENCIES.md`, inspected
  2026-12-06. Supported claim: `DEP-CORE-001` and `DEP-CORE-002` are open.
  Limitation: this proposal does not mark either dependency resolved.
- Repository reference: accepted ADR-0008, inspected 2026-12-06. Supported
  claim: the only Alpaca credential targets are the two PAPER targets, and
  Gate C2 flags stay false. Limitation: ADR-0008 is not rewritten.
