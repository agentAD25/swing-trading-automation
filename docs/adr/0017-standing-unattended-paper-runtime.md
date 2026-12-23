# ADR-0017: Standing unattended Alpaca PAPER runtime

- Status: Accepted
- Date: 2026-12-21
- Sole Phase 1 decider: Human Operator
- Scope: Bounded unattended PAPER execution after standing policy authorization
- Supersedes: None
- Superseded by: None

## Context

The accepted ADR-0012 campaign is attended. Routine operational-release
signing currently prompts for the RSA Signing Key Password, and
the application runtime currently prompts for the PostgreSQL App Password. On 2026-12-21 the Test A packet prepared a valid unsigned
release and then stopped at `PASSPHRASE_REJECTED` with `SUBMIT_CALLS=0`.
A later recovery packet stopped because durable inspection counted every
`paper_release_consume` row, including historical acceptance-test records.

The operator has identified repeated interactive passphrases, database
password prompts, authorization phrases, market-open intervention, and
incorrect historical-state classification as incompatible with an automated
trading service. General development approval is not economic authority.

## Safety impact

`DRY_RUN` remains the offline default. `LIVE` remains denied. This proposal
does not activate unattended execution, read credentials, or submit orders.
A denied capability stays unauthorized until independent verification,
canonical integration, signed standing authorization, and operational
custody are all effective.

## Options considered

### Option A

Keep the operator root signing key offline. Install a signed standing policy
that binds PAPER host, account, instruments, sources, directions, quantity,
notional, exposure, daily and campaign limits, order type, time-in-force,
market-calendar windows, freshness, expiration, revocation, and emergency
disable. Give the runtime a bounded delegated signer and Windows custody for
the PostgreSQL App Password. Renew short-lived runtime
sessions under that standing policy. Classify durable recovery by exact
operational identity. Fail closed when custody, policy, calendar, or
evidence is missing.

### Option B

Continue attended per-order passphrases and confirmation phrases. This
preserves the current ceremony and leaves the production automation defect
unresolved.

## Decision

Option A is accepted.

The Operator issued
`OPERATOR_ADR0017_STANDING_UNATTENDED_PAPER_RUNTIME_OPTION_A_ACCEPTED`
for certified combined successor
`f4448c8f5f73db4b38286a3e72d80dd060a08888`, tree
`b35028de76cf681fc75a48742b772dbffcffa866`, verifier
`2e4121d6-8dc0-4c2f-bf3c-e82852adfcda`.

Accepted Option A is standing unattended PAPER runtime policy. It binds
PAPER host, campaign `paper-campaign-1`, BUY-only unattended economic
directions, quantity, notional, exposure, daily and campaign limits,
order type, time-in-force, market-calendar windows, freshness,
expiration, revocation, and emergency disable. `LIVE` remains denied.
Unattended SELL remains denied. Attended close-only SELL remains a
separable later policy and is not accepted here. Instruction-specific
StatsEdge grants remain unfilled.

This Decision does not activate unattended execution. An
`unattended-activation.json` record remains ineffective until trusted
`checkout_identity()` matches that record's `source_commit` and
`source_tree`, the campaign remains `paper-campaign-1`, and `live`
remains `DENIED`. Lane 3
`docs/adr/0017-statsedge-paper-economic-admission.md` remains a
distinct Accepted identity and is not re-accepted. ADR-0018 remains
Proposed and is not reopened.

## Consequences

Unattended submission stays closed until source-exact activation and
the remaining operational gates pass. Campaign identity, counters,
consumed releases, and historical receipts are preserved. Trust-root
rotation is a separate Operator procedure. This descendant records
policy acceptance only; it does not change executable runtime source.

## Validation and rollback

Option A is source-exact. An `unattended-activation.json` record is
effective only when trusted `checkout_identity()` matches that
record's `source_commit` and `source_tree`, the campaign remains
`paper-campaign-1`, and `live` remains `DENIED`. A record bound to
installed source `57ab12f8985c597495299def119fbb929d4784f3` cannot
authorize a different executable. Environment values are not trusted
source identity. Scheduled cycles emit one terminal
`UNATTENDED_CYCLE_OUTCOME`; activation is not order consumption.

This section does not activate unattended submission.

## Unresolved questions

- Source-exact reactivation after any future deployment of a later
  successor commit and tree.
- Instruction-specific grants remain separate from standing policy.
- Attended close-only SELL standing-direction amendment remains a
  separable Operator token.
